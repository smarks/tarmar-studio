"""The passphrase door each host shows (issue #312).

The host whose theme carries a picture (``Theme.door_picture``; Tarmar Studio)
shows the pictured door: the picture above a card that holds the site's mark,
its name, the lines saying what the site is, the riddle, the field and Enter.
From the wrong guess a hint starts at, and never before, a line under the hint
names where to write, on the door and on the lockout page alike. A signed-in
visitor is shown the same door as anyone else.

Every other host (the classic arena) keeps the plain door, the page as it was
before #312: no picture, no card, no line about writing, and the note that
acknowledges a signed-in visitor (issue #694).

The door's sentences are configuration (``[gate]`` in
``config/common-refusals.toml``), so the tests that read them run under
``fixed_wording`` or read the loaded words back, and none pins what the shipped
file says.
"""

import re
from html import unescape
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.files.images import get_image_dimensions
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils.html import escape

from accounts.login_limit import FAILED_LOGIN_MAX_ATTEMPTS
from accounts.models import User
from common.gate import DEV_GATE_PASSPHRASE, GATE_PATH, gate_help_line
from common.middleware import GateRateLimitMiddleware, door_help
from common.public_paths import LOGIN_PATH
from common.refusal_words import CommonRefusalWords, load_refusal_words, refusal_words
from common.test_helpers import mark_gate_passed
from common.theme import CLASSIC_ARENA_THEME, TARMAR_PICTURE, TARMAR_THEME, THEMES
from common.wording import fixed_wording

if TYPE_CHECKING:
    # The test client's response type exists only in django-stubs.
    from django.test.client import _MonkeyPatchedWSGIResponse as TestResponse

GATED_PAGE = "/tarmar/"
WRONG_PASSPHRASE = "gandalf"
ARENA_HOST = "melee.example.com"
#: One hint, so the tests know which sentence to find the help line under.
TEST_GATE_HINTS = ("Read the door again.",)
TEST_HINT_THRESHOLD = 3

#: What marks the pictured door in the page, as ``templates/gate.html`` writes it.
PICTURE_MARKUP = 'class="door-picture"'
CARD_MARKUP = 'class="door-card"'
ABOUT_MARKUP = 'class="about"'
#: The one paragraph both gate.html and 429.html draw the help line in.
HELP_PARAGRAPH = re.compile(r'<p class="help">(.*?)</p>', re.DOTALL)
HINT_PARAGRAPH = re.compile(r'<p class="hint">(.*?)</p>', re.DOTALL)
FIRST_SUBMIT_BUTTON = re.compile(
    r'<button type="submit"[^>]*>(.*?)</button>', re.DOTALL
)
#: What only the lockout page's phone layout writes (``templates/429.html``):
#: the height a phone shows with its own bars up.
LOCKOUT_PHONE_STYLES = "min-height: 100svh"

with_arena_host = override_settings(
    ALLOWED_HOSTS=["testserver", ARENA_HOST],
    THEME_HOSTS={ARENA_HOST: CLASSIC_ARENA_THEME.key},
)
with_test_hints = override_settings(
    GATE_HINTS=TEST_GATE_HINTS, GATE_HINT_AFTER_WRONG_GUESSES=TEST_HINT_THRESHOLD
)


class DoorTestCase(TestCase):
    """Guessing at a door, on either host."""

    def _guess_wrong(self, host: str = "testserver") -> "TestResponse":
        return self.client.post(
            GATE_PATH, {"passphrase": WRONG_PASSPHRASE}, HTTP_HOST=host
        )

    def _guess_wrong_times(self, count: int, host: str = "testserver") -> None:
        """Spend ``count`` wrong guesses, so the next response is the one under test."""
        for attempt in range(count):
            response = self._guess_wrong(host)
            self.assertEqual(response.status_code, 200, msg=f"prior guess {attempt}")

    def _help_line(self, response: "TestResponse") -> str:
        """The help paragraph's HTML, or a failure if the page has none."""
        match = HELP_PARAGRAPH.search(response.content.decode())
        self.assertIsNotNone(match, "no help paragraph in the response")
        assert match is not None  # for the type checker; the assertion above holds
        return match.group(1)

    def _assert_no_help_line(self, response: "TestResponse") -> None:
        """Neither the help paragraph nor the address is anywhere on the page."""
        page = response.content.decode()
        self.assertNotIn('class="help"', page)
        self.assertNotIn("mailto:", page)
        self.assertNotIn(escape(refusal_words().gate.help_address), page)


