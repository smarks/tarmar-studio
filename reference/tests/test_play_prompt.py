"""The invitation to play at the foot of a reference page (issue #312).

Spencer's flow sends a curious visitor from the home page into the
compendium. One who decides to play needs the way in where the reading ends,
so every page the reference serves to a visitor who is not signed in ends
with the invitation the home page extends: his sentence, and Log in and
Create an account under it. The page's own text is untouched.

The invitation is the home page's partial and words
(``accounts/partials/play_invitation.html``, ``[invitation]`` in
``config/accounts-pages.toml``), so nothing is declared here a second time,
and no test pins a sentence of the shipped file: a test reads the loaded words
back or runs under fixed words. The pages are whichever the loaded canon's nav
publishes, so the suite asks them under either canon.
"""

import re
from pathlib import Path
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import override_settings
from django.urls import reverse
from django.utils.html import escape

from accounts.tests.test_home_page import ARENA_HOST, with_arena_host
from accounts.wording import AccountsPagesWording, pages_words
from common.test_helpers import TEST_PASSWORD, BaseTestCase, main_of
from common.theme import CLASSIC_ARENA_THEME, TARMAR_THEME
from common.wording import fixed_wording
from reference.nav import (
    GET_STARTED_PAGE,
    INTRODUCTION_PAGE,
    REFERENCE_NAV,
    WORLD_PAGE,
    is_dm_only_path,
    process_nav_items,
)
from reference.paths import CANON_URL_PREFIX

INVITATION_PARTIAL = "accounts/partials/play_invitation.html"
INDEX_URL = reverse("reference:index")
SEARCH_URL = reverse("reference:search")

#: What the reference says in place of a page it could not draw, and of one
#: whose file is not there.
COULD_NOT_DRAW = "Error rendering content."
NOT_THERE = "Content not found."

#: The box the invitation stands in, as ``reference/reference.html`` writes it.
PROMPT_MARKUP = 'class="play-prompt"'
PROMPT = re.compile(
    r'<aside class="play-prompt" id="play-prompt" aria-label="([^"]*)">(.*?)</aside>',
    re.S,
)
ARTICLE = re.compile(r'<article class="content">(.*?)</article>', re.S)

#: Every page the reference publishes to a player, by its path.
PLAYER_PAGES = sorted(process_nav_items(REFERENCE_NAV, is_dm=False)[1])
#: Every page it publishes to a Game Master alone.
GAME_MASTER_PAGES = sorted(
    path
    for path in process_nav_items(REFERENCE_NAV, is_dm=True)[1]
    if is_dm_only_path(path)
)
#: The pages the home page sends a visitor to (issue #312).
PAGES_THE_HOME_PAGE_OPENS = (INTRODUCTION_PAGE, WORLD_PAGE, GET_STARTED_PAGE)

with_fixed_words = override_settings(
    ACCOUNTS_PAGES_WORDING=fixed_wording(AccountsPagesWording)
)


def page_address(path: str) -> str:
    """The address of the reference page at ``path``."""
    return reverse("reference:view", args=[path])


class PlayPromptTestCase(BaseTestCase):
    """Reading a reference page as one visitor or another."""

    def page(self, address: str) -> str:
        """The markup of the page at ``address`` for whoever the client is."""
        response = self.client.get(address)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def assert_no_prompt(self, address: str) -> None:
        """The page at ``address`` extends no invitation to the client."""
        page = self.page(address)
        self.assertNotIn(PROMPT_MARKUP, page)
        self.assertNotIn(escape(pages_words().invitation.play), main_of(page))


