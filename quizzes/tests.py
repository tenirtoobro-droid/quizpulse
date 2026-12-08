import json
import shutil
import tempfile
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Attempt, Choice, Question, Quiz, Tag
from .scoring import (
    MIN_TIME_LIMIT_MESSAGE,
    apply_server_time_budget,
    calculate_credited_score,
    clamp_time_limit,
    parse_elapsed_ms,
)
from .views import MAX_QUESTIONS, _parse_questions_payload

User = get_user_model()

TEMP_MEDIA = tempfile.mkdtemp(prefix="quizpulse-test-media-")
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def q(text, choices=None, correct=0, **extra):
    choices = choices if choices is not None else ["A", "B", "C", "D"]
    data = {
        "text": text,
        "time_limit": 20,
        "points": 1000,
        "choices": [{"text": c, "is_correct": i == correct} for i, c in enumerate(choices)],
    }
    data.update(extra)
    return data


def make_quiz(title="Квиз", author=None, visibility=Quiz.VISIBILITY_PUBLIC, questions=2, **extra):
    quiz = Quiz.objects.create(title=title, author=author, visibility=visibility, **extra)
    for i in range(questions):
        question = Question.objects.create(quiz=quiz, text=f"Вопрос {i + 1}", order=i, time_limit=20, points=1000)
        for c in range(4):
            Choice.objects.create(question=question, text=f"Ответ {i + 1}.{c + 1}", is_correct=c == 0, color_index=c)
    return quiz


def messages_of(response):
    return [str(m) for m in get_messages(response.wsgi_request)]


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class MediaTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def png(self, name="pic.png"):
        return SimpleUploadedFile(name, PNG_BYTES, content_type="image/png")