class PicturedDoorTest(DoorTestCase):
    """The door Tarmar Studio shows: a picture above a card."""

    def test_the_picture_sits_above_the_card(self) -> None:
        response = self.client.get(GATED_PAGE)
        page = response.content.decode()
        picture = TARMAR_THEME.door_picture
        assert picture is not None

        self.assertContains(response, PICTURE_MARKUP)
        self.assertContains(response, CARD_MARKUP)
        self.assertContains(response, 'class="pictured-door"')
        self.assertLess(page.index(PICTURE_MARKUP), page.index(CARD_MARKUP))
        self.assertIn(f'src="{settings.STATIC_URL}{picture.path}"', page)
        self.assertIn(f'width="{picture.width}" height="{picture.height}"', page)

    def test_the_picture_is_marked_as_decoration(self) -> None:
        """The card names the site and says what it is, so the picture's alt is
        empty and a screen reader starts at the name."""
        page = self.client.get(GATED_PAGE).content.decode()
        picture_tag = re.search(r'<div class="door-picture">(<img[^>]*>)', page)
        assert picture_tag is not None

        self.assertIn('alt=""', picture_tag.group(1))

    def test_the_card_holds_the_mark_the_name_the_riddle_and_the_field(self) -> None:
        response = self.client.get(GATED_PAGE)
        card = response.content.decode().split(CARD_MARKUP, 1)[1]

        mark = TARMAR_THEME.logo
        assert mark is not None
        self.assertIn(
            f'src="{settings.STATIC_URL}{mark.path}" alt="" '
            f'width="{mark.width}" height="{mark.height}"',
            card,
        )
        self.assertIn(f"<h1>{TARMAR_THEME.site_name}</h1>", card)
        self.assertIn("Speak, friend, and enter.", card)
        self.assertIn('<label class="sr-only" for="gate-passphrase">', card)
        self.assertIn('id="gate-passphrase"', card)
        self.assertIn('placeholder="..."', card)
        self.assertIn("autofocus", card)

    def test_enter_is_the_first_submit_button_on_the_page(self) -> None:
        """The browser helpers and the deploy scripts click the first one."""
        page = self.client.get(GATED_PAGE).content.decode()
        first = FIRST_SUBMIT_BUTTON.search(page)
        assert first is not None

        self.assertEqual(first.group(1).strip(), "Enter")

    def test_a_signed_in_visitor_is_shown_the_same_door(self) -> None:
        """No note about the account, the passphrase or the battles (#312)."""
        anonymous = self.client.get(GATED_PAGE).content.decode()
        user = User.objects.create_user(username="atthedoor", password="door-pass-1")
        self.client.force_login(user)

        response = self.client.get(GATED_PAGE)
        signed_in = response.content.decode()

        self.assertNotContains(response, "Signed in as")
        self.assertNotContains(response, user.username)
        self.assertNotContains(response, 'class="signed-in"')
        self.assertNotContains(response, "/tarmar/battles/")
        # The CSRF token is the one thing two renders of the door differ in.
        token = re.compile(r'name="csrfmiddlewaretoken" value="[^"]*"')
        self.assertEqual(token.sub("", signed_in), token.sub("", anonymous))


