"""Undo at the start of a turn (tarmar-studio #592): it asks, naming the turn it
goes back into, and the table then stands as that turn left it, so that the next
press takes back the last thing done in it."""

import json
import re
from http import HTTPStatus
from typing import Any

from django.core import serializers
from django.utils.html import escape

from expeditions import combat, undo
from expeditions.log_entries import heading_of
from expeditions.models import (
    KIND_ACTION,
    KIND_COMBAT_ENDED,
    KIND_FIGHT_CLOSED,
    KIND_INITIATIVE_SET,
    KIND_TURN,
    KIND_UNDONE,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.payload_keys import PAYLOAD_UNDONE
from expeditions.seating import DEFENDING, DODGING, PRONE
from expeditions.services import (
    ExpeditionRefusal,
    MovedOn,
    lines_of_this_turn,
    remove_member,
)
from expeditions.wording import words
from parties.models import PartyMembership

from .helpers import keeping_nothing, pair, press_undo
from .test_turn_end import TurnEndTestCase


class UndoTurnTestCase(TurnEndTestCase):
    def undo(self) -> ExpeditionEvent:
        return press_undo(self.expedition.pk, self.game_master)

    def offer(self) -> undo.Offer:
        self.expedition.refresh_from_db()
        return undo.offer(self.expedition)

    def offered_kind(self) -> str:
        event = self.offer().event
        assert event is not None
        return event.kind

    def assert_undoes(self, line: ExpeditionEvent) -> ExpeditionEvent:
        undone = self.undo()
        self.assertEqual(undone.payload[PAYLOAD_UNDONE], line.sequence)
        return undone

    def the_table(self) -> str:
        """The turn, its order and every row of the combat table, whole."""
        self.expedition.refresh_from_db()
        rows = [
            *Seat.objects.order_by("pk"),
            *Pairing.objects.order_by("pk"),
            *Workbench.objects.order_by("pk"),
        ]
        return json.dumps(
            [
                self.expedition.turn,
                self.expedition.initiative,
                serializers.serialize("python", rows),
            ],
            default=str,
            sort_keys=True,
        )

    def the_last_blow(self) -> str:
        """What the page says over the workbench of the turn's last blow."""
        content = self.page()
        shown = re.search(
            r"<[^>]*expedition-workbench-last-blow.*?</div>", content, re.S
        )
        return shown.group(0) if shown else ""

    def end_turn(self) -> ExpeditionEvent:
        return combat.end_turn(
            self.expedition.pk, self.game_master, self.turn(), self.standing().mark
        )


class TheTurnBeforeTest(UndoTurnTestCase):
    def test_it_stands_as_it_was_left_and_its_last_blow_goes_next(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        self.strike(self.mira_ref, self.wolf_ref)
        self.takes(self.kael_ref, DODGING)
        Seat.objects.filter(member=self.kael).update(ground_weapons=[{"name": "bow"}])
        Workbench.objects.create(
            expedition=self.expedition,
            game_master=self.player,
            actor=self.mira_ref,
            target=self.wolf_ref,
            modifier=2,
        )
        last = self.strike(self.wolf_ref, self.mira_ref)
        table, marks, blow = self.the_table(), self.marks(), self.the_last_blow()
        self.assertTrue(blow)

        begun = combat.next_turn(self.expedition.pk, self.game_master, self.turn())
        self.assertNotEqual(self.the_table(), table)
        self.assertEqual(self.offer().event, begun)

        undone = self.undo()
        self.assertEqual(undone.payload[PAYLOAD_UNDONE], begun.sequence)
        self.assertEqual(undone.lines, [])
        self.assertEqual(self.the_table(), table)
        self.assertEqual(self.marks(), marks)
        self.assertEqual(self.the_last_blow(), blow)
        self.assertFalse(self.standing().to_act)
        self.assert_undoes(last)

    def test_what_was_done_in_the_turn_goes_first_and_leaves_no_trace(self) -> None:
        """Its lines are of no turn once it is taken back: the blow struck in
        it is not the last blow, and its rolls taken back do not keep the turn
        returned to from rolling for one who joins."""
        self.everybody_acts()
        table, marks, blow = self.the_table(), self.marks(), self.the_last_blow()
        begun = combat.next_turn(self.expedition.pk, self.game_master, self.turn())
        self.roll_initiative_as_shown()
        self.strike(self.kael_ref, self.mira_ref)
        self.takes(self.mira_ref, DEFENDING)
        for _line in range(3):
            self.assertNotEqual(self.offered_kind(), KIND_TURN)
            self.undo()
        self.assert_undoes(begun)
        self.assertEqual(self.the_table(), table)
        self.assertEqual(self.marks(), marks)
        self.assertEqual(self.the_last_blow(), blow)
        self.assertFalse(
            lines_of_this_turn(self.expedition)
            .filter(sequence__gte=begun.sequence)
            .exclude(kind=KIND_UNDONE)
            .exists()
        )
        # What is done now is of the turn returned to.
        self.undo()
        again = self.strike(self.wolf_ref, self.kael_ref)
        self.assertIn(again, lines_of_this_turn(self.expedition))
        self.assertTrue(self.the_last_blow())
        self.assertEqual(self.marks(), marks)

    def test_several_turns_go_back_one_at_a_time_and_on_again(self) -> None:
        tables, turns, blows = [], [], []
        for _turn in range(3):
            blows.append(self.strike(self.kael_ref, self.wolf_ref))
            tables.append(self.the_table())
            turns.append(self.end_turn())
            self.roll_initiative_as_shown()
        for table, turn, blow in zip(
            reversed(tables), reversed(turns), reversed(blows), strict=True
        ):
            self.undo_the_turn_s_initiative()
            self.assert_undoes(turn)
            self.assertEqual(self.the_table(), table)
            self.assert_undoes(blow)
        self.assertEqual(self.turn(), 0)
        self.assertEqual(self.offered_kind(), KIND_INITIATIVE_SET)
        self.end_turn()
        self.assertEqual(self.turn(), 1)
        self.assertEqual({row.total for row in self.read().order}, {None})

    def test_a_stance_of_the_turn_before_can_be_taken_back_again(self) -> None:
        self.takes(self.kael_ref, DEFENDING)
        stance = self.expedition.events.last()
        assert stance is not None
        begun = self.end_turn()
        self.assertEqual(Seat.objects.filter(member=self.kael).count(), 1)
        self.assert_undoes(begun)
        self.assertEqual(
            Seat.objects.get(member=self.kael).table_state, {DEFENDING: True}
        )
        self.assert_undoes(stance)

    def test_combat_ended_in_the_turn_and_then_the_turn(self) -> None:
        self.everybody_acts()
        table = self.the_table()
        begun = combat.next_turn(self.expedition.pk, self.game_master, self.turn())
        ended = combat.end_combat(self.expedition.pk, self.game_master)
        assert ended is not None
        self.assertEqual(ended.kind, KIND_COMBAT_ENDED)
        self.assert_undoes(ended)
        self.assertEqual(self.turn(), 1)
        self.assert_undoes(begun)
        self.assertEqual(self.the_table(), table)

    def test_a_place_kept_in_that_turn_is_put_back_with_its_member(self) -> None:
        """What belongs to a turn belongs to it again."""
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        table = self.the_table()
        removed = remove_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assert_undoes(self.end_turn())
        self.assertEqual(self.assert_undoes(removed).lines, [])
        self.assertEqual(self.the_table(), table)


class WhatWasSetUpSinceTest(UndoTurnTestCase):
    def test_attacks_choices_and_seats_since_are_let_go_and_said(self) -> None:
        said = words().log
        self.strike(self.kael_ref, self.wolf_ref)
        self.choose(actor=self.wolf_ref, target=self.kael_ref)
        table = self.the_table()
        begun = self.end_turn()
        Pairing.objects.update(range_hexes=9)
        pair(self.expedition.pk, self.wolf_ref, self.mira_ref)
        self.choose(actor=self.mira_ref, target=self.wolf_ref)
        self.assertEqual(
            self.assert_undoes(begun).lines,
            [said.undo_attacks_let_go, said.undo_choices_let_go],
        )
        self.assertEqual(self.the_table(), table)

    def test_one_who_went_down_since_is_down_still(self) -> None:
        """Undo never raises anyone: only what the turn changed is put back."""
        self.takes(self.wolf_ref, DODGING)
        begun = self.end_turn()
        self.takes(self.wolf_ref, PRONE)
        self.assert_undoes(begun)
        state = Seat.objects.get(figure=self.wolf).table_state
        self.assertTrue(state[PRONE])
        self.assertTrue(state[DODGING])

    def test_the_place_of_one_who_left_since_is_not_made_again(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        begun = self.end_turn()
        seat = Seat.objects.get(member=self.kael)
        PartyMembership.objects.filter(character=self.kael).delete()
        self.takes(self.wolf_ref, PRONE)
        closed = self.expedition.events.filter(kind=KIND_FIGHT_CLOSED).last()
        self.assertFalse(Seat.objects.filter(pk=seat.pk).exists())
        if closed is not None:
            self.assert_undoes(closed)
        self.assert_undoes(begun)
        self.assertEqual(self.turn(), 0)


class WaitsTest(UndoTurnTestCase):
    def assert_waits(self, line: ExpeditionEvent, said: str) -> None:
        table = self.the_table()
        offered = self.offer()
        self.assertEqual((offered.event, offered.why_not), (line, said))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo()
        self.assertNotIsInstance(refused.exception, undo.SetAside)
        self.assertEqual(str(refused.exception), said)
        self.assertEqual(self.the_table(), table)
        self.assertEqual(self.offer().event, line)

    def test_for_dice_held_at_the_table(self) -> None:
        begun = self.end_turn()
        held = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        held.stated, held.held_faces = [7], [[7]]
        held.save()
        self.assert_waits(
            begun,
            words().refusals.undo_table_dice_held.format(
                attacker=self.wolf_name, target="Kael"
            ),
        )
        Pairing.objects.update(stated=[], held_faces=[])
        self.assert_undoes(begun)

    def test_for_a_blow_since_that_undo_passes_over(self) -> None:
        begun = self.end_turn()
        blow = self.strike(self.kael_ref, self.wolf_ref)
        self.assertEqual(blow.kind, KIND_ACTION)
        blows = ExpeditionEvent.objects.filter(pk=blow.pk)
        blows.update(undoable=False)
        self.assert_waits(
            begun, words().refusals.undo_line_in_the_way.format(line=heading_of(blow))
        )
        blows.update(undoable=True)
        self.assert_undoes(blow)
        self.assert_undoes(begun)


class ItAsksTest(UndoTurnTestCase):
    def press(self, **sent: object) -> Any:
        return self.post_json(self.url("undo"), sent)

    def test_the_question_says_which_turn_and_what_comes_back(self) -> None:
        begun = self.end_turn()
        question = words().log.undo_turn_confirm.format(turn=1, into=0)
        offered = self.offer()
        self.assertEqual((offered.question, offered.into), (question, 0))
        page = self.page()
        self.assertIn(escape(question), page)
        self.assertIn('<input type="hidden" name="into" value="0">', page)
        self.assertEqual(
            self.press(sequence=begun.sequence, into=0).status_code, HTTPStatus.OK
        )
        self.assertEqual(self.turn(), 0)
        self.assertNotIn('name="into"', self.page())

    def test_a_page_that_did_not_ask_takes_back_no_turn(self) -> None:
        """One drawn before Undo reached turns sends the line and no more."""
        begun = self.end_turn()
        table = self.the_table()
        for sent in ({}, {"into": 1}, {"into": ""}, {"into": None}, {"into": "x"}):
            with self.subTest(sent=sent):
                answer = self.press(sequence=begun.sequence, **sent)
                self.assertEqual(answer.status_code, HTTPStatus.CONFLICT)
                self.assertIn(
                    words().refusals.undo_turn_not_asked.format(turn=0),
                    answer.json()["error"],
                )
                # Drawn again with the question, and the turn it names.
                self.assertIn(
                    'name="into" value="0"', json.dumps(answer.json()).replace("\\", "")
                )
                self.assertEqual(self.the_table(), table)

    def test_a_page_from_before_the_turn_began_is_told_the_log_moved_on(self) -> None:
        blow = self.strike(self.kael_ref, self.wolf_ref)
        self.end_turn()
        with self.assertRaises(MovedOn):
            undo.undo(self.expedition.pk, self.game_master, blow.sequence)
        self.assertEqual(self.turn(), 1)


class AnOldTurnTest(UndoTurnTestCase):
    def test_it_is_passed_over_in_silence_as_it_always_was(self) -> None:
        blow = self.strike(self.kael_ref, self.wolf_ref)
        begun = keeping_nothing(self.end_turn())
        self.assertFalse(begun.is_final)
        offered = self.offer()
        self.assertEqual((offered.event, offered.question), (blow, ""))
        self.assertEqual((offered.last_stands, offered.into), ("", None))

    def test_turns_taken_back_since_do_not_count_against_a_line(self) -> None:
        """A blow's stance is put back though a turn began and was undone."""
        self.takes(self.wolf_ref, DODGING)
        blow = self.strike(self.kael_ref, self.wolf_ref)
        self.assert_undoes(self.end_turn())
        self.assertFalse(undo._turns_begun_since(self.expedition, blow).exists())