class ParsePayloadTests(TestCase):
    def test_valid_payload_is_normalized(self):
        raw = json.dumps([q("  Hello  ", ["  a ", "", "b", "c", "extra"], correct=2, time_limit=999, points=1)])
        parsed, error = _parse_questions_payload(raw)
        self.assertEqual(error, "")
        item = parsed[0]
        self.assertEqual(item["text"], "Hello")
        self.assertEqual(item["time_limit"], 120)
        self.assertEqual(item["points"], 100)
        # Empty choices are skipped, at most 4 are read, colors keep their original slot.
        self.assertEqual([c["text"] for c in item["choices"]], ["a", "b", "c"])
        self.assertEqual([c["color_index"] for c in item["choices"]], [0, 2, 3])
        self.assertEqual([c["is_correct"] for c in item["choices"]], [False, True, False])

    def test_time_limit_minimum_is_seven_seconds(self):
        for raw, expected in ((1, 7), (5, 7), (6, 7), (7, 7), (8, 8), (120, 120), (500, 120)):
            with self.subTest(raw=raw):
                parsed, _ = _parse_questions_payload(json.dumps([q("Q", time_limit=raw)]))
                self.assertEqual(parsed[0]["time_limit"], expected)
        self.assertEqual(clamp_time_limit("abc"), 20)
        self.assertEqual(MIN_TIME_LIMIT_MESSAGE, "Минимальное время на вопрос — 7 секунд.")

    def test_invalid_numbers_fall_back_to_defaults(self):
        parsed, _ = _parse_questions_payload(json.dumps([q("Q", time_limit="abc", points=None)]))
        self.assertEqual((parsed[0]["time_limit"], parsed[0]["points"]), (20, 1000))

    def test_only_one_correct_answer_is_kept(self):
        data = q("Q", ["a", "b"])
        data["choices"][1]["is_correct"] = True
        parsed, _ = _parse_questions_payload(json.dumps([data]))
        self.assertEqual([c["is_correct"] for c in parsed[0]["choices"]], [True, False])

    def test_error_messages(self):
        cases = [
            ("not json", "некорректный JSON"),
            ("[]", "Добавьте хотя бы один вопрос."),
            ("{}", "Добавьте хотя бы один вопрос."),
            (json.dumps(["str"]), "Вопрос #1 имеет неверный формат."),
            (json.dumps([q("ok"), q("   ")]), "Вопрос #2: введите текст вопроса."),
            (json.dumps([q("ok"), q("ok"), q("x", ["only"])]), "Вопрос #3: заполните минимум 2 варианта ответа."),
            (json.dumps([q("x", ["", "a", "b"], correct=0)]), "Вопрос #1: отметьте правильный ответ"),
            (json.dumps([q(f"q{i}") for i in range(MAX_QUESTIONS + 1)]), "не больше"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw[:40]):
                parsed, error = _parse_questions_payload(raw)
                self.assertEqual(parsed, [])
                self.assertIn(expected, error)


class BuilderCreateTests(MediaTestCase):
    url = reverse("quizzes:quiz_create")

    def setUp(self):
        self.builder = User.objects.create_user("builder", password="secret1")
        self.client.force_login(self.builder)

    def post(self, questions, files=None, **fields):
        data = {"title": "Мой квиз", "category": "general", "visibility": "public", "tags_input": ""}
        data.update(fields)
        data["questions_json"] = questions if isinstance(questions, str) else json.dumps(questions)
        if files:
            data.update(files)
        return self.client.post(self.url, data)

    def test_builder_time_input_minimum(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'id="q-time-limit" min="7" max="120"')
        self.assertContains(response, "Минимальное время на вопрос — 7 секунд.")

    def test_saved_question_below_minimum_is_clamped(self):
        self.post([q("Быстрый", time_limit=3)])
        self.assertEqual(Question.objects.get().time_limit, 7)

    def test_builder_page_renders(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Конструктор квиза")
        self.assertContains(response, 'id="initial-questions"')
        self.assertContains(response, "Импорт JSON")
        self.assertContains(response, "Экспорт JSON")
        self.assertContains(response, 'id="move-up-btn"')

    def test_creates_quiz_with_tags(self):
        response = self.post([q("Первый"), q("Второй", ["да", "нет"], correct=1)], tags_input="Python, #web, python, ")
        self.assertRedirects(response, reverse("quizzes:my_quizzes"))
        quiz = Quiz.objects.get()
        self.assertEqual(quiz.author, self.builder)
        self.assertEqual(sorted(quiz.tags.values_list("name", flat=True)), ["python", "web"])
        questions = list(quiz.questions.all())
        self.assertEqual([x.text for x in questions], ["Первый", "Второй"])
        self.assertEqual(questions[1].choices.get(is_correct=True).text, "нет")

    def test_user_creates_quiz(self):
        user = User.objects.create_user("author", password="secret1")
        self.client.force_login(user)
        self.post([q("Q")])
        self.assertEqual(Quiz.objects.get().author, user)

    def test_missing_question_text_preserves_input(self):
        response = self.post([q("Сохранённый вопрос", ["Альфа", "Бета"]), q("")])
        self.assertEqual(response.status_code, 200)
        self.assertIn("Вопрос #2: введите текст вопроса.", messages_of(response))
        self.assertContains(response, "Вопрос #2: введите текст вопроса.")
        initial = response.context["questions_json"]
        self.assertEqual(initial[0]["text"], "Сохранённый вопрос")
        self.assertEqual([c["text"] for c in initial[0]["choices"]], ["Альфа", "Бета"])
        # json_script escapes non-ASCII characters as \uXXXX.
        self.assertContains(response, json.dumps("Сохранённый вопрос")[1:-1])
        self.assertFalse(Quiz.objects.exists())

    def test_too_few_choices(self):
        response = self.post([q("Q", ["Один", "", "  "])])
        self.assertIn("Вопрос #1: заполните минимум 2 варианта ответа.", messages_of(response))
        self.assertFalse(Quiz.objects.exists())

    def test_correct_answer_must_be_filled(self):
        response = self.post([q("Q", ["", "a", "b"], correct=0)])
        self.assertIn("Вопрос #1: отметьте правильный ответ среди заполненных вариантов.", messages_of(response))

    def test_quiz_form_and_question_errors_reported_together(self):
        response = self.post([q("")], title="")
        msgs = messages_of(response)
        self.assertIn("Проверьте поля квиза — исправьте ошибки, отмеченные ниже.", msgs)
        self.assertIn("Вопрос #1: введите текст вопроса.", msgs)
        self.assertContains(response, "Введите название квиза.")
        self.assertEqual(response.context["questions_json"][0]["text"], "")

    def test_invalid_cover_url(self):
        response = self.post([q("Q")], cover_image_url="javascript:alert(1)")
        self.assertContains(response, "Укажите корректную ссылку")
        self.assertEqual(response.context["questions_json"][0]["text"], "Q")

    def test_invalid_json(self):
        response = self.post("{broken")
        self.assertIn("Ошибка чтения списка вопросов (некорректный JSON).", messages_of(response))
        self.assertEqual(response.status_code, 200)

    def test_image_upload_per_question(self):
        response = self.post([q("Без медиа"), q("С картинкой")], files={"question_media_1": self.png()})
        self.assertEqual(response.status_code, 302)
        first, second = Quiz.objects.get().questions.all()
        self.assertFalse(first.media_file)
        self.assertTrue(second.media_file.name.startswith("question_media/"))
        self.assertFalse(second.media_is_video)
        served = self.client.get(second.media_file.url)
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served["Content-Type"], "image/png")
        self.assertEqual(served["X-Content-Type-Options"], "nosniff")

    def test_video_upload(self):
        video = SimpleUploadedFile("clip.MP4", b"\x00\x00\x00\x18ftypmp42", content_type="video/mp4")
        self.post([q("Видео")], files={"question_media_0": video})
        self.assertTrue(Question.objects.get().media_is_video)

    def test_bad_extension_rejected_with_question_number(self):
        bad = SimpleUploadedFile("virus.exe", b"MZ", content_type="application/octet-stream")
        response = self.post([q("A"), q("B")], files={"question_media_1": bad})
        msgs = messages_of(response)
        self.assertTrue(any(m.startswith("Вопрос #2: Разрешены изображения") and "virus.exe" in m for m in msgs), msgs)
        self.assertFalse(Quiz.objects.exists())
        self.assertTrue(response.context["reupload_notice"])
        self.assertContains(response, "выберите медиафайлы для новых вопросов ещё раз")

    def test_too_large_file_rejected(self):
        with mock.patch("quizzes.models.QUESTION_MEDIA_MAX_BYTES", 10):
            response = self.post([q("A")], files={"question_media_0": self.png()})
        self.assertTrue(any("не должен превышать 50 МБ" in m for m in messages_of(response)))
        self.assertFalse(Quiz.objects.exists())

    def test_media_route_rejects_traversal(self):
        self.assertEqual(self.client.get("/media/question_media/../../manage.py").status_code, 404)
        self.assertEqual(self.client.get("/media/question_media/missing.png").status_code, 404)


class BuilderEditTests(MediaTestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="secret1")
        self.client.force_login(self.owner)
        self.client.post(
            reverse("quizzes:quiz_create"),
            {
                "title": "Медиа квиз",
                "category": "general",
                "visibility": "public",
                "tags_input": "media",
                "questions_json": json.dumps([q("Q1"), q("Q2"), q("Q3")]),
                "question_media_0": self.png("one.png"),
                "question_media_2": self.png("three.png"),
            },
        )
        self.quiz = Quiz.objects.get()
        self.url = reverse("quizzes:quiz_edit", args=[self.quiz.pk])

    def current(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.context["questions_json"]

    def save(self, questions, files=None):
        data = {
            "title": "Медиа квиз",
            "category": "general",
            "visibility": "public",
            "tags_input": "media",
            "questions_json": json.dumps(questions),
        }
        data.update(files or {})
        return self.client.post(self.url, data)

    def media_map(self):
        return {x.text: x.media_file.name for x in self.quiz.questions.all()}

    def test_edit_page_contains_existing_data(self):
        data = self.current()
        self.assertEqual([x["text"] for x in data], ["Q1", "Q2", "Q3"])
        self.assertTrue(data[0]["media_url"])
        self.assertEqual(data[1]["media_url"], "")
        response = self.client.get(self.url)
        self.assertContains(response, 'value="media"')

    def test_media_preserved_on_simple_edit(self):
        before = self.media_map()
        data = self.current()
        data[1]["text"] = "Q2 changed"
        self.assertEqual(self.save(data).status_code, 302)
        after = self.media_map()
        self.assertEqual(after["Q1"], before["Q1"])
        self.assertEqual(after["Q3"], before["Q3"])
        self.assertEqual(after["Q2 changed"], "")

    def test_media_follows_reordered_questions(self):
        before = self.media_map()
        data = self.current()
        data = [data[2], data[0], data[1]]
        self.save(data)
        questions = list(self.quiz.questions.all())
        self.assertEqual([x.text for x in questions], ["Q3", "Q1", "Q2"])
        self.assertEqual([x.order for x in questions], [0, 1, 2])
        self.assertEqual(questions[0].media_file.name, before["Q3"])
        self.assertEqual(questions[1].media_file.name, before["Q1"])
        self.assertFalse(questions[2].media_file)

    def test_deleting_other_question_keeps_media(self):
        before = self.media_map()
        data = self.current()
        del data[1]
        self.save(data)
        self.assertEqual(self.media_map(), {"Q1": before["Q1"], "Q3": before["Q3"]})

    def test_remove_media(self):
        data = self.current()
        data[0]["remove_media"] = True
        data[0]["media_url"] = ""
        self.save(data)
        self.assertFalse(self.quiz.questions.get(text="Q1").media_file)

    def test_upload_replaces_media_at_new_position(self):
        before = self.media_map()
        data = self.current()
        data = [data[1], data[0], data[2]]
        self.save(data, files={"question_media_0": self.png("new.png")})
        media = self.media_map()
        self.assertIn("new", media["Q2"])
        self.assertEqual(media["Q1"], before["Q1"])

    def test_forged_media_url_is_ignored(self):
        data = self.current()
        data[1]["media_url"] = "/media/question_media/../../db.sqlite3"
        self.save(data)
        self.assertEqual(self.media_map()["Q2"], "")

    def test_validation_error_on_edit_keeps_posted_questions(self):
        data = self.current()
        data.append(q("Новый", ["только один"]))
        response = self.save(data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Вопрос #4: заполните минимум 2 варианта ответа.", messages_of(response))
        self.assertEqual(len(response.context["questions_json"]), 4)
        self.assertEqual(response.context["questions_json"][3]["text"], "Новый")
        self.assertEqual(self.quiz.questions.count(), 3)  # nothing saved

    def test_other_user_cannot_edit(self):
        intruder = Client()
        intruder.force_login(User.objects.create_user("intruder", password="secret1"))
        self.assertEqual(intruder.get(self.url).status_code, 403)
        response = intruder.post(self.url, {"title": "hacked", "questions_json": json.dumps([q("x")])})
        self.assertEqual(response.status_code, 403)
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.title, "Медиа квиз")

    def test_guest_cannot_edit_users_quiz(self):
        response = Client().get(self.url)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={self.url}", fetch_redirect_response=False)

    def test_superuser_can_edit(self):
        admin = Client()
        admin.force_login(User.objects.create_superuser("root", password="secret1"))
        self.assertEqual(admin.get(self.url).status_code, 200)

    def test_missing_quiz_404(self):
        self.assertEqual(self.client.get(reverse("quizzes:quiz_edit", args=[999999])).status_code, 404)


class QuizManagementTests(MediaTestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="secret1")
        self.other = User.objects.create_user("other", password="secret1")
        self.owner_client = Client()
        self.owner_client.force_login(self.owner)
        self.other_client = Client()
        self.other_client.force_login(self.other)
        self.quiz = make_quiz("Публичный", author=self.owner)
        self.quiz.tags.add(Tag.objects.create(name="sql"))
        first = self.quiz.questions.first()
        first.media_file = SimpleUploadedFile("shared.png", PNG_BYTES)
        first.save()

    def test_toggle_publish(self):
        url = reverse("quizzes:quiz_toggle_publish", args=[self.quiz.pk])
        self.owner_client.post(url)
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.visibility, Quiz.VISIBILITY_PRIVATE)
        self.assertNotContains(Client().get(reverse("quizzes:discover")), "Публичный")
        self.owner_client.post(url)
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.visibility, Quiz.VISIBILITY_PUBLIC)

    def test_toggle_publish_requires_owner_and_post(self):
        url = reverse("quizzes:quiz_toggle_publish", args=[self.quiz.pk])
        self.assertEqual(self.other_client.post(url).status_code, 403)
        self.owner_client.get(url)
        self.quiz.refresh_from_db()
        self.assertTrue(self.quiz.is_public)

    def test_delete(self):
        url = reverse("quizzes:quiz_delete", args=[self.quiz.pk])
        self.assertEqual(self.other_client.post(url).status_code, 403)
        guest_response = Client().post(url)
        self.assertEqual(guest_response.status_code, 302)
        self.assertTrue(guest_response["Location"].startswith(reverse("accounts:login")))
        self.owner_client.get(url)  # GET does nothing
        self.assertTrue(Quiz.objects.filter(pk=self.quiz.pk).exists())
        response = self.owner_client.post(url)
        self.assertRedirects(response, reverse("quizzes:my_quizzes"))
        self.assertFalse(Quiz.objects.filter(pk=self.quiz.pk).exists())
        self.assertEqual(self.owner_client.post(url).status_code, 404)

    def test_clone_public_quiz(self):
        response = self.other_client.post(reverse("quizzes:quiz_clone", args=[self.quiz.pk]))
        clone = Quiz.objects.exclude(pk=self.quiz.pk).get()
        self.assertRedirects(response, reverse("quizzes:quiz_edit", args=[clone.pk]))
        self.assertEqual(clone.title, "Публичный (копия)")
        self.assertEqual(clone.author, self.other)
        self.assertEqual(clone.visibility, Quiz.VISIBILITY_PRIVATE)
        self.assertEqual(list(clone.tags.values_list("name", flat=True)), ["sql"])
        self.assertEqual(clone.questions.count(), 2)
        self.assertEqual(clone.questions.first().media_file.name, self.quiz.questions.first().media_file.name)
        self.assertEqual(Choice.objects.filter(question__quiz=clone, is_correct=True).count(), 2)
        # Editing the copy does not touch the original.
        self.assertEqual(self.quiz.questions.count(), 2)

    def test_guest_clone_requires_login(self):
        url = reverse("quizzes:quiz_clone", args=[self.quiz.pk])
        response = Client().post(url)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={url}", fetch_redirect_response=False)
        self.assertEqual(Quiz.objects.count(), 1)

    def test_clone_private_quiz_of_other_user_404(self):
        self.quiz.visibility = Quiz.VISIBILITY_PRIVATE
        self.quiz.save()
        self.assertEqual(self.other_client.post(reverse("quizzes:quiz_clone", args=[self.quiz.pk])).status_code, 404)

    def test_clone_get_redirects(self):
        response = self.other_client.get(reverse("quizzes:quiz_clone", args=[self.quiz.pk]))
        self.assertRedirects(response, reverse("quizzes:discover"))
        self.assertEqual(Quiz.objects.count(), 1)

    def test_private_quiz_access(self):
        self.quiz.visibility = Quiz.VISIBILITY_PRIVATE
        self.quiz.save()
        preview = reverse("quizzes:quiz_preview", args=[self.quiz.pk])
        self.assertEqual(self.other_client.get(preview).status_code, 404)
        self.assertEqual(self.other_client.get(reverse("quizzes:quiz_flashcards", args=[self.quiz.pk])).status_code, 404)
        self.assertEqual(self.other_client.get(reverse("quizzes:quiz_play", args=[self.quiz.pk])).status_code, 403)
        self.assertEqual(self.owner_client.get(preview).status_code, 200)

    def test_preview_shows_edit_only_for_owner(self):
        preview = reverse("quizzes:quiz_preview", args=[self.quiz.pk])
        edit = reverse("quizzes:quiz_edit", args=[self.quiz.pk])
        self.assertContains(self.owner_client.get(preview), edit)
        self.assertNotContains(self.other_client.get(preview), edit)

    def test_my_quizzes_lists_only_own(self):
        make_quiz("Чужой", author=self.other)
        response = self.owner_client.get(reverse("quizzes:my_quizzes"))
        self.assertContains(response, "Публичный")
        self.assertNotContains(response, "Чужой")

    def test_my_quizzes_for_guest(self):
        guest = Client()
        response = guest.get(reverse("quizzes:my_quizzes"))
        self.assertContains(response, "У вас пока нет своих квизов")


