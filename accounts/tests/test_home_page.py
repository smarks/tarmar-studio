"""The home page: what the game is, two paths, and a guide to the site (#312).

The page a visitor meets once past the passphrase. It opens on the game's
name and three lines about it, then offers two paths side by side: the
compendium for the curious, and for the player an invitation to log in or
create an account, or, once signed in, the way to their journal. Under them a
guide lists every part of the site with what it is and what account it asks
for. The row of links, the numbered steps and the picture the page used to
carry are gone.

Every word of the page is configuration (``config/accounts-pages.toml``), and
the shipped file is Spencer's to edit, so no test here pins a sentence of it:
a test reads the loaded words back, or runs under fixed words in which each
sentence is its own table and key. What each row of the guide says about an
account is a fact about the site, so one test asks the pages themselves.
"""

import re
from dataclasses import fields
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils.html import escape

from accounts.home_guide import (
    ACCOUNT_ADDS_TO_IT,
    ACCOUNT_ELSEWHERE,
    ACCOUNT_NEEDED,
    ALSO_IN_MENU,
    BATTLES_KEY,
    GUIDE_ENTRIES,
    LINK_SUFFIX,
    NO_ACCOUNT,
    NOTE_SUFFIX,
    reference_page_address,
)
from accounts.wording import (
    AccountsPagesWording,
    GuideAccountWords,
    GuideLineWords,
    GuideNameWords,
    pages_words,
)
from battle.wording import battle_list_lede
from common.roles import ROLE_PLACEHOLDER_VALUES
from common.test_helpers import BaseTestCase, main_of, menu_of
from common.theme import CLASSIC_ARENA_THEME, TARMAR_THEME
from common.wording import fixed_wording
from reference.nav import (
    GET_STARTED_PAGE,
    INTRODUCTION_PAGE,
    REFERENCE_NAV,
    process_nav_items,
)

HOME_URL = "/tarmar/"
ARENA_HOST = "melee.example.com"
with_arena_host = override_settings(
    ALLOWED_HOSTS=["testserver", ARENA_HOST],
    THEME_HOSTS={ARENA_HOST: CLASSIC_ARENA_THEME.key},
)

#: The title the reference gives each page it publishes to a player, by path.
REFERENCE_TITLES = process_nav_items(REFERENCE_NAV, is_dm=False)[1]
#: What the reference says, under a 200, of a page it does not have.
NOT_A_PAGE = "Content not found"
#: The answers the guide's sheet has to colour.
ACCOUNT_ANSWERS = {NO_ACCOUNT, ACCOUNT_NEEDED, ACCOUNT_ADDS_TO_IT, ACCOUNT_ELSEWHERE}
HOME_SHEET = Path(settings.BASE_DIR) / "static" / "css" / "home.css"
#: The links of the studio menu the home page has no need to name: the page
#: itself, and the journal, which the second path leads a signed-in visitor to.
MENU_LINKS_THE_PAGE_NEED_NOT_NAME = ("home", "journal")

#: What marks the page's three parts, as ``accounts/home.html`` writes them.
ABOUT_MARKUP = 'class="home-about"'
PATHS_MARKUP = 'class="home-paths"'
GUIDE_MARKUP = 'class="site-guide"'
#: What marked the parts the page no longer has.
REMOVED_MARKUP = ('class="home-nav"', 'class="get-started"', 'class="hero-image"')

ABOUT_SECTION = re.compile(r'<section class="home-about"[^>]*>(.*?)</section>', re.S)
CURIOUS_PATH = re.compile(
    r'<section class="home-path" id="path-curious">(.*?)</section>', re.S
)
PLAY_PATH = re.compile(
    r'<section class="home-path" id="path-play">(.*?)</section>', re.S
)
GUIDE_ROW = re.compile(
    r'<li data-guide="([^"]*)" data-account="([^"]*)">(.*?)</li>', re.S
)
GUIDE_ALSO = re.compile(r'<p class="guide-also">(.*?)</p>', re.S)

FIXED_WORDS = fixed_wording(AccountsPagesWording)
with_fixed_words = override_settings(ACCOUNTS_PAGES_WORDING=FIXED_WORDS)


