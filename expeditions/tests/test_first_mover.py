"""Who is on the workbench by default (tarmar-studio #579), and who is asked
to roll for initiative (#580).

A Game Master who has chosen nobody finds the first to move there, on turn 0 as
on any other, once every roll the turn asks for is in; what he chose, cleared or
holds dice for stands. A fighter a live battle holds is asked for no roll and
keeps nobody waiting, and is asked once the battle lets them go.
"""

from typing import Any

from battle.models import Battle
from common.test_helpers import create_character
from expeditions import combat, due, encounters, initiative, workbench
from expeditions.models import (
    KIND_INITIATIVE_ROLLED,
    Expedition,
    RollDue,
    Workbench,
)
from expeditions.seating import DEFENDING, figure_ref, member_ref
from expeditions.services import ExpeditionRefusal
from parties.models import PartyMembership

from .helpers import LiveBoard, waits_for_initiative
from .test_resolve import Named
from .test_workbench_resolve import ResolveTestCase

#: Initiative dice, in the table's order (Kael, Mira, the wolf), that put
#: Mira first.
MIRA_FIRST = ((2,), (6,), (1,))


class FirstMoverTestCase(LiveBoard, ResolveTestCase):
    """Kael, Mira and the wolf at turn 0, no roll in and nobody chosen."""

    def fresh(self) -> Expedition:
        return Expedition.objects.get(pk=self.expedition.pk)

    def order(self) -> list[str]:
        """The turn's order as kept."""
        kept = initiative.of_turn(self.fresh()) or []
        return [entry[initiative.REF] for entry in kept]

    def actor(self, game_master: Any = None) -> str:
        """Who is on a workbench; the page and its draft agree."""
        whose = game_master or self.game_master
        read = workbench.reading(self.fresh(), whose)
        self.assertEqual(
            workbench.draft_of(self.fresh(), whose).actor or "", read.actor
        )
        return read.actor

    def set_totals(self, **totals: int) -> None:
        for name, total in totals.items():
            self.set_initiative_as_shown(getattr(self, f"{name}_ref"), total)

    def in_order(self) -> None:
        """Kael, then Mira, then the wolf, every roll in."""
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.set_totals(kael=50, mira=40, wolf=30)

    def the_wolf_falls(self) -> None:
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])

    def freed(self) -> None:
        Battle.objects.update(status=Battle.STATUS_FINISHED)


class ByDefaultTest(FirstMoverTestCase):
    def test_a_fight_just_set_up_is_on_the_first_to_move(self) -> None:
        self.assertEqual(self.fresh().turn, 0)
        self.assertEqual(self.actor(), "")
        self.assertEqual(self.read().unchosen_why_not, waits_for_initiative())
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.assertEqual(self.order()[0], self.mira_ref)
        self.assertEqual(self.actor(), self.mira_ref)
        # Read, and nothing written for it.
        self.assertFalse(Workbench.objects.exists())

    def test_nobody_is_until_the_last_roll_is_in(self) -> None:
        self.read()
        shown = self.initiative_shown()
        for ref in (self.mira_ref, self.kael_ref):
            due.accept_initiative(self.expedition.pk, self.game_master, shown[ref])
            self.assertEqual(self.actor(), "")
        due.accept_initiative(
            self.expedition.pk, self.game_master, shown[self.wolf_ref]
        )
        self.assertEqual(self.actor(), self.order()[0])

    def test_every_game_master_finds_them_there(self) -> None:
        self.in_order()
        another = self.create_dm(username="another-gm")
        self.assertEqual((self.actor(), self.actor(another)), (self.kael_ref,) * 2)

    def test_a_total_set_by_hand_moves_it(self) -> None:
        self.in_order()
        self.set_totals(wolf=60)
        self.assertEqual(self.actor(), self.wolf_ref)

    def test_one_who_has_acted_is_passed_over(self) -> None:
        self.in_order()
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, True
        )
        self.assertEqual(self.actor(), self.mira_ref)

    def test_the_first_who_falls_gives_way_and_comes_back(self) -> None:
        self.in_order()
        self.set_totals(wolf=60)
        self.the_wolf_falls()
        self.assertEqual(self.actor(), self.kael_ref)
        self.wolf.fatigue_damage = 0
        self.wolf.save(update_fields=["fatigue_damage"])
        self.assertEqual(self.actor(), self.wolf_ref)

    def test_one_who_joins_is_waited_for(self) -> None:
        self.in_order()
        (late,) = self.stand()
        self.assertEqual(self.actor(), "")
        self.assertEqual(self.read().unchosen_why_not, waits_for_initiative())
        self.roll_initiative_as_shown(Named((3,)))
        self.assertEqual(self.actor(), self.order()[0])
        self.set_initiative_as_shown(figure_ref(late.pk), 90)
        self.assertEqual(self.actor(), figure_ref(late.pk))

    def test_undo_of_the_rolls_leaves_nobody_until_they_are_in_again(self) -> None:
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.undo_the_turn_s_initiative()
        self.assertEqual(self.actor(), "")
        self.roll_initiative_as_shown(Named((6,), (1,), (1,)))
        self.assertEqual(self.order()[0], self.kael_ref)
        self.assertEqual(self.actor(), self.kael_ref)

    def test_the_next_fight_begins_the_same_way(self) -> None:
        self.in_order()
        self.choose(actor=self.wolf_ref)
        combat.end_combat(self.expedition.pk, self.game_master)
        self.assertEqual(self.actor(), "")
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.assertEqual(self.actor(), self.mira_ref)


