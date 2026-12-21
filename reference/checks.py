"""Django system checks for the reference app (issue #425).

The canon's ``books/books.json`` is read the first time someone opens a book
or a page that lists them. A manifest the loader refuses would otherwise
surface only then, as an error in the middle of a reader's request. Checked
here, it fails ``manage.py check`` and the deploy's ``migrate`` (which runs
the system checks) before anyone asks for a book. A canon without a manifest
passes: it offers no books.
"""

from collections.abc import Sequence
from typing import Any

from django.apps import AppConfig
from django.core.checks import CheckMessage, Error, register

from reference.paths import BOOKS_MANIFEST_FILE

from . import books
from .books import BooksManifestError, load_books

#: The check id a refused ``books/books.json`` reports under.
BOOKS_MANIFEST_CHECK_ID = "reference.E001"
#: Where the schema is written, for the message's hint.
SCHEMA_HINT = f"The schema is in {books.__name__}'s docstring."


@register()
def check_books_manifest(
    app_configs: Sequence[AppConfig] | None = None, **kwargs: Any
) -> list[CheckMessage]:
    """Load the canon's books manifest.

    Args:
        app_configs: The apps being checked, or ``None`` for all; the canon
            belongs to no one app, so it is checked whichever are named.
        **kwargs: Django's other check arguments, unused.

    Returns:
        No messages when the manifest loads or is absent; otherwise an
        :class:`Error` carrying the loader's message, which names the file
        and the field.
    """
    try:
        load_books(BOOKS_MANIFEST_FILE)
    except BooksManifestError as error:
        return [
            Error(
                str(error),
                hint=SCHEMA_HINT,
                id=BOOKS_MANIFEST_CHECK_ID,
            )
        ]
    return []
