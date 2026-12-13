"""The battle page shows the moment the awaited player decides in (#330).

Slice 1 kept that moment beside the pause: the board as it stood when the
turn stopped for the player, and the events the turn produced before it.
These tests read it off the page and its endpoints, as a viewer gets it:

* the arena and roster are drawn from the paused board, on the first
  render, in every battle payload (a poll here) and in the rename answer,
  while the log's numbering stays the saved one;
* the cast stage reads the same board, so its pool is the one the menu was
  built on;
* the log shows the turn so far under its own heading, as saved lines read,
  with no event ids;
* a pause stored before the board was kept falls back to the saved state;
* once the choice commits the turn so far is gone and the saved turn is
  there;
* on a first pause with no saved line, the no-turns notice is hidden.
"""

import json
import re

from django.urls import reverse

from battle import control, profiles
from battle.log_lines import turn_so_far
from battle.models import Battle, BattleEvent
from battle.services import (
    EVENTS_SO_FAR_KEY,
    MENU_TOKEN_KEY,
    PAUSED_BOARD_KEY,
    advance_turn,
    claim_seat,
    create_battle,
    record_player_action,
    set_combatant_control_mode,
    set_seat_ready,
    start_battle,
)
from battle.tests.test_board_at_the_pause import AI_MOVES_FIRST_SEED, standing
from battle.tests.test_cast_flow import awaiting_wizard_battle
from battle.views import TURN_SO_FAR_KEY
from battle.wording import words
from common.test_helpers import BaseTestCase

#: The turn so far's section, as battle/_turn_so_far.html renders it.
TURN_SO_FAR_SECTION = re.compile(
    r'<section id="battle-turn-so-far".*?</section>', re.DOTALL
)
#: The no-turns notice, as battle/_log_empty.html renders it.
LOG_EMPTY_NOTICE = re.compile(r'<p id="battle-log-empty".*?</p>', re.DOTALL)
#: A log line's anchor, which only a saved row carries.
EVENT_ANCHOR = 'id="event-'


def view_positions(view: dict) -> dict[int, tuple[int, int]]:
    """Where each figure stands in a view model the page draws."""
    return {
        figure["combatant_id"]: (figure["q"], figure["r"])
        for figure in view["combatants"]
    }


def view_names(view: dict) -> dict[int, str]:
    """The name each figure carries in a view model the page draws."""
    return {figure["combatant_id"]: figure["name"] for figure in view["combatants"]}


