"""Undo of combat ended and of a fight closed, and the reopening of an
expedition ended (tarmar-studio #592): the fight goes on where it was left, and
the blows struck in it can be taken back again."""

from collections.abc import Callable
from typing import Any
from unittest import mock

from characters import services as character_services
from characters.models import Character
from expeditions import combat, services, undo
from expeditions.log_entries import heading_of
from expeditions.models import (
    KIND_COMBAT_ENDED,
    KIND_ENDED,
    KIND_FIGHT_CLOSED,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.payload_keys import KEPT
from expeditions.seating import DEFENDING, PRONE, member_ref
from expeditions.services import PAYLOAD_REOPENED, ExpeditionRefusal
from expeditions.wording import words
from parties.models import seat_character

from .helpers import begin_next_turn, keeping_nothing, pair
from .test_close_and_undo import A_BLOW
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
        """A change to the table that Undo never takes back."""
        line = combat.set_stance(self.expedition.pk, self.game_master, ref, PRONE, True)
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
        self.assertNotIsInstance(refused.exception, undo.SetAside)
        self.assertEqual(str(refused.exception), said)
        self.assertEqual(undo.offer(self.expedition).event, line)
        self.assertEqual(as_they_stand(self.the_table()), before)

    def assert_waits_for_dice(self, line: ExpeditionEvent, pairing: Pairing) -> None:
        """Said before the press, and refused by it, with the line still the
        one Undo would take back; and taken back once the dice are let go."""
        self.assert_waits_for(
            line,
            words().refusals.undo_table_dice_held.format(
                attacker=combat.seat_name(pairing.attacker),
                target=combat.seat_name(pairing.target),
            ),
        )
        Pairing.objects.filter(pk=pairing.pk).update(stated=[], held_faces=[])
        self.assert_undoes(line)


class CombatEndedTest(EndedTestCase):
    def test_the_whole_table_comes_back_and_the_blow_before_it_goes(self):
        begin_next_turn(self.expedition.pk, self.game_master, 0)
        rolled = self.roll_initiative_as_shown()
        blow = self.act(A_BLOW)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, True
        )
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

    def test_it_waits_for_what_was_done_at_the_table_since(self):
        """Said before the press; out of the way, the fight comes back."""
        refusals = words().refusals

        def goes_down() -> tuple[str, Callable[[], object]]:
            self.goes_down(self.wolf_ref)
            return (
                refusals.undo_seat_in_the_way.format(name=self.wolf.display_name),
                lambda: combat.set_stance(
                    self.expedition.pk, self.game_master, self.wolf_ref, PRONE, False
                ),
            )

        def seat_holds(
            held: dict[str, Any], let_go: dict[str, Any]
        ) -> tuple[str, Callable[[], object]]:
            pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
            seat = Seat.objects.filter(member=self.kael)
            seat.update(**held)
            return (
                refusals.undo_seat_in_the_way.format(name=self.kael.name),
                lambda: seat.update(**let_go),
            )

        def drops_a_weapon() -> tuple[str, Callable[[], object]]:
            return seat_holds(
                {"ground_weapons": [{"name": A_BLADE}]}, {"ground_weapons": []}
            )

        def has_a_fight_open() -> tuple[str, Callable[[], object]]:
            return seat_holds({"started_pools": {}}, {"started_pools": None})

        def a_line_that_stands(
            line: ExpeditionEvent,
        ) -> tuple[str, Callable[[], object]]:
            """Passed over, as one of a fighter dead since would be."""
            lines = ExpeditionEvent.objects.filter(pk=line.pk)
            lines.update(undoable=False)
            return (
                refusals.undo_line_in_the_way.format(line=heading_of(line)),
                lambda: lines.update(undoable=True) and self.undo(),
            )

        def rolls() -> tuple[str, Callable[[], object]]:
            pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
            return a_line_that_stands(self.roll_initiative_as_shown())

        def acts() -> tuple[str, Callable[[], object]]:
            return a_line_that_stands(
                self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, self.kael_ref))
            )

        def defends() -> tuple[str, Callable[[], object]]:
            line = combat.set_stance(
                self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, True
            )
            assert line is not None
            return a_line_that_stands(line)

        self.act(A_BLOW)
        for since in (
            goes_down,
            drops_a_weapon,
            has_a_fight_open,
            rolls,
            acts,
            defends,
        ):
            with self.subTest(since=since.__name__):
                table = as_they_stand(self.the_table())
                line = self.end_combat()
                said, out_of_the_way = since()
                self.assert_waits_for(line, said)
                out_of_the_way()
                self.assert_undoes(line)
                self.assertEqual(as_they_stand(self.the_table()), table)

    def test_it_waits_for_dice_held_at_a_table_set_since(self):
        self.act(A_BLOW)
        line = self.end_combat()
        since = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        self.dice_held(since)
        self.assert_waits_for_dice(line, since)

    def test_once_the_next_turn_has_begun_it_stands_and_says_why(self):
        blow = self.act(A_BLOW)
        line = self.end_combat()
        pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        # As one from before Undo took it back, which stands.
        keeping_nothing(begin_next_turn(self.expedition.pk, self.game_master, 0))
        reached = undo._walk_back(self.expedition)
        self.assertEqual(
            reached.passed_over,
            {
                undo.PassedOver.TURN_OVER: [line],
                undo.PassedOver.SEALED: [blow],
            },
        )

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
                self.act(A_BLOW)
                line = self.end_combat()
                history = self.history()
                Character.objects.filter(pk=self.kael.pk).update(**gone)
                self.assert_undoes(line)
                self.assertEqual(self.history(), history)
                self.assertIsNone(self.started())
                line.refresh_from_db()
                self.assertEqual(line.payload[PAYLOAD_REOPENED], [])
                # The blow at them stays sealed.
                self.assertIn(
                    undo.PassedOver.SEALED,
                    undo._walk_back(self.expedition).passed_over,
                )
                Character.objects.filter(pk=self.kael.pk).update(
                    is_alive=True, is_deleted=False
                )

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

    def test_one_written_before_it_kept_the_table_is_passed_over_in_silence(self):
        stood = self.expedition.events.last()
        line = keeping_nothing(self.end_combat())
        self.assertFalse(line.is_final)
        offered = undo.offer(self.expedition)
        self.assertEqual(
            (offered.event, offered.last_stands, offered.passed_over),
            (stood, "", ()),
        )


