"""The signed-in player's journal, on its own page (issues #827, #924, #952).

#827 put a block on the signed-in home page, rendered from the database: the
player's characters (each playable one with a way to the Games Master), their
latest Games Master sessions and their battles, with a first step for a
player who has none. #924 moved it to a page of its own, reached from the site
menu, so the front page is the same for everyone. #952 named it the journal,
at ``/tarmar/journal/``, kept its old address as a permanent redirect, and
made a sign-in on the default host land there.

#312 put the player's characters first, each on a card across the page's
width, with a button beside their heading that creates another; set the
sessions and the battles under them; and added a box between those two for the
parties the player formed or their characters are in. It also made every word
of the page configuration (the ``[journal]`` table of
``config/accounts-pages.toml``). So no test here spells one: a test of which
sentence the page chose runs under fixed words, and a test of the page as
shipped reads the shipped words and escapes them as the page does.
"""

import re
from dataclasses import replace
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from accounts.models import User
from accounts.templatetags.account_tags import party_members_line
from accounts.tests.test_home_page import (
    ABOUT_MARKUP,
    FIXED_WORDS,
    GUIDE_MARKUP,
    PATHS_MARKUP,
    REMOVED_MARKUP,
    part,
    with_fixed_words,
    without_play_path,
)
from accounts.views import JOURNAL_PARTY_LIMIT, player_journal
from accounts.wording import JournalWords, pages_words
from battle.models import Battle, BattleCombatant
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from characters.models import NEEDS_ATTRIBUTES, NEEDS_FATIGUE_ROLL, Character
from common.roles import ROLE_PLACEHOLDER_VALUES
from common.test_helpers import (
    ARENA_HOST,
    BaseTestCase,
    create_character,
    main_of,
    menu_of,
    with_arena_host,
)
from gm.models import GMSession
from parties.models import Party, PartyMembership

HOME_URL = "/tarmar/"
JOURNAL_URL = "/tarmar/journal/"
#: The page's address before #952.
OLD_TABLE_URL = "/tarmar/table/"
MENU_ENTRY = f'<a href="{JOURNAL_URL}" class="submenu">Journal</a>'

#: The journal's parts, as ``accounts/_journal.html`` writes them: the
#: characters, which lead; one character's card; the row holding the three
#: boxes under them; and the Parties box.
LEAD = re.compile(r'<section class="journal-lead"[^>]*>(.*?)</section>', re.S)
CARD = re.compile(r'<li class="journal-character">(.*?)</li>', re.S)
BOXES_MARKUP = '<div class="journal-parts">'
PARTIES_BOX = re.compile(
    r'<section class="journal-part" id="journal-parties"[^>]*>(.*?)</section>', re.S
)
#: The headings of the three boxes, in the order they stand.
BOX_HEADINGS = (
    'id="your-sessions-heading"',
    'id="your-parties-heading"',
    'id="your-battles-heading"',
)
CREATE_BUTTON_ID = 'id="journal-create-character"'
FIRST_CHARACTER_ID = 'id="journal-first-character"'
EMPTY_LINE = re.compile(r'<p class="journal-empty">(.*?)</p>', re.S)
#: The two templates the page is made of.
JOURNAL_TEMPLATES = tuple(
    Path(settings.BASE_DIR) / "accounts" / "templates" / "accounts" / name
    for name in ("journal.html", "_journal.html")
)
#: Everything in a template that is not a word of its own: a comment, the
#: attributes the page gives ``<main>``, a tag, a variable, and an element's
#: opening or closing.
NOT_A_WORD = re.compile(
    r"\{% comment %\}.*?\{% endcomment %\}"
    r"|\{% block main_attrs %\}.*?\{% endblock %\}"
    r"|\{%.*?%\}|\{\{.*?\}\}|<[^>]*>",
    re.S,
)
#: The journal's words under the fixed wording.
FIXED_JOURNAL_WORDS = FIXED_WORDS.journal


def said(text: str) -> str:
    """``text`` as a page prints a configured word: escaped."""
    return str(escape(text))


def filled(sentence: str, **links: str) -> str:
    """A configured sentence as the page prints it.

    Args:
        sentence: The sentence, which may name a role and a link.
        **links: The markup standing for each link the sentence names.

    Returns:
        The sentence escaped, with each role's name and each link in place.
    """
    roles = {
        placeholder: said(name) for placeholder, name in ROLE_PLACEHOLDER_VALUES.items()
    }
    return said(sentence).format(**roles, **links)


def link_to(address: str, sentence: str) -> str:
    """The link a sentence ends on: to ``address``, saying ``sentence``."""
    return f'<a href="{address}">{filled(sentence)}</a>'


