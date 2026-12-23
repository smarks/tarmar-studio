"""Laying two figures out for one pairing (issue #427).

The dashboard has no board. A pairing says where the attacker stands by
three facts the Game Master states: which arc of the target, how far, and
whether it is a shot. The engine prices a blow from two figures on hexes, so
for each pairing the two are put on a table of their own: the target at the
origin, the attacker on the nearest hex from which the engine's own measures
(``combat_math.figure_distance``, ``hexes.arc_of``) read back the facts
stated.

Distance is measured from footprint to footprint, so a large beast is
placed by the hexes it covers and never by its head alone. Some arcs of
some large figures have no hex at a given distance; the pair is then placed
front-on at that distance and the placement says so, and the Game Master's
modifier is the way to price what the table could not lay out.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from tarmar_engine import combat_math, hexes
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState, CombatantState, GroundWeapon, WeaponState

from battle.profiles import tarmar_engine_profile

from .models import ARC_FRONT

#: The two sides of a pairing's table. The engine offers an attack only at a
#: figure of another team, and here any figure may be set against any other.
ATTACKING_SIDE = "attacking"
TARGET_SIDE = "target"
#: How much farther than the pair the table reaches, so the engine's menu has
#: room to offer a step away, and how far out a place is looked for.
TABLE_MARGIN = 4
#: The distance of a blow hand to hand.
HAND_TO_HAND = 1


@dataclass(frozen=True)
class Table:
    """Two figures placed for one pairing.

    Attributes:
        state: The engine's state holding the two, the attacker first.
        arc_placed: Whether the attacker stands in the arc asked for; False
            when no hex gave it at that distance and the pair is front-on.
    """

    state: BattleState
    arc_placed: bool


def _stands(
    attacker: CombatantState, target: CombatantState, arc: str, distance: int
) -> bool:
    """Whether the engine reads the asked arc and distance off the two as
    they are placed now."""
    return (
        combat_math.figure_distance(attacker, target) == distance
        and hexes.arc_of(target.position, target.facing, attacker.position) == arc
    )


def _place(
    attacker: CombatantState, target: CombatantState, arc: str, distance: int
) -> bool:
    """Put the attacker on the nearest hex that gives the arc and distance,
    facing the target; say whether there was one.

    Facing the target is enough for the target to be before it: in a hex it
    strikes into when they are hand to hand, whatever the size of either
    (the tests hold this for each footprint the engine has).
    """
    for radius in range(1, distance + TABLE_MARGIN + 1):
        for cell in hexes.ring(radius):
            attacker.position = cell
            attacker.facing = hexes.direction_towards(cell, target.position)
            if _stands(attacker, target, arc, distance):
                return True
    return False


def lay_out(
    attacker: CombatantState,
    target: CombatantState,
    *,
    arc: str,
    distance: int,
    at_attacker_s_feet: Sequence[WeaponState] = (),
    at_target_s_feet: Sequence[WeaponState] = (),
) -> Table:
    """Place a pairing's two figures and make the engine's state of them.

    The two figures are moved and given sides; nothing else of them changes.

    Args:
        attacker: The attacker, seated.
        target: The target, seated.
        arc: The arc of the target the attacker is in.
        distance: How many hexes lie between their footprints: 1 hand to
            hand, more for a shot or a throw.
        at_attacker_s_feet: The weapons lying where the attacker stands,
            which the engine's PICK UP WEAPON finds there.
        at_target_s_feet: And where the target does.

    Returns:
        The table, and whether the arc could be placed.

    Raises:
        ValueError: Not even front-on is there a hex at that distance, which
            no footprint the engine has makes so.
    """
    target.position = (0, 0)
    target.facing = 0
    attacker.team = ATTACKING_SIDE
    target.team = TARGET_SIDE
    arc_placed = _place(attacker, target, arc, distance)
    if not arc_placed and not _place(attacker, target, ARC_FRONT, distance):
        raise ValueError(
            f"no hex puts {attacker.name} {distance} from {target.name}, front-on"
        )
    state = BattleState(
        arena_radius=distance + TABLE_MARGIN + target.size_hexes,
        combatants=[attacker, target],
        ground_weapons=[
            GroundWeapon(q=figure.q, r=figure.r, weapon=weapon)
            for figure, lying in (
                (attacker, at_attacker_s_feet),
                (target, at_target_s_feet),
            )
            for weapon in lying
        ],
    )
    return Table(state=state, arc_placed=arc_placed)


class TableRunner(TurnRunner):
    """The engine's turn runner, with the Game Master's modifier added to
    every attack it resolves.

    ``resolve_attack`` is the one place every blow and shot of an action
    passes, and ``extra_situational`` is where the engine itself adds what a
    situation is worth, so the modifier is added there and nowhere else.
    """

    def __init__(self, *args: Any, modifier: int = 0, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.modifier = modifier

    def resolve_attack(
        self,
        attacker: CombatantState,
        defender: CombatantState,
        *,
        ranged: bool,
        weapon_override: WeaponState | None = None,
        extra_situational: int = 0,
        ignore_defender_bonuses: bool = False,
        verb: str = "attacks",
    ) -> None:
        """Resolve one attack as the engine does, the modifier added."""
        super().resolve_attack(
            attacker,
            defender,
            ranged=ranged,
            weapon_override=weapon_override,
            extra_situational=extra_situational + self.modifier,
            ignore_defender_bonuses=ignore_defender_bonuses,
            verb=verb,
        )


def play(
    laid: Table,
    attacker: CombatantState,
    option: Any,
    dice: Any,
    *,
    modifier: int,
) -> list[dict[str, Any]]:
    """Have a figure take one option of the engine's menu on its table.

    The figures and the table are changed as the engine changes them; they
    are scratch, seated for this one action, and it is the caller's to
    write down what became of them, or to throw them away.

    Args:
        laid: The pairing's table.
        attacker: The figure acting, one of the table's two.
        option: The option of the engine's menu to take.
        dice: What answers the engine's rolls (:mod:`expeditions.dice`).
        modifier: The Game Master's modifier to any attack in it.

    Returns:
        The engine's events, in order.

    Raises:
        expeditions.dice.DieOwed: The dice are stated ones, and the engine
            asked for one not stated yet.
    """
    attacker.chosen_letter = option.letter
    attacker.chosen_target = option.target_id
    told: list[dict[str, Any]] = []
    TableRunner(
        laid.state, dice, told.append, tarmar_engine_profile(), modifier=modifier
    ).execute_action(attacker)
    return told
