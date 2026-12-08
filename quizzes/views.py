import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Q
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .forms import QuizForm
from .models import Attempt, Choice, Question, Quiz, Tag, validate_question_media
from .scoring import (
    apply_server_time_budget,
    calculate_credited_score,
    clamp_time_limit,
    parse_elapsed_ms,
)

SORT_OPTIONS = ("popular", "new", "questions")
MAX_QUESTIONS = 100


def _sync_tags(quiz, raw_tags):
    names = [t.strip().lstrip("#").lower() for t in (raw_tags or "").split(",") if t.strip()]
    unique_names = list(dict.fromkeys(names))
    tag_objs = []
    for name in unique_names[:10]:
        obj, _ = Tag.objects.get_or_create(name=name[:40])
        tag_objs.append(obj)
    quiz.tags.set(tag_objs)


def _ensure_session_key(request):
    if request.session.session_key is None:
        request.session.create()
    return request.session.session_key


def _parse_questions_payload(raw_json):
    try:
        items = json.loads(raw_json or "[]")
    except json.JSONDecodeError:
        return [], "Ошибка чтения списка вопросов (некорректный JSON)."
    if not isinstance(items, list) or not items:
        return [], "Добавьте хотя бы один вопрос."
    if len(items) > MAX_QUESTIONS:
        return [], f"В квизе может быть не больше {MAX_QUESTIONS} вопросов."

    parsed = []
    for idx, q in enumerate(items):
        if not isinstance(q, dict):
            return [], f"Вопрос #{idx + 1} имеет неверный формат."
        q_text = q.get("text")
        if not isinstance(q_text, str) or not q_text.strip():
            return [], f"Вопрос #{idx + 1}: введите текст вопроса."
        q_text = q_text.strip()[:400]

        time_limit = clamp_time_limit(q.get("time_limit", 20))
        try:
            points = max(100, min(5000, int(q.get("points", 1000))))
        except (TypeError, ValueError):
            points = 1000

        raw_choices = q.get("choices")
        if not isinstance(raw_choices, list):
            raw_choices = []
        choices = []
        for c_idx, c in enumerate(raw_choices[:4]):
            if not isinstance(c, dict):
                continue
            c_text = c.get("text")
            if not isinstance(c_text, str):
                continue
            c_text = c_text.strip()[:250]
            if not c_text:
                continue
            choices.append(
                {
                    "text": c_text,
                    "is_correct": bool(c.get("is_correct", False)),
                    "color_index": c_idx % 4,
                }
            )
        if len(choices) < 2:
            return [], f"Вопрос #{idx + 1}: заполните минимум 2 варианта ответа."
        if not any(c["is_correct"] for c in choices):
            return [], f"Вопрос #{idx + 1}: отметьте правильный ответ среди заполненных вариантов."
        # Exactly one correct answer per question (Kahoot-style single choice).
        first_correct = next(i for i, c in enumerate(choices) if c["is_correct"])
        for i, c in enumerate(choices):
            c["is_correct"] = i == first_correct

        parsed.append(
            {
                "text": q_text,
                "time_limit": time_limit,
                "points": points,
                "order": idx,
                "media_url": q.get("media_url", "") if isinstance(q.get("media_url", ""), str) else "",
                "remove_media": q.get("remove_media") is True,
                "choices": choices,
            }
        )
    return parsed, ""


def _safe_raw_questions(raw_json):
    try:
        data = json.loads(raw_json or "[]")
        if isinstance(data, list) and data:
            return data
    except json.JSONDecodeError:
        pass
    return None


def _validate_question_uploads(request):
    for field_name, uploaded_file in request.FILES.items():
        prefix = "Медиафайл"
        if field_name.startswith("question_media_"):
            suffix = field_name.removeprefix("question_media_")
            if suffix.isdigit():
                prefix = f"Вопрос #{int(suffix) + 1}"
        try:
            validate_question_media(uploaded_file)
        except ValidationError as error:
            return f"{prefix}: {' '.join(error.messages)} (файл «{uploaded_file.name}»)."
    return ""


