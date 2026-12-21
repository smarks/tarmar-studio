"""The words the reference pages show around the canon's own (issue #425).

Content, not code (the house rule of 2026-10-17, issue #77): the heading and
the line above the books the Reference overview offers for download live in
``config/reference-pages.toml``, which Spencer edits with no Python. The
books' own titles and descriptions are the canon's, read from its manifest
(``reference.books``). settings.py reads the file once at startup into
``settings.REFERENCE_PAGES_WORDING`` through :func:`load_pages_wording`;
:func:`common.wording.load_wording` checks it there, so a missing key stops
the server rather than reaching a page.

settings.py imports this module while it is still loading, so nothing here
reads the settings at import time (``django.conf.settings`` is lazy).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from common.wording import load_wording, sentence


@dataclass(frozen=True)
class BooksWords:
    """The block of books under the Reference overview."""

    heading: str = sentence()
    intro: str = sentence()


@dataclass(frozen=True)
class ReferencePagesWording:
    """The whole file: one table per part of a page."""

    books: BooksWords


def load_pages_wording(path: Path) -> ReferencePagesWording:
    """The reference pages' words, read from ``path``.

    Args:
        path: The TOML file, normally ``config/reference-pages.toml`` or
            whatever ``REFERENCE_PAGES_WORDING_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: as :func:`common.wording.load_wording` does.
    """
    return load_wording(path, ReferencePagesWording, "REFERENCE_PAGES_WORDING_FILE")


def pages_words() -> ReferencePagesWording:
    """The loaded words (``settings.REFERENCE_PAGES_WORDING``)."""
    return settings.REFERENCE_PAGES_WORDING
