"""Undo of combat ended and of a fight closed, and the reopening of an
expedition ended (tarmar-studio #592): the fight goes on where it was left, and
the blows struck in it can be taken back again."""

from typing import Any
from unittest import mock

from django.db import transaction

from characters import services as character_services
from characters.models import Character
from expeditions import combat, services, undo
from expeditions.models import (
    KIND_COMBAT_ENDED,
    KIND_ENDED,
    KIND_FIGHT_CLOSED,
    KIND_LEFT_TABLE,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.payload_keys import KEPT
from expeditions.seating import DEFENDING, PRONE, SEAT_ID, member_ref
from expeditions.services import PAYLOAD_REOPENED, ExpeditionRefusal
from expeditions.wording import words
from parties.models import seat_character

from .helpers import (
    ON_THE_SHEET,
    begin_next_turn,
    keeping_nothing,
    pair,
    set_stance,
    stopped_by_the_dead,
)
from .test_close_and_undo import A_BLOW, A_MISS
from .test_kept import as_they_stand
from .test_undo_roster import RosterUndoTestCase

#: What a seat may hold that no page shows of a table that is gone.
A_BLADE = "a blade dropped here"


class EndedTestCase(RosterUndoTestCase):
    def end_combat(self) -> ExpeditionEvent:
        line = combat.end_combat(self.expedition.pk, self.game_master)
        assert line is not None
        self.assertFalse(Seat.objects.exists() or Workbench.objects.exists())
        return line

    def the_table(self) -> tuple[Any, ...]:
        """Every row of the combat table."""
        return (
            *Seat.objects.order_by("pk"),
            *Pairing.objects.order_by("pk"),
            *Workbench.objects.order_by("pk"),
        )

    def leaves(self, character: Character) -> None:
        """Out of the party on its own page, which the dashboard never hears."""
        self.party.memberships.filter(character=character).delete()

    def goes_down(self, ref: str) -> ExpeditionEvent:
        """A change to the table."""
        line = set_stance(self.expedition.pk, self.game_master, ref, PRONE, True)
        assert line is not None
        return line

    def dice_held(self, pairing: Pairing) -> None:
        pairing.stated, pairing.held_faces = [7], [[7]]
        pairing.save()

    def started(self) -> Any:
        return Seat.objects.get(member=self.kael).started_pools

    def assert_waits_for(self, line: ExpeditionEvent, said: str) -> None:
        """Refused as the page says it will be, with nothing changed and the
        line still the one Undo would take back."""
        self.expedition.refresh_from_db()
        before = as_they_stand(self.the_table())
        offered = undo.offer(self.expedition)
        self.assertEqual((offered.event, offered.why_not), (line, said))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), said)
        self.assertEqual(undo.offer(self.expedition).event, line)
        self.assertEqual(as_they_stand(self.the_table()), before)


