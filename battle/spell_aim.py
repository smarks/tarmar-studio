"""Where a caster may aim, and whom each aim would strike (#365, #368).

The menu offers an aimed spell at each enemy; a player may aim it at any hex
besides. This module reads, for every hex the engine allows, what the hex is
called, the enemy who stands there, and whom a spell landing there would
strike, so the page draws and says it before anything is sent and works
nothing out itself. Whom a burst strikes is the engine's one reading of it
(``tarmar_engine.burst``), which the turn and the computer's fighters use too.

A spell aimed at an enemy is read apart from one aimed at a hex, theirs
included. It follows them, and the engine bursts one in a hex of its own
choosing when their body covers several.

All of it is the board as it stands while the player chooses. A figure may
move before the spell lands, and the words say so. The caster's own Shift is
not left to words: it is chosen with the cast and made first, so everything is
read again for each hex they may Shift to (:func:`standing_in`).
"""

import copy
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum, auto

from tarmar_engine import actions, burst, hexes, movement, policy
from tarmar_engine.policy import Candidate
from tarmar_engine.spells import BurstRules, Spell
from tarmar_engine.state import BattleState, CombatantState

from . import profiles
from .wording import SpellAimWords, listed, named_in, words


def _words() -> SpellAimWords:
    """The aim's words (``config/battle-rulings.toml``'s ``[spell_aim]``)."""
    return words().spell_aim


def hex_key(cell: hexes.Hex) -> str:
    """A hex as a key of the payload's maps: ``"2,-1"``."""
    return f"{cell[0]},{cell[1]}"


def standing_in(
    state: BattleState, actor: CombatantState, cell: hexes.Hex
) -> tuple[BattleState, CombatantState]:
    """The board as it would be with one figure in another hex, and that
    figure on it. ``state`` and ``actor`` are left as they were; the two
    boards share everyone else, so neither is one to play a turn on."""
    moved = copy.copy(actor)
    moved.position = cell
    board = copy.copy(state)
    board.combatants = [
        moved if figure is actor else figure for figure in state.combatants
    ]
    return board, moved


def cast_from(
    state: BattleState, actor: CombatantState, cast: Candidate
) -> tuple[BattleState, CombatantState]:
    """The board a chosen cast is made on, and its caster on it: the caster
    in the hex of the Shift chosen with it, which comes before the cast, or
    ``state`` and ``actor`` themselves with none chosen or with one the engine
    would refuse on this board, which it then does not make."""
    cell = cast.destination
    if (
        cell is None
        or movement.move_refusal(state, actor, cast.letter, cell) is not None
    ):
        return state, actor
    return standing_in(state, actor, cell)


def after_the_shift(
    state: BattleState, actor: CombatantState, option: Candidate
) -> tuple[BattleState, CombatantState]:
    """The board an engaged option chosen with a Shift is carried out on,
    and its figure on it (tarmar-studio #382).

    A cast is :func:`cast_from`'s. Any other option that Shifts first
    (``movement.SHIFT_OPTIONS``) has its figure in the Shift's hex, turned
    to face the figure it names as the engine turns it after the Shift
    (``TurnRunner.shift_to``, by ``movement.turn_towards``): which side of an
    enemy it strikes from, and which enemies then have it in front, turn on
    both.

    Args:
        state: The board as the choice is made.
        actor: The figure choosing.
        option: The option, with the hex of its Shift as its ``destination``.

    Returns:
        A board and figure as :func:`standing_in` gives them; ``state`` and
        ``actor`` themselves for an option that takes no Shift, for one with
        none chosen, and for one the engine would refuse on this board.
    """
    base = actions.base_option(option.letter)
    if base in actions.CAST_OPTIONS:
        return cast_from(state, actor, option)
    cell = option.destination
    if (
        base not in movement.SHIFT_OPTIONS
        or cell is None
        or movement.move_refusal(state, actor, option.letter, cell) is not None
    ):
        return state, actor
    return shifted_to(state, actor, cell, option.target_id)