def shipped_words() -> JournalWords:
    """The journal's words as the wording file has them."""
    return pages_words().journal


class JournalPageAccessTest(BaseTestCase):
    """Who reaches the journal page, what it is given, and where it is linked."""

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user("journal-reader")

    def test_a_signed_out_visitor_is_sent_to_sign_in_and_back(self) -> None:
        response = self.client.get(JOURNAL_URL)

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={JOURNAL_URL}",
            fetch_redirect_response=False,
        )

    def test_a_player_is_given_the_journal_player_journal_builds(self) -> None:
        create_character(self.player, name="Wren")
        GMSession.objects.create(user=self.player, name="First night")
        Battle.objects.create(name="Made here", seed=1, created_by=self.player)
        self.login_as(self.player)

        response = self.client.get(JOURNAL_URL)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/journal.html")
        self.assertTemplateUsed(response, "accounts/_journal.html")
        self.assertEqual(
            response.context["journal"], player_journal(response.wsgi_request)
        )
        self.assertEqual(response.context["active_page"], "journal")
        self.assertEqual(
            response.context["breadcrumb"],
            [
                {"label": "Tarmar", "url": HOME_URL},
                {"label": shipped_words().heading, "url": ""},
            ],
        )

    def test_the_old_address_is_a_permanent_redirect_to_the_journal(self) -> None:
        self.login_as(self.player)

        response = self.client.get(OLD_TABLE_URL)

        self.assertEqual(response.status_code, 301)
        self.assertRedirects(response, JOURNAL_URL, status_code=301)

    def test_the_old_address_still_sends_a_signed_out_visitor_to_sign_in(
        self,
    ) -> None:
        response = self.client.get(OLD_TABLE_URL, follow=True)

        self.assertEqual(
            response.redirect_chain,
            [(JOURNAL_URL, 301), (f"{reverse('login')}?next={JOURNAL_URL}", 302)],
        )

    def test_the_page_carries_the_journal_names(self) -> None:
        """Every id, class, heading and title says journal (issue #952)."""
        self.login_as(self.player)

        html = self.client.get(JOURNAL_URL).content.decode()

        heading = said(shipped_words().heading)
        self.assertIn(f"<title>{heading}</title>", html)
        self.assertIn(
            '<section class="journal" id="journal" aria-labelledby="journal-heading">',
            html,
        )
        self.assertIn(f'<h1 id="journal-heading">{heading}</h1>', html)
        self.assertIn('class="journal-parts"', html)
        self.assertIn('class="journal-part"', html)
        self.assertIn(FIRST_CHARACTER_ID, html)
        self.assertIn('class="journal-empty"', html)
        self.assertIn('class="journal-lead"', html)
        self.assertNotIn("your-table", html)
        self.assertNotIn("Your table", html)
        self.assertNotIn("Your Table", html)

    def test_the_front_page_carries_no_journal_signed_in_or_out(self) -> None:
        signed_out = self.client.get(HOME_URL)
        self.login_as(self.player)
        signed_in = self.client.get(HOME_URL)

        for response in (signed_out, signed_in):
            self.assertNotIn("journal", response.context)
            self.assertNotIn('id="journal"', response.content.decode())
            self.assertTemplateNotUsed(response, "accounts/_journal.html")
        # The page is the same for both but for its second path, which since
        # issue #312 leads a signed-in visitor to the journal and invites
        # anyone else to log in (accounts/tests/test_home_page.py).
        self.assertEqual(
            without_play_path(main_of(signed_in.content.decode())),
            without_play_path(main_of(signed_out.content.decode())),
        )

    def test_the_menu_offers_the_journal_only_once_signed_in(self) -> None:
        signed_out = menu_of(self.client.get(HOME_URL).content.decode())
        self.login_as(self.player)
        signed_in = menu_of(self.client.get(HOME_URL).content.decode())
        on_the_page = menu_of(self.client.get(JOURNAL_URL).content.decode())

        self.assertNotIn(JOURNAL_URL, signed_out)
        self.assertIn(MENU_ENTRY, signed_in)
        # Beside Characters and Parties, after them.
        self.assertLess(signed_in.index(">Parties</a>"), signed_in.index(MENU_ENTRY))
        self.assertIn(
            f'<a href="{JOURNAL_URL}" class="submenu disabled">Journal</a>',
            on_the_page,
        )

    @with_arena_host
    def test_the_arena_menu_shows_no_journal_as_it_shows_no_characters(self) -> None:
        self.login_as(self.player)

        menu = menu_of(
            self.client.get(
                reverse("battle:list"), HTTP_HOST=ARENA_HOST
            ).content.decode()
        )

        self.assertNotIn(reverse("characters:list"), menu)
        self.assertNotIn(JOURNAL_URL, menu)