class TurnSoFarPageTest(BaseTestCase):
    """A Tarmar battle whose AI figure moves before the seated one is asked."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(
            self.dm, name="At the pause", count=2, seed=AI_MOVES_FIRST_SEED
        )
        self.seated, self.ai_figure = (
            row.pk for row in self.battle.combatants.order_by("pk")
        )
        set_combatant_control_mode(self.battle.pk, self.seated, control.MANUAL)
        self.started = standing(self.battle, self.battle.state_json)
        self.battle, _events = advance_turn(self.battle.pk)
        self.paused = standing(
            self.battle, self.battle.pending_input_json[PAUSED_BOARD_KEY]
        )
        self.login_as(self.dm)

    def poll(self) -> dict:
        response = self.client.get(reverse("battle:state", args=[self.battle.pk]))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def page(self):
        response = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertEqual(response.status_code, 200)
        return response

    def saved_next_sequence(self, battle: Battle) -> int:
        """The number the log's next saved line takes, read off the rows."""
        return battle.events.order_by(f"-{BattleEvent.SEQUENCE}").first().sequence + 1

    def heading(self) -> str:
        return words().battle_log.so_far_heading.format(
            turn=self.battle.pending_input_json["turn"]
        )

    def ai_name(self) -> str:
        return self.battle.combatants.get(pk=self.ai_figure).display_name

    def choose(self) -> None:
        pending = self.battle.pending_input_json
        top = pending["candidates"][0]
        self.battle, _events = record_player_action(
            self.battle.pk,
            self.dm,
            combatant_id=self.seated,
            turn=pending["turn"],
            letter=top["letter"],
            target_id=top.get("target_id"),
            spell_key=top.get("spell_key") or "",
        )

    def test_the_fixture_moved_the_ai_figure_before_the_pause(self):
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertNotEqual(self.paused[self.ai_figure], self.started[self.ai_figure])

    def test_a_poll_draws_the_figures_where_they_stand_at_the_pause(self):
        view = self.poll()["view"]
        self.assertEqual(view_positions(view), self.paused)

    def test_the_first_render_draws_the_figures_where_they_stand_at_the_pause(self):
        self.assertEqual(view_positions(self.page().context["view_json"]), self.paused)

    def test_the_rename_answer_draws_the_paused_board(self):
        """The figure that moved before the pause is renamed where it stands
        now: the rename reaches the stored board the page draws, and the
        answer, a later poll and the first render all show it."""
        response = self.client.post(
            reverse("battle:rename", args=[self.battle.pk]),
            json.dumps({"combatant_id": self.ai_figure, "name": "Renamed"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        for view in (
            response.json()["view"],
            self.poll()["view"],
            self.page().context["view_json"],
        ):
            self.assertEqual(view_positions(view), self.paused)
            self.assertEqual(view_names(view)[self.ai_figure], "Renamed")

    def test_the_drawn_board_numbers_the_log_from_its_saved_end(self):
        """The view's next number is the saved log's, so a poll's ``after``
        mark reads past no row (the stored board's counter, slice 1)."""
        view = self.poll()["view"]
        self.assertEqual(view["next_sequence"], self.saved_next_sequence(self.battle))
        self.assertEqual(
            self.page().context["view_json"]["next_sequence"],
            self.saved_next_sequence(self.battle),
        )

    def test_a_poll_carries_the_turn_so_far_without_event_ids(self):
        html = self.poll()[TURN_SO_FAR_KEY]
        self.assertIn(self.heading(), html)
        self.assertIn(words().battle_log.so_far_note, html)
        self.assertIn(self.ai_name(), html)
        self.assertNotIn(EVENT_ANCHOR, html)
        self.assertEqual(
            html.count('class="battle-event'),
            len(self.battle_turn_so_far()),
        )

    def battle_turn_so_far(self) -> list[BattleEvent]:
        return turn_so_far(Battle.objects.get(pk=self.battle.pk))

    def test_the_turn_so_far_reads_as_the_saved_log_reads(self):
        """The earlier figure's declared choice reads as a line of play, and
        its working sits behind the scoring switch, as a saved decision's."""
        decisions = [
            event
            for event in self.battle_turn_so_far()
            if event.event_type == BattleEvent.DECISION
        ]
        self.assertEqual([event.actor for event in decisions], [self.ai_name()])
        html = self.poll()[TURN_SO_FAR_KEY]
        self.assertIn(f'<span class="event-play">{decisions[0].play_line}', html)
        self.assertIn('<details class="event-working">', html)
        self.assertIn("event-roll", html)

    def test_the_page_renders_the_turn_so_far_at_the_foot_of_the_log(self):
        content = self.page().content.decode()
        section = TURN_SO_FAR_SECTION.search(content)
        self.assertIsNotNone(section)
        assert section is not None
        self.assertIn(self.heading(), section.group())
        self.assertNotIn(EVENT_ANCHOR, section.group())

    def test_a_pause_stored_before_the_board_was_kept_draws_the_saved_state(self):
        pending = dict(self.battle.pending_input_json)
        pending.pop(PAUSED_BOARD_KEY)
        pending.pop(EVENTS_SO_FAR_KEY)
        Battle.objects.filter(pk=self.battle.pk).update(pending_input_json=pending)

        payload = self.poll()
        self.assertEqual(view_positions(payload["view"]), self.started)
        self.assertEqual(payload[TURN_SO_FAR_KEY], "")
        self.assertIsNone(TURN_SO_FAR_SECTION.search(self.page().content.decode()))

    def test_after_the_choice_the_saved_turn_replaces_the_turn_so_far(self):
        self.choose()
        self.assertEqual(self.battle.turn_number, 1)

        payload = self.poll()
        self.assertEqual(payload[TURN_SO_FAR_KEY], "")
        content = self.page().content.decode()
        self.assertIsNone(TURN_SO_FAR_SECTION.search(content))
        self.assertIn('<section class="turn-group" data-turn="1">', content)

    def test_the_act_answer_brings_the_saved_turn_and_no_turn_so_far(self):
        pending = self.battle.pending_input_json
        top = pending["candidates"][0]
        response = self.client.post(
            reverse("battle:act", args=[self.battle.pk]),
            json.dumps(
                {
                    "combatant_id": self.seated,
                    "turn": pending["turn"],
                    MENU_TOKEN_KEY: pending[MENU_TOKEN_KEY],
                    "letter": top["letter"],
                    "target_id": top.get("target_id"),
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload[TURN_SO_FAR_KEY], "")
        self.assertEqual([turn["turn"] for turn in payload["turns_html"]], [1])


class SeatedBeforeTheLogTest(BaseTestCase):
    """A seat claimed in the lobby writes no line, so the battle's first
    pause has no saved turn above the turn so far: the no-turns notice is
    there, and must not claim nothing has happened above lines that say
    what has."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        player = self.create_player()
        battle = create_battle(
            self.dm,
            name="Seated in the lobby",
            count=2,
            seed=AI_MOVES_FIRST_SEED,
            player_seats=1,
        )
        seat = battle.combatants.get(is_open_seat=True)
        claim_seat(battle.pk, seat.pk, player, archetype="archer")
        set_seat_ready(battle.pk, seat.pk, player, ready=True)
        if Battle.objects.get(pk=battle.pk).status == Battle.STATUS_LOBBY:
            start_battle(battle.pk)
        self.battle, _events = advance_turn(battle.pk)
        self.login_as(self.dm)

    def notice(self, html: str) -> str:
        found = LOG_EMPTY_NOTICE.search(html)
        if found is None:
            self.fail("the log renders no no-turns notice")
        return found.group(0)

    def test_the_fixture_pauses_with_lines_so_far_and_none_saved(self):
        self.assertEqual(self.battle.status, Battle.STATUS_AWAITING)
        self.assertFalse(self.battle.events.exists())
        self.assertTrue(turn_so_far(self.battle))

    def test_the_page_renders_the_notice_hidden_above_the_turn_so_far(self):
        html = self.client.get(
            reverse("battle:detail", args=[self.battle.pk])
        ).content.decode()
        self.assertIsNotNone(TURN_SO_FAR_SECTION.search(html))
        self.assertIn(" hidden>", self.notice(html))

    def test_without_a_turn_so_far_the_notice_shows(self):
        pending = dict(self.battle.pending_input_json)
        pending.pop(EVENTS_SO_FAR_KEY)
        Battle.objects.filter(pk=self.battle.pk).update(pending_input_json=pending)
        html = self.client.get(
            reverse("battle:detail", args=[self.battle.pk])
        ).content.decode()
        self.assertIsNone(TURN_SO_FAR_SECTION.search(html))
        self.assertNotIn("hidden", self.notice(html))


class CastStageAtThePauseTest(BaseTestCase):
    """The cast stage's pool is the paused board's, the one the menu read."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player()
        self.battle, self.seat = awaiting_wizard_battle(self.create_dm(), self.player)
        self.login_as(self.player)

    def board_mana(self, board: dict) -> int:
        profile = profiles.for_battle(self.battle)
        return profile.load(board).by_id(self.seat.pk).mana

    def stage_pool(self) -> int:
        response = self.client.get(reverse("battle:state", args=[self.battle.pk]))
        self.assertEqual(response.status_code, 200)
        magic = response.json()["pending"]["magic"]
        self.assertIsNotNone(magic)
        return magic["pool"]

    def test_the_stage_reads_the_pool_off_the_paused_board(self):
        # Mana the turn spent before the pause (a renewed spell, phase 2)
        # is on the board and not on the saved state.
        pending = dict(self.battle.pending_input_json)
        board = pending[PAUSED_BOARD_KEY]
        spent = self.board_mana(board) - 1
        for combatant in board["combatants"]:
            if combatant["combatant_id"] == self.seat.pk:
                combatant["mana"] = spent
        Battle.objects.filter(pk=self.battle.pk).update(pending_input_json=pending)

        self.assertNotEqual(self.board_mana(self.battle.state_json), spent)
        self.assertEqual(self.stage_pool(), spent)
