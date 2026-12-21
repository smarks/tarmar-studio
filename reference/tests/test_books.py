"""The canon's downloadable books: the manifest, who may have each, and the
download view (issue #425).

Every manifest and PDF here is a stand-in written under ``tmp_path``; no test
reads the loaded canon's own books.
"""

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import AnonymousUser
from django.test import Client
from django.urls import reverse

from accounts.models import User
from common.test_helpers import (
    TEST_PASSWORD,
    mark_gate_passed,
    without_per_request_tokens,
)
from common.wording import fixed_wording
from reference import books as books_module
from reference.books import (
    Book,
    BooksManifestError,
    book_file,
    books_for,
    load_books,
)
from reference.checks import BOOKS_MANIFEST_CHECK_ID, check_books_manifest
from reference.nav import INTRODUCTION_PAGE, OVERVIEW_PAGE
from reference.paths import (
    CANON_BOOKS_DIR_NAME,
    CANON_BOOKS_MANIFEST_FILE_NAME,
    DEFAULT_CANON_DIR,
    REPO_ROOT,
    PathOutsideRoot,
)
from reference.wording import ReferencePagesWording
from reference.wording import load_pages_wording as load_reference_pages_wording

#: The most a default-canon stand-in book may weigh: it is a placeholder.
STAND_IN_SIZE_LIMIT = 5 * 1024

#: The bytes every stand-in book holds.
STAND_IN_PDF = b"%PDF-1.4\n% a stand-in book for the tests\n%%EOF\n"
MANIFEST_NAME = CANON_BOOKS_MANIFEST_FILE_NAME

PUBLIC_ENTRY: dict[str, Any] = {
    "slug": "public-handbook",
    "title": "Public Handbook",
    "description": "A book anyone may read.",
    "file": "public-handbook.pdf",
    "game_master_only": False,
}
SECOND_PUBLIC_ENTRY: dict[str, Any] = {
    "slug": "second-public-book",
    "title": "Second Public Book",
    "description": "Another book anyone may read.",
    "file": "second-public-book.pdf",
    "game_master_only": False,
}
PRIVATE_ENTRY: dict[str, Any] = {
    "slug": "private-book",
    "title": "Private Book",
    "description": "A book for a Game Master alone.",
    "file": "private-book.pdf",
    "game_master_only": True,
}
ENTRIES = (PUBLIC_ENTRY, SECOND_PUBLIC_ENTRY, PRIVATE_ENTRY)


def book_of(entry: dict[str, Any], directory: Path) -> Book:
    """The :class:`Book` a manifest entry in ``directory`` describes."""
    return Book(**entry, directory=directory)


@pytest.fixture
def books_directory(tmp_path: Path) -> Path:
    """A canon's ``books/`` holding a stand-in PDF for every entry in
    :data:`ENTRIES`, with no manifest yet."""
    directory = tmp_path / CANON_BOOKS_DIR_NAME
    directory.mkdir()
    for entry in ENTRIES:
        (directory / entry["file"]).write_bytes(STAND_IN_PDF)
    return directory


def write_manifest(books_directory: Path, content: object) -> Path:
    """Write ``content`` as the manifest in ``books_directory``.

    Args:
        books_directory: The ``books/`` directory.
        content: The manifest's JSON value, or its text when a ``str``.

    Returns:
        The manifest file.
    """
    manifest = books_directory / MANIFEST_NAME
    text = content if isinstance(content, str) else json.dumps(content)
    manifest.write_text(text, encoding="utf-8")
    return manifest


@pytest.fixture
def seated_books(monkeypatch: pytest.MonkeyPatch, books_directory: Path) -> Path:
    """Make :data:`ENTRIES` the loaded canon's books.

    Returns:
        The ``books/`` directory now standing for the canon's.
    """
    manifest = write_manifest(books_directory, list(ENTRIES))
    monkeypatch.setattr(books_module, "BOOKS_MANIFEST_FILE", manifest)
    return books_directory


# --- The loader -------------------------------------------------------------


def test_a_valid_manifest_loads_every_book_in_order(books_directory: Path) -> None:
    manifest = write_manifest(books_directory, list(ENTRIES))

    assert load_books(manifest) == tuple(
        book_of(entry, books_directory) for entry in ENTRIES
    )


def test_an_absent_manifest_offers_no_books(books_directory: Path) -> None:
    assert load_books(books_directory / MANIFEST_NAME) == ()


def test_an_empty_list_offers_no_books(books_directory: Path) -> None:
    assert load_books(write_manifest(books_directory, [])) == ()


