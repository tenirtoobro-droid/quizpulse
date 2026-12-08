import json
import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import Client, TestCase
from django.urls import reverse

from arena.models import Player, Room
from quizzes.models import Attempt, Quiz

User = get_user_model()
BASE_DIR = Path(settings.BASE_DIR)


class RegisterViewTests(TestCase):
    url = reverse("accounts:register")

    def post(self, **overrides):
        data = {"username": "alice", "email": "", "password1": "secret1", "password2": "secret1"}
        data.update(overrides)
        return self.client.post(self.url, data)

    def test_register_page_renders(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Регистрация в QuizPulse")

    def test_successful_registration_logs_in_and_redirects(self):
        response = self.post(email="  Alice@Example.COM ")
        self.assertRedirects(response, reverse("quizzes:my_quizzes"))
        user = User.objects.get(username="alice")
        self.assertEqual(user.email, "alice@example.com")
        self.assertTrue(user.check_password("secret1"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_username_whitespace_is_trimmed(self):
        self.post(username="  bob  ")
        self.assertTrue(User.objects.filter(username="bob").exists())

    def _assert_error_in_banner_and_field(self, response, message):
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('id="form-error-summary"', html)
        banner = html.split('id="form-error-summary"', 1)[1].split("</div>", 1)[0]
        self.assertIn(message, banner)
        self.assertIn(f'<div class="qp-field-error">{message}</div>', html)

    def test_short_password_error_in_russian(self):
        response = self.post(password1="abc", password2="abc")
        errors = response.context["form"].errors["password1"]
        self.assertTrue(any("короткий" in e for e in errors), errors)
        self._assert_error_in_banner_and_field(response, errors[0])
        self.assertFalse(User.objects.exists())

    def test_password_mismatch(self):
        response = self.post(password2="other1")
        self._assert_error_in_banner_and_field(response, "Пароли не совпадают.")

    def test_taken_username_is_case_insensitive(self):
        User.objects.create_user("Alice", password="whatever1")
        response = self.post(username="ALICE")
        self._assert_error_in_banner_and_field(response, "Пользователь с таким именем уже зарегистрирован.")
        self.assertEqual(User.objects.count(), 1)

    def test_taken_cyrillic_username_is_case_insensitive(self):
        User.objects.create_user("Борис", password="whatever1")
        response = self.post(username="БОРИС")
        self._assert_error_in_banner_and_field(response, "Пользователь с таким именем уже зарегистрирован.")

    def test_username_with_inner_space_rejected(self):
        response = self.post(username="al ice")
        self._assert_error_in_banner_and_field(response, "Имя пользователя не должно содержать пробелы.")

    def test_username_with_forbidden_symbols_rejected(self):
        response = self.post(username="al!ce")
        self.assertIn("username", response.context["form"].errors)
        self.assertContains(response, "только буквы, цифры")

    def test_short_username_and_bad_email(self):
        response = self.post(username="ab", email="not-an-email")
        form = response.context["form"]
        self.assertIn("не короче 3 символов", form.errors["username"][0])
        self.assertIn("корректный email", form.errors["email"][0])
        # Both messages are listed in the banner.
        self.assertEqual(len(form.error_summary()), 2)

    def test_required_fields_have_russian_messages(self):
        response = self.client.post(self.url, {})
        form = response.context["form"]
        self.assertEqual(form.errors["username"], ["Введите имя пользователя."])
        self.assertEqual(form.errors["password1"], ["Придумайте пароль."])
        self.assertEqual(form.errors["password2"], ["Повторите пароль для проверки."])

    def test_authenticated_user_is_redirected(self):
        user = User.objects.create_user("carol", password="secret1")
        self.client.force_login(user)
        self.assertRedirects(self.client.get(self.url), reverse("quizzes:my_quizzes"))


class LoginViewTests(TestCase):
    url = reverse("accounts:login")

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("Alice", password="secret1")

    def test_login_page_renders(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Вход в QuizPulse")

    def test_login_is_case_insensitive_and_trims_whitespace(self):
        response = self.client.post(self.url, {"username": "  alice  ", "password": "secret1"})
        self.assertRedirects(response, reverse("quizzes:my_quizzes"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)

    def test_cyrillic_username_case_insensitive(self):
        user = User.objects.create_user("Алиса", password="secret1")
        self.client.post(self.url, {"username": " алиса ", "password": "secret1"})
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_exact_case_match_is_preferred(self):
        other = User.objects.create_user("alice", password="other-pass")
        self.client.post(self.url, {"username": "alice", "password": "other-pass"})
        self.assertEqual(int(self.client.session["_auth_user_id"]), other.pk)

    def test_invalid_credentials_in_banner_and_under_field(self):
        response = self.client.post(self.url, {"username": "alice", "password": "wrong"})
        self.assertEqual(response.status_code, 200)
        message = "Неверный логин или пароль. Проверьте данные и попробуйте снова."
        html = response.content.decode()
        banner = html.split('id="form-error-summary"', 1)[1].split("</div>", 1)[0]
        self.assertIn(message, banner)
        self.assertEqual(banner.count(message), 1)  # no duplicates in the banner
        self.assertIn(f'<div class="qp-field-error">{message}</div>', html)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_unknown_user(self):
        response = self.client.post(self.url, {"username": "nobody", "password": "secret1"})
        self.assertContains(response, "Неверный логин или пароль")

    def test_empty_fields(self):
        response = self.client.post(self.url, {"username": "   ", "password": ""})
        form = response.context["form"]
        self.assertEqual(form.errors["username"], ["Введите имя пользователя."])
        self.assertEqual(form.errors["password"], ["Введите пароль."])
        self.assertContains(response, "Введите имя пользователя.", count=2)

    def test_inactive_user(self):
        User.objects.create_user("sleepy", password="secret1", is_active=False)
        response = self.client.post(self.url, {"username": "sleepy", "password": "secret1"})
        self.assertContains(response, "Этот аккаунт отключён.")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_safe_next_redirect(self):
        target = reverse("quizzes:quiz_create")
        response = self.client.post(self.url, {"username": "alice", "password": "secret1", "next": target})
        self.assertRedirects(response, target)

    def test_unsafe_next_redirect_is_ignored(self):
        response = self.client.post(
            self.url, {"username": "alice", "password": "secret1", "next": "https://evil.example.com/"}
        )
        self.assertRedirects(response, reverse("quizzes:my_quizzes"))

    def test_next_is_kept_in_form(self):
        response = self.client.get(self.url + "?next=/create/")
        self.assertContains(response, 'name="next" value="/create/"')


class LogoutViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dave", password="secret1")
        self.client.force_login(self.user)

    def test_logout_requires_post(self):
        response = self.client.get(reverse("accounts:logout"))
        self.assertEqual(response.status_code, 405)
        self.assertIn("_auth_user_id", self.client.session)

    def test_logout_via_post(self):
        response = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(response, reverse("quizzes:discover"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_navigation_has_logout_form(self):
        response = self.client.get(reverse("quizzes:discover"))
        self.assertContains(response, f'method="post" action="{reverse("accounts:logout")}"')
        self.assertContains(response, "@dave")


class GuestDataClaimTests(TestCase):
    """Everything created as a guest must move to the account on register/login."""

    def _create_guest_content(self, client):
        # Creating quizzes now requires an account, but quizzes made by guests before
        # that change (owned through the session key) must still be claimed.
        session = client.session
        session["guest"] = True
        session.save()
        quiz = self._ensure_question(
            Quiz.objects.create(title="Гостевой квиз", visibility="private", owner_session_key=session.session_key)
        )
        self.assertIsNone(quiz.author)
        question = quiz.questions.get()
        correct = question.choices.get(is_correct=True)
        client.post(reverse("quizzes:quiz_play", args=[quiz.pk]), {f"question_{question.id}": correct.id})
        client.get(reverse("arena:host_quiz", args=[quiz.pk]))

        public_quiz = Quiz.objects.create(title="Чужой", visibility="public")
        host_client = Client()
        host_client.force_login(User.objects.create_user("host", password="secret1"))
        host_client.get(reverse("arena:host_quiz", args=[self._ensure_question(public_quiz).pk]))
        room = Room.objects.get(quiz=public_quiz)
        client.post(reverse("arena:join_room"), {"pin": room.pin, "nickname": "Гость"})
        return quiz

    def _ensure_question(self, quiz):
        q = quiz.questions.create(text="Q", order=0)
        q.choices.create(text="A", is_correct=True, color_index=0)
        q.choices.create(text="B", is_correct=False, color_index=1)
        return quiz

    def _assert_claimed(self, user, quiz):
        quiz.refresh_from_db()
        self.assertEqual(quiz.author, user)
        self.assertEqual(quiz.owner_session_key, "")
        attempt = Attempt.objects.get(quiz=quiz)
        self.assertEqual(attempt.user, user)
        self.assertEqual(attempt.session_key, "")
        room = Room.objects.get(quiz=quiz)
        self.assertEqual(room.host, user)
        self.assertEqual(room.host_session_key, "")
        self.assertEqual(Player.objects.get(nickname="Гость").user, user)

    def test_claim_on_register(self):
        quiz = self._create_guest_content(self.client)
        response = self.client.post(
            reverse("accounts:register"),
            {"username": "newbie", "password1": "secret1", "password2": "secret1"},
        )
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username="newbie")
        self._assert_claimed(user, quiz)
        # The claimed private quiz is still visible and editable for the new account.
        my_page = self.client.get(reverse("quizzes:my_quizzes"))
        self.assertContains(my_page, "Гостевой квиз")
        self.assertEqual(self.client.get(reverse("quizzes:quiz_edit", args=[quiz.pk])).status_code, 200)
        # The hosted room is still controlled by the same person.
        room = Room.objects.get(quiz=quiz)
        self.assertContains(self.client.get(reverse("arena:room_detail", args=[room.pin])), "Начать квиз")

    def test_claim_on_login(self):
        user = User.objects.create_user("returning", password="secret1")
        quiz = self._create_guest_content(self.client)
        self.client.post(reverse("accounts:login"), {"username": "RETURNING", "password": "secret1"})
        self._assert_claimed(user, quiz)

    def test_other_guests_data_is_not_claimed(self):
        other_guest = Client()
        quiz = self._create_guest_content(other_guest)
        self.client.post(
            reverse("accounts:register"),
            {"username": "stranger", "password1": "secret1", "password2": "secret1"},
        )
        quiz.refresh_from_db()
        self.assertIsNone(quiz.author)
        self.assertNotEqual(quiz.owner_session_key, "")

    def test_claim_without_session_is_noop(self):
        from accounts.views import _claim_guest_data

        class DummySession(dict):
            session_key = None

        class DummyRequest:
            session = DummySession()

        _claim_guest_data(DummyRequest(), AnonymousUser())
        _claim_guest_data(DummyRequest(), User.objects.create_user("x1", password="secret1"))


class CsrfOverHttpTests(TestCase):
    """Local/LAN runs over plain HTTP must not break CSRF-protected forms."""

    def test_cookies_are_not_secure_in_tests(self):
        self.assertFalse(settings.SESSION_COOKIE_SECURE)
        self.assertFalse(settings.CSRF_COOKIE_SECURE)
        self.assertFalse(settings.SECURE_SSL_REDIRECT)

    def test_login_over_http_lan_with_csrf_enforced(self):
        User.objects.create_user("lan", password="secret1")
        client = Client(enforce_csrf_checks=True)
        host = {"HTTP_HOST": "192.168.1.20:8090"}
        page = client.get(reverse("accounts:login"), **host)
        self.assertEqual(page.status_code, 200)
        cookie = client.cookies[settings.CSRF_COOKIE_NAME]
        self.assertFalse(cookie["secure"])
        response = client.post(
            reverse("accounts:login"),
            {"username": "lan", "password": "secret1", "csrfmiddlewaretoken": page.context["csrf_token"]},
            HTTP_ORIGIN="http://192.168.1.20:8090",
            **host,
        )
        self.assertEqual(response.status_code, 302)

    def test_health_check(self):
        response = self.client.get(reverse("healthcheck"))
        self.assertEqual(response.json(), {"status": "ok"})


class SettingsModeTests(TestCase):
    """Evaluate settings.py in a fresh interpreter for local and production modes."""

    PROBE = (
        "import json;from django.conf import settings as s;"
        "print(json.dumps({'DEBUG': s.DEBUG, 'SSL': s.SECURE_SSL_REDIRECT,"
        "'SESSION_SECURE': s.SESSION_COOKIE_SECURE, 'CSRF_SECURE': s.CSRF_COOKIE_SECURE,"
        "'HSTS': s.SECURE_HSTS_SECONDS, 'HOSTS': s.ALLOWED_HOSTS, 'ORIGINS': s.CSRF_TRUSTED_ORIGINS,"
        "'PROXY': getattr(s, 'SECURE_PROXY_SSL_HEADER', None)}))"
    )
    CLEARED = (
        "DEBUG", "DJANGO_DEBUG", "SECRET_KEY", "DJANGO_SECRET_KEY", "RENDER", "RENDER_EXTERNAL_HOSTNAME",
        "ALLOWED_HOSTS", "DJANGO_ALLOWED_HOSTS", "DATABASE_URL", "DJANGO_SECURE_SSL_REDIRECT",
        "DJANGO_SECURE_COOKIES", "DJANGO_HSTS_SECONDS", "DJANGO_TRUST_X_FORWARDED_PROTO",
        "CSRF_TRUSTED_ORIGINS", "DJANGO_CSRF_TRUSTED_ORIGINS", "ADMIN_URL", "DJANGO_ADMIN_URL",
    )

    def _env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k not in self.CLEARED}
        env["DJANGO_SETTINGS_MODULE"] = "quizpulse.settings"
        env["PYTHONIOENCODING"] = "utf-8"
        env.update(extra)
        return env

    def _run(self, args, **extra):
        return subprocess.run(
            [sys.executable, *args],
            cwd=BASE_DIR,
            env=self._env(**extra),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )

    def _manage_py(self, **extra):
        result = self._run(["manage.py", "shell", "-c", self.PROBE], **extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def _server(self, **extra):
        # Simulates gunicorn: settings imported outside of manage.py.
        result = self._run(["-c", "import django;django.setup();" + self.PROBE], **extra)
        return result

    def _admin_url(self, **extra):
        result = self._run(["manage.py", "shell", "-c", "from django.conf import settings;print(settings.ADMIN_URL)"], **extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip().splitlines()[-1]

    def test_admin_url_from_environment(self):
        self.assertEqual(self._admin_url(), "manage-portal-x9k/")
        self.assertEqual(self._admin_url(ADMIN_URL="/staff-zone-42"), "staff-zone-42/")
        # The well-known path is never accepted.
        self.assertEqual(self._admin_url(ADMIN_URL="admin/"), "manage-portal-x9k/")

    def test_local_manage_py_defaults_to_debug_without_https(self):
        data = self._manage_py()
        self.assertTrue(data["DEBUG"])
        self.assertFalse(data["SSL"])
        self.assertFalse(data["SESSION_SECURE"])
        self.assertFalse(data["CSRF_SECURE"])
        self.assertEqual(data["HSTS"], 0)
        self.assertIn("*", data["HOSTS"])  # LAN access

    def test_explicit_debug_true_runserver_mode(self):
        data = self._manage_py(DEBUG="True")
        self.assertTrue(data["DEBUG"])
        self.assertFalse(data["SSL"])

    def test_production_render_settings(self):
        result = self._server(
            DEBUG="False",
            SECRET_KEY="x" * 50,
            RENDER="true",
            RENDER_EXTERNAL_HOSTNAME="quizpulse.onrender.com",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertFalse(data["DEBUG"])
        self.assertTrue(data["SSL"])
        self.assertTrue(data["SESSION_SECURE"])
        self.assertTrue(data["CSRF_SECURE"])
        self.assertEqual(data["HSTS"], 31536000)
        self.assertIn("quizpulse.onrender.com", data["HOSTS"])
        self.assertIn("https://quizpulse.onrender.com", data["ORIGINS"])
        self.assertEqual(data["PROXY"], ["HTTP_X_FORWARDED_PROTO", "https"])

    def test_render_without_debug_variable_is_still_production(self):
        result = self._server(SECRET_KEY="x" * 50, RENDER="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout.strip().splitlines()[-1])["DEBUG"])

    def test_production_without_secret_key_fails(self):
        result = self._server(DEBUG="False")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SECRET_KEY must be configured", result.stderr)

    def test_production_https_can_be_disabled_explicitly_for_local_http(self):
        result = self._server(
            DEBUG="False", SECRET_KEY="x" * 50, DJANGO_SECURE_SSL_REDIRECT="False", DJANGO_SECURE_COOKIES="False"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertFalse(data["SSL"])
        self.assertFalse(data["SESSION_SECURE"])


class AdminUrlTests(TestCase):
    def test_default_admin_path_is_hidden(self):
        self.assertEqual(settings.ADMIN_URL, "manage-portal-x9k/")
        self.assertEqual(self.client.get("/admin/").status_code, 404)
        self.assertEqual(self.client.get("/admin/login/").status_code, 404)

    def test_admin_served_at_secret_path(self):
        response = self.client.get(f"/{settings.ADMIN_URL}")
        self.assertEqual(response.status_code, 302)
        self.assertIn(f"/{settings.ADMIN_URL}login/", response["Location"])
        admin = User.objects.create_superuser("root", password="secret1")
        self.client.force_login(admin)
        self.assertEqual(self.client.get(f"/{settings.ADMIN_URL}").status_code, 200)
