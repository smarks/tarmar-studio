"""The dice thrown for an action nobody has taken yet, and Undo
(tarmar-studio #592 and #594).

They are no entry of the log. They go back with the table they were thrown at,
so that a change taken back leaves none of a state that is gone, and the same
change made again throws no other dice for the same action.
"""

from collections.abc import Callable

from expeditions import action_due, combat, encounters, services, workbench
from expeditions.combat import figure_ref
from expeditions.kept import KEPT_DICE
from expeditions.models import KIND_FIGHT_CLOSED, ActionDue, ExpeditionEvent, Seat
from expeditions.seating import DEFENDING

from .test_resolve import Named
from .test_undo_turn import UndoTurnTestCase
from .test_workbench_resolve import DAMAGE_FACE

#: Another face of the damage die than the one first thrown.
OTHER_DAMAGE_FACE = DAMAGE_FACE + 1


class DiceDueTestCase(UndoTurnTestCase):
    def throws(
        self, actor: str = "", target: str = "", damage: int = DAMAGE_FACE
    ) -> tuple[object, ...]:
        """An attack chosen, Kael's at the wolf unless told otherwise, and its
        dice thrown if it has none: what the panel shows of them."""
        actor, target = actor or self.kael_ref, target or self.wolf_ref
        self.choose(actor=actor)
        letter = self.the_attack(self.choose(actor=actor, target=target)).letter
        for response in ("", workbench.RESPONSE_NONE):
            self.choose(actor=actor, target=target, letter=letter, response=response)
        thrown = action_due.throw(
            self.expedition.pk,
            self.game_master,
            roller=Named((self.hit(),), (damage,)),
        )
        assert thrown is not None
        return (thrown.key, *[(row.slot, row.total) for row in thrown.rows])

    def due(self) -> list[tuple[str, str, dict[str, object]]]:
        """Whose dice are waiting, at whom, and what they came to."""
        return [
            (due.actor, due.target, due.rolls)
            for due in ActionDue.objects.order_by("key")
        ]

    def begins(self) -> ExpeditionEvent:
        """The turn ended, whoever has not acted, and the next one's initiative in."""
        begun = self.end_turn()
        self.roll_initiative_as_shown()
        return begun

    def goes_back_through(self, line: ExpeditionEvent) -> None:
        """Undo, pressed until a line has been taken back."""
        while line.undone_at is None:
            self.undo()
            line.refresh_from_db()


class ATurnTest(DiceDueTestCase):
    def test_the_turn_before_has_its_dice_again_and_none_of_the_later_one_s(
        self,
    ) -> None:
        thrown, before = self.throws(), self.due()
        begun = self.begins()
        self.assertEqual(self.due(), [])
        self.throws(damage=OTHER_DAMAGE_FACE)
        self.goes_back_through(begun)
        self.assertEqual(self.due(), before)
        self.assertEqual(self.throws(damage=OTHER_DAMAGE_FACE), thrown)

    def test_begun_again_it_has_the_dice_it_had(self) -> None:
        self.throws()
        for _again in range(2):
            begun = self.begins()
            thrown = self.throws()
            before = self.due()
            self.goes_back_through(begun)
            self.begins()
            self.assertEqual(self.due(), before)
            self.assertEqual(self.throws(damage=OTHER_DAMAGE_FACE), thrown)

    def test_two_turns_taken_back_and_begun_again_have_each_their_own(self) -> None:
        dice = {}
        first = self.begins()
        dice[1] = self.throws()
        self.begins()
        dice[2] = self.throws(damage=OTHER_DAMAGE_FACE)
        self.goes_back_through(first)
        for turn in (1, 2):
            self.begins()
            self.assertEqual(self.turn(), turn)
            self.assertEqual(self.throws(damage=DAMAGE_FACE + 2), dice[turn])

    def test_those_of_one_who_left_since_do_not_come_back(self) -> None:
        begun = self.begins()
        self.throws()
        self.throws(self.mira_ref)
        self.goes_back_through(begun)
        services.remove_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.end_turn()
        self.assertEqual([due[0] for due in self.due()], [self.mira_ref])

    def test_a_later_fight_has_dice_of_its_own(self) -> None:
        """A turn taken back in a fight that is over is no turn of this one."""
        begun = self.begins()
        self.throws()
        self.goes_back_through(begun)
        combat.end_combat(self.expedition.pk, self.game_master)
        self.begins()
        self.assertEqual(self.due(), [])


class CombatEndedTest(DiceDueTestCase):
    def ends(self) -> ExpeditionEvent:
        line = combat.end_combat(self.expedition.pk, self.game_master)
        assert line is not None
        return line

    def test_the_fight_has_its_dice_again_and_none_thrown_since(self) -> None:
        self.begins()
        thrown, before = self.throws(), self.due()
        line = self.ends()
        self.assertEqual(self.due(), [])
        self.throws(damage=OTHER_DAMAGE_FACE)
        self.goes_back_through(line)
        self.assertEqual(self.due(), before)
        self.assertEqual(self.throws(damage=OTHER_DAMAGE_FACE), thrown)

    def test_ended_again_the_table_has_the_dice_it_had(self) -> None:
        self.begins()
        line = self.ends()
        thrown, before = self.throws(), self.due()
        self.goes_back_through(line)
        line.refresh_from_db()
        self.assertEqual(len(line.payload[KEPT_DICE]), 1)
        self.assertEqual(self.due(), [])
        self.ends()
        self.assertEqual(self.due(), before)
        self.assertEqual(self.throws(damage=OTHER_DAMAGE_FACE), thrown)


class SomebodyLeavesTest(DiceDueTestCase):
    def test_whoever_is_put_back_has_theirs_and_those_at_them(self) -> None:
        (mate,) = self.stand()
        mate_ref = figure_ref(mate.pk)
        ways: tuple[tuple[str, Callable[[], object]], ...] = (
            (
                "figure",
                lambda: encounters.remove_figure(
                    self.expedition.pk, self.game_master, mate.pk
                ),
            ),
            (
                "encounter",
                lambda: encounters.clear_encounter(
                    self.expedition.pk, self.game_master, mate.encounter_id
                ),
            ),
            (
                "member",
                lambda: services.remove_member(
                    self.expedition.pk, self.game_master, self.kael.pk
                ),
            ),
        )
        self.throws(self.kael_ref, mate_ref)
        self.throws(self.mira_ref, self.wolf_ref)
        before = self.due()
        self.assertEqual(len(before), 2)
        for way, leaves in ways:
            with self.subTest(way=way):
                leaves()
                self.assertEqual([due[0] for due in self.due()], [self.mira_ref])
                self.undo()
                self.assertEqual(self.due(), before)

    def test_one_who_left_on_another_page_with_dice_and_no_seat(self) -> None:
        """The next change here lets the dice go, though no seat of theirs is
        there to say they left."""
        self.throws()
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.party.memberships.filter(character=self.kael).delete()
        self.takes(self.wolf_ref, DEFENDING)
        self.assertEqual(self.due(), [])

    def test_the_fight_of_one_who_left_comes_back_with_their_dice(self) -> None:
        self.strike(self.wolf_ref, self.kael_ref)
        self.throws()
        before = self.due()
        self.party.memberships.filter(character=self.kael).delete()
        self.takes(self.mira_ref, DEFENDING)
        self.assertEqual(self.due(), [])
        self.goes_back_through(
            self.expedition.events.get(kind=KIND_FIGHT_CLOSED),
        )
        self.assertEqual(self.due(), before)