class ChosenByHandTest(FirstMoverTestCase):
    def test_one_chosen_stays_whatever_becomes_of_the_rolls(self) -> None:
        self.choose(actor=self.wolf_ref)
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.assertEqual(self.actor(), self.wolf_ref)
        self.set_totals(kael=70)
        self.assertEqual(self.actor(), self.wolf_ref)
        self.stand()
        self.assertEqual(self.actor(), self.wolf_ref)

    def test_the_default_chosen_for_is_chosen(self) -> None:
        self.in_order()
        self.choose(target=self.wolf_ref)
        self.set_totals(mira=70)
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.kael_ref, self.wolf_ref))

    def test_a_workbench_cleared_stays_clear(self) -> None:
        self.in_order()
        self.choose(actor="")
        self.set_totals(mira=70)
        self.assertEqual(self.actor(), "")

    def test_dice_held_keep_their_actor(self) -> None:
        self.in_order()
        self.chosen()
        self.state(self.hit())
        actor = self.read().actor
        other = self.mira_ref if actor != self.mira_ref else self.kael_ref
        self.set_initiative_as_shown(other, 90)
        read = self.read()
        self.assertEqual(read.actor, actor)
        self.assertNotEqual(read.held, "")

    def test_one_chosen_who_falls_is_still_the_choice(self) -> None:
        self.in_order()
        self.choose(actor=self.wolf_ref)
        self.the_wolf_falls()
        self.assertEqual(self.read().actor, "")
        self.wolf.fatigue_damage = 0
        self.wolf.save(update_fields=["fatigue_damage"])
        self.assertEqual(self.actor(), self.wolf_ref)

    def test_one_chosen_who_leaves_gives_way_to_the_first(self) -> None:
        def the_member_goes() -> None:
            PartyMembership.objects.filter(character=self.mira).delete()

        def the_wolf_goes() -> None:
            encounters.remove_figure(self.expedition.pk, self.game_master, self.wolf.pk)

        self.stand()
        self.roll_initiative_as_shown()
        self.set_totals(kael=50, mira=40, wolf=30)
        for ref, goes in (
            (self.mira_ref, the_member_goes),
            (self.wolf_ref, the_wolf_goes),
        ):
            with self.subTest(ref=ref):
                self.choose(actor=ref)
                self.choose(actor=ref, target=self.kael_ref)
                goes()
                read = self.read()
                self.assertEqual((self.actor(), read.target), (self.kael_ref, ""))
                # The page just drawn is one a press is taken from.
                self.assertEqual(self.choose(actor=self.kael_ref).actor, self.kael_ref)