def test_the_loaded_canon_manifest_loads() -> None:
    # The default canon carries no books; any canon's manifest must load.
    assert isinstance(load_books(), tuple)


def _with(entry: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """``entry`` with ``changes`` applied."""
    return {**entry, **changes}


def _without(entry: dict[str, Any], field: str) -> dict[str, Any]:
    """``entry`` without ``field``."""
    return {name: value for name, value in entry.items() if name != field}


MALFORMED_MANIFESTS: dict[str, tuple[object, str]] = {
    "not JSON": ("[{", "is not valid JSON"),
    "not a list": ({"books": []}, "the file must be a list"),
    "an entry that is not an object": (["public-handbook"], "[0] must be an object"),
    "a missing key": ([_without(PUBLIC_ENTRY, "title")], "[0].title is missing"),
    "an extra key": (
        [_with(PUBLIC_ENTRY, author="Somebody")],
        "[0].author is not a field this file takes",
    ),
    "a repeated key": (
        '[{"slug": "a", "slug": "b", "title": "T", "description": "D",'
        ' "file": "public-handbook.pdf", "game_master_only": false}]',
        "repeats the key ['slug']",
    ),
    "a duplicate slug": (
        [PUBLIC_ENTRY, _with(SECOND_PUBLIC_ENTRY, slug=PUBLIC_ENTRY["slug"])],
        "repeats the slug ['public-handbook']",
    ),
    "a slug the URL cannot carry": (
        [_with(PUBLIC_ENTRY, slug="public handbook")],
        "[0].slug must use only letters, digits, hyphens and underscores",
    ),
    "an empty title": ([_with(PUBLIC_ENTRY, title="")], "[0].title must be"),
    "a description over two lines": (
        [_with(PUBLIC_ENTRY, description="One line.\nAnd another.")],
        "[0].description must be one line",
    ),
    "a flag that is not a boolean": (
        [_with(PUBLIC_ENTRY, game_master_only="yes")],
        "[0].game_master_only must be true or false",
    ),
    "a file that is not a PDF": (
        [_with(PUBLIC_ENTRY, file="public-handbook.txt")],
        "[0].file must name a .pdf file",
    ),
    "a file that is missing": (
        [_with(PUBLIC_ENTRY, file="absent.pdf")],
        "[0].file 'absent.pdf' is not a file in",
    ),
    "a file that climbs out of books/": (
        [_with(PUBLIC_ENTRY, file="../outside.pdf")],
        "[0].file '../outside.pdf' is outside",
    ),
}


@pytest.mark.parametrize(
    ("content", "problem"),
    MALFORMED_MANIFESTS.values(),
    ids=MALFORMED_MANIFESTS.keys(),
)
def test_a_malformed_manifest_is_refused_naming_file_and_field(
    books_directory: Path, content: object, problem: str
) -> None:
    # A real PDF beside books/, so a file that climbs out is refused for
    # where it is, not for being missing.
    (books_directory.parent / "outside.pdf").write_bytes(STAND_IN_PDF)
    manifest = write_manifest(books_directory, content)

    with pytest.raises(BooksManifestError) as refusal:
        load_books(manifest)

    assert str(manifest) in str(refusal.value)
    assert problem in str(refusal.value)


def test_a_file_named_by_an_absolute_path_out_of_books_is_refused(
    books_directory: Path,
) -> None:
    outside = books_directory.parent / "outside.pdf"
    outside.write_bytes(STAND_IN_PDF)
    manifest = write_manifest(books_directory, [_with(PUBLIC_ENTRY, file=str(outside))])

    with pytest.raises(BooksManifestError, match="is outside"):
        load_books(manifest)


def test_a_file_that_is_a_symlink_out_of_books_is_refused(
    books_directory: Path,
) -> None:
    outside = books_directory.parent / "outside.pdf"
    outside.write_bytes(STAND_IN_PDF)
    (books_directory / "linked.pdf").symlink_to(outside)
    manifest = write_manifest(books_directory, [_with(PUBLIC_ENTRY, file="linked.pdf")])

    with pytest.raises(BooksManifestError, match="'linked.pdf' is outside"):
        load_books(manifest)


# --- Who may have which book ------------------------------------------------

PUBLIC_SLUGS = [PUBLIC_ENTRY["slug"], SECOND_PUBLIC_ENTRY["slug"]]
EVERY_SLUG = [entry["slug"] for entry in ENTRIES]


@pytest.mark.parametrize(
    ("reader", "expected_slugs"),
    [
        (AnonymousUser(), PUBLIC_SLUGS),
        (User(username="player", is_player=True), PUBLIC_SLUGS),
        (User(username="dm", is_dm=True), EVERY_SLUG),
        (User(username="admin", is_role_admin=True), EVERY_SLUG),
    ],
    ids=["guest", "player", "game master", "admin"],
)
def test_books_for_gives_private_books_only_to_a_game_master_or_admin(
    seated_books: Path, reader: User | AnonymousUser, expected_slugs: list[str]
) -> None:
    assert [book.slug for book in books_for(reader)] == expected_slugs


def test_book_file_is_the_pdf_inside_books(seated_books: Path) -> None:
    assert (
        book_file(book_of(PUBLIC_ENTRY, seated_books))
        == (seated_books / PUBLIC_ENTRY["file"]).resolve()
    )


@pytest.mark.parametrize(
    "file_name",
    ["../outside.pdf", "../../outside.pdf", "/outside.pdf"],
    ids=["one level up", "two levels up", "absolute"],
)
def test_book_file_refuses_a_file_that_climbs_out_of_books(
    books_directory: Path, file_name: str
) -> None:
    (books_directory.parent / "outside.pdf").write_bytes(STAND_IN_PDF)
    book = book_of(_with(PUBLIC_ENTRY, file=file_name), books_directory)

    with pytest.raises(PathOutsideRoot):
        book_file(book)


def test_book_file_refuses_a_symlink_out_of_books(books_directory: Path) -> None:
    outside = books_directory.parent / "outside.pdf"
    outside.write_bytes(STAND_IN_PDF)
    (books_directory / "linked.pdf").symlink_to(outside)
    book = book_of(_with(PUBLIC_ENTRY, file="linked.pdf"), books_directory)

    with pytest.raises(PathOutsideRoot):
        book_file(book)


# --- The download view ------------------------------------------------------


def _client_for(user: User | None) -> Client:
    """A client past the passphrase gate, signed in as ``user`` when given."""
    client = Client()
    if user is not None:
        client.login(username=user.username, password=TEST_PASSWORD)
    mark_gate_passed(client)
    return client


@pytest.fixture
def guest() -> Client:
    return _client_for(None)


@pytest.fixture
def player(db: None) -> Client:
    user = User.objects.create_user(
        username="playeruser", password=TEST_PASSWORD, is_player=True
    )
    return _client_for(user)


@pytest.fixture
def game_master(db: None) -> Client:
    user = User.objects.create_user(
        username="dmuser", password=TEST_PASSWORD, is_dm=True
    )
    return _client_for(user)


def _download(client: Client, slug: str):
    return client.get(reverse("reference:book", args=[slug]))


#: The logger the download view reports an unservable book through.
VIEWS_LOGGER = "reference.views"


@pytest.mark.django_db
def test_a_public_book_is_served_to_a_guest_as_an_inline_pdf(
    seated_books: Path, guest: Client
) -> None:
    response = _download(guest, PUBLIC_ENTRY["slug"])

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == (
        f'inline; filename="{PUBLIC_ENTRY["slug"]}.pdf"'
    )
    assert b"".join(response.streaming_content) == STAND_IN_PDF


@pytest.mark.django_db
def test_every_book_is_marked_private_to_caches(
    seated_books: Path, guest: Client, game_master: Client
) -> None:
    for client, slug in (
        (guest, PUBLIC_ENTRY["slug"]),
        (game_master, PRIVATE_ENTRY["slug"]),
    ):
        response = _download(client, slug)
        assert "private" in response["Cache-Control"], slug


@pytest.mark.django_db
def test_a_head_request_is_answered(seated_books: Path, guest: Client) -> None:
    response = guest.head(reverse("reference:book", args=[PUBLIC_ENTRY["slug"]]))

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"


@pytest.mark.django_db
@pytest.mark.parametrize("reader", ["player", "guest"])
def test_a_private_book_is_answered_as_an_unknown_one(
    seated_books: Path, reader: str, request: pytest.FixtureRequest
) -> None:
    client: Client = request.getfixturevalue(reader)

    unknown_slug = "no-such-book"
    private_response = _download(client, PRIVATE_ENTRY["slug"])
    unknown_response = _download(client, unknown_slug)

    assert private_response.status_code == 404
    assert unknown_response.status_code == 404
    # The not-found page echoes the requested path and carries a fresh script
    # nonce; with those set aside the two answers are the same page.
    assert without_per_request_tokens(
        private_response.content.replace(PRIVATE_ENTRY["slug"].encode(), b"<slug>")
    ) == without_per_request_tokens(
        unknown_response.content.replace(unknown_slug.encode(), b"<slug>")
    )


@pytest.mark.django_db
def test_a_private_book_is_served_to_a_game_master(
    seated_books: Path, game_master: Client
) -> None:
    response = _download(game_master, PRIVATE_ENTRY["slug"])

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert b"".join(response.streaming_content) == STAND_IN_PDF


@pytest.mark.django_db
def test_an_unknown_slug_is_not_found(seated_books: Path, game_master: Client) -> None:
    assert _download(game_master, "no-such-book").status_code == 404


@pytest.mark.django_db
def test_a_post_is_refused(seated_books: Path, guest: Client) -> None:
    response = guest.post(reverse("reference:book", args=[PUBLIC_ENTRY["slug"]]))

    assert response.status_code == 405


@pytest.mark.django_db
@pytest.mark.parametrize(
    "requested_path",
    [
        "books/..%2Foutside/",
        "books/..%2F..%2Fsettings/",
        "books/public-handbook.pdf/",
        "books/%2Fetc%2Fpasswd/",
        "books/public-handbook/../outside/",
    ],
)
def test_the_url_pattern_sends_path_tricks_to_no_book(
    seated_books: Path, game_master: Client, requested_path: str
) -> None:
    """A slug segment carries no ``/`` or ``.``, so none of these reaches the
    download view; :func:`book_file`'s own refusals are tested above."""
    (seated_books.parent / "outside.pdf").write_bytes(STAND_IN_PDF)

    response = game_master.get(f"/tarmar/reference/{requested_path}")

    assert response.get("Content-Type") != "application/pdf"
    assert not response.streaming


@pytest.mark.django_db
def test_a_book_swapped_for_a_symlink_out_of_books_is_not_found(
    seated_books: Path, guest: Client, caplog: pytest.LogCaptureFixture
) -> None:
    # Loaded while the file was a real PDF in books/, then replaced.
    books_for(AnonymousUser())
    outside = seated_books.parent / "outside.pdf"
    outside.write_bytes(STAND_IN_PDF)
    book_path = seated_books / PUBLIC_ENTRY["file"]
    book_path.unlink()
    book_path.symlink_to(outside)

    with caplog.at_level(logging.ERROR, logger=VIEWS_LOGGER):
        response = _download(guest, PUBLIC_ENTRY["slug"])

    assert response.status_code == 404
    [record] = [
        log_record for log_record in caplog.records if log_record.name == VIEWS_LOGGER
    ]
    assert PUBLIC_ENTRY["slug"] in record.getMessage()
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], PathOutsideRoot)


