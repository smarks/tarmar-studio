import ast
import functools
import json
import logging
import math
import os
import re
import string
import subprocess
import sys
import threading
import time
import tomllib
import unittest
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import skip
from unittest.mock import Mock, patch

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accounts.models import User
from common.middleware import PublicPathPassphraseMiddleware
from common.refusal_words import refusal_words as common_refusal_words
from common.rolling import Roller, RollRecord
from common.services import ollama_client
from common.theme import CLASSIC_ARENA_THEME
from reference.paths import CANON_DIR_ENV, CANON_TESTS_DIR_NAME, DM_RULES_DIR, REPO_ROOT

if TYPE_CHECKING:
    # The test client's response type exists only in django-stubs.
    from django.test.client import _MonkeyPatchedWSGIResponse as TestResponse

    from characters.models import Character

# What the Tarmar-only tests expect of the loaded canon (issue #921). The
# names they pin are the canon's secrets, so the canon supplies them in this
# file rather than this repository spelling them out; the default canon has
# no such file, and a test that needs a key skips without it (but fails when
# the file is there and the key is not: see skip_unless_canon_expects).
CANON_EXPECTATIONS_FILE = DM_RULES_DIR / CANON_TESTS_DIR_NAME / "expectations.json"


#: How many leading bytes git reads to tell a binary file from text: one with
#: a NUL among them is binary (git's own test, ``buffer_is_binary``).
BINARY_SNIFF_BYTES = 8000


@functools.cache
def tracked_text_files(*pathspecs: str) -> tuple[tuple[Path, str], ...]:
    """Every text file this repository tracks, with its text (#192).

    ``pathspecs`` narrows the listing as ``git ls-files`` takes them (``"*.html"``);
    none lists every tracked file. A file the working tree no longer has is
    left out, as is a binary one (an image), as git leaves it out of a diff.
    The rest decode as strict UTF-8, so a tracked text file that is not UTF-8
    fails the test that reads it rather than being read with its bytes
    replaced.
    """
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--", *pathspecs],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    files: list[tuple[Path, str]] = []
    for name in listing.split("\0"):
        path = REPO_ROOT / name
        if not name or not path.is_file():
            continue
        content = path.read_bytes()
        if b"\0" in content[:BINARY_SNIFF_BYTES]:
            continue
        files.append((path, content.decode("utf-8")))
    return tuple(files)


def written_wording(path: Path) -> dict[str, Any]:
    """A wording file as it is written, its role placeholders unfilled.

    ``common.wording.load_wording`` fills each sentence's roles as it reads
    the file (tarmar-studio #321); a test that needs a sentence as the file
    writes it (a Jest fixture, a search for code that builds it) reads it here.

    Args:
        path: The TOML file, as the setting that names it gives it.

    Returns:
        Its tables, parsed and nothing else.
    """
    return tomllib.loads(path.read_text(encoding="utf-8"))


def studio_modules() -> Iterator[tuple[str, ast.Module]]:
    """Each tracked Python module the studio runs, with its parsed tree.

    Tests, test helpers and migrations are left out; a module is named by its
    path from the repository root (``"characters/combat.py"``).
    """
    for path, text in tracked_text_files("*.py"):
        relative = path.relative_to(REPO_ROOT)
        if (
            "tests" in relative.parts
            or "migrations" in relative.parts
            or relative.name.startswith("test")
        ):
            continue
        yield relative.as_posix(), ast.parse(text, filename=str(relative))


def load_canon_expectations(path: Path = CANON_EXPECTATIONS_FILE) -> dict[str, Any]:
    """The loaded canon's test expectations, or none when it has no file.

    Args:
        path: The canon's ``tests/expectations.json``.

    Returns:
        The file's object; empty when the file is absent.

    Raises:
        ValueError: The file is not a JSON object.
    """
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must hold a JSON object")
    return data


CANON_EXPECTATIONS: dict[str, Any] = load_canon_expectations()