def shifted_to(
    state: BattleState,
    actor: CombatantState,
    cell: hexes.Hex,
    target_id: int | str | None,
) -> tuple[BattleState, CombatantState]:
    """The board with ``actor`` Shifted to ``cell``, as :func:`standing_in`
    gives it, turned to face the figure ``target_id`` names if it is up, as
    the engine turns a figure after its Shift (``TurnRunner.shift_to``, by
    ``movement.turn_towards``)."""
    board, moved = standing_in(state, actor, cell)
    if target_id is not None:
        target = board.by_id(int(target_id))
        if target.active:
            movement.turn_towards(board, moved, target.position)
    return board, moved


@dataclass(frozen=True)
class _Struck:
    """Whom a spell strikes where it lands: all of its damage, or a burst's
    share of it."""

    full: tuple[CombatantState, ...]
    edge: tuple[CombatantState, ...] = ()


class Told(Enum):
    """To whom a hex is named, for the words of the caster's own place."""

    #: The caster, choosing, who casts from where they stand.
    CASTER = auto()
    #: The caster, choosing, who would first Shift to where the board read
    #: has them (:func:`standing_in`), and is still drawn in the old hex.
    CASTER_WHO_SHIFTS = auto()
    #: Everyone, in the log.
    EVERYONE = auto()
    #: Everyone, of a caster who will first Shift to where the board read has
    #: them. The log prints the choice before the Shift.
    EVERYONE_BEFORE_THE_SHIFT = auto()


def aim_payload(
    state: BattleState,
    actor: CombatantState,
    spells: Iterable[Spell],
    told: Told = Told.CASTER,
) -> tuple[dict | None, dict[str, int]]:
    """What the page needs to aim the caster's spells at a hex.

    Args:
        state: The board.
        actor: The caster.
        spells: The spells on the caster's stage, as a recipe or a True cast.
        told: Whether the caster stands in their hex or would Shift to it.

    Returns:
        The payload, or ``None`` when none of the spells may be aimed at a
        hex, and the index of each such spell's area in it by spell key. The
        payload holds:

        * ``hexes``: every hex that may be aimed at, each with its ``hex``,
          the ``name`` a player reads for it, ``at``, where that is after
          "Aimed" (:func:`aimed_where`), and the ``target_id`` of the
          enemy a spell may be aimed at there in place of the hex, so that it
          follows them, or ``None``;
        * ``steps``: the six steps from a hex to the next, each with its
          ``step`` and the ``name`` of its direction;
        * ``areas``: for each different area a spell strikes, whether it
          ``bursts``; ``edge``, the steps from the hex it lands in to each hex
          that takes a share; ``struck``, for each hex (:func:`hex_key`) where
          it would strike anyone, the ids it strikes in ``full`` and at the
          ``edge``, the ``line`` that names them and whether the caster or a
          friend is among them (``own``); ``nobody``, the line for any other
          hex; and ``followed``, for each enemy a spell may be aimed at, by
          id, the same four and the ``hex`` it would land in as they stand
          now. One that strikes a single figure says nothing more of an
          enemy it is aimed at: its ``line`` is empty;
        * ``pressed``: the ``key`` and ``hex`` of the caster's spell that
          stands countered at a hex, which casting it there again presses, or
          ``None``.
    """
    allowed: dict[hexes.Hex, None] = {}
    rules_of: list[BurstRules | None] = []
    area_of: dict[str, int] = {}
    for spell in spells:
        legal = policy.legal_aim_hexes(state, actor, spell.key)
        if not legal:
            continue
        allowed.update(dict.fromkeys(legal))
        if spell.burst not in rules_of:
            rules_of.append(spell.burst)
        area_of[spell.key] = rules_of.index(spell.burst)
    if not allowed:
        return None, {}
    enemies = policy.enemies_by_distance(state, actor)
    cells = tuple(allowed)
    contest = actor.contest
    return (
        {
            "hexes": [
                {
                    "hex": list(cell),
                    "name": hex_name(state, actor, cell, told),
                    "at": aimed_where(state, actor, cell, told),
                    "target_id": next(
                        (
                            enemy.combatant_id
                            for enemy in enemies
                            if cell in enemy.footprint
                        ),
                        None,
                    ),
                }
                for cell in cells
            ],
            "steps": [
                {"step": list(step), "name": name}
                for step, name in zip(
                    hexes.AXIAL_DIRECTIONS, hexes.DIRECTION_NAMES, strict=True
                )
            ],
            "areas": [_area(state, actor, cells, enemies, rules) for rules in rules_of],
            "pressed": (
                {"key": contest.spell_key, "hex": list(contest.target_hex)}
                if contest is not None and contest.target_hex is not None
                else None
            ),
        },
        area_of,
    )


