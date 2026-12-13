"""A pause keeps the moment it asks about: the board and the turn so far (#330).

A turn that reaches a seated figure with no recorded choice rolls back, and
``state_json`` stays the turn's start. The figure's menu, though, is built
from the board as it stands when the figure is asked, after the figures
that act before it this turn have moved. Production battle 22 showed the
gap: the AI's figure ran seven hexes to stand beside the seated one, the
page drew it where it started, and the log said nothing, so a menu with no
Move looked wrong.

The pause now keeps that moment in ``pending_input_json``: the board as it
stood (``PAUSED_BOARD_KEY``) and the events the turn produced before the
pause (``EVENTS_SO_FAR_KEY``). Both rules profiles take them through the one
path (``BattleProfile.run_turn``), and a pause asked again after a control
change carries its own run's board, not the one before.

Each fixture is a two-figure battle whose seed puts the AI's figure first in
the turn's order, so it moves before the seated figure is asked (seed 1
under both profiles; the lower-numbered row is the seated one).
"""

from battle import control, profiles
from battle.models import Battle, BattleEvent
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.services import (
    EVENTS_SO_FAR_KEY,
    MENU_TOKEN_KEY,
    PAUSED_BOARD_KEY,
    advance_turn,
    create_battle,
    menu_token,
    record_player_action,
    set_combatant_control_mode,
)
from common.test_helpers import BaseTestCase

#: A seed under which, in a two-figure battle of either profile, the
#: higher-numbered row acts first and moves toward the other.
AI_MOVES_FIRST_SEED = 1

#: The fields of an event a pause's preview and the committed log share: all
#: but the row's number, which a preview does not carry.
EVENT_FIELDS = ("turn", "phase", "event_type", "actor", "payload", "message")


def standing(battle: Battle, board: dict) -> dict[int, tuple[int, int]]:
    """Where each figure stands on ``board``, as the page's view draws it."""
    profile = profiles.for_battle(battle)
    view = profile.view(profile.load(board))
    return {
        figure["combatant_id"]: (figure["q"], figure["r"])
        for figure in view["combatants"]
    }


def next_number(battle: Battle, board: dict) -> int:
    """The next event number ``board`` names, as the page's view reads it."""
    profile = profiles.for_battle(battle)
    return profile.view(profile.load(board))["next_sequence"]


def shared(events: list[dict]) -> list[dict]:
    """Each event's :data:`EVENT_FIELDS`, in order."""
    return [{field: event[field] for field in EVENT_FIELDS} for event in events]


