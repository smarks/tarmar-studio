"""Closing a fight and undoing a change on the dashboard (tarmar-studio #427).

A fight's line in a character's history is the character record's own, and
is read from there; what an undo hands back is held to what the line it
undoes took.
"""

from django.test import SimpleTestCase
from django.utils import timezone

from battle.models import Battle
from characters.models import Character
from common.test_helpers import create_character
from encounters.generation import TERRAINS
from expeditions import (
    combat,
    damage_set,
    encounters,
    new_character,
    person_tables,
    refine,
    services,
    undo,
)
from expeditions import days as day_count
from expeditions.combat import figure_ref
from expeditions.encounters import PAYLOAD_ENCOUNTER, PAYLOAD_FIGURES
from expeditions.figures import STOPS, block_mark
from expeditions.log_entries import entry_of, heading_of
from expeditions.models import (
    KIND_ACTION,
    KIND_BEASTS_ADDED,
    KIND_CHARACTER_CREATED,
    KIND_COMBAT_ENDED,
    KIND_DAYS,
    KIND_FIGHT_CLOSED,
    KIND_INITIATIVE_ROLLED,
    KIND_PERSON_TABLES_ROLLED,
    KIND_STANCE,
    KIND_STARTED,
    KIND_TURN,
    KIND_UNDONE,
    UNDOABLE_KINDS,
    Encounter,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.payload_keys import KEPT
from expeditions.refine import WAS
from expeditions.seating import LAST_SHOT_SPENT, OFF_BALANCE
from expeditions.services import PAYLOAD_CLOSED, ExpeditionRefusal, locked
from expeditions.undo import PAYLOAD_UNDONE, SetAside, next_undo
from expeditions.wording import words
from parties.models import Party, seat_character

from .helpers import (
    LiveBoard,
    begin_next_turn,
    keeping_nothing,
    line_of_a_vary,
    pair,
    press_undo,
    roll_member_save,
    survival_save_showing,
)
from .test_resolve import (
    A_FUMBLE_DROPPING,
    A_FUMBLE_OFF_BALANCE,
    A_HIT,
    A_MISS,
    A_SEVERE_CRITICAL,
    DAMAGE,
    ResolveTestCase,
)

A_BLOW = [*A_HIT, *DAMAGE]


class FightTestCase(ResolveTestCase):
    def history(self, character: Character | None = None) -> list[dict]:
        who = character or self.kael_now()
        return list(Character.objects.get(pk=who.pk).history or [])

    def fight_lines(self, character: Character | None = None) -> list[dict]:
        """The lines a fight of this expedition's has written in a
        character's history."""
        return [
            entry
            for entry in self.history(character)
            if self.expedition.name in str(entry.get("new", ""))
        ]

    def damage(self, character: Character | None = None) -> tuple[int, int]:
        who = Character.objects.get(pk=(character or self.kael).pk)
        return who.fatigue_damage, who.body_damage

    def combat_ended_for_good(self) -> ExpeditionEvent:
        """End combat, its line as one from before Undo took it back: it
        stands, and so does the history line it wrote."""
        line = combat.end_combat(self.expedition.pk, self.game_master)
        assert line is not None
        return keeping_nothing(line)

    def undo(self):
        """Undo, as a page just drawn would ask for it: naming the line
        it says Undo would take back."""
        return press_undo(self.expedition.pk, self.game_master)


class ClosingTest(FightTestCase):
    def test_ending_combat_writes_each_hurt_character_one_line_and_clears_the_table(
        self,
    ):
        found = self.kael_now().condition
        assert found is not None
        self.act(A_BLOW)
        self.act(A_BLOW)
        self.next_turn()
        self.assertEqual(self.fight_lines(), [])

        event = combat.end_combat(self.expedition.pk, self.game_master)
        assert event is not None

        (line,) = self.fight_lines()
        # From the pools the fight found to the pools it left, in the
        # record's own words.
        self.assertEqual(line["old"], found.pools)
        left = self.kael_now().condition
        assert left is not None
        self.assertIn(left.pools, line["new"])
        self.assertEqual(event.kind, KIND_COMBAT_ENDED)
        self.assertTrue(event.undoable)
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertEqual(event.message, words().log.combat_ended.format(turn=1))
        self.assertEqual(Seat.objects.count(), 0)
        self.assertEqual(Pairing.objects.count(), 0)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 0)
        # The wounds stay.
        self.assertGreater(self.damage()[0], 0)

    def test_nobody_unhurt_gets_a_line_and_ending_twice_writes_no_second(self):
        self.act(A_MISS)
        event = combat.end_combat(self.expedition.pk, self.game_master)
        assert event is not None
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [])
        self.assertEqual(self.fight_lines(), [])
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.act(A_BLOW, Pairing.objects.get())
        combat.end_combat(self.expedition.pk, self.game_master)
        ended_once = self.kinds()
        # With nobody at the table and no turn counted there is no fight to
        # end: nothing is changed and nothing is logged.
        self.assertIsNone(combat.end_combat(self.expedition.pk, self.game_master))
        self.assertEqual(self.kinds(), ended_once)
        self.assertEqual(len(self.fight_lines()), 1)

    def test_a_turn_counted_with_nobody_seated_is_still_a_fight_to_end(self):
        self.next_turn()
        Seat.objects.all().delete()
        event = combat.end_combat(self.expedition.pk, self.game_master)
        assert event is not None
        self.assertEqual(event.message, words().log.combat_ended.format(turn=1))
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 0)

    def test_someone_seated_with_no_turn_counted_is_a_fight_to_end(self):
        self.assertTrue(Seat.objects.exists())
        self.assertIsNotNone(combat.end_combat(self.expedition.pk, self.game_master))
        self.assertFalse(Seat.objects.exists())

    def test_a_fight_after_a_close_is_a_new_one_from_the_pools_it_finds(self):
        self.act(A_BLOW)
        combat.end_combat(self.expedition.pk, self.game_master)
        between = self.kael_now().condition
        assert between is not None
        pairing = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.act(A_BLOW, pairing)
        combat.end_combat(self.expedition.pk, self.game_master)
        first, second = self.fight_lines()
        self.assertEqual(second["old"], between.pools)
        self.assertNotEqual(first["old"], second["old"])

    def test_ending_or_deleting_the_expedition_closes_what_is_open(self):
        self.act(A_BLOW)
        event = services.end_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertEqual(len(self.fight_lines()), 1)
        # The table is kept as it was left, for the record.
        self.assertEqual(Pairing.objects.count(), 1)
        services.reopen_expedition(self.expedition.pk, self.game_master)
        # One line more, that the fight is open again.
        self.assertEqual(len(self.fight_lines()), 2)
        self.act(A_BLOW)
        services.delete_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(len(self.fight_lines()), 3)

    def test_a_fight_closed_with_its_seat_kept_is_closed_once(self):
        """Ending the expedition keeps the table as it was left, seats and
        all: the pools the fight found are forgotten at the close, so a
        second close writes no second line and the next hurt opens a new
        fight from the pools it finds. (Reopen opens the fight again unless
        the line that ended the expedition is one from before it kept it.)"""
        self.act(A_BLOW)
        ended = services.end_expedition(self.expedition.pk, self.game_master)
        del ended.payload[KEPT]
        ended.save(update_fields=["payload"])
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)
        services.reopen_expedition(self.expedition.pk, self.game_master)
        ended_again = services.end_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(ended_again.payload[PAYLOAD_CLOSED], [])
        self.assertEqual(len(self.fight_lines()), 1)
        services.reopen_expedition(self.expedition.pk, self.game_master)
        found = self.kael_s_pools()
        self.act(A_BLOW)
        started = Seat.objects.get(member=self.kael).started_pools
        self.assertEqual((started["fatigue"], started["body"]), found)

    def test_one_dead_by_their_own_sheet_gets_no_line_at_the_close(self):
        """The dashboard closes a fight before a death it marks itself. A
        death on the player's own sheet it never hears of: at the close the
        record takes the fight's report as nothing, and holds its own lines
        for the death."""
        self.act(A_BLOW)
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        history = self.history()
        event = combat.end_combat(self.expedition.pk, self.game_master)
        assert event is not None
        self.assertEqual(self.history(), history)
        self.assertEqual(self.fight_lines(), [])
        # Their fight was open, and is closed all the same.
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertFalse(Seat.objects.exists())

    def test_one_whose_character_is_deleted_gets_no_line_and_stops_nothing(self):
        self.act(A_BLOW)
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        history = self.history()
        kinds_before = self.kinds()
        # Deleted, they are no longer at the table: the next change clears
        # their seat, closing their fight on the way, and ends the fight.
        event = combat.end_combat(self.expedition.pk, self.game_master)
        assert event is not None
        self.assertEqual(self.history(), history)
        self.assertEqual(
            self.kinds(), [*kinds_before, KIND_FIGHT_CLOSED, KIND_COMBAT_ENDED]
        )

    def test_a_member_removed_takes_their_line_and_their_seat_with_them(self):
        self.act(A_BLOW)
        event = services.remove_member(
            self.expedition.pk, self.game_master, self.kael.pk
        )
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertEqual(len(self.fight_lines()), 1)
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assertEqual(Pairing.objects.count(), 0)

    def test_one_who_left_on_another_page_is_closed_by_the_next_change_and_said_so(
        self,
    ):
        self.act(A_BLOW)
        self.party.memberships.filter(character=self.kael).delete()
        self.assertEqual(self.fight_lines(), [])
        self.next_turn()
        self.assertEqual(len(self.fight_lines()), 1)
        line = self.expedition.events.get(kind=KIND_FIGHT_CLOSED)
        said = words()
        self.assertEqual(
            line.message,
            said.log.fight_closed.format(
                name="Kael", reason=said.combat_panel.closed_left
            ),
        )
        self.assertEqual(line.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())

    def test_the_fight_closes_before_a_death_or_a_save_while_they_can_take_it(self):
        """The dead take no fight line (the record returns at once for
        them), so the dashboard's own mark-dead and survival save close the
        fight first, in the same change."""
        self.act(A_BLOW)
        event = services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, "a fall"
        )
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertEqual(len(self.fight_lines()), 1)
        self.assertFalse(self.kael_now().is_alive)

        pairing = pair(
            self.expedition.pk,
            self.wolf_ref,
            combat.member_ref(self.mira.pk),
        )
        self.act(A_BLOW, pairing)
        Character.objects.filter(pk=self.mira.pk).update(
            fatigue_damage=self.mira.pools()[0] * 2
        )
        saved = roll_member_save(self.expedition.pk, self.game_master, self.mira.pk)
        self.assertEqual(saved.payload[PAYLOAD_CLOSED], [self.mira.pk])
        self.assertEqual(len(self.fight_lines(self.mira)), 1)

    def test_clearing_an_encounter_closes_its_people_and_then_whoever_is_left(self):
        guard = self.a_person("guard")
        at_guard = pair(self.expedition.pk, self.wolf_ref, figure_ref(guard.pk))
        self.act(A_BLOW, at_guard)
        self.act(A_BLOW)
        character = Character.objects.get(pk=guard.character_id)

        event = encounters.clear_encounter(
            self.expedition.pk, self.game_master, guard.encounter_id
        )
        # The guard's own, and not Kael's: the wolf is still set against him.
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [character.pk])
        self.assertEqual(len(self.fight_lines(character)), 1)
        self.assertEqual(self.fight_lines(), [])

        cleared = encounters.clear_encounter(
            self.expedition.pk, self.game_master, self.wolf.encounter_id
        )
        # Nobody is set against anybody now: the fight is over for Kael too.
        self.assertEqual(cleared.payload[PAYLOAD_CLOSED], [self.kael.pk])
        self.assertEqual(len(self.fight_lines()), 1)

    def test_a_person_removed_is_closed_before_their_character_is_retired(self):
        guard = self.a_person("guard")
        at_guard = pair(self.expedition.pk, self.wolf_ref, figure_ref(guard.pk))
        self.act(A_BLOW, at_guard)
        character = Character.objects.get(pk=guard.character_id)
        event = encounters.remove_figure(self.expedition.pk, self.game_master, guard.pk)
        self.assertEqual(event.payload[PAYLOAD_CLOSED], [character.pk])
        self.assertEqual(len(self.fight_lines(character)), 1)


