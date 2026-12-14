"""A rename while the battle waits reaches everything the pause wrote (#340).

The pause stores what the awaited player reads: the menu's lines, the turn
so far and the board (#330). A rename rewrote only the board, so the menu
and the preview went on naming the figure by its old name until the turn
saved. A rename now parks the battle again from the renamed state, the way a
control change does (``_dry_run_turn`` then ``_park_on_awaited_seat``).

A name decides no roll and no choice, so the pause written again is the old
one with the name changed and nothing else: the same seat, the same options,
the same odds and costs, the same board and the same events. The menu's
token changes with its words, so a choice sent from a page still holding the
old menu is refused as made on a menu that changed (the existing
``stale_menu`` refusal), and a poll carries the new menu for the page to
draw, as does the rename's own answer. Both rules profiles, on the #330
fixture: the AI's figure acts first and moves, so it is named in the turn so
far and in the seated figure's menu. Then the same with a stored choice
standing (two figures played by hand, the first has chosen), and the one
case the turn cannot be run again (a record-writing fight whose record moved,
#842), where only the board takes the name.
"""

import json

from django.urls import reverse

from battle import control, profiles
from battle.models import Battle
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.refusal_words import refusal_words
from battle.services import (
    EVENTS_SO_FAR_KEY,
    MENU_TOKEN_KEY,
    PAUSED_BOARD_KEY,
    BattleRefusal,
    advance_turn,
    create_battle,
    menu_token,
    record_player_action,
    rename_combatant,
    set_combatant_control_mode,
)
from battle.tests.played_by_hand import create_battle_played_by_hand
from battle.views import TURN_SO_FAR_KEY
from characters.models import Character
from common.test_helpers import BaseTestCase, create_character

from .test_board_at_the_pause import AI_MOVES_FIRST_SEED

#: The new name, which no figure the fixture draws carries.
NEW_NAME = "Quillon Ashgrove"


def without_token(pending: dict) -> dict:
    """``pending`` less its menu token, which hashes the menu's words."""
    return {key: value for key, value in pending.items() if key != MENU_TOKEN_KEY}


def renamed_in(value: object, old_name: str, new_name: str) -> object:
    """``value`` with every occurrence of ``old_name`` read as ``new_name``,
    through its JSON, so every nested line, number and key is compared."""
    return json.loads(json.dumps(value).replace(old_name, new_name))


