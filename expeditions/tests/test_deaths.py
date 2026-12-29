"""Undo at a death (tarmar-studio #592): it stops there and names Revive, which
takes the death back, and then goes on past it."""

from django.db import transaction

from characters import services as character_services
from characters.models import Character
from expeditions import combat, damage_set, days, falls, services
from expeditions.models import (
    KIND_DEATH,
    ExpeditionEvent,
    ExpeditionFigure,
    Seat,
)
from expeditions.payload_keys import KEPT
from expeditions.seating import figure_ref, member_ref
from expeditions.services import PAYLOAD_CLOSED, PAYLOAD_REOPENED
from expeditions.wording import words
from parties.models import seat_character

from .helpers import begin_next_turn, pair, roll_fighter_save, survival_save_showing
from .test_close_and_undo import A_BLOW
from .test_kept import KeptTestCase


class DeathTestCase(KeptTestCase):
    def wolf_now(self) -> ExpeditionFigure:
        return ExpeditionFigure.objects.get(pk=self.wolf.pk)

    def mark_dead(self, fighter: str) -> ExpeditionEvent:
        return falls.mark_dead(self.expedition.pk, self.game_master, fighter, "a fall")

    def revive(self, fighter: str) -> ExpeditionEvent:
        return falls.revive(self.expedition.pk, self.game_master, fighter)

    def fails_the_save(self, fighter: str) -> ExpeditionEvent:
        with survival_save_showing(6, 6, 6):
            return roll_fighter_save(self.expedition.pk, self.game_master, fighter)

    def kael_dying(self) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.kael.pools()[0] * 2
        )

    def started(self) -> object:
        return Seat.objects.get(member=self.kael).started_pools

    def assert_stops_at_death(self, line: ExpeditionEvent, name: str) -> None:
        self.assert_undo_stops(line, words().refusals.undo_dead.format(name=name))

    def assert_undone(self, line: ExpeditionEvent, undone: bool) -> None:
        line.refresh_from_db()
        self.assertEqual(line.undone_at is not None, undone)


class ADeathMarkedTest(DeathTestCase):
    def test_undo_stops_until_revive_and_then_takes_the_line_before(self) -> None:
        guard = self.a_person("guard")
        for fighter, name in (
            (self.kael_ref, "Kael"),
            (figure_ref(guard.pk), guard.display_name),
            (self.wolf_ref, self.wolf.display_name),
        ):
            with self.subTest(name=name):
                day = self.a_day()
                death = self.mark_dead(fighter)
                self.assert_stops_at_death(death, name)
                self.assert_undone(day, False)
                self.revive(fighter)
                self.assert_undone(death, True)
                self.assert_undoes(day)

    def a_day(self) -> ExpeditionEvent:
        return days.step_days(self.expedition.pk, self.game_master, 1, **self.shown())

    def test_revive_opens_the_fight_the_death_closed(self) -> None:
        """So the blow before it is handed back, and one line stands of the
        fight when it ends."""
        blow = self.act(A_BLOW)
        started = self.started()
        self.assertIsNotNone(started)
        death = self.mark_dead(self.kael_ref)
        self.assertIsNone(self.started())
        self.revive(self.kael_ref)
        self.assertEqual(self.started(), started)
        death.refresh_from_db()
        self.assertEqual(death.payload[PAYLOAD_REOPENED], [self.kael.pk])
        self.assertIn(
            words().log.fight_open_again.format(expedition=self.expedition.name),
            [entry.get("new") for entry in self.history()],
        )
        self.assert_undoes(blow)
        self.assertEqual(self.damage(), (0, 0))

    def test_a_member_revived_by_the_party_s_own_control_is_as_any(self) -> None:
        blow = self.act(A_BLOW)
        death = services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, cause="a fall"
        )
        services.revive_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assert_undone(death, True)
        self.assertIsNotNone(self.started())
        self.assert_undoes(blow)

    def test_dead_twice_each_revive_takes_its_own_death(self) -> None:
        for _time in range(2):
            death = self.mark_dead(self.wolf_ref)
            self.revive(self.wolf_ref)
            self.assert_undone(death, True)
        self.assertFalse(
            self.expedition.events.filter(
                kind=KIND_DEATH, undone_at__isnull=True
            ).exists()
        )

    def test_another_s_death_is_not_taken_back(self) -> None:
        (mate,) = self.stand()
        of_mate = self.mark_dead(figure_ref(mate.pk))
        of_wolf = self.mark_dead(self.wolf_ref)
        self.revive(figure_ref(mate.pk))
        self.assert_undone(of_mate, True)
        self.assert_undone(of_wolf, False)
        self.assert_stops_at_death(of_wolf, self.wolf.display_name)

    def test_revived_on_their_own_sheet_the_line_is_the_next_step(self) -> None:
        """The dashboard is not told: Undo takes the death's line back itself,
        with the fight it closed."""
        blow = self.act(A_BLOW)
        started = self.started()
        death = self.mark_dead(self.kael_ref)
        character_services.revive(self.kael.pk, actor=self.game_master)
        self.assertIsNone(self.started())
        self.assert_undoes(death)
        self.assertEqual(self.started(), started)
        self.assert_undoes(blow)

    def test_revived_while_their_place_is_gone_the_line_waits_for_it(self) -> None:
        blow = self.act(A_BLOW)
        death = self.mark_dead(self.kael_ref)
        removed = services.remove_member(
            self.expedition.pk, self.game_master, self.kael.pk
        )
        seat_character(self.party, self.kael.pk, by=self.player)
        services.revive_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assert_undone(death, False)
        # Off the party's page again, as the removal left him.
        self.party.memberships.filter(character=self.kael).delete()
        for line in (removed, death):
            self.assert_undoes(line)
        self.assertIsNotNone(self.started())
        self.assert_undoes(blow)
        self.assertEqual(self.damage(), (0, 0))

    def test_an_old_death_that_kept_no_fight_stops_undo(self) -> None:
        self.act(A_BLOW)
        death = self.mark_dead(self.kael_ref)
        self.assertEqual(death.payload[PAYLOAD_CLOSED], [self.kael.pk])
        del death.payload[KEPT]
        death.save(update_fields=["payload"])
        self.revive(self.kael_ref)
        self.assert_undo_stops(death, words().refusals.undo_not_held)

    def test_an_old_death_that_closed_none_is_taken_back(self) -> None:
        death = self.mark_dead(self.wolf_ref)
        death.payload.pop(KEPT, None)
        death.save(update_fields=["payload"])
        self.revive(self.wolf_ref)
        self.assert_undone(death, True)

    def test_an_older_death_is_not_the_one_revived(self) -> None:
        """Revived on their sheet, they fought on, and died there: the line of
        the first death is not of this one."""
        death = self.mark_dead(self.kael_ref)
        character_services.revive(self.kael.pk, actor=self.game_master)
        blow = self.act(A_BLOW)
        Character.objects.filter(pk=self.kael.pk).update(is_alive=False)
        self.revive(self.kael_ref)
        self.assert_undone(death, False)
        self.assert_undoes(blow)
        self.assert_undoes(death)