class UndoABlowTest(LiveBoard, FightTestCase):
    def test_a_blow_undone_hands_back_exactly_what_it_took(self):
        before = self.damage()
        event = self.act(A_BLOW)
        self.assertNotEqual(self.damage(), before)
        self.assertEqual(next_undo(self.expedition), (event, ""))

        line = self.undo()

        self.assertEqual(self.damage(), before)
        event.refresh_from_db()
        self.assertIsNotNone(event.undone_at)
        self.assertEqual(line.kind, KIND_UNDONE)
        self.assertFalse(line.undoable)
        # Named by the heading the log draws the blow with (#521).
        self.assertEqual(
            line.message, words().log.undone.format(line=entry_of(event).heading)
        )
        self.assertEqual(line.payload[PAYLOAD_UNDONE], event.sequence)
        # The fight that blow opened never was: no line waits for a close.
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)
        combat.end_combat(self.expedition.pk, self.game_master)
        self.assertEqual(self.fight_lines(), [])

    def test_a_monster_struck_is_handed_back_its_own(self):
        (mate,) = self.stand()
        pairing = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        self.act(A_BLOW, pairing)
        mate.refresh_from_db()
        self.assertGreater(mate.fatigue_damage + mate.body_damage, 0)
        self.undo()
        mate.refresh_from_db()
        self.assertEqual((mate.fatigue_damage, mate.body_damage), (0, 0))

    def test_a_monster_already_wounded_is_handed_back_the_blow_and_no_more(self):
        """From unhurt, the floor at nothing would hide a blow handed back
        twice over."""
        (mate,) = self.stand()
        ExpeditionFigure.objects.filter(pk=mate.pk).update(
            fatigue_damage=6, body_damage=2
        )
        pairing = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        self.act([*A_SEVERE_CRITICAL, *DAMAGE], pairing)
        mate.refresh_from_db()
        # A severe critical reaches Body: both columns moved.
        self.assertGreater(mate.fatigue_damage, 6)
        self.assertGreater(mate.body_damage, 2)
        self.undo()
        mate.refresh_from_db()
        self.assertEqual((mate.fatigue_damage, mate.body_damage), (6, 2))

    def test_a_character_already_wounded_is_handed_back_the_blow_and_no_more(self):
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=6, body_damage=2
        )
        self.act([*A_SEVERE_CRITICAL, *DAMAGE])
        self.assertGreater(self.damage()[0], 6)
        self.assertGreater(self.damage()[1], 2)
        self.undo()
        self.assertEqual(self.damage(), (6, 2))

    def test_what_the_table_knew_is_put_back_where_it_still_stands(self):
        self.act(A_FUMBLE_OFF_BALANCE)
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {OFF_BALANCE: True}
        )
        self.undo()
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, {})

        # Field by field: what the table put down since stays, and the
        # fumble's penalty, which the line being undone gave, goes.
        self.act(A_FUMBLE_OFF_BALANCE)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, combat.PRONE, True
        )
        line = self.undo()
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {combat.PRONE: True}
        )
        self.assertEqual(line.lines, [])

    def test_a_field_changed_again_since_is_left_and_the_undo_says_so(self):
        """The wolf defends through the engine's own option, then lets the
        stance go by its button: the undo of the option finds nothing of its
        own left to take back, and does not put the stance back on."""
        defended = self.act([], letter="k")
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {combat.DEFENDING: True}
        )
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, combat.DEFENDING, False
        )
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, combat.DODGING, True
        )
        # As one written before a stance could be undone, passed over.
        ExpeditionEvent.objects.filter(kind=KIND_STANCE).update(undoable=False)
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], defended.sequence)
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {combat.DODGING: True}
        )
        self.assertEqual(
            line.lines,
            [words().log.undo_left_table.format(name=self.wolf.display_name)],
        )

    def test_a_weapon_picked_up_since_is_not_dropped_again_by_an_older_undo(self):
        guard = self.a_person("guard")
        at_kael = pair(self.expedition.pk, figure_ref(guard.pk), self.kael_ref)
        dropped = self.act(A_FUMBLE_DROPPING, at_kael)
        picked_up = self.act([], at_kael, letter="q")
        ExpeditionEvent.objects.filter(pk=picked_up.pk).update(undoable=False)
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], dropped.sequence)
        seat = Seat.objects.get(figure=guard)
        # In hand, where the pick-up left it; nothing lies on the ground.
        self.assertEqual((seat.table_state, seat.ground_weapons), ({}, []))
        # And taken back in order, the drop itself is undone whole.
        again = self.act(A_FUMBLE_DROPPING, at_kael)
        self.assertEqual(len(Seat.objects.get(figure=guard).ground_weapons), 1)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], again.sequence)
        seat.refresh_from_db()
        self.assertEqual((seat.table_state, seat.ground_weapons), ({}, []))

    def test_the_undo_s_line_gives_the_pools_as_they_now_stand(self):
        self.act(A_BLOW)
        line = self.undo()
        fatigue, body = self.kael_s_pools()
        self.assertEqual(
            line.lines,
            [
                words().log.undo_pools_now.format(
                    name="Kael", fatigue=fatigue, body=body
                )
            ],
        )
        (mate,) = self.stand()
        pairing = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        self.act(A_BLOW, pairing)
        line = self.undo()
        mate.refresh_from_db()
        self.assertEqual(
            line.lines,
            [
                words().log.undo_pools_now.format(
                    name=mate.display_name,
                    fatigue=mate.current_fatigue,
                    body=mate.current_body,
                )
            ],
        )

    def test_a_monster_gone_since_is_handed_nothing_and_the_rest_is_undone(self):
        (mate,) = self.stand()
        pairing = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        self.act(A_FUMBLE_OFF_BALANCE, pairing)
        blow = self.act(A_BLOW, pairing)
        keeping_nothing(
            encounters.remove_figure(self.expedition.pk, self.game_master, mate.pk)
        )
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], blow.sequence)
        self.assertEqual(line.lines, [])

    def test_pressing_again_walks_back_and_an_undone_line_is_not_undone_twice(self):
        first = self.act(A_BLOW)
        after_first = self.damage()
        second = self.act(A_BLOW)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], second.sequence)
        self.assertEqual(self.damage(), after_first)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], first.sequence)
        self.assertEqual(self.damage(), (0, 0))
        # What is left to undo is older than the fight: the wolf's arrival.
        candidate, _why = next_undo(self.expedition)
        assert candidate is not None
        self.assertEqual(candidate.kind, KIND_BEASTS_ADDED)

    def test_nobody_is_lifted_above_unhurt_by_a_blow_handed_back(self):
        """Healed on the sheet since, the character is unhurt already: the
        record floors there, as it does for a board fight restarted."""
        self.act(A_BLOW)
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=0, body_damage=0
        )
        self.undo()
        self.assertEqual(self.damage(), (0, 0))

    def test_a_blow_is_not_handed_back_to_the_dead(self):
        """Dead by their own sheet, which the dashboard's log knows nothing
        of: refused, and the line set aside so Undo is not stopped by it."""
        older = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        event = self.act(A_BLOW)
        taken = self.damage()
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(
            str(refused.exception), words().refusals.undo_dead.format(name="Kael")
        )
        self.assertEqual(self.damage(), taken)
        event.refresh_from_db()
        self.assertIsNone(event.undone_at)
        self.assertFalse(event.undoable)
        self.assertNotIn(KIND_UNDONE, self.kinds())
        self.assertEqual(next_undo(self.expedition), (older, ""))

    def test_a_blow_at_a_person_whose_character_is_gone_is_set_aside(self):
        guard = self.a_person("guard")
        at_guard = pair(self.expedition.pk, self.wolf_ref, figure_ref(guard.pk))
        event = self.act(A_BLOW, at_guard)
        Character.objects.filter(pk=guard.character_id).update(is_deleted=True)
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)
        event.refresh_from_db()
        self.assertFalse(event.undoable)

    def test_a_refusal_for_one_side_leaves_the_other_untouched(self):
        """Both of an action's characters are asked before either is
        written to."""
        guard = self.a_person("guard")
        at_kael = pair(self.expedition.pk, figure_ref(guard.pk), self.kael_ref)
        self.act(A_BLOW, at_kael)
        seat = Seat.objects.get(figure=guard)
        Seat.objects.filter(pk=seat.pk).update(table_state={OFF_BALANCE: True})
        event = ExpeditionEvent.objects.filter(kind=KIND_ACTION).latest("sequence")
        sides = event.payload["seats"]
        sides[0].update(fatigue_lost=1, table_state_after={OFF_BALANCE: True})
        ExpeditionEvent.objects.filter(pk=event.pk).update(payload=event.payload)
        taken = self.damage()
        Character.objects.filter(pk=guard.character_id).update(is_alive=False)
        with self.assertRaises(SetAside):
            self.undo()
        self.assertEqual(self.damage(), taken)
        self.assertEqual(Seat.objects.get(pk=seat.pk).table_state, {OFF_BALANCE: True})

    def test_nor_to_one_on_a_live_board(self):
        self.act(A_BLOW)
        taken = self.damage()
        self.on_a_live_board(self.kael)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), self.refusal_of("Kael"))
        self.assertNotIsInstance(refused.exception, SetAside)
        self.assertEqual(self.damage(), taken)
        # The board fight will end: the line waits, and is undone then.
        Battle.objects.update(status=Battle.STATUS_FINISHED)
        self.undo()
        self.assertEqual(self.damage(), (0, 0))