class DiscoverTests(TestCase):
    url = reverse("quizzes:discover")

    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user("ivan_dev", password="secret1")
        cls.python = make_quiz(
            "Python 100% основы", author=cls.author, category="programming", questions=3, plays_count=5,
            description="Списки и словари",
        )
        cls.sql = make_quiz("SQL_JOIN и индексы", category="databases", questions=1, plays_count=50)
        cls.quote = make_quiz("Что такое O'Reilly?", category="general", questions=2, plays_count=1)
        cls.private = make_quiz("Секретный python", visibility=Quiz.VISIBILITY_PRIVATE)
        cls.tag = Tag.objects.create(name="c++")
        cls.python.tags.add(cls.tag, Tag.objects.create(name="python"))
        cls.private.tags.add(cls.tag)

    def titles(self, **params):
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        return [x.title for x in response.context["quizzes"]]

    def test_lists_only_public(self):
        titles = self.titles()
        self.assertEqual(len(titles), 3)
        self.assertNotIn("Секретный python", titles)

    def test_search_title_description_author_tag(self):
        self.assertEqual(self.titles(q="python"), ["Python 100% основы"])
        self.assertEqual(self.titles(q="словари"), ["Python 100% основы"])
        self.assertEqual(self.titles(q="IVAN"), ["Python 100% основы"])
        self.assertEqual(self.titles(q="c++"), ["Python 100% основы"])

    def test_search_special_characters(self):
        self.assertEqual(self.titles(q="100%"), ["Python 100% основы"])
        self.assertEqual(self.titles(q="%"), ["Python 100% основы"])
        self.assertEqual(self.titles(q="_JOIN"), ["SQL_JOIN и индексы"])
        self.assertEqual(self.titles(q="O'Reilly"), ["Что такое O'Reilly?"])
        self.assertEqual(self.titles(q="\\"), [])
        self.assertEqual(self.titles(q="  "), self.titles())

    def test_search_query_is_escaped_in_html(self):
        response = self.client.get(self.url, {"q": '"><script>alert(1)</script>'})
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;")
        self.assertContains(response, "Квизы не найдены")

    def test_category_filter(self):
        self.assertEqual(self.titles(category="databases"), ["SQL_JOIN и индексы"])
        self.assertEqual(len(self.titles(category="all")), 3)
        self.assertEqual(len(self.titles(category="does-not-exist")), 3)

    def test_tag_filter(self):
        self.assertEqual(self.titles(tag=self.tag.slug), ["Python 100% основы"])
        self.assertEqual(self.titles(tag="unknown"), [])

    def test_combined_filters_have_no_duplicates(self):
        self.assertEqual(self.titles(q="p", tag=self.tag.slug, category="programming"), ["Python 100% основы"])

    def test_sorting(self):
        self.assertEqual(self.titles(sort="popular")[0], "SQL_JOIN и индексы")
        self.assertEqual(self.titles(sort="questions")[0], "Python 100% основы")
        self.assertEqual(self.titles(sort="new")[0], "Что такое O'Reilly?")
        response = self.client.get(self.url, {"sort": "bogus"})
        self.assertEqual(response.context["sort"], "popular")

    def test_popular_tags_ignore_private_quizzes(self):
        response = self.client.get(self.url)
        counts = {t.name: t.quiz_count for t in response.context["popular_tags"]}
        self.assertEqual(counts["c++"], 1)
        self.assertContains(response, f"?tag={self.tag.slug}")