def _builder_errors(request, form, q_error):
    """Report quiz-form errors and question errors together, so nothing is hidden."""
    if not form.is_valid():
        messages.error(request, "Проверьте поля квиза — исправьте ошибки, отмеченные ниже.")
    if q_error:
        messages.error(request, q_error)


def _create_question(quiz, question_data, uploaded_file=None, existing_media=None):
    values = {
        "quiz": quiz,
        "text": question_data["text"],
        "time_limit": question_data["time_limit"],
        "points": question_data["points"],
        "order": question_data["order"],
    }
    if uploaded_file:
        values["media_file"] = uploaded_file
    elif existing_media and not question_data["remove_media"]:
        values["media_file"] = existing_media
    question = Question.objects.create(**values)
    for choice_data in question_data["choices"]:
        Choice.objects.create(question=question, **choice_data)
    return question


def discover(request):
    q = (request.GET.get("q") or "").strip()
    category = (request.GET.get("category") or "").strip()
    tag_slug = (request.GET.get("tag") or "").strip()
    sort = (request.GET.get("sort") or "popular").strip()
    if sort not in SORT_OPTIONS:
        sort = "popular"
    valid_categories = {value for value, _ in Quiz.CATEGORY_CHOICES}
    if category not in valid_categories:
        category = ""

    quizzes = (
        Quiz.objects.public()
        .select_related("author")
        .prefetch_related("tags", "questions")
        .annotate(num_questions=Count("questions", distinct=True))
    )

    if q:
        quizzes = quizzes.filter(
            Q(title__icontains=q)
            | Q(description__icontains=q)
            | Q(author__username__icontains=q)
            | Q(tags__name__icontains=q)
        ).distinct()

    if category and category != "all":
        quizzes = quizzes.filter(category=category)

    if tag_slug:
        quizzes = quizzes.filter(tags__slug=tag_slug)

    if sort == "new":
        quizzes = quizzes.order_by("-created_at")
    elif sort == "questions":
        quizzes = quizzes.order_by("-num_questions", "-plays_count")
    else:
        quizzes = quizzes.order_by("-plays_count", "-created_at")

    popular_tags = (
        Tag.objects.annotate(quiz_count=Count("quizzes", filter=Q(quizzes__visibility=Quiz.VISIBILITY_PUBLIC)))
        .filter(quiz_count__gt=0)
        .order_by("-quiz_count", "name")[:12]
    )

    return render(
        request,
        "quizzes/discover.html",
        {
            "quizzes": quizzes,
            "categories": Quiz.CATEGORY_CHOICES,
            "selected_category": category or "all",
            "selected_tag": tag_slug,
            "search_query": q,
            "sort": sort,
            "popular_tags": popular_tags,
        },
    )


def quiz_preview(request, pk):
    quiz = get_object_or_404(
        Quiz.objects.select_related("author").prefetch_related("tags", "questions__choices"),
        pk=pk,
    )
    if not quiz.can_view(request.user, request.session.session_key):
        raise Http404("Квиз не найден.")

    questions = list(quiz.questions.all())
    return render(
        request,
        "quizzes/preview.html",
        {
            "quiz": quiz,
            "questions": questions,
            "question_count": len(questions),
            "answer_count": max((q.choices.count() for q in questions), default=0),
            "can_edit": request.user.is_authenticated and quiz.can_edit(request.user),
        },
    )


def quiz_flashcards(request, pk):
    quiz = get_object_or_404(
        Quiz.objects.select_related("author").prefetch_related("questions__choices"),
        pk=pk,
    )
    if not quiz.can_play(request.user, request.session.session_key):
        raise Http404("Квиз не найден.")

    cards = []
    for question in quiz.questions.all():
        correct = [choice.text for choice in question.choices.all() if choice.is_correct]
        cards.append(
            {
                "id": question.id,
                "question": question.text,
                "answer": " / ".join(correct) or "Правильный вариант не задан.",
                "media_url": question.media_file.url if question.media_file else "",
                "media_is_video": bool(question.media_file) and question.media_is_video,
            }
        )
    return render(request, "quizzes/flashcards.html", {"quiz": quiz, "cards": cards})


