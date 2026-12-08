import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _env(name, legacy_name=None, default=None):
    if name in os.environ:
        return os.environ[name]
    if legacy_name and legacy_name in os.environ:
        return os.environ[legacy_name]
    return default


def _env_bool(name, default):
    value = _env(name, default=None)
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


TESTING = len(sys.argv) > 1 and sys.argv[1] == "test"
# Local management commands (runserver, check, makemigrations, migrate, seed_demo...)
# are run through manage.py. Production is served by gunicorn on Render, where the
# RENDER variable is always present and DEBUG=False is set explicitly in render.yaml.
RUNNING_MANAGE_PY = Path(sys.argv[0]).name == "manage.py" if sys.argv else False
ON_RENDER = bool(os.environ.get("RENDER"))

_default_debug = "True" if ((RUNNING_MANAGE_PY or TESTING) and not ON_RENDER) else "False"
DEBUG = _env("DEBUG", "DJANGO_DEBUG", _default_debug).strip().lower() in ("1", "true", "yes", "on")

SECRET_KEY = _env("SECRET_KEY", "DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if DEBUG or TESTING:
        SECRET_KEY = "quizpulse-dev-secret-key-change-in-production"
    else:
        raise ImproperlyConfigured("SECRET_KEY must be configured in production.")

raw_hosts = _env("ALLOWED_HOSTS", "DJANGO_ALLOWED_HOSTS")
if raw_hosts is None:
    raw_hosts = "*" if DEBUG else "localhost,127.0.0.1,[::1]"
ALLOWED_HOSTS = [h.strip() for h in raw_hosts.split(",") if h.strip()]

render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if render_host and render_host not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(render_host)

raw_origins = _env("CSRF_TRUSTED_ORIGINS", "DJANGO_CSRF_TRUSTED_ORIGINS", "")
CSRF_TRUSTED_ORIGINS = [o.strip() for o in raw_origins.split(",") if o.strip()]
if render_host:
    render_origin = f"https://{render_host}"
    if render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(render_origin)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "quizzes",
    "arena",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
if not DEBUG and not TESTING:
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")

ROOT_URLCONF = "quizpulse.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "quizpulse.wsgi.application"

DATABASE_URL = os.environ.get("DATABASE_URL")
if DATABASE_URL:
    import dj_database_url

    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            conn_health_checks=True,
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 4},
    },
]

# The Django admin lives on a non-obvious path (configurable via ADMIN_URL); /admin/ is a 404.
ADMIN_URL = (_env("ADMIN_URL", "DJANGO_ADMIN_URL", "manage-portal-x9k/") or "manage-portal-x9k/").strip().strip("/") + "/"
if ADMIN_URL in ("/", "admin/"):
    ADMIN_URL = "manage-portal-x9k/"

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "quizzes:my_quizzes"
LOGOUT_REDIRECT_URL = "quizzes:discover"

# HTTPS hardening is enabled only for a real deployment (DEBUG=False). A local run
# on http://127.0.0.1:8090 or over LAN (DEBUG=True) never forces HTTPS redirects or
# Secure-only cookies, otherwise CSRF/session cookies would be dropped on plain HTTP.
# Each switch can still be overridden explicitly via environment variables.
_SECURE_DEFAULT = not DEBUG and not TESTING
SECURE_SSL_REDIRECT = _env_bool("DJANGO_SECURE_SSL_REDIRECT", _SECURE_DEFAULT)
# Render health checks are plain HTTP inside the platform network.
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
SESSION_COOKIE_SECURE = _env_bool("DJANGO_SECURE_COOKIES", _SECURE_DEFAULT)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SECURE_HSTS_SECONDS = int(_env("DJANGO_HSTS_SECONDS", default="31536000" if _SECURE_DEFAULT else "0"))
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

if _env_bool("DJANGO_TRUST_X_FORWARDED_PROTO", ON_RENDER):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Question media uploads may be up to 50 MB; larger request bodies are streamed to
# temporary files by Django, so only the non-file payload limit needs to be raised
# for big quizzes (questions_json).
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

LANGUAGE_CODE = "ru-ru"
TIME_ZONE = "Asia/Bishkek"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG or TESTING
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