class CombatEndedTest(EndedTestCase):
    def test_the_whole_table_comes_back_and_the_blow_before_it_goes(self):
        begin_next_turn(self.expedition.pk, self.game_master, 0)
        rolled = self.roll_initiative_as_shown()
        blow = self.act(A_BLOW)
        set_stance(self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, True)
        stance = self.expedition.events.last()
        by_kael = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        self.dice_held(by_kael)
        Seat.objects.filter(member=self.kael).update(ground_weapons=[{"name": A_BLADE}])
        Workbench.objects.update_or_create(
            expedition=self.expedition,
            game_master=self.game_master,
            defaults={"actor": self.wolf_ref, "target": self.kael_ref},
        )
        rows = self.the_table()
        before = as_they_stand(rows)
        self.expedition.refresh_from_db()
        turn, order = self.expedition.turn, self.expedition.initiative
        self.assertEqual((turn, bool(order)), (1, True))

        line = self.end_combat()
        self.expedition.refresh_from_db()
        self.assertEqual((self.expedition.turn, self.expedition.initiative), (0, {}))
        self.assertEqual(len(self.fight_lines()), 1)

        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand(rows), before)
        self.assertEqual(as_they_stand(self.the_table()), before)
        self.expedition.refresh_from_db()
        self.assertEqual(
            (self.expedition.turn, self.expedition.initiative), (turn, order)
        )
        # The history keeps the close and says the fight is open again.
        self.assertEqual(len(self.fight_lines()), 2)
        self.assertEqual(
            self.fight_lines()[-1]["new"],
            words().log.fight_open_again.format(expedition=self.expedition.name),
        )

        # What was over with the turn can be undone again, each in its turn.
        Pairing.objects.filter(pk=by_kael.pk).update(stated=[], held_faces=[])
        for older in (stance, blow, rolled):
            self.assert_undoes(older)
        self.assertEqual(self.damage(), (0, 0))

    def test_ended_undone_and_ended_again_the_fight_is_one(self):
        self.act(A_BLOW)
        started = self.started()
        self.assert_undoes(self.end_combat())
        self.assertEqual(self.started(), started)
        self.act(A_BLOW)
        self.end_combat()
        closed, _open_again, closed_again = self.fight_lines()
        self.assertEqual(closed_again["old"], closed["old"])

    def test_what_was_set_up_since_and_not_used_gives_way(self):
        self.act(A_BLOW)
        before = as_they_stand(self.the_table())
        line = self.end_combat()
        Workbench.objects.create(
            expedition=self.expedition, game_master=self.game_master
        )
        # A workbench where nothing is chosen is nothing to lose.
        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand(self.the_table()), before)

    def test_a_blow_since_that_was_taken_back_is_not_in_the_way(self):
        self.act(A_BLOW)
        before = as_they_stand(self.the_table())
        line = self.end_combat()
        since = self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, self.kael_ref))
        self.assertIsNotNone(self.started())
        self.assert_undoes(since)
        self.assertEqual(undo.offer(self.expedition).why_not, "")
        self.assert_undoes(line)
        self.assertEqual(as_they_stand(self.the_table()), before)

    def test_what_was_chosen_since_is_let_go_and_said(self):
        said = words().log
        self.act(A_BLOW)
        before = as_they_stand(self.the_table())
        line = self.end_combat()
        pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        Workbench.objects.create(
            expedition=self.expedition,
            game_master=self.game_master,
            actor=self.kael_ref,
        )
        self.assertEqual(
            self.assert_undoes(line).lines,
            [said.undo_attacks_let_go, said.undo_choices_let_go],
        )
        self.assertEqual(as_they_stand(self.the_table()), before)

    def test_it_waits_for_what_a_new_place_at_the_table_holds(self):
        """What no line of the log accounts for: said before the press, and once
        it is out of the way the fight comes back."""
        self.act(A_BLOW)
        for held, let_go in (
            ({"table_state": {PRONE: True}}, {"table_state": {}}),
            ({"ground_weapons": [{"name": A_BLADE}]}, {"ground_weapons": []}),
            ({"started_pools": {}}, {"started_pools": None}),
        ):
            with self.subTest(held=held):
                table = as_they_stand(self.the_table())
                line = self.end_combat()
                pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
                seat = Seat.objects.filter(member=self.kael)
                seat.update(**held)
                self.assert_waits_for(
                    line,
                    words().refusals.undo_seat_in_the_way.format(name=self.kael.name),
                )
                seat.update(**let_go)
                self.assert_undoes(line)
                self.assertEqual(as_they_stand(self.the_table()), table)

    def test_what_was_done_since_goes_back_before_it(self):
        self.act(A_BLOW)
        table = as_they_stand(self.the_table())
        line = self.end_combat()
        pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        rolled = self.roll_initiative_as_shown()
        blow = self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, self.kael_ref))
        stance = set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, True
        )
        for since in (stance, blow, rolled, line):
            assert since is not None
            self.assert_undoes(since)
        self.assertEqual(as_they_stand(self.the_table()), table)

    def test_it_is_reached_again_once_the_turn_begun_since_is_taken_back(self):
        blow = self.act(A_BLOW)
        line = self.end_combat()
        turn = begin_next_turn(self.expedition.pk, self.game_master, 0)
        for older in (turn, line, blow):
            self.assert_undoes(older)

    def test_one_who_left_since_has_their_place_until_the_next_change(self):
        """So the blows struck at them can still be taken back."""
        blow = self.act(A_BLOW)
        line = self.end_combat()
        self.leaves(self.kael)
        self.assert_undoes(line)
        self.assertIsNotNone(self.started())
        self.assert_undoes(blow)
        self.assertEqual(self.damage(), (0, 0))
        self.goes_down(self.wolf_ref)
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())

    def test_the_fight_of_one_dead_or_deleted_since_stays_closed(self):
        for gone in ({"is_alive": False}, {"is_deleted": True}):
            with self.subTest(gone=gone):
                blow = self.act(A_BLOW)
                line = self.end_combat()
                history = self.history()
                Character.objects.filter(pk=self.kael.pk).update(**gone)
                self.assert_undoes(line)
                self.assertEqual(self.history(), history)
                self.assertIsNone(self.started())
                line.refresh_from_db()
                self.assertEqual(line.payload[PAYLOAD_REOPENED], [])
                # Undo stops at the blow at them until they are back.
                offered = undo.offer(self.expedition)
                self.assertEqual(offered.event, blow)
                self.assertNotEqual(offered.why_not, "")
                Character.objects.filter(pk=self.kael.pk).update(
                    is_alive=True, is_deleted=False
                )
                self.assert_undoes(blow)

    def test_every_record_it_writes_to_is_locked_first(self):
        """One hurt here who has left since is named by the line alone."""
        self.act(A_BLOW)
        self.end_combat()
        self.leaves(self.kael)
        with mock.patch.object(
            character_services,
            "lock_characters",
            wraps=character_services.lock_characters,
        ) as locked:
            self.undo()
        self.assertIn(self.kael.pk, locked.call_args_list[0].args[0])

    def test_one_written_before_it_kept_the_table_stops_undo(self):
        self.assert_undo_stops(
            keeping_nothing(self.end_combat()), words().refusals.undo_not_held
        )