def part(pattern: re.Pattern[str], html: str) -> str:
    """The one part of ``html`` that ``pattern`` cuts out.

    Args:
        pattern: One of the patterns above, with the part as its first group.
        html: A rendered home page.

    Returns:
        The part's markup.
    """
    found = pattern.search(html)
    assert found is not None, f"the page has nothing matching {pattern.pattern}"
    return found.group(1)


def without_play_path(html: str) -> str:
    """``html`` with the second path removed, element and all.

    Args:
        html: A rendered home page, or its ``<main>``.

    Returns:
        The same markup without the second path's section.
    """
    return PLAY_PATH.sub("", html)


def link(address: str, text: str) -> re.Pattern[str]:
    """A pattern for a link to ``address`` that says ``text``."""
    return re.compile(
        rf'<a [^>]*href="{re.escape(address)}"[^>]*>{re.escape(escape(text))}</a>'
    )


class HomePageTestCase(BaseTestCase):
    """Reading the home page as one visitor or another."""

    def home(self) -> str:
        """The home page's markup for whoever the client is."""
        response = self.client.get(HOME_URL)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def signed_in_home(self, username: str) -> str:
        """The home page's markup for a player signed in as ``username``."""
        self.login_as(self.create_user(username))
        return self.home()

    def assert_opens_the_reference_page(
        self, address: str, page: str | None = None
    ) -> None:
        """``address`` answers with a page the reference publishes.

        The reference answers 200 for a page it does not have, with a line
        saying so, so the status alone proves nothing: the page has to be one
        the nav publishes, under that page's title, with its own content.

        Args:
            address: The link's address.
            page: The page it must be, by its path under the reference; or
                ``None`` for whichever page the reference opens on.
        """
        response = self.client.get(address)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, NOT_A_PAGE)
        opened = response.context["current_path"]
        self.assertIn(opened, REFERENCE_TITLES)
        self.assertEqual(response.context["current_title"], REFERENCE_TITLES[opened])
        if page is not None:
            self.assertEqual(opened, page)


class HomePathsTest(HomePageTestCase):
    """What the game is, then the two paths, for each kind of visitor."""

    def test_the_page_opens_on_the_heading_and_three_lines_about_the_game(self) -> None:
        words = pages_words().home
        about = part(ABOUT_SECTION, self.home())

        self.assertIn(f'<h1 id="home-heading">{escape(words.heading)}</h1>', about)
        lines = re.findall(r"<p>(.*?)</p>", about, re.S)
        self.assertEqual(
            lines,
            [
                escape(words.about_game),
                escape(words.about_world),
                escape(words.about_players),
            ],
        )

    def test_the_three_parts_come_in_order(self) -> None:
        page = self.home()

        self.assertLess(page.index(ABOUT_MARKUP), page.index(PATHS_MARKUP))
        self.assertLess(page.index(PATHS_MARKUP), page.index(GUIDE_MARKUP))

    def test_the_curious_path_opens_the_introduction(self) -> None:
        words = pages_words().home
        curious = part(CURIOUS_PATH, self.home())
        introduction = reference_page_address(INTRODUCTION_PAGE)

        self.assertIn(f"<p>{escape(words.curious)}</p>", curious)
        self.assertRegex(curious, link(introduction, words.curious_button))
        self.assert_opens_the_reference_page(introduction, INTRODUCTION_PAGE)

    def test_a_signed_out_visitor_is_invited_to_log_in_or_create_an_account(
        self,
    ) -> None:
        invitation = pages_words().invitation
        play = part(PLAY_PATH, self.home())

        self.assertIn(escape(invitation.play), play)
        # Neither link carries a next, so either lands on the journal.
        self.assertRegex(play, link(reverse("login"), invitation.log_in))
        self.assertRegex(play, link(reverse("register"), invitation.create_account))
        self.assertNotIn(reverse("journal"), play)
        self.assertNotIn(escape(pages_words().home.journal_button), play)

    def test_a_signed_in_visitor_is_led_to_their_journal(self) -> None:
        words = pages_words()
        page = self.signed_in_home("pathfinder")
        play = part(PLAY_PATH, page)

        self.assertIn(
            f"<p>{escape(words.home.signed_in.format(username='pathfinder'))}</p>",
            play,
        )
        self.assertRegex(play, link(reverse("journal"), words.home.journal_button))
        self.assertEqual(self.client.get(reverse("journal")).status_code, 200)
        # The invitation and its two ways in are for a visitor without one.
        self.assertNotIn(escape(words.invitation.play), page)
        self.assertNotIn(reverse("register"), main_of(page))
        self.assertNotIn(f'"{reverse("login")}"', main_of(page))

    def test_a_username_reaches_the_page_as_text_whatever_it_holds(self) -> None:
        """Markup in it is escaped, and its braces are not read as names."""
        hostile = '<img src=x onerror=1>&"{0}{username}'
        page = self.signed_in_home(hostile)

        self.assertNotIn("<img src=x", page)
        self.assertIn(
            "&lt;img src=x onerror=1&gt;&amp;&quot;{0}{username}",
            part(PLAY_PATH, page),
        )

    def test_the_two_visitors_pages_differ_only_in_the_second_path(self) -> None:
        signed_out = main_of(self.home())
        signed_in = main_of(self.signed_in_home("same-page"))

        self.assertNotEqual(signed_in, signed_out)
        self.assertEqual(without_play_path(signed_in), without_play_path(signed_out))