class PutBackTest(SimpleTestCase):
    """A seat's table state with an action's changes put back, by field."""

    def test_each_field_the_action_changed_goes_back_while_it_stands(self):
        cases = (
            # now, before, after -> kept, anything left
            ({"a": 1}, {}, {"a": 1}, {}, False),
            ({}, {"a": 1}, {}, {"a": 1}, False),
            ({"a": 2}, {"a": 1}, {"a": 2}, {"a": 1}, False),
            # A field the action never touched is not looked at.
            ({"a": 1, "b": 9}, {"b": 1}, {"a": 1, "b": 1}, {"b": 9}, False),
            # Changed again since, or let go since: left as it is, and said.
            ({"a": 3}, {"a": 1}, {"a": 2}, {"a": 3}, True),
            ({}, {}, {"a": 1}, {}, True),
            ({"a": 1}, {"a": 1}, {}, {"a": 1}, True),
        )
        for now, before, after, kept, left in cases:
            with self.subTest(now=now, before=before, after=after):
                self.assertEqual(undo._put_back(now, before, after), (kept, left))
                # What it was handed is not changed under it.
                self.assertIsNot(undo._put_back(now, before, after)[0], now)

    def test_what_the_turns_since_made_of_it_goes_back_with_it(self):
        """A crossbow shot, a turn nearer loaded since: the shot goes back
        whole. A field a turn found already changed by something else, or
        changed after the last turn, is left and said."""
        loaded, two, one = {"r": 0}, {"r": 2}, {"r": 1}
        cases = (
            # now, before, after, turns -> kept, anything left
            ({"w": one}, {}, {"w": two}, [({"w": two}, {"w": one})], {}, False),
            (
                {},
                {},
                {"w": two},
                [({"w": two}, {"w": one}), ({"w": one}, {})],
                {},
                False,
            ),
            # A turn that did not touch the seat is not in the list at all.
            ({"w": two}, {}, {"w": two}, [], {}, False),
            # Changed by hand before the turn: the turn's step is not the
            # action's, and the field stands.
            (
                {"w": one},
                {},
                {"w": two},
                [({"w": loaded}, {"w": one})],
                {"w": one},
                True,
            ),
            # Changed by hand after the turn.
            (
                {"w": loaded},
                {},
                {"w": two},
                [({"w": two}, {"w": one})],
                {"w": loaded},
                True,
            ),
        )
        for now, before, after, turns, kept, left in cases:
            with self.subTest(now=now, after=after, turns=turns):
                self.assertEqual(
                    undo._put_back(now, before, after, turns), (kept, left)
                )