class AFightClosedTest(EndedTestCase):
    """The fight of one who left on the party's page."""

    def closed_by_the_next_change(self) -> ExpeditionEvent:
        """The close, by a stance that is then taken back, so that the close is
        the log's last entry."""
        stance = set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        assert stance is not None
        self.assert_undoes(stance)
        return self.expedition.events.filter(kind=KIND_FIGHT_CLOSED).last()

    def test_it_opens_again_for_the_blow_before_it(self):
        blow = self.act(A_BLOW)
        started = self.started()
        seat = Seat.objects.get(member=self.kael)
        rows = (seat, self.wolf_at_kael)
        before = as_they_stand(rows)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        self.assertFalse(Seat.objects.filter(pk=seat.pk).exists())

        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand(rows), before)
        self.assertEqual(self.started(), started)
        self.assertEqual(len(self.fight_lines()), 2)
        self.assertFalse(self.in_the_party())
        self.assert_undoes(blow)
        self.assertEqual(self.damage(), (0, 0))

    def test_left_open_the_next_change_closes_it_again(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        self.assert_undoes(self.closed_by_the_next_change())
        set_stance(self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True)
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assertEqual(
            self.expedition.events.filter(kind=KIND_FIGHT_CLOSED).count(), 2
        )
        self.assertEqual(len(self.fight_lines()), 3)

    def test_two_who_leave_together_come_back_one_by_one_whole(self):
        mira_ref = member_ref(self.mira.pk)
        self.act(A_BLOW)
        self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, mira_ref))
        pair(self.expedition.pk, self.kael_ref, mira_ref)
        pair(self.expedition.pk, mira_ref, self.kael_ref)
        table = (*Seat.objects.exclude(figure=self.wolf), *Pairing.objects.all())
        self.assertEqual(len(table), 6)
        before = as_they_stand(table)
        for character in (self.kael, self.mira):
            self.leaves(character)
        self.closed_by_the_next_change()
        self.assertFalse(Pairing.objects.exists())
        lines = list(self.expedition.events.filter(kind=KIND_FIGHT_CLOSED))
        self.assertEqual(len(lines), 2)
        for line in reversed(lines):
            self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand(table), before)

    def back_with_a_seat(self) -> Pairing:
        seat_character(self.party, self.kael.pk, by=self.player)
        return pair(self.expedition.pk, self.kael_ref, self.wolf_ref)

    def test_a_seat_taken_since_and_not_used_gives_way_to_the_old_one(self):
        self.act(A_BLOW)
        seat = Seat.objects.get(member=self.kael)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        Seat.objects.filter(figure=self.wolf).update(table_state={PRONE: True})
        self.assertNotEqual(self.back_with_a_seat().attacker_id, seat.pk)
        self.assertEqual(
            self.assert_undoes(line).lines, [words().log.undo_attacks_let_go]
        )
        self.assertEqual(Seat.objects.get(member=self.kael).pk, seat.pk)
        # The wolf's own seat is left as it is.
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, {PRONE: True})

    def test_it_waits_while_their_new_place_is_used(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        self.back_with_a_seat()
        seat = Seat.objects.filter(member=self.kael)
        seat.update(table_state={PRONE: True})
        self.assert_waits_for(
            line, words().refusals.undo_seat_in_the_way.format(name=self.kael.name)
        )
        seat.update(table_state={})
        self.assert_undoes(line)

    def test_what_a_new_place_of_somebody_else_s_holds_is_not_in_the_way(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        pair(self.expedition.pk, self.wolf_ref, member_ref(self.mira.pk))
        Seat.objects.filter(member=self.mira).update(table_state={PRONE: True})
        self.assert_undoes(line)
        self.assertEqual(Seat.objects.get(member=self.mira).table_state, {PRONE: True})

    def test_that_of_one_dead_since_stays_closed_until_they_are_revived(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        self.assert_undo_stops(line, stopped_by_the_dead(self.kael.name, ON_THE_SHEET))
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        # On their own sheet: they have no card here.
        character_services.revive(self.kael.pk, actor=self.game_master)
        self.assert_undoes(line)

    def test_closed_as_combat_ended_it_opens_after_the_table_is_back(self):
        blow = self.act(A_BLOW)
        self.leaves(self.kael)
        self.end_combat()
        closed, ended = self.expedition.events.order_by("-sequence")[:2][::-1]
        self.assertEqual(
            (closed.kind, ended.kind), (KIND_FIGHT_CLOSED, KIND_COMBAT_ENDED)
        )
        for line in (ended, closed, blow):
            self.assert_undoes(line)
        self.assertEqual(self.damage(), (0, 0))

    def test_one_written_before_it_kept_the_place_stops_undo(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        self.assert_undo_stops(
            keeping_nothing(self.closed_by_the_next_change()),
            words().refusals.undo_not_held,
        )


class APlaceLetGoTest(EndedTestCase):
    """The place of one who left on the party's page with no fight open."""

    def let_go_by_the_next_change(self) -> tuple[ExpeditionEvent, ExpeditionEvent]:
        """Out of the party and let go as the wolf defends: the place's line,
        and the wolf's."""
        self.leaves(self.kael)
        stance = set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        assert stance is not None
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        return self.expedition.events.get(kind=KIND_LEFT_TABLE), stance

    def test_undo_goes_past_it_and_past_what_they_did(self):
        """Kael goes down and is removed on the party's page; something is pressed.
        Everything older can still go back."""
        older = services.set_member_pools(
            self.expedition.pk, self.game_master, self.mira.pk, fatigue=1
        )
        blow = self.act(A_MISS)
        Seat.objects.update(started_pools=None)
        down = self.goes_down(self.kael_ref)
        seat = Seat.objects.get(member=self.kael)
        before = as_they_stand((seat, self.wolf_at_kael))
        line, stance = self.let_go_by_the_next_change()
        said = words()
        self.assertEqual(
            line.message,
            said.log.left_table.format(
                name="Kael", reason=said.combat_panel.closed_left
            ),
        )
        self.assertEqual(self.fight_lines(), [])
        # The release before knows no undo of it, and is told so.
        self.assertFalse(line.undoable)

        self.assert_undoes(stance)
        self.assertEqual(self.assert_undoes(line).lines, [])
        self.assertEqual(as_they_stand((seat, self.wolf_at_kael)), before)
        self.assertFalse(self.in_the_party())
        self.assertEqual(self.assert_undoes(down).lines, [])
        self.assert_undoes(blow)
        self.assert_undoes(older)

    def test_so_it_does_once_they_are_added_again(self):
        down = self.goes_down(self.kael_ref)
        line, stance = self.let_go_by_the_next_change()
        added = self.add_kael()
        for event in (added, stance, line, down):
            self.assert_undoes(event)
        self.assertFalse(self.in_the_party())

    def test_added_again_on_the_party_s_page_they_have_the_place_they_had(self):
        down = self.goes_down(self.kael_ref)
        seat = Seat.objects.get(member=self.kael)
        line, stance = self.let_go_by_the_next_change()
        seat_character(self.party, self.kael.pk, by=self.player)
        for event in (stance, line):
            self.assert_undoes(event)
        self.assertEqual(Seat.objects.get(member=self.kael).pk, seat.pk)
        self.assert_undoes(down)
        self.assertTrue(self.in_the_party())

    def test_back_and_gone_again_with_nothing_done_there_is_no_second_line(self):
        """What they did was done from the place they had before, whether its line
        names that place or, as an old card's did, only who."""
        for names_the_place in (True, False):
            with (
                self.subTest(names_the_place=names_the_place),
                transaction.atomic(),
            ):
                down = self.goes_down(self.kael_ref)
                if not names_the_place:
                    down.payload.pop(SEAT_ID)
                    down.save()
                self.let_go_by_the_next_change()
                seat_character(self.party, self.kael.pk, by=self.player)
                Seat.objects.create(expedition=self.expedition, member=self.kael)
                self.leaves(self.kael)
                self.expedition.refresh_from_db()
                combat.clear_departed(self.expedition, self.game_master)
                self.assertFalse(Seat.objects.filter(member=self.kael).exists())
                self.assertEqual(
                    self.expedition.events.filter(kind=KIND_LEFT_TABLE).count(), 1
                )
                transaction.set_rollback(True)
            self.expedition.refresh_from_db()

    def test_no_place_is_made_to_hold_nothing(self):
        """A place let go with no line, as the release before did: what they did
        there goes back, and leaves none behind."""
        down = self.goes_down(self.kael_ref)
        Seat.objects.filter(member=self.kael).delete()
        self.assert_undoes(down)
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())

    def test_every_line_that_says_what_a_seat_did_brings_its_line(self):
        """And a seat nothing in the log is about, or only what was undone, goes
        without one."""

        def nothing() -> None:
            pass

        def an_undone_line() -> None:
            self.goes_down(self.kael_ref)
            self.undo()

        def an_action_of_theirs() -> None:
            self.act(A_MISS, pair(self.expedition.pk, self.kael_ref, self.wolf_ref))

        def an_action_at_them() -> None:
            self.act(A_MISS)

        def a_free_choice() -> None:
            self.goes_down(self.kael_ref)

        def an_old_card_s() -> None:
            line = self.goes_down(self.kael_ref)
            line.payload.pop(SEAT_ID)
            line.save()

        def a_turn_begun() -> None:
            Seat.objects.filter(member=self.kael).update(table_state={DEFENDING: True})
            begin_next_turn(self.expedition.pk, self.game_master, 0)

        for does, has_a_line in (
            (nothing, False),
            (an_undone_line, False),
            (an_action_of_theirs, True),
            (an_action_at_them, True),
            (a_free_choice, True),
            (an_old_card_s, True),
            (a_turn_begun, True),
        ):
            with self.subTest(does=does.__name__), transaction.atomic():
                Seat.objects.get_or_create(expedition=self.expedition, member=self.kael)
                does()
                Seat.objects.update(started_pools=None)
                self.leaves(self.kael)
                self.expedition.refresh_from_db()
                combat.clear_departed(self.expedition, self.game_master)
                self.assertFalse(Seat.objects.filter(member=self.kael).exists())
                self.assertEqual(
                    self.expedition.events.filter(kind=KIND_LEFT_TABLE).exists(),
                    has_a_line,
                )
                transaction.set_rollback(True)
            self.expedition.refresh_from_db()

    def test_with_the_character_gone_the_place_stays_empty(self):
        """The line goes back all the same, with nobody to seat; what they did
        stops Undo, for nothing can bring them back."""
        down = self.goes_down(self.kael_ref)
        line, stance = self.let_go_by_the_next_change()
        Character.objects.get(pk=self.kael.pk).delete()
        self.assert_undoes(stance)
        self.assert_undoes(line)
        self.assertFalse(Seat.objects.filter(member=self.kael.pk).exists())
        self.assert_undo_stops(down, words().refusals.undo_gone)


class ReopenedTest(EndedTestCase):
    def end(self) -> ExpeditionEvent:
        return services.end_expedition(self.expedition.pk, self.game_master)

    def reopen(self) -> None:
        services.reopen_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()

    def test_while_it_is_ended_the_page_offers_no_undo(self):
        """No press would be taken: the page names no line, stopped or not."""
        self.act(A_BLOW)
        self.end()
        self.expedition.refresh_from_db()
        self.assertEqual(undo.offer(self.expedition), undo.Offer(None))
        with self.assertRaisesMessage(ExpeditionRefusal, words().refusals.ended):
            undo.undo(self.expedition.pk, self.game_master, 1)
        self.reopen()
        self.assertIsNotNone(undo.offer(self.expedition).event)

    def test_the_fight_goes_on_and_the_blow_before_the_end_goes_back(self):
        blow = self.act(A_BLOW)
        before = as_they_stand(self.the_table())
        line = self.end()
        self.assertIsNone(self.started())
        self.reopen()
        self.assertEqual(as_they_stand(self.the_table()), before)
        line.refresh_from_db()
        self.assertIsNotNone(line.undone_at)
        self.assertEqual(line.payload[PAYLOAD_REOPENED], [self.kael.pk])
        self.assertEqual(
            self.fight_lines()[-1]["new"],
            words().log.fight_open_again.format(expedition=self.expedition.name),
        )
        self.assert_undoes(blow)
        self.assertEqual(self.damage(), (0, 0))

    def test_ended_twice_it_is_the_last_end_that_is_undone(self):
        self.act(A_BLOW)
        started = self.started()
        for _again in range(2):
            self.end()
            self.reopen()
            self.assertEqual(self.started(), started)
        ends = self.expedition.events.filter(kind=KIND_ENDED)
        self.assertFalse(ends.filter(undone_at__isnull=True).exists())

    def test_the_fight_of_one_who_died_meanwhile_stays_closed(self):
        self.act(A_BLOW)
        self.end()
        history = self.history()
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        self.reopen()
        self.assertIsNone(self.started())
        self.assertEqual(self.history(), history)

    def test_an_end_from_before_its_line_kept_the_fights_stands(self):
        self.act(A_BLOW)
        line = self.end()
        del line.payload[KEPT]
        line.save(update_fields=["payload"])
        self.reopen()
        line.refresh_from_db()
        self.assertIsNone(line.undone_at)
        self.assertIsNone(self.started())
        self.assertEqual(len(self.fight_lines()), 1)
        self.assert_undo_stops(line, words().refusals.undo_not_held)

    def test_one_that_closed_no_fight_is_not_in_undo_s_way(self):
        stood = self.expedition.events.last()
        line = self.end()
        del line.payload[KEPT]
        line.save(update_fields=["payload"])
        self.reopen()
        self.assertEqual(undo.next_undo(self.expedition), (stood, ""))

    def test_every_record_it_writes_to_is_locked_first(self):
        self.act(A_BLOW)
        self.end()
        self.leaves(self.kael)
        with mock.patch.object(
            character_services,
            "lock_characters",
            wraps=character_services.lock_characters,
        ) as locked:
            self.reopen()
        self.assertIn(self.kael.pk, locked.call_args_list[0].args[0])
