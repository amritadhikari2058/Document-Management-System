"""Small file and identifier helpers for the Document Registry."""

from __future__ import annotations

import hashlib

CHUNK_SIZE = 1024 * 1024


def normalize_document_number(value: str) -> str:
    """Collapse all whitespace so numbering stays consistent.

    The format itself is deliberately not validated. Companies use different
    numbering conventions and this task must stay flexible for future
    configurable numbering rules.
    """
    return " ".join(str(value or "").split())


def calculate_sha256(file_obj) -> str:
    """Return the SHA-256 checksum of a file-like object.

    The file position is restored afterwards so the same handle can still be
    stored by the ``FileField``.
    """
    digest = hashlib.sha256()

    try:
        file_obj.seek(0)
    except (AttributeError, OSError):
        pass

    for chunk in iter(lambda: file_obj.read(CHUNK_SIZE), b""):
        digest.update(chunk)

    try:
        file_obj.seek(0)
    except (AttributeError, OSError):
        pass

    return digest.hexdigest()


def safe_original_filename(filename: str) -> str:
    """Strip any directory component from a browser-supplied filename."""
    name = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    return name[:255]
