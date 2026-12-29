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
    encounters,
    free_options,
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
    EVENT_KINDS,
    HELD_FOR_UNDO,
    KIND_ACTION,
    KIND_BEASTS_ADDED,
    KIND_CHARACTER_CREATED,
    KIND_COMBAT_ENDED,
    KIND_DAYS,
    KIND_DEATH,
    KIND_FIGHT_CLOSED,
    KIND_LEFT_TABLE,
    KIND_PARTY_CHOSEN,
    KIND_PERSON_TABLES_ROLLED,
    KIND_STARTED,
    KIND_TURN,
    KIND_UNDONE,
    REPORTS,
    UNDOABLE_KINDS,
    Encounter,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.payload_keys import KEPT
from expeditions.refine import WAS
from expeditions.seating import LAST_SHOT_SPENT, OFF_BALANCE, PRONE
from expeditions.services import PAYLOAD_CLOSED, ExpeditionRefusal
from expeditions.undo import PAYLOAD_UNDONE, next_undo
from expeditions.wording import words
from parties.models import Party, seat_character

from .helpers import (
    LiveBoard,
    do_freely,
    keeping_nothing,
    line_of_a_vary,
    pair,
    press_undo,
    roll_member_save,
    set_stance,
    stopped_by_the_dead,
    survival_save_showing,
)
from .older_release import set_damage_the_old_way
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
        Seat.objects.filter(figure=self.wolf).update(
            table_state={OFF_BALANCE: True, PRONE: True}
        )
        line = self.undo()
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, {PRONE: True})
        self.assertEqual(line.lines, [words().log.undo_action_new_dice])

    def test_a_field_changed_again_since_is_left_and_the_undo_says_so(self):
        """The wolf defends through the engine's own option, and holds another
        stance by the time the option is undone: the undo finds nothing of its
        own left to take back, and says so."""
        defended = self.act([], letter="k")
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {combat.DEFENDING: True}
        )
        Seat.objects.filter(figure=self.wolf).update(table_state={combat.DODGING: True})
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], defended.sequence)
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {combat.DODGING: True}
        )
        self.assertEqual(
            line.lines,
            [words().log.undo_left_table.format(name=self.wolf.display_name)],
        )

    def test_a_weapon_dropped_and_picked_up_goes_back_a_press_at_a_time(self):
        guard = self.a_person("guard")
        at_kael = pair(self.expedition.pk, figure_ref(guard.pk), self.kael_ref)
        dropped = self.act(A_FUMBLE_DROPPING, at_kael)
        seat = Seat.objects.get(figure=guard)
        on_the_ground = (seat.table_state, seat.ground_weapons)
        self.assertEqual(len(seat.ground_weapons), 1)
        picked_up = self.act([], at_kael, letter="q")
        seat.refresh_from_db()
        self.assertEqual(seat.ground_weapons, [])
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], picked_up.sequence)
        seat.refresh_from_db()
        self.assertEqual((seat.table_state, seat.ground_weapons), on_the_ground)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], dropped.sequence)
        seat.refresh_from_db()
        self.assertEqual((seat.table_state, seat.ground_weapons), ({}, []))

    def test_a_weapon_on_the_ground_changed_since_is_left_and_said(self):
        guard = self.a_person("guard")
        at_kael = pair(self.expedition.pk, figure_ref(guard.pk), self.kael_ref)
        dropped = self.act(A_FUMBLE_DROPPING, at_kael)
        seat = Seat.objects.get(figure=guard)
        changed = [{**seat.ground_weapons[0], "stressed": True}]
        Seat.objects.filter(pk=seat.pk).update(ground_weapons=changed)
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], dropped.sequence)
        self.assertIn(
            words().log.undo_left_table.format(name=guard.display_name), line.lines
        )
        seat.refresh_from_db()
        self.assertEqual(seat.ground_weapons, changed)

    def test_the_undo_s_line_gives_the_pools_as_they_now_stand(self):
        self.act(A_BLOW)
        line = self.undo()
        fatigue, body = self.kael_s_pools()
        self.assertEqual(
            line.lines,
            [
                words().log.undo_pools_now.format(
                    name="Kael", fatigue=fatigue, body=body
                ),
                words().log.undo_action_new_dice,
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
                ),
                words().log.undo_action_new_dice,
            ],
        )

    def test_a_monster_gone_since_is_handed_nothing_and_the_rest_is_undone(self):
        (mate,) = self.stand()
        pairing = pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk))
        self.act(A_FUMBLE_OFF_BALANCE, pairing)
        blow = self.act(A_BLOW, pairing)
        ExpeditionFigure.objects.filter(pk=mate.pk).delete()
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], blow.sequence)
        self.assertEqual(line.lines, [words().log.undo_action_new_dice])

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
        of: Undo stops at the blow until they are revived."""
        event = self.act(A_BLOW)
        taken = self.damage()
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        self.assert_undo_stops(event, stopped_by_the_dead("Kael"))
        self.assertEqual(self.damage(), taken)
        services.revive_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], event.sequence)
        self.assertEqual(self.damage(), (0, 0))

    def test_undo_stops_at_a_blow_at_a_person_whose_character_is_gone(self):
        guard = self.a_person("guard")
        at_guard = pair(self.expedition.pk, self.wolf_ref, figure_ref(guard.pk))
        event = self.act(A_BLOW, at_guard)
        Character.objects.filter(pk=guard.character_id).update(is_deleted=True)
        self.assert_undo_stops(event, words().refusals.undo_changed_since)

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
        self.assert_undo_stops(event, stopped_by_the_dead(guard.display_name))
        self.assertEqual(self.damage(), taken)
        self.assertEqual(Seat.objects.get(pk=seat.pk).table_state, {OFF_BALANCE: True})

    def test_nor_to_one_on_a_live_board(self):
        event = self.act(A_BLOW)
        taken = self.damage()
        self.on_a_live_board(self.kael)
        self.assert_undo_stops(event, self.refusal_of("Kael"))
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
        self.nothing_to_undo()
        first = self.expedition.events.get(sequence=1)
        ExpeditionEvent.objects.filter(pk=first.pk).update(
            kind=KIND_DAYS, undone_at=None, payload={"before": 0, "after": 0}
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


class TheLastEntryTest(FightTestCase):
    """Undo means the newest line not undone, and never one further back."""

    def test_every_kind_is_a_step_or_a_report_and_none_is_both(self):
        """A kind added is one or the other, on purpose: a line that is neither
        would be passed over in silence."""
        self.assertEqual(UNDOABLE_KINDS | REPORTS, set(EVENT_KINDS))
        self.assertEqual(UNDOABLE_KINDS & REPORTS, set())
        self.assertEqual(set(undo._UNDO), set(UNDOABLE_KINDS))
        self.assertLessEqual(set(HELD_FOR_UNDO), UNDOABLE_KINDS)

    def test_a_line_that_only_reports_is_no_entry(self):
        blow = self.act(A_BLOW)
        for number, kind in enumerate(sorted(REPORTS), start=1):
            ExpeditionEvent.objects.create(
                expedition=self.expedition,
                sequence=blow.sequence + number,
                kind=kind,
                message=kind,
            )
            with self.subTest(kind=kind):
                self.assertEqual(next_undo(self.expedition), (blow, ""))

    def test_an_old_line_stops_undo_at_itself_whatever_it_is_about(self):
        """A fight's end from before its line kept what it took: nothing older
        is offered, not even a blow between two it never touched."""
        (mate,) = self.stand()
        self.act(A_BLOW, pair(self.expedition.pk, self.wolf_ref, figure_ref(mate.pk)))
        ended = combat.end_combat(self.expedition.pk, self.game_master)
        assert ended is not None
        ended = keeping_nothing(ended)
        self.assert_undo_stops(ended, words().refusals.undo_not_held)
        # What is done from now on can still be taken back.
        day = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], day.sequence)
        self.assert_undo_stops(ended, words().refusals.undo_not_held)

    def test_so_does_one_that_closed_a_fight_and_did_not_keep_it(self):
        """A survival save from before #592, whose kind Undo took back then."""
        self.act(A_BLOW)
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.kael.pools()[0] * 2
        )
        with survival_save_showing(1, 1, 1):
            save = roll_member_save(self.expedition.pk, self.game_master, self.kael.pk)
        self.assertEqual(save.payload[PAYLOAD_CLOSED], [self.kael.pk])
        del save.payload[KEPT]
        save.save(update_fields=["payload"])
        self.assert_undo_stops(save, words().refusals.undo_not_held)

    def test_the_column_does_not_decide(self):
        """A line the release before had set aside is whole, and goes back."""
        blow = self.act(A_BLOW)
        ExpeditionEvent.objects.filter(pk=blow.pk).update(undoable=False)
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], blow.sequence)

    def test_with_nothing_to_undo_it_says_so(self):
        self.nothing_to_undo()
        self.assertEqual(next_undo(self.expedition), (None, ""))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_nothing)


