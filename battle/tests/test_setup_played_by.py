"""Who plays each roster line, chosen on the setup page (#338).

Spencer's play-test of 2026-12-11: who plays which figure could be set only
after the battle began. Each line on the setup page now carries a "Played
by" menu of exactly what that line is offered
(:func:`battle.services.offered_plays`), the current choice selected, saved
by the page's autosave through the setup's update endpoint, with a (?) named
for its line. An open place is played by whoever takes it and has no menu.
"""

import json
import re
from html import unescape
from unittest.mock import patch

from django.urls import reverse
from django.utils.html import escape
from django.utils.text import capfirst

from battle import control
from battle.generation import ARCHETYPES
from battle.models import BattleDraft
from battle.refusal_words import refusal_words
from battle.services import (
    BEAST_ENTRY,
    CHARACTER_ENTRY,
    FIGHTER_ENTRY,
    OPEN_SEAT_ENTRY,
    RANDOM_BEAST_ENTRY,
    add_draft_entry,
    start_draft,
)
from battle.templatetags.battle_help import setup_help_fills
from battle.views import ROSTER_VERSION_FIELD
from battle.wording import words
from bestiary.models import Beast
from common.refusal_words import refusal_words as common_refusal_words
from common.test_helpers import BaseTestCase, create_character

#: One ``<option>`` as the menu draws it: its value, whether it is selected,
#: and its words.
OPTION = re.compile(r'<option value="([^"]*)" (selected)?>([^<]*)</option>')


def menu_of(page: str, index: int) -> list[tuple[str, bool, str]]:
    """The "Played by" menu of roster line ``index``: each choice's value,
    whether it is selected, and its words; empty when the line has none."""
    menu = re.search(
        rf'<select name="{control.PLAYS_KEY}" id="entry-plays-{index}"'
        r' class="autosave">(.*?)</select>',
        page,
        re.DOTALL,
    )
    if menu is None:
        return []
    return [
        (value, bool(selected), unescape(label).strip())
        for value, selected, label in OPTION.findall(menu.group(1))
    ]


class PlayedByMenuTest(BaseTestCase):
    """The menu on each line: its choices, for a player's draft and a Game
    Master's, the one selected, and the open place's line."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="menuplayer338")
        self.friend = self.create_player(username="menufriend338")
        self.game_master = self.create_dm(username="menuwarden338")
        self.own = create_character(self.player, name="Ilse Varrow")
        self.borrowed = create_character(self.friend, name="Tamsin", is_public=True)
        self.said = words().control
        self.ai = capfirst(self.said.ai_owner)
        self.you = capfirst(self.said.you)

    def page_of(self, draft: BattleDraft, user) -> str:
        self.login_as(user)
        response = self.client.get(reverse("battle:setup", args=[draft.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_a_player_s_lines_offer_what_a_player_may_name(self):
        beast = Beast.objects.filter(is_generated=False).earliest("id")
        draft = BattleDraft.objects.create(created_by=self.player, name="Menus")
        add_draft_entry(draft, self.player, kind=FIGHTER_ENTRY, archetype=ARCHETYPES[0])
        add_draft_entry(draft, self.player, kind=BEAST_ENTRY, slug=beast.slug)
        add_draft_entry(draft, self.player, kind=RANDOM_BEAST_ENTRY)
        for character in (self.own, self.borrowed):
            add_draft_entry(
                draft, self.player, kind=CHARACTER_ENTRY, character_id=character.pk
            )
        add_draft_entry(draft, self.player, kind=OPEN_SEAT_ENTRY)
        page = self.page_of(draft, self.player)
        ai, runner, owner = control.PLAYS_AI, control.PLAYS_RUNNER, control.PLAYS_OWNER
        for index, expected in (
            (0, [(ai, True, self.ai), (runner, False, self.you)]),
            (1, [(ai, True, self.ai), (runner, False, self.you)]),
            (2, [(ai, True, self.ai), (runner, False, self.you)]),
            # Their own: its owner is the maker, read as "You".
            (3, [(owner, True, self.you), (ai, False, self.ai)]),
            # Another player's, a copy: never its owner (#252 ruling 3).
            (4, [(ai, True, self.ai), (runner, False, self.you)]),
            # An open place is played by whoever takes it.
            (5, []),
        ):
            with self.subTest(line=index):
                self.assertEqual(menu_of(page, index), expected)
        self.assertIn(escape(words().battle_setup.open_place_player), page)
        self.assertNotIn(self.friend.username + "</option>", page)

    def test_a_game_master_s_line_names_his_player(self):
        draft = BattleDraft.objects.create(created_by=self.game_master, name="Table")
        add_draft_entry(
            draft, self.game_master, kind=CHARACTER_ENTRY, character_id=self.own.pk
        )
        self.assertEqual(
            menu_of(self.page_of(draft, self.game_master), 0),
            [
                (control.PLAYS_OWNER, True, self.player.username),
                (control.PLAYS_RUNNER, False, self.you),
                (control.PLAYS_AI, False, self.ai),
            ],
        )

    def test_the_menu_shows_the_choice_the_draft_holds(self):
        draft = BattleDraft.objects.create(created_by=self.player, name="Held")
        add_draft_entry(
            draft,
            self.player,
            kind=FIGHTER_ENTRY,
            archetype=ARCHETYPES[0],
            plays=control.PLAYS_RUNNER,
        )
        self.assertEqual(
            menu_of(self.page_of(draft, self.player), 0),
            [
                (control.PLAYS_AI, False, self.ai),
                (control.PLAYS_RUNNER, True, self.you),
            ],
        )

    def test_each_menu_is_named_for_its_line_and_has_its_help(self):
        """Two lines of one name are told apart by their numbers, in the
        menu's name, its help's and the no-script button's."""
        draft = BattleDraft.objects.create(created_by=self.player, name="Named")
        twins = [ARCHETYPES[0], ARCHETYPES[0]]
        for archetype in twins:
            add_draft_entry(draft, self.player, kind=FIGHTER_ENTRY, archetype=archetype)
        page = self.page_of(draft, self.player)
        setup_words = words().battle_setup
        help_text = words().setup_help.played_by.format(**setup_help_fills())
        self.assertNotIn("{", help_text)
        self.assertEqual(page.count('data-help="played_by"'), 2)
        self.assertEqual(page.count(escape(help_text)), 2)
        names = set()
        for number, archetype in enumerate(twins, start=1):
            numbered = setup_words.entry_numbered.format(
                number=number, name=archetype.title()
            )
            label = setup_words.entry_player_label.format(entry=numbered)
            with self.subTest(line=number):
                self.assertTrue(label.startswith(words().setup_labels.played_by))
                self.assertIn(f'<span class="sr-only">{escape(label)}</span>', page)
                # The no-script button is named for its line, as the battle
                # page's is.
                button_name = words().control.set_who_plays.format(name=numbered)
                self.assertIn(f'aria-label="{escape(button_name)}"', page)
                names.add(button_name)
                self.assertIn(
                    escape(common_refusal_words().help.button.format(label=label)),
                    page,
                )
        self.assertEqual(len(names), len(twins))

    def test_the_page_names_no_battle_wide_player(self):
        draft = BattleDraft.objects.create(created_by=self.player, name="None")
        page = self.page_of(draft, self.player)
        for gone in ('name="control_mode"', "Who decides", "Follow the battle"):
            self.assertNotIn(gone, page)