def my_quizzes(request):
    if request.user.is_authenticated:
        quizzes = Quiz.objects.filter(author=request.user)
        attempts = Attempt.objects.filter(user=request.user)
    else:
        session_key = _ensure_session_key(request)
        quizzes = Quiz.objects.filter(owner_session_key=session_key)
        attempts = Attempt.objects.filter(session_key=session_key)

    quizzes = (
        quizzes.prefetch_related("tags", "questions")
        .annotate(num_questions=Count("questions", distinct=True))
        .order_by("-updated_at")
    )
    attempts = attempts.select_related("quiz").order_by("-completed_at")[:10]
    return render(request, "quizzes/my_quizzes.html", {"quizzes": quizzes, "attempts": attempts})


@login_required
def quiz_create(request):
    raw_questions = None
    if request.method == "POST":
        form = QuizForm(request.POST)
        raw_json = request.POST.get("questions_json")
        raw_questions = _safe_raw_questions(raw_json)
        questions_data, q_error = _parse_questions_payload(raw_json)
        if not form.is_valid() or q_error:
            _builder_errors(request, form, q_error)
        elif upload_error := _validate_question_uploads(request):
            messages.error(request, upload_error)
        else:
            with transaction.atomic():
                quiz = form.save(commit=False)
                if request.user.is_authenticated:
                    quiz.author = request.user
                else:
                    quiz.owner_session_key = _ensure_session_key(request)
                quiz.save()
                _sync_tags(quiz, form.cleaned_data.get("tags_input"))
                for q_item in questions_data:
                    _create_question(
                        quiz,
                        q_item,
                        uploaded_file=request.FILES.get(f"question_media_{q_item['order']}"),
                    )
            messages.success(request, f"Квиз «{quiz.title}» успешно создан!")
            return redirect("quizzes:my_quizzes")
    else:
        form = QuizForm(initial={"visibility": Quiz.VISIBILITY_PUBLIC})

    default_questions = [
        {
            "text": "",
            "time_limit": 20,
            "points": 1000,
            "choices": [
                {"text": "", "is_correct": True},
                {"text": "", "is_correct": False},
                {"text": "", "is_correct": False},
                {"text": "", "is_correct": False},
            ],
        }
    ]
    return render(
        request,
        "quizzes/builder.html",
        {
            "form": form,
            "questions_json": raw_questions or default_questions,
            "is_edit": False,
            "quiz": None,
            "reupload_notice": request.method == "POST" and bool(request.FILES),
        },
    )


