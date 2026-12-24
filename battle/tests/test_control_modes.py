"""Control as an explicit mode, not an inference (#308), one per figure (#337).

Four things are pinned here, and the order is the order they matter in.

**One player per figure**, because the whole feature rests on it: every
combatant has its own mode, a person or the AI, written when it is created,
and nothing battle-wide is read (#337). Before #337 the battle held a
default the rows followed; the tests that pinned that precedence now pin
that there is none.

**The mixed advance**, because that is where a mode stops being a setting
and becomes behaviour: with some combatants automatic and some manual, one
press of Advance must run the automatic ones and stop at the first manual
one, and the readout must name who it stopped for — from stored state, on a
reload, not as a flash when it happens.

**Switching mid-battle**, including the case that would otherwise wedge a
battle: handing the *awaited* combatant to the AI while the turn is paused
on it.

**Ownership**, because manual means "its owner decides" and since #305 an
owner may have no account — and because the old inference (``player_id is
not None``) silently missed a guest's seat entirely.
"""

import json
from unittest import mock

from django.test import Client
from django.urls import NoReverseMatch, reverse
from django.utils.html import escape
from django.utils.text import capfirst

from battle import control, profiles, services
from battle.access import Actor, decides_for
from battle.engine.state import BattleState
from battle.models import Battle, BattleDraft, BattleEvent
from battle.persistence import dump_state
from battle.refusal_words import refusal_words
from battle.services import (
    MENU_TOKEN_KEY,
    PAUSED_BOARD_KEY,
    advance_turn,
    claim_seat,
    create_battle,
    manual_controllers,
    menu_token,
    record_player_action,
    set_combatant_control_mode,
    set_seat_ready,
    start_battle,
)
from battle.tests.fixed_refusals import with_fixed_refusals
from battle.tests.played_by_hand import create_battle_played_by_hand
from battle.tests.push_answers import past_pushes
from battle.views import ROSTER_VERSION_FIELD, advance_control
from battle.wording import words
from common.guest import GUEST_KEY_SESSION_FIELD
from common.test_helpers import BaseTestCase, says

# A seed whose first turn does not end the fight, so a battle has room to
# be paused, resumed, and re-advanced inside one test.
STEADY_SEED = 11


# ------------------------------------------------------------- precedence