class FlashcardsTests(TestCase):
    def test_flashcards_study_mode(self):
        quiz = make_quiz("Карточки", questions=3)
        response = self.client.get(reverse("quizzes:quiz_flashcards", args=[quiz.pk]))
        self.assertEqual(response.status_code, 200)
        cards = response.context["cards"]
        self.assertEqual(len(cards), 3)
        self.assertEqual(cards[0]["question"], "Вопрос 1")
        self.assertEqual(cards[0]["answer"], "Ответ 1.1")
        for marker in (
            'id="flashcards-data"', 'id="fc-card"', "fc-front", "fc-back", 'id="fc-shuffle"',
            'id="fc-mark-known"', 'id="fc-mark-learning"', 'id="fc-progress-bar"',
            'id="fc-review-learning"', "ArrowLeft", "ArrowRight", "Space",
        ):
            self.assertContains(response, marker)

    def test_card_data_is_json_escaped(self):
        quiz = make_quiz(questions=0)
        question = Question.objects.create(quiz=quiz, text="</script><b>x</b>", order=0)
        Choice.objects.create(question=question, text="ok", is_correct=True)
        response = self.client.get(reverse("quizzes:quiz_flashcards", args=[quiz.pk]))
        self.assertNotContains(response, "</script><b>x</b>")

    def test_question_without_correct_answer(self):
        quiz = make_quiz(questions=0)
        question = Question.objects.create(quiz=quiz, text="Q", order=0)
        Choice.objects.create(question=question, text="a", is_correct=False)
        response = self.client.get(reverse("quizzes:quiz_flashcards", args=[quiz.pk]))
        self.assertEqual(response.context["cards"][0]["answer"], "Правильный вариант не задан.")

    def test_empty_quiz(self):
        quiz = make_quiz(questions=0)
        response = self.client.get(reverse("quizzes:quiz_flashcards", args=[quiz.pk]))
        self.assertContains(response, "В этом квизе пока нет карточек.")

    def test_css_has_3d_flip(self):
        from django.contrib.staticfiles import finders

        css = open(finders.find("quizzes/style.css"), encoding="utf-8").read()
        for rule in ("perspective", "preserve-3d", "backface-visibility", "rotateY(180deg)", "prefers-reduced-motion"):
            self.assertIn(rule, css)