@with_arena_host
class PlainDoorTest(DoorTestCase):
    """The door the arena host shows: the page as it was before #312."""

    def test_the_plain_door_has_no_picture_card_mark_or_lines_about_the_site(
        self,
    ) -> None:
        response = self.client.get(GATED_PAGE, HTTP_HOST=ARENA_HOST)
        picture, mark = TARMAR_THEME.door_picture, TARMAR_THEME.logo
        assert picture is not None and mark is not None

        self.assertContains(response, 'data-theme="classic-arena"')
        self.assertContains(response, "<body>")
        for pictured_only in (
            PICTURE_MARKUP,
            CARD_MARKUP,
            ABOUT_MARKUP,
            "pictured-door",
            "door-mark",
            picture.path,
            mark.path,
            "<main",
        ):
            with self.subTest(pictured_only=pictured_only):
                self.assertNotContains(response, pictured_only)
        self.assertNotContains(response, escape(refusal_words().gate.about))

    def test_the_plain_door_still_acknowledges_a_signed_in_visitor(self) -> None:
        """The arena's menu links a signed-in visitor to Tarmar Studio, which
        is gated, so this door can still meet one (issue #694)."""
        user = User.objects.create_user(username="atthedoor", password="door-pass-1")
        self.client.force_login(user)

        response = self.client.get(GATED_PAGE, HTTP_HOST=ARENA_HOST)

        self.assertContains(response, 'class="signed-in"')
        self.assertContains(response, "Signed in as")
        self.assertContains(response, user.username)
        self.assertContains(response, "/tarmar/battles/")

    @with_test_hints
    def test_the_plain_door_never_says_where_to_write(self) -> None:
        """Not under its hint, and not on its lockout page."""
        self._guess_wrong_times(TEST_HINT_THRESHOLD - 1, ARENA_HOST)
        with_hint = self._guess_wrong(ARENA_HOST)
        self.assertContains(with_hint, TEST_GATE_HINTS[0])
        self._assert_no_help_line(with_hint)

        self._guess_wrong_times(
            GateRateLimitMiddleware.MAX_ATTEMPTS - TEST_HINT_THRESHOLD, ARENA_HOST
        )
        lockout = self._guess_wrong(ARENA_HOST)
        self.assertEqual(lockout.status_code, 429)
        self.assertContains(lockout, TEST_GATE_HINTS[0], status_code=429)
        self._assert_no_help_line(lockout)
        # Nor is its lockout page restyled: the phone layout is the pictured
        # door's host's alone.
        self.assertNotContains(lockout, LOCKOUT_PHONE_STYLES, status_code=429)


@with_test_hints
class DoorHelpLineTest(DoorTestCase):
    """Where to write shows under the hint, from the same guess, and never before."""

    def _assert_help_line_follows_the_hint(self, response: "TestResponse") -> None:
        page = response.content.decode()
        words = refusal_words().gate
        hint = HINT_PARAGRAPH.search(page)
        help_line = HELP_PARAGRAPH.search(page)
        assert hint is not None and help_line is not None

        self.assertLess(hint.start(), help_line.start())
        self.assertEqual(help_line.group(1), str(gate_help_line()))
        self.assertIn(f'href="mailto:{words.help_address}"', help_line.group(1))

    def test_no_help_line_before_any_guess(self) -> None:
        self._assert_no_help_line(self.client.get(GATED_PAGE))

    def test_no_help_line_on_a_wrong_guess_below_the_threshold(self) -> None:
        for guess in range(1, TEST_HINT_THRESHOLD):
            with self.subTest(guess=guess):
                response = self._guess_wrong()
                self.assertContains(response, "The doors remain shut.")
                self._assert_no_help_line(response)

    def test_the_help_line_shows_from_the_guess_the_hint_starts_at(self) -> None:
        self._guess_wrong_times(TEST_HINT_THRESHOLD - 1)

        at_the_threshold = self._guess_wrong()
        past_it = self._guess_wrong()

        self._assert_help_line_follows_the_hint(at_the_threshold)
        self._assert_help_line_follows_the_hint(past_it)

    def test_the_threshold_is_the_hints_own_setting(self) -> None:
        """One threshold: moving GATE_HINT_AFTER_WRONG_GUESSES moves both."""
        with override_settings(GATE_HINT_AFTER_WRONG_GUESSES=1):
            self._assert_help_line_follows_the_hint(self._guess_wrong())

    def test_the_lockout_page_carries_the_help_line_under_its_hint(self) -> None:
        self._guess_wrong_times(GateRateLimitMiddleware.MAX_ATTEMPTS)

        response = self._guess_wrong()

        self.assertEqual(response.status_code, 429)
        self._assert_help_line_follows_the_hint(response)

    def test_reloading_the_door_shows_no_help_line(self) -> None:
        """Like the hint, the line rides only on the answer to a wrong guess."""
        self._guess_wrong_times(TEST_HINT_THRESHOLD)

        self._assert_no_help_line(self.client.get(GATED_PAGE))

    def test_a_sign_in_lockout_here_has_the_phone_layout_and_no_help_line(
        self,
    ) -> None:
        """The sign-in limiter answers through the same page, with a request
        from this host: the page's phone layout is the host's, so it has it,
        and the line is the gate's alone to pass, so it has none. A real
        lockout, because a 429 built with no request would prove neither."""
        wrong_sign_in = {"username": "nobody-here", "password": "wrong-password-1"}
        for attempt in range(FAILED_LOGIN_MAX_ATTEMPTS):
            answered = self.client.post(LOGIN_PATH, wrong_sign_in)
            self.assertEqual(answered.status_code, 200, msg=f"prior attempt {attempt}")

        response = self.client.post(LOGIN_PATH, wrong_sign_in)

        self.assertEqual(response.status_code, 429)
        self.assertContains(
            response, refusal_words().login.lockout_headline, status_code=429
        )
        self.assertContains(response, LOCKOUT_PHONE_STYLES, status_code=429)
        self._assert_no_help_line(response)