class JournalPageTest(BaseTestCase):
    """What the journal page lists."""

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user("journal-player")
        self.other = self.create_user("journal-other")

    def journal_html(self) -> str:
        self.login_as(self.player)
        response = self.client.get(JOURNAL_URL)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_a_new_player_is_offered_a_first_character(self) -> None:
        html = self.journal_html()

        self.assertIn('id="journal"', html)
        self.assertIn(
            f'href="{reverse("characters:create")}" class="button" '
            'id="journal-first-character"',
            html,
        )
        words = shipped_words()
        self.assertIn(f">{said(words.first_character)}</a>", html)
        # Each of the three boxes says its own empty line.
        self.assertEqual(
            EMPTY_LINE.findall(html),
            [
                filled(
                    words.no_sessions,
                    sit_down=link_to(reverse("gm:chat"), words.sit_down),
                ),
                filled(
                    words.no_parties,
                    every_party=link_to(reverse("parties:list"), words.see_every_party),
                ),
                filled(
                    words.no_battles,
                    find_battle=link_to(reverse("battle:list"), words.find_battle),
                ),
            ],
        )

    def test_the_players_own_characters_are_listed_with_their_sheets(self) -> None:
        wren = create_character(self.player, name="Wren")
        create_character(self.other, name="Stranger", is_public=True)
        create_character(self.player, name="Buried", is_deleted=True)

        html = self.journal_html()

        self.assertIn(
            f'<a href="{reverse("characters:edit", args=[wren.pk])}">Wren</a>', html
        )
        self.assertNotIn("Stranger", html)
        self.assertNotIn("Buried", html)
        self.assertNotIn(FIRST_CHARACTER_ID, html)

    def test_only_a_playable_living_character_offers_the_games_master(self) -> None:
        ready = create_character(self.player, name="Ready")
        create_character(self.player, name="Unfinished", fatigue_roll=None)
        create_character(self.player, name="Fallen", is_alive=False)

        html = self.journal_html()

        offered = set(re.findall(r'data-character-id="(\d+)"', html))
        self.assertEqual(offered, {str(ready.pk)})
        self.assertIn("Incomplete", html)
        self.assertIn("Deceased", html)

    def test_a_long_roster_links_to_the_whole_list(self) -> None:
        for number in range(8):
            create_character(self.player, name=f"Hero {number}")

        html = self.journal_html()

        self.assertEqual(html.count('class="journal-character"'), 6)
        self.assertIn(
            f">{said(shipped_words().all_characters.format(count=8))}</a>", html
        )
        self.assertIn(f'href="{reverse("characters:list")}"', html)

    def test_the_three_latest_sessions_are_listed(self) -> None:
        sessions = [
            GMSession.objects.create(user=self.player, name=f"Session {number}")
            for number in range(4)
        ]
        GMSession.objects.create(user=self.other, name="Not yours")

        html = self.journal_html()

        chat_url = reverse("gm:chat")
        for session in sessions[1:]:
            self.assertIn(f'href="{chat_url}?session={session.pk}"', html)
        self.assertNotIn(f"?session={sessions[0].pk}", html)
        self.assertNotIn("Not yours", html)

    def test_battles_the_player_made_or_sits_in_are_listed(self) -> None:
        made = Battle.objects.create(name="Made here", seed=1, created_by=self.player)
        seated = Battle.objects.create(
            name="Seated here", seed=2, created_by=self.other
        )
        BattleCombatant.objects.create(
            battle=seated, display_name="Wren", player=self.player
        )
        Battle.objects.create(name="Somebody else's", seed=3, created_by=self.other)
        Battle.objects.create(
            name="Cleared away", seed=4, created_by=self.player, is_deleted=True
        )

        html = self.journal_html()

        self.assertIn(f'href="{reverse("battle:detail", args=[made.pk])}"', html)
        self.assertIn(f'href="{reverse("battle:detail", args=[seated.pk])}"', html)
        self.assertNotIn("Somebody else", html)
        self.assertNotIn("Cleared away", html)

    def test_the_journal_page_carries_nothing_of_the_front_page(self) -> None:
        html = self.journal_html()

        for front_page_part in (ABOUT_MARKUP, PATHS_MARKUP, GUIDE_MARKUP):
            self.assertNotIn(front_page_part, html)
        # Nor of the front page as it was before issue #312.
        for removed in REMOVED_MARKUP:
            self.assertNotIn(removed, html)

    def test_the_front_page_keeps_its_public_content_for_everyone(self) -> None:
        """What the game is, the two paths and the guide stay, signed in or
        out. (Until issue #312 the page's public content was a picture, a row
        of links and a getting-started list.)"""
        self.login_as(self.player)
        signed_in = self.client.get(HOME_URL).content.decode()
        self.logout()
        signed_out = self.client.get(HOME_URL).content.decode()

        for page in (signed_in, signed_out):
            self.assertIn(ABOUT_MARKUP, page)
            self.assertIn(PATHS_MARKUP, page)
            self.assertIn(GUIDE_MARKUP, page)