class HeldByABattleTest(FirstMoverTestCase):
    def asked(self) -> set[str]:
        return set(self.initiative_shown())

    def test_one_held_is_not_asked_and_the_others_do_not_wait(self) -> None:
        self.on_a_live_board(self.mira)
        self.assertEqual(self.asked(), {self.kael_ref, self.wolf_ref})
        # Accept all takes the two there are.
        self.roll_initiative_as_shown(Named((5,), (1,)))
        self.assertCountEqual(self.order(), [self.kael_ref, self.wolf_ref])
        read = self.read()
        self.assertEqual(read.unchosen_why_not, "")
        self.assertEqual(self.actor(), self.order()[0])

    def test_freed_they_are_asked_and_waited_for(self) -> None:
        self.on_a_live_board(self.mira)
        self.roll_initiative_as_shown(Named((5,), (1,)))
        self.freed()
        self.assertEqual(self.asked(), {self.mira_ref})
        self.assertEqual(self.actor(), "")
        self.assertEqual(self.read().unchosen_why_not, waits_for_initiative())
        self.roll_initiative_as_shown(Named((6,)))
        self.assertCountEqual(
            self.order(), [self.kael_ref, self.mira_ref, self.wolf_ref]
        )
        self.assertEqual(self.actor(), self.order()[0])

    def test_held_after_rolling_they_keep_their_roll_and_their_place(self) -> None:
        self.in_order()
        self.on_a_live_board(self.kael)
        self.assertEqual(self.asked(), set())
        self.assertEqual(self.order()[0], self.kael_ref)
        self.assertEqual(self.actor(), self.mira_ref)
        self.freed()
        self.assertEqual(self.asked(), set())
        self.assertEqual(self.order()[0], self.kael_ref)
        self.assertEqual(self.actor(), self.kael_ref)

    def test_with_one_side_held_there_is_no_fight_to_roll_for(self) -> None:
        self.on_a_live_board(self.kael, self.mira)
        self.assertEqual(self.asked(), set())
        self.assertFalse(RollDue.objects.exists())
        self.assertNotEqual(
            initiative.reading(
                self.fresh(), combat.seats_at_the_table(self.fresh())
            ).why_not,
            "",
        )
        self.freed()
        self.assertEqual(self.asked(), {self.kael_ref, self.mira_ref, self.wolf_ref})

    def test_the_end_of_the_turn_agrees(self) -> None:
        """Held, they hold the turn open no more than they are asked to roll,
        and End turn's question says they have not acted, never that they owe
        a roll; freed, they do both, and Next turn is refused."""
        self.on_a_live_board(self.mira)
        self.roll_initiative_as_shown(Named((5,), (1,)))
        standing = workbench.turn_standing(self.fresh())
        self.assertEqual(
            {card.ref for card in standing.to_act}, {self.kael_ref, self.wolf_ref}
        )
        self.assertEqual(standing.owing, ())
        self.assertEqual(
            [card.ref for card in standing.held_by_battles], [self.mira_ref]
        )
        self.assertIn("Mira", standing.question)
        for ref in (self.kael_ref, self.wolf_ref):
            combat.set_stance(
                self.expedition.pk, self.game_master, ref, DEFENDING, True
            )
        self.assertTrue(workbench.turn_standing(self.fresh()).is_over)
        self.freed()
        standing = workbench.turn_standing(self.fresh())
        self.assertEqual([card.ref for card in standing.to_act], [self.mira_ref])
        with self.assertRaises(ExpeditionRefusal):
            combat.next_turn(self.expedition.pk, self.game_master, 0)
        self.on_a_live_board(self.mira)
        combat.next_turn(self.expedition.pk, self.game_master, 0)
        self.assertEqual(self.asked(), {self.kael_ref, self.wolf_ref})

    def test_one_who_joins_held_is_not_asked(self) -> None:
        self.in_order()
        fenon = create_character(self.player, name="Fenon")
        self.on_a_live_board(fenon)
        PartyMembership.objects.create(party=self.party, character=fenon)
        self.assertEqual(self.asked(), set())
        self.assertEqual(self.actor(), self.kael_ref)
        self.freed()
        self.assertEqual(self.asked(), {member_ref(fenon.pk)})

    def test_a_page_s_roll_for_one_since_held_is_refused(self) -> None:
        shown = self.initiative_shown()[self.mira_ref]
        self.on_a_live_board(self.mira)
        with self.assertRaises(ExpeditionRefusal):
            due.accept_initiative(self.expedition.pk, self.game_master, shown)
        self.assertNotIn(KIND_INITIATIVE_ROLLED, self.kinds())