class OnePlayerPerFigureTest(BaseTestCase):
    """Each figure has its own mode; the battle has none to follow (#337)."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(
            self.dm, name="One player each", count=2, seed=STEADY_SEED
        )
        self.combatant = self.battle.combatants.first()

    def test_a_new_figure_is_the_ais_written_on_its_own_row(self):
        """Was: a figure with no mode of its own followed the battle."""
        self.assertEqual(self.combatant.control_mode, control.AUTOMATIC)
        self.assertEqual(
            control.effective_mode(self.battle, self.combatant), control.AUTOMATIC
        )

    def test_a_figures_own_mode_is_the_one_it_plays_under(self):
        self.combatant.control_mode = control.MANUAL
        self.assertTrue(control.is_manual(self.battle, self.combatant))

    def test_the_deprecated_battle_column_is_never_read(self):
        """Was: a figure's own mode overrode a manual battle. The column is
        kept one release for the old code (#337) and nothing reads it."""
        self.battle.control_mode = control.MANUAL
        self.assertFalse(control.is_manual(self.battle, self.combatant))
        self.combatant.control_mode = control.MANUAL
        self.battle.control_mode = control.AUTOMATIC
        self.assertTrue(control.is_manual(self.battle, self.combatant))

    def test_follow_the_battle_is_not_a_mode(self):
        """Was: inherit was not a battle-level mode. It is no mode at all."""
        with self.assertRaises(ValueError):
            control.clean_combatant_mode("")
        with self.assertRaises(ValueError):
            control.clean_combatant_mode("semi-automatic")
        self.assertEqual(control.clean_combatant_mode(control.MANUAL), control.MANUAL)

    def test_a_figure_may_not_be_set_to_follow_anything(self):
        """Was: a combatant could hold inherit. Neither the empty string nor
        nothing at all is a mode now."""
        with self.assertRaises(ValueError):
            control.clean_combatant_mode(None)
        with self.assertRaises(ValueError):
            set_combatant_control_mode(self.battle.pk, self.combatant.pk, "")
        self.combatant.refresh_from_db()
        self.assertEqual(self.combatant.control_mode, control.AUTOMATIC)

    def test_there_is_no_battle_wide_setting_to_set(self):
        """Was: "set them all" cleared the overrides. There is no battle-wide
        setting left to set, by service or by address."""
        self.assertFalse(hasattr(services, "set_battle_control_mode"))
        with self.assertRaises(NoReverseMatch):
            reverse("battle:control", args=[self.battle.pk])

    def test_creation_writes_each_figures_own_mode(self):
        """Was: setting the battle's default left overrides standing. Each
        figure is created with the mode asked for it, slot by slot."""
        battle = create_battle(
            self.dm,
            name="Slots",
            count=3,
            seed=STEADY_SEED,
            manual_fighter_slots=(1,),
        )
        self.assertEqual(
            list(
                battle.combatants.order_by("pk").values_list("control_mode", flat=True)
            ),
            [control.AUTOMATIC, control.MANUAL, control.AUTOMATIC],
        )

    def test_a_slot_that_names_no_figure_is_a_callers_mistake(self):
        with self.assertRaises(ValueError):
            create_battle(
                self.dm, name="Stray", count=2, seed=5, manual_fighter_slots=(2,)
            )
        with self.assertRaises(ValueError):
            create_battle(
                self.dm, name="Stray", count=2, seed=5, manual_beast_slots=(0,)
            )


# --------------------------------------------------------- the advance


class AutomaticBattleTest(BaseTestCase):
    """ "Play this whole battle for me, I just want to watch." """

    def test_an_automatic_battle_never_stops_for_anybody(self):
        dm = self.create_dm()
        battle = create_battle(dm, name="Watch", count=3, seed=STEADY_SEED)
        self.assertEqual(
            set(battle.combatants.values_list("control_mode", flat=True)),
            {control.AUTOMATIC},
        )
        self.assertEqual(manual_controllers(battle), {})
        for _press in range(4):
            battle, events = advance_turn(battle.pk)
            self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
            if battle.status in (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE):
                break
            self.assertTrue(events)


class ManualBattleTest(BaseTestCase):
    """A manual battle stops for its owner before anything happens."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle_played_by_hand(
            self.dm, name="By hand", count=3, seed=STEADY_SEED
        )

    def test_every_combatant_is_manual_and_owned_by_whoever_made_it(self):
        controllers = manual_controllers(self.battle)
        self.assertEqual(
            set(controllers),
            set(self.battle.combatants.values_list("pk", flat=True)),
        )
        self.assertEqual(set(controllers.values()), {self.dm.username})

    def test_the_first_advance_parks_on_a_combatant_and_commits_nothing(self):
        battle, events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(events, [])
        self.assertEqual(battle.turn_number, 0)
        awaited = battle.pending_input_json["combatant_id"]
        self.assertIn(awaited, set(battle.combatants.values_list("pk", flat=True)))
        self.assertTrue(battle.pending_input_json["candidates"])

    def test_the_owner_decides_for_a_combatant_nobody_is_seated_in(self):
        """Manual on an unseated figure would name an owner who does not
        exist, unless "owner" reaches past the seat to whoever runs the
        battle. This is the test that says it does."""
        battle, _events = advance_turn(self.battle.pk)
        awaited = battle.combatants.get(pk=battle.pending_input_json["combatant_id"])
        self.assertTrue(decides_for(Actor(user=self.dm, guest_key=""), battle, awaited))
        top = battle.pending_input_json["candidates"][0]
        battle, _events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=battle.pending_input_json["combatant_id"],
            turn=battle.pending_input_json["turn"],
            letter=top["letter"],
            target_id=top.get("target_id"),
            spell_key=top.get("spell_key") or "",
        )
        # Either the turn moved on to the next manual combatant, or it
        # committed — never "nothing happened".
        self.assertIn(
            battle.status,
            (
                Battle.STATUS_AWAITING,
                Battle.STATUS_PAUSED,
                Battle.STATUS_FINISHED,
                Battle.STATUS_STALEMATE,
            ),
        )
        if battle.status == Battle.STATUS_AWAITING:
            self.assertNotEqual(battle.pending_input_json["combatant_id"], awaited.pk)


class MixedBattleTest(BaseTestCase):
    """ "I'll drive my own fighter, let the AI run the rest." """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(self.dm, name="Mixed", count=3, seed=STEADY_SEED)
        self.mine = self.battle.combatants.all()[1]
        set_combatant_control_mode(self.battle.pk, self.mine.pk, control.MANUAL)
        self.battle.refresh_from_db()
        # The mode change files its own log line; a turn's events are
        # counted against that baseline, not against an empty log.
        self.logged_before = self.battle.events.count()

    def test_only_the_manual_combatant_is_awaited(self):
        self.assertEqual(set(manual_controllers(self.battle)), {self.mine.pk})

    def test_advance_runs_the_ai_ones_and_stops_at_the_manual_one(self):
        battle, events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], self.mine.pk)
        # The partial turn rolled back: the AI combatants' decisions are
        # replayed after the choice, not half-committed before it.
        self.assertEqual(events, [])
        self.assertEqual(battle.events.count(), self.logged_before)

    def test_the_readout_names_who_the_battle_is_waiting_on(self):
        battle, _events = advance_turn(self.battle.pk)
        readout = advance_control(battle, Actor(user=self.dm, guest_key=""))
        assert readout is not None
        self.assertFalse(readout["enabled"])
        self.assertEqual(readout["waiting_on"], self.mine.display_name)
        self.assertEqual(
            readout["label"],
            words().control.waiting_on_move.format(name=self.mine.display_name),
        )

    def test_the_readout_is_state_driven_and_survives_a_reload(self):
        advance_turn(self.battle.pk)
        self.login_as(self.dm)
        response = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertContains(
            response,
            escape(words().control.waiting_on_move.format(name=self.mine.display_name)),
        )

    def test_choosing_resumes_the_turn_and_commits_the_ai_decisions_too(self):
        battle, _events = advance_turn(self.battle.pk)
        top = battle.pending_input_json["candidates"][0]
        battle, events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=battle.pending_input_json["combatant_id"],
            turn=battle.pending_input_json["turn"],
            letter=top["letter"],
            target_id=top.get("target_id"),
            spell_key=top.get("spell_key") or "",
        )
        if not events:
            battle, events = past_pushes(battle, self.dm)
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_number, 1)
        self.assertTrue(events)
        credited = [
            event
            for event in events
            if event.event_type == "decision"
            and says(
                event.payload["chosen"]["rationale"],
                words().services.chosen_by,
                self.dm.username,
            )
        ]
        self.assertTrue(credited, "the manual combatant's decision credits its owner")

    def test_an_idle_readout_offers_the_plain_advance(self):
        readout = advance_control(self.battle, Actor(user=self.dm, guest_key=""))
        assert readout is not None
        self.assertTrue(readout["enabled"])
        self.assertEqual(readout["label"], words().control.advance_turn)

    def test_a_spectator_gets_no_advance_readout_at_all(self):
        watcher = self.create_player()
        self.assertIsNone(
            advance_control(self.battle, Actor(user=watcher, guest_key=""))
        )


# ------------------------------------------------------- switching modes


class SwitchingMidBattleTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(self.dm, name="Switch", count=3, seed=STEADY_SEED)
        self.mine = self.battle.combatants.all()[1]

    def test_handing_the_awaited_combatant_to_the_ai_unsticks_the_battle(self):
        """The wedge this guards: a battle paused on a figure whose owner
        has gone. Without clearing the pause, Advance stays disabled and
        nobody is ever coming."""
        set_combatant_control_mode(self.battle.pk, self.mine.pk, control.MANUAL)
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        battle, _combatant, _event = set_combatant_control_mode(
            battle.pk, self.mine.pk, control.AUTOMATIC
        )
        self.assertEqual(battle.status, Battle.STATUS_PAUSED)
        self.assertEqual(battle.pending_input_json, {})
        battle, events = advance_turn(battle.pk)
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_number, 1)
        self.assertTrue(events)

    def test_taking_a_figure_back_stops_the_next_advance_for_it(self):
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.turn_number, 1)
        battle, _combatant, _event = set_combatant_control_mode(
            battle.pk, self.mine.pk, control.MANUAL
        )
        battle, events = advance_turn(battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], self.mine.pk)
        self.assertEqual(events, [])

    def test_a_recorded_choice_is_dropped_when_its_combatant_goes_automatic(self):
        """The stale-input case: the choice was the person's, and the
        person is no longer the one deciding."""
        for combatant in self.battle.combatants.all():
            set_combatant_control_mode(self.battle.pk, combatant.pk, control.MANUAL)
        battle, _events = advance_turn(self.battle.pk)
        top = battle.pending_input_json["candidates"][0]
        awaited = battle.pending_input_json["combatant_id"]
        record_player_action(
            battle.pk,
            self.dm,
            combatant_id=battle.pending_input_json["combatant_id"],
            turn=battle.pending_input_json["turn"],
            letter=top["letter"],
            target_id=top.get("target_id"),
            spell_key=top.get("spell_key") or "",
        )
        battle = Battle.objects.get(pk=battle.pk)
        self.assertIn(str(awaited), battle.turn_inputs_json)
        battle, _combatant, _event = set_combatant_control_mode(
            battle.pk, awaited, control.AUTOMATIC
        )
        self.assertEqual(battle.turn_inputs_json, {})

    def test_switching_a_combatant_that_is_not_in_this_battle_is_refused(self):
        other = create_battle(self.dm, name="Other", count=2, seed=3)
        stranger = other.combatants.first()
        with self.assertRaises(ValueError):
            set_combatant_control_mode(self.battle.pk, stranger.pk, control.MANUAL)


class HandOffMidTurnTest(BaseTestCase):
    """A change of who decides a figure, mid-turn, asks the seats again.

    Review of #154: handing a figure to the AI, or back to a person, changes
    what the turn does before the seats after it choose, so a choice stored
    on the board as it stood would play on another one unconfirmed. The
    stored choices from the earliest changed figure on, in the turn's order,
    are dropped, those of the seats that act before it stand, and the seat
    the turn now stops for is asked at once, with no Advance; a change that
    leaves every figure deciding as it did keeps them all.
    """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        battle = create_battle_played_by_hand(
            self.dm, name="Hand off", count=3, seed=STEADY_SEED
        )
        self.battle, _events = advance_turn(battle.pk)
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.first_seat = self.battle.pending_input_json["combatant_id"]
        self.turns_played = self.battle.turn_number
        self.turn = self.battle.pending_input_json["turn"]

    def choose_first_option(self) -> Battle:
        """The awaited seat takes its menu's first option; the battle after."""
        pending = self.battle.pending_input_json
        option = pending["candidates"][0]
        battle, _events = record_player_action(
            self.battle.pk,
            self.dm,
            combatant_id=pending["combatant_id"],
            turn=pending["turn"],
            letter=option["letter"],
            target_id=option.get("target_id"),
            spell_key=option.get("spell_key") or "",
        )
        return battle

    def assert_pause_stands(self, battle: Battle, awaited: dict) -> None:
        """The pause is ``awaited`` still: the same seat, menu, token, events
        and board, the board's event number moved on with the lines filed
        since (tarmar-studio #330), as the saved state's is."""
        pending = dict(battle.pending_input_json)
        board = pending.pop(PAUSED_BOARD_KEY)
        expected = dict(awaited)
        profile = profiles.for_battle(battle)
        renumbered = profile.load(expected.pop(PAUSED_BOARD_KEY))
        profile.carry_numbering(renumbered, profile.load(battle.state_json))
        self.assertEqual(pending, expected)
        self.assertEqual(board, dump_state(renumbered))

    def hand(self, combatant_id: int, mode: str) -> Battle:
        """Set one figure's mode as the Game Master; the battle after."""
        battle, _combatant, _event = set_combatant_control_mode(
            self.battle.pk, combatant_id, mode
        )
        return battle

    def assert_asked_without_a_turn(self, battle: Battle, seat: int) -> None:
        """Nothing stored, and ``seat`` asked on this turn with a menu."""
        self.assertEqual(battle.turn_inputs_json, {})
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_number, self.turns_played)
        self.assertEqual(battle.pending_input_json["combatant_id"], seat)
        self.assertEqual(battle.pending_input_json["turn"], self.turn)
        self.assertTrue(battle.pending_input_json["candidates"])

    def test_a_seat_with_a_stored_choice_handed_to_the_ai(self):
        self.battle = self.choose_first_option()
        second_seat = self.battle.pending_input_json["combatant_id"]
        self.assertEqual(list(self.battle.turn_inputs_json), [str(self.first_seat)])

        battle = self.hand(self.first_seat, control.AUTOMATIC)

        self.assert_asked_without_a_turn(battle, second_seat)
        note = battle.events.order_by("-pk").first()
        self.assertTrue(says(note.message, words().services.choices_cleared))

    def test_the_awaited_seat_handed_to_the_ai_asks_the_next_one_at_once(self):
        battle = self.hand(self.first_seat, control.AUTOMATIC)

        next_seat = battle.pending_input_json["combatant_id"]
        self.assertNotEqual(next_seat, self.first_seat)
        self.assertIn(next_seat, manual_controllers(battle))
        self.assert_asked_without_a_turn(battle, next_seat)

    def test_an_earlier_ai_seat_handed_to_a_person_is_asked_first(self):
        self.battle = self.hand(self.first_seat, control.AUTOMATIC)
        self.assertNotEqual(
            self.battle.pending_input_json["combatant_id"], self.first_seat
        )
        self.battle = self.choose_first_option()

        battle = self.hand(self.first_seat, control.MANUAL)

        self.assert_asked_without_a_turn(battle, self.first_seat)

    def three_seats(self) -> tuple[int, int, int]:
        """The turn's three seats in the order it asks them: the first has
        chosen and the second is awaited, as the battle is left."""
        self.battle = self.choose_first_option()
        second_seat = self.battle.pending_input_json["combatant_id"]
        (third_seat,) = set(manual_controllers(self.battle)) - {
            self.first_seat,
            second_seat,
        }
        return self.first_seat, second_seat, third_seat

    def last_line(self, battle: Battle) -> str:
        return battle.events.order_by("-pk").first().message

    def test_the_awaited_seat_handed_to_the_ai_keeps_the_earlier_choice(self):
        """The first seat chose on a board the hand-off does not touch."""
        first, second, third = self.three_seats()
        stored = dict(self.battle.turn_inputs_json)

        battle = self.hand(second, control.AUTOMATIC)

        self.assertEqual(battle.turn_inputs_json, stored)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], third)
        self.assertEqual(battle.pending_input_json["turn"], self.turn)
        self.assertEqual(battle.turn_number, self.turns_played)
        # Nothing stored was dropped, so the line says nothing was.
        self.assertFalse(says(self.last_line(battle), words().services.choices_cleared))
        self.assertIn(str(first), battle.turn_inputs_json)

    def test_the_first_seat_handed_to_the_ai_clears_every_seat_after_it(self):
        first, second, third = self.three_seats()
        self.battle = self.choose_first_option()
        self.assertEqual(self.battle.pending_input_json["combatant_id"], third)
        self.assertEqual(set(self.battle.turn_inputs_json), {str(first), str(second)})

        battle = self.hand(first, control.AUTOMATIC)

        self.assert_asked_without_a_turn(battle, second)
        self.assertTrue(says(self.last_line(battle), words().services.choices_cleared))

    def test_a_later_seat_handed_to_the_ai_keeps_what_comes_before_it(self):
        """The second seat chose, and the third is handed over: the first two
        choices stand and the third is no longer waited on."""
        first, second, third = self.three_seats()
        self.battle = self.choose_first_option()
        stored = dict(self.battle.turn_inputs_json)
        self.assertEqual(set(stored), {str(first), str(second)})

        battle = self.hand(third, control.AUTOMATIC)

        self.assertEqual(battle.turn_inputs_json, stored)
        self.assertEqual(battle.turn_number, self.turns_played)
        # Every action is chosen: if the turn stops at all, it is for a push.
        battle, _events = past_pushes(battle, self.dm)
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)

    def test_a_middle_seat_handed_over_clears_its_choice_and_says_from_whom(self):
        first, second, third = self.three_seats()
        self.battle = self.choose_first_option()
        stored = dict(self.battle.turn_inputs_json)
        middle = self.battle.combatants.get(pk=second)

        battle = self.hand(second, control.AUTOMATIC)

        self.assertEqual(battle.turn_inputs_json, {str(first): stored[str(first)]})
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], third)
        self.assertTrue(
            says(
                self.last_line(battle),
                words().services.later_choices_cleared,
                middle.display_name,
            )
        )

    def test_the_line_names_each_cleared_choice_with_its_own_cause(self):
        """A stored choice the replayed menu no longer offers is dropped
        before the changed figure is reached: the line gives that seat its
        own cause, not the change's, and claims no other choice was cleared
        (#215 review)."""
        first, second, third = self.three_seats()
        self.battle = self.choose_first_option()
        stored = dict(self.battle.turn_inputs_json)
        stored[str(second)] = {
            **stored[str(second)],
            "letter": "an option never offered",
        }
        Battle.objects.filter(pk=self.battle.pk).update(turn_inputs_json=stored)
        middle = self.battle.combatants.get(pk=second)

        battle = self.hand(third, control.AUTOMATIC)

        self.assertEqual(battle.turn_inputs_json, {str(first): stored[str(first)]})
        self.assertEqual(battle.pending_input_json["combatant_id"], second)
        line = self.last_line(battle)
        self.assertTrue(
            says(line, words().services.stale_choice_dropped, middle.display_name)
        )
        self.assertFalse(says(line, words().services.later_choices_cleared))
        self.assertFalse(says(line, words().services.choices_cleared))

    def test_one_run_of_the_turn_settles_the_choices_and_the_next_seat(self):
        """The choices kept and the seat asked come from the same run."""
        _first, second, _third = self.three_seats()

        with mock.patch(
            "battle.services._dry_run_turn", wraps=services._dry_run_turn
        ) as dry_run:
            self.hand(second, control.AUTOMATIC)

        self.assertEqual(dry_run.call_count, 1)

    def test_a_seat_after_the_awaited_one_changing_leaves_the_pause_alone(self):
        """The awaited seat acts before the change, so its menu stands."""
        first, second, third = self.three_seats()
        stored = dict(self.battle.turn_inputs_json)
        awaited = dict(self.battle.pending_input_json)

        battle = self.hand(third, control.AUTOMATIC)

        self.assertEqual(battle.turn_inputs_json, stored)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assert_pause_stands(battle, awaited)

    def test_a_change_that_leaves_every_mode_as_it_was_keeps_the_choices(self):
        self.battle = self.choose_first_option()
        awaited = self.battle.pending_input_json
        stored = self.battle.turn_inputs_json

        # Set to the person who already plays it: nobody decides otherwise.
        battle = self.hand(self.first_seat, control.MANUAL)
        battle = self.hand(self.first_seat, control.MANUAL)

        self.assertEqual(battle.turn_inputs_json, stored)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assert_pause_stands(battle, awaited)