def skip_unless_canon_expects(
    key: str, path: Path = CANON_EXPECTATIONS_FILE
) -> Callable[[Any], Any]:
    """Skip a test when the loaded canon has no expectations file at all.

    A canon without ``tests/expectations.json`` (the default canon) skips the
    test. A canon with the file must supply ``key``: when it does not, the
    test fails rather than skips (#922), because a Tarmar-only test that
    quietly skips under the Tarmar canon checks nothing.

    Args:
        key: The expectation the test reads from :data:`CANON_EXPECTATIONS`.
        path: The canon's ``tests/expectations.json``.

    Returns:
        A decorator for a test method or a test case class.

    Raises:
        ValueError: The file is not a JSON object.
    """
    if not path.is_file():
        return skip(
            f"the loaded canon has no {path.name} to supply {key!r} "
            "(the Tarmar canon's does)"
        )
    if key in load_canon_expectations(path):
        return lambda test: test
    message = f"{path} supplies no {key!r}, which this test needs"

    def failing(test_method: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(test_method)
        def fail_for_the_missing_key(self: Any, *args: Any, **kwargs: Any) -> None:
            self.fail(message)

        return fail_for_the_missing_key

    def decorate(test: Any) -> Any:
        if isinstance(test, type):
            for name in dir(test):
                if name.startswith("test"):
                    setattr(test, name, failing(getattr(test, name)))
            return test
        return failing(test)

    return decorate


# The password every test user is created with. Strong enough to pass the
# project's password validators when a test drives the real signup form.
TEST_PASSWORD = "GalleonMist7q"

#: A hostname the tests give the arena's theme. Not a real deployment name:
#: which host wears which theme is deployment config (``THEME_HOSTS``), and a
#: test that hard-coded the production host would pin the wrong thing.
ARENA_HOST = "melee.example.com"
#: For a test, or a class of them, that asks for a page on the arena's host:
#: the settings under which that host is answered and wears the arena's theme.
with_arena_host = override_settings(
    ALLOWED_HOSTS=["testserver", ARENA_HOST],
    THEME_HOSTS={ARENA_HOST: CLASSIC_ARENA_THEME.key},
)

#: The address Django's test client arrives from (its default ``REMOTE_ADDR``),
#: and the one the per-address limiters key on in a test. The browser specs
#: declare the same once in ``e2e/django.js``.
TEST_CLIENT_ADDRESS = "127.0.0.1"


#: What a rendered page carries that differs on every render, for a test that
#: compares two renders of the same page (issues #929, #178): the masked CSRF
#: token in base.html's meta tag and in a form's hidden field, and the nonce
#: on an inline <script> block, minted per response for the
#: Content-Security-Policy.
PER_REQUEST_TOKENS = (
    re.compile(rb'name="csrf-token" content="[^"]*"'),
    re.compile(rb'name="csrfmiddlewaretoken" value="[^"]*"'),
    re.compile(rb' nonce="[^"]*"'),
)


#: Imports WeasyPrint as the PDF export does, with the warning it gives for a
#: library it asks for and cannot find made an error (issues #218, #254).
WEASYPRINT_IMPORT = [
    sys.executable,
    "-W",
    "error::DeprecationWarning",
    "-c",
    "import weasyprint",
]


def assert_weasyprint_loads(environment: Mapping[str, str]) -> None:
    """Fail unless WeasyPrint loads every native library it asks for (#254).

    The PDF tests used to skip where WeasyPrint would not import, so a machine
    without its libraries passed with no PDF ever rendered. They now fail
    there, and this says why. The import runs in a fresh process: macOS reads
    the library path only when a process starts, and a module already
    imported in this one would not warn again.

    Args:
        environment: The environment the PDF export would run in: the
            suite's own, or the one ``./run`` gives the server.

    Raises:
        AssertionError: WeasyPrint did not import cleanly; the message holds
            what it printed.
    """
    imported = subprocess.run(
        WEASYPRINT_IMPORT,
        env=dict(environment),
        capture_output=True,
        text=True,
        check=False,
    )
    if imported.returncode != 0:
        raise AssertionError(
            "WeasyPrint cannot load its native libraries, so no PDF can be "
            "rendered. Run the suite through ./run, which gives macOS the "
            "Homebrew library path, with Pango installed (brew install pango); "
            "on Linux install scripts/ci-runner-linux/weasyprint-apt-packages.txt."
            f"\n{imported.stderr}"
        )


def run_python(*arguments: str, canon_dir: Path | None = None) -> str:
    """Run ``python *arguments`` from the repository root, in its own process.

    Args:
        *arguments: What follows ``python`` on the command line.
        canon_dir: The canon the process loads, in place of the environment's.

    Returns:
        The process's standard output and then its standard error.
    """
    environment = {**os.environ, "DEBUG": "true"}
    if canon_dir is not None:
        environment[CANON_DIR_ENV] = str(canon_dir)
    completed = subprocess.run(
        [sys.executable, *arguments],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout + completed.stderr


def without_per_request_tokens(page: bytes) -> bytes:
    """``page`` with every per-render token blanked, so two renders compare.

    Args:
        page: A response's body.

    Returns:
        The body with the CSRF tokens and the script nonces taken out.
    """
    for token in PER_REQUEST_TOKENS:
        page = token.sub(b"", page)
    return page


#: Markup is read the way a browser reads it, with the standard library's
#: HTML parser, never matched by regular expression: the parser lowercases tag
#: and attribute names, takes quoted and unquoted values alike, and skips HTML
#: comments. The template sweep (common.tests.test_no_inline_scripts) and the
#: policy tests (common.tests.test_csp) share the collector below.
SCRIPT_ELEMENT = "script"
SOURCE_ATTRIBUTE = "src"
NONCE_ATTRIBUTE = "nonce"
NONCE_VALUE = "{{ csp_nonce }}"
TYPE_ATTRIBUTE = "type"
DATA_BLOCK_TYPE = "application/json"
HANDLER_PREFIX = "on"
#: The attributes a browser follows as a URL, where ``javascript:`` runs.
URL_ATTRIBUTES = frozenset({"href", "src", "action"})
JAVASCRIPT_SCHEME = "javascript:"


@dataclass
class ScriptTag:
    """One ``<script>`` start tag: its text as written and its attributes."""

    text: str
    attributes: dict[str, str | None]

    @property
    def runs_inline(self) -> bool:
        """True when the block runs script of its own and carries no nonce."""
        return (
            SOURCE_ATTRIBUTE not in self.attributes
            and self.attributes.get(TYPE_ATTRIBUTE) != DATA_BLOCK_TYPE
            and self.attributes.get(NONCE_ATTRIBUTE) != NONCE_VALUE
        )


@dataclass
class PolicyFindings:
    """What the policy cares about in one template's markup."""

    script_tags: list[ScriptTag] = field(default_factory=list)
    inline_handlers: list[str] = field(default_factory=list)
    javascript_urls: list[str] = field(default_factory=list)


class PolicyCollector(HTMLParser):
    """Gathers every ``<script>`` start tag, ``on*`` attribute and
    ``javascript:`` URL attribute, as the browser would see them."""

    def __init__(self) -> None:
        super().__init__()
        self.findings = PolicyFindings()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == SCRIPT_ELEMENT:
            self.findings.script_tags.append(
                ScriptTag(text=self.get_starttag_text() or "", attributes=dict(attrs))
            )
        for name, value in attrs:
            if name.startswith(HANDLER_PREFIX):
                self.findings.inline_handlers.append(name)
            if (
                name in URL_ATTRIBUTES
                and value is not None
                and value.strip().casefold().startswith(JAVASCRIPT_SCHEME)
            ):
                self.findings.javascript_urls.append(f'{name}="{value}"')

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


def findings_in(markup: str) -> PolicyFindings:
    """Parse ``markup`` and return what the policy cares about in it."""
    collector = PolicyCollector()
    collector.feed(markup)
    collector.close()
    return collector.findings


class InnerMarkupCollector(HTMLParser):
    """Collects the markup inside the element with ``element_id``, as written.

    Tags are written back as the parser saw them (lowercased names, values in
    double quotes), text and references untouched. Nesting is counted on the
    container's own tag name, so a nested element of the same name does not
    close it early; void elements inside need no end tag and count nothing.
    """

    def __init__(self, element_id: str) -> None:
        super().__init__(convert_charrefs=False)
        self.element_id = element_id
        self.parts: list[str] = []
        self.found = False
        self._container: str | None = None
        self._depth = 0

    @property
    def inside(self) -> bool:
        return self._container is not None

    def _tag_text(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        attributes = "".join(
            f" {name}" if value is None else f' {name}="{value}"'
            for name, value in attrs
        )
        return f"<{tag}{attributes}"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.inside:
            if tag == self._container:
                self._depth += 1
            self.parts.append(self._tag_text(tag, attrs) + ">")
        elif dict(attrs).get("id") == self.element_id:
            self._container = tag
            self.found = True

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.inside:
            self.parts.append(self._tag_text(tag, attrs) + "/>")

    def handle_endtag(self, tag: str) -> None:
        if not self.inside:
            return
        if tag == self._container:
            if self._depth == 0:
                self._container = None
                return
            self._depth -= 1
        self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self.inside:
            self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if self.inside:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self.inside:
            self.parts.append(f"&#{name};")


def inner_markup_of(page: str, element_id: str) -> str:
    """The markup inside the element with ``element_id`` on ``page``.

    Args:
        page: A rendered page.
        element_id: The ``id`` of the element whose contents are wanted.

    Returns:
        The element's inner markup, as :class:`InnerMarkupCollector` writes it.

    Raises:
        AssertionError: If no element on the page carries that id.
    """
    collector = InnerMarkupCollector(element_id)
    collector.feed(page)
    collector.close()
    assert collector.found, f"no element with id {element_id!r} on the page"
    return "".join(collector.parts)


def filled_as_printed(sentence: str, **markup: str) -> str:
    """A configured sentence as a page prints it once it is filled.

    The expected side of a test, built apart from the code that fills a
    sentence (:func:`common.wording.fill_with_markup`): the sentence escaped,
    and each name replaced by the markup given. Its roles were filled as the
    file loaded (#321). Under :func:`common.wording.fixed_wording` a sentence carries every name
    it may use, so this also shows what filled each one.

    Args:
        sentence: The configured sentence.
        **markup: The markup standing for each of its names, such as a link
            the sentence ends on.

    Returns:
        The sentence as the page's markup has it.
    """
    return str(escape(sentence)).format(**markup)


def menu_of(html: str) -> str:
    """The site menu's markup, cut out of a whole page.

    Args:
        html: A rendered page.

    Returns:
        Everything inside ``<nav class="menu" id="menu">``.
    """
    start = html.index('<nav class="menu" id="menu">')
    return html[start : html.index("</nav>", start)]


def main_of(html: str) -> str:
    """The page's ``<main>`` element, without the header, menu and footer.

    A search for what a page must not say belongs here: the footer prints the
    running commit's id and date, which can hold a short string such as a
    dice expression (tarmar-studio #302).

    Args:
        html: A rendered page.

    Returns:
        The ``<main>`` element's markup.
    """
    start = html.index("<main ")
    return html[start : html.index("</main>", start)]


def forms_of_class(page: str, form_class: str) -> list[str]:
    """Each of a page's forms of one class, from its opening tag to its
    closing one.

    Args:
        page: The page's HTML.
        form_class: The forms' class.
    """
    return re.findall(rf'<form [^>]*class="{form_class}">.*?</form>', page, re.DOTALL)


def mark_gate_passed(client: Client) -> None:
    """Mark a test client's session as past the passphrase gate.

    Logging in or out flushes the session, so tests that do either re-plant
    the flag afterwards.

    Args:
        client: The Django test client whose session to mark.
    """
    session = client.session
    session[PublicPathPassphraseMiddleware.SESSION_FLAG] = True
    session.save()


def logged_exception(record: logging.LogRecord) -> BaseException:
    """The exception a log record was written with, traceback and all (#13).

    A view that keeps an exception's text from the page must still log it;
    this is how a test reads back what was logged.

    Args:
        record: One of the records ``assertLogs`` captured.

    Returns:
        The exception logged with ``record``.

    Raises:
        AssertionError: The record was logged without an exception.
    """
    if record.exc_info is None or record.exc_info[1] is None:
        raise AssertionError(f"logged without a traceback: {record.getMessage()}")
    return record.exc_info[1]


def sentence_parts(sentence: str) -> list[str]:
    """The runs of a configured sentence's text that stay the same whatever
    fills its ``{names}``, for a test that cannot know every value (#136).

    The shipped wording files are Spencer's to edit, so a test checks that
    each of these runs is in what the server wrote, never the sentence as
    shipped. ``e2e/refusals.js``'s ``refusalFixedParts`` is the same for a
    browser test.

    Args:
        sentence: A sentence as configured, with its ``{names}``.

    Returns:
        The non-empty runs between the names, stripped.
    """
    runs = (text.strip() for text, *_rest in string.Formatter().parse(sentence))
    return [run for run in runs if run]


def too_long_refusal(label: str, limit: int) -> str:
    """The configured refusal of ``label`` one character past ``limit``.

    Args:
        label: The field as the refusal names it.
        limit: The field's limit.
    """
    from characters.constants import too_long

    return too_long(label, "x" * (limit + 1), limit)


def limit_refusal_parts() -> list[str]:
    """The runs of the length refusal that stay the same for every field."""
    return sentence_parts(common_refusal_words().text_limits.too_long)


def says(text: str, sentence: str, *values: object) -> bool:
    """Whether ``text`` carries ``sentence``'s fixed runs and each of ``values``.

    Args:
        text: What the server wrote.
        sentence: The configured sentence it should have been written in.
        *values: What filled some of its names (a name, a number).
    """
    return all(part in text for part in sentence_parts(sentence)) and all(
        str(value) in text for value in values
    )


def assert_failure_answered_in_json(
    test_case: TestCase,
    send: "Callable[[], TestResponse]",
    *,
    logger_name: str,
    secret: str,
) -> None:
    """``send`` meets a server failure and answers it as the endpoints must.

    The shape :func:`common.decorators.internal_errors_logged` gives a JSON
    endpoint's failure (issues #113, #139): status 500, JSON carrying the
    configured sentence and nothing of the error, which is logged under the
    view module's logger with its traceback.

    Args:
        test_case: The running test, for its assertions.
        send: Makes the request, with a service already set to fail with an
            error whose text includes ``secret``.
        logger_name: The view's module, whose logger records the failure.
        secret: Text of the error that must reach the log and not the page.
    """
    with (
        test_case.assertLogs(logger_name, "ERROR") as logs,
        # The 500 itself, which Django logs too; captured, not leaked.
        test_case.assertLogs("django.request", "ERROR"),
    ):
        response = send()
    test_case.assertEqual(response.status_code, 500)
    test_case.assertEqual(response["Content-Type"], "application/json")
    test_case.assertEqual(
        response.json()["error"], common_refusal_words().decorators.request_failed
    )
    test_case.assertNotIn(secret, response.content.decode())
    (record,) = logs.records
    test_case.assertIn(secret, str(logged_exception(record)))
    test_case.assertIsNotNone(record.exc_info and record.exc_info[2])


# Required fields for a test Beast, a plain four-legged biter. ``make_beast``
# below is the shared factory; modules whose tests depend on particular stats
# pass them as overrides.
BEAST_DEFAULTS = {
    "name": "Test Wolf",
    "slug": "test-wolf",
    "category": "mammals",
    "description": "A test wolf.",
    "strength": 12,
    "dexterity": 14,
    "intelligence": 5,
    "wisdom": 5,
    "constitution": 12,
    "charisma": 4,
    "fatigue_pool": 30,
    "body_pool": 20,
    "movement": 12,
    "attacks": [{"name": "Bite", "damage": "1d6+1", "weapon_class": "Piercing"}],
}


def make_beast(*, save: bool = True, **overrides):
    """Build a bestiary Beast for tests from ``BEAST_DEFAULTS``.

    Args:
        save: Create the row when True; return an unsaved instance when False.
        **overrides: Any ``Beast`` field, overriding or adding to the defaults.

    Returns:
        The ``bestiary.models.Beast``, saved unless ``save`` is False.
    """
    from bestiary.models import Beast

    fields = {**BEAST_DEFAULTS, **overrides}
    fields["attacks"] = [dict(attack) for attack in fields["attacks"]]
    if not save:
        return Beast(**fields)
    return Beast.objects.create(**fields)


# The ten keyword arguments every hand-built test Character repeats, in the
# model's field order. `create_character` below is the shared factory; new test
# modules should call it rather than restating these.
CHARACTER_DEFAULTS = {
    "name": "Test Character",
    "strength": 14,
    "dexterity": 12,
    "intelligence": 10,
    "wisdom": 13,
    "constitution": 15,
    "charisma": 8,
    "appearance_roll": "3",
    "height_roll": "4",
    "weight_roll": "3",
    "fatigue_roll": 7,
}


class FacesRoller(Roller):
    """A roller whose every roll lands on the faces given, whatever the dice.

    For a test that needs a check or a save to show particular dice: the
    record keeps the dice asked for and its purpose, with the faces given and
    their sum as the total.
    """

    def __init__(self, *faces: int) -> None:
        super().__init__(seed=0)
        self.faces_to_give = faces

    def roll(
        self,
        specification: str,
        *,
        purpose: str,
        modifier: int = 0,
        target_number: int | None = None,
        outcome: str | None = None,
    ) -> RollRecord:
        """Roll ``specification`` as :class:`Roller` does, on the faces given."""
        record = super().roll(
            specification,
            purpose=purpose,
            modifier=modifier,
            target_number=target_number,
            outcome=outcome,
        )
        return replace(record, faces=self.faces_to_give, total=sum(self.faces_to_give))


def create_character(user, **overrides):
    """Create a Character for tests, with sane defaults for the required fields.

    Args:
        user: The owning ``accounts.User``.
        **overrides: Any ``Character`` field, overriding ``CHARACTER_DEFAULTS``
            or adding optional fields (``skills``, ``equipment``, ...).

    Returns:
        The saved ``characters.models.Character``.
    """
    from characters.models import Character

    fields = {**CHARACTER_DEFAULTS, **overrides}
    return Character.objects.create(user=user, **fields)


def tire_to(character: "Character", fatigue_left: int) -> None:
    """Leave ``character`` with ``fatigue_left`` Fatigue and Body untouched."""
    fatigue = character.fatigue
    assert fatigue is not None
    character.fatigue_damage = fatigue - fatigue_left
    character.save()


def make_dying(character: "Character") -> None:
    """Body at minus half its starting value: a save is due, unpenalized."""
    body = character.body
    assert body is not None
    character.body_damage = body + math.ceil(body / 2)
    character.save()


def post_character_file(client: Client, body: bytes) -> "TestResponse":
    """Send ``body`` through the character import form, as ``client``'s user."""
    upload = SimpleUploadedFile("character.json", body, content_type="application/json")
    return client.post(reverse("characters:import"), {"file": upload})


def imported_character(response: "TestResponse") -> "Character":
    """The character an import's ``response`` says it made; fails if refused."""
    from characters.models import Character

    assert response.status_code == 200, response.content.decode()[:400]
    return Character.objects.get(pk=json.loads(response.content)["character_id"])


def import_character(client: Client, payload: dict[str, Any]) -> "Character":
    """Import ``payload``, an export as its JSON reads, as ``client``'s user."""
    return imported_character(
        post_character_file(client, json.dumps(payload).encode("utf-8"))
    )


class FakeMonotonicClock:
    """A stand-in for ``time.monotonic`` that moves only when told to.

    Patched in as the code's clock, it makes a test measure the time the test
    says passed, however loaded the machine is. It starts at the same fixed
    reading on every machine, never at the real clock's: a deadline taken from
    a real reading of about 510 s came out 2.000000000000057 s away rather
    than 2 (issue #483), where every sum of whole and half seconds from 1000
    is exact.
    """

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        """Move the clock forward by ``seconds``."""
        self.now += seconds


@contextmanager
def clock_in(clock: FakeMonotonicClock, modules: Iterable[str]) -> Iterator[None]:
    """Make ``clock`` the ``time.monotonic`` of each of ``modules``.

    Only those modules' view of ``time``: patching ``time.monotonic`` itself
    hands every other thread in the worker the fake clock too.
    """
    clock_time = Mock(wraps=time, monotonic=clock)
    with ExitStack() as patches:
        for module in modules:
            patches.enter_context(patch(f"{module}.time", clock_time))
        yield


# The module whose ``time.monotonic`` the Ollama client holds a call's
# ``stop_at`` against.
OLLAMA_CLIENT_TIME_MODULES = ("common.services.ollama_client",)


def client_clock(clock: FakeMonotonicClock) -> AbstractContextManager[None]:
    """Make ``clock`` the Ollama client's ``time.monotonic``.

    The client reads the clock once, to turn ``stop_at`` into the time left,
    so a deadline set from ``clock`` leaves exactly what the test gave it
    however long the machine took to get there.
    """
    return clock_in(clock, OLLAMA_CLIENT_TIME_MODULES)


class FakeWallClock:
    """Seconds since the epoch that move only when a test says so."""

    def __init__(self) -> None:
        # The start of a minute, so a 60-second window starts here too.
        self.now: float = 1_800_000_000

    def __call__(self) -> float:
        return float(self.now)

    def advance(self, seconds: float) -> None:
        """Move the clock forward by ``seconds``, a fraction of one included,
        so a test can land between two whole seconds (issue #322)."""
        self.now += seconds

    def aware(self) -> datetime:
        """The clock's time as an aware ``datetime``, as ``timezone.now`` gives."""
        return datetime.fromtimestamp(self(), tz=UTC)


@contextmanager
def limiter_clock(clock: FakeWallClock) -> Iterator[None]:
    """Make ``clock`` the time every rate-limit count is kept by.

    The views' limiter counts in ``RateLimitCounter`` rows, stamped and read
    with ``timezone.now()`` (``common.rate_limit``). origami-auth's views are
    limited by ``origami_common.decorators.rate_limit``, which counts in
    ``CACHES["default"]``, a DatabaseCache: that stamps an entry's expiry from
    ``time.time()`` (the base backend) and compares it with ``tz_now()`` (its
    own module), and since origami-common 0.2.2 the decorator numbers its
    windows from ``time.time()`` too (``create=True``: an older one reads no
    clock of its own). All of them read ``clock`` here, so a test holds both
    limiters to the same windows (issue #320).
    """
    clock_time = Mock(wraps=time, time=clock)
    with (
        patch("common.rate_limit.timezone", Mock(wraps=timezone, now=clock.aware)),
        patch("django.core.cache.backends.base.time", clock_time),
        patch("django.core.cache.backends.db.tz_now", clock.aware),
        patch("origami_common.decorators.time", clock_time, create=True),
    ):
        yield


class BaseTestCase(TestCase):
    """Base test class with common setup and helper methods.

    Deliberately does NOT call ``cache.clear()`` here (issue #109). That was
    filed back when ``CACHES["default"]`` was the process-local LocMemCache,
    which really did carry rate-limit counters from one test into the next.
    Since issue #139, the default cache is DatabaseCache, whose table lives
    in the same database as every model -- and every test here runs as a
    ``django.test.TestCase``, which wraps ``setUp``, the test body, and
    ``tearDown`` in one transaction that gets rolled back afterwards. Any
    ``cache.set()`` a test makes, and every ``RateLimitCounter`` row a limiter
    charges (the views' ``rate_limit`` decorator's included, issue #320),
    rolls back with everything else, so it cannot survive into the next
    test -- within a class or across classes. Verified empirically; see the
    regression test at
    ``accounts.tests.test_login_rate_limit.LoginRateLimitIsolationRegressionTest``.

    This guarantee is specific to ``TestCase``'s rollback, not to Django
    tests generally: ``TransactionTestCase`` isolates by flushing tables
    instead, and ``flush`` only truncates tables backed by a Django model.
    The cache table is created via ``createcachetable`` inside a raw
    ``RunPython`` migration (``common/migrations/0001_create_cache_table.py``),
    so it has no model and ``flush`` leaves it alone -- a
    ``TransactionTestCase`` subclass would need to clear the cache itself.
    No test in this repo currently subclasses ``TransactionTestCase``; if one
    starts to and relies on the cache, clear it in its own ``setUp``. The
    limiters' ``RateLimitCounter`` is a model, so ``flush`` clears that.
    """

    def setUp(self):
        self.client = Client()
        # Bypass passphrase gate for all tests by default
        mark_gate_passed(self.client)

    def create_user(self, username="testuser", password=TEST_PASSWORD, **kwargs):
        """Create a user with the given attributes."""
        return User.objects.create_user(username=username, password=password, **kwargs)

    def create_admin(self, username="adminuser", password=TEST_PASSWORD, **kwargs):
        """Create an admin user."""
        return self.create_user(username, password, is_role_admin=True, **kwargs)

    def create_dm(self, username="dmuser", password=TEST_PASSWORD, **kwargs):
        """Create a DM user."""
        return self.create_user(username, password, is_dm=True, **kwargs)

    def create_player(self, username="playeruser", password=TEST_PASSWORD, **kwargs):
        """Create a player user."""
        return self.create_user(username, password, is_player=True, **kwargs)

    def login_dm(self):
        """Create a DM user, log in as them, and return them."""
        dm = self.create_dm()
        self.login_as(dm)
        return dm

    def login_as(self, user, password=TEST_PASSWORD):
        """Login as the given user."""
        self.client.login(username=user.username, password=password)

    def logout(self):
        """Logout but preserve passphrase gate authentication."""
        self.client.logout()
        mark_gate_passed(self.client)

    def switch_to(self, user, password=TEST_PASSWORD):
        """Sign in as ``user`` in place of whoever is signed in, gate kept.

        Django's ``login()`` flushes the session when the account changes,
        and the passphrase flag goes with it: a test that signed in a second
        user with :meth:`login_as` was then answered the gate page (200) by
        every gated URL, and an assertion of "not 403" passed against it.
        """
        self.logout()
        self.login_as(user, password)

    def post_json(self, url, data):
        """POST JSON data to a URL."""
        return self.client.post(url, json.dumps(data), content_type="application/json")


class SignedInTestCase(BaseTestCase):
    """A test signed in as an ordinary user, ``self.user``."""

    def setUp(self) -> None:
        super().setUp()
        self.user = self.create_user()
        self.login_as(self.user)


class GmChatFightTestCase(BaseTestCase):
    """A Game Master on the GM chat of a session whose fight is under way."""

    def setUp(self) -> None:
        super().setUp()
        from gm.fight import start_fight
        from gm.models import GMSession

        self.game_master = self.create_dm(username="session-gm")
        self.login_as(self.game_master)
        self.session = GMSession.objects.create(name="Road", user=self.game_master)
        self.session.characters.add(create_character(self.game_master, name="Aldwin"))
        self.battle = start_fight(self.session, foes_text="gray wolf", seed=11).battle
        self.chat = f"/tarmar/gm/?session={self.session.pk}"


class GameMasterPageMixin:
    """A page only a Game Master or an admin may open.

    Mixed in ahead of :class:`BaseTestCase`; not a ``TestCase`` itself, so it
    is never collected on its own.
    """

    page_name: str
    """The page's URL name, for ``reverse()``."""

    def open_page(self) -> "TestResponse":
        """GET the page as whoever is signed in."""
        return self.client.get(reverse(self.page_name))

    def test_anonymous_is_redirected_to_login(self) -> None:
        response = self.open_page()
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_player_is_refused(self) -> None:
        # An authenticated non-DM gets PermissionDenied (AccessMixin raises
        # rather than redirecting a user who is already signed in).
        self.login_as(self.create_player())
        self.assertEqual(self.open_page().status_code, 403)

    def test_dm_sees_the_page(self) -> None:
        self.login_dm()
        self.assertEqual(self.open_page().status_code, 200)

    def test_admin_sees_the_page(self) -> None:
        self.login_as(self.create_admin())
        self.assertEqual(self.open_page().status_code, 200)


class MigrationTestCase(TransactionTestCase):
    """Runs one app's migrations forwards and back, and leaves the newest applied."""

    #: The executor needs every app's migrations, not only this test's.
    available_apps = None

    migrated_app: str
    """The label of the app :meth:`migrate_to` runs, set by each subclass."""

    def migrate_to(self, target: str) -> ProjectState:
        """Run :attr:`migrated_app` to ``target`` and return the project state."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([(self.migrated_app, target)])
        executor.loader.build_graph()
        return state

    def tearDown(self) -> None:
        """Leave the database where the rest of the suite expects it."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        # Every app's: running one back takes back the migrations of other
        # apps that depend on it.
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()


# --- GM retrieval fakes (issue #325) ---
# A tiny, deterministic "embedding": word counts over a fixed vocabulary, so a
# query about dragons lands on the dragon page and nowhere else. Shared by the
# gm and cli retrieval tests; no test may reach a real embedding model.
FAKE_EMBED_VOCABULARY = ("dragon", "emperor", "sword", "mana")


def fake_embedder(texts: Sequence[str]) -> list[list[float]]:
    """Bag-of-words vectors over :data:`FAKE_EMBED_VOCABULARY`, one per input."""
    vectors: list[list[float]] = []
    for text in texts:
        words = text.lower().split()
        vectors.append([float(words.count(word)) for word in FAKE_EMBED_VOCABULARY])
    return vectors


def write_fake_corpus(root: Path) -> None:
    """Lay down a three-file canon corpus plus a non-canon proposals page."""
    (root / "public-rules" / "combat").mkdir(parents=True)
    (root / "proposals").mkdir()
    (root / "the-world.md").write_text(
        "# The World\n\nA short opening.\n\n"
        "## Dragons\n\nThe dragon sleeps. Every dragon dreams of dragon gold.\n\n"
        "## The Emperor\n\nThe emperor rules. The emperor never sleeps.\n",
        encoding="utf-8",
    )
    (root / "public-rules" / "combat" / "weapons.md").write_text(
        "# Weapons\n\nA sword is a sword. Pick a sword.\n\n"
        "### Two-handed\n\nA bigger sword.\n",
        encoding="utf-8",
    )
    (root / "public-rules" / "magic.md").write_text(
        "# Magic\n\nMana is spent to cast. Mana returns with rest.\n",
        encoding="utf-8",
    )
    (root / "proposals" / "new-idea.md").write_text(
        "# Proposal\n\nA dragon emperor with a mana sword. Not canon.\n",
        encoding="utf-8",
    )


def format_refusal(test: unittest.TestCase) -> httpx.HTTPStatusError:
    """What Ollama raises for ``format`` on a runner that cannot constrain
    output (tarmar-studio #251), for a test to hand a mocked call.

    The client remembers a refusal for the rest of the process, and no test
    runner resets a module's state between tests: under ``manage.py test``
    one test's refusal sent every later test's structured call straight to
    its fallback (#433). So a test makes a refusal here, and the memory of it
    goes when that test ends. The root conftest fails any test that ends with
    a refusal still remembered, however it was made.

    Args:
        test: The test that will see the refusal; its cleanups forget it.

    Returns:
        The error, on a response whose ``raise_for_status`` raises it, as a
        streamed call reads it.
    """
    test.addCleanup(ollama_client.forget_format_refusals)
    response = Mock(status_code=ollama_client.STRUCTURED_OUTPUT_UNAVAILABLE_STATUS)
    refusal = httpx.HTTPStatusError(
        "structured output is unavailable", request=Mock(), response=response
    )
    response.raise_for_status.side_effect = refusal
    return refusal


# How long the stand-in below holds a response open for the client to hang
# up before it gives up and closes the connection itself. Only a hang-up that
# failed ever reaches it, and giving up is not recorded as a hang-up, so the
# test that hit it fails rather than hangs (issue #955).
STAND_IN_HOLD_SECONDS = 10.0

# Timeouts for a call to the stand-in. The read outlasts the hold, so a held
# response ends by a hang-up or by the stand-in giving up, never by a read
# timeout racing either one (issue #955).
STAND_IN_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=5.0, pool=5.0)


# What the stand-in below says in the body of a request it fails as a dead
# worker would; the client logs it (tarmar-studio #408). Illustrative only:
# the test reads it back from the log, never Ollama's own wording.
RUNNER_FAILED_ERROR = "the stand-in's model worker stopped"


class StallingOllama:
    """A local stand-in for Ollama that holds its response open for a hang-up.

    Issue #887: httpx's read timeout counts from each read, so only a real
    socket shows whether a stalled stream is cut off. The server answers
    ``/api/chat`` in up to three stages:

    - with ``prefill``, nothing at all, headers included, until the client
      hangs up. Like Ollama, it sends its headers only with the first token
      (issue #935), and a non-streaming answer's only once it is written
      (issue #936).
    - the headers and ``tokens``, one NDJSON line each.
    - with ``stall``, nothing more until the client hangs up; without it,
      the end of the response, which with ``error`` is the
      ``{"error": ...}`` line Ollama sends for a failure after its 200
      (tarmar-studio #251) rather than a ``done`` line.

    With ``failures``, the first that many requests are answered
    ``ollama_client.RUNNER_FAILED_STATUS`` and nothing else, as Ollama answers
    one its model's worker died under (tarmar-studio #408); later requests go
    through the stages above.

    No stage waits on the clock (issue #955). A held response ends only when
    the client hangs up (or after :data:`STAND_IN_HOLD_SECONDS`, when it gives
    up), so what a test sees never depends on how quickly a loaded machine
    reaches a point in time. Its events say where it has got to.

    Use as a context manager; ``base_url`` is where it listens. The suite's
    conftest replaces ``ollama_client.open_stream`` for every test, so a test
    that talks to this server patches back the real one, captured at import.

    Attributes:
        requested: Set once a request has been read: the prefill has begun.
        responding: Set once the headers and tokens have gone out.
        hang_ups: The hold each hang-up came in, ``"prefill"`` or ``"stall"``.
        finished: Set once a response has gone out in full.
        closed: Set once a connection's handler is done, so what it recorded
            is final.
        statuses: The status each request was answered with, in order.
    """

    def __init__(
        self,
        tokens: Sequence[str],
        *,
        stall: bool = True,
        prefill: bool = False,
        error: str | None = None,
        failures: int = 0,
    ):
        self.statuses: list[int] = []
        self.requested = threading.Event()
        self.responding = threading.Event()
        self.hang_ups: list[str] = []
        self.finished = threading.Event()
        self.closed = threading.Event()
        self.dropping = threading.Event()
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: object) -> None:
                """Keep the test output quiet."""

            def handle(self) -> None:
                try:
                    super().handle()
                finally:
                    stand_in.closed.set()

            def _send_line(self, payload: dict) -> None:
                line = (json.dumps(payload) + "\n").encode()
                self.wfile.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
                self.wfile.flush()

            def _hold(self, stage: str) -> None:
                """Send nothing until the client hangs up; record it in ``stage``."""
                self.close_connection = True
                self.connection.settimeout(0.02)
                until = time.monotonic() + STAND_IN_HOLD_SECONDS
                while time.monotonic() < until:
                    if stand_in.dropping.is_set():
                        # Hang up mid-response, as a failing server would.
                        return
                    try:
                        if self.connection.recv(1) == b"":
                            break
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                else:
                    # No hang-up came: give up, and record nothing.
                    return
                stand_in.hang_ups.append(stage)

            def _fail_as_a_dead_worker(self) -> None:
                """Answer as Ollama does once the model's worker has died."""
                body = json.dumps({"error": RUNNER_FAILED_ERROR}).encode()
                self.send_response(ollama_client.RUNNER_FAILED_STATUS)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                if len(stand_in.statuses) < failures:
                    stand_in.statuses.append(ollama_client.RUNNER_FAILED_STATUS)
                    self._fail_as_a_dead_worker()
                    return
                stand_in.statuses.append(200)
                stand_in.requested.set()
                if prefill:
                    self._hold("prefill")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for token in tokens:
                    self._send_line({"message": {"content": token}, "done": False})
                stand_in.responding.set()
                if stall:
                    self._hold("stall")
                    return
                if error is None:
                    self._send_line({"message": {"content": ""}, "done": True})
                else:
                    self._send_line({"error": error})
                self.wfile.write(b"0\r\n\r\n")
                stand_in.finished.set()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def drop_connections(self) -> None:
        """Have a stalled response hang up on the client from the server's side."""
        self.dropping.set()

    def __enter__(self) -> "StallingOllama":
        self._thread.start()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._server.shutdown()
        self._server.server_close()


# How long a helper thread waits for its event before giving up, and how
# long a test waits for that thread to end.
ACT_ONCE_SET_SECONDS = 5.0


def act_once_set(
    event: threading.Event, action: Callable[[], None]
) -> threading.Thread:
    """Run ``action`` on a thread of its own once ``event`` is set.

    The thread gives up after :data:`ACT_ONCE_SET_SECONDS` without acting, so
    a test whose event never comes fails rather than leaves it waiting.

    Args:
        event: What the thread waits for, such as a stand-in's ``responding``.
        action: What it then does, such as hanging a call up.

    Returns:
        The started thread, for the test to join.
    """

    def act() -> None:
        if event.wait(ACT_ONCE_SET_SECONDS):
            action()

    thread = threading.Thread(target=act)
    thread.start()
    return thread


def wait_until_set(event: threading.Event, waiting_for: str) -> None:
    """Wait for ``event``, and fail if it is not set within a test's patience.

    For a stand-in that must wait for something the code under test does,
    such as a turn reporting a silence, rather than for a stretch of time: a
    stretch of time races the code, which a loaded machine can hold up past
    it (issue #155).

    Args:
        event: What to wait for.
        waiting_for: What the event means, for the failure.

    Raises:
        AssertionError: ``event`` was not set within
            :data:`ACT_ONCE_SET_SECONDS`.
    """
    if not event.wait(ACT_ONCE_SET_SECONDS):
        raise AssertionError(f"waited {ACT_ONCE_SET_SECONDS}s for {waiting_for}")


def held_until(released: threading.Event, tokens: Iterable[str]) -> Iterator[str]:
    """A stand-in model's ``tokens``, silent until ``released`` is set.

    A model silent for a fixed pause raced the reader of its stream: on a
    loaded machine the reader could be held off past the pause and find the
    first token already waiting, so the silence a test was about was never
    seen (the sweep of issue #155). The test sets ``released`` once the code
    under test has shown it saw the silence.
    """
    wait_until_set(released, "the test to release the model's reply")
    yield from tokens


class _HandFiredTimer:
    """What :class:`HandFiredDeadlines` arms in place of a ``threading.Timer``.

    Attributes:
        interval: The time left the timer was armed with.
    """

    def __init__(self, interval: float, function: Callable[[], None]) -> None:
        self.interval = interval
        self.function = function
        self.daemon = False
        self.started = False
        self.cancelled = False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True


class HandFiredDeadlines:
    """A call's ``stop_at`` passes when the test says so, not when the clock does.

    The Ollama client arms a ``threading.Timer`` for a call's ``stop_at``.
    A real one fires whenever a loaded machine gets round to it, so a test
    that also waits on the stand-in above to reach a stage is a race between
    the two; it lost under full-suite load (issue #955). Inside this context
    ``threading.Timer`` is replaced, for the whole process, by a timer that
    records what it was armed with and fires only on :meth:`pass_deadline`.
    Nothing but the client arms a ``Timer`` in the code these tests run.

    Give the call a ``stop_at`` well beyond the test's own length, so the
    read timeout the client holds to the time left cannot end the call first.

    Attributes:
        timers: Every timer armed, in order.
    """

    def __init__(self) -> None:
        self.timers: list[_HandFiredTimer] = []
        self._helpers: list[threading.Thread] = []
        self._patch = patch("threading.Timer", self._arm)

    def _arm(self, interval: float, function: Callable[[], None]) -> _HandFiredTimer:
        timer = _HandFiredTimer(interval, function)
        self.timers.append(timer)
        return timer

    def pass_deadline(self) -> None:
        """Fire every timer started and not cancelled, as the clock would."""
        for timer in self.timers:
            if timer.started and not timer.cancelled:
                timer.function()

    def pass_deadline_once(self, event: threading.Event) -> None:
        """Pass the deadline from another thread once ``event`` is set.

        The thread is joined when the context ends, so a test that failed
        leaves nothing behind.
        """
        self._helpers.append(act_once_set(event, self.pass_deadline))

    def __enter__(self) -> "HandFiredDeadlines":
        self._patch.start()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._patch.stop()
        for helper in self._helpers:
            helper.join(ACT_ONCE_SET_SECONDS)


@contextmanager
def account_changed_after_read(
    owner: type, reader: str, account_pk: int, **columns: object
) -> Iterator[None]:
    """Change an account's row the moment a view has read it (issue #247).

    ``owner.reader`` is the method a view reads the account through (a
    reset page's ``get_user``, an admin page's ``get_object``). Wrapped
    here, it returns the account as it read it, then ``columns`` are written
    to the row behind its back: the shape of a role grant or a profile save
    landing while the request is in flight. What the view saves afterwards
    has to leave them standing.

    Args:
        owner: The class whose method reads the account.
        reader: That method's name.
        account_pk: The account whose row changes.
        **columns: The columns to write, and their values.

    Yields:
        Nothing; the wrapper is in place inside the block.
    """
    original = getattr(owner, reader)

    def read_then_change(*args: Any, **kwargs: Any) -> Any:
        account = original(*args, **kwargs)
        User.objects.filter(pk=account_pk).update(**columns)
        return account

    with patch.object(owner, reader, read_then_change):
        yield