class JournalPageQueryCountTest(BaseTestCase):
    """The roster's Play buttons cost no query per character (review of #827)."""

    def queries_for(self, character_count: int) -> int:
        player = self.create_user(f"counted-{character_count}")
        for number in range(character_count):
            create_character(player, name=f"Hero {number}")
        self.logout()
        self.login_as(player)
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(JOURNAL_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.content.decode().count("data-character-id"), character_count
        )
        return len(captured.captured_queries)

    def test_one_character_and_six_cost_the_same(self) -> None:
        self.assertEqual(self.queries_for(6), self.queries_for(1))


class JournalTestCase(BaseTestCase):
    """Reading the journal as one account or another."""

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user("journal-keeper")
        self.other = self.create_user("journal-stranger")

    def journal_of(self, reader: User) -> str:
        """The journal page as ``reader`` is given it.

        Args:
            reader: The account to sign in as.

        Returns:
            The page's ``<main>``.
        """
        self.logout()
        self.login_as(reader)
        response = self.client.get(JOURNAL_URL)
        self.assertEqual(response.status_code, 200)
        return main_of(response.content.decode())

    def join(self, party: Party, *characters: Character) -> None:
        """Seat each of ``characters`` in ``party``."""
        for character in characters:
            PartyMembership.objects.create(
                party=party, character=character, added_by=party.owner
            )


