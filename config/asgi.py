"""ASGI entry point.

Defaults to production settings. Deployment may override the settings module
with a fully qualified ``DJANGO_SETTINGS_MODULE`` environment variable.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")
if os.environ["DJANGO_SETTINGS_MODULE"] in ("", "config.settings"):
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.prod"

application = get_asgi_application()
