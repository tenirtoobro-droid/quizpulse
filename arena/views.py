from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, F, Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.forms import filter_casefold_equal
from quizzes.models import Choice, Quiz
from quizzes.scoring import calculate_speed_score
from .models import AVATARS, Player, PlayerAnswer, Room


PIN_LENGTH = 6


def _ensure_session_key(request):
    if request.session.session_key is None:
        request.session.create()
    return request.session.session_key


def _is_room_host(room, request):
    if request.user.is_authenticated and room.host_id == request.user.id:
        return True
    return bool(room.host_session_key and room.host_session_key == request.session.session_key)


def _refresh_room_phase(room):
    with transaction.atomic():
        room = Room.objects.select_for_update().select_related("quiz").get(pk=room.pk)
        if not room.is_started or room.phase != Room.PHASE_QUESTION:
            return room

        question = room.quiz.questions.order_by("order", "id")[
            room.current_question_index:room.current_question_index + 1
        ].first()
        if question is None:
            room.phase = Room.PHASE_FINISHED
            room.is_active = False
            room.save(update_fields=["phase", "is_active"])
            return room

        now = timezone.now()
        update_fields = []
        if room.question_started_at is None:
            room.question_started_at = now
            update_fields.append("question_started_at")

        player_count = room.players.count()
        answered_count = PlayerAnswer.objects.filter(player__room=room, question=question).count()
        time_expired = (now - room.question_started_at).total_seconds() >= question.time_limit
        if time_expired or (player_count > 0 and answered_count >= player_count):
            room.phase = Room.PHASE_RESULTS
            update_fields.append("phase")
        if update_fields:
            room.save(update_fields=update_fields)
        return room


def _player_statistics(room, total_questions):
    rows = []
    players = (
        room.players.all()
        .annotate(
            answered_total=Count("answers"),
            correct_total=Count("answers", filter=Q(answers__is_correct=True)),
            avg_time=Avg("answers__elapsed_seconds"),
        )
        .order_by("-score", "joined_at", "id")
    )
    for rank, player in enumerate(players, start=1):
        correct_count = player.correct_total
        wrong_count = max(0, player.answered_total - correct_count)
        unanswered_count = max(0, total_questions - player.answered_total)
        rows.append(
            {
                "rank": rank,
                "nickname": player.nickname,
                **player.avatar_payload(),
                "score": player.score,
                "correct_count": correct_count,
                "wrong_count": wrong_count,
                "unanswered_count": unanswered_count,
                "accuracy": round(correct_count * 100 / total_questions) if total_questions else 0,
                "avg_time": round(player.avg_time, 1) if player.avg_time is not None else None,
            }
        )
    return rows