class JournalCharactersLeadTest(JournalTestCase):
    """The characters come first, on cards, with the way to create another."""

    def assert_characters_lead(self, html: str) -> None:
        heading_at = html.index('id="journal-heading"')
        lead_at = html.index('<section class="journal-lead"')
        boxes_at = html.index(BOXES_MARKUP)
        self.assertLess(heading_at, lead_at)
        self.assertLess(lead_at, boxes_at)
        # The characters stand outside the row of boxes, so they have the
        # page's whole width; the boxes hold the rest, in order.
        self.assertNotIn("journal-part", part(LEAD, html))
        boxes = html[boxes_at:]
        self.assertNotIn('id="your-characters-heading"', boxes)
        places = [boxes.index(heading) for heading in BOX_HEADINGS]
        self.assertEqual(places, sorted(places))

    def test_the_characters_stand_above_the_three_boxes(self) -> None:
        create_character(self.player, name="Wren")

        self.assert_characters_lead(self.journal_of(self.player))

    def test_they_lead_for_a_player_who_has_none_too(self) -> None:
        self.assert_characters_lead(self.journal_of(self.player))

    @with_fixed_words
    def test_a_button_beside_the_heading_creates_a_character(self) -> None:
        create_character(self.player, name="Wren")

        html = self.journal_of(self.player)

        create_url = reverse("characters:create")
        self.assertIn(
            '<h2 id="your-characters-heading">'
            f"{FIXED_JOURNAL_WORDS.characters_heading}</h2>",
            html,
        )
        self.assertIn(
            f'<a href="{create_url}" class="button" {CREATE_BUTTON_ID}>'
            f"{FIXED_JOURNAL_WORDS.create_character}</a>",
            html,
        )
        # Beside the heading, above the first card; and the one way to the
        # creation page, the small "Create another" link under the list gone.
        self.assertLess(html.index(CREATE_BUTTON_ID), html.index("journal-character"))
        self.assertEqual(html.count(f'href="{create_url}"'), 1)
        self.assertNotIn("Create another", html)
        self.assertNotIn(FIRST_CHARACTER_ID, html)

    @with_fixed_words
    def test_a_card_shows_the_sheets_name_state_scores_date_and_play(self) -> None:
        wren = create_character(self.player, name="Wren", is_public=True)

        card = part(CARD, self.journal_of(self.player))

        sheet_url = reverse("characters:edit", args=[wren.pk])
        self.assertIn(f'<a href="{sheet_url}">Wren</a>', card)
        self.assertIn('<span class="status-badge status-ready">Ready</span>', card)
        self.assertIn(
            '<span class="status-badge visibility-public">Public</span>', card
        )
        scores = wren.core_attribute_scores()
        self.assertEqual(len(scores), len(CHARACTER_ATTRIBUTE_FIELDS))
        self.assertEqual(len({score for _label, score in scores}), len(scores))
        for sheet_label, score in scores:
            self.assertIn(f"<dt>{sheet_label}</dt><dd>{score}</dd>", card)
        self.assertRegex(card, rf"{re.escape(FIXED_JOURNAL_WORDS.created)} <time ")
        self.assertIn(f'data-character-id="{wren.pk}"', card)

    def test_a_private_character_says_so(self) -> None:
        create_character(self.player, name="Wren", is_public=False)

        card = part(CARD, self.journal_of(self.player))

        self.assertIn(
            '<span class="status-badge visibility-private">Private</span>', card
        )
        self.assertNotIn("visibility-public", card)

    def test_a_score_not_rolled_yet_is_a_dash(self) -> None:
        create_character(
            self.player, name="Unrolled", **dict.fromkeys(CHARACTER_ATTRIBUTE_FIELDS)
        )

        card = part(CARD, self.journal_of(self.player))

        self.assertEqual(card.count("<dd>—</dd>"), len(CHARACTER_ATTRIBUTE_FIELDS))
        self.assertNotIn("None", card)

    @with_fixed_words
    def test_a_player_with_no_character_reads_one_line_and_one_button(self) -> None:
        html = self.journal_of(self.player)

        lead = part(LEAD, html)
        create_url = reverse("characters:create")
        self.assertRegex(
            lead,
            r'<div class="journal-empty-lead">\s*'
            rf"<p>{re.escape(FIXED_JOURNAL_WORDS.no_characters)}</p>\s*"
            r'<div class="path-actions">\s*'
            rf'<a href="{re.escape(create_url)}" class="button" {FIRST_CHARACTER_ID}>'
            rf"{re.escape(FIXED_JOURNAL_WORDS.first_character)}</a>\s*</div>\s*</div>",
        )
        # One way to create, not two: the button beside the heading is for a
        # player who has a character already.
        self.assertNotIn(CREATE_BUTTON_ID, html)
        self.assertEqual(html.count(f'href="{create_url}"'), 1)
        self.assertNotIn("journal-characters", html)
        self.assertNotIn(FIXED_JOURNAL_WORDS.all_characters.split(" ")[0], html)

    @with_fixed_words
    def test_the_link_to_the_whole_list_counts_one_character_and_several(
        self,
    ) -> None:
        list_url = reverse("characters:list")
        create_character(self.player, name="Wren")

        one = self.journal_of(self.player)
        create_character(self.player, name="Sable")
        two = self.journal_of(self.player)

        self.assertIn(
            f'<a href="{list_url}">'
            f"{FIXED_JOURNAL_WORDS.all_characters_one.format(count=1)}</a>",
            one,
        )
        self.assertIn(
            f'<a href="{list_url}">'
            f"{FIXED_JOURNAL_WORDS.all_characters.format(count=2)}</a>",
            two,
        )

    def test_an_incomplete_character_says_what_it_still_needs(self) -> None:
        """As the character list does (issue #571), beside its status."""
        create_character(self.player, name="No Fatigue", fatigue_roll=None)

        card = part(CARD, self.journal_of(self.player))

        self.assertIn(
            f'<span class="status-badge incomplete-mark">{NEEDS_FATIGUE_ROLL}</span>',
            card,
        )
        self.assertNotIn(NEEDS_ATTRIBUTES, card)
        self.assertNotIn("data-character-id", card)

    def test_a_character_with_nothing_rolled_says_both(self) -> None:
        create_character(
            self.player,
            name="Unrolled",
            fatigue_roll=None,
            **dict.fromkeys(CHARACTER_ATTRIBUTE_FIELDS),
        )

        card = part(CARD, self.journal_of(self.player))

        for mark in (NEEDS_ATTRIBUTES, NEEDS_FATIGUE_ROLL):
            self.assertIn(
                f'<span class="status-badge incomplete-mark">{mark}</span>', card
            )

    def test_a_complete_character_carries_no_such_mark(self) -> None:
        create_character(self.player, name="Whole")

        card = part(CARD, self.journal_of(self.player))

        self.assertNotIn("incomplete-mark", card)
        self.assertNotIn(NEEDS_ATTRIBUTES, card)
        self.assertNotIn(NEEDS_FATIGUE_ROLL, card)


