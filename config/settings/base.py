"""Shared Django settings for the Pharmaceutical Document Management System.

Environment-specific behaviour lives in ``dev.py`` and ``prod.py``; this module
holds everything both environments have in common.

All secrets and deployment-specific values are read from the process
environment. A ``.env`` file at the repository root is loaded as a convenience
for local development only - it is gitignored and never committed.
"""

from __future__ import annotations

import os
from pathlib import Path

from django.contrib.messages import constants as message_constants
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

# <project root>/config/settings/base.py -> <project root>
BASE_DIR = Path(__file__).resolve().parents[2]

# Variables already present in the real environment always win over .env.
load_dotenv(BASE_DIR / ".env", override=False)


# ---------------------------------------------------------------------------
# Environment helpers
# ---------------------------------------------------------------------------
def env(name: str, default: str | None = None) -> str | None:
    """Return a stripped environment value, or ``default`` when unset/blank."""
    value = os.environ.get(name, default)
    if value is None:
        return None
    value = value.strip()
    return value or None


def required_env(name: str) -> str:
    """Return a mandatory environment value or fail loudly."""
    value = env(name)
    if value is None:
        raise ImproperlyConfigured(
            f"Environment variable {name} is required but is not set. "
            "Copy .env.example to .env and fill in the values."
        )
    return value


def env_bool(name: str, default: bool = False) -> bool:
    value = env(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    value = env(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ImproperlyConfigured(
            f"Environment variable {name} must be an integer, got {value!r}."
        ) from exc


def env_list(name: str, default: tuple[str, ...] = ()) -> list[str]:
    value = env(name)
    if value is None:
        return list(default)
    return [item.strip() for item in value.split(",") if item.strip()]


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------
SECRET_KEY = required_env("DJANGO_SECRET_KEY")
if len(SECRET_KEY) < 32:
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be at least 32 characters long."
    )

DEBUG = env_bool("DJANGO_DEBUG", default=False)

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Local applications
    "apps.accounts",
    "apps.departments",
    "apps.documents",
    "apps.dashboard",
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

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# ---------------------------------------------------------------------------
# Database (PostgreSQL only - no SQLite fallback)
# ---------------------------------------------------------------------------
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": required_env("DB_NAME"),
        "USER": required_env("DB_USER"),
        "PASSWORD": required_env("DB_PASSWORD"),
        "HOST": env("DB_HOST", "localhost"),
        "PORT": env("DB_PORT", "5432"),
        "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 60),
        "OPTIONS": {
            "connect_timeout": env_int("DB_CONNECT_TIMEOUT", 5),
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        )
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"
    },
]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "dashboard:index"
LOGOUT_REDIRECT_URL = "accounts:login"

# ---------------------------------------------------------------------------
# Sessions and cookies
# ---------------------------------------------------------------------------
# Distinct cookie names keep this project's session isolated from other Django
# projects served from localhost during development.
SESSION_COOKIE_NAME = "dms_sessionid"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = env_int("SESSION_COOKIE_AGE", 60 * 60 * 8)  # 8 hours
SESSION_SAVE_EVERY_REQUEST = True  # sliding expiry for inactive sessions
SESSION_EXPIRE_AT_BROWSER_CLOSE = False

CSRF_COOKIE_NAME = "dms_csrftoken"
CSRF_COOKIE_HTTPONLY = False  # Bootstrap/vanilla JS may read it if needed
CSRF_COOKIE_SAMESITE = "Lax"

LANGUAGE_COOKIE_NAME = "dms_language"

# ---------------------------------------------------------------------------
# Internationalisation
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kathmandu"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static and media files
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# ---------------------------------------------------------------------------
# Controlled document storage
# ---------------------------------------------------------------------------
# Uploaded controlled files live outside MEDIA_ROOT and STATIC_ROOT, are named
# with random identifiers and are never exposed by a public URL. Every access
# goes through the authenticated download view.
DOCUMENT_STORAGE_ROOT = Path(
    env("DOCUMENT_STORAGE_ROOT", str(BASE_DIR / "private_media"))
).resolve()

# Configurable server-side upload limit (bytes). The default is 25 MB.
DOCUMENT_MAX_UPLOAD_SIZE = env_int(
    "DOCUMENT_MAX_UPLOAD_SIZE", 25 * 1024 * 1024
)

# Extensions accepted by the server-side validator. Browser-supplied MIME
# types are ignored.
DOCUMENT_ALLOWED_EXTENSIONS = tuple(
    extension.lower()
    for extension in env_list(
        "DOCUMENT_ALLOWED_EXTENSIONS",
        (
            ".pdf",
            ".doc",
            ".docx",
            ".xls",
            ".xlsx",
            ".ppt",
            ".pptx",
            ".txt",
            ".csv",
            ".rtf",
            ".png",
            ".jpg",
            ".jpeg",
            ".tif",
            ".tiff",
        ),
    )
)

# Refuse a configuration that would expose controlled files as static/media.
for _public_root in (MEDIA_ROOT, STATIC_ROOT):
    if (
        DOCUMENT_STORAGE_ROOT == _public_root
        or _public_root in DOCUMENT_STORAGE_ROOT.parents
    ):
        raise ImproperlyConfigured(
            "DOCUMENT_STORAGE_ROOT must be outside MEDIA_ROOT and "
            "STATIC_ROOT so controlled documents are never served publicly."
        )

# ---------------------------------------------------------------------------
# Security defaults shared by both environments
# ---------------------------------------------------------------------------
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

# ---------------------------------------------------------------------------
# Messages -> Bootstrap alert classes
# ---------------------------------------------------------------------------
MESSAGE_TAGS = {
    message_constants.DEBUG: "secondary",
    message_constants.INFO: "info",
    message_constants.SUCCESS: "success",
    message_constants.WARNING: "warning",
    message_constants.ERROR: "danger",
}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": env("DJANGO_LOG_LEVEL", "INFO"),
    },
    "loggers": {
        "django.request": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}