class HomeGuideTest(HomePageTestCase):
    """A row for every part of the site: its name, its line, its account."""

    def rows(self, html: str) -> list[tuple[str, str, str]]:
        """The guide's rows as (key, account, markup), in the page's order."""
        return GUIDE_ROW.findall(html)

    def test_every_part_has_a_row_in_order_with_its_name_and_its_label(self) -> None:
        words = pages_words()
        rows = self.rows(self.home())

        self.assertEqual(
            [(key, account) for key, account, _markup in rows],
            [(entry.key, entry.account) for entry in GUIDE_ENTRIES],
        )
        for entry, (_key, _account, markup) in zip(GUIDE_ENTRIES, rows, strict=True):
            with self.subTest(row=entry.key):
                name = getattr(words.guide_names, entry.key)
                label = getattr(words.guide_accounts, entry.account)
                self.assertIn(f">{escape(name)}</a>", markup)
                self.assertIn(
                    f'<strong class="guide-account-label">{escape(label)}</strong>',
                    markup,
                )

    def test_each_row_but_the_last_opens_its_page(self) -> None:
        words = pages_words()
        rows = self.rows(self.home())

        for entry, (_key, _account, markup) in zip(GUIDE_ENTRIES, rows, strict=True):
            if not entry.url_name:
                continue
            with self.subTest(row=entry.key):
                address = reverse(entry.url_name, args=entry.url_arguments)
                name = getattr(words.guide_names, entry.key)
                self.assertRegex(markup, link(address, name))

    def test_each_label_is_true_of_the_page_its_row_opens(self) -> None:
        """Asked of the pages themselves, as a visitor who is not signed in:
        a row that says an account is needed sends them to log in, and a row
        that says none is opens its page, which for a reference page means
        the page itself and not the reference's line for one it lacks."""
        for entry in GUIDE_ENTRIES:
            if not entry.url_name:
                continue
            with self.subTest(row=entry.key, says=entry.account):
                address = reverse(entry.url_name, args=entry.url_arguments)
                if entry.account == ACCOUNT_NEEDED:
                    self.assertRedirects(
                        self.client.get(address),
                        f"{reverse('login')}?next={address}",
                        fetch_redirect_response=False,
                    )
                    continue
                self.assertIn(entry.account, (NO_ACCOUNT, ACCOUNT_ADDS_TO_IT))
                if entry.url_name.startswith("reference:"):
                    named = entry.url_arguments[0] if entry.url_arguments else None
                    self.assert_opens_the_reference_page(address, named)
                else:
                    self.assertEqual(self.client.get(address).status_code, 200)

    def test_the_row_that_leaves_the_site_says_whose_account_it_asks_for(self) -> None:
        leaving = [entry for entry in GUIDE_ENTRIES if not entry.url_name]

        self.assertEqual([entry.account for entry in leaving], [ACCOUNT_ELSEWHERE])

    def test_battles_says_what_the_battle_list_says(self) -> None:
        rows = {key: markup for key, _account, markup in self.rows(self.home())}

        self.assertIn(
            f'<span class="guide-line">{escape(battle_list_lede())}</span>',
            rows[BATTLES_KEY],
        )
        self.assertContains(
            self.client.get(reverse("battle:list")), escape(battle_list_lede())
        )

    def test_a_note_sits_under_each_label_that_has_one(self) -> None:
        accounts = pages_words().guide_accounts

        for _key, account, markup in self.rows(self.home()):
            note = getattr(accounts, f"{account}{NOTE_SUFFIX}", "")
            with self.subTest(account=account):
                if note:
                    self.assertIn(
                        f'<span class="guide-account-note">{escape(note)}</span>',
                        markup,
                    )
                else:
                    self.assertNotIn("guide-account-note", markup)

    def test_every_answer_the_guide_gives_has_a_colour_in_the_sheet(self) -> None:
        """The sheet colours a label by its row's ``data-account``, so it has
        to know each answer the guide can give, and no other."""
        coloured = set(
            re.findall(r'\[data-account="([^"]+)"\]', HOME_SHEET.read_text())
        )

        self.assertEqual(coloured, ACCOUNT_ANSWERS)