class SoloPlayTests(TestCase):
    def setUp(self):
        self.quiz = make_quiz("Соло", questions=3)
        self.questions = list(self.quiz.questions.all())
        self.url = reverse("quizzes:quiz_play", args=[self.quiz.pk])

    def answer(self, question, correct=True):
        return question.choices.get(is_correct=correct) if correct else question.choices.filter(is_correct=False).first()

    def test_play_page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="question-timer"')
        self.assertContains(response, 'data-time="20"', count=3)
        self.assertContains(response, 'class="qp-tile-shape"', count=12)
        self.assertContains(response, "▲")
        self.assertContains(response, "classList.add(\"selected\")")
        # Focused layout: progress text, MM:SS timer pill, subtitle, compact nickname bar.
        self.assertContains(response, "Вопрос 1 из 3")
        self.assertContains(response, "Таймер")
        self.assertContains(response, "padStart(2, \"0\")")
        self.assertContains(response, "Выберите один ответ", count=3)
        self.assertContains(response, "Ник пользователя")
        self.assertContains(response, 'placeholder="Введите никнейм..."')
        # Old heavy panels and in-card "next" buttons are gone; auto-advance after a short delay.
        self.assertNotContains(response, "Ваш никнейм для таблицы лидеров")
        self.assertNotContains(response, "Запустить с друзьями (PIN)")
        self.assertNotContains(response, "next-step-btn")
        self.assertNotContains(response, "qp-timer-circle")
        self.assertContains(response, "ADVANCE_DELAY_MS = 350")
        # Each question gets a fresh countdown and ms clock; no Back button that could reset one.
        self.assertNotContains(response, 'id="play-back"')
        self.assertContains(response, "remaining = limitOf(idx);")
        self.assertContains(response, "questionStartTime = performance.now();")
        # The countdown stops as soon as an answer is tapped.
        script = response.content.decode().split('radio.addEventListener("change"', 1)[1]
        self.assertLess(script.index("clearInterval(intervalId)"), script.index("setTimeout(next, ADVANCE_DELAY_MS)"))

    def test_play_page_uses_each_questions_own_time_limit(self):
        Question.objects.filter(pk=self.questions[1].pk).update(time_limit=30)
        Question.objects.filter(pk=self.questions[2].pk).update(time_limit=7)
        response = self.client.get(self.url)
        html = response.content.decode()
        positions = [html.index(f'data-time="{t}"') for t in (20, 30, 7)]
        self.assertEqual(positions, sorted(positions))

    def test_quiz_play_uses_visible_answer_tile_colors(self):
        response = self.client.get(self.url)
        for index in range(4):
            self.assertContains(response, f'class="qp-choice-tile tile-{index}"', count=3)
        self.assertContains(response, 'class="qp-choices-grid play-choices"', count=3)
        self.assertContains(response, '<form method="post" id="play-form"')
        self.assertContains(response, 'type="radio" name="question_', count=12)
        self.assertContains(response, "form.submit()")
        # The answers posted by that form are saved as an attempt.
        q1 = self.questions[0]
        response = self.client.post(self.url, {"nickname": "Цвет", f"question_{q1.id}": self.answer(q1).id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Attempt.objects.get().correct_count, 1)

    def test_play_page_prefills_nickname_and_shows_media(self):
        user = User.objects.create_user("nick_user", password="secret1")
        self.client.force_login(user)
        question = self.questions[0]
        question.media_file.name = "question_media/pic.png"
        question.save()
        response = self.client.get(self.url)
        self.assertContains(response, 'class="play-nick-input"')
        self.assertContains(response, 'value="nick_user"')
        self.assertContains(response, 'class="play-media"', count=1)
        self.assertContains(response, "/media/question_media/pic.png")

    def start(self, seconds_ago=None):
        """Open the play page (stores the server start time), optionally backdating it."""
        self.assertEqual(self.client.get(self.url).status_code, 200)
        if seconds_ago is not None:
            session = self.client.session
            session[f"play_started_{self.quiz.pk}"] = timezone.now().timestamp() - seconds_ago
            session.save()

    def post_answers(self, elapsed, **extra):
        """Answer every listed question correctly; ``elapsed`` maps index -> elapsed_ms string."""
        data = dict(extra)
        for index, raw in elapsed.items():
            question = self.questions[index]
            data[f"question_{question.id}"] = self.answer(question).id
            if raw is not None:
                data[f"elapsed_ms_{question.id}"] = raw
        return self.client.post(self.url, data)

    def points(self, response):
        return [r["points"] for r in response.context["review_items"]]

    def test_submit_saves_attempt_and_review(self):
        self.start()
        q1, q2, _q3 = self.questions
        data = {
            "nickname": "  Ника  ",
            f"question_{q1.id}": self.answer(q1).id, f"elapsed_ms_{q1.id}": "0",
            f"question_{q2.id}": self.answer(q2, correct=False).id,
        }
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 200)
        attempt = Attempt.objects.get()
        self.assertEqual((attempt.nickname, attempt.score, attempt.correct_count, attempt.total_questions), ("Ника", 1000, 1, 3))
        self.assertEqual(attempt.accuracy_percent, 33)
        self.assertEqual(attempt.session_key, self.client.session.session_key)
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.plays_count, 1)
        review = response.context["review_items"]
        self.assertEqual([r["is_right"] for r in review], [True, False, False])
        self.assertIsNone(review[2]["chosen"])
        self.assertContains(response, "Разбор ответов")
        self.assertContains(response, "Не выбран (время вышло)")
        self.assertContains(response, "Правильный ответ", count=3)
        self.assertContains(response, "Ответ 2.1")  # correct answer shown for the wrong one

    def test_solo_speed_scoring_from_elapsed_ms(self):
        self.start()
        response = self.post_answers({0: "0", 1: "10000", 2: "19000"})
        self.assertEqual(self.points(response), [1000, 750, 525])
        self.assertEqual(Attempt.objects.get().score, 2275)
        self.assertContains(response, "+750 очков")
        self.assertContains(response, "ответ за 19,0 с")  # Russian decimal comma

    def test_solo_wrong_or_expired_scores_zero(self):
        self.start()
        q1, q2, _ = self.questions
        response = self.client.post(
            self.url,
            {
                f"question_{q1.id}": self.answer(q1, correct=False).id, f"elapsed_ms_{q1.id}": "100",
                f"question_{q2.id}": self.answer(q2).id, f"elapsed_ms_{q2.id}": "20000",
            },
        )
        self.assertEqual(self.points(response), [0, 0, 0])
        attempt = Attempt.objects.get()
        self.assertEqual((attempt.score, attempt.correct_count), (0, 1))

    def test_missing_or_invalid_elapsed_defaults_to_time_limit(self):
        # Missing/invalid -> the whole limit is assumed: a correct answer still earns the 50% minimum.
        cases = (
            (None, 500), ("", 500), ("abc", 500), ("nan", 500), ("1e309", 500),
            ("-50", 1000),        # valid, clamped to 0 ms
            ("99999999", 0),      # valid, clamped to the limit -> answered too late
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.start()
                response = self.post_answers({0: raw})
                self.assertEqual(self.points(response)[0], expected)
        self.assertEqual(parse_elapsed_ms("5000.7", 20), 5000)
        self.assertIsNone(parse_elapsed_ms(None, 20))
        self.assertIsNone(parse_elapsed_ms("inf", 20))
        self.assertEqual(parse_elapsed_ms("50000", 20), 20000)

    def test_get_stores_server_start_time(self):
        before = timezone.now().timestamp()
        self.client.get(self.url)
        stored = self.client.session[f"play_started_{self.quiz.pk}"]
        self.assertIsInstance(stored, float)
        self.assertGreaterEqual(stored, before)
        self.assertLessEqual(stored, timezone.now().timestamp())

    def test_session_key_is_cleared_after_submit(self):
        self.start()
        self.post_answers({0: "0"})
        self.assertNotIn(f"play_started_{self.quiz.pk}", self.client.session)

    def test_direct_post_without_get_gets_no_speed_bonus(self):
        response = self.post_answers({0: "0", 1: "0", 2: "0"})
        self.assertEqual(self.points(response), [500, 500, 500])

    def test_replayed_submission_gets_no_speed_bonus(self):
        self.start()
        first = self.post_answers({0: "0", 1: "0", 2: "0"})
        self.assertEqual(self.points(first), [1000, 1000, 1000])
        replay = self.post_answers({0: "0", 1: "0", 2: "0"})  # session key already used
        self.assertEqual(self.points(replay), [500, 500, 500])

    def test_stale_page_gets_no_speed_bonus(self):
        # 3 questions x 20 s can't take 200 s: the claimed instant answers are impossible.
        self.start(seconds_ago=200)
        response = self.post_answers({0: "0", 1: "0", 2: "0"})
        self.assertEqual(self.points(response), [500, 500, 500])

    def test_claimed_times_are_raised_to_match_server_time(self):
        # 30 s really passed; claims of 0 ms for 3 answers leave 30 - 3 - 1.05 = 25.95 s unexplained,
        # spread evenly (~8.65 s each): 1000 * (1 - 0.5 * 8.65 / 20) ≈ 784 per answer.
        self.start(seconds_ago=30)
        response = self.post_answers({0: "0", 1: "0", 2: "0"})
        points = self.points(response)
        self.assertTrue(all(783 <= p <= 784 for p in points), points)
        self.assertLess(sum(points), 3000)

    def test_unanswered_questions_absorb_server_time(self):
        # 45 s passed but two questions were left unanswered (up to 20 s each), so only
        # 45 - 40 - 3.35 = 1.65 s must belong to the single answer: ≈ 959 points.
        self.start(seconds_ago=45)
        response = self.post_answers({0: "0"})
        self.assertTrue(955 <= self.points(response)[0] <= 960, self.points(response))

    def test_honest_times_are_kept(self):
        # Claims consistent with the real time are credited unchanged.
        self.start(seconds_ago=12)
        response = self.post_answers({0: "4000", 1: "3000", 2: "2000"})
        self.assertEqual(self.points(response), [900, 925, 950])

    def test_server_time_budget_helper(self):
        items = [
            {"limit_ms": 20000, "claimed_ms": 0, "answered": True},
            {"limit_ms": 20000, "claimed_ms": 10000, "answered": True},
            {"limit_ms": 20000, "claimed_ms": 20000, "answered": False},
        ]
        self.assertEqual(apply_server_time_budget(items, None), [20000, 20000, 20000])
        self.assertEqual(apply_server_time_budget(items, 5000), [0, 10000, 20000])
        # required = 50 000 - 20 000 - (3000 + 700) = 26 300; deficit 16 300 over headroom 20 000 + 10 000.
        credited = apply_server_time_budget(items, 50000)
        self.assertEqual(credited[2], 20000)
        self.assertGreaterEqual(credited[0] + credited[1], 26300)
        self.assertLess(credited[0], 20000)
        self.assertEqual(apply_server_time_budget(items, 10**9)[:2], [20000, 20000])
        self.assertEqual(calculate_credited_score(1000, 20, 20000), 500)
        self.assertEqual(calculate_credited_score(1000, 20, 0), 1000)

    def test_play_page_tracks_milliseconds(self):
        response = self.client.get(self.url)
        for question in self.questions:
            self.assertContains(response, f'name="elapsed_ms_{question.id}"')
        self.assertContains(response, "performance.now()")

    def test_choice_from_other_question_is_ignored(self):
        q1, q2, _ = self.questions
        response = self.client.post(self.url, {f"question_{q1.id}": self.answer(q2).id})
        self.assertEqual(response.context["attempt"].score, 0)
        self.client.post(self.url, {f"question_{q1.id}": "abc"})
        self.assertEqual(Attempt.objects.count(), 2)

    def test_logged_in_user_attempt(self):
        user = User.objects.create_user("player", password="secret1")
        self.client.force_login(user)
        self.assertContains(self.client.get(self.url), 'value="player"')
        self.client.post(self.url, {})
        attempt = Attempt.objects.get()
        self.assertEqual((attempt.user, attempt.nickname, attempt.session_key), (user, "player", ""))
        self.assertContains(self.client.get(reverse("quizzes:my_quizzes")), "Последние результаты")

    def test_guest_default_nickname(self):
        self.client.post(self.url, {"nickname": "   "})
        self.assertEqual(Attempt.objects.get().nickname, "Гость")

    def test_leaderboard(self):
        Attempt.objects.create(quiz=self.quiz, nickname="Чемпион", score=3000, correct_count=3, total_questions=3)
        response = self.client.post(self.url, {"nickname": "Я"})
        self.assertEqual(response.context["top_attempts"][0].nickname, "Чемпион")

    def test_quiz_without_questions(self):
        empty = make_quiz(questions=0)
        response = self.client.get(reverse("quizzes:quiz_play", args=[empty.pk]))
        self.assertRedirects(response, reverse("quizzes:discover"))


class SeedDemoTests(TestCase):
    def test_seed_demo_is_idempotent(self):
        call_command("seed_demo", stdout=StringIO())
        count = Quiz.objects.count()
        self.assertGreater(count, 0)
        call_command("seed_demo", stdout=StringIO())
        self.assertEqual(Quiz.objects.count(), count)
        self.assertTrue(User.objects.filter(username="student").exists())

    def test_new_demo_quizzes(self):
        call_command("seed_demo", stdout=StringIO())
        expected = {
            "Тайны психотипов MBTI": (5, 20, "general", 42, {"mbti", "психология", "типы личности"}),
            "Хардкорный Linux: процессы, права и сеть": (10, 25, "cybersecurity", 37, {"linux", "bash", "sysadmin", "devops"}),
            "Страны и их столицы: мировой челлендж": (15, 15, "general", 54, {"география", "столицы", "мир"}),
        }
        for title, (count, limit, category, plays, tags) in expected.items():
            with self.subTest(quiz=title):
                quiz = Quiz.objects.get(title=title)
                self.assertTrue(quiz.is_public)
                self.assertEqual((quiz.category, quiz.plays_count), (category, plays))
                self.assertEqual(set(quiz.tags.values_list("name", flat=True)), tags)
                questions = list(quiz.questions.all())
                self.assertEqual(len(questions), count)
                for question in questions:
                    self.assertEqual((question.time_limit, question.points), (limit, 1000))
                    self.assertEqual(question.choices.count(), 4)
                    self.assertEqual(question.choices.filter(is_correct=True).count(), 1)
        capitals = Quiz.objects.get(title="Страны и их столицы: мировой челлендж")
        first = capitals.questions.get(order=0)
        self.assertEqual(first.text, "Столица Кыргызстана?")
        self.assertEqual(first.choices.get(is_correct=True).text, "Бишкек")
        self.assertEqual(Quiz.objects.filter(title="Тайны психотипов MBTI").count(), 1)
        call_command("seed_demo", stdout=StringIO())
        self.assertEqual(Quiz.objects.filter(title="Тайны психотипов MBTI").count(), 1)
        self.assertEqual(capitals.questions.count(), 15)

    def test_demo_passwords_only_in_development(self):
        call_command("seed_demo", stdout=StringIO())
        self.assertTrue(User.objects.get(username="admin").check_password("admin1234"))

    @override_settings(DEBUG=False, TESTING=False)
    def test_production_seed_never_uses_public_passwords(self):
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("DEMO_ADMIN_PASSWORD", None)
            env.pop("DEMO_STUDENT_PASSWORD", None)
            call_command("seed_demo", stdout=StringIO())
        admin = User.objects.get(username="admin")
        self.assertFalse(admin.has_usable_password())
        self.assertFalse(User.objects.get(username="student").has_usable_password())

    @override_settings(DEBUG=False, TESTING=False)
    def test_production_seed_uses_password_from_environment(self):
        with mock.patch.dict("os.environ", {"DEMO_ADMIN_PASSWORD": "S3cure-from-env!"}):
            call_command("seed_demo", stdout=StringIO())
        admin = User.objects.get(username="admin")
        self.assertTrue(admin.check_password("S3cure-from-env!"))
        self.assertFalse(admin.check_password("admin1234"))


class LoginRequiredTests(MediaTestCase):
    """Creating and managing quizzes needs an account; playing and studying do not."""

    def setUp(self):
        self.owner = User.objects.create_user("owner", password="secret1")
        self.quiz = make_quiz("Открытый", author=self.owner)
        self.login = reverse("accounts:login")

    def assert_login_redirect(self, response, url):
        self.assertRedirects(response, f"{self.login}?next={url}", fetch_redirect_response=False)

    def test_management_views_redirect_guests_to_login(self):
        pk = self.quiz.pk
        for name in ("quiz_edit", "quiz_delete", "quiz_toggle_publish", "quiz_clone"):
            url = reverse(f"quizzes:{name}", args=[pk])
            with self.subTest(view=name):
                self.assert_login_redirect(self.client.post(url), url)
        create = reverse("quizzes:quiz_create")
        self.assert_login_redirect(self.client.get(create), create)
        self.assert_login_redirect(self.client.post(create, {"title": "x", "questions_json": "[]"}), create)
        self.assertEqual(Quiz.objects.count(), 1)
        self.quiz.refresh_from_db()
        self.assertTrue(self.quiz.is_public)

    def test_guest_can_play_and_study(self):
        for name in ("quiz_preview", "quiz_play", "quiz_flashcards"):
            with self.subTest(view=name):
                self.assertEqual(self.client.get(reverse(f"quizzes:{name}", args=[self.quiz.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("quizzes:discover")).status_code, 200)
        question = self.quiz.questions.first()
        response = self.client.post(
            reverse("quizzes:quiz_play", args=[self.quiz.pk]),
            {f"question_{question.id}": question.choices.get(is_correct=True).id},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Attempt.objects.get().correct_count, 1)

    def test_guest_sees_login_link_instead_of_copy(self):
        response = self.client.get(reverse("quizzes:discover"))
        self.assertContains(response, f"{self.login}?next=")
        self.assertNotContains(response, reverse("quizzes:quiz_clone", args=[self.quiz.pk]))


class MediaSecurityTests(MediaTestCase):
    def setUp(self):
        user = User.objects.create_user("media", password="secret1")
        self.client.force_login(user)

    def post_media(self, upload):
        data = {"title": "Медиа", "category": "general", "visibility": "public", "tags_input": "",
                "questions_json": json.dumps([q("С файлом")]), "question_media_0": upload}
        return self.client.post(reverse("quizzes:quiz_create"), data)

    def test_content_must_match_extension(self):
        fake = SimpleUploadedFile("photo.png", b"<script>alert(1)</script>", content_type="image/png")
        response = self.post_media(fake)
        self.assertTrue(any("не похоже на изображение" in m for m in messages_of(response)), messages_of(response))
        self.assertFalse(Quiz.objects.exists())

    def test_all_supported_formats_accepted(self):
        samples = {
            "a.png": PNG_BYTES,
            "a.jpg": b"\xff\xd8\xff\xe0" + b"0" * 16,
            "a.gif": b"GIF89a" + b"0" * 16,
            "a.webp": b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"0" * 8,
            "a.mp4": b"\x00\x00\x00\x18ftypmp42" + b"0" * 8,
            "a.mov": b"\x00\x00\x00\x14ftypqt  " + b"0" * 8,
            "a.webm": b"\x1a\x45\xdf\xa3" + b"0" * 16,
            "a.ogv": b"OggS" + b"0" * 16,
        }
        for name, content in samples.items():
            with self.subTest(name=name):
                response = self.post_media(SimpleUploadedFile(name, content))
                self.assertEqual(response.status_code, 302, messages_of(response))
                question = Question.objects.latest("pk")
                self.assertEqual(question.media_is_video, name.split(".")[1] in ("mp4", "mov", "webm", "ogv"))

    def test_video_supports_range_requests(self):
        body = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 4
        self.post_media(SimpleUploadedFile("clip.mp4", body))
        url = Question.objects.get().media_file.url
        full = self.client.get(url)
        self.assertEqual(full.status_code, 200)
        self.assertEqual(full["Accept-Ranges"], "bytes")
        self.assertEqual(full["Content-Type"], "video/mp4")
        partial = self.client.get(url, HTTP_RANGE="bytes=0-15")
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(partial["Content-Range"], f"bytes 0-15/{len(body)}")
        self.assertEqual(b"".join(partial.streaming_content) if partial.streaming else partial.content, body[:16])
        tail = self.client.get(url, HTTP_RANGE="bytes=-4")
        self.assertEqual(tail.status_code, 206)
        self.assertEqual(b"".join(tail.streaming_content) if tail.streaming else tail.content, body[-4:])
        self.assertEqual(self.client.get(url, HTTP_RANGE=f"bytes={len(body) + 10}-").status_code, 416)

    def test_question_text_is_escaped(self):
        quiz = make_quiz("XSS")
        question = quiz.questions.first()
        question.text = "<img src=x onerror=alert(1)>"
        question.save()
        for name in ("quiz_preview", "quiz_play"):
            response = self.client.get(reverse(f"quizzes:{name}", args=[quiz.pk]))
            self.assertNotContains(response, "<img src=x onerror=alert(1)>")
        self.assertNotContains(
            self.client.get(reverse("quizzes:quiz_flashcards", args=[quiz.pk])), "<img src=x onerror=alert(1)>"
        )

    def test_builder_json_export_includes_media(self):
        response = self.client.get(reverse("quizzes:quiz_create"))
        self.assertContains(response, 'media_url: q.remove_media ? "" : (q.media_url || "")')
        self.assertContains(response, "Медиа нужно прикрепить заново")


class ThemeSwitcherTests(TestCase):
    def test_switcher_markup_and_no_flash_script(self):
        response = self.client.get(reverse("quizzes:discover"))
        html = response.content.decode()
        # The saved theme is applied by an inline script before the stylesheet loads.
        self.assertLess(html.index('localStorage.getItem("qp-theme")'), html.index("quizzes/style.css"))
        self.assertContains(response, 'id="qp-theme-select"')
        for value in ("classic", "cyberpunk", "medieval", "nomad"):
            self.assertContains(response, f'<option value="{value}">')
        self.assertContains(response, 'id="qp-mode-toggle"')
        self.assertContains(response, 'id="qp-nav-toggle"')
        self.assertContains(response, 'aria-controls="qp-nav-links"')

    def test_every_theme_and_mode_is_styled(self):
        css = open(finders.find("quizzes/style.css"), encoding="utf-8").read()
        for theme in ("classic", "cyberpunk", "medieval", "nomad"):
            self.assertIn(f'[data-theme="{theme}"] {{', css)
            self.assertIn(f'[data-theme="{theme}"][data-mode="dark"] {{', css)
        self.assertIn('[data-theme="nomad"] .qp-only-nomad', css)
        self.assertIn(".js .qp-nav-links.is-open", css)
        self.assertIn("min-height: 44px", css)
        self.assertNotIn("--qp-border: var(--qp-border)", css)


class NomadBackdropTests(TestCase):
    def test_full_bleed_scenes_on_single_card_pages(self):
        for name in ("accounts:login", "accounts:register", "arena:join_room"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, '<body class="qp-scene-page">')
                self.assertContains(response, 'class="qp-nomad-scene qp-nomad-scene--light qp-nomad-scene--wide"')
                self.assertContains(response, 'class="qp-nomad-scene qp-nomad-scene--dark qp-nomad-scene--wide"')
                self.assertContains(response, 'preserveAspectRatio="xMidYMid slice"', count=4)
                self.assertContains(response, 'qp-nomad-scene--narrow" viewBox="0 0 480 900"', count=2)
                self.assertNotContains(response, "Full-bleed backdrop")  # template comment stays private
        discover = self.client.get(reverse("quizzes:discover"))
        self.assertNotContains(discover, "qp-nomad-scene")

    def test_backdrop_css(self):
        css = open(finders.find("quizzes/style.css"), encoding="utf-8").read()
        block = css.split("Nomad theme: full-bleed jailoo backdrop", 1)[1]
        for rule in ("position: fixed;", "inset: 0;", "z-index: 0;", "pointer-events: none;", "z-index: 1;",
                     "backdrop-filter: blur(", '[data-theme="nomad"][data-mode="dark"] .qp-nomad-scene--dark'):
            self.assertIn(rule, block)


class AccuracyTargetTests(TestCase):
    def setUp(self):
        self.quiz = make_quiz("Мишень", questions=4)

    def attempt(self, correct, total, **extra):
        return Attempt.objects.create(
            quiz=self.quiz, nickname="Игрок", score=correct * 900, correct_count=correct, total_questions=total, **extra
        )

    def test_marks_geometry(self):
        attempt = self.attempt(3, 5)
        marks = attempt.target_marks
        hits = [m for m in marks if m["hit"]]
        misses = [m for m in marks if not m["hit"]]
        self.assertEqual((len(hits), len(misses)), (3, 2))
        for m in hits:
            self.assertLessEqual((float(m["x"]) ** 2 + float(m["y"]) ** 2) ** 0.5, Attempt.TARGET_HIT_RADIUS + 0.1)
        for m in misses:
            self.assertAlmostEqual((float(m["x"]) ** 2 + float(m["y"]) ** 2) ** 0.5, Attempt.TARGET_MISS_RADIUS, delta=0.2)
        self.assertEqual(len({(m["x"], m["y"]) for m in marks}), 5)  # no stacked dots
        self.assertEqual(self.attempt(0, 0).target_marks, [])
        self.assertEqual(len(self.attempt(9, 4).target_marks), 4)  # never more dots than questions

    def test_my_quizzes_shows_last_attempt_card(self):
        session = self.client.session
        session["guest"] = True
        session.save()
        self.attempt(1, 4, session_key=session.session_key)
        last = self.attempt(3, 4, session_key=session.session_key)
        response = self.client.get(reverse("quizzes:my_quizzes"))
        self.assertContains(response, 'class="qp-results-grid"')
        self.assertContains(response, "Последняя попытка")
        self.assertContains(response, "Точность ответов")
        self.assertEqual(response.context["attempts"][0], last)
        self.assertContains(response, '<div class="qp-accuracy-percent">75%</div>', html=True)
        self.assertContains(response, "3 из 4 верных ответов")
        self.assertContains(response, "Каждое попадание — верный ответ")
        self.assertContains(response, 'class="qp-target-mark is-hit"', count=3)
        self.assertContains(response, 'class="qp-target-mark is-miss"', count=1)
        # Locale-safe SVG numbers: no decimal commas in coordinates.
        self.assertNotRegex(response.content.decode(), r'c[xy]="-?\d+,\d')

    def test_no_card_without_attempts(self):
        response = self.client.get(reverse("quizzes:my_quizzes"))
        self.assertNotContains(response, "qp-accuracy-card")

    def test_result_page_shows_compact_card(self):
        questions = list(self.quiz.questions.all())
        data = {f"question_{q.id}": q.choices.get(is_correct=True).id for q in questions[:3]}
        response = self.client.post(reverse("quizzes:quiz_play", args=[self.quiz.pk]), data)
        self.assertContains(response, "qp-accuracy-card qp-accuracy-card--compact")
        self.assertContains(response, "3 из 4 верных ответов")
        self.assertContains(response, 'class="qp-target-mark is-hit"', count=3)
        self.assertContains(response, 'class="qp-target-mark is-miss"', count=1)
        self.assertNotContains(response, "Последняя попытка")