@pytest.mark.django_db
def test_a_book_whose_file_has_gone_is_not_found(
    seated_books: Path, guest: Client, caplog: pytest.LogCaptureFixture
) -> None:
    books_for(AnonymousUser())
    (seated_books / PUBLIC_ENTRY["file"]).unlink()

    with caplog.at_level(logging.ERROR, logger=VIEWS_LOGGER):
        response = _download(guest, PUBLIC_ENTRY["slug"])

    assert response.status_code == 404
    [record] = [
        log_record for log_record in caplog.records if log_record.name == VIEWS_LOGGER
    ]
    assert PUBLIC_ENTRY["slug"] in record.getMessage()
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], FileNotFoundError)


# --- The system check -------------------------------------------------------


def test_the_check_passes_the_loaded_canon() -> None:
    assert check_books_manifest() == []


def test_the_check_reports_a_malformed_manifest(
    monkeypatch: pytest.MonkeyPatch, books_directory: Path
) -> None:
    manifest = write_manifest(books_directory, [_without(PUBLIC_ENTRY, "file")])
    monkeypatch.setattr("reference.checks.BOOKS_MANIFEST_FILE", manifest)

    messages = check_books_manifest()

    assert [message.id for message in messages] == [BOOKS_MANIFEST_CHECK_ID]
    assert "[0].file is missing" in messages[0].msg