class HomeGuideAndTheMenuTest(HomePageTestCase):
    """The line under the guide, and the menu it speaks of."""

    def studio_menu_links(self, html: str) -> list[str]:
        """Where each link of the studio's part of the menu leads.

        That part runs from the menu's heading to its first divider; the
        account's own links (profile, log in, log out) follow it.
        """
        menu = menu_of(html)
        studio = menu[: menu.index('<div class="menu-divider">')]
        return re.findall(r'<a href="([^"]*)"', studio)

    def test_the_line_links_each_part_it_names_and_the_full_guide(self) -> None:
        words = pages_words().home
        also = part(GUIDE_ALSO, self.home())

        for mention in ALSO_IN_MENU:
            with self.subTest(names=mention.name):
                says = getattr(words, f"{mention.name}{LINK_SUFFIX}")
                self.assertRegex(also, link(reverse(mention.url_name), says))
        get_started = reference_page_address(GET_STARTED_PAGE)
        self.assertRegex(also, link(get_started, words.full_guide))
        self.assert_opens_the_reference_page(get_started, GET_STARTED_PAGE)

    def test_what_the_line_says_of_each_parts_account_is_true(self) -> None:
        """The shipped line says About opens without an account and Parties
        asks for one; ``ALSO_IN_MENU`` records that, and the pages agree."""
        for mention in ALSO_IN_MENU:
            with self.subTest(names=mention.name, says=mention.account):
                address = reverse(mention.url_name)
                response = self.client.get(address)
                if mention.account == ACCOUNT_NEEDED:
                    self.assertRedirects(
                        response,
                        f"{reverse('login')}?next={address}",
                        fetch_redirect_response=False,
                    )
                else:
                    self.assertEqual(mention.account, NO_ACCOUNT)
                    self.assertEqual(response.status_code, 200)

    def test_the_guide_and_the_line_cover_the_whole_studio_menu(self) -> None:
        """Read off the rendered menu, signed out and signed in: every link in
        it is a row of the guide, a part the line names, or one of the two
        the page has no need to name. A link added to the menu fails this
        until the page says something of it."""
        named = {
            *(
                reverse(entry.url_name, args=entry.url_arguments)
                for entry in GUIDE_ENTRIES
                if entry.url_name
            ),
            *(reverse(mention.url_name) for mention in ALSO_IN_MENU),
            *(reverse(url_name) for url_name in MENU_LINKS_THE_PAGE_NEED_NOT_NAME),
        }
        menus = {
            "signed out": self.studio_menu_links(self.home()),
            "signed in": self.studio_menu_links(self.signed_in_home("menu-reader")),
        }

        for visitor, links in menus.items():
            with self.subTest(visitor=visitor):
                self.assertGreater(len(links), len(ALSO_IN_MENU))
                self.assertEqual([link for link in links if link not in named], [])
                for mention in ALSO_IN_MENU:
                    self.assertIn(reverse(mention.url_name), links)

    @with_arena_host
    def test_the_line_is_left_out_where_the_arenas_menu_is_drawn(self) -> None:
        """That menu holds none of what the line names, so the page does not
        say it does; the link to the full guide stays."""
        words = pages_words().home
        response = self.client.get(HOME_URL, HTTP_HOST=ARENA_HOST)
        self.assertEqual(response.status_code, 200)
        also = part(GUIDE_ALSO, response.content.decode())

        for mention in ALSO_IN_MENU:
            with self.subTest(names=mention.name):
                self.assertNotIn(reverse(mention.url_name), also)
        self.assertRegex(
            also, link(reference_page_address(GET_STARTED_PAGE), words.full_guide)
        )
        self.assertEqual(len(re.findall(r"<a ", also)), 1)


