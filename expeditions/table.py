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

A figure set hand to hand with someone in another pairing stands beside
them on this table too (:class:`Beside`), so the engine reads the acting
figure engaged where the dashboard has it engaged: an archer with a wolf at
its throat is offered no free shot at a figure across the room. Each is
placed as its own pairing says, beside the figure it is set against, and
those who engage it are placed first; one left without room is named on the
row (:attr:`Table.left_off`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from tarmar_engine import combat_math, hexes
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState, CombatantState, GroundWeapon, WeaponState

from battle.mounted_only import OnFootRunner
from battle.profiles import tarmar_engine_profile

from .dice import DieOwed, StatedDice
from .models import ARC_FRONT
from .wording import words

#: The two sides of a pairing's table. The engine offers an attack only at a
#: figure of another team, and here any figure may be set against any other.
ATTACKING_SIDE = "attacking"
TARGET_SIDE = "target"
#: How much farther than the pair the table reaches, so the engine's menu has
#: room to offer a step away, and how far out a place is looked for.
TABLE_MARGIN = 4
#: The distance of a blow hand to hand.
HAND_TO_HAND = 1
#: The id the first figure beside the acting one has on its table; the
#: others follow it.
FIRST_BESIDE_ID = 3
#: Where an event the engine writes keeps what it says beyond its sentence
#: (``TurnRunner``'s ``emit``).
ENGINE_PAYLOAD = "payload"
#: And what kind of event it is (``battle.models.BattleEvent``'s kinds), and
#: its sentence.
ENGINE_EVENT_TYPE = "event_type"
ENGINE_ACTOR = "actor"
ENGINE_MESSAGE = "message"
#: The key of the engine's payload on the line it writes before a quick
#: archer's second shot of one MISSILE ATTACK (``TurnRunner.missile_attack``).
SECOND_SHOT = "second_shot"


@dataclass(frozen=True)
class Table:
    """Two figures placed for one pairing.

    Attributes:
        state: The engine's state holding the two, the attacker first.
        arc_placed: Whether the attacker stands in the arc asked for; False
            when no hex gave it at that distance and the pair is front-on.
        left_off: The names of those set hand to hand with the attacker in
            pairings of their own for whom no room was left beside it, so
            the table does not hold them (:class:`Beside`).
    """

    state: BattleState
    arc_placed: bool
    left_off: tuple[str, ...] = ()


@dataclass(frozen=True)
class Beside:
    """A figure set hand to hand with another in a pairing of its own, to
    stand beside that other on a table laid for something else.

    Attributes:
        figure: The figure, seated, with an id of its own on the table.
        sees_it_in: The arc of this figure in which the other stands: front
            when this figure is the one striking, else the arc its pairing
            states.
        stands_in: The arc of the other in which this figure stands, as its
            pairing states, kept where the table allows it: the other may
            already face elsewhere, and the arc this figure sees it in is
            what decides whether it engages the other.
    """

    figure: CombatantState
    sees_it_in: str
    stands_in: str


def _footprint_reach(figure: CombatantState) -> int:
    """How far a figure's footprint reaches from the hex it stands on."""
    return max(hexes.distance(figure.position, cell) for cell in figure.footprint)


def _nearest_first(centre: tuple[int, int], reach: int) -> list[tuple[int, int]]:
    """Every hex within ``reach`` of a hex, nearest first, walked out from it
    ring by ring through each hex's neighbours."""
    found = [centre]
    ring = [centre]
    for _step in range(reach):
        outer: list[tuple[int, int]] = []
        for cell in ring:
            for near in hexes.neighbors(cell):
                if near not in found and near not in outer:
                    outer.append(near)
        found.extend(outer)
        ring = outer
    return found


def _set_beside(
    beside: Beside, other: CombatantState, taken: set[tuple[int, int]]
) -> bool:
    """Put a figure hand to hand with another, as its pairing says, on hexes
    nobody covers; say whether there was room.

    The nearest place where the figure sees the other in the arc it should
    and stands in the arc of the other it should; failing that, the nearest
    where it sees the other in the arc it should (``hexes.arc_of`` both
    ways). Either way its front hexes hold part of the other's body exactly
    when it sees the other in its front: that is how the engine decides
    whether it engages the other (``hexes.figure_engaged``), and a figure of
    more than one hex can stand with its head beside a figure and its front
    hexes over the body of another.
    """
    figure = beside.figure
    figure.facing = 0
    reach = _footprint_reach(other) + _footprint_reach(figure) + HAND_TO_HAND
    cells = _nearest_first(other.position, reach)
    engages_it = beside.sees_it_in == ARC_FRONT
    body = set(other.footprint)
    for keep_its_place in (True, False):
        for cell in cells:
            facing_it = hexes.direction_towards(cell, other.position)
            for turn in range(6):
                figure.position = cell
                figure.facing = (facing_it + turn) % 6
                if (
                    combat_math.figure_distance(figure, other) == HAND_TO_HAND
                    and hexes.arc_of(figure.position, figure.facing, other.position)
                    == beside.sees_it_in
                    and bool(figure.front_hexes & body) == engages_it
                    and (
                        not keep_its_place
                        or hexes.arc_of(other.position, other.facing, cell)
                        == beside.stands_in
                    )
                    and not taken & set(figure.footprint)
                ):
                    taken.update(figure.footprint)
                    return True
    return False


def _beside(
    other: CombatantState, beside: Sequence[Beside], taken: set[tuple[int, int]]
) -> tuple[list[CombatantState], tuple[str, ...]]:
    """Stand each figure beside the other, on the other's opposing side;
    those who engage the other first, so that one it only strikes can never
    take the room of one who holds it.

    Returns:
        The figures placed, and the names of those for whom no room was
        left (the other is ringed already), who are not put on the table.
    """
    placed = []
    left_off = []
    for each in sorted(beside, key=lambda each: each.sees_it_in != ARC_FRONT):
        each.figure.team = TARGET_SIDE
        if _set_beside(each, other, taken):
            placed.append(each.figure)
        else:
            left_off.append(each.figure.name)
    return placed, tuple(left_off)


def _arena_radius(figures: Sequence[CombatantState], least: int) -> int:
    """An arena that holds every figure's footprint, and is at least
    ``least`` across."""
    reach = max(
        hexes.distance((0, 0), cell) for figure in figures for cell in figure.footprint
    )
    return max(least, reach + 1)


def lay_alone(
    figure: CombatantState,
    beside: Sequence[Beside],
    at_feet: Sequence[WeaponState] = (),
) -> BattleState:
    """A figure on a table of its own, with whoever it is set hand to hand
    with in its pairings beside it: what the engine reads its engagement
    from when its turn begins, and what an action of its own aimed at
    nobody is taken on.

    Whoever is left without room is left off, as on a pairing's table.
    Those who engage the figure are placed first, so none of them is left
    off for room taken by one who does not.

    Args:
        figure: The figure, seated.
        beside: Whoever it is set hand to hand with (:class:`Beside`).
        at_feet: The weapons lying where it stands, which the engine's PICK
            UP WEAPON finds there.
    """
    figure.position = (0, 0)
    figure.facing = 0
    figure.team = ATTACKING_SIDE
    placed, _left_off = _beside(figure, beside, set(figure.footprint))
    figures = [figure, *placed]
    return BattleState(
        arena_radius=_arena_radius(figures, TABLE_MARGIN),
        combatants=figures,
        ground_weapons=[
            GroundWeapon(q=figure.q, r=figure.r, weapon=weapon) for weapon in at_feet
        ],
    )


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
    beside_attacker: Sequence[Beside] = (),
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
        beside_attacker: Whoever the attacker is set hand to hand with in
            pairings of its own, to stand beside it (:class:`Beside`).

    Returns:
        The table, whether the arc could be placed, and whoever beside the
        attacker was left without room.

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
    placed, left_off = _beside(
        attacker, beside_attacker, {*attacker.footprint, *target.footprint}
    )
    figures = [attacker, target, *placed]
    state = BattleState(
        arena_radius=_arena_radius(
            figures, distance + TABLE_MARGIN + target.size_hexes
        ),
        combatants=figures,
        ground_weapons=[
            GroundWeapon(q=figure.q, r=figure.r, weapon=weapon)
            for figure, lying in (
                (attacker, at_attacker_s_feet),
                (target, at_target_s_feet),
            )
            for weapon in lying
        ],
    )
    return Table(state=state, arc_placed=arc_placed, left_off=left_off)


class TableRunner(OnFootRunner):
    """The hex board's turn runner, with the Game Master's modifier added to
    every attack it resolves.

    The board's, so that a fighter on foot takes up no weapon used mounted
    only by itself (:mod:`battle.mounted_only`, issue #535): the option's line
    names the weapon by the same rule.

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
    state: BattleState,
    attacker: CombatantState,
    option: Any,
    dice: Any,
    *,
    modifier: int,
    runner: Callable[..., TableRunner] = TableRunner,
) -> list[dict[str, Any]]:
    """Have a figure take one option of the engine's menu on its table.

    The figures and the table are changed as the engine changes them; they
    are scratch, seated for this one action, and it is the caller's to
    write down what became of them, or to throw them away.

    Args:
        state: The engine's state of the table the figure acts on: a
            pairing's (:attr:`Table.state`) or its own (:func:`lay_alone`).
        attacker: The figure acting, on that table.
        option: The option of the engine's menu to take, as the menu
            described it on this table (``battle.turn_menu.player_menu``).
        dice: What answers the engine's rolls (:mod:`expeditions.dice`).
        modifier: The Game Master's modifier to any attack in it.
        runner: What makes the turn runner, given what
            :class:`TableRunner` is given: another only for the damage set
            by hand (:mod:`expeditions.damage_set`).

    Returns:
        The engine's events, in order.

    Raises:
        expeditions.dice.DieOwed: The dice are stated ones, and the engine
            asked for one not stated yet. A die of a quick archer's second
            shot, which the engine looses in the same action as the first,
            is named as the second shot's (``second_shot_purpose``), so the
            box asks for it as a die of its own.
    """
    attacker.chosen_letter = option.letter
    attacker.chosen_target = option.target_id
    told: list[dict[str, Any]] = []
    turn = runner(state, dice, told.append, tarmar_engine_profile(), modifier=modifier)
    # An option that could take up nothing but a weapon used mounted only
    # names it in its line, and every option played here is the Game Master's
    # choice.
    turn.allow_as_chosen(attacker, option)
    try:
        turn.execute_action(attacker)
    except DieOwed as asked:
        if not any(
            (event.get(ENGINE_PAYLOAD) or {}).get(SECOND_SHOT) for event in told
        ):
            raise
        owed = asked.owed
        raise DieOwed(
            replace(
                owed,
                purpose=words().combat_panel.second_shot_purpose.format(
                    purpose=owed.purpose
                ),
            )
        ) from None
    return told


def begin_turn(state: BattleState) -> None:
    """Begin a turn for the figures on a table, the engine's way and in its
    order (``TurnRunner.run``): each lets go of the last turn's stances and
    choices (``CombatantState.reset_for_turn``), then the engine's own
    start-of-turn step for missiles: a crossbow in hand comes a turn closer
    to loaded, and a figure that starts the turn disengaged has its One Last
    Shot again (``TurnRunner.start_of_turn_missile_state``).

    Nothing is rolled: the step asks for no die, and were it to ask, none is
    stated and the die would be owed (:class:`expeditions.dice.DieOwed`).
    """
    for figure in state.combatants:
        figure.reset_for_turn()
    TurnRunner(
        state, StatedDice(), lambda event: None, tarmar_engine_profile()
    ).start_of_turn_missile_state()