class TheLineThePageNamedTest(FightTestCase):
    """Undo takes back the line the page said it would, and no other."""

    def test_a_page_drawn_before_the_log_moved_on_undoes_nothing(self):
        """A second tab still says Undo would take back the wolf's arrival.
        People have been added since: one press there must not take them
        back, least of all without the question their line asks first."""
        the_wolf_s, _why = next_undo(self.expedition)
        assert the_wolf_s is not None
        people = encounters.add_people(
            self.expedition.pk, self.game_master, calling="guard", count=2
        )
        kinds_before = self.kinds()
        figures_before = ExpeditionFigure.objects.count()
        with self.assertRaises(ExpeditionRefusal) as refused:
            undo.undo(self.expedition.pk, self.game_master, the_wolf_s.sequence)
        self.assertEqual(
            str(refused.exception),
            words().refusals.undo_moved_on.format(line=people.message),
        )
        self.assertNotIsInstance(refused.exception, SetAside)
        self.assertEqual(self.kinds(), kinds_before)
        self.assertEqual(ExpeditionFigure.objects.count(), figures_before)
        people.refresh_from_db()
        self.assertIsNone(people.undone_at)
        self.assertTrue(people.undoable)
        # Named rightly, it is undone.
        line = undo.undo(self.expedition.pk, self.game_master, people.sequence)
        self.assertEqual(line.payload[PAYLOAD_UNDONE], people.sequence)

    def test_a_line_that_is_no_number_or_is_missing_undoes_nothing(self):
        offered, _why = next_undo(self.expedition)
        assert offered is not None
        kinds_before = self.kinds()
        moved_on = words().refusals.undo_moved_on.format(line=offered.message)
        for sequence, refusal in (
            ("", moved_on),
            (str(offered.sequence), moved_on),
            (True, moved_on),
            (1.5, moved_on),
            ([offered.sequence], moved_on),
            # Not named at all: said as that.
            (None, words().refusals.nothing_seen),
        ):
            with (
                self.subTest(sequence=sequence),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                undo.undo(self.expedition.pk, self.game_master, sequence)
            self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.kinds(), kinds_before)

    def test_true_is_not_the_first_line_s_number(self):
        """To Python, True is 1. The log's first line is number 1."""
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )
        first = self.expedition.events.get(sequence=1)
        ExpeditionEvent.objects.filter(pk=first.pk).update(
            kind=KIND_DAYS, undoable=True, payload={"before": 0, "after": 0}
        )
        offered, _why = next_undo(self.expedition)
        assert offered is not None
        self.assertEqual(offered.sequence, 1)
        with self.assertRaises(ExpeditionRefusal):
            undo.undo(self.expedition.pk, self.game_master, True)
        self.assertEqual(
            undo.undo(self.expedition.pk, self.game_master, 1).payload[PAYLOAD_UNDONE],
            1,
        )