class GuideWordsMatchTheGuideTest(SimpleTestCase):
    """The wording tables have a key for every row and every answer."""

    def field_names(self, words_type: type) -> list[str]:
        return [word_field.name for word_field in fields(words_type)]

    def test_every_row_has_a_name_and_every_row_but_battles_a_line(self) -> None:
        keys = [entry.key for entry in GUIDE_ENTRIES]

        self.assertEqual(self.field_names(GuideNameWords), keys)
        self.assertEqual(
            self.field_names(GuideLineWords),
            [key for key in keys if key != BATTLES_KEY],
        )

    def test_every_answer_has_a_label_and_nothing_else_is_configured(self) -> None:
        answers = ACCOUNT_ANSWERS
        configured = set(self.field_names(GuideAccountWords))
        notes = {name for name in configured if name.endswith(NOTE_SUFFIX)}

        self.assertEqual({entry.account for entry in GUIDE_ENTRIES}, answers)
        self.assertEqual(configured - notes, answers)
        self.assertLessEqual(
            {note.removesuffix(NOTE_SUFFIX) for note in notes}, answers
        )


@with_fixed_words
class TheHomePagesWordsFollowTheConfigurationTest(HomePageTestCase):
    """Every word on the page is read from the wording, not typed in it."""

    def test_a_signed_out_visitor_reads_the_configured_words(self) -> None:
        page = self.home()

        for sentence in (
            '<h1 id="home-heading">home.heading</h1>',
            "<p>home.about_game</p>",
            "<p>home.about_world</p>",
            "<p>home.about_players</p>",
            "<p>home.curious</p>",
            ">home.curious_button</a>",
            '<p class="play-invitation">invitation.play</p>',
            ">invitation.log_in</a>",
            ">invitation.create_account</a>",
            '<h2 id="site-guide-heading">home.guide_heading</h2>',
            '<p class="guide-lede">home.guide_lede</p>',
            f'home.also_in_menu <a href="{reverse("about")}">home.about_link</a> '
            f'<a href="{reverse("parties:list")}">home.parties_link</a>',
            ">home.full_guide</a>",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, page)

    def test_a_signed_in_visitor_reads_the_configured_words(self) -> None:
        play = part(PLAY_PATH, self.signed_in_home("reader-of-words"))

        self.assertIn("<p>home.signed_in reader-of-words</p>", play)
        self.assertIn(">home.journal_button</a>", play)

    def test_each_row_reads_its_name_its_line_and_its_label(self) -> None:
        """A line may name a role, which is filled with the configured name."""
        roles = " ".join(
            ROLE_PLACEHOLDER_VALUES[name] for name in sorted(ROLE_PLACEHOLDER_VALUES)
        )
        rows = {key: markup for key, _account, markup in GUIDE_ROW.findall(self.home())}

        for entry in GUIDE_ENTRIES:
            with self.subTest(row=entry.key):
                markup = rows[entry.key]
                self.assertIn(f">guide_names.{entry.key}</a>", markup)
                self.assertIn(f">guide_accounts.{entry.account}</strong>", markup)
                if entry.key != BATTLES_KEY:
                    self.assertIn(
                        f'<span class="guide-line">guide_lines.{entry.key} '
                        f"{escape(roles)}</span>",
                        markup,
                    )
        self.assertIn(
            f">guide_accounts.{ACCOUNT_ADDS_TO_IT}{NOTE_SUFFIX}</span>",
            rows[BATTLES_KEY],
        )


class RemovedFromTheHomePageTest(HomePageTestCase):
    """The link row, the numbered steps and the picture are gone (#312)."""

    def assert_none_of_the_old_page(self, page: str) -> None:
        picture = TARMAR_THEME.door_picture
        assert picture is not None
        main = main_of(page)
        for removed in (*REMOVED_MARKUP, picture.path, "<ol", "<img"):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, main)

    def test_a_signed_out_visitor_meets_none_of_them(self) -> None:
        self.assert_none_of_the_old_page(self.home())

    def test_a_signed_in_visitor_meets_none_of_them(self) -> None:
        self.assert_none_of_the_old_page(self.signed_in_home("no-old-page"))
