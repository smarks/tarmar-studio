"""A monster's own stat block, as the adventure dashboard keeps it (issue #427).

A figure on the dashboard fights from a copy of its beast's numbers, taken
when it is generated (:func:`stats_of`), and never from the bestiary's row
again. The copy holds the fields the board's seat function reads
(``battle.adaptation.snapshot_beast``), the attacks and the special abilities
as the catalog writes them, and nothing else. :func:`validate_stats` holds
every copy to that shape before it is stored, so what a later slice seats in a
fight is something the combat matrix can price.

Pure Python: this module knows a beast only by its attributes and a stat
block only as a dictionary, and touches no table.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from characters.combat import ARMOUR_TIERS, MATRIX
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS, CORE_ATTRIBUTE_FIELDS

#: The stat block's keys, each the ``bestiary.models.Beast`` field it copies.
FATIGUE_POOL = "fatigue_pool"
BODY_POOL = "body_pool"
ARMOUR_TIER = "armour_tier"
STOPS = "stops"
SIZE_HEXES = "size_hexes"
MOVEMENT = "movement"
ATTACKS = "attacks"
SPECIAL_ABILITIES = "special_abilities"

#: The whole numbers that may not be below 1: nothing has a pool, an
#: attribute or a size of nothing.
POSITIVE_NUMBER_FIELDS: tuple[str, ...] = (
    *CHARACTER_ATTRIBUTE_FIELDS,
    FATIGUE_POOL,
    BODY_POOL,
    SIZE_HEXES,
)
#: The whole numbers that may be 0: a rooted plant does not move, and bare
#: hide stops nothing.
NUMBER_FIELDS_FROM_NONE: tuple[str, ...] = (STOPS, MOVEMENT)
#: The least each whole number of a stat block may be, by its key.
NUMBER_LEASTS: dict[str, int] = {
    **dict.fromkeys(POSITIVE_NUMBER_FIELDS, 1),
    **dict.fromkeys(NUMBER_FIELDS_FROM_NONE, 0),
}
#: Every key of a stat block.
STAT_FIELDS: tuple[str, ...] = (
    *POSITIVE_NUMBER_FIELDS,
    *NUMBER_FIELDS_FROM_NONE,
    ARMOUR_TIER,
    ATTACKS,
    SPECIAL_ABILITIES,
)
#: How long a stat block's mark is (:func:`block_mark`): enough that two
#: blocks of one figure never share one by chance.
BLOCK_MARK_LENGTH = 16
#: One attack's keys, as the catalog writes an attack.
ATTACK_NAME = "name"
ATTACK_DAMAGE = "damage"
ATTACK_WEAPON_CLASS = "weapon_class"
ATTACK_FIELDS: tuple[str, ...] = (ATTACK_NAME, ATTACK_DAMAGE, ATTACK_WEAPON_CLASS)


class StatsInvalid(ValueError):
    """A stat block that is not one the dashboard may store.

    Raised for whoever wrote the code that built it. What a Game Master
    types into the Refine form is refused in his own words before it gets
    here (:mod:`expeditions.refine`).
    """


def stats_of(beast: Any) -> dict[str, Any]:
    """A beast's numbers as a figure's own stat block.

    Args:
        beast: A ``bestiary.models.Beast``, or anything with its fields.

    Returns:
        A new dictionary of :data:`STAT_FIELDS`, sharing nothing with the
        beast: its attacks are copied entry by entry.
    """
    stats = {name: getattr(beast, name) for name in STAT_FIELDS}
    stats[ATTACKS] = [dict(attack) for attack in beast.attacks]
    return stats


def _is_whole_number(value: object) -> bool:
    """Whether ``value`` is an ``int`` and not a ``bool``."""
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_attack(attack: object, place: int) -> None:
    """Hold one attack to the catalog's shape and the matrix's classes."""
    if not isinstance(attack, Mapping) or set(attack) != set(ATTACK_FIELDS):
        raise StatsInvalid(
            f"attack {place} must hold exactly {', '.join(ATTACK_FIELDS)}"
        )
    for name in (ATTACK_NAME, ATTACK_DAMAGE):
        if not isinstance(attack[name], str):
            raise StatsInvalid(f"attack {place}'s {name} must be text")
    if attack[ATTACK_WEAPON_CLASS] not in MATRIX:
        raise StatsInvalid(
            f"attack {place}'s weapon class {attack[ATTACK_WEAPON_CLASS]!r} "
            "is not a row of the combat matrix"
        )


def validate_stats(stats: object) -> None:
    """Hold a stat block to the shape a figure may be stored with.

    The damage of an attack is text and may be prose: many catalog attacks
    carry words beyond dice, and some no dice at all, so none are demanded.

    Args:
        stats: The stat block to check.

    Raises:
        StatsInvalid: It is not a dictionary of exactly :data:`STAT_FIELDS`,
            a number is not a whole number in its range, the armour tier is
            not one the rules name, or an attack is not the catalog's shape
            with a weapon class the combat matrix has.
    """
    if not isinstance(stats, Mapping) or set(stats) != set(STAT_FIELDS):
        raise StatsInvalid(f"a stat block holds exactly {', '.join(STAT_FIELDS)}")
    for name, least in NUMBER_LEASTS.items():
        if not _is_whole_number(stats[name]) or stats[name] < least:
            raise StatsInvalid(f"{name} must be a whole number, {least} or more")
    if stats[ARMOUR_TIER] not in ARMOUR_TIERS:
        raise StatsInvalid(f"armour tier {stats[ARMOUR_TIER]!r} is not a tier")
    if not isinstance(stats[SPECIAL_ABILITIES], str):
        raise StatsInvalid("special abilities must be text")
    attacks = stats[ATTACKS]
    if not isinstance(attacks, Sequence) or isinstance(attacks, str):
        raise StatsInvalid("attacks must be a list")
    for place, attack in enumerate(attacks, start=1):
        _validate_attack(attack, place)


def block_mark(stats: Mapping[str, Any]) -> str:
    """A short mark of a stat block as it stands.

    The Refine form carries the mark of the block it was drawn from, and a
    save is taken only while the figure's block still has that mark: two
    blocks that differ in anything have different marks. It is no secret
    and guards nothing but a stale page.
    """
    written = json.dumps(stats, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(written.encode()).hexdigest()[:BLOCK_MARK_LENGTH]


@dataclass(frozen=True)
class AttributeReading:
    """One attribute as a card prints it: its short name and its score."""

    short_name: str
    score: int


def attribute_readings(stats: Mapping[str, Any]) -> list[AttributeReading]:
    """The six attributes of a stat block, in the sheet's order.

    Args:
        stats: A valid stat block.

    Returns:
        One reading for each attribute, named as the sheet abbreviates it.
    """
    return [
        AttributeReading(short_name=short_name, score=stats[field_name])
        for field_name, short_name in CORE_ATTRIBUTE_FIELDS
    ]