class SignedOutVisitorTest(PlayPromptTestCase):
    """A visitor who is not signed in is invited where the reading ends."""

    def test_every_page_the_reference_publishes_ends_with_the_invitation(self) -> None:
        """Asked of every page a player may read, and of the index: the box
        is there once, the last thing in the article, with the sentence and
        the two ways in."""
        invitation = pages_words().invitation
        self.assertGreater(len(PLAYER_PAGES), len(PAGES_THE_HOME_PAGE_OPENS))
        for page_named in PAGES_THE_HOME_PAGE_OPENS:
            self.assertIn(page_named, PLAYER_PAGES)

        for address in (INDEX_URL, *map(page_address, PLAYER_PAGES)):
            with self.subTest(page=address):
                page = self.page(address)
                self.assertEqual(page.count(PROMPT_MARKUP), 1)
                article = ARTICLE.search(page)
                assert article is not None
                self.assertTrue(article.group(1).rstrip().endswith("</aside>"))
                found = PROMPT.search(article.group(1))
                assert found is not None
                label, prompt = found.groups()
                self.assertEqual(label, escape(invitation.box_label))
                self.assertIn(
                    f'<p class="play-invitation">{escape(invitation.play)}</p>',
                    prompt,
                )
                self.assertEqual(
                    re.findall(r'href="([^"]*)"', prompt),
                    [reverse("login"), reverse("register")],
                )

    def test_the_invitation_is_the_home_pages_own(self) -> None:
        """One partial with one set of words: the box holds exactly what the
        partial draws from ``[invitation]``, so the two pages cannot differ."""
        drawn = render_to_string(
            INVITATION_PARTIAL, {"invitation": pages_words().invitation}
        )
        found = PROMPT.search(self.page(page_address(INTRODUCTION_PAGE)))
        assert found is not None

        self.assertEqual(found.group(2).split(), drawn.split())

    def test_the_pages_own_text_is_as_it_was(self) -> None:
        """The article is the page's rendered content and then the box:
        nothing of the content is changed, moved or wrapped."""
        for path in PAGES_THE_HOME_PAGE_OPENS:
            with self.subTest(page=path):
                response = self.client.get(page_address(path))
                article = ARTICLE.search(response.content.decode())
                assert article is not None
                without_prompt = PROMPT.sub("", article.group(1))

                self.assertEqual(
                    without_prompt.strip(), response.context["content"].strip()
                )

    @with_arena_host
    def test_logging_in_from_the_invitation_lands_where_the_host_lands_a_sign_in(
        self,
    ) -> None:
        """Neither button carries a ``next``, so a sign-in from here lands
        where every plain sign-in does (``signed_in_landing_url``) and not
        back on the page read: on the studio host the journal, where
        characters are made, and on the arena host, which serves the
        reference and so the box too, the battle list."""
        self.create_user("reader-turned-player")
        hosts = {"testserver": TARMAR_THEME, ARENA_HOST: CLASSIC_ARENA_THEME}
        self.assertNotEqual(
            TARMAR_THEME.signed_in_landing_url_name,
            CLASSIC_ARENA_THEME.signed_in_landing_url_name,
        )

        for host, theme in hosts.items():
            with self.subTest(host=host):
                page = self.client.get(page_address(INTRODUCTION_PAGE), HTTP_HOST=host)
                found = PROMPT.search(page.content.decode())
                assert found is not None
                log_in, register = re.findall(r'href="([^"]*)"', found.group(2))

                self.assertNotIn("?", log_in)
                self.assertNotIn("?", register)
                self.assertEqual(
                    self.client.get(register, HTTP_HOST=host).status_code, 200
                )
                response = self.client.post(
                    log_in,
                    {"username": "reader-turned-player", "password": TEST_PASSWORD},
                    HTTP_HOST=host,
                )
                self.assertRedirects(
                    response,
                    reverse(theme.signed_in_landing_url_name),
                    fetch_redirect_response=False,
                )
                self.logout()

    def test_a_page_the_reference_does_not_serve_extends_no_invitation(self) -> None:
        """Under "You do not have permission" the invitation would read as
        the way to get it, and a player's account is not; and a page that is
        not there has no reading to end."""
        self.assertGreater(len(GAME_MASTER_PAGES), 0)
        refused = [page_address(CANON_URL_PREFIX), page_address(GAME_MASTER_PAGES[0])]
        missing = page_address("no-such-page-312")

        for address in (*refused, missing):
            with self.subTest(page=address):
                self.assert_no_prompt(address)

    def test_a_published_page_that_could_not_be_shown_extends_none_either(
        self,
    ) -> None:
        """The nav publishes the page, but its file is gone or will not
        render: the visitor reads one line saying so, and nothing was read
        that the invitation could end."""
        introduction = page_address(INTRODUCTION_PAGE)

        with patch(
            "reference.views.file_inside",
            return_value=Path(__file__).with_name("no-such-file-312.md"),
        ):
            self.assertContains(self.client.get(introduction), NOT_THERE)
            self.assert_no_prompt(introduction)
        with (
            patch(
                "reference.views.render_reference_markdown",
                side_effect=ValueError("a page that will not render"),
            ),
            self.assertLogs("reference.views", level="ERROR"),
        ):
            self.assertContains(self.client.get(introduction), COULD_NOT_DRAW)
            self.assert_no_prompt(introduction)

    def test_the_search_page_extends_no_invitation(self) -> None:
        """A list of results is passed through, not read to its foot, and
        every page it leads to ends with the invitation."""
        for address in (
            SEARCH_URL,
            f"{SEARCH_URL}?q=magic",
            f"{SEARCH_URL}?q=m",
            f"{SEARCH_URL}?q=no-such-word-312",
        ):
            with self.subTest(page=address):
                self.assert_no_prompt(address)


class SignedInVisitorTest(PlayPromptTestCase):
    """A visitor who is signed in has their way in already."""

    def test_no_account_is_invited_on_any_kind_of_page(self) -> None:
        accounts = {
            "player": self.create_player("prompt-player"),
            "game master": self.create_dm("prompt-game-master"),
            "admin": self.create_admin("prompt-admin"),
        }
        pages = (INDEX_URL, SEARCH_URL, *map(page_address, PAGES_THE_HOME_PAGE_OPENS))

        for role, account in accounts.items():
            self.switch_to(account)
            for address in pages:
                with self.subTest(role=role, page=address):
                    self.assert_no_prompt(address)

    def test_a_game_master_reads_their_own_pages_without_it(self) -> None:
        """They are signed in, so it would not show; this holds it to that."""
        self.assertGreater(len(GAME_MASTER_PAGES), 0)
        self.switch_to(self.create_dm("prompt-game-master"))

        for path in GAME_MASTER_PAGES:
            with self.subTest(page=path):
                response = self.client.get(page_address(path))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "Access Denied")
                self.assertNotContains(response, PROMPT_MARKUP)


@with_fixed_words
class ThePromptsWordsFollowTheConfigurationTest(PlayPromptTestCase):
    """Every word of the box is read from the wording, not typed in it."""

    def test_the_box_reads_the_configured_words(self) -> None:
        found = PROMPT.search(self.page(page_address(INTRODUCTION_PAGE)))
        assert found is not None
        label, prompt = found.groups()

        self.assertEqual(label, "invitation.box_label")
        self.assertIn('<p class="play-invitation">invitation.play</p>', prompt)
        self.assertIn(">invitation.log_in</a>", prompt)
        self.assertIn(">invitation.create_account</a>", prompt)
