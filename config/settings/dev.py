"""Development settings.

Selected by default from ``manage.py``. Never use this module in production.
"""

from .base import *  # noqa: F401,F403
from .base import env_bool, env_list

DEBUG = env_bool("DJANGO_DEBUG", default=True)

# Django 6.0 wraps templates in the cached loader unconditionally, so editing a
# template would otherwise require restarting the server. Development uses the
# plain filesystem loaders so template changes are picked up on the next
# request; production keeps the default (cached) behaviour.
TEMPLATES[0]["APP_DIRS"] = False  # noqa: F405
TEMPLATES[0]["OPTIONS"]["loaders"] = [  # noqa: F405
    "django.template.loaders.filesystem.Loader",
    "django.template.loaders.app_directories.Loader",
]

ALLOWED_HOSTS = env_list(
    "DJANGO_ALLOWED_HOSTS",
    ("localhost", "127.0.0.1", "[::1]"),
)

# Local development does not need HTTPS, and forcing it breaks the dev server.
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

# Password-reset and notification mail is printed to the console.
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

INTERNAL_IPS = ["127.0.0.1", "::1"]

# Verbose SQL logging is available via DJANGO_LOG_LEVEL=DEBUG.