class SealedTest(FightTestCase):
    def test_a_fight_closed_seals_its_character_and_nobody_else(self):
        (mate,) = self.stand()
        at_mate = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        monsters_only = self.act(A_BLOW, at_mate)
        at_kael = self.act(A_BLOW)
        taken = self.damage()
        self.combat_ended_for_good()

        # The blow at Kael is passed over; the one between monsters is not.
        candidate, _why = next_undo(self.expedition)
        self.assertEqual(candidate, monsters_only)
        self.undo()
        mate.refresh_from_db()
        self.assertEqual((mate.fatigue_damage, mate.body_damage), (0, 0))
        self.assertEqual(self.damage(), taken)
        at_kael.refresh_from_db()
        self.assertIsNone(at_kael.undone_at)

    def test_a_save_a_death_and_a_revive_each_seal_who_they_are_about(self):
        for seal in (
            lambda: services.mark_member_dead(
                self.expedition.pk, self.game_master, self.kael.pk, "a fall"
            ),
            lambda: services.revive_member(
                self.expedition.pk, self.game_master, self.kael.pk
            ),
        ):
            blow = self.act(A_BLOW) if self.kael_now().is_alive else None
            seal()
            candidate, _why = next_undo(self.expedition)
            with self.subTest(sealed_by=self.kinds()[-1]):
                assert candidate is not None
                self.assertNotEqual(candidate.kind, KIND_ACTION)
                if blow is not None:
                    blow.refresh_from_db()
                    self.assertIsNone(blow.undone_at)

    def test_with_only_sealed_lines_left_undo_says_why_it_is_stopped(self):
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )
        self.act(A_BLOW)
        self.combat_ended_for_good()
        self.assertEqual(
            next_undo(self.expedition), (None, words().refusals.undo_sealed)
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_sealed)

    def test_with_nothing_to_undo_it_says_so(self):
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )
        self.assertEqual(next_undo(self.expedition), (None, ""))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_nothing)