class JournalPartiesTest(JournalTestCase):
    """The box of parties the player formed or their characters are in (#312).

    Which parties anyone may open is the same for every signed-in account, a
    Game Master included: every party not disbanded. The box reads that rule
    through ``parties_of``, and the tests here open what it lists.
    """

    def setUp(self) -> None:
        super().setUp()
        self.wren = create_character(self.player, name="Wren")
        self.stranger = create_character(self.other, name="Stranger", is_public=True)

    def party(
        self, name: str, *characters: Character, owner: User | None = None
    ) -> Party:
        """A party called ``name`` holding ``characters``.

        Args:
            name: The party's name.
            *characters: Its roster.
            owner: Who formed it; the other account when not given.

        Returns:
            The saved party.
        """
        party = Party.objects.create(name=name, owner=owner or self.other)
        self.join(party, *characters)
        return party

    def parties_box(self, reader: User) -> str:
        return part(PARTIES_BOX, self.journal_of(reader))

    @with_fixed_words
    def test_it_lists_each_party_with_its_roster_counted(self) -> None:
        alone = self.party("Night Watch", self.wren)
        shared = self.party("The Wagon Finders", self.wren, self.stranger)
        self.party("Somebody else's", self.stranger)

        box = self.parties_box(self.player)

        self.assertIn(
            f'<h2 id="your-parties-heading">{FIXED_JOURNAL_WORDS.parties_heading}</h2>',
            box,
        )
        for party, members_line in (
            (alone, FIXED_JOURNAL_WORDS.party_members_one.format(count=1)),
            (shared, FIXED_JOURNAL_WORDS.party_members.format(count=2)),
        ):
            party_url = reverse("parties:detail", args=[party.pk])
            self.assertRegex(
                box,
                rf'<a href="{re.escape(party_url)}">{re.escape(party.name)}</a>\s*'
                rf'<span class="journal-when">{re.escape(members_line)}</span>',
            )
        self.assertNotIn("Somebody else", box)
        self.assertIn(
            f'<a href="{reverse("parties:list")}">'
            f"{FIXED_JOURNAL_WORDS.every_party}</a>",
            box,
        )
        self.assertNotIn(FIXED_JOURNAL_WORDS.no_parties.split(" ")[0], box)

    @with_fixed_words
    def test_a_party_holding_two_of_their_characters_is_listed_once(self) -> None:
        sable = create_character(self.player, name="Sable")
        party = self.party("The Wagon Finders", self.wren, sable, self.stranger)

        box = self.parties_box(self.player)

        self.assertEqual(
            box.count(f'href="{reverse("parties:detail", args=[party.pk])}"'), 1
        )
        self.assertIn(FIXED_JOURNAL_WORDS.party_members.format(count=3), box)

    @with_fixed_words
    def test_a_party_they_formed_is_listed_with_none_of_their_characters_on_it(
        self,
    ) -> None:
        formed = self.party("The Empty Banner", owner=self.player)

        box = self.parties_box(self.player)

        self.assertIn(f'href="{reverse("parties:detail", args=[formed.pk])}"', box)
        self.assertIn("The Empty Banner", box)
        self.assertIn(FIXED_JOURNAL_WORDS.party_members.format(count=0), box)
        self.assertNotIn("journal-empty", box)

    def test_the_newest_few_are_listed_newest_first(self) -> None:
        parties = [
            self.party(f"Band {number}", self.wren)
            for number in range(JOURNAL_PARTY_LIMIT + 1)
        ]

        box = self.parties_box(self.player)

        oldest, *listed = parties
        self.assertNotIn(reverse("parties:detail", args=[oldest.pk]), box)
        places = [
            box.index(reverse("parties:detail", args=[party.pk])) for party in listed
        ]
        self.assertEqual(places, sorted(places, reverse=True))

    @with_fixed_words
    def test_a_player_in_no_party_is_pointed_to_the_party_list(self) -> None:
        self.party("Somebody else's", self.stranger)

        box = self.parties_box(self.player)

        every_party = (
            f'<a href="{reverse("parties:list")}">'
            f"{FIXED_JOURNAL_WORDS.see_every_party}</a>"
        )
        self.assertIn(
            '<p class="journal-empty">'
            f"{FIXED_JOURNAL_WORDS.no_parties.format(every_party=every_party)}</p>",
            box,
        )
        self.assertNotIn("journal-list", box)
        self.assertNotIn(FIXED_JOURNAL_WORDS.every_party, box)
        self.assertNotIn("Somebody else", box)

    def test_a_disbanded_party_is_listed_for_no_one(self) -> None:
        """Nor does it open: the box links only what its reader may open."""
        game_master = self.create_dm("journal-dm")
        hero = create_character(game_master, name="Hero")
        live = self.party("Still Marching", self.wren, hero)
        disbanded = self.party("Gone Home", self.wren, hero)
        disbanded.is_deleted = True
        disbanded.save()

        for reader in (self.player, game_master):
            with self.subTest(reader=reader.username):
                box = self.parties_box(reader)

                self.assertIn("Still Marching", box)
                self.assertNotIn("Gone Home", box)
                listed = self.client.get(JOURNAL_URL).context["journal"].parties
                self.assertEqual(listed, [live])
                for party in listed:
                    page = self.client.get(reverse("parties:detail", args=[party.pk]))
                    self.assertEqual(page.status_code, 200)
                gone = self.client.get(reverse("parties:detail", args=[disbanded.pk]))
                self.assertEqual(gone.status_code, 404)

    def test_a_game_masters_box_holds_the_parties_they_formed_or_are_in(
        self,
    ) -> None:
        """Their party list shows every live party, as a player's does; their
        journal, like a player's, the ones they formed or a character of
        theirs is in."""
        game_master = self.create_dm("journal-dm")
        hero = create_character(game_master, name="Hero")
        self.party("The Game Master's Own", hero)
        self.party("The Players' Own", self.wren)
        self.party("Formed, Not Joined", self.stranger, owner=game_master)

        box = self.parties_box(game_master)
        party_list = self.client.get(reverse("parties:list")).content.decode()

        self.assertIn("The Game Master&#x27;s Own", box)
        self.assertNotIn("The Players&#x27; Own", box)
        self.assertIn("Formed, Not Joined", box)
        for name in (
            "The Game Master&#x27;s Own",
            "The Players&#x27; Own",
            "Formed, Not Joined",
        ):
            self.assertIn(name, party_list)

    def test_a_party_stays_theirs_when_their_character_is_hidden_or_deleted(
        self,
    ) -> None:
        """The roster keeps the row and its owner still withdraws it there."""
        self.party("Still Theirs", self.wren)
        self.wren.is_public = False
        self.wren.is_deleted = True
        self.wren.save()

        self.assertIn("Still Theirs", self.parties_box(self.player))

    def test_a_party_name_reaches_the_page_as_text_whatever_it_holds(self) -> None:
        self.party("<b>Bold</b> Company", self.wren)

        box = self.parties_box(self.player)

        self.assertIn("&lt;b&gt;Bold&lt;/b&gt; Company", box)
        self.assertNotIn("<b>Bold</b>", box)


