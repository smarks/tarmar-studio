"""Where a caster may aim, and whom each aim would strike (#365, #368).

The menu offers an aimed spell at each enemy; a player may aim it at any hex
besides. This module reads, for every hex the engine allows, what the hex is
called, the enemy a click on it names, and whom a spell landing there would
strike, so the page draws and says it before anything is sent and works
nothing out itself. Whom a burst strikes is the engine's one reading of it
(``tarmar_engine.burst``), which the turn and the computer's fighters use too.

All of it is the board as it stands while the player chooses. A figure may
move before the spell lands, and the words say so.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from tarmar_engine import burst, hexes, policy
from tarmar_engine.spells import BurstRules, Spell
from tarmar_engine.state import BattleState, CombatantState

from . import profiles, turn_menu
from .wording import SpellAimWords, listed, words


def _words() -> SpellAimWords:
    """The aim's words (``config/battle-rulings.toml``'s ``[spell_aim]``)."""
    return words().spell_aim


def hex_key(cell: hexes.Hex) -> str:
    """A hex as a key of the payload's maps: ``"2,-1"``."""
    return f"{cell[0]},{cell[1]}"


@dataclass(frozen=True)
class _Struck:
    """Whom a spell landing in one hex strikes: all of its damage, or a
    burst's share of it."""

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
          the ``name`` a player reads for it, and the ``target_id`` of the
          enemy a click on it names in place of the hex, so that the spell
          follows them, or ``None``;
        * ``centers``: for each enemy the menu may name, by id, the hex a
          spell aimed at them would burst in as they stand now;
        * ``areas``: for each different area a spell strikes, ``edge``, the
          steps from the hex it lands in to each hex that takes a share;
          ``struck``, for each hex (:func:`hex_key`) where it would strike
          anyone, the ids it strikes in ``full`` and at the ``edge`` and the
          ``line`` that names them; and ``nobody``, the line for any other;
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
                    "name": _hex_name(state, actor, cell),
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
            "centers": {
                str(enemy.combatant_id): list(burst.center_on(actor, enemy))
                for enemy in enemies
            },
            "areas": [_area(state, actor, cells, rules) for rules in rules_of],
            "pressed": (
                {"key": contest.spell_key, "hex": list(contest.target_hex)}
                if contest is not None and contest.target_hex is not None
                else None
            ),
        },
        area_of,
    )


def _hex_name(state: BattleState, actor: CombatantState, cell: hexes.Hex) -> str:
    """A hex as the player aims at it: by who is in it, so that nobody takes a
    spell aimed there to follow them, and by where it lies from the caster.

    A fallen body counts as someone in it, though nothing strikes it."""
    said = _words()
    there = [
        figure
        for figure in state.combatants
        if figure is not actor and cell in figure.footprint
    ]
    if cell == actor.position or not there:
        return turn_menu.aimed_hex_name(actor, cell)
    if len(there) > 1:
        sentence = said.hex_several
    elif there[0].active:
        sentence = said.hex_stands
    else:
        sentence = said.hex_lies
    return sentence.format(
        names=listed([one.name for one in there]),
        where=profiles.tarmar_hex_bearing(actor.position, cell),
    )


def _area(
    state: BattleState,
    actor: CombatantState,
    cells: Sequence[hexes.Hex],
    rules: BurstRules | None,
) -> dict:
    """One of :func:`aim_payload`'s ``areas``: a burst's, or the one hex of a
    spell that does not burst."""
    struck = {}
    for cell in cells:
        found = _struck_in(state, cell, rules)
        if found.full or found.edge:
            struck[hex_key(cell)] = {
                "full": [figure.combatant_id for figure in found.full],
                "edge": [figure.combatant_id for figure in found.edge],
                "line": _line(state, actor, found, rules),
            }
    origin = (0, 0)
    return {
        "edge": [
            list(step)
            for step in hexes.hexes_around(origin, rules.edge_radius if rules else 0)
            if step != origin
        ],
        "struck": struck,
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
    the caster and their own side as such."""
    said = _words()
    friends = state.teammates_of(actor)

    def named(figures: Sequence[CombatantState]) -> str:
        return listed([_struck_name(actor, friends, figure) for figure in figures])

    if rules is None:
        if struck.full:
            return said.strikes.format(names=named(struck.full))
        return said.strikes_nobody
    parts = []
    if struck.full:
        parts.append(said.burst_full.format(names=named(struck.full)))
    if struck.edge:
        share = said.half if rules.edge_divisor == 2 else f"1/{rules.edge_divisor}"
        parts.append(said.burst_edge.format(share=share, names=named(struck.edge)))
    distances = [band.hexes for band in rules.miss_bands]
    least, most = min(distances), max(distances)
    return said.burst.format(
        struck=" ".join(parts) or said.burst_nobody,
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