class BoardAtThePauseCases:
    """The cases, run under each rules profile by the classes below."""

    rules_profile = ""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(
            self.dm,
            name="At the pause",
            count=2,
            seed=AI_MOVES_FIRST_SEED,
            rules_profile=self.rules_profile,
        )
        self.seated, self.ai_figure = (
            row.pk for row in self.battle.combatants.order_by("pk")
        )
        set_combatant_control_mode(self.battle.pk, self.seated, control.MANUAL)
        self.started = standing(self.battle, self.battle.state_json)
        # The rows saved before the turn: the control change's line.
        self.saved_before = self.battle.events.count()
        self.battle, _events = advance_turn(self.battle.pk)
        self.pending = self.battle.pending_input_json

    def assert_preview_opens(self, saved: list[dict], preview: list[dict]) -> None:
        """How ``preview`` opens the turn's ``saved`` events, per profile."""
        raise NotImplementedError

    def ai_name(self) -> str:
        return self.battle.combatants.get(pk=self.ai_figure).display_name

    def test_the_pause_awaits_the_seated_figure_after_the_ai_moved(self):
        """The fixture's premise, so the cases below test what they say."""
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(self.pending["combatant_id"], self.seated)

    def test_the_board_shows_the_ai_figure_where_it_stands_at_the_pause(self):
        paused = standing(self.battle, self.pending[PAUSED_BOARD_KEY])

        self.assertNotEqual(paused[self.ai_figure], self.started[self.ai_figure])
        self.assertEqual(paused[self.seated], self.started[self.seated])

    def test_the_stored_state_stays_the_turns_start(self):
        """The resumed turn replays from ``state_json``; the board beside
        it is the pause's alone."""
        self.assertEqual(self.battle.turn_number, 0)
        self.assertEqual(standing(self.battle, self.battle.state_json), self.started)

    def test_the_board_names_the_next_number_the_log_will_take(self):
        """The paused turn counted events it never saved; the stored board
        does not, so a page reading it polls from the log's real end."""
        self.assertEqual(
            next_number(self.battle, self.pending[PAUSED_BOARD_KEY]),
            next_number(self.battle, self.battle.state_json),
        )

    def test_a_line_filed_while_the_battle_waits_moves_the_boards_number_on(self):
        """A control change that changes nobody's mode files only its line,
        and leaves the pause standing; the board's number follows the line."""
        battle, _combatant, _event = set_combatant_control_mode(
            self.battle.pk, self.seated, control.MANUAL
        )

        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.events.count(), self.saved_before + 1)
        self.assertEqual(
            next_number(battle, battle.pending_input_json[PAUSED_BOARD_KEY]),
            next_number(battle, battle.state_json),
        )

    def test_the_events_so_far_hold_the_ai_figures_decision_and_its_move(self):
        so_far = self.pending[EVENTS_SO_FAR_KEY]
        decisions = [
            event for event in so_far if event["event_type"] == BattleEvent.DECISION
        ]
        self.assertEqual([event["actor"] for event in decisions], [self.ai_name()])
        # Something after the decision says what the figure did: Tarmar's
        # movement line, or the classic runner's line for the move.
        self.assertTrue(
            [
                event
                for event in so_far
                if event["event_type"] != BattleEvent.DECISION
                and self.ai_name() in event["message"]
            ]
        )
        # Nothing of the turn was saved: the events are a preview only.
        self.assertEqual(self.battle.events.count(), self.saved_before)

    def test_the_events_so_far_carry_no_row_numbers(self):
        """A preview's number could name another row: a line filed while
        the battle waits takes the number the turn's events would have."""
        for event in self.pending[EVENTS_SO_FAR_KEY]:
            self.assertNotIn(BattleEvent.SEQUENCE, event)

    def test_the_events_so_far_open_the_log_the_resumed_turn_saves(self):
        """The preview says nothing the committed log will not say, in the
        same form; how it opens that log is each profile's."""
        so_far = self.pending[EVENTS_SO_FAR_KEY]
        top = self.pending["candidates"][0]
        battle, _events = record_player_action(
            self.battle.pk,
            self.dm,
            combatant_id=self.seated,
            turn=self.pending["turn"],
            letter=top["letter"],
            target_id=top.get("target_id"),
            spell_key=top.get("spell_key") or "",
        )
        self.assertEqual(battle.turn_number, 1)
        saved = list(
            battle.events.order_by("sequence")[self.saved_before :].values(
                *EVENT_FIELDS
            )
        )
        self.assert_preview_opens(saved, so_far)

    def test_the_menu_token_names_the_menu_alone(self):
        """The board and events beside the menu do not change what its
        token names (#215)."""
        self.assertEqual(
            self.pending[MENU_TOKEN_KEY], menu_token(self.pending["candidates"])
        )

    def test_a_pause_asked_again_after_a_control_change_carries_its_own_board(self):
        """Handing the AI's figure to a person stops the turn at it, before
        it moves: the board and the events are that run's, not the last."""
        started = standing(self.battle, self.battle.state_json)

        battle, _combatant, _event = set_combatant_control_mode(
            self.battle.pk, self.ai_figure, control.MANUAL
        )

        pending = battle.pending_input_json
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(pending["combatant_id"], self.ai_figure)
        self.assertEqual(standing(battle, pending[PAUSED_BOARD_KEY]), started)
        self.assertFalse(
            [
                event
                for event in pending[EVENTS_SO_FAR_KEY]
                if event["event_type"] == BattleEvent.DECISION
            ]
        )

    def test_handing_the_seat_to_the_ai_clears_the_pause_and_its_board(self):
        battle, _combatant, _event = set_combatant_control_mode(
            self.battle.pk, self.seated, control.AUTOMATIC
        )
        self.assertEqual(battle.status, Battle.STATUS_PAUSED)
        self.assertEqual(battle.pending_input_json, {})


class TarmarBoardAtThePauseTest(BoardAtThePauseCases, BaseTestCase):
    rules_profile = TARMAR_PROFILE

    def assert_preview_opens(self, saved: list[dict], preview: list[dict]) -> None:
        """The Tarmar engine saves its events in the order it makes them,
        so the preview is the turn's log up to the pause."""
        self.assertEqual(shared(saved[: len(preview)]), shared(preview))


class ClassicBoardAtThePauseTest(BoardAtThePauseCases, BaseTestCase):
    rules_profile = CLASSIC_PROFILE

    def assert_preview_opens(self, saved: list[dict], preview: list[dict]) -> None:
        """A classic turn saves its decisions, then the runner's lines, so
        each kind of the preview opens the same kind of the turn's log."""

        def decisions(events: list[dict]) -> list[dict]:
            return [
                event for event in events if event["event_type"] == BattleEvent.DECISION
            ]

        def lines(events: list[dict]) -> list[dict]:
            return [
                event for event in events if event["event_type"] != BattleEvent.DECISION
            ]

        for kind in (decisions, lines):
            self.assertTrue(kind(preview), kind.__name__)
            self.assertEqual(
                shared(kind(saved)[: len(kind(preview))]), shared(kind(preview))
            )