class UndoEveryKindTest(FightTestCase):
    """Each kind of line the dashboard marks as one that can be undone."""

    def assert_undone(self, event: ExpeditionEvent) -> None:
        self.expedition.refresh_from_db()
        self.assertEqual(next_undo(self.expedition), (event, ""))
        line = self.undo()
        self.assertEqual(line.payload[PAYLOAD_UNDONE], event.sequence)

    def assert_changed_since(self) -> None:
        """Undo stops at the last entry, since what it changed has changed."""
        line, _why = next_undo(self.expedition)
        assert line is not None
        self.assert_undo_stops(line, words().refusals.undo_changed_since)

    def assert_gone(self) -> None:
        """Undo stops at the last entry, since what it changed is gone."""
        line, _why = next_undo(self.expedition)
        assert line is not None
        self.assert_undo_stops(line, words().refusals.undo_gone)

    def kael_made_ready(self) -> ExpeditionEvent:
        """Kael's last shot spent, and the Game Master's word giving it back."""
        seat = Seat.objects.get(expedition=self.expedition, member=self.kael)
        seat.table_state = {**seat.table_state, LAST_SHOT_SPENT: True}
        seat.save()
        return do_freely(
            self.expedition.pk,
            self.game_master,
            combat.member_ref(self.kael.pk),
            free_options.READY_AGAIN,
        )

    def damage_set_by_hand(self, missed: ExpeditionEvent) -> ExpeditionEvent:
        """A blow that missed, set to take 1 Fatigue by the release before."""
        return set_damage_the_old_way(
            self.expedition.pk, self.game_master, missed, (1, 0)
        )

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
            set_stance(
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
        # And the place let go of another, who only went down.
        rook = create_character(self.player, name="Rook")
        seat_character(self.party, rook.pk, by=self.player)
        rook_ref = combat.member_ref(rook.pk)
        set_stance(self.expedition.pk, self.game_master, rook_ref, PRONE, True)
        self.party.memberships.filter(character__in=(tarn, rook)).delete()
        ended = combat.end_combat(self.expedition.pk, self.game_master)
        made += [
            *self.expedition.events.filter(
                kind__in=(KIND_FIGHT_CLOSED, KIND_LEFT_TABLE)
            ),
            ended,
        ]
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
            set(undo._UNDO)
            - undo.STOOD_FIGURES
            # A death, of one press too, stops first (test_deaths).
            - {KIND_CHARACTER_CREATED, KIND_TURN, KIND_DEATH}
        )
        self.assertLessEqual(set(lines), one_press)
        self.assertLessEqual(one_press - set(lines), {KIND_PERSON_TABLES_ROLLED})
        # Taken back in their order, down to the first of them.
        reached: set[str] = set()
        while KIND_PARTY_CHOSEN not in reached:
            offered = undo.offer(Expedition.objects.get(pk=self.expedition.pk))
            assert offered.event is not None
            kind = offered.event.kind
            with self.subTest(kind=kind):
                self.assertEqual(offered.why_not, "")
                self.assertEqual(offered.question == "", kind in one_press)
            self.assertEqual(
                self.undo().payload[PAYLOAD_UNDONE], offered.event.sequence
            )
            reached.add(kind)
        self.assertLessEqual(set(lines), reached)
        self.nothing_to_undo()
        # The party chosen has just been taken back.
        Expedition.objects.filter(pk=self.expedition.pk).update(party=self.party)

        created = new_character.create_character(self.expedition.pk, self.game_master)
        offered = undo.offer(self.expedition)
        self.assertEqual((offered.event, offered.why_not), (created, ""))
        self.assertTrue(offered.question)
        self.nothing_to_undo()

        # Asked first: each kind that stood figures, naming the line and how
        # many of its figures still stand.
        beasts = encounters.add_beasts(
            self.expedition.pk, self.game_master, name=self.wolf.species, count=3
        )
        ExpeditionFigure.objects.filter(pk=beasts.payload[PAYLOAD_FIGURES][0]).delete()
        self.assertEqual(
            undo.offer(self.expedition),
            undo.Offer(
                beasts,
                heading_of(beasts),
                question=said.undo_stood_confirm.format(line=beasts.message, count=2),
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

    def test_with_nothing_to_undo_or_undo_stopped_nothing_is_asked(self):
        beasts = encounters.add_beasts(
            self.expedition.pk, self.game_master, name=self.wolf.species, count=2
        )
        Encounter.objects.filter(pk=beasts.payload[PAYLOAD_ENCOUNTER]).update(
            cleared_at=timezone.now()
        )
        self.assert_undo_stops(beasts, words().refusals.undo_gone)
        self.nothing_to_undo()
        self.assertEqual(undo.offer(self.expedition), undo.Offer(None))

    def test_undo_goes_on_once_what_was_changed_is_put_back(self):
        """The record set back where it was changed: the same line goes."""
        line = encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=3
        )
        self.wolf.refresh_from_db()
        left = self.wolf.fatigue_damage
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(fatigue_damage=0)
        self.assert_changed_since()
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(fatigue_damage=left)
        self.assert_undone(line)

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
        self.wolf.delete()
        self.assert_gone()

    def test_a_member_gone_since_is_not_set_back(self):
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=3
        )
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        # Deleted, they can be restored; with the record gone, not.
        self.assert_changed_since()
        Character.objects.filter(pk=self.kael.pk).delete()
        self.assert_gone()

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
        # Marked as taken back with the fight left open, which no undo does.
        ExpeditionEvent.objects.filter(pk=blow.pk).update(undone_at=timezone.now())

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
        Encounter.objects.filter(pk=added.payload[PAYLOAD_ENCOUNTER]).update(
            cleared_at=timezone.now()
        )
        self.assert_gone()

    def test_a_player_undoes_nothing(self):
        from django.core.exceptions import PermissionDenied

        self.act(A_BLOW)
        taken = self.damage()
        with self.assertRaises(PermissionDenied):
            undo.undo(self.expedition.pk, self.player, 0)
        self.assertEqual(self.damage(), taken)