def _room_status_payload(room, request):
    questions = list(room.quiz.questions.prefetch_related("choices").all())
    players = list(room.players.all())
    question = questions[room.current_question_index] if room.current_question_index < len(questions) else None
    answered_ids = set()
    if room.is_started and question is not None:
        answered_ids = set(
            PlayerAnswer.objects.filter(player__room=room, question=question).values_list("player_id", flat=True)
        )
    player_details = [
        {"nickname": p.nickname, "score": p.score, "answered": p.id in answered_ids, **p.avatar_payload()}
        for p in players
    ]
    is_host = _is_room_host(room, request)
    player_id = request.session.get(f"arena_player_{room.pin}")
    me = next((p for p in players if p.id == player_id), None)
    payload = {
        "active": room.is_active,
        "started": room.is_started,
        "players": [p.nickname for p in players],
        "player_details": player_details,
        "phase": room.phase if room.is_started else Room.PHASE_WAITING,
        "question_index": room.current_question_index,
        "total_questions": len(questions),
        "players_answered": 0,
        "total_players": len(players),
        "player_answered": False,
        "is_host": is_host,
        "is_player": me is not None,
    }

    if not room.is_started:
        return payload

    if question is not None:
        payload["player_answered"] = me is not None and me.id in answered_ids
        remaining = question.time_limit
        if room.question_started_at:
            elapsed = max(0, int((timezone.now() - room.question_started_at).total_seconds()))
            remaining = max(0, question.time_limit - elapsed)
        payload.update(
            {
                "players_answered": len(answered_ids),
                "seconds_remaining": remaining,
                "question": {
                    "id": question.id,
                    "text": question.text,
                    "time_limit": question.time_limit,
                    "media_url": question.media_file.url if question.media_file else "",
                    "media_is_video": question.media_is_video,
                    "choices": [
                        {"id": c.id, "text": c.text, "color_index": c.color_index}
                        for c in question.choices.all()
                    ],
                },
            }
        )

        if room.phase in (Room.PHASE_RESULTS, Room.PHASE_FINISHED):
            counts = dict(
                PlayerAnswer.objects.filter(player__room=room, question=question)
                .values("choice_id")
                .annotate(total=Count("id"))
                .values_list("choice_id", "total")
            )
            payload["round_results"] = {
                "correct_choice_id": question.choices.filter(is_correct=True).values_list("id", flat=True).first(),
                "votes": [
                    {
                        "choice_id": c.id,
                        "text": c.text,
                        "color_index": c.color_index,
                        "count": counts.get(c.id, 0),
                        "is_correct": c.is_correct,
                    }
                    for c in question.choices.all()
                ],
            }
            if me is not None:
                my_answer = PlayerAnswer.objects.filter(player=me, question=question).first()
                ranking = [p.id for p in sorted(players, key=lambda p: (-p.score, p.joined_at, p.id))]
                payload["player_result"] = {
                    "answered": my_answer is not None,
                    "is_correct": bool(my_answer and my_answer.is_correct),
                    "points": my_answer.score if my_answer else 0,
                    "total_score": me.score,
                    "rank": ranking.index(me.id) + 1,
                }

    if room.phase == Room.PHASE_FINISHED:
        standings = _player_statistics(room, len(questions))
        payload["podium"] = [
            {
                "rank": r["rank"],
                "nickname": r["nickname"],
                "score": r["score"],
                "avatar": r["avatar"],
                "avatar_glyph": r["avatar_glyph"],
                "avatar_label": r["avatar_label"],
            }
            for r in standings[:3]
        ]
        if is_host:
            payload["standings"] = standings
    return payload


def host_quiz(request, quiz_id):
    quiz = get_object_or_404(Quiz.objects.prefetch_related("questions__choices"), pk=quiz_id)
    if not quiz.can_play(request.user, request.session.session_key):
        return HttpResponseForbidden("Этот квиз недоступен для запуска.")
    if not quiz.questions.exists():
        messages.warning(request, "Добавьте хотя бы один вопрос перед запуском комнаты.")
        return redirect("quizzes:quiz_preview", pk=quiz.pk)

    host_session_key = "" if request.user.is_authenticated else _ensure_session_key(request)
    room = Room.objects.create(
        host=request.user if request.user.is_authenticated else None,
        host_session_key=host_session_key,
        quiz=quiz,
        is_active=True,
        is_started=False,
        phase=Room.PHASE_WAITING,
    )
    Quiz.objects.filter(pk=quiz.pk).update(plays_count=F("plays_count") + 1)
    return redirect("arena:room_detail", pin=room.pin)


@require_POST
def start_room(request, pin):
    with transaction.atomic():
        room = get_object_or_404(Room.objects.select_for_update().select_related("quiz"), pin=pin, is_active=True)
        if not _is_room_host(room, request):
            return HttpResponseForbidden("Начать квиз может только ведущий комнаты.")

        if not room.is_started:
            if not room.players.exists():
                messages.error(request, "Дождитесь хотя бы одного игрока, чтобы начать квиз.")
                return redirect("arena:room_detail", pin=room.pin)
            first_question = room.quiz.questions.order_by("order", "id").first()
            room.is_started = True
            room.current_question_index = 0
            room.question_started_at = timezone.now() if first_question else None
            room.phase = Room.PHASE_QUESTION if first_question else Room.PHASE_FINISHED
            room.is_active = bool(first_question)
            room.save(
                update_fields=["is_started", "current_question_index", "question_started_at", "phase", "is_active"]
            )
    return redirect("arena:room_detail", pin=room.pin)


