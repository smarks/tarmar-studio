"""A roll as a sentence a player can read (tarmar-studio #410).

The engine logs a roll as "Fena damage 2d6: [4, 1] = 5". That message stays the
event's own, stored as the engine wrote it, and the Games Master's battle
report reads it so. The battle page shows what is built here from the roll's
stored payload, in the configured words (``config/battle-rulings.toml``'s
``[battle_log.rolls]`` and the tables after it): "Fena rolls for damage with the
Shortsword: two six-sided dice came up 4 and 1, which makes 5".

A roll logged before the engine stored all of :data:`ROLL_KEYS`, or one for a
purpose the words have no opening for, keeps the engine's message. One line
that is no roll is told here too: a figure that set out to fight hand-to-hand
or to grapple and found no way in, whose own line never said what that takes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from tarmar_engine.dice import parse_dice_expression
from tarmar_engine.state import WeaponState

from common.number_words import number_in_words
from common.prose_list import listed_in_words

from .models import BattleEvent
from .wording import words

#: The payload keys a roll's sentence is built from, as the engine's
#: ``emit_roll`` writes them.
PURPOSE_KEY = "purpose"
SPECIFICATION_KEY = "specification"
FACES_KEY = "faces"
MODIFIER_KEY = "modifier"
TOTAL_KEY = "total"
TARGET_NUMBER_KEY = "target_number"
VERSUS_KEY = "versus"
ROLL_UNDER_KEY = "roll_under"
OUTCOME_KEY = "outcome"
ROLL_KEYS = frozenset(
    {
        PURPOSE_KEY,
        SPECIFICATION_KEY,
        FACES_KEY,
        MODIFIER_KEY,
        TOTAL_KEY,
        TARGET_NUMBER_KEY,
        VERSUS_KEY,
        ROLL_UNDER_KEY,
        OUTCOME_KEY,
    }
)

#: What stands between a roll's sentence and its outcome, as the engine writes
#: it.
OUTCOME_SEPARATOR = " — "

#: The purposes whose roll says what it was made with, and the key the figure's
#: own line before it names that by: a blow's its weapon, a cast's its spell.
DAMAGE_PURPOSE = "damage"
SPELL_PURPOSES = frozenset({"spell damage", "spell scatter", "healing", "spell aim"})
ATTACK_ROLL_KEY = "attack_roll"
WEAPON_KEY = "weapon"
SPELL_KEY = "spell"

#: What the engine calls the weapon of a figure with none in hand.
BARE_HANDS = WeaponState().name

#: What ``versus`` holds for a roll against a Target Number; any other value is
#: the attribute the roll is measured by.
TARGET_NUMBER = "TN"

#: The payload keys of a figure that found no way into hand-to-hand, for a
#: strike or a charge and for a grapple, and the one that names the enemy. The
#: first is written too for a strike at an enemy who has moved out of reach. A
#: grapple is refused for other reasons, which its own line gives.
HTH_REFUSED_KEY = "hth_refused"
GRAPPLE_REFUSED_KEY = "grapple_refused"
NO_ENTRY = "no_entry"
TARGET_KEY = "target"

#: How a line finds the name of the spell its payload's key names, or None
#: for one the loaded canon does not hold.
SpellNamer = Callable[[str], str | None]


def _line_before(
    events: Sequence[BattleEvent], index: int, key: str
) -> Mapping[str, Any]:
    """The payload of the figure's nearest earlier action this turn that holds
    ``key``, or an empty one.

    Args:
        events: One battle's events, in the order they were logged.
        index: The roll's place among them.
        key: What the payload must hold.
    """
    roll = events[index]
    for earlier in reversed(events[:index]):
        if earlier.turn != roll.turn:
            break
        payload = earlier.payload or {}
        if (
            earlier.event_type == BattleEvent.ACTION
            and earlier.actor == roll.actor
            and key in payload
        ):
            return payload
    return {}


def _made_with(
    events: Sequence[BattleEvent], index: int, purpose: str, spell_name: SpellNamer
) -> str | None:
    """ "the Shortsword", "Fire Bolt": what the roll at ``index`` was made
    with, or None where its purpose names nothing or no line before it says."""
    if purpose == DAMAGE_PURPOSE:
        blow = _line_before(events, index, ATTACK_ROLL_KEY)
        weapon = blow.get(WEAPON_KEY)
        if not weapon:
            return None
        menu = words().turn_menu
        if weapon == BARE_HANDS:
            return menu.bare_hands
        return menu.the_weapon.format(weapon=weapon)
    if purpose in SPELL_PURPOSES:
        cast = _line_before(events, index, SPELL_KEY)
        return spell_name(str(cast[SPELL_KEY])) if cast else None
    return None


def _dice_line(payload: Mapping[str, Any]) -> str:
    """What the dice came up, what was added, and what was needed."""
    said = words().battle_log
    faces = [str(face) for face in payload[FACES_KEY]]
    _count, sides, _modifier = parse_dice_expression(payload[SPECIFICATION_KEY])
    if len(faces) == 1:
        line = said.one_die.format(sides=number_in_words(sides), face=faces[0])
    else:
        line = said.several_dice.format(
            count=number_in_words(len(faces)),
            sides=number_in_words(sides),
            faces=listed_in_words(faces, and_word=words().common.and_word),
        )
    modifier, total = payload[MODIFIER_KEY], payload[TOTAL_KEY]
    if modifier:
        summed = said.dice_plus if modifier > 0 else said.dice_minus
        line = summed.format(line=line, modifier=abs(modifier), total=total)
    elif len(faces) > 1:
        line = said.dice_total.format(line=line, total=total)
    needed = payload[TARGET_NUMBER_KEY]
    if needed is None:
        return line
    if not payload[ROLL_UNDER_KEY]:
        return said.needed_or_more.format(line=line, needed=needed)
    if payload[VERSUS_KEY] == TARGET_NUMBER:
        return said.needed_or_less.format(line=line, needed=needed)
    return said.needed_or_less_on.format(
        line=line, needed=needed, attribute=payload[VERSUS_KEY]
    )


def roll_line(
    events: Sequence[BattleEvent], index: int, spell_name: SpellNamer
) -> str | None:
    """The sentence the roll at ``index`` reads as, or None to keep its message.

    Args:
        events: One battle's events, in the order they were logged: a damage
            roll is named by the blow before it.
        index: The roll's place among them.
        spell_name: Finds a spell's name by its key.

    Returns:
        The sentence, its outcome after :data:`OUTCOME_SEPARATOR` where it has
        one; None for a roll whose payload does not hold all of
        :data:`ROLL_KEYS`, or whose purpose the words have no opening for.
    """
    roll = events[index]
    payload = roll.payload or {}
    if not payload.keys() >= ROLL_KEYS:
        return None
    said = words().battle_log
    purpose = payload[PURPOSE_KEY]
    opening = said.rolls.get(purpose)
    if opening is None:
        return None
    made_with = _made_with(events, index, purpose, spell_name)
    if made_with is not None and purpose in said.rolls_with:
        opening = said.rolls_with[purpose]
    line = said.roll.format(
        opening=opening.format(name=roll.actor, made_with=made_with),
        dice=_dice_line(payload),
    )
    outcome = payload[OUTCOME_KEY]
    return f"{line}{OUTCOME_SEPARATOR}{outcome}" if outcome else line


def found_no_way_in(event: BattleEvent) -> bool:
    """Is this the line of a figure that could not get in close to fight
    hand-to-hand or to grapple?"""
    payload = event.payload or {}
    return bool(payload.get(HTH_REFUSED_KEY)) or (
        payload.get(GRAPPLE_REFUSED_KEY) == NO_ENTRY
    )


def _no_way_in_close(event: BattleEvent, names: Mapping[int, str]) -> str | None:
    """What getting in close would have taken, or None for an enemy the battle
    no longer names."""
    target = names.get((event.payload or {}).get(TARGET_KEY, 0))
    if target is None:
        return None
    return words().battle_log.no_way_in_close.format(name=event.actor, target=target)


def tell_in_full(
    events: Sequence[BattleEvent], names: Mapping[int, str], spell_name: SpellNamer
) -> None:
    """Give each roll, and each failed way in close, its sentence.

    It is written to ``said_as``, which ``BattleEvent.log_line`` prints in
    place of the engine's message; an event without one keeps the message.

    Args:
        events: One battle's events, in the order they were logged.
        names: Its figures' names by id.
        spell_name: Finds a spell's name by its key.
    """
    for index, event in enumerate(events):
        if event.event_type == BattleEvent.ROLL:
            event.said_as = roll_line(events, index, spell_name)
        elif found_no_way_in(event):
            event.said_as = _no_way_in_close(event, names)
