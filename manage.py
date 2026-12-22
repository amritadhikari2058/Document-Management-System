#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""

import os
import sys

DEFAULT_SETTINGS_MODULE = "config.settings.dev"


def main() -> None:
    # Some developer machines define DJANGO_SETTINGS_MODULE at user scope for a
    # different project. An inherited value of the bare package name (or an
    # empty value) would silently point this project at the wrong settings, so
    # normalise it to the development module. An explicit, fully qualified
    # value (including ``--settings``) is always respected.
    if os.environ.get("DJANGO_SETTINGS_MODULE", "") in ("", "config.settings"):
        os.environ["DJANGO_SETTINGS_MODULE"] = DEFAULT_SETTINGS_MODULE

    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:  # pragma: no cover - environment problem
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