@require_GET
def room_status(request, pin):
    room = get_object_or_404(Room.objects.select_related("quiz"), pin=pin)
    room = _refresh_room_phase(room)
    return JsonResponse(_room_status_payload(room, request))


def join_room(request):
    pin = (request.GET.get("pin") or request.POST.get("pin") or "").strip()
    nickname = (request.POST.get("nickname") or "").strip()

    if request.method == "POST":
        pin = "".join(pin.split())
        nickname = " ".join(nickname.split())[:60]
        if not pin:
            messages.error(request, "Введите PIN-код комнаты.")
            return render(request, "arena/join.html", {"pin": pin, "nickname": nickname})
        if not (pin.isdigit() and len(pin) == PIN_LENGTH):
            messages.error(request, "PIN-код должен состоять из 6 цифр.")
            return render(request, "arena/join.html", {"pin": pin, "nickname": nickname})
        if not nickname:
            messages.error(request, "Введите никнейм, чтобы присоединиться к игре.")
            return render(request, "arena/join.html", {"pin": pin, "nickname": nickname})

        with transaction.atomic():
            room = Room.objects.select_for_update().filter(pin=pin, is_active=True).select_related("quiz").first()
            existing_player_id = request.session.get(f"arena_player_{pin}")
            if room and existing_player_id and room.players.filter(pk=existing_player_id).exists():
                # Already joined from this browser: just return to the room.
                return redirect("arena:room_detail", pin=room.pin)
            if room and _is_room_host(room, request):
                messages.error(request, "Ведущий управляет игрой и не входит в число игроков.")
            elif not room or room.is_started or room.phase != Room.PHASE_WAITING:
                messages.error(request, "Комната не найдена или игра уже началась.")
            elif filter_casefold_equal(room.players.all(), "nickname", nickname):
                messages.error(request, "Этот никнейм уже занят в комнате. Выберите другой.")
            else:
                player = Player.objects.create(
                    room=room,
                    user=request.user if request.user.is_authenticated else None,
                    nickname=nickname,
                )
                request.session[f"arena_player_{room.pin}"] = player.id
                return redirect("arena:room_detail", pin=room.pin)

    return render(request, "arena/join.html", {"pin": pin, "nickname": nickname})


@require_POST
def update_avatar(request, pin):
    with transaction.atomic():
        room = get_object_or_404(Room.objects.select_for_update(), pin=pin, is_active=True)
        if room.is_started or room.phase != Room.PHASE_WAITING:
            return HttpResponseForbidden("Аватар можно изменить только до начала игры.")

        player_id = request.session.get(f"arena_player_{room.pin}")
        player = get_object_or_404(Player, pk=player_id, room=room)
        avatar = request.POST.get("avatar")
        if avatar not in dict(Player.AVATAR_CHOICES):
            messages.error(request, "Выберите аватар из списка.")
        else:
            player.avatar = avatar
            player.save(update_fields=["avatar"])
            messages.success(request, "Аватар обновлён.")
    return redirect("arena:room_detail", pin=room.pin)