# ---------------------------------------------------------------- the log


class ControlChangesAreLoggedTest(BaseTestCase):
    """A figure that starts behaving differently mid-fight owes the log a
    reason. Without these lines the log stops explaining itself."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(self.dm, name="Logged", count=2, seed=STEADY_SEED)
        self.combatant = self.battle.combatants.first()

    def test_a_change_of_player_is_filed_in_the_configured_words(self):
        """Was: a battle-level change was filed. A change of one figure's
        player is the only change there is, filed as a status line."""
        _battle, combatant, event = set_combatant_control_mode(
            self.battle.pk, self.combatant.pk, control.MANUAL
        )
        assert event is not None
        self.assertEqual(event.event_type, "status")
        self.assertEqual(
            event.message,
            words().control.played_by_hand.format(
                name=combatant.display_name, decided_by=self.dm.username
            ),
        )
        self.assertEqual(event.payload["scope"], "combatant")

    def test_handing_a_figure_to_the_ai_says_so(self):
        """Was: setting them all said so. Handing one figure to the AI names
        the AI as its player."""
        set_combatant_control_mode(self.battle.pk, self.combatant.pk, control.MANUAL)
        _battle, combatant, event = set_combatant_control_mode(
            self.battle.pk, self.combatant.pk, control.AUTOMATIC
        )
        assert event is not None
        said = words().control
        self.assertEqual(
            event.message,
            said.hands_to_ai.format(name=combatant.display_name, ai=said.ai_owner),
        )
        self.assertEqual(event.payload["control_mode"], control.AUTOMATIC)

    def test_a_combatant_change_names_the_figure_and_who_decides_it(self):
        _battle, _combatant, event = set_combatant_control_mode(
            self.battle.pk, self.combatant.pk, control.MANUAL
        )
        assert event is not None
        self.assertIn(self.combatant.display_name, event.message)
        self.assertIn("played by hand", event.message)
        self.assertIn(self.dm.username, event.message)
        self.assertEqual(event.payload["combatant_id"], self.combatant.pk)
        self.assertEqual(event.payload["control_mode"], control.MANUAL)

    def test_handing_one_back_is_refused_rather_than_followed(self):
        """Was: handing one back to the battle said what it now followed.
        There is nothing to follow: the request is refused and the figure
        keeps its player."""
        set_combatant_control_mode(self.battle.pk, self.combatant.pk, control.MANUAL)
        logged = self.battle.events.count()
        with self.assertRaises(ValueError):
            set_combatant_control_mode(self.battle.pk, self.combatant.pk, "")
        self.combatant.refresh_from_db()
        self.assertEqual(self.combatant.control_mode, control.MANUAL)
        self.assertEqual(self.battle.events.count(), logged)

    def test_the_line_takes_the_next_sequence_and_the_turn_after_it_agrees(self):
        """The numbering trap: a control line minted outside the engine's
        counter would collide with the next turn's events."""
        _battle, _combatant, event = set_combatant_control_mode(
            self.battle.pk, self.combatant.pk, control.AUTOMATIC
        )
        assert event is not None
        battle, events = advance_turn(self.battle.pk)
        self.assertTrue(events)
        self.assertTrue(all(other.sequence > event.sequence for other in events))
        sequences = list(battle.events.values_list("sequence", flat=True))
        self.assertEqual(len(sequences), len(set(sequences)))

    def test_a_lobby_has_no_log_to_write_to_yet(self):
        lobby = create_battle(self.dm, name="Lobby", count=2, seed=5, player_seats=1)
        self.assertEqual(lobby.status, Battle.STATUS_LOBBY)
        figure = lobby.combatants.filter(is_open_seat=False).first()
        battle, combatant, event = set_combatant_control_mode(
            lobby.pk, figure.pk, control.MANUAL
        )
        self.assertIsNone(event)
        self.assertEqual(combatant.control_mode, control.MANUAL)
        self.assertEqual(BattleEvent.objects.filter(battle=battle).count(), 0)