class UndoEveryKindTest(FightTestCase):
    """Each kind of line the dashboard marks as one that can be undone."""

    def assert_undone(self, event: ExpeditionEvent) -> None:
        self.assertEqual(next_undo(self.expedition), (event, ""))
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], event.sequence)

    def assert_changed_since(self) -> None:
        """Refused, nothing written, and the line set aside so that the next
        press goes on to the one before it."""
        kinds_before = self.kinds()
        refused_line, _why = next_undo(self.expedition)
        assert refused_line is not None
        with self.assertRaises(SetAside) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)
        self.assertEqual(self.kinds(), kinds_before)
        refused_line.refresh_from_db()
        self.assertIsNone(refused_line.undone_at)
        self.assertFalse(refused_line.undoable)
        candidate, _why = next_undo(self.expedition)
        self.assertNotEqual(candidate, refused_line)

    def test_every_kind_marked_as_one_that_can_be_undone_has_its_undo(self):
        self.assertEqual(set(undo._UNDO), set(UNDOABLE_KINDS))

    def kael_made_ready(self) -> ExpeditionEvent:
        """Kael's last shot spent, and the Game Master's word giving it back."""
        seat = Seat.objects.get(expedition=self.expedition, member=self.kael)
        seat.table_state = {**seat.table_state, LAST_SHOT_SPENT: True}
        seat.save()
        (card,) = (
            card
            for card in combat.combat_table(self.expedition).party
            if card.ref == combat.member_ref(self.kael.pk)
        )
        assert card.ready is not None
        return combat.make_ready(
            self.expedition.pk, self.game_master, card.ref, card.ready.seen
        )

    def damage_set_by_hand(self, missed: ExpeditionEvent) -> ExpeditionEvent:
        """A blow that missed, set to take 1 Fatigue."""
        line = damage_set.set_damage(
            self.expedition.pk,
            self.game_master,
            missed.sequence,
            missed.sequence,
            1,
            0,
        )
        assert isinstance(line, ExpeditionEvent)
        return line

    def a_line_of_each_kind_that_stood_nothing(self) -> dict[str, ExpeditionEvent]:
        """One line of every kind Undo takes back in one press, by kind,
        oldest first."""
        # Their party gone, another with the same two in it is chosen, and the
        # table is set as it was.
        self.party.delete()
        self.party = Party.objects.create(name="The Others", owner=self.player)
        for member in (self.kael, self.mira):
            seat_character(self.party, member.pk, by=self.player)
        chosen = services.choose_party(
            self.expedition.pk, self.game_master, self.party.pk
        )
        self.expedition.refresh_from_db()
        self.wolf_at_kael = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        before = dict(self.wolf.stats)
        guard = self.a_person("guard")
        (leaving,), (cleared,) = self.stand(), self.stand()
        made: list[ExpeditionEvent | None] = [
            chosen,
            encounters.remove_figure(self.expedition.pk, self.game_master, leaving.pk),
            encounters.clear_encounter(
                self.expedition.pk, self.game_master, cleared.encounter_id
            ),
            day_count.step_days(
                self.expedition.pk, self.game_master, 1, **self.shown()
            ),
            services.set_member_pools(
                self.expedition.pk, self.game_master, self.kael.pk, fatigue=3
            ),
            encounters.set_figure_pools(
                self.expedition.pk, self.game_master, self.wolf.pk, fatigue=5
            ),
            (missed := self.act(A_MISS)),
            # The miss's damage set by hand, before Kael is touched again.
            self.damage_set_by_hand(missed),
            self.kael_made_ready(),
            self.roll_initiative_as_shown(),
            self.set_initiative_as_shown(combat.member_ref(self.kael.pk), 99),
            combat.set_stance(
                self.expedition.pk,
                self.game_master,
                self.wolf_ref,
                combat.DEFENDING,
                True,
            ),
            refine.refine_figure(
                self.expedition.pk,
                self.game_master,
                self.wolf.pk,
                {WAS: block_mark(before), STOPS: before[STOPS] + 2},
            ),
            # One written by the Vary control, which is gone (#598).
            line_of_a_vary(
                ExpeditionFigure.objects.get(pk=self.wolf.pk),
                self.game_master,
                {**before, STOPS: before[STOPS] + 3},
            ),
        ]
        if person_tables.person_tables_page() is not None:
            made.append(
                person_tables.roll_person_tables(
                    self.expedition.pk, self.game_master, guard.pk
                )
            )
        # The terrain the party is in, set on the days panel: one it is not
        # on already, since a new expedition starts on the plains.
        made.append(
            day_count.set_terrain(
                self.expedition.pk,
                self.game_master,
                TERRAINS[1],
                seen_terrain=self.shown_terrain(),
            )
        )
        # A survival save that was made, by Mira, dying.
        Character.objects.filter(pk=self.mira.pk).update(
            fatigue_damage=self.mira.pools()[0] * 2
        )
        with survival_save_showing(1, 1, 1):
            made.append(
                roll_member_save(self.expedition.pk, self.game_master, self.mira.pk)
            )
        # The two names, and Mira out of the party and in again.
        made += [
            encounters.rename_figure(
                self.expedition.pk, self.game_master, self.wolf.pk, "Old One-Eye"
            ),
            services.update_field(
                self.expedition.pk,
                self.game_master,
                services.FIELD_NAME,
                "Over the Pass",
                was=self.expedition.name,
            ).event,
            services.remove_member(self.expedition.pk, self.game_master, self.mira.pk),
            services.add_member(self.expedition.pk, self.game_master, self.mira.pk),
        ]
        # A fight closed since its fighter left on the party's page, by the
        # end of combat. They are nobody the lines above are about, whom it
        # would seal; and no other fight is open for the end to close.
        Seat.objects.update(started_pools=None)
        tarn = create_character(self.player, name="Tarn")
        seat_character(self.party, tarn.pk, by=self.player)
        self.act(
            A_BLOW,
            pair(self.expedition.pk, self.wolf_ref, combat.member_ref(tarn.pk)),
        )
        self.party.memberships.filter(character=tarn).delete()
        ended = combat.end_combat(self.expedition.pk, self.game_master)
        made += [self.expedition.events.get(kind=KIND_FIGHT_CLOSED), ended]
        return {event.kind: event for event in made if event is not None}

    def test_undo_asks_first_for_a_line_that_stood_figures_and_for_no_other(self):
        said = words().log
        lines = self.a_line_of_each_kind_that_stood_nothing()
        # Every kind Undo knows that stood nothing: one press each. (What
        # the canon's tables roll for a person needs a canon that has them.)
        # A character made for the party asks first too, with a question of
        # its own (expeditions/tests/test_create_character.py holds it to
        # its words); it is checked below to be the only other. So does a turn
        # begun (expeditions/tests/test_undo_turn.py).
        one_press = (
            set(undo._UNDO) - undo.STOOD_FIGURES - {KIND_CHARACTER_CREATED, KIND_TURN}
        )
        self.assertLessEqual(set(lines), one_press)
        self.assertLessEqual(one_press - set(lines), {KIND_PERSON_TABLES_ROLLED})
        for kind in one_press & set(lines):
            # Every other taken back already, those since it included.
            ExpeditionEvent.objects.filter(expedition=self.expedition).update(
                undone_at=timezone.now()
            )
            ExpeditionEvent.objects.filter(pk=lines[kind].pk).update(undone_at=None)
            with self.subTest(kind=kind):
                offered = undo.offer(self.expedition)
                assert offered.event is not None
                self.assertEqual(offered.event.kind, kind)
                self.assertEqual((offered.why_not, offered.question), ("", ""))
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )

        created = new_character.create_character(self.expedition.pk, self.game_master)
        offered = undo.offer(self.expedition)
        self.assertEqual((offered.event, offered.why_not), (created, ""))
        self.assertTrue(offered.question)
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )

        # Asked first: each kind that stood figures, naming the line and how
        # many of its figures still stand.
        beasts = encounters.add_beasts(
            self.expedition.pk, self.game_master, name=self.wolf.species, count=3
        )
        keeping_nothing(
            encounters.remove_figure(
                self.expedition.pk, self.game_master, beasts.payload[PAYLOAD_FIGURES][0]
            )
        )
        self.assertEqual(
            undo.offer(self.expedition),
            undo.Offer(
                beasts,
                "",
                said.undo_stood_confirm.format(line=beasts.message, count=2),
                line=heading_of(beasts),
            ),
        )
        self.undo()
        rolled = encounters.roll_encounter(
            self.expedition.pk, self.game_master, TERRAINS[0]
        )
        offered = undo.offer(self.expedition)
        standing = ExpeditionFigure.objects.filter(
            encounter_id=rolled.payload[PAYLOAD_ENCOUNTER]
        )
        self.assertEqual(offered.event, rolled)
        self.assertEqual(
            offered.question,
            (
                said.undo_stood_confirm_people
                if standing.filter(character__isnull=False).exists()
                else said.undo_stood_confirm
            ).format(line=rolled.message, count=standing.count()),
        )
        self.undo()
        # With a person among them, the question says what becomes of their
        # character.
        people = encounters.add_people(
            self.expedition.pk, self.game_master, calling="guard", count=2
        )
        self.assertEqual(
            undo.offer(self.expedition).question,
            said.undo_stood_confirm_people.format(line=people.message, count=2),
        )
        self.assertNotEqual(said.undo_stood_confirm_people, said.undo_stood_confirm)
        self.assertEqual(
            undo.STOOD_FIGURES,
            {beasts.kind, rolled.kind, people.kind},
        )

    def test_the_question_counts_only_figures_still_on_the_dashboard(self):
        beasts = encounters.add_beasts(
            self.expedition.pk, self.game_master, name=self.wolf.species, count=2
        )
        keeping_nothing(
            encounters.clear_encounter(
                self.expedition.pk, self.game_master, beasts.payload[PAYLOAD_ENCOUNTER]
            )
        )
        # Cleared, they are in the record and off the dashboard.
        self.assertEqual(
            ExpeditionFigure.objects.filter(
                encounter_id=beasts.payload[PAYLOAD_ENCOUNTER]
            ).count(),
            2,
        )
        self.assertEqual(
            undo.offer(self.expedition).question,
            words().log.undo_stood_confirm.format(line=beasts.message, count=0),
        )

    def test_with_nothing_to_undo_or_undo_stopped_nothing_is_asked(self):
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undoable=False
        )
        nothing = undo.offer(self.expedition)
        self.assertEqual(
            (nothing.event, nothing.why_not, nothing.question), (None, "", "")
        )
        self.act(A_BLOW)
        self.combat_ended_for_good()
        stopped = undo.offer(self.expedition)
        self.assertEqual(
            (stopped.event, stopped.why_not, stopped.question),
            (None, words().refusals.undo_sealed, ""),
        )

    def test_the_offer_says_when_the_newest_line_will_not_be_taken_back(self):
        """A line of a kind Undo takes back that it will not (set aside, or
        a save that was failed): the offer says it stands, and names the
        older line it would take in its place."""
        said = words().log
        # Nothing yet that could be undone or that stands in Undo's way.
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undone_at=timezone.now()
        )
        self.assertEqual(undo.offer(self.expedition).last_stands, "")
        older = encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=3
        )
        newest = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        # Both can be undone: nothing to say but what Undo would take.
        self.assertFalse(newest.is_final)
        self.assertEqual(undo.offer(self.expedition).last_stands, "")
        # The newest set aside: it stands, and the older one is named.
        ExpeditionEvent.objects.filter(pk=newest.pk).update(undoable=False)
        newest.refresh_from_db()
        self.assertTrue(newest.is_final)
        offered = undo.offer(self.expedition)
        self.assertEqual(offered.event, older)
        self.assertEqual(
            offered.last_stands,
            said.undo_last_stands_instead.format(
                last=newest.message, line=older.message
            ),
        )
        # A line of a kind Undo never takes back is no surprise, and is not
        # called final: a turn begun after it says nothing.
        turn = begin_next_turn(self.expedition.pk, self.game_master, 0)
        self.assertFalse(turn.is_final)
        self.assertEqual(undo.offer(self.expedition).last_stands, "")
        # The turn's line.
        ExpeditionEvent.objects.filter(
            expedition=self.expedition, sequence__gte=turn.sequence
        ).delete()
        # A newer line that has been undone is not the newest that stands:
        # the line set aside is still what the offer speaks of.
        later = encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=2
        )
        self.assertEqual(undo.offer(self.expedition).last_stands, "")
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], later.sequence)
        self.assertEqual(
            undo.offer(self.expedition).last_stands,
            said.undo_last_stands_instead.format(
                last=newest.message, line=older.message
            ),
        )
        # The older one undone: an undo's own line, and a line undone, are
        # not the newest thing that stands. The line set aside still is.
        self.undo()
        older.refresh_from_db()
        self.assertFalse(older.is_final)
        offered = undo.offer(self.expedition)
        self.assertIsNone(offered.event)
        self.assertEqual(
            offered.last_stands, said.undo_last_stands.format(last=newest.message)
        )

    def test_the_offer_counts_the_lines_it_passes_over_for_one_reason(self):
        """The blows a fight closed has sealed, said once with the newest
        named; and with nothing left to take back, said beside why."""
        said = words().log
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            kind=KIND_TURN, undoable=False
        )
        older = encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=3
        )
        self.act(A_BLOW)
        newest = self.act(A_BLOW)
        self.combat_ended_for_good()
        offered = undo.offer(self.expedition)
        why = words().refusals.undo_sealed

        def sealed(reason: str) -> str:
            return said.undo_passes_over_several.format(
                count=2, line=heading_of(newest), reason=reason
            ).rstrip()

        self.assertEqual((offered.event, offered.passed_over), (older, (sealed(why),)))
        self.undo()
        offered = undo.offer(self.expedition)
        self.assertEqual(
            (offered.event, offered.why_not, offered.passed_over),
            # Why Undo is stopped is why they stand: said once.
            (None, why, (sealed(""),)),
        )

    def test_a_line_set_aside_and_initiative_of_a_turn_over_say_why(self):
        said = words().log
        day = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        type(self.expedition).objects.filter(pk=self.expedition.pk).update(
            days_in_wilderness=5
        )
        self.assert_changed_since()
        with locked(self.expedition.pk, self.game_master) as expedition:
            rolled = ExpeditionEvent.objects.create(
                expedition=expedition,
                sequence=day.sequence + 1,
                kind=KIND_INITIATIVE_ROLLED,
                message="Initiative",
                undoable=True,
            )
        # A turn from before Undo took one back, which stands.
        keeping_nothing(begin_next_turn(self.expedition.pk, self.game_master, 0))
        self.expedition.refresh_from_db()
        self.assertEqual(
            undo.offer(self.expedition).passed_over,
            tuple(
                said.undo_passes_over.format(line=heading_of(line), reason=reason)
                for line, reason in (
                    (rolled, said.undo_passed_turn_over),
                    (day, said.undo_passed_set_aside),
                )
            ),
        )

    def test_the_newest_line_set_aside_is_named_once_with_older_ones(self):
        """Two lines set aside, each by a refused Undo: the newest, which the
        page has just named, is not named again as one of several."""
        said = words().log
        lines = [
            encounters.set_figure_pools(
                self.expedition.pk, self.game_master, self.wolf.pk, fatigue=fatigue
            )
            for fatigue in (3, 2)
        ]
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(fatigue_damage=0)
        for _line in lines:
            self.assert_changed_since()
        older, newest = lines
        offered = undo.offer(self.expedition)
        self.assertIn(heading_of(newest), offered.last_stands)
        aside = said.undo_passed_set_aside
        self.assertEqual(
            offered.passed_over,
            (
                said.undo_last_stands_why.format(reason=aside),
                said.undo_passes_over.format(line=heading_of(older), reason=aside),
            ),
        )

    def test_the_day_count_changed_since_is_left(self):
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        type(self.expedition).objects.filter(pk=self.expedition.pk).update(
            days_in_wilderness=5
        )
        self.assert_changed_since()
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.days_in_wilderness, 5)

    def test_a_figure_removed_since_keeps_nothing_to_put_back(self):
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=5
        )
        keeping_nothing(
            encounters.remove_figure(self.expedition.pk, self.game_master, self.wolf.pk)
        )
        self.assert_changed_since()

    def test_a_member_gone_since_is_not_set_back(self):
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=3
        )
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        self.assert_changed_since()

    def test_a_member_s_pools_set_are_set_back(self):
        event = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=3, body=4
        )
        self.assert_undone(event)
        self.assertEqual(self.damage(), (0, 0))

    def test_a_member_s_pools_changed_elsewhere_since_are_left(self):
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=3
        )
        Character.objects.filter(pk=self.kael.pk).update(body_damage=2)
        taken = self.damage()
        self.assert_changed_since()
        self.assertEqual(self.damage(), taken)

    def test_the_day_count_is_set_back(self):
        event = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assert_undone(event)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.days_in_wilderness, 0)

    def test_a_monster_s_pools_set_are_set_back_while_they_stand_as_left(self):
        event = encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=5
        )
        self.assert_undone(event)
        self.wolf.refresh_from_db()
        self.assertEqual(self.wolf.fatigue_damage, 0)
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=5
        )
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(body_damage=3)
        self.assert_changed_since()

    def test_a_figure_varied_and_one_refined_get_their_stat_block_back(self):
        """A line the Vary control wrote, which is gone (#598), is still read
        and undone."""
        before = dict(self.wolf.stats)
        varied = line_of_a_vary(
            self.wolf, self.game_master, {**before, STOPS: before[STOPS] + 3}
        )
        self.assert_undone(varied)
        self.wolf.refresh_from_db()
        self.assertEqual(self.wolf.stats, before)

        refined = refine.refine_figure(
            self.expedition.pk,
            self.game_master,
            self.wolf.pk,
            {WAS: block_mark(before), STOPS: before[STOPS] + 2},
        )
        assert refined is not None
        self.assert_undone(refined)
        self.wolf.refresh_from_db()
        self.assertEqual(self.wolf.stats, before)

        refine.refine_figure(
            self.expedition.pk,
            self.game_master,
            self.wolf.pk,
            {WAS: block_mark(before), STOPS: before[STOPS] + 2},
        )
        changed = {**before, STOPS: before[STOPS] + 5}
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(stats=changed)
        self.assert_changed_since()

    def test_what_the_canon_s_tables_rolled_for_a_person_is_put_back(self):
        page = person_tables.person_tables_page()
        if page is None:
            self.skipTest("the loaded canon has no tables for a person met")
        guard = self.a_person("guard")
        first = person_tables.roll_person_tables(
            self.expedition.pk, self.game_master, guard.pk
        )
        guard.refresh_from_db()
        kept = guard.person_tables
        second = person_tables.roll_person_tables(
            self.expedition.pk, self.game_master, guard.pk
        )
        self.assert_undone(second)
        guard.refresh_from_db()
        self.assertEqual(guard.person_tables, kept)
        self.assert_undone(first)
        guard.refresh_from_db()
        self.assertIsNone(guard.person_tables)

    def test_an_encounter_stood_is_taken_back_with_everything_it_stood(self):
        added = encounters.add_people(
            self.expedition.pk, self.game_master, calling="guard", count=2
        )
        characters = list(
            ExpeditionFigure.objects.filter(
                pk__in=added.payload[PAYLOAD_FIGURES]
            ).values_list("character_id", flat=True)
        )
        pair(
            self.expedition.pk,
            self.wolf_ref,
            figure_ref(added.payload[PAYLOAD_FIGURES][0]),
        )
        self.assert_undone(added)
        self.assertFalse(
            Encounter.objects.filter(pk=added.payload[PAYLOAD_ENCOUNTER]).exists()
        )
        self.assertFalse(
            ExpeditionFigure.objects.filter(
                pk__in=added.payload[PAYLOAD_FIGURES]
            ).exists()
        )
        # Its people's characters, nobody's since, are retired as a figure
        # removed retires one; and the pairing went with the figure.
        self.assertEqual(
            Character.objects.filter(pk__in=characters, is_deleted=True).count(), 2
        )
        self.assertEqual(Pairing.objects.count(), 1)

    def test_an_encounter_taken_back_closes_its_people_s_fights_first(self):
        """A person hurt here has a fight open. Their encounter taken back,
        the fight's line is written while their character is there to take
        it, before the character is retired."""
        added = encounters.add_people(
            self.expedition.pk, self.game_master, calling="guard", count=1
        )
        guard = ExpeditionFigure.objects.get(pk=added.payload[PAYLOAD_FIGURES][0])
        character = Character.objects.get(pk=guard.character_id)
        at_guard = pair(self.expedition.pk, self.wolf_ref, figure_ref(guard.pk))
        blow = self.act(A_BLOW, at_guard)
        self.assertIsNotNone(Seat.objects.get(figure=guard).started_pools)
        # The blow stands (say its undo was set aside): Undo goes on to the
        # line that stood the guard.
        ExpeditionEvent.objects.filter(pk=blow.pk).update(undoable=False)

        line = self.undo()

        self.assertEqual(line.payload[PAYLOAD_UNDONE], added.sequence)
        character.refresh_from_db()
        self.assertTrue(character.is_deleted)
        self.assertEqual(len(self.fight_lines(character)), 1)
        self.assertFalse(ExpeditionFigure.objects.filter(pk=guard.pk).exists())

    def test_a_rolled_encounter_and_a_beast_added_are_taken_back_too(self):
        rolled = encounters.roll_encounter(
            self.expedition.pk, self.game_master, TERRAINS[0]
        )
        self.assert_undone(rolled)
        self.assertFalse(
            Encounter.objects.filter(pk=rolled.payload[PAYLOAD_ENCOUNTER]).exists()
        )
        # Then the wolf this test class stood, pairing and all.
        candidate, _why = next_undo(self.expedition)
        assert candidate is not None
        self.assertEqual(candidate.kind, KIND_BEASTS_ADDED)
        self.undo()
        self.assertEqual(ExpeditionFigure.objects.count(), 0)
        self.assertEqual(Pairing.objects.count(), 0)
        self.assertEqual(self.kinds()[0], KIND_STARTED)

    def test_an_encounter_cleared_since_is_not_taken_back(self):
        added = encounters.add_beasts(
            self.expedition.pk, self.game_master, name=self.wolf.species, count=1
        )
        keeping_nothing(
            encounters.clear_encounter(
                self.expedition.pk, self.game_master, added.payload[PAYLOAD_ENCOUNTER]
            )
        )
        self.assert_changed_since()

    def test_a_player_undoes_nothing(self):
        from django.core.exceptions import PermissionDenied

        self.act(A_BLOW)
        taken = self.damage()
        with self.assertRaises(PermissionDenied):
            undo.undo(self.expedition.pk, self.player, 0)
        self.assertEqual(self.damage(), taken)