@require_POST
def submit_answer(request, pin):
    with transaction.atomic():
        room = get_object_or_404(Room.objects.select_for_update().select_related("quiz"), pin=pin, is_active=True)
        player_id = request.session.get(f"arena_player_{room.pin}")
        player = Player.objects.filter(pk=player_id, room=room).first()
        if player is None or _is_room_host(room, request):
            return JsonResponse({"error": "player_not_in_room"}, status=403)

        room = _refresh_room_phase(room)
        if not room.is_started or room.phase != Room.PHASE_QUESTION:
            return JsonResponse({"error": "round_not_accepting_answers", "phase": room.phase}, status=409)

        question = room.quiz.questions.order_by("order", "id")[
            room.current_question_index:room.current_question_index + 1
        ].first()
        choice_id = request.POST.get("choice_id", "")
        if question is None or not choice_id.isdigit():
            return JsonResponse({"error": "invalid_answer"}, status=400)
        choice = Choice.objects.filter(pk=choice_id, question=question).first()
        if choice is None:
            return JsonResponse({"error": "invalid_answer"}, status=400)

        now = timezone.now()
        elapsed_ms = max(0, int((now - room.question_started_at).total_seconds() * 1000))
        if elapsed_ms >= question.time_limit * 1000:
            _refresh_room_phase(room)
            return JsonResponse({"error": "answer_time_expired", "phase": Room.PHASE_RESULTS}, status=409)

        elapsed_seconds = elapsed_ms // 1000
        is_correct = choice.is_correct
        score = calculate_speed_score(question.points, question.time_limit, elapsed_ms) if is_correct else 0
        try:
            with transaction.atomic():
                PlayerAnswer.objects.create(
                    player=player,
                    question=question,
                    choice=choice,
                    is_correct=is_correct,
                    score=score,
                    elapsed_seconds=elapsed_seconds,
                )
                Player.objects.filter(pk=player.pk).update(score=F("score") + score)
        except IntegrityError:
            return JsonResponse({"error": "answer_already_submitted"}, status=409)

        room = _refresh_room_phase(room)
        return JsonResponse(
            {"accepted": True, "score": score, "is_correct": is_correct, "phase": room.phase}
        )


@require_POST
def advance_round(request, pin):
    with transaction.atomic():
        room = get_object_or_404(Room.objects.select_for_update().select_related("quiz"), pin=pin, is_active=True)
        if not _is_room_host(room, request):
            return HttpResponseForbidden("Управлять ходом игры может только ведущий.")

        room = _refresh_room_phase(room)
        expected_phase = request.POST.get("phase")
        expected_index = request.POST.get("question_index")
        if (expected_phase and expected_phase != room.phase) or (
            expected_index is not None and expected_index != str(room.current_question_index)
        ):
            # Stale or repeated click (e.g. double submit): the room already moved on.
            return redirect("arena:room_detail", pin=room.pin)
        if room.phase == Room.PHASE_QUESTION:
            # The host may close the current question early and show the vote histogram.
            room.phase = Room.PHASE_RESULTS
            room.save(update_fields=["phase"])
            return redirect("arena:room_detail", pin=room.pin)
        if room.phase != Room.PHASE_RESULTS:
            return HttpResponseForbidden("Следующий вопрос можно запустить после завершения текущего раунда.")

        next_index = room.current_question_index + 1
        if next_index >= room.quiz.questions.count():
            room.phase = Room.PHASE_FINISHED
            room.is_active = False
            room.question_started_at = None
            room.save(update_fields=["phase", "is_active", "question_started_at"])
        else:
            room.current_question_index = next_index
            room.question_started_at = timezone.now()
            room.phase = Room.PHASE_QUESTION
            room.save(update_fields=["current_question_index", "question_started_at", "phase"])
    return redirect("arena:room_detail", pin=room.pin)


@require_GET
def room_detail(request, pin):
    room = get_object_or_404(
        Room.objects.select_related("quiz", "host").prefetch_related("players", "quiz__questions__choices"),
        pin=pin,
    )
    is_host = _is_room_host(room, request)
    player_id = request.session.get(f"arena_player_{room.pin}")
    player = room.players.filter(pk=player_id).first()

    if not room.is_started:
        return render(
            request,
            "arena/waiting_room.html",
            {
                "room": room,
                "players": list(room.players.all()),
                "is_host": is_host,
                "player": player,
                "avatar_choices": AVATARS,
                "hide_navigation": player is not None and not is_host,
            },
        )

    room = _refresh_room_phase(room)
    questions = list(room.quiz.questions.all())
    question = questions[room.current_question_index] if room.current_question_index < len(questions) else None
    return render(
        request,
        "arena/room.html",
        {
            "room": room,
            "players": list(room.players.all()),
            "is_host": is_host,
            "player": player,
            "question": question,
            "question_count": len(questions),
            "hide_navigation": not is_host and room.phase != Room.PHASE_FINISHED,
        },
    )