@login_required
def quiz_edit(request, pk):
    quiz = get_object_or_404(Quiz, pk=pk)
    if not quiz.can_edit(request.user, request.session.session_key):
        return HttpResponseForbidden("Редактировать этот квиз может только его автор.")

    raw_questions = None
    if request.method == "POST":
        form = QuizForm(request.POST, instance=quiz)
        raw_json = request.POST.get("questions_json")
        raw_questions = _safe_raw_questions(raw_json)
        questions_data, q_error = _parse_questions_payload(raw_json)
        if not form.is_valid() or q_error:
            _builder_errors(request, form, q_error)
        elif upload_error := _validate_question_uploads(request):
            messages.error(request, upload_error)
        else:
            existing_media_by_url = {
                q.media_file.url: q.media_file
                for q in quiz.questions.order_by("order", "id")
                if q.media_file
            }
            with transaction.atomic():
                updated_quiz = form.save()
                _sync_tags(updated_quiz, form.cleaned_data.get("tags_input"))
                updated_quiz.questions.all().delete()
                for q_item in questions_data:
                    existing_media = existing_media_by_url.get(q_item["media_url"])
                    _create_question(
                        updated_quiz,
                        q_item,
                        uploaded_file=request.FILES.get(f"question_media_{q_item['order']}"),
                        existing_media=existing_media,
                    )
            messages.success(request, f"Квиз «{updated_quiz.title}» обновлён!")
            return redirect("quizzes:my_quizzes")
    else:
        initial_tags = ", ".join(quiz.tags.values_list("name", flat=True))
        form = QuizForm(instance=quiz, initial={"tags_input": initial_tags})

    serialized_questions = []
    for q in quiz.questions.prefetch_related("choices").all():
        serialized_questions.append(
            {
                "text": q.text,
                "time_limit": q.time_limit,
                "points": q.points,
                "media_url": q.media_file.url if q.media_file else "",
                "choices": [{"text": c.text, "is_correct": c.is_correct} for c in q.choices.all()],
            }
        )
    if not serialized_questions:
        serialized_questions = [
            {
                "text": "",
                "time_limit": 20,
                "points": 1000,
                "choices": [
                    {"text": "", "is_correct": True},
                    {"text": "", "is_correct": False},
                ],
            }
        ]
    if request.method == "POST" and raw_questions:
        serialized_questions = raw_questions

    return render(
        request,
        "quizzes/builder.html",
        {
            "form": form,
            "questions_json": serialized_questions,
            "is_edit": True,
            "quiz": quiz,
            "reupload_notice": request.method == "POST" and bool(request.FILES),
        },
    )


@login_required
def quiz_delete(request, pk):
    if request.method != "POST":
        return redirect("quizzes:my_quizzes")
    quiz = get_object_or_404(Quiz, pk=pk)
    if not quiz.can_edit(request.user, request.session.session_key):
        return HttpResponseForbidden("Удалить квиз может только автор.")
    title = quiz.title
    quiz.delete()
    messages.success(request, f"Квиз «{title}» удалён.")
    return redirect("quizzes:my_quizzes")


@login_required
def quiz_toggle_publish(request, pk):
    if request.method != "POST":
        return redirect("quizzes:my_quizzes")
    quiz = get_object_or_404(Quiz, pk=pk)
    if not quiz.can_edit(request.user, request.session.session_key):
        return HttpResponseForbidden("Изменять публикацию может только автор.")

    if quiz.visibility == Quiz.VISIBILITY_PUBLIC:
        quiz.visibility = Quiz.VISIBILITY_PRIVATE
        msg = f"Квиз «{quiz.title}» переведён в приватный режим."
    else:
        quiz.visibility = Quiz.VISIBILITY_PUBLIC
        msg = f"Квиз «{quiz.title}» опубликован в общем каталоге!"
    quiz.save(update_fields=["visibility", "updated_at"])
    messages.success(request, msg)
    return redirect("quizzes:my_quizzes")


@login_required
def quiz_clone(request, pk):
    if request.method != "POST":
        return redirect("quizzes:discover")
    source = get_object_or_404(Quiz.objects.prefetch_related("questions__choices", "tags"), pk=pk)
    if not source.can_view(request.user, request.session.session_key):
        raise Http404("Квиз не найден.")

    with transaction.atomic():
        cloned = Quiz.objects.create(
            title=f"{source.title} (копия)",
            description=source.description,
            cover_image_url=source.cover_image_url,
            category=source.category,
            visibility=Quiz.VISIBILITY_PRIVATE,
            author=request.user if request.user.is_authenticated else None,
            owner_session_key="" if request.user.is_authenticated else _ensure_session_key(request),
        )
        cloned.tags.set(source.tags.all())
        for q in source.questions.all():
            new_q = Question.objects.create(
                quiz=cloned,
                text=q.text,
                media_file=q.media_file,
                time_limit=q.time_limit,
                points=q.points,
                order=q.order,
            )
            for c in q.choices.all():
                Choice.objects.create(
                    question=new_q,
                    text=c.text,
                    is_correct=c.is_correct,
                    color_index=c.color_index,
                )
    messages.success(request, f"Копия «{cloned.title}» сохранена в ваших квизах.")
    return redirect("quizzes:quiz_edit", pk=cloned.pk)


