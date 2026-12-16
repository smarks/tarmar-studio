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
move before the spell lands, and the words say so.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from tarmar_engine import burst, hexes, policy
from tarmar_engine.spells import BurstRules, Spell
from tarmar_engine.state import BattleState, CombatantState

from . import profiles
from .wording import SpellAimWords, listed, words


def _words() -> SpellAimWords:
    """The aim's words (``config/battle-rulings.toml``'s ``[spell_aim]``)."""
    return words().spell_aim


def hex_key(cell: hexes.Hex) -> str:
    """A hex as a key of the payload's maps: ``"2,-1"``."""
    return f"{cell[0]},{cell[1]}"


@dataclass(frozen=True)
class _Struck:
    """Whom a spell strikes where it lands: all of its damage, or a burst's
    share of it."""

    full: tuple[CombatantState, ...]
    edge: tuple[CombatantState, ...] = ()


def aim_payload(
    state: BattleState, actor: CombatantState, spells: Iterable[Spell]
) -> tuple[dict | None, dict[str, int]]:
    """What the page needs to aim the caster's spells at a hex.

    Args:
        state: The board.
        actor: The caster.
        spells: The spells on the caster's stage, as a recipe or a True cast.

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
                    "name": hex_name(state, actor, cell),
                    "at": aimed_where(state, actor, cell),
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

    A dead body counts as someone in it, though nothing strikes it."""
    said = _words()
    there = [
        figure
        for figure in state.combatants
        if figure is not actor and cell in figure.footprint
    ]
    standing = [figure.name for figure in there if figure.active]
    lying = [figure.name for figure in there if not figure.active]
    return listed(
        [
            (one if len(names) == 1 else several).format(names=listed(names))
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
    *,
    in_the_log: bool = False,
) -> str:
    """A hex a spell may be aimed at: by who is in it, so that nobody takes a
    spell aimed there to follow them, and by where it lies from the caster.

    Args:
        state: The board.
        actor: The caster.
        cell: The hex.
        in_the_log: Whether everyone reads it, and not the caster alone.
    """
    said = _words()
    who = _who_is_in(state, actor, cell)
    if cell == actor.position:
        own = said.their_own_hex if in_the_log else said.your_own_hex
        return said.own_hex_where.format(hex=own, who=who) if who else own
    where = profiles.tarmar_hex_bearing(actor.position, cell)
    return said.hex_where.format(who=who, where=where) if who else where


def aimed_where(
    state: BattleState,
    actor: CombatantState,
    cell: hexes.Hex,
    *,
    in_the_log: bool = False,
) -> str:
    """Where a spell aimed at a hex goes, as it reads after "Aimed": "at" the
    hex, when :func:`hex_name` names it by who is there or as the caster's
    own, and an empty one by how far it is and which way from the caster.

    Args:
        state: The board.
        actor: The caster.
        cell: The hex.
        in_the_log: Whether everyone reads it, and not the caster alone.
    """
    said = _words()
    if cell == actor.position or _who_is_in(state, actor, cell):
        return said.at_hex.format(
            hex=hex_name(state, actor, cell, in_the_log=in_the_log)
        )
    origin = said.from_them if in_the_log else said.from_you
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