@with_test_hints
@override_settings(COMMON_REFUSAL_WORDS=fixed_wording(CommonRefusalWords))
class TheDoorsWordsFollowTheConfigurationTest(DoorTestCase):
    """The lines about the site, the address and its sentence are read, not typed."""

    def test_the_card_says_what_the_configuration_says(self) -> None:
        response = self.client.get(GATED_PAGE)

        self.assertContains(response, '<p class="about">gate.about</p>')

    def test_the_help_line_is_the_configured_sentence_around_the_configured_address(
        self,
    ) -> None:
        self._guess_wrong_times(TEST_HINT_THRESHOLD - 1)

        on_the_door = self._help_line(self._guess_wrong())

        expected = (
            'gate.help_line <a href="mailto:gate.help_address">gate.help_address</a>'
        )
        self.assertEqual(on_the_door, expected)

        self._guess_wrong_times(
            GateRateLimitMiddleware.MAX_ATTEMPTS - TEST_HINT_THRESHOLD
        )
        lockout = self._guess_wrong()
        self.assertEqual(lockout.status_code, 429)
        self.assertEqual(self._help_line(lockout), expected)


class GateHelpLineTest(SimpleTestCase):
    """``common.gate.gate_help_line`` and ``common.middleware.door_help``."""

    def _words(self, **changed: str) -> CommonRefusalWords:
        fixed = fixed_wording(CommonRefusalWords)
        gate = type(fixed.gate)(**{**vars(fixed.gate), **changed})
        return type(fixed)(**{**vars(fixed), "gate": gate})

    def test_the_sentence_reaches_the_page_as_text(self) -> None:
        """Markup in the configured sentence is escaped; only the link is HTML."""
        words = self._words(
            help_line="Q&A <b>here</b>: {address}", help_address="door@example.com"
        )
        with override_settings(COMMON_REFUSAL_WORDS=words):
            line = str(gate_help_line())

        self.assertEqual(
            line,
            "Q&amp;A &lt;b&gt;here&lt;/b&gt;: "
            '<a href="mailto:door@example.com">door@example.com</a>',
        )

    def test_an_address_is_quoted_for_its_link_and_escaped_for_the_page(self) -> None:
        words = self._words(help_line="{address}", help_address='a "b"<c>@example.com')
        with override_settings(COMMON_REFUSAL_WORDS=words):
            line = str(gate_help_line())

        self.assertIn('href="mailto:a%20%22b%22%3Cc%3E@example.com"', line)
        self.assertIn("a &quot;b&quot;&lt;c&gt;@example.com</a>", line)

    @with_arena_host
    def test_only_a_pictured_door_has_a_help_line(self) -> None:
        """Both doors get a hint; the help line comes with it on one."""
        requests = RequestFactory()

        pictured = door_help(requests.get(GATED_PAGE))
        plain = door_help(requests.get(GATED_PAGE, HTTP_HOST=ARENA_HOST))

        self.assertIn(pictured.hint, settings.GATE_HINTS)
        self.assertEqual(pictured.help_line, gate_help_line())
        self.assertIn(plain.hint, settings.GATE_HINTS)
        self.assertEqual(plain.help_line, "")