# --- The overview's list of books -------------------------------------------

OVERVIEW_URL = reverse("reference:index")
BOOKS_BLOCK = 'id="reference-books"'


def _book_link(entry: dict[str, Any]) -> str:
    """The anchor the overview gives a book, as the template writes it."""
    url = reverse("reference:book", args=[entry["slug"]])
    return f'<a href="{url}" type="application/pdf">{entry["title"]}</a>'


@pytest.fixture
def fixed_reference_words(settings: Any) -> ReferencePagesWording:
    """Run under words in which each sentence names its own table and key."""
    words = fixed_wording(ReferencePagesWording)
    settings.REFERENCE_PAGES_WORDING = words
    return words


@pytest.mark.django_db
def test_the_overview_lists_a_guest_the_public_books_in_the_configured_words(
    seated_books: Path, guest: Client, fixed_reference_words: ReferencePagesWording
) -> None:
    page = guest.get(OVERVIEW_URL).content.decode()

    assert BOOKS_BLOCK in page
    assert fixed_reference_words.books.heading in page
    assert fixed_reference_words.books.intro in page
    for entry in (PUBLIC_ENTRY, SECOND_PUBLIC_ENTRY):
        assert _book_link(entry) in page
        assert entry["description"] in page
    assert PRIVATE_ENTRY["title"] not in page
    assert reverse("reference:book", args=[PRIVATE_ENTRY["slug"]]) not in page


