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

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any, Self

from django.db import models
from django.test import SimpleTestCase

from battle import agreement, control, magic_bounds, working_grants
from battle.access import Actor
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


#: The seat's own ruling, its answer to who decides (#308), which
#: ``_drop_seat_rulings`` resets on the seat itself.
SEAT_OWN_RULING = "control_mode"

#: Every ``Battle`` JSON field that holds no Game Master ruling for one
#: figure, and why. Each other JSON field on ``Battle`` is a ruling and must
#: be the ``battle_field`` of an entry in ``SEAT_RULINGS``.
BATTLE_FIELDS_WITHOUT_SEAT_RULINGS: dict[str, str] = {
    "pending_input_json": (
        "the choice a turn in play is paused on; a seat changes hands only "
        "in the lobby, before the first turn"
    ),
    "turn_inputs_json": (
        "the players' own choices for the turn in play, not a Game Master's "
        "ruling; a seat changes hands only in the lobby"
    ),
    "state_json": (
        "the engine state, built from the seats' snapshots when the lobby "
        "closes; rulings are written onto it every turn from their own fields"
    ),
    "initial_state_json": (
        "the turn-0 engine state, frozen when the fight starts, after the "
        "last seat change"
    ),
}

#: Every ``BattleCombatant`` field that holds no Game Master ruling for the
#: seat's figure, and why. The one seat field that does is
#: :data:`SEAT_OWN_RULING`.
SEAT_FIELDS_WITHOUT_RULINGS: dict[str, str] = {
    "id": "the seat itself, which the rulings name",
    "battle": "the battle the seat belongs to, whoever sits in it",
    "character": "the figure, which a claim sets and a release clears",
    "beast": "a generated foe's provenance; a beast's row is never a seat",
    "display_name": "the figure's name, set by a claim and reset by a release",
    "team": "the seat's side, which stays with the seat",
    "is_saved_character": "the figure's provenance, set by a claim",
    "is_open_seat": "what the row was made as, a claimable seat or a fighter",
    "player": "who holds the seat, set by a claim and cleared by a release",
    "guest_key": "the guest who holds the seat, cleared by a release",
    "is_ready": "the holder's own lobby ready flag, cleared by a release",
    "snapshot_json": "the figure's engine snapshot, replaced by a claim",
}


def battle_json_fields() -> list[str]:
    """The name of every JSON field on ``Battle``."""
    return [
        field.name
        for field in Battle._meta.get_fields()
        if isinstance(field, models.JSONField)
    ]


def seat_fields() -> list[str]:
    """The name of every field on ``BattleCombatant``, relations included."""
    return [field.name for field in BattleCombatant._meta.get_fields()]


@dataclass(frozen=True)
class FieldFiling:
    """Where each field a seat's figure could have a ruling in is filed.

    Attributes:
        ruling_fields: The ``Battle`` fields the rulings in
            ``SEAT_RULINGS`` are stored in.
        seat_rulings: The seat fields that are a ruling.
        battle_fields_without_rulings: The ``Battle`` JSON fields that hold
            none.
        seat_fields_without_rulings: The seat fields that hold none.
    """

    ruling_fields: frozenset[str]
    seat_rulings: frozenset[str]
    battle_fields_without_rulings: frozenset[str]
    seat_fields_without_rulings: frozenset[str]

    @classmethod
    def as_filed(cls, rulings: Iterable[type[Any]] = SEAT_RULINGS) -> Self:
        """The filing as it stands, with ``rulings`` as ``SEAT_RULINGS``."""
        return cls(
            ruling_fields=frozenset(ruling.battle_field for ruling in rulings),
            seat_rulings=frozenset({SEAT_OWN_RULING}),
            battle_fields_without_rulings=frozenset(BATTLE_FIELDS_WITHOUT_SEAT_RULINGS),
            seat_fields_without_rulings=frozenset(SEAT_FIELDS_WITHOUT_RULINGS),
        )

    def unfiled(
        self, battle_fields: Iterable[str], seat_fields: Iterable[str]
    ) -> list[str]:
        """Every field filed nowhere, and every filed name that is no field.

        Args:
            battle_fields: The ``Battle`` JSON fields.
            seat_fields: The ``BattleCombatant`` fields.

        Returns:
            ``"Battle.<name>"`` and ``"BattleCombatant.<name>"`` for each,
            sorted; empty when every field is filed exactly where it is.
        """
        battle_filed = self.ruling_fields | self.battle_fields_without_rulings
        seat_filed = self.seat_rulings | self.seat_fields_without_rulings
        battle_names = set(battle_fields)
        seat_names = set(seat_fields)
        return sorted(
            [f"Battle.{name}" for name in battle_names ^ battle_filed]
            + [f"BattleCombatant.{name}" for name in seat_names ^ seat_filed]
        )


class EveryFigureRulingIsDroppedTest(SimpleTestCase):
    """Every field a ruling for one figure could live in is filed as a ruling
    the seat paths drop, or as holding none, so a new one fails here until
    someone decides which (#211)."""

    def assert_unfiled(self, filing: FieldFiling, name: str) -> None:
        """``filing`` leaves ``name`` unfiled."""
        self.assertIn(name, filing.unfiled(battle_json_fields(), seat_fields()))

    def test_every_field_is_filed(self):
        self.assertEqual(
            FieldFiling.as_filed().unfiled(battle_json_fields(), seat_fields()), []
        )

    def test_a_ruling_left_out_of_the_list_is_unfiled(self):
        for left_out in SEAT_RULINGS:
            with self.subTest(ruling=left_out.__name__):
                rulings = [ruling for ruling in SEAT_RULINGS if ruling is not left_out]
                self.assert_unfiled(
                    FieldFiling.as_filed(rulings), f"Battle.{left_out.battle_field}"
                )

    def test_the_seat_ruling_left_out_is_unfiled(self):
        filing = replace(FieldFiling.as_filed(), seat_rulings=frozenset())
        self.assert_unfiled(filing, f"BattleCombatant.{SEAT_OWN_RULING}")

    def test_a_battle_field_left_off_the_named_list_is_unfiled(self):
        filed = FieldFiling.as_filed()
        for name in BATTLE_FIELDS_WITHOUT_SEAT_RULINGS:
            with self.subTest(field=name):
                filing = replace(
                    filed,
                    battle_fields_without_rulings=(
                        filed.battle_fields_without_rulings - {name}
                    ),
                )
                self.assert_unfiled(filing, f"Battle.{name}")

    def test_a_seat_field_left_off_the_named_list_is_unfiled(self):
        filed = FieldFiling.as_filed()
        for name in SEAT_FIELDS_WITHOUT_RULINGS:
            with self.subTest(field=name):
                filing = replace(
                    filed,
                    seat_fields_without_rulings=filed.seat_fields_without_rulings
                    - {name},
                )
                self.assert_unfiled(filing, f"BattleCombatant.{name}")

    def test_a_new_field_is_unfiled_until_someone_files_it(self):
        unfiled = FieldFiling.as_filed().unfiled(
            [*battle_json_fields(), "invented_ruling_json"],
            [*seat_fields(), "invented_column"],
        )
        self.assertEqual(
            unfiled, ["Battle.invented_ruling_json", "BattleCombatant.invented_column"]
        )

    def test_a_filed_name_that_is_no_field_is_unfiled(self):
        filed = FieldFiling.as_filed()
        filing = replace(
            filed,
            seat_fields_without_rulings=filed.seat_fields_without_rulings
            | {"invented_column"},
        )
        self.assert_unfiled(filing, "BattleCombatant.invented_column")