class AFailedSaveTest(DeathTestCase):
    def test_revived_the_save_goes_back_next_and_is_owed_again(self) -> None:
        blow = self.act(A_BLOW)
        started = self.started()
        hurt = self.damage()
        self.kael_dying()
        save = self.fails_the_save(self.kael_ref)
        self.assertIsNone(self.started())
        self.assert_stops_at_death(save, "Kael")
        self.revive(self.kael_ref)
        # The death is taken back; the save is on his record still.
        self.assertEqual(self.started(), started)
        self.assert_undone(save, False)
        self.assertTrue(Character.objects.get(pk=self.kael.pk).last_survival_save_pools)
        lines = len(self.fight_lines())
        self.assert_undoes(save)
        self.assertEqual(self.started(), started)
        self.assertEqual(len(self.fight_lines()), lines)
        self.assertEqual(
            Character.objects.get(pk=self.kael.pk).last_survival_save_pools, ""
        )
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=hurt[0])
        self.assert_undoes(blow)
        self.assertEqual(self.damage(), (0, 0))

    def test_revived_on_their_own_sheet_the_save_s_undo_opens_the_fight(self) -> None:
        """The dashboard's Revive had no part in it, so the save's own undo
        opens the fight the death closed."""
        self.act(A_BLOW)
        started = self.started()
        self.kael_dying()
        save = self.fails_the_save(self.kael_ref)
        character_services.revive(self.kael.pk, actor=self.game_master)
        self.assertIsNone(self.started())
        self.assert_undoes(save)
        self.assertEqual(self.started(), started)

    def the_wolf_struck(self) -> tuple[ExpeditionEvent, ExpeditionEvent]:
        """A blow at the wolf, and its damage set by hand to leave it dying."""
        blow = self.act(A_BLOW, pair(self.expedition.pk, self.kael_ref, self.wolf_ref))
        self.expedition.refresh_from_db()
        shown = damage_set.setting(self.expedition, blow)
        line = damage_set.set_damage(
            self.expedition.pk,
            self.game_master,
            blow.sequence,
            shown.seen,
            0,
            self.wolf.body_maximum * 2,
        )
        assert isinstance(line, ExpeditionEvent)
        return blow, line

    def test_a_wolf_dead_of_damage_set_by_hand_is_whole_again(self) -> None:
        """What a review found: the wolf left dead after its turn was undone.
        In the turn it was struck in, and in the next."""
        for turn_begun in (False, True):
            with self.subTest(turn_begun=turn_begun), transaction.atomic():
                unhurt = self.wolf_now()
                whole = (unhurt.fatigue_damage, unhurt.body_damage)
                blow, setting = self.the_wolf_struck()
                self.expedition.refresh_from_db()
                turns = (
                    [
                        begin_next_turn(
                            self.expedition.pk, self.game_master, self.expedition.turn
                        )
                    ]
                    if turn_begun
                    else []
                )
                save = self.fails_the_save(self.wolf_ref)
                self.assertTrue(self.wolf_now().is_dead)
                self.assert_stops_at_death(save, self.wolf.display_name)
                self.revive(self.wolf_ref)
                for line in (save, *turns, setting, blow):
                    self.assert_undoes(line)
                wolf = self.wolf_now()
                self.assertEqual(
                    (wolf.fatigue_damage, wolf.body_damage, wolf.is_dead),
                    (*whole, False),
                )
                transaction.set_rollback(True)


class ReviveIsNoStepTest(DeathTestCase):
    def test_a_revive_is_never_undone_and_mark_dead_puts_it_right(self) -> None:
        self.nothing_to_undo()
        self.mark_dead(self.wolf_ref)
        self.revive(self.wolf_ref)
        self.assertIsNone(self.shown_undo())
        again = self.mark_dead(self.wolf_ref)
        self.assert_stops_at_death(again, self.wolf.display_name)

    def test_after_the_end_of_combat_undo_comes_to_the_death_in_its_turn(self) -> None:
        self.act(
            A_BLOW, pair(self.expedition.pk, self.wolf_ref, member_ref(self.mira.pk))
        )
        death = self.mark_dead(self.kael_ref)
        ended = combat.end_combat(self.expedition.pk, self.game_master)
        assert ended is not None
        self.assert_undoes(ended)
        self.assert_stops_at_death(death, "Kael")
