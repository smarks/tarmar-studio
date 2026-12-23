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

from dataclasses import dataclass

from tarmar_engine import combat_math, hexes
from tarmar_engine.state import BattleState, CombatantState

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
#: How many ways a figure on a hex may face.
FACINGS = 6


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
    they are placed now, with the target before the attacker: in one of the
    hexes it strikes into for a blow hand to hand, and in its front arc for
    a shot."""
    if (
        combat_math.figure_distance(attacker, target) != distance
        or hexes.arc_of(target.position, target.facing, attacker.position) != arc
    ):
        return False
    if distance == HAND_TO_HAND:
        return not attacker.front_hexes.isdisjoint(target.footprint)
    return (
        hexes.arc_of(attacker.position, attacker.facing, target.position) == ARC_FRONT
    )


def _place(
    attacker: CombatantState, target: CombatantState, arc: str, distance: int
) -> bool:
    """Put the attacker on the nearest hex that gives the arc and distance,
    turned to face the target; say whether there was one.

    Every facing is tried, the one straight at the target first: a large
    figure's footprint turns with it, and which hexes it strikes into does
    too.
    """
    for radius in range(1, distance + TABLE_MARGIN + 1):
        for cell in hexes.ring(radius):
            attacker.position = cell
            towards = hexes.direction_towards(cell, target.position)
            for turn in range(FACINGS):
                attacker.facing = (towards + turn) % FACINGS
                if _stands(attacker, target, arc, distance):
                    return True
    return False


def lay_out(
    attacker: CombatantState, target: CombatantState, *, arc: str, distance: int
) -> Table:
    """Place a pairing's two figures and make the engine's state of them.

    The two figures are moved and given sides; nothing else of them changes.

    Args:
        attacker: The attacker, seated.
        target: The target, seated.
        arc: The arc of the target the attacker is in.
        distance: How many hexes lie between their footprints: 1 hand to
            hand, more for a shot or a throw.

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
    )
    return Table(state=state, arc_placed=arc_placed)