class RenameAtThePauseCases:
    """The cases, run under each rules profile by the classes below."""

    rules_profile = ""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        battle = create_battle(
            self.dm,
            name="Renamed at the pause",
            count=2,
            seed=AI_MOVES_FIRST_SEED,
            rules_profile=self.rules_profile,
        )
        self.seated, self.ai_figure = (
            row.pk for row in battle.combatants.order_by("pk")
        )
        set_combatant_control_mode(battle.pk, self.seated, control.MANUAL)
        self.battle, _events = advance_turn(battle.pk)
        self.before = self.battle.pending_input_json
        self.inputs_before = self.battle.turn_inputs_json

    def name_of(self, combatant_id: int) -> str:
        return self.battle.combatants.get(pk=combatant_id).display_name

    def rename(self, combatant_id: int) -> tuple[str, dict]:
        """Rename one figure; its old name and the pause written after."""
        old_name = self.name_of(combatant_id)
        self.battle, _combatant = rename_combatant(
            self.battle.pk, combatant_id, NEW_NAME
        )
        return old_name, Battle.objects.get(pk=self.battle.pk).pending_input_json

    def choose(self, menu: str) -> Battle:
        option = self.battle.pending_input_json["candidates"][0]
        battle, _events = record_player_action(
            self.battle.pk,
            self.dm,
            combatant_id=self.seated,
            turn=self.battle.pending_input_json["turn"],
            letter=option["letter"],
            target_id=option.get("target_id"),
            spell_key=option.get("spell_key") or "",
            menu=menu,
        )
        return battle

    def test_the_old_pause_names_the_ai_figure_where_a_rename_must_reach(self):
        """The fixture's premise: the menu and the turn so far both carry the
        AI figure's name, so the cases below test what they say."""
        ai_name = self.name_of(self.ai_figure)
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertIn(ai_name, json.dumps(self.before["candidates"]))
        self.assertIn(ai_name, json.dumps(self.before[EVENTS_SO_FAR_KEY]))

    def test_the_menu_the_turn_so_far_and_the_board_take_the_new_name(self):
        old_name, after = self.rename(self.ai_figure)

        for key in ("candidates", EVENTS_SO_FAR_KEY, PAUSED_BOARD_KEY):
            with self.subTest(key=key):
                self.assertNotIn(old_name, json.dumps(after[key]))
                self.assertIn(NEW_NAME, json.dumps(after[key]))

    def test_only_the_name_changes(self):
        """The same seat, turn, options, odds, costs, board and events: the
        rerun keeps the seed, and a name decides no roll."""
        old_name, after = self.rename(self.ai_figure)

        self.assertEqual(
            without_token(after),
            renamed_in(without_token(self.before), old_name, NEW_NAME),
        )

    def test_renaming_the_awaited_figure_changes_only_its_name(self):
        """In Classic the awaited figure's name is in neither its own menu
        nor the turn so far, so there this catches a rename that reached the
        board alone only through the board's side label, which the run
        relabels from the renamed figure."""
        old_name, after = self.rename(self.seated)

        self.assertEqual(
            without_token(after),
            renamed_in(without_token(self.before), old_name, NEW_NAME),
        )

    def test_the_battle_still_waits_with_its_stored_choices(self):
        self.rename(self.ai_figure)

        battle = Battle.objects.get(pk=self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_inputs_json, self.inputs_before)
        self.assertEqual(battle.turn_number, self.battle.turn_number)

    def test_the_token_names_the_renamed_menu(self):
        _old_name, after = self.rename(self.ai_figure)

        self.assertNotEqual(after[MENU_TOKEN_KEY], self.before[MENU_TOKEN_KEY])
        self.assertEqual(after[MENU_TOKEN_KEY], menu_token(after["candidates"]))

    def test_a_choice_on_the_old_menu_is_refused_as_stale(self):
        """The page held the menu before the rename: the existing refusal,
        naming the figure as it is called now, and nothing is stored."""
        self.rename(self.ai_figure)
        self.battle = Battle.objects.get(pk=self.battle.pk)
        waiting = self.battle.pending_input_json

        with self.assertRaises(BattleRefusal) as refused:
            self.choose(self.before[MENU_TOKEN_KEY])

        self.assertEqual(
            str(refused.exception),
            refusal_words().services.stale_menu.format(name=self.name_of(self.seated)),
        )
        battle = Battle.objects.get(pk=self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json, waiting)

    def test_a_choice_on_the_renamed_menu_plays(self):
        self.rename(self.ai_figure)
        self.battle = Battle.objects.get(pk=self.battle.pk)

        battle = self.choose(self.battle.pending_input_json[MENU_TOKEN_KEY])

        self.assertEqual(battle.turn_number, 1)

    def test_a_poll_carries_the_renamed_menu_and_turn_so_far(self):
        """What the page's state poll reads, so an open page draws the new
        menu without a reload."""
        old_name, after = self.rename(self.ai_figure)
        self.login_as(self.dm)

        response = self.client.get(reverse("battle:state", args=[self.battle.pk]))

        self.assertEqual(response.status_code, 200)
        polled = response.json()
        self.assertEqual(polled["pending"][MENU_TOKEN_KEY], after[MENU_TOKEN_KEY])
        self.assertNotIn(old_name, json.dumps(polled["pending"]["candidates"]))
        self.assertIn(NEW_NAME, polled[TURN_SO_FAR_KEY])
        self.assertNotIn(old_name, polled[TURN_SO_FAR_KEY])

    def test_the_rename_answers_with_the_renamed_menu_and_turn_so_far(self):
        """The page that renamed repaints from the answer at once, so a
        choice it confirms straight away names the current menu."""
        old_name = self.name_of(self.ai_figure)
        self.login_as(self.dm)

        response = self.client.post(
            reverse("battle:rename", args=[self.battle.pk]),
            json.dumps({"combatant_id": self.ai_figure, "name": NEW_NAME}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        answer = response.json()
        stored = Battle.objects.get(pk=self.battle.pk).pending_input_json
        self.assertEqual(answer["name"], NEW_NAME)
        self.assertEqual(answer["status"], Battle.STATUS_AWAITING)
        self.assertEqual(answer["pending"][MENU_TOKEN_KEY], stored[MENU_TOKEN_KEY])
        self.assertNotIn(old_name, json.dumps(answer["pending"]["candidates"]))
        self.assertIn(NEW_NAME, answer[TURN_SO_FAR_KEY])
        self.assertNotIn(old_name, answer[TURN_SO_FAR_KEY])


class TarmarRenameAtThePauseTest(RenameAtThePauseCases, BaseTestCase):
    rules_profile = TARMAR_PROFILE


class ClassicRenameAtThePauseTest(RenameAtThePauseCases, BaseTestCase):
    rules_profile = CLASSIC_PROFILE


class StoredChoiceRenameCases:
    """A stored choice stands through a rename: two figures played by hand,
    the first to act has chosen, and the battle waits on the second."""

    rules_profile = ""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        battle = create_battle_played_by_hand(
            self.dm,
            name="Renamed after a choice",
            count=2,
            seed=AI_MOVES_FIRST_SEED,
            rules_profile=self.rules_profile,
        )
        battle, _events = advance_turn(battle.pk)
        self.chose = battle.pending_input_json["combatant_id"]
        option = battle.pending_input_json["candidates"][0]
        self.battle, _events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=self.chose,
            turn=battle.pending_input_json["turn"],
            letter=option["letter"],
            target_id=option.get("target_id"),
            spell_key=option.get("spell_key") or "",
        )
        self.before = self.battle.pending_input_json
        self.inputs_before = self.battle.turn_inputs_json

    def test_the_fixture_waits_on_the_second_figure_with_the_first_choice_stored(
        self,
    ):
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertNotEqual(self.before["combatant_id"], self.chose)
        self.assertIn(str(self.chose), self.inputs_before)

    def test_renaming_the_figure_that_chose_keeps_its_choice_and_the_wait(self):
        old_name = self.battle.combatants.get(pk=self.chose).display_name
        rename_combatant(self.battle.pk, self.chose, NEW_NAME)

        battle = Battle.objects.get(pk=self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(
            battle.pending_input_json["combatant_id"], self.before["combatant_id"]
        )
        self.assertEqual(battle.turn_inputs_json, self.inputs_before)
        self.assertIn(old_name, json.dumps(self.before[EVENTS_SO_FAR_KEY]))
        self.assertEqual(
            without_token(battle.pending_input_json),
            renamed_in(without_token(self.before), old_name, NEW_NAME),
        )


class TarmarStoredChoiceRenameTest(StoredChoiceRenameCases, BaseTestCase):
    rules_profile = TARMAR_PROFILE


class ClassicStoredChoiceRenameTest(StoredChoiceRenameCases, BaseTestCase):
    rules_profile = CLASSIC_PROFILE


class RecordsMovedRenameTest(BaseTestCase):
    """The turn cannot be run again while a record-writing fight's record has
    moved under it (#842), so the pause cannot be written again: the stored
    board alone takes the new name (#330), and the menu and the turn so far
    keep the words they were written with, their token unchanged."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        character = create_character(self.create_user("player"), name="Aldwin")
        battle = create_battle_played_by_hand(
            self.dm,
            name="Records moved",
            count=1,
            seed=3,
            character_ids=(character.pk,),
        )
        self.battle, _events = advance_turn(battle.pk)
        # The record moves under the paused fight: a wound from elsewhere.
        Character.objects.filter(pk=character.pk).update(fatigue_damage=1)
        self.before = self.battle.pending_input_json
        self.other = (
            self.battle.combatants.exclude(pk=self.before["combatant_id"]).get().pk
        )
        self.old_name = self.battle.combatants.get(pk=self.other).display_name

    def test_the_fixture_names_the_other_figure_in_the_menu(self):
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertIn(self.old_name, json.dumps(self.before["candidates"]))

    def test_only_the_board_takes_the_new_name(self):
        rename_combatant(self.battle.pk, self.other, NEW_NAME)

        battle = Battle.objects.get(pk=self.battle.pk)
        after = battle.pending_input_json
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        board = profiles.for_battle(battle).view(profiles.shown_state(battle))[
            "combatants"
        ]
        names = {figure["combatant_id"]: figure["name"] for figure in board}
        self.assertEqual(names[self.other], NEW_NAME)
        self.assertNotIn(self.old_name, json.dumps(after[PAUSED_BOARD_KEY]))
        for key in ("candidates", EVENTS_SO_FAR_KEY, MENU_TOKEN_KEY):
            with self.subTest(key=key):
                self.assertEqual(after[key], self.before[key])