# ------------------------------------------------------- seats and guests


class SeatsCarryTheModeTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()
        self.battle = create_battle(
            self.dm, name="Seated", count=2, seed=STEADY_SEED, player_seats=1
        )
        self.seat = self.battle.combatants.filter(is_open_seat=True).first()

    def test_claiming_a_seat_writes_manual_down_rather_than_implying_it(self):
        seat = claim_seat(self.battle.pk, self.seat.pk, self.player, archetype="archer")
        self.assertEqual(seat.control_mode, control.MANUAL)

    def test_releasing_a_seat_hands_it_back_to_the_ai(self):
        """Was: releasing handed it back to the battle. An empty seat has
        nobody to play it until somebody claims it again."""
        from battle.services import release_seat

        claim_seat(self.battle.pk, self.seat.pk, self.player, archetype="archer")
        seat = release_seat(self.battle.pk, self.seat.pk, self.player)
        self.assertEqual(seat.control_mode, control.AUTOMATIC)

    def test_a_seated_player_is_awaited_in_an_otherwise_automatic_battle(self):
        seat = claim_seat(self.battle.pk, self.seat.pk, self.player, archetype="archer")
        set_seat_ready(self.battle.pk, seat.pk, self.player, ready=True)
        start_battle(self.battle.pk)
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(
            set(
                battle.combatants.exclude(pk=seat.pk).values_list(
                    "control_mode", flat=True
                )
            ),
            {control.AUTOMATIC},
        )
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], seat.pk)

    def test_a_player_may_hand_their_own_fighter_to_the_ai_and_keep_the_seat(self):
        seat = claim_seat(self.battle.pk, self.seat.pk, self.player, archetype="archer")
        set_seat_ready(self.battle.pk, seat.pk, self.player, ready=True)
        start_battle(self.battle.pk)
        battle, _combatant, _event = set_combatant_control_mode(
            self.battle.pk, seat.pk, control.AUTOMATIC
        )
        self.assertEqual(manual_controllers(battle), {})
        seat.refresh_from_db()
        self.assertEqual(seat.player_id, self.player.pk)
        battle, events = advance_turn(battle.pk)
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertTrue(events)