@pytest.mark.django_db
def test_the_overview_lists_a_player_the_public_books_alone(
    seated_books: Path, player: Client
) -> None:
    page = player.get(OVERVIEW_URL).content.decode()

    for entry in (PUBLIC_ENTRY, SECOND_PUBLIC_ENTRY):
        assert _book_link(entry) in page
        assert entry["description"] in page
    assert PRIVATE_ENTRY["title"] not in page
    assert reverse("reference:book", args=[PRIVATE_ENTRY["slug"]]) not in page


@pytest.mark.django_db
def test_the_overview_lists_a_game_master_every_book_in_order(
    seated_books: Path, game_master: Client
) -> None:
    page = game_master.get(OVERVIEW_URL).content.decode()

    positions = [page.index(_book_link(entry)) for entry in ENTRIES]
    assert positions == sorted(positions)
    assert PRIVATE_ENTRY["description"] in page


@pytest.mark.django_db
def test_the_overview_by_its_own_path_lists_the_books_too(
    seated_books: Path, guest: Client
) -> None:
    page = guest.get(reverse("reference:view", args=[OVERVIEW_PAGE])).content
    assert _book_link(PUBLIC_ENTRY).encode() in page


@pytest.mark.django_db
def test_the_books_sit_under_the_page_text_and_above_the_invitation(
    seated_books: Path, guest: Client
) -> None:
    page = guest.get(OVERVIEW_URL).content.decode()
    article = page[page.index('<article class="content">') :]

    assert 0 < article.index(BOOKS_BLOCK) < article.index('id="play-prompt"')


@pytest.mark.django_db
def test_no_books_for_the_reader_leaves_no_block(
    monkeypatch: pytest.MonkeyPatch,
    books_directory: Path,
    guest: Client,
    fixed_reference_words: ReferencePagesWording,
) -> None:
    manifest = write_manifest(books_directory, [PRIVATE_ENTRY])
    monkeypatch.setattr(books_module, "BOOKS_MANIFEST_FILE", manifest)

    page = guest.get(OVERVIEW_URL).content.decode()

    assert BOOKS_BLOCK not in page
    assert fixed_reference_words.books.heading not in page


@pytest.mark.django_db
def test_a_canon_without_books_leaves_no_block(
    monkeypatch: pytest.MonkeyPatch, books_directory: Path, game_master: Client
) -> None:
    monkeypatch.setattr(
        books_module, "BOOKS_MANIFEST_FILE", books_directory / MANIFEST_NAME
    )

    assert BOOKS_BLOCK not in game_master.get(OVERVIEW_URL).content.decode()


@pytest.mark.django_db
def test_another_page_lists_no_books(seated_books: Path, game_master: Client) -> None:
    page = game_master.get(reverse("reference:view", args=[INTRODUCTION_PAGE]))

    assert page.status_code == 200
    assert BOOKS_BLOCK not in page.content.decode()


# --- The words and the default canon's stand-ins ----------------------------


def test_the_shipped_words_load_and_settings_hold_the_named_file() -> None:
    shipped = load_reference_pages_wording(
        REPO_ROOT / "config" / "reference-pages.toml"
    )

    assert shipped.books.heading
    assert (
        load_reference_pages_wording(django_settings.REFERENCE_PAGES_WORDING_FILE)
        == django_settings.REFERENCE_PAGES_WORDING
    )


def test_the_default_canon_offers_a_public_and_a_game_master_book() -> None:
    stand_ins = load_books(
        DEFAULT_CANON_DIR / CANON_BOOKS_DIR_NAME / CANON_BOOKS_MANIFEST_FILE_NAME
    )

    assert any(not book.game_master_only for book in stand_ins)
    assert any(book.game_master_only for book in stand_ins)
    for book in stand_ins:
        assert book_file(book).read_bytes().startswith(b"%PDF-")
        assert book_file(book).stat().st_size < STAND_IN_SIZE_LIMIT