class PlayedByAutosaveTest(BaseTestCase):
    """The menu's save: the setup's update endpoint, which holds the line to
    what it is offered, and lets nobody but the draft's maker at it."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="saveplayer338")
        self.friend = self.create_player(username="savefriend338")
        self.borrowed = create_character(self.friend, name="Tamsin", is_public=True)
        self.draft = BattleDraft.objects.create(created_by=self.player, name="Saves")
        add_draft_entry(
            self.draft, self.player, kind=CHARACTER_ENTRY, character_id=self.borrowed.pk
        )
        add_draft_entry(
            self.draft, self.player, kind=FIGHTER_ENTRY, archetype=ARCHETYPES[0]
        )
        self.url = reverse("battle:setup-update", args=[self.draft.pk])

    def save(self, body: dict):
        """Autosave ``body``, at the roster's version unless it names one."""
        version = BattleDraft.objects.get(pk=self.draft.pk).roster_version
        return self.client.post(
            self.url,
            json.dumps({ROSTER_VERSION_FIELD: version, **body}),
            content_type="application/json",
        )

    def roster(self) -> list[dict]:
        self.draft.refresh_from_db()
        return self.draft.roster_json

    def test_the_maker_s_choice_is_kept(self):
        self.login_as(self.player)
        response = self.save(
            {"field": control.PLAYS_KEY, "index": 1, "value": control.PLAYS_RUNNER}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"success": True, "value": control.PLAYS_RUNNER}
        )
        self.assertEqual(self.roster()[1][control.PLAYS_KEY], control.PLAYS_RUNNER)
        # The battle begins with it: the fighter waits for a person.
        battle = start_draft(BattleDraft.objects.get(pk=self.draft.pk))
        fighter = battle.combatants.exclude(character=self.borrowed).get()
        self.assertEqual(fighter.control_mode, control.MANUAL)

    def test_a_choice_the_line_is_not_offered_is_refused_in_its_words(self):
        self.login_as(self.player)
        for value in (control.PLAYS_OWNER, "", "everyone", 3, None):
            with self.subTest(value=value):
                response = self.save(
                    {"field": control.PLAYS_KEY, "index": 0, "value": value}
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"],
                    refusal_words().services.not_a_player_choice,
                )
        self.assertNotIn(control.PLAYS_KEY, self.roster()[0])

    def test_a_line_named_by_anything_but_its_number_is_refused(self):
        self.login_as(self.player)
        for index in ("0", True, None, 1.0):
            with self.subTest(index=index):
                response = self.save(
                    {"field": control.PLAYS_KEY, "index": index, "value": "ai"}
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"],
                    refusal_words().views.numeric_entry_index,
                )
        response = self.save(
            {"field": control.PLAYS_KEY, "index": 9, "value": control.PLAYS_AI}
        )
        self.assertEqual(
            response.json()["error"], refusal_words().services.no_such_muster_entry
        )

    def test_nobody_else_reaches_the_draft(self):
        for user in (
            self.friend,
            self.create_dm(username="savewarden338"),
        ):
            with self.subTest(user=user.username):
                self.login_as(user)
                response = self.save(
                    {
                        "field": control.PLAYS_KEY,
                        "index": 1,
                        "value": control.PLAYS_RUNNER,
                    }
                )
                self.assertEqual(response.status_code, 404)
                self.assertEqual(
                    response.json()["error"], refusal_words().views.draft_gone
                )
        self.assertNotIn(control.PLAYS_KEY, self.roster()[1])

    def test_a_draft_begun_while_the_save_was_on_its_way_is_gone(self):
        """The draft compiled or discarded between the check and the write
        (#832): the save hears what one arriving later would."""
        self.login_as(self.player)
        with patch(
            "battle.views.set_draft_entry_player",
            side_effect=BattleDraft.DoesNotExist,
        ):
            response = self.save(
                {"field": control.PLAYS_KEY, "index": 1, "value": control.PLAYS_AI}
            )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], refusal_words().views.draft_gone)