class GuestSeatsAreControlledToneTest(BaseTestCase):
    """The gap the old inference left (#305 + #308).

    Control was ``player_id is not None``. A guest's claim lands on
    ``guest_key``, not on ``player``, so a guest who claimed a seat was
    quietly played by the AI — the one thing claiming a seat is for.
    """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.client = Client()
        self.battle = create_battle(
            self.dm, name="Guest seat", count=2, seed=STEADY_SEED, player_seats=1
        )
        self.seat = self.battle.combatants.filter(is_open_seat=True).first()

    def guest_key(self):
        # A claim mints the key; peek at it the way the seat endpoints do.
        self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        session = self.client.session
        session[GUEST_KEY_SESSION_FIELD] = "guest-token-308"
        session.save()
        return "guest-token-308"

    def test_a_guest_who_claims_a_seat_actually_plays_it(self):
        key = self.guest_key()
        seat = claim_seat(
            self.battle.pk, self.seat.pk, None, guest_key=key, archetype="archer"
        )
        self.assertEqual(seat.control_mode, control.MANUAL)
        set_seat_ready(self.battle.pk, seat.pk, None, guest_key=key, ready=True)
        start_battle(self.battle.pk)
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], seat.pk)
        self.assertEqual(
            manual_controllers(battle)[seat.pk], words().control.guest_owner
        )

    def test_the_guest_who_holds_the_seat_is_the_one_who_decides(self):
        key = self.guest_key()
        seat = claim_seat(
            self.battle.pk, self.seat.pk, None, guest_key=key, archetype="archer"
        )
        holder = Actor(user=None, guest_key=key)
        stranger = Actor(user=None, guest_key="somebody-else")
        self.assertTrue(decides_for(holder, self.battle, seat))
        self.assertFalse(decides_for(stranger, self.battle, seat))
        # A Game Master overrides (#180, Spencer's decision of 2026-11-10);
        # the battle's maker, when not a Game Master, does not.
        self.assertTrue(
            decides_for(Actor(user=self.dm, guest_key=""), self.battle, seat)
        )
        maker = self.create_player(username="maker180")
        self.battle.created_by = maker
        self.battle.save(update_fields=["created_by"])
        self.assertFalse(
            decides_for(Actor(user=maker, guest_key=""), self.battle, seat)
        )


# ------------------------------------------------------------- endpoints


class ControlEndpointTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.owner = self.create_player()
        self.battle = create_battle(
            self.owner, name="Endpoints", count=3, seed=STEADY_SEED
        )
        self.combatant = self.battle.combatants.first()

    def control_url(self) -> str:
        """The one figure's player endpoint."""
        return reverse(
            "battle:combatant-control", args=[self.battle.pk, self.combatant.pk]
        )

    def test_the_owner_takes_a_figure_to_play_by_hand(self):
        """Was: the owner set the battle default. The owner names one
        figure's player."""
        self.login_as(self.owner)
        response = self.client.post(
            self.control_url(), {"control_mode": control.MANUAL}
        )
        self.assertEqual(response.status_code, 302)
        self.combatant.refresh_from_db()
        self.assertEqual(self.combatant.control_mode, control.MANUAL)

    def test_the_owner_hands_a_figure_back_to_the_ai(self):
        """Was: set them all cleared the overrides. The owner hands one
        figure back to the AI, and only that figure changes."""
        for combatant in self.battle.combatants.all():
            set_combatant_control_mode(self.battle.pk, combatant.pk, control.MANUAL)
        self.login_as(self.owner)
        self.client.post(self.control_url(), {"control_mode": control.AUTOMATIC})
        modes = dict(self.battle.combatants.values_list("pk", "control_mode"))
        self.assertEqual(modes.pop(self.combatant.pk), control.AUTOMATIC)
        self.assertEqual(set(modes.values()), {control.MANUAL})

    def test_a_stranger_may_not_set_anything(self):
        stranger = self.create_user(username="stranger308")
        self.login_as(stranger)
        response = self.client.post(
            reverse(
                "battle:combatant-control", args=[self.battle.pk, self.combatant.pk]
            ),
            {"control_mode": control.MANUAL},
        )
        self.assertEqual(response.status_code, 403)

    def test_a_junk_mode_is_refused_rather_than_stored(self):
        self.login_as(self.owner)
        for junk in ("whenever", ""):
            with self.subTest(mode=junk):
                response = self.client.post(self.control_url(), {"control_mode": junk})
                self.assertEqual(response.status_code, 400)
                self.combatant.refresh_from_db()
                self.assertEqual(self.combatant.control_mode, control.AUTOMATIC)

    def test_a_seated_player_sets_their_own_combatants_mode(self):
        lobby = create_battle(
            self.owner, name="Lobby ctl", count=2, seed=5, player_seats=1
        )
        seat = lobby.combatants.filter(is_open_seat=True).first()
        player = self.create_user(username="seated308")
        seat = claim_seat(lobby.pk, seat.pk, player, archetype="archer")
        self.login_as(player)
        response = self.client.post(
            reverse("battle:combatant-control", args=[lobby.pk, seat.pk]),
            {"control_mode": control.AUTOMATIC},
        )
        self.assertEqual(response.status_code, 302)
        seat.refresh_from_db()
        self.assertEqual(seat.control_mode, control.AUTOMATIC)

    def test_an_unknown_combatant_is_a_404_not_a_silent_no_op(self):
        self.login_as(self.owner)
        other = create_battle(self.owner, name="Elsewhere", count=2, seed=9)
        response = self.client.post(
            reverse(
                "battle:combatant-control",
                args=[self.battle.pk, other.combatants.first().pk],
            ),
            {"control_mode": control.MANUAL},
        )
        self.assertEqual(response.status_code, 404)

    def test_the_payload_carries_each_mode_and_the_advance_readout(self):
        """No battle-wide mode in the payload (#337): each seat carries its
        own, with the person its menu offers this viewer."""
        self.login_as(self.owner)
        response = self.client.get(reverse("battle:state", args=[self.battle.pk]))
        payload = json.loads(response.content)
        self.assertNotIn("control_mode", payload)
        self.assertEqual(payload["advance"]["label"], words().control.advance_turn)
        self.assertTrue(payload["advance"]["enabled"])
        seat = payload["seats"][0]
        self.assertEqual(seat["control_mode"], control.AUTOMATIC)
        self.assertNotIn("effective_control_mode", seat)
        self.assertEqual(seat["person_option"], capfirst(words().control.you))
        self.assertEqual(seat["controller"], words().control.ai_owner)
        self.assertIn("Automatic", seat["control_line"])

    def test_the_panel_is_offered_to_whoever_runs_the_battle_only(self):
        heading = escape(words().control.players_heading)
        self.login_as(self.owner)
        response = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertContains(response, heading)
        watcher = self.create_user(username="watcher308")
        self.login_as(watcher)
        response = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertNotContains(response, heading)


class AiStandsInForAnAbsentPlayerTest(BaseTestCase):
    """Handing an awaited choice to the AI used to be DM-only, which left a
    guest-run battle — one with no DM anywhere near it — with no way past
    an absent player (#305/#308)."""

    def setUp(self):
        super().setUp()
        self.owner = self.create_player()
        self.player = self.create_user(username="absent308")
        self.battle = create_battle(
            self.owner, name="Absent", count=2, seed=STEADY_SEED, player_seats=1
        )
        seat = self.battle.combatants.filter(is_open_seat=True).first()
        self.seat = claim_seat(self.battle.pk, seat.pk, self.player, archetype="archer")
        set_seat_ready(self.battle.pk, self.seat.pk, self.player, ready=True)
        start_battle(self.battle.pk)

    def test_the_battles_maker_may_not_hand_a_held_seat_s_choice_to_the_ai(self):
        """Spencer's decision on #180: a held seat belongs to its holder, so
        the player who made the battle may not act for it. (Before #180 the
        maker could; a guest-run battle has a Game Master to unstick it only
        if one is at the table, which is the rule's cost.)"""
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        with self.assertRaisesMessage(
            ValueError, refusal_words().services.hand_choice_to_ai_denied
        ):
            record_player_action(
                battle.pk,
                self.owner,
                combatant_id=battle.pending_input_json["combatant_id"],
                turn=battle.pending_input_json["turn"],
                letter="",
                as_ai=True,
            )
        battle.refresh_from_db()
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)

    def test_a_game_master_may_hand_a_held_seat_s_choice_to_the_ai(self):
        """The standing rule's other half: a Game Master account overrides,
        whether or not it made the battle."""
        battle, _events = advance_turn(self.battle.pk)
        game_master = self.create_dm(username="overriding308")
        battle, _events = record_player_action(
            battle.pk,
            game_master,
            combatant_id=battle.pending_input_json["combatant_id"],
            turn=battle.pending_input_json["turn"],
            letter="",
            as_ai=True,
        )
        # The archer claimed is rolled afresh each run, and some can push.
        battle, _events = past_pushes(battle, game_master)
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)

    def test_a_bystander_may_not(self):
        battle, _events = advance_turn(self.battle.pk)
        bystander = self.create_user(username="bystander308")
        with self.assertRaisesMessage(
            ValueError, refusal_words().services.hand_choice_to_ai_denied
        ):
            record_player_action(
                self.battle.pk,
                bystander,
                combatant_id=battle.pending_input_json["combatant_id"],
                turn=battle.pending_input_json["turn"],
                letter="",
                as_ai=True,
            )