class JournalPartiesQueryCountTest(JournalTestCase):
    """The Parties box costs one query, however many parties it lists (#312)."""

    def queries_for(self, party_count: int) -> int:
        player = self.create_user(f"partied-{party_count}")
        hero = create_character(player, name="Hero")
        for number in range(party_count):
            party = Party.objects.create(name=f"Band {number}", owner=self.other)
            self.join(
                party,
                hero,
                *(
                    create_character(self.other, name=f"Member {number}-{member}")
                    for member in range(number + 1)
                ),
            )
        self.logout()
        self.login_as(player)
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(JOURNAL_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["journal"].parties), party_count)
        return len(captured.captured_queries)

    def test_one_party_and_the_most_the_box_lists_cost_the_same(self) -> None:
        self.assertEqual(self.queries_for(JOURNAL_PARTY_LIMIT), self.queries_for(1))

    def test_a_box_with_no_party_costs_the_same_again(self) -> None:
        self.assertEqual(self.queries_for(0), self.queries_for(1))


class TheJournalsWordsFollowTheConfigurationTest(JournalTestCase):
    """Every word of the journal is what the configuration says (issue #312)."""

    def fill_the_journal(self) -> None:
        """Give the player something in every part of the page."""
        wren = create_character(self.player, name="Wren")
        party = Party.objects.create(name="Night Watch", owner=self.other)
        self.join(party, wren)
        GMSession.objects.create(user=self.player, name="First night")
        Battle.objects.create(name="Made here", seed=1, created_by=self.player)

    @with_fixed_words
    def test_a_full_journal_reads_the_configured_words(self) -> None:
        self.fill_the_journal()
        self.logout()
        self.login_as(self.player)
        page = self.client.get(JOURNAL_URL).content.decode()
        html = main_of(page)
        words = FIXED_JOURNAL_WORDS

        self.assertIn(f"<title>{words.heading}</title>", page)
        self.assertIn(f'<h1 id="journal-heading">{words.heading}</h1>', html)
        self.assertIn(
            f'<h2 id="your-characters-heading">{words.characters_heading}</h2>', html
        )
        self.assertIn(f">{words.create_character}</a>", html)
        self.assertIn(f"{words.created} <time ", html)
        self.assertIn(f">{words.all_characters_one.format(count=1)}</a>", html)
        self.assertIn(
            f'<h2 id="your-sessions-heading">{filled(words.sessions_heading)}</h2>',
            html,
        )
        self.assertIn(f'<a href="{reverse("gm:chat")}">{words.every_session}</a>', html)
        self.assertIn(
            f'<h2 id="your-parties-heading">{words.parties_heading}</h2>', html
        )
        self.assertIn(f">{words.party_members_one.format(count=1)}</span>", html)
        self.assertIn(
            f'<a href="{reverse("parties:list")}">{words.every_party}</a>', html
        )
        self.assertIn(
            f'<h2 id="your-battles-heading">{words.battles_heading}</h2>', html
        )
        self.assertIn(
            f'<a href="{reverse("battle:list")}">{words.every_battle}</a>', html
        )
        self.assertEqual(EMPTY_LINE.findall(html), [])

    @with_fixed_words
    def test_an_empty_journal_reads_the_configured_words(self) -> None:
        html = self.journal_of(self.player)
        words = FIXED_JOURNAL_WORDS

        self.assertIn(f"<p>{words.no_characters}</p>", html)
        self.assertIn(f">{words.first_character}</a>", html)
        self.assertEqual(
            EMPTY_LINE.findall(html),
            [
                filled(
                    words.no_sessions,
                    sit_down=link_to(reverse("gm:chat"), words.sit_down),
                ),
                filled(
                    words.no_parties,
                    every_party=link_to(reverse("parties:list"), words.see_every_party),
                ),
                filled(
                    words.no_battles,
                    find_battle=link_to(reverse("battle:list"), words.find_battle),
                ),
            ],
        )
        for unsaid in (words.every_session, words.every_party, words.every_battle):
            self.assertNotIn(unsaid, html)

    def test_the_shipped_words_reach_the_page(self) -> None:
        """Whatever the file says, an apostrophe or an ampersand included."""
        self.fill_the_journal()
        words = shipped_words()

        html = self.journal_of(self.player)

        self.assertIn(f">{said(words.heading)}</h1>", html)
        self.assertIn(f">{said(words.characters_heading)}</h2>", html)
        self.assertIn(f">{said(words.create_character)}</a>", html)
        self.assertIn(f">{filled(words.sessions_heading)}</h2>", html)
        self.assertIn(f">{said(words.every_session)}</a>", html)
        self.assertIn(f">{said(words.parties_heading)}</h2>", html)
        self.assertIn(f">{said(words.party_members_one.format(count=1))}</span>", html)
        self.assertIn(f">{said(words.every_party)}</a>", html)
        self.assertIn(f">{said(words.battles_heading)}</h2>", html)
        self.assertIn(f">{said(words.every_battle)}</a>", html)

    def test_a_word_reaches_the_page_as_text_whatever_it_holds(self) -> None:
        self.fill_the_journal()
        awkward = "Tom & Jerry's <b>journal</b>"
        words = replace(
            FIXED_WORDS,
            journal=replace(FIXED_JOURNAL_WORDS, heading=awkward, every_party=awkward),
        )

        with override_settings(ACCOUNTS_PAGES_WORDING=words):
            html = self.journal_of(self.player)

        self.assertIn(f'<h1 id="journal-heading">{said(awkward)}</h1>', html)
        self.assertIn(f">{said(awkward)}</a>", html)
        self.assertNotIn("<b>journal</b>", html)

    def test_the_templates_write_no_word_of_their_own(self) -> None:
        """Take away the tags, the variables and the comments, and nothing is
        left: every word the page prints comes from the wording file."""
        for template in JOURNAL_TEMPLATES:
            with self.subTest(template=template.name):
                source = template.read_text(encoding="utf-8")

                self.assertEqual(NOT_A_WORD.sub("", source).strip(), "")


@with_fixed_words
class PartyMembersLineTest(SimpleTestCase):
    """How the journal counts a roster: one sentence for one, one for the rest."""

    def test_one_member_has_a_line_of_its_own(self) -> None:
        self.assertEqual(
            party_members_line(1), FIXED_JOURNAL_WORDS.party_members_one.format(count=1)
        )

    def test_every_other_number_shares_a_line(self) -> None:
        for member_count in (0, 2, 12):
            self.assertEqual(
                party_members_line(member_count),
                FIXED_JOURNAL_WORDS.party_members.format(count=member_count),
            )
