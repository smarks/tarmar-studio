"""The books a canon offers for download, and who may have each (issue #425).

Which books exist is canon, not code: the loaded canon's ``books/`` directory
(:data:`reference.paths.BOOKS_DIR`) holds the PDFs and a manifest,
``books.json`` (:data:`reference.paths.BOOKS_MANIFEST_FILE`), that lists
them. This repository names none of them; every title and description comes
from the manifest at run time. A canon without a manifest offers no books.

The manifest is a JSON list of objects, one per book, each with exactly these
fields:

- ``slug``: the book's name in its download URL, unique in the manifest and
  made only of the characters a ``<slug:...>`` URL segment accepts.
- ``title``: the book's title, a non-empty string.
- ``description``: one line saying what the book is, a non-empty string with
  no line break.
- ``file``: the name of the book's PDF, which must end in ``.pdf``, exist,
  and stay inside ``books/`` once symlinks are followed.
- ``game_master_only``: ``true`` for a book only a DM or an Admin may have
  (:func:`reference.nav.sees_dm_material`); anyone else is answered as if
  it did not exist.

The manifest is read the strict way every canon rules file is
(:class:`reference.rules_file.RulesFileReader`): a repeated key in one
object, a missing or unknown field, or a value of the wrong type is refused
with the file and the field named. It is read once per process; ``runserver``
restarts when it changes (``reference.apps``), and the ``reference.E001``
system check (``reference.checks``) loads it, so a malformed manifest stops
``manage.py check`` and the deploy's ``migrate`` rather than a download.
"""

import functools
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from django.urls.converters import SlugConverter

from reference.nav import sees_dm_material
from reference.paths import BOOKS_MANIFEST_FILE, PathOutsideRoot, file_inside
from reference.rules_file import RulesFileError, RulesFileReader, repeats_problem

if TYPE_CHECKING:  # pragma: no cover - read by the type checker alone
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

#: The fields every manifest entry carries, and nothing else.
BOOK_FIELDS = ("slug", "title", "description", "file", "game_master_only")
#: The suffix every book's file carries.
BOOK_FILE_SUFFIX = ".pdf"
#: What a slug may be: exactly what the download URL's ``<slug:...>`` accepts,
#: so every book the manifest lists can be asked for.
SLUG_PATTERN = re.compile(rf"\A{SlugConverter.regex}\Z")


class BooksManifestError(RulesFileError):
    """The canon's ``books/books.json`` is malformed.

    The message names the file and the field at fault.
    """


@dataclass(frozen=True)
class Book:
    """One book the canon offers for download.

    The first five attributes are the manifest entry's fields; the sixth is
    where the manifest was read from, so the file is checked against, and
    served from, the one directory.

    Attributes:
        slug: The book's name in its download URL.
        title: The book's title.
        description: One line saying what the book is.
        file: The name of its PDF, inside ``directory``.
        game_master_only: Only a DM or an Admin may have it.
        directory: The ``books/`` directory the manifest sits in.
    """

    slug: str
    title: str
    description: str
    file: str
    game_master_only: bool
    directory: Path


class _BooksManifestReader(RulesFileReader):
    """Reads ``books.json``, naming the file and the field in every refusal."""

    error_class = BooksManifestError

    def book(self, value: Any, field_path: str) -> Book:
        """One manifest entry.

        Args:
            value: The entry's parsed JSON.
            field_path: Where the entry is in the file, e.g. ``[2]``.

        Returns:
            The book, its file checked against the manifest's directory.
        """
        fields = self.json_object(value, field_path, BOOK_FIELDS)
        slug = self.text(fields["slug"], f"{field_path}.slug")
        if not SLUG_PATTERN.match(slug):
            self.fail(
                f"{field_path}.slug",
                f"must use only letters, digits, hyphens and underscores, got {slug!r}",
            )
        description = self.text(fields["description"], f"{field_path}.description")
        if len(description.splitlines()) != 1:
            self.fail(
                f"{field_path}.description",
                f"must be one line, got {description!r}",
            )
        return Book(
            slug=slug,
            title=self.text(fields["title"], f"{field_path}.title"),
            description=description,
            file=self.book_file_name(fields["file"], f"{field_path}.file"),
            game_master_only=self.boolean(
                fields["game_master_only"], f"{field_path}.game_master_only"
            ),
            directory=self.path.parent,
        )

    def book_file_name(self, value: Any, field_path: str) -> str:
        """A book's ``file``: a PDF that exists inside the manifest's directory.

        Args:
            value: The field's parsed JSON.
            field_path: Where the field is in the file.

        Returns:
            The file name, as the manifest writes it.
        """
        file_name = self.text(value, field_path)
        if PurePosixPath(file_name).suffix != BOOK_FILE_SUFFIX:
            self.fail(
                field_path, f"must name a {BOOK_FILE_SUFFIX} file, got {file_name!r}"
            )
        books_directory = self.path.parent
        try:
            book_path = file_inside(books_directory, file_name)
        except PathOutsideRoot:
            self.fail(field_path, f"{file_name!r} is outside {books_directory}")
        if not book_path.is_file():
            self.fail(field_path, f"{file_name!r} is not a file in {books_directory}")
        return file_name

    def books(self, value: Any) -> tuple[Book, ...]:
        """The whole file: a list of books, no two with one slug."""
        self.json_list(value, "the file")
        books = self.entries(value, "", self.book)
        if problem := repeats_problem("slug", (book.slug for book in books)):
            self.fail("the file", problem)
        return books


@functools.cache
def load_books(manifest_file: Path = BOOKS_MANIFEST_FILE) -> tuple[Book, ...]:
    """The books a manifest lists, read once per process for each manifest.

    The canon does not change under a running server; ``runserver`` restarts
    when the manifest changes (``reference.apps``).

    Args:
        manifest_file: The ``books.json`` file; each book's ``file`` is read
            relative to its directory.

    Returns:
        The books, in the manifest's order; empty when there is no manifest.

    Raises:
        BooksManifestError: The manifest is unreadable, is not JSON, repeats
            a key in one object, is not a list, or an entry has a missing or
            unknown field, a value of the wrong type, a slug the download URL
            cannot carry or another entry already has, or a file that is not
            a ``.pdf``, is missing, or lies outside the manifest's directory.
    """
    if not manifest_file.exists():
        return ()
    reader = _BooksManifestReader(manifest_file)
    return reader.books(reader.parsed_file())


def books_for(user: "AbstractBaseUser | AnonymousUser") -> tuple[Book, ...]:
    """The books ``user`` may download, from the loaded canon's manifest.

    Args:
        user: The request's user, signed in or not.

    Returns:
        Every book for a DM or an Admin; the books that are not
        ``game_master_only`` for anyone else.

    Raises:
        BooksManifestError: The manifest is malformed.
    """
    books = load_books(BOOKS_MANIFEST_FILE)
    if sees_dm_material(user):
        return books
    return tuple(book for book in books if not book.game_master_only)


def book_file(book: Book) -> Path:
    """The PDF ``book`` names, checked again to lie inside its ``books/``.

    The manifest's check was made when it was loaded; this one holds the file
    to the same directory (``book.directory``) at the moment it is served,
    should a symlink have replaced it since.

    Args:
        book: A book from the loaded canon's manifest.

    Returns:
        The file's real path. It need not exist any longer.

    Raises:
        PathOutsideRoot: The file now resolves outside ``books/``.
    """
    return file_inside(book.directory, book.file)