class AFightClosedTest(EndedTestCase):
    """The fight of one who left on the party's page."""

    def closed_by_the_next_change(self) -> ExpeditionEvent:
        self.goes_down(self.wolf_ref)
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
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, PRONE, False
        )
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
        self.goes_down(self.kael_ref)
        self.assert_waits_for(
            line, words().refusals.undo_seat_in_the_way.format(name=self.kael.name)
        )
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, PRONE, False
        )
        self.assert_undoes(line)

    def test_it_waits_for_their_own_blow_since_and_nobody_else_s(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, PRONE, False
        )
        others = self.act(
            A_BLOW, pair(self.expedition.pk, self.wolf_ref, member_ref(self.mira.pk))
        )
        theirs = self.act(A_BLOW, self.back_with_a_seat())
        passed_over = ExpeditionEvent.objects.filter(pk__in=(others.pk, theirs.pk))
        passed_over.update(undoable=False)
        self.assert_waits_for(
            line, words().refusals.undo_line_in_the_way.format(line=heading_of(theirs))
        )
        ExpeditionEvent.objects.filter(pk=theirs.pk).update(undoable=True)
        self.assert_undoes(theirs)
        self.assert_undoes(line)

    def test_it_waits_for_dice_held_for_them_since(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        since = self.back_with_a_seat()
        self.dice_held(since)
        self.assert_waits_for_dice(line, since)

    def test_that_of_one_dead_since_stays_closed(self):
        self.act(A_BLOW)
        self.leaves(self.kael)
        line = self.closed_by_the_next_change()
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        self.assert_set_aside(
            line, words().refusals.undo_dead.format(name=self.kael.name)
        )
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())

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

    def test_one_written_before_it_kept_the_place_is_passed_over_in_silence(self):
        blow = self.act(A_BLOW)
        self.leaves(self.kael)
        line = keeping_nothing(self.closed_by_the_next_change())
        self.assertFalse(line.is_final)
        self.assertEqual(
            undo._walk_back(self.expedition).passed_over,
            {undo.PassedOver.SEALED: [blow]},
        )


class ReopenedTest(EndedTestCase):
    def end(self) -> ExpeditionEvent:
        return services.end_expedition(self.expedition.pk, self.game_master)

    def reopen(self) -> None:
        services.reopen_expedition(self.expedition.pk, self.game_master)
        self.expedition.refresh_from_db()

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
        blow = self.act(A_BLOW)
        line = self.end()
        del line.payload[KEPT]
        line.save(update_fields=["payload"])
        self.reopen()
        line.refresh_from_db()
        self.assertIsNone(line.undone_at)
        self.assertIsNone(self.started())
        self.assertEqual(len(self.fight_lines()), 1)
        self.assertEqual(
            undo._walk_back(self.expedition).passed_over,
            {undo.PassedOver.SEALED: [blow]},
        )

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