def _who_is_in(state: BattleState, actor: CombatantState, cell: hexes.Hex) -> str:
    """Who besides the caster stands in a hex and who lies there, or ``""``.

    The prone lie there as the unconscious do, and so does a dead body, which
    counts as someone in the hex though nothing strikes it."""
    said = _words()
    there = [
        figure
        for figure in state.combatants
        if figure is not actor and cell in figure.footprint
    ]
    standing = [figure.name for figure in there if figure.active and not figure.prone]
    lying = [figure.name for figure in there if not figure.active or figure.prone]
    return listed(
        [
            named_in(names, one, several)
            for names, one, several in (
                (standing, said.stands, said.stand),
                (lying, said.lies, said.lie),
            )
            if names
        ]
    )


def hex_name(
    state: BattleState,
    actor: CombatantState,
    cell: hexes.Hex,
    told: Told = Told.CASTER,
) -> str:
    """A hex a spell may be aimed at: by who is in it, so that nobody takes a
    spell aimed there to follow them, and by where it lies from the caster.

    Args:
        state: The board.
        actor: The caster.
        cell: The hex.
        told: Who reads it.
    """
    said = _words()
    who = _who_is_in(state, actor, cell)
    if cell == actor.position:
        own = {
            Told.CASTER: said.your_own_hex,
            Told.CASTER_WHO_SHIFTS: said.your_moved_hex,
            Told.EVERYONE: said.their_own_hex,
            Told.EVERYONE_BEFORE_THE_SHIFT: said.their_moved_hex,
        }[told]
        return said.own_hex_where.format(hex=own, who=who) if who else own
    where = profiles.tarmar_hex_bearing(actor.position, cell)
    return said.hex_where.format(who=who, where=where) if who else where


def aimed_where(
    state: BattleState,
    actor: CombatantState,
    cell: hexes.Hex,
    told: Told = Told.CASTER,
) -> str:
    """Where a spell aimed at a hex goes, as it reads after "Aimed": "at" the
    hex, when :func:`hex_name` names it by who is there or as the caster's
    own, and an empty one by how far it is and which way from the caster.

    Args:
        state: The board.
        actor: The caster.
        cell: The hex.
        told: Who reads it.
    """
    said = _words()
    if cell == actor.position or _who_is_in(state, actor, cell):
        return said.at_hex.format(hex=hex_name(state, actor, cell, told))
    origin = {
        Told.CASTER: said.from_you,
        Told.CASTER_WHO_SHIFTS: said.from_you_moved,
        Told.EVERYONE: said.from_them,
        Told.EVERYONE_BEFORE_THE_SHIFT: said.from_them_moved,
    }[told]
    bearing = hexes.bearing(actor.position, cell)
    if bearing.aside is None or bearing.compass is not None:
        return said.hex_from.format(bearing=bearing.text, origin=origin)
    return said.hex_from_off_line.format(
        distance=hexes.hexes_text(bearing.distance),
        origin=origin,
        hexes=bearing.direction_hexes,
        direction=bearing.direction,
        aside_hexes=bearing.aside_hexes,
        aside=bearing.aside,
    )


def cast_aimed_where(
    state: BattleState, actor: CombatantState, cast: Candidate, *, to_caster: bool
) -> str:
    """Where a chosen cast aimed at a hex goes (:func:`aimed_where`), counted
    from the hex it is made from (:func:`cast_from`), or "" when it is aimed
    at none.

    Args:
        state: The board, before any Shift chosen with the cast.
        actor: The caster on it.
        cast: The cast.
        to_caster: Whether the caster reads it, and not everyone in the log.
    """
    if cast.target_hex is None:
        return ""
    board, caster = cast_from(state, actor, cast)
    if caster is actor:
        told = Told.CASTER if to_caster else Told.EVERYONE
    else:
        told = Told.CASTER_WHO_SHIFTS if to_caster else Told.EVERYONE_BEFORE_THE_SHIFT
    return aimed_where(board, caster, cast.target_hex, told)


