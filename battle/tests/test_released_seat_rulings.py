"""A Game Master's ruling for a seat's figure goes with the figure (#211).

A ruling names a figure: a pair marked "HTH by agreement" (#867), a lifted
magic bound (#37), a granted working (#208), the seat's own answer to who
decides (#308). In a lobby a seat can be emptied and claimed again by another
character under the same id, so every path that changes who sits there drops
the rulings made for the figure that sat there (``_drop_seat_rulings``):
releasing the seat, claiming an empty one, and the start, which takes the
seats nobody claimed off the roster. Rulings on the whole battle and on
other seats stay.

The working grants' own release, reclaim and start case is
``test_working_grants``' (a grant needs a True mage, which this module's
fighters are not). The bounds tests run under a canon imposing every bound
(``CanonImposesTestCase``), so each can be lifted whatever the loaded canon
imposes.
"""

from django.test import SimpleTestCase

from battle import agreement, control, magic_bounds, working_grants
from battle.access import Actor
from battle.figure_rulings import FigureRulings
from battle.models import Battle, BattleCombatant
from battle.services import (
    SEAT_RULINGS,
    claim_seat,
    release_seat,
    set_combatant_control_mode,
    set_hth_agreement,
    set_magic_bounds_lifted,
    set_seat_ready,
    start_battle,
)
from common.test_helpers import create_character

from .test_lobby import open_battle
from .test_magic_bounds import CHANNEL, PUSH_CAP, CanonImposesTestCase