@with_arena_host
class ThePictureIsDeclaredOnceTest(TestCase):
    """The door and the home page draw one picture, from one declaration."""

    def test_the_door_carries_the_home_pages_picture(self) -> None:
        self.assertIs(TARMAR_THEME.door_picture, TARMAR_PICTURE)

    def test_the_home_page_draws_it_at_its_declared_size_on_either_host(self) -> None:
        """The arena host serves the home page too, and its theme has no door
        picture, so the page is handed the picture itself."""
        mark_gate_passed(self.client)
        for host in ("testserver", ARENA_HOST):
            with self.subTest(host=host):
                response = self.client.get(GATED_PAGE, HTTP_HOST=host)

                self.assertContains(
                    response,
                    f'src="{settings.STATIC_URL}{TARMAR_PICTURE.path}" alt="Tarmar" '
                    f'class="hero-image" width="{TARMAR_PICTURE.width}" '
                    f'height="{TARMAR_PICTURE.height}"',
                )

    def test_the_header_draws_the_mark_at_the_size_the_theme_says(self) -> None:
        mark = TARMAR_THEME.logo
        assert mark is not None
        mark_gate_passed(self.client)

        response = self.client.get(GATED_PAGE)

        self.assertContains(
            response,
            f'src="{settings.STATIC_URL}{mark.path}" alt="{TARMAR_THEME.site_name}" '
            f'width="{mark.width}" height="{mark.height}"',
        )


class ShippedDoorConfigurationTest(SimpleTestCase):
    """The themes and the wording file as shipped."""

    def test_only_tarmar_studio_has_the_pictured_door(self) -> None:
        self.assertIsNotNone(TARMAR_THEME.door_picture)
        for theme in THEMES.values():
            if theme is not TARMAR_THEME:
                with self.subTest(theme=theme.key):
                    self.assertIsNone(theme.door_picture)

    def test_the_picture_is_a_file_of_the_size_the_theme_says(self) -> None:
        """The page writes the size on the tag to hold the picture's place, so
        a wrong one would squash it."""
        picture = TARMAR_THEME.door_picture
        assert picture is not None
        found = finders.find(picture.path)
        self.assertIsInstance(found, str, f"{picture.path} is not a static file")
        assert isinstance(found, str)  # for the type checker

        self.assertEqual(get_image_dimensions(found), (picture.width, picture.height))

    def test_the_shipped_words_load_and_the_address_is_one(self) -> None:
        shipped = load_refusal_words(settings.COMMON_REFUSAL_WORDS_FILE)

        self.assertRegex(shipped.gate.help_address, r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
        with override_settings(COMMON_REFUSAL_WORDS=shipped):
            self.assertIn(shipped.gate.help_address, unescape(str(gate_help_line())))

    def test_the_shipped_words_keep_the_secret(self) -> None:
        """Nothing the door says of its own may hold the dev passphrase, the one
        value the shipped file could leak (the hints are held to the same)."""
        words = load_refusal_words(settings.COMMON_REFUSAL_WORDS_FILE).gate
        for name in ("about", "help_address", "help_line"):
            with self.subTest(sentence=name):
                self.assertNotIn(
                    DEV_GATE_PASSPHRASE.casefold(), getattr(words, name).casefold()
                )
