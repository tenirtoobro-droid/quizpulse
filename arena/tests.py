from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.contrib.staticfiles import finders
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from quizzes.models import Choice, Question, Quiz
from .models import AVATARS, DEFAULT_AVATAR, Player, PlayerAnswer, Room
from quizzes.scoring import calculate_speed_score

User = get_user_model()


def make_quiz(questions=2, visibility=Quiz.VISIBILITY_PUBLIC, author=None, time_limit=20, points=1000):
    quiz = Quiz.objects.create(title="Живая игра", visibility=visibility, author=author)
    for i in range(questions):
        question = Question.objects.create(
            quiz=quiz, text=f"Вопрос {i + 1}", order=i, time_limit=time_limit, points=points
        )
        for c in range(4):
            Choice.objects.create(question=question, text=f"Вариант {c + 1}", is_correct=c == 1, color_index=c)
    return quiz


def messages_of(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


class ScoreFormulaTests(TestCase):
    def test_millisecond_decay(self):
        self.assertEqual(calculate_speed_score(1000, 20, 0), 1000)          # instant: 100%
        self.assertEqual(calculate_speed_score(1000, 20, 10_000), 750)      # midpoint: 75%
        self.assertEqual(calculate_speed_score(1000, 20, 19_000), 525)      # 1 s left of 20 s
        self.assertEqual(calculate_speed_score(1000, 20, 19_999), 500)      # just before the end
        self.assertEqual(calculate_speed_score(1000, 20, 20_000), 0)        # expired
        self.assertEqual(calculate_speed_score(1000, 20, 99_000), 0)
        self.assertEqual(calculate_speed_score(1000, 20, -500), 1000)       # clamped to 0 ms
        self.assertEqual(calculate_speed_score(2000, 10, 5_000), 1500)      # configured points respected
        self.assertEqual(calculate_speed_score(1000, 0, 0), 0)

    def test_each_millisecond_counts(self):
        # 1000 points over 20 000 ms: every millisecond costs 0.025 points.
        self.assertEqual(calculate_speed_score(1000, 20, 40), 999)
        self.assertEqual(calculate_speed_score(1000, 20, 400), 990)
        self.assertGreater(calculate_speed_score(1000, 20, 1_000), calculate_speed_score(1000, 20, 1_100))


class ArenaBase(TestCase):
    def setUp(self):
        self.quiz = make_quiz()
        self.questions = list(self.quiz.questions.all())
        self.host = Client()
        self.host_user = User.objects.create_user("host", password="secret1")
        self.host.force_login(self.host_user)
        response = self.host.get(reverse("arena:host_quiz", args=[self.quiz.pk]))
        self.room = Room.objects.get()
        self.assertRedirects(response, reverse("arena:room_detail", args=[self.room.pin]))

    def join(self, nickname, client=None):
        client = client or Client()
        response = client.post(reverse("arena:join_room"), {"pin": self.room.pin, "nickname": nickname})
        return client, response

    def players(self, *names):
        clients = []
        for name in names:
            client, response = self.join(name)
            self.assertRedirects(response, reverse("arena:room_detail", args=[self.room.pin]))
            clients.append(client)
        return clients

    def start(self):
        return self.host.post(reverse("arena:start_room", args=[self.room.pin]))

    def status(self, client):
        response = client.get(reverse("arena:room_status", args=[self.room.pin]))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def answer(self, client, choice):
        return client.post(reverse("arena:submit_answer", args=[self.room.pin]), {"choice_id": choice.id})

    def advance(self, client=None, **data):
        return (client or self.host).post(reverse("arena:advance_round", args=[self.room.pin]), data)

    def correct(self, index):
        return self.questions[index].choices.get(is_correct=True)

    def wrong(self, index):
        return self.questions[index].choices.filter(is_correct=False).first()

    def shift_start(self, seconds):
        Room.objects.filter(pk=self.room.pk).update(question_started_at=timezone.now() - timedelta(seconds=seconds))


class HostingTests(TestCase):
    def test_cannot_host_quiz_without_questions(self):
        quiz = make_quiz(questions=0)
        response = self.client.get(reverse("arena:host_quiz", args=[quiz.pk]))
        self.assertRedirects(response, reverse("quizzes:quiz_preview", args=[quiz.pk]))
        self.assertIn("Добавьте хотя бы один вопрос перед запуском комнаты.", messages_of(response))
        self.assertFalse(Room.objects.exists())

    def test_guest_hosts_room_with_six_digit_pin(self):
        quiz = make_quiz()
        self.client.get(reverse("arena:host_quiz", args=[quiz.pk]))
        room = Room.objects.get()
        self.assertRegex(room.pin, r"^\d{6}$")
        self.assertIsNone(room.host)
        self.assertEqual(room.host_session_key, self.client.session.session_key)
        quiz.refresh_from_db()
        self.assertEqual(quiz.plays_count, 1)
        page = self.client.get(reverse("arena:room_detail", args=[room.pin]))
        self.assertTemplateUsed(page, "arena/waiting_room.html")
        self.assertContains(page, room.pin)
        self.assertContains(page, "Начать квиз")

    def test_cannot_host_private_quiz_of_another_user(self):
        quiz = make_quiz(visibility=Quiz.VISIBILITY_PRIVATE, author=User.objects.create_user("o", password="secret1"))
        self.assertEqual(self.client.get(reverse("arena:host_quiz", args=[quiz.pk])).status_code, 403)

    def test_unknown_room_404(self):
        self.assertEqual(self.client.get(reverse("arena:room_detail", args=["000000"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("arena:room_status", args=["000000"])).status_code, 404)


class LobbyTests(ArenaBase):
    def test_join_validation(self):
        url = reverse("arena:join_room")
        cases = [
            ({"pin": "", "nickname": "A"}, "Введите PIN-код комнаты."),
            ({"pin": "12ab56", "nickname": "A"}, "PIN-код должен состоять из 6 цифр."),
            ({"pin": "1234567", "nickname": "A"}, "PIN-код должен состоять из 6 цифр."),
            ({"pin": self.room.pin, "nickname": "   "}, "Введите никнейм, чтобы присоединиться к игре."),
            ({"pin": "999999" if self.room.pin != "999999" else "111111", "nickname": "A"}, "Комната не найдена или игра уже началась."),
        ]
        for data, message in cases:
            with self.subTest(data=data):
                response = Client().post(url, data)
                self.assertEqual(response.status_code, 200)
                self.assertIn(message, messages_of(response))
        self.assertFalse(Player.objects.exists())

    def test_join_with_spaces_in_pin(self):
        pin = f"{self.room.pin[:3]} {self.room.pin[3:]}"
        response = Client().post(reverse("arena:join_room"), {"pin": pin, "nickname": "  Лиса   Алиса "})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Player.objects.get().nickname, "Лиса Алиса")

    def test_join_page_prefills_pin(self):
        response = Client().get(reverse("arena:join_room") + f"?pin={self.room.pin}")
        self.assertContains(response, f'value="{self.room.pin}"')

    def test_duplicate_nickname_rejected(self):
        self.players("Пётр")
        _, response = self.join("пётр")
        self.assertIn("Этот никнейм уже занят в комнате. Выберите другой.", messages_of(response))
        self.assertEqual(Player.objects.count(), 1)

    def test_rejoin_from_same_browser_does_not_duplicate(self):
        (client,) = self.players("Анна")
        _, response = self.join("Анна 2", client=client)
        self.assertRedirects(response, reverse("arena:room_detail", args=[self.room.pin]))
        self.assertEqual(Player.objects.count(), 1)

    def test_host_cannot_join_as_player(self):
        _, response = self.join("Ведущий", client=self.host)
        self.assertIn("Ведущий управляет игрой и не входит в число игроков.", messages_of(response))
        self.assertFalse(Player.objects.exists())

    def test_cannot_join_after_start(self):
        self.players("Ранний")
        self.start()
        _, response = self.join("Поздний")
        self.assertIn("Комната не найдена или игра уже началась.", messages_of(response))
        self.assertEqual(Player.objects.count(), 1)

    def test_roster_polling(self):
        self.assertEqual(self.status(self.host)["players"], [])
        self.players("Аня", "Борис")
        data = self.status(Client())
        self.assertEqual(sorted(data["players"]), ["Аня", "Борис"])
        self.assertEqual(data["phase"], "waiting")
        self.assertFalse(data["started"])
        self.assertEqual({p["avatar"] for p in data["player_details"]}, {"rider"})
        details = data["player_details"][0]
        self.assertEqual(details["avatar_glyph"], "🏇")
        self.assertEqual(details["avatar_label"], "Всадник")
        self.assertTrue(self.status(self.host)["is_host"])

    def test_waiting_room_views(self):
        (player,) = self.players("Аня")
        host_page = self.host.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertContains(host_page, 'id="start-room-btn"')
        self.assertNotContains(host_page, 'id="avatar-form"')
        self.assertContains(host_page, 'class="qp-nav"')
        player_page = player.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertContains(player_page, 'id="avatar-form"')
        # All 20 round avatars are offered in the picker.
        self.assertEqual(player_page.content.decode().count('name="avatar"'), 20)
        self.assertContains(player_page, 'qp-avatar qp-avatar--tulpar qp-avatar--lg')
        self.assertContains(player_page, 'aria-label="Батыр в ак-калпаке"')
        self.assertNotContains(player_page, 'id="start-room-btn"')
        self.assertNotContains(player_page, 'class="qp-nav"')
        visitor_page = Client().get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertContains(visitor_page, "Вы пока не присоединились к игре.")
        self.assertContains(visitor_page, 'class="qp-nav"')

    def test_avatar_selection_before_start(self):
        (player,) = self.players("Аня")
        url = reverse("arena:update_avatar", args=[self.room.pin])
        player.post(url, {"avatar": "wolf"})
        self.assertEqual(Player.objects.get().avatar, "wolf")
        response = player.post(url, {"avatar": "🦊"})  # old emoji values are no longer valid
        self.assertIn("Выберите аватар из списка.", messages_of(response))
        self.assertEqual(Player.objects.get().avatar, "wolf")
        self.assertEqual(Client().post(url, {"avatar": "yak"}).status_code, 404)
        self.assertEqual(self.host.post(url, {"avatar": "yak"}).status_code, 404)
        self.assertEqual(player.get(url).status_code, 405)

    def test_avatar_locked_after_start(self):
        (player,) = self.players("Аня")
        self.start()
        response = player.post(reverse("arena:update_avatar", args=[self.room.pin]), {"avatar": "yak"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Player.objects.get().avatar, "rider")

    def test_only_host_can_start(self):
        (player,) = self.players("Аня")
        url = reverse("arena:start_room", args=[self.room.pin])
        self.assertEqual(player.post(url).status_code, 403)
        self.assertEqual(Client().post(url).status_code, 403)
        self.assertEqual(self.host.get(url).status_code, 405)
        self.room.refresh_from_db()
        self.assertFalse(self.room.is_started)

    def test_start_requires_a_player(self):
        response = self.start()
        self.assertIn("Дождитесь хотя бы одного игрока, чтобы начать квиз.", messages_of(response))
        self.room.refresh_from_db()
        self.assertFalse(self.room.is_started)

    def test_start_room(self):
        self.players("Аня")
        response = self.start()
        self.assertRedirects(response, reverse("arena:room_detail", args=[self.room.pin]), fetch_redirect_response=False)
        self.room.refresh_from_db()
        self.assertTrue(self.room.is_started)
        self.assertEqual(self.room.phase, Room.PHASE_QUESTION)
        self.assertEqual(self.room.current_question_index, 0)
        self.assertIsNotNone(self.room.question_started_at)
        # A second start does not reset the game.
        self.shift_start(5)
        self.start()
        self.room.refresh_from_db()
        self.assertLess(self.room.question_started_at, timezone.now() - timedelta(seconds=4))

    def test_guest_host_session(self):
        guest_host = Client()
        guest_host.get(reverse("arena:host_quiz", args=[self.quiz.pk]))
        room = Room.objects.exclude(pk=self.room.pk).get()
        Client().post(reverse("arena:join_room"), {"pin": room.pin, "nickname": "X"})
        guest_host.post(reverse("arena:start_room", args=[room.pin]))
        room.refresh_from_db()
        self.assertTrue(room.is_started)


class GameplayTests(ArenaBase):
    def setUp(self):
        super().setUp()
        self.p1, self.p2 = self.players("Аня", "Борис")
        self.start()

    def test_player_page_hides_navigation_and_has_tiles(self):
        page = self.p1.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertTemplateUsed(page, "arena/room.html")
        self.assertTrue(page.context["hide_navigation"])
        self.assertNotContains(page, 'class="qp-nav"')
        self.assertContains(page, 'class="qp-tile-shape"', count=4)
        for shape in ("▲", "◆", "●", "■"):
            self.assertContains(page, shape)
        self.assertContains(page, 'data-has-player="true"')
        self.assertNotContains(page, 'id="arena-end-question-form"')

    def test_host_page_is_moderator_view(self):
        page = self.host.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertFalse(page.context["hide_navigation"])
        self.assertContains(page, 'class="qp-nav"')
        self.assertContains(page, 'data-is-host="true"')
        self.assertContains(page, 'data-has-player="false"')
        self.assertContains(page, 'id="arena-end-question-form"')
        self.assertContains(page, 'id="arena-final-stats"')
        self.assertContains(page, 'aria-disabled="true"', count=4)

    def test_outsider_sees_game_started_message(self):
        page = Client().get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertContains(page, "Игра уже началась")

    def test_question_payload_hides_correct_answer(self):
        data = self.status(self.p1)
        self.assertEqual(data["phase"], "question")
        self.assertEqual(data["question"]["text"], "Вопрос 1")
        self.assertEqual(len(data["question"]["choices"]), 4)
        self.assertNotIn("is_correct", str(data["question"]))
        self.assertNotIn("round_results", data)
        self.assertLessEqual(data["seconds_remaining"], 20)
        self.assertTrue(data["is_player"])

    def test_host_cannot_answer(self):
        response = self.answer(self.host, self.correct(0))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"], "player_not_in_room")
        self.assertEqual(self.answer(Client(), self.correct(0)).status_code, 403)
        self.assertFalse(PlayerAnswer.objects.exists())

    def test_correct_answer_scores_by_speed(self):
        self.shift_start(5)
        response = self.answer(self.p1, self.correct(0))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["accepted"])
        self.assertTrue(data["is_correct"])
        self.assertTrue(860 <= data["score"] <= 875, data["score"])
        self.assertEqual(Player.objects.get(nickname="Аня").score, data["score"])
        answer = PlayerAnswer.objects.get()
        self.assertEqual(answer.elapsed_seconds, 5)

    def test_faster_player_gets_more_points(self):
        self.shift_start(2)
        fast = self.answer(self.p1, self.correct(0)).json()["score"]
        self.shift_start(12)
        slow = self.answer(self.p2, self.correct(0)).json()["score"]
        self.assertGreater(fast, slow)
        self.assertGreaterEqual(slow, 500)

    def test_server_measures_milliseconds(self):
        Room.objects.filter(pk=self.room.pk).update(
            question_started_at=timezone.now() - timedelta(milliseconds=10_000)
        )
        score = self.answer(self.p1, self.correct(0)).json()["score"]
        # 10.0 s of 20 s -> 750; a few ms of request time may shave off a point or two.
        self.assertTrue(745 <= score <= 750, score)

    def test_one_second_left_scores_about_525(self):
        Room.objects.filter(pk=self.room.pk).update(
            question_started_at=timezone.now() - timedelta(milliseconds=19_000)
        )
        score = self.answer(self.p1, self.correct(0)).json()["score"]
        self.assertTrue(520 <= score <= 525, score)

    def test_question_points_above_1000_are_used(self):
        Question.objects.filter(pk=self.questions[0].pk).update(points=2000)
        score = self.answer(self.p1, self.correct(0)).json()["score"]
        self.assertGreater(score, 1900)

    def test_wrong_answer_scores_zero(self):
        data = self.answer(self.p1, self.wrong(0)).json()
        self.assertEqual((data["score"], data["is_correct"]), (0, False))

    def test_duplicate_answer_rejected(self):
        self.answer(self.p1, self.wrong(0))
        response = self.answer(self.p1, self.correct(0))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "answer_already_submitted")
        self.assertEqual(PlayerAnswer.objects.count(), 1)
        self.assertEqual(Player.objects.get(nickname="Аня").score, 0)
        self.assertTrue(self.status(self.p1)["player_answered"])

    def test_late_answer_rejected_after_server_timer(self):
        self.shift_start(21)
        response = self.answer(self.p1, self.correct(0))
        self.assertEqual(response.status_code, 409)
        self.assertIn(response.json()["error"], ("answer_time_expired", "round_not_accepting_answers"))
        self.assertFalse(PlayerAnswer.objects.exists())
        self.room.refresh_from_db()
        self.assertEqual(self.room.phase, Room.PHASE_RESULTS)

    def test_invalid_choices(self):
        other_question_choice = self.correct(1)
        self.assertEqual(self.answer(self.p1, other_question_choice).status_code, 400)
        response = self.p1.post(reverse("arena:submit_answer", args=[self.room.pin]), {"choice_id": "abc"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.p1.get(reverse("arena:submit_answer", args=[self.room.pin])).status_code, 405)

    def test_round_ends_when_everyone_answered(self):
        self.answer(self.p1, self.correct(0))
        self.assertEqual(self.status(self.host)["phase"], "question")
        host_view = self.status(self.host)
        self.assertEqual(host_view["players_answered"], 1)
        self.assertEqual(sum(p["answered"] for p in host_view["player_details"]), 1)
        response = self.answer(self.p2, self.wrong(0))
        self.assertEqual(response.json()["phase"], "results")
        data = self.status(self.p2)
        self.assertEqual(data["phase"], "results")
        votes = {v["text"]: v for v in data["round_results"]["votes"]}
        self.assertEqual(votes["Вариант 2"]["count"], 1)
        self.assertTrue(votes["Вариант 2"]["is_correct"])
        self.assertEqual(votes["Вариант 1"]["count"], 1)
        self.assertEqual(data["round_results"]["correct_choice_id"], self.correct(0).id)
        self.assertEqual(data["player_result"]["is_correct"], False)
        self.assertEqual(data["player_result"]["rank"], 2)
        p1_result = self.status(self.p1)["player_result"]
        self.assertTrue(p1_result["is_correct"])
        self.assertEqual(p1_result["rank"], 1)
        self.assertNotIn("player_result", self.status(self.host))

    def test_round_ends_when_timer_expires(self):
        self.answer(self.p1, self.correct(0))
        self.shift_start(25)
        data = self.status(self.p2)
        self.assertEqual(data["phase"], "results")
        self.assertFalse(data["player_result"]["answered"])

    def test_only_host_advances(self):
        self.shift_start(25)
        self.assertEqual(self.advance(self.p1).status_code, 403)
        self.assertEqual(self.advance(Client()).status_code, 403)
        self.room.refresh_from_db()
        self.assertEqual(self.room.current_question_index, 0)

    def test_host_can_end_question_early(self):
        self.advance(phase="question", question_index="0")
        self.room.refresh_from_db()
        self.assertEqual(self.room.phase, Room.PHASE_RESULTS)
        self.assertEqual(self.answer(self.p1, self.correct(0)).status_code, 409)

    def test_stale_double_click_does_not_skip_question(self):
        self.shift_start(25)
        self.advance(phase="results", question_index="0")
        self.advance(phase="results", question_index="0")  # repeated click
        self.room.refresh_from_db()
        self.assertEqual(self.room.current_question_index, 1)
        self.assertEqual(self.room.phase, Room.PHASE_QUESTION)

    def test_full_game_to_podium(self):
        _, late = self.join("Опоздавший")
        self.assertIn("Комната не найдена или игра уже началась.", messages_of(late))
        # Question 1: Аня fast & correct, Борис wrong.
        self.shift_start(1)
        self.answer(self.p1, self.correct(0))
        self.answer(self.p2, self.wrong(0))
        self.assertEqual(self.status(self.host)["phase"], "results")
        self.advance(phase="results", question_index="0")
        self.room.refresh_from_db()
        self.assertEqual((self.room.current_question_index, self.room.phase), (1, Room.PHASE_QUESTION))
        data = self.status(self.p1)
        self.assertEqual(data["question"]["text"], "Вопрос 2")
        self.assertFalse(data["player_answered"])
        # Question 2: Борис correct, Аня never answers.
        self.shift_start(15)
        self.answer(self.p2, self.correct(1))
        self.shift_start(30)
        self.assertEqual(self.status(self.p1)["phase"], "results")
        page = self.host.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertContains(page, "Показать итоги игры")
        self.advance(phase="results", question_index="1")
        self.room.refresh_from_db()
        self.assertEqual(self.room.phase, Room.PHASE_FINISHED)
        self.assertFalse(self.room.is_active)

        host_final = self.status(self.host)
        self.assertEqual(host_final["phase"], "finished")
        podium = host_final["podium"]
        self.assertEqual([p["rank"] for p in podium], [1, 2])
        self.assertEqual(podium[0]["nickname"], "Аня")
        standings = {row["nickname"]: row for row in host_final["standings"]}
        self.assertEqual(standings["Аня"]["correct_count"], 1)
        self.assertEqual(standings["Аня"]["unanswered_count"], 1)
        self.assertEqual(standings["Аня"]["wrong_count"], 0)
        self.assertEqual(standings["Борис"]["wrong_count"], 1)
        self.assertEqual(standings["Борис"]["accuracy"], 50)
        self.assertIsNotNone(standings["Борис"]["avg_time"])

        player_final = self.status(self.p2)
        self.assertIn("podium", player_final)
        self.assertNotIn("standings", player_final)  # detailed stats are host-only
        self.assertEqual(player_final["player_result"]["rank"], 2)

        finished_page = self.p1.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertFalse(finished_page.context["hide_navigation"])
        # The finished room cannot be advanced, joined or answered any more.
        self.assertEqual(self.advance().status_code, 404)
        self.assertEqual(self.answer(self.p1, self.correct(1)).status_code, 404)

    def test_podium_is_top_three(self):
        room = Room.objects.create(quiz=self.quiz, host=self.host_user, is_started=True, phase=Room.PHASE_FINISHED)
        for i, score in enumerate([100, 400, 300, 200, 50]):
            Player.objects.create(room=room, nickname=f"P{i}", score=score)
        data = self.host.get(reverse("arena:room_status", args=[room.pin])).json()
        self.assertEqual([p["score"] for p in data["podium"]], [400, 300, 200])
        self.assertEqual(len(data["standings"]), 5)


class ResponsiveCssTests(TestCase):
    def test_mobile_rules_for_game_screens(self):
        css = open(finders.find("quizzes/style.css"), encoding="utf-8").read()
        mobile = css.split("/* ---------- Mobile ---------- */", 1)[1]
        self.assertIn("@media (max-width: 640px)", mobile)
        for selector in (".arena-choice-grid", ".arena-vote-chart", ".arena-podium", ".arena-stats-table td::before"):
            self.assertIn(selector, mobile)
        self.assertIn(".tile-0", css)
        self.assertIn(".qp-choice-tile.selected", css)


class AvatarTests(ArenaBase):
    def test_twenty_unique_round_avatars(self):
        self.assertEqual(len(AVATARS), 20)
        self.assertEqual(len({key for key, _, _ in AVATARS}), 20)
        self.assertEqual(len(Player.AVATAR_CHOICES), 20)
        self.assertEqual(DEFAULT_AVATAR, "rider")
        keys = {key for key, _, _ in AVATARS}
        self.assertTrue({"kalpak", "yurt", "eagle", "irbis", "knight", "dragon", "cyber"} <= keys)
        css = open(finders.find("quizzes/style.css"), encoding="utf-8").read()
        for key in keys:
            self.assertIn(f".qp-avatar--{key}", css)

    def test_migration_maps_old_emoji(self):
        import importlib
        from types import SimpleNamespace

        migration = importlib.import_module("arena.migrations.0002_twenty_round_avatars")
        room = Room.objects.get()
        for i, emoji in enumerate(["🚀", "🦊", "🐼", "💀"]):
            Player.objects.create(room=room, nickname=f"P{i}", avatar=emoji)
        apps = SimpleNamespace(get_model=lambda app, model: Player)
        migration.forwards(apps, None)
        self.assertEqual(
            dict(Player.objects.values_list("nickname", "avatar")),
            {"P0": "rider", "P1": "wolf", "P2": "yak", "P3": "rider"},
        )

    def test_podium_and_standings_carry_avatar(self):
        room = Room.objects.create(quiz=self.quiz, host=self.host_user, is_started=True, phase=Room.PHASE_FINISHED)
        Player.objects.create(room=room, nickname="Каныкей", score=900, avatar="princess")
        Player.objects.create(room=room, nickname="Азамат", score=500, avatar="kalpak")
        data = self.host.get(reverse("arena:room_status", args=[room.pin])).json()
        first, second = data["podium"]
        self.assertEqual((first["avatar"], first["avatar_glyph"], first["avatar_label"]), ("princess", "👸", "Ханыша"))
        self.assertEqual(second["avatar"], "kalpak")
        self.assertEqual(second["avatar_label"], "Батыр в ак-калпаке")
        self.assertEqual(data["standings"][0]["avatar"], "princess")

    def test_nomad_roleplay_labels(self):
        (player,) = self.players("Аня")
        lobby = self.host.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertContains(lobby, '<span class="qp-only-nomad">👑 Вы — Каган</span>')
        self.assertContains(lobby, "Воины и послы Кагана")
        self.start()
        room_page = player.get(reverse("arena:room_detail", args=[self.room.pin]))
        for label in ("Правая рука Кагана", "Левая рука Кагана", "Советник Кагана", "Приближённые Кагана"):
            self.assertContains(room_page, label)
        self.assertContains(room_page, "Воин Кагана")
        host_page = self.host.get(reverse("arena:room_detail", args=[self.room.pin]))
        self.assertContains(host_page, '<span class="qp-only-nomad">👑 Каган</span>')

    def test_guest_can_join_by_pin(self):
        guest = Client()
        self.assertEqual(guest.get(reverse("arena:join_room")).status_code, 200)
        _, response = self.join("Гость", guest)
        self.assertRedirects(response, reverse("arena:room_detail", args=[self.room.pin]))
        self.assertEqual(guest.get(reverse("arena:room_detail", args=[self.room.pin])).status_code, 200)