def _play_session_key(quiz):
    return f"play_started_{quiz.pk}"


def quiz_play(request, pk):
    quiz = get_object_or_404(Quiz.objects.prefetch_related("questions__choices", "author"), pk=pk)
    if not quiz.can_play(request.user, request.session.session_key):
        return HttpResponseForbidden("Этот квиз приватный.")

    questions = list(quiz.questions.all())
    if not questions:
        messages.warning(request, "В этом квизе пока нет вопросов.")
        return redirect("quizzes:discover")

    if request.method == "POST":
        nickname = (request.POST.get("nickname") or "").strip()
        if not nickname:
            nickname = request.user.username if request.user.is_authenticated else "Гость"

        # Server-measured time since the quiz page was served (one-time use).
        server_elapsed_ms = None
        started_at = request.session.pop(_play_session_key(quiz), None)
        if isinstance(started_at, (int, float)):
            server_elapsed_ms = max(0, int((timezone.now().timestamp() - started_at) * 1000))

        entries = []
        for q in questions:
            selected_id = request.POST.get(f"question_{q.id}")
            chosen = None
            if selected_id and selected_id.isdigit():
                chosen = next((c for c in q.choices.all() if c.id == int(selected_id)), None)
            limit_ms = q.time_limit * 1000
            reported_ms = parse_elapsed_ms(request.POST.get(f"elapsed_ms_{q.id}"), q.time_limit)
            entries.append(
                {
                    "question": q,
                    "chosen": chosen,
                    "limit_ms": limit_ms,
                    # Missing/invalid time: assume the whole limit was used (50% minimum).
                    "claimed_ms": limit_ms if reported_ms is None else reported_ms,
                    # Only an explicitly reported time at/after the limit counts as too late.
                    "expired": reported_ms is not None and reported_ms >= limit_ms,
                    "answered": chosen is not None,
                }
            )
        credited_ms = apply_server_time_budget(entries, server_elapsed_ms)

        score = 0
        correct_count = 0
        review_items = []
        for entry, elapsed_ms in zip(entries, credited_ms):
            q = entry["question"]
            chosen = entry["chosen"]
            correct_choice = next((c for c in q.choices.all() if c.is_correct), None)
            is_right = bool(chosen and chosen.is_correct)
            points = 0
            if is_right and not entry["expired"]:
                points = calculate_credited_score(q.points, q.time_limit, elapsed_ms)
            if is_right:
                correct_count += 1
                score += points
            review_items.append(
                {
                    "question": q,
                    "chosen": chosen,
                    "correct": correct_choice,
                    "is_right": is_right,
                    "points": points,
                    "elapsed_seconds": round(elapsed_ms / 1000, 1) if chosen else None,
                }
            )

        Quiz.objects.filter(pk=quiz.pk).update(plays_count=F("plays_count") + 1)
        session_key = _ensure_session_key(request)
        attempt = Attempt.objects.create(
            quiz=quiz,
            user=request.user if request.user.is_authenticated else None,
            session_key=session_key if not request.user.is_authenticated else "",
            nickname=nickname[:80],
            score=score,
            correct_count=correct_count,
            total_questions=len(questions),
        )
        top_attempts = Attempt.objects.filter(quiz=quiz)[:10]
        return render(
            request,
            "quizzes/result.html",
            {
                "quiz": quiz,
                "attempt": attempt,
                "top_attempts": top_attempts,
                "review_items": review_items,
            },
        )

    request.session[_play_session_key(quiz)] = timezone.now().timestamp()
    default_nick = request.user.username if request.user.is_authenticated else ""
    return render(
        request,
        "quizzes/play.html",
        {
            "quiz": quiz,
            "questions": questions,
            "default_nick": default_nick,
        },
    )