class SeatRulingsTestCase(CanonImposesTestCase):
    """A lobby with one generated fighter and two seats, each claimed by a
    player with a saved character."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.game_master = Actor(user=self.dm, guest_key="")
        self.leaver = self.create_player(username="leaver")
        self.stayer = self.create_player(username="stayer")
        self.newcomer = self.create_player(username="newcomer")
        battle = open_battle(self.dm, seats=2, count=1, seed=7)
        self.battle_id = battle.pk
        self.fighter = battle.combatants.get(is_open_seat=False).pk
        first, second = battle.combatants.filter(is_open_seat=True).order_by("pk")
        self.leaving = self.claim(first.pk, self.leaver, "Aldwin").pk
        self.staying = self.claim(second.pk, self.stayer, "Brand").pk

    def claim(self, seat_id: int, player, name: str) -> BattleCombatant:
        """``player`` claims the seat with a new saved character, ``name``."""
        character = create_character(player, name=name)
        return claim_seat(self.battle_id, seat_id, player, character_id=character.pk)

    def battle(self) -> Battle:
        """The battle as stored."""
        return Battle.objects.get(pk=self.battle_id)

    def release_reclaim_and_start(self) -> Battle:
        """The leaver gives the seat up, then :meth:`reclaim_and_start`."""
        release_seat(self.battle_id, self.leaving, self.leaver)
        return self.reclaim_and_start()

    def reclaim_and_start(self) -> Battle:
        """The newcomer claims the released seat with another character,
        every seat readies and the fight starts."""
        self.claim(self.leaving, self.newcomer, "Corwin")
        set_seat_ready(self.battle_id, self.leaving, self.newcomer, ready=True)
        set_seat_ready(self.battle_id, self.staying, self.stayer, ready=True)
        return start_battle(self.battle_id)

    def lift(self, combatant_id: int, *bounds: str) -> None:
        set_magic_bounds_lifted(
            self.battle_id,
            self.game_master,
            combatant_id=combatant_id,
            bounds=bounds,
            lifted=True,
        )

    def mark_pair(self, combatant_id: int) -> None:
        set_hth_agreement(
            self.battle_id,
            self.game_master,
            agreed=True,
            pair=(combatant_id, self.fighter),
        )


class ReleasedSeatDropsItsRulingsTest(SeatRulingsTestCase):
    def test_lifted_bounds_go_with_the_figure_that_held_the_seat(self):
        self.lift(self.leaving, CHANNEL, PUSH_CAP)
        self.lift(self.staying, CHANNEL)

        battle = self.release_reclaim_and_start()

        record = magic_bounds.LiftedBounds.of(battle)
        self.assertEqual(record.for_figure(self.leaving), frozenset())
        self.assertEqual(record.for_figure(self.staying), frozenset({CHANNEL}))
        figures = working_grants.engine_figures(battle)
        self.assertEqual(figures[self.leaving].lifted_magic_bounds, [])
        self.assertEqual(figures[self.staying].lifted_magic_bounds, [CHANNEL])

    def test_a_pair_marked_for_hand_to_hand_goes_with_the_figure(self):
        self.mark_pair(self.leaving)
        self.mark_pair(self.staying)
        set_hth_agreement(
            self.battle_id, self.game_master, agreed=True, whole_battle=True
        )

        battle = self.release_reclaim_and_start()

        ruling = agreement.Agreement.of(battle)
        self.assertEqual(
            ruling.pairs, frozenset({agreement.pair_key(self.staying, self.fighter)})
        )
        # A mark on the whole battle names no figure, and stays.
        self.assertTrue(ruling.whole_battle)

    def test_the_seats_answer_to_who_decides_goes_with_the_figure(self):
        set_combatant_control_mode(self.battle_id, self.leaving, control.AUTOMATIC)
        set_combatant_control_mode(self.battle_id, self.staying, control.AUTOMATIC)

        release_seat(self.battle_id, self.leaving, self.leaver)
        self.assertEqual(
            BattleCombatant.objects.get(pk=self.leaving).control_mode, control.INHERIT
        )
        battle = self.reclaim_and_start()

        rows = dict(battle.combatants.values_list("pk", "control_mode"))
        # The newcomer's claim says "I will play this one" (#308); the other
        # seat keeps the Game Master's answer.
        self.assertEqual(rows[self.leaving], control.MANUAL)
        self.assertEqual(rows[self.staying], control.AUTOMATIC)

    def test_releasing_one_seat_keeps_the_rulings_on_a_seat_not_released(self):
        self.lift(self.staying, CHANNEL, PUSH_CAP)
        self.mark_pair(self.staying)
        before = self.battle()

        release_seat(self.battle_id, self.leaving, self.leaver)

        after = self.battle()
        self.assertEqual(
            after.magic_bounds_lifted_json, before.magic_bounds_lifted_json
        )
        self.assertEqual(after.hth_agreement_json, before.hth_agreement_json)


class EmptySeatRulingsTest(SeatRulingsTestCase):
    """A ruling made on a seat while nobody holds it names no figure."""

    def setUp(self):
        super().setUp()
        release_seat(self.battle_id, self.leaving, self.leaver)
        self.lift(self.leaving, CHANNEL)
        self.mark_pair(self.leaving)

    def test_the_next_claim_does_not_inherit_it(self):
        self.claim(self.leaving, self.newcomer, "Corwin")

        battle = self.battle()
        self.assertEqual(
            magic_bounds.LiftedBounds.of(battle).for_figure(self.leaving), frozenset()
        )
        self.assertEqual(agreement.Agreement.of(battle).pairs, frozenset())

    def test_the_start_drops_it_with_the_seat_nobody_claimed(self):
        set_seat_ready(self.battle_id, self.staying, self.stayer, ready=True)

        battle = start_battle(self.battle_id)

        self.assertFalse(battle.combatants.filter(pk=self.leaving).exists())
        self.assertEqual(battle.magic_bounds_lifted_json, [])
        self.assertEqual(battle.hth_agreement_json, {})


class EveryFigureRulingIsDroppedTest(SimpleTestCase):
    def test_every_kind_of_ruling_for_one_figure_is_in_the_one_list(self):
        """A new per-figure ruling built on the shared record joins the list
        the seat paths drop, or a released seat would pass it on (#211)."""
        kinds = set(FigureRulings.__subclasses__())
        self.assertTrue(kinds)
        self.assertLessEqual(kinds, set(SEAT_RULINGS))