class ControlOverJsonTest(BaseTestCase):
    """The same endpoints, driven from script rather than from a form.

    The page itself posts forms — the control desk renders from stored
    state, so the reload a post causes *is* the update, and no toast or
    in-place flash is involved. The JSON shape exists so anything driving
    the battle programmatically gets back the same payload an advance
    returns, rather than a redirect it would have to follow.
    """

    def setUp(self):
        super().setUp()
        self.owner = self.create_player()
        self.battle = create_battle(
            self.owner, name="Json ctl", count=3, seed=STEADY_SEED
        )
        self.combatant = self.battle.combatants.first()
        self.login_as(self.owner)

    def post_json(self, url, body):
        return self.client.post(url, json.dumps(body), content_type="application/json")

    def test_a_json_hand_back_to_the_ai_answers_in_the_battle_payload(self):
        """Was: a JSON battle change answered in the payload. There is no
        battle change; handing a figure back to the AI answers the same way."""
        set_combatant_control_mode(self.battle.pk, self.combatant.pk, control.MANUAL)
        response = self.post_json(
            reverse(
                "battle:combatant-control", args=[self.battle.pk, self.combatant.pk]
            ),
            {"control_mode": control.AUTOMATIC},
        )
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        seats = {seat["combatant_id"]: seat for seat in payload["seats"]}
        self.assertEqual(seats[self.combatant.pk]["control_mode"], control.AUTOMATIC)
        self.assertTrue(payload["advance"]["enabled"])

    def test_a_json_combatant_change_answers_in_the_battle_payload(self):
        response = self.post_json(
            reverse(
                "battle:combatant-control", args=[self.battle.pk, self.combatant.pk]
            ),
            {"control_mode": control.MANUAL},
        )
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        seats = {seat["combatant_id"]: seat for seat in payload["seats"]}
        self.assertEqual(seats[self.combatant.pk]["control_mode"], control.MANUAL)
        self.assertEqual(seats[self.combatant.pk]["controller"], self.owner.username)

    def test_a_junk_combatant_mode_is_refused(self):
        response = self.client.post(
            reverse(
                "battle:combatant-control", args=[self.battle.pk, self.combatant.pk]
            ),
            {"control_mode": "occasionally"},
        )
        self.assertEqual(response.status_code, 400)
        self.combatant.refresh_from_db()
        self.assertEqual(self.combatant.control_mode, control.AUTOMATIC)

    def test_unparseable_json_is_refused_rather_than_guessed_at(self):
        response = self.client.post(
            reverse(
                "battle:combatant-control", args=[self.battle.pk, self.combatant.pk]
            ),
            "{not json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


class GuestRunsAManualBattleTest(BaseTestCase):
    """A manual battle with no account behind it anywhere (#305 + #308).

    Manual means "its owner decides", and a guest's battle has an owner who
    has no username to print. This pins the one spelling the whole app uses
    for that person, so a guest is not shown a figure owned by nobody.
    """

    def setUp(self):
        super().setUp()
        self.client = Client()

    def test_the_guest_who_made_the_battle_owns_every_figure_in_it(self):
        session = self.client.session
        session[GUEST_KEY_SESSION_FIELD] = "guest-owner-308"
        session.save()
        battle = create_battle_played_by_hand(
            None,
            guest_key="guest-owner-308",
            name="Guest manual",
            count=2,
            seed=STEADY_SEED,
        )
        combatant = battle.combatants.first()
        self.assertEqual(
            control.owner_label(battle, combatant), words().control.guest_owner
        )
        self.assertEqual(
            set(manual_controllers(battle).values()), {words().control.guest_owner}
        )
        self.assertTrue(
            decides_for(
                Actor(user=None, guest_key="guest-owner-308"), battle, combatant
            )
        )
        self.assertFalse(
            decides_for(Actor(user=None, guest_key="somebody-else"), battle, combatant)
        )

    def test_the_guest_may_name_each_figures_player_from_the_pages(self):
        """Was: the guest set the battle's mode on the setup and then set
        them all. The guest names a line's player on the setup, and hands
        the figure back to the AI from the battle page."""
        response = self.client.post(reverse("battle:setup-create"))
        self.assertEqual(response.status_code, 302)
        draft_pk = int(response.url.rstrip("/").split("/")[-1])
        for archetype in ("armoured fighter", "archer"):
            self.client.post(
                reverse("battle:setup-add", args=[draft_pk]),
                {"kind": "fighter", "archetype": archetype},
            )
        response = self.client.post(
            reverse("battle:setup-entry-player", args=[draft_pk]),
            {
                "index": "1",
                ROSTER_VERSION_FIELD: str(
                    BattleDraft.objects.get(pk=draft_pk).roster_version
                ),
                control.PLAYS_KEY: control.PLAYS_RUNNER,
            },
        )
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            reverse("battle:setup-start", args=[draft_pk]), {"name": "Guest control"}
        )
        self.assertEqual(response.status_code, 302)
        battle = Battle.objects.get(name="Guest control")
        first, second = battle.combatants.order_by("pk")
        self.assertEqual(first.control_mode, control.AUTOMATIC)
        self.assertEqual(second.control_mode, control.MANUAL)
        response = self.client.post(
            reverse("battle:combatant-control", args=[battle.pk, second.pk]),
            {"control_mode": control.AUTOMATIC},
        )
        self.assertEqual(response.status_code, 302)
        second.refresh_from_db()
        self.assertEqual(second.control_mode, control.AUTOMATIC)


class RefusedGrappleReachesThePlayersLogTest(BaseTestCase):
    """A player's grapple that cannot happen still writes a line (#686).

    The player-facing half of the defect. Up to tarmar-engine v0.9.3 the
    engine refused an ATTEMPT HTH at an enemy already in somebody's grip in
    Phase 5 with a bare ``return``: the player saw their combatant's Forecast
    line and no outcome at all for the turn. Since v0.9.20 (engine #60) the
    menu leaves that attempt out, so the refusal is reached the way it still
    can be: two figures choose to grapple the same free enemy, and whichever
    grips second finds it already held (#153).
    """

    def board(self, seed: int, *, held: bool) -> tuple[Battle, int, int, int]:
        """Three figures in reach of each other, the grabber seated manual.

        Args:
            seed: The battle's seed.
            held: Whether the target starts in the rival's grip; otherwise the
                rival is seated manual too, to choose its own attempt.

        Returns:
            The battle and the grabber's, target's and rival's ids.
        """
        battle = create_battle(self.dm, name=f"Refused grip {seed}", count=3, seed=seed)
        state = BattleState.from_dict(battle.state_json)
        grabber, target, rival = state.combatants
        grabber.position, target.position = (0, 0), (1, 0)
        rival.position = (1, 0) if held else (1, -1)
        if held:
            rival.grappling = target.combatant_id
            target.grappled_by = rival.combatant_id
        # An "Entering Hand-to-Hand" condition, or o is not offered at all
        # (tarmar-engine 0.9.5, #823): the target is the slower figure.
        target.movement_modifier = (
            min(grabber.movement_modifier, rival.movement_modifier) - 1
        )
        battle.state_json = dump_state(state)
        battle.save(update_fields=["state_json"])
        set_combatant_control_mode(battle.pk, grabber.combatant_id, control.MANUAL)
        if not held:
            set_combatant_control_mode(battle.pk, rival.combatant_id, control.MANUAL)
        return battle, grabber.combatant_id, target.combatant_id, rival.combatant_id

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()

    def test_the_menu_leaves_out_an_enemy_already_held(self):
        """tarmar-engine #60, v0.9.20: the attempt the engine would refuse is
        no longer offered (it was, and this test pinned it)."""
        battle, grabber_id, target_id, _rival_id = self.board(4242, held=True)
        battle, _events = advance_turn(battle.pk)
        self.assertEqual(battle.pending_input_json["combatant_id"], grabber_id)
        self.assertNotIn(
            ("o", target_id),
            {
                (candidate["letter"], candidate["target_id"])
                for candidate in battle.pending_input_json["candidates"]
            },
        )

    def test_the_refusal_is_written_to_the_battle_log(self):
        """Both choose to grapple the free target; the one that grips second
        is refused, in the log, for the target is held by then. Seed 4201 is
        one whose first grip takes hold."""
        battle, grabber_id, target_id, rival_id = self.board(4201, held=False)
        battle, _events = advance_turn(battle.pk)
        for _seat in range(2):
            pending = battle.pending_input_json
            self.assertIn(pending["combatant_id"], (grabber_id, rival_id))
            battle, _events = record_player_action(
                battle.pk,
                self.dm,
                combatant_id=pending["combatant_id"],
                turn=pending["turn"],
                letter="o",
                target_id=target_id,
                spell_key="",
            )
        refusals = [
            event
            for event in BattleEvent.objects.filter(battle=battle, event_type="info")
            if event.payload.get("grapple_refused")
        ]
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0].payload["grapple_refused"], "target_held")
        self.assertEqual(refusals[0].payload["target"], target_id)
        names = {
            seat.pk: seat.display_name
            for seat in battle.combatants.filter(
                pk__in=(grabber_id, target_id, rival_id)
            )
        }
        self.assertIn(names[target_id], refusals[0].message)
        self.assertTrue(
            names[grabber_id] in refusals[0].message
            or names[rival_id] in refusals[0].message
        )