def _area(
    state: BattleState,
    actor: CombatantState,
    cells: Sequence[hexes.Hex],
    enemies: Sequence[CombatantState],
    rules: BurstRules | None,
) -> dict:
    """One of :func:`aim_payload`'s ``areas``: a burst's, or the one hex of a
    spell that does not burst."""
    own_side = (actor, *state.teammates_of(actor))

    def told(found: _Struck, line: str) -> dict:
        return {
            "full": [figure.combatant_id for figure in found.full],
            "edge": [figure.combatant_id for figure in found.edge],
            "line": line,
            "own": any(figure in own_side for figure in (*found.full, *found.edge)),
        }

    struck = {}
    for cell in cells:
        found = _struck_in(state, cell, rules)
        if found.full or found.edge:
            struck[hex_key(cell)] = told(found, _line(state, actor, found, rules))
    followed = {}
    for enemy in enemies:
        center = burst.center_on(actor, enemy)
        if rules is None:
            # It strikes the one it is aimed at, whoever else is in their hex.
            landing = told(_Struck((enemy,)), "")
        else:
            found = _struck_in(state, center, rules)
            landing = told(found, _line(state, actor, found, rules))
        followed[str(enemy.combatant_id)] = {"hex": list(center), **landing}
    origin = (0, 0)
    return {
        "bursts": rules is not None,
        "edge": [
            list(step)
            for step in hexes.hexes_around(origin, rules.edge_radius if rules else 0)
            if step != origin
        ],
        "struck": struck,
        "followed": followed,
        "nobody": _line(state, actor, _Struck(()), rules),
    }


def _struck_in(
    state: BattleState, cell: hexes.Hex, rules: BurstRules | None
) -> _Struck:
    """Whom a spell landing in ``cell`` strikes. One that does not burst
    strikes the first figure there, as the engine reads the hex."""
    if rules is None:
        return _Struck(tuple(state.figures_in([cell])[:1]))
    struck = burst.burst_at(state, rules, cell).struck
    return _Struck(
        tuple(one.figure for one in struck if one.divisor == 1),
        tuple(one.figure for one in struck if one.divisor != 1),
    )


def _line(
    state: BattleState,
    actor: CombatantState,
    struck: _Struck,
    rules: BurstRules | None,
) -> str:
    """Whom a spell landing in a hex would strike, in a sentence that names
    the caster and their own side as such, and before anyone else."""
    said = _words()
    friends = state.teammates_of(actor)

    def place(figure: CombatantState) -> int:
        """The caster, then their side, then everyone else."""
        return 0 if figure is actor else 1 if figure in friends else 2

    def first(figures: Sequence[CombatantState]) -> int:
        return min(map(place, figures), default=2)

    def named(figures: Sequence[CombatantState]) -> str:
        return listed(
            [
                _struck_name(actor, friends, figure)
                for figure in sorted(figures, key=place)
            ]
        )

    if rules is None:
        if struck.full:
            return said.strikes.format(names=named(struck.full))
        return said.strikes_nobody
    full = said.burst_full.format(names=named(struck.full))
    share = said.half if rules.edge_divisor == 2 else f"1/{rules.edge_divisor}"
    edge = said.burst_edge.format(share=share, names=named(struck.edge))
    if struck.full and struck.edge:
        one, other = (
            (edge, full) if first(struck.edge) < first(struck.full) else (full, edge)
        )
        whom = said.burst_both.format(first=one, second=other)
    elif struck.full:
        whom = full
    else:
        whom = edge if struck.edge else said.burst_nobody
    distances = [band.hexes for band in rules.miss_bands]
    least, most = min(distances), max(distances)
    return said.burst.format(
        struck=whom,
        distance=(
            str(most) if least == most else said.span.format(least=least, most=most)
        ),
    )


def _struck_name(
    actor: CombatantState, friends: Sequence[CombatantState], figure: CombatantState
) -> str:
    """A struck figure as the caster reads it."""
    said = _words()
    if figure is actor:
        return said.you
    if figure in friends:
        sentence = said.friend if figure.active else said.friend_down
    else:
        sentence = said.foe if figure.active else said.foe_down
    return sentence.format(name=figure.name)