# ------------------------------------------------- the choice names its pause


class ChoiceNamesItsPauseTest(BaseTestCase):
    """A submitted choice belongs to one figure on one turn (#644).

    The service used to read *which* combatant a submission was for out of
    the server's own ``pending_input_json``, so a submission composed while
    the battle awaited A and landing after it had moved to B was recorded as
    B's move whenever the option was legal for B too. The generic options
    (DODGE, DEFEND, DISENGAGE) carry no target and sit on almost every menu,
    so that overlap is the ordinary case — and the battle then logged
    "chosen by <owner>" for a decision the owner never made for that figure.
    """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle_played_by_hand(
            self.dm, name="Whose move", count=3, seed=7
        )

    def awaiting(self):
        """Advance to the first pause; return (battle, awaited pk, turn)."""
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        pending = battle.pending_input_json
        return battle, pending["combatant_id"], pending["turn"]

    @staticmethod
    def generic_option(battle):
        """A menu option with no target — the kind that overlaps two menus."""
        candidates = battle.pending_input_json["candidates"]
        return next(
            (one for one in candidates if one.get("target_id") is None),
            candidates[0],
        )

    @with_fixed_refusals
    def test_a_choice_composed_for_another_combatant_is_refused(self):
        battle, awaited_id, turn = self.awaiting()
        other = battle.combatants.exclude(pk=awaited_id).first()
        option = self.generic_option(battle)
        with self.assertRaisesMessage(ValueError, "services.stale_choice"):
            record_player_action(
                battle.pk,
                self.dm,
                combatant_id=other.pk,
                turn=turn,
                letter=option["letter"],
                target_id=option.get("target_id"),
                spell_key=option.get("spell_key") or "",
            )
        battle.refresh_from_db()
        self.assertEqual(battle.turn_inputs_json, {})
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], awaited_id)

    @with_fixed_refusals
    def test_a_choice_composed_for_another_turn_is_refused(self):
        battle, awaited_id, turn = self.awaiting()
        option = self.generic_option(battle)
        with self.assertRaisesMessage(
            ValueError,
            f"services.stale_choice {battle.combatants.get(pk=awaited_id).display_name} {turn}",
        ):
            record_player_action(
                battle.pk,
                self.dm,
                combatant_id=awaited_id,
                turn=turn - 1,
                letter=option["letter"],
                target_id=option.get("target_id"),
                spell_key=option.get("spell_key") or "",
            )
        battle.refresh_from_db()
        self.assertEqual(battle.turn_inputs_json, {})

    def test_the_refusal_names_both_figures_so_the_reader_can_place_it(self):
        battle, awaited_id, turn = self.awaiting()
        awaited = battle.combatants.get(pk=awaited_id)
        other = battle.combatants.exclude(pk=awaited_id).first()
        option = self.generic_option(battle)
        with self.assertRaises(ValueError) as refusal:
            record_player_action(
                battle.pk,
                self.dm,
                combatant_id=other.pk,
                turn=turn,
                letter=option["letter"],
                target_id=option.get("target_id"),
                spell_key=option.get("spell_key") or "",
            )
        message = str(refusal.exception)
        self.assertIn(other.display_name, message)
        self.assertIn(awaited.display_name, message)

    @with_fixed_refusals
    def test_the_ai_hand_off_is_bound_to_its_pause_too(self):
        """Handing a decision to the AI names a figure as much as picking
        an option does, so a stale hand-off is refused on the same terms."""
        battle, awaited_id, turn = self.awaiting()
        other = battle.combatants.exclude(pk=awaited_id).first()
        with self.assertRaisesMessage(ValueError, "services.stale_choice"):
            record_player_action(
                battle.pk,
                self.dm,
                combatant_id=other.pk,
                turn=turn,
                letter="",
                as_ai=True,
            )
        battle.refresh_from_db()
        self.assertEqual(battle.turn_inputs_json, {})

    def test_the_matching_choice_is_still_recorded(self):
        battle, awaited_id, turn = self.awaiting()
        option = self.generic_option(battle)
        battle, _events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=awaited_id,
            turn=turn,
            letter=option["letter"],
            target_id=option.get("target_id"),
            spell_key=option.get("spell_key") or "",
        )
        self.assertNotEqual(
            (battle.status, battle.pending_input_json.get("combatant_id")),
            (Battle.STATUS_AWAITING, awaited_id),
        )

    def test_the_pause_names_its_menu(self):
        battle, _awaited_id, _turn = self.awaiting()
        pending = battle.pending_input_json
        self.assertEqual(pending[MENU_TOKEN_KEY], menu_token(pending["candidates"]))
        self.assertNotEqual(
            menu_token(pending["candidates"]), menu_token(pending["candidates"][1:])
        )

    @with_fixed_refusals
    def test_a_choice_made_on_another_menu_for_the_same_pause_is_refused(self):
        """Review of #215: a ruling rebuilds the menu on the same figure and
        turn, so the figure and turn alone no longer name it."""
        battle, awaited_id, turn = self.awaiting()
        option = self.generic_option(battle)
        name = battle.combatants.get(pk=awaited_id).display_name
        with self.assertRaisesMessage(ValueError, f"services.stale_menu {name}"):
            record_player_action(
                battle.pk,
                self.dm,
                combatant_id=awaited_id,
                turn=turn,
                letter=option["letter"],
                target_id=option.get("target_id"),
                spell_key=option.get("spell_key") or "",
                menu="0" * 16,
            )
        battle.refresh_from_db()
        self.assertEqual(battle.turn_inputs_json, {})
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)

    def test_a_choice_made_on_the_menu_offered_is_recorded(self):
        battle, awaited_id, turn = self.awaiting()
        option = self.generic_option(battle)
        battle, _events = record_player_action(
            battle.pk,
            self.dm,
            combatant_id=awaited_id,
            turn=turn,
            letter=option["letter"],
            target_id=option.get("target_id"),
            spell_key=option.get("spell_key") or "",
            menu=battle.pending_input_json[MENU_TOKEN_KEY],
        )
        self.assertNotEqual(
            (battle.status, battle.pending_input_json.get("combatant_id")),
            (Battle.STATUS_AWAITING, awaited_id),
        )
