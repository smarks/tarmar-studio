"""Refining a monster's own stat block by hand (issue #427).

A figure on the dashboard fights from its own copy of a bestiary beast's
numbers (:mod:`expeditions.figures`). The Refine form lets a Game Master
change that copy: an ogre with a better hide, a wolf that has lost its bite.
Nothing here rolls and nothing is made up: every value is one he typed, held
to the shape a stat block has, an armour tier the rules name and a weapon
class the combat matrix has a row for. An attack's damage is text, as the
bestiary writes it, and may be prose.

Only the figure changes: the bestiary's beast is untouched, and the next
monster of it is varied from the beast, not from this one.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from django.db.backends.base.operations import BaseDatabaseOperations

from bestiary.models import Beast
from characters.combat import ARMOUR_TIERS, MATRIX
from common.helpers import column_length, database_integer

from .encounters import PAYLOAD_FIGURE, standing_figure, stat_labels
from .events import record_event
from .figures import (
    ARMOUR_TIER,
    ATTACK_DAMAGE,
    ATTACK_FIELDS,
    ATTACK_NAME,
    ATTACK_WEAPON_CLASS,
    ATTACKS,
    FATIGUE_POOL,
    NUMBER_LEASTS,
    SPECIAL_ABILITIES,
    block_mark,
    validate_stats,
)
from .models import KIND_FIGURE_REFINED, ExpeditionEvent
from .services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    ExpeditionRefusal,
    last_save_change,
    locked,
    one_line_breaks,
    save_on_record,
)
from .wording import words

#: The most attacks a refined figure has. The catalog's fullest beast has
#: four; this leaves room to add without letting a card grow without end.
MAX_ATTACKS = 8
#: Room for an attack's name: a beast's own name is no longer.
ATTACK_NAME_MAX_LENGTH = column_length(Beast, "name")
#: Room for an attack's damage as written. The catalog's longest runs to
#: under two hundred characters of prose.
ATTACK_DAMAGE_MAX_LENGTH = 500
#: Room for the special abilities.
SPECIAL_ABILITIES_MAX_LENGTH = 2000
#: The most a number of a stat block may be: what the bestiary's own columns
#: hold, since a stat block is a copy of one of its rows.
NUMBER_MAXIMUM: int = BaseDatabaseOperations.integer_field_ranges[
    Beast._meta.get_field(FATIGUE_POOL).get_internal_type()
][1]

#: The form's field that says which block it was drawn from
#: (:func:`expeditions.figures.block_mark`).
WAS = "was"

#: What the form calls an attack's fields: ``attack_<place>_<key>``, the
#: places counted from 1 in the order the card lists the attacks. A place is
#: one or two ASCII digits and nothing else: a body's key is whatever its
#: sender wrote, and a run of digits without end is no number ``int`` will
#: read, nor is a digit of another script a place the form ever drew. A key
#: of any other shape is no field of the form, and is passed over.
_ATTACK_FIELD = re.compile(rf"^attack_([0-9]{{1,2}})_({'|'.join(ATTACK_FIELDS)})$")


@dataclass(frozen=True)
class RefineForm:
    """What the Refine form offers and holds its boxes to.

    Attributes:
        armour_tiers: The armour tiers the rules name.
        weapon_classes: The rows of the combat matrix.
        number_maximum: The most any number may be.
        max_attacks: The most attacks a figure has.
        attack_name_max_length: Room for an attack's name.
        attack_damage_max_length: Room for an attack's damage as written.
        abilities_max_length: Room for the special abilities.
    """

    armour_tiers: tuple[str, ...]
    weapon_classes: tuple[str, ...]
    number_maximum: int
    max_attacks: int
    attack_name_max_length: int
    attack_damage_max_length: int
    abilities_max_length: int


def refine_form() -> RefineForm:
    """The Refine form's choices and limits, from the loaded rules."""
    return RefineForm(
        armour_tiers=tuple(ARMOUR_TIERS),
        weapon_classes=tuple(MATRIX),
        number_maximum=NUMBER_MAXIMUM,
        max_attacks=MAX_ATTACKS,
        attack_name_max_length=ATTACK_NAME_MAX_LENGTH,
        attack_damage_max_length=ATTACK_DAMAGE_MAX_LENGTH,
        abilities_max_length=SPECIAL_ABILITIES_MAX_LENGTH,
    )


def attack_field(place: int, key: str) -> str:
    """The form field of one part of the attack at ``place`` (from 1)."""
    return f"attack_{place}_{key}"


def _text(value: str) -> str:
    """A text as a box of the form gives it back: its line breaks one way
    and its ends trimmed."""
    return one_line_breaks(value).strip()


def _given_text(value: object) -> str:
    """A text box's value off the form (:func:`_text`).

    Raises:
        ExpeditionRefusal: It is not text. Read as nothing typed, it would
            empty what the box holds: a figure's special abilities, or an
            attack, which a cleared name and damage take off.
    """
    if not isinstance(value, str):
        raise ExpeditionRefusal(words().refusals.refine_not_text)
    return _text(value)


def _number(given: object, name: str, label: str) -> int:
    """One number off the form, held to its range.

    Raises:
        ExpeditionRefusal: It is no whole number, or outside its range.
    """
    least = NUMBER_LEASTS[name]
    refusal = ExpeditionRefusal(
        words().refusals.refine_number.format(
            stat=label, least=least, most=NUMBER_MAXIMUM
        )
    )
    try:
        number = database_integer(given)
    except ValueError:
        raise refusal from None
    if not least <= number <= NUMBER_MAXIMUM:
        raise refusal
    return number


def _attacks(given: Mapping[str, object]) -> list[dict[str, str]] | None:
    """The attacks the form lists, or ``None`` when it names none of their
    fields and so leaves them as they are.

    A row with neither a name nor a damage is no attack: that is how one is
    taken off, and what the form's spare row is until it is filled.

    Raises:
        ExpeditionRefusal: An attack with no name, a weapon class the combat
            matrix has no row for, a text too long or no text at all, or too
            many attacks.
    """
    rows: dict[int, dict[str, str]] = {}
    for field_name, value in given.items():
        found = _ATTACK_FIELD.fullmatch(field_name)
        if found is not None:
            place, key = int(found.group(1)), found.group(2)
            rows.setdefault(place, {})[key] = _given_text(value)
    if not rows:
        return None
    refusals = words().refusals
    attacks: list[dict[str, str]] = []
    for _place, row in sorted(rows.items()):
        name = row.get(ATTACK_NAME, "")
        damage = row.get(ATTACK_DAMAGE, "")
        if not name and not damage:
            continue
        if not name:
            raise ExpeditionRefusal(refusals.refine_attack_name_required)
        if len(name) > ATTACK_NAME_MAX_LENGTH:
            raise ExpeditionRefusal(
                refusals.refine_attack_name_too_long.format(
                    maximum=ATTACK_NAME_MAX_LENGTH
                )
            )
        if len(damage) > ATTACK_DAMAGE_MAX_LENGTH:
            raise ExpeditionRefusal(
                refusals.refine_damage_too_long.format(maximum=ATTACK_DAMAGE_MAX_LENGTH)
            )
        weapon_class = row.get(ATTACK_WEAPON_CLASS, "")
        if weapon_class not in MATRIX:
            raise ExpeditionRefusal(refusals.refine_unknown_class.format(attack=name))
        attacks.append(
            {
                ATTACK_NAME: name,
                ATTACK_DAMAGE: damage,
                ATTACK_WEAPON_CLASS: weapon_class,
            }
        )
    if len(attacks) > MAX_ATTACKS:
        raise ExpeditionRefusal(
            refusals.refine_too_many_attacks.format(maximum=MAX_ATTACKS)
        )
    return attacks


def _trimmed(attack: Mapping[str, str]) -> dict[str, str]:
    """An attack as the form would send it back untouched."""
    return {key: _text(text) for key, text in attack.items()}


def refined_stats(before: Mapping[str, Any], given: Mapping[str, object]) -> dict:
    """A stat block with what the Refine form sent written over it.

    A field the form does not send is left as it is, so a request may change
    one number alone.

    Args:
        before: The figure's stat block now.
        given: The form's fields: each number and the armour tier by its key
            in the stat block, ``special_abilities``, and the attacks as
            :func:`attack_field` names them.

    Returns:
        The new stat block, sharing nothing with ``before``.

    Raises:
        ExpeditionRefusal: In the Game Master's words, for a number that is
            no whole number in its range, an armour tier the rules do not
            name, or an attack :func:`_attacks` refuses.
    """
    after = copy.deepcopy(dict(before))
    labels = stat_labels()
    for name in NUMBER_LEASTS:
        if name in given:
            after[name] = _number(given[name], name, labels[name])
    if ARMOUR_TIER in given:
        if given[ARMOUR_TIER] not in ARMOUR_TIERS:
            raise ExpeditionRefusal(words().refusals.refine_unknown_tier)
        after[ARMOUR_TIER] = given[ARMOUR_TIER]
    if SPECIAL_ABILITIES in given:
        abilities = _given_text(given[SPECIAL_ABILITIES])
        if len(abilities) > SPECIAL_ABILITIES_MAX_LENGTH:
            raise ExpeditionRefusal(
                words().refusals.refine_abilities_too_long.format(
                    maximum=SPECIAL_ABILITIES_MAX_LENGTH
                )
            )
        # A text the form sent back untouched is left exactly as stored,
        # whatever space the catalog wrote at its ends.
        if abilities != _text(before[SPECIAL_ABILITIES]):
            after[SPECIAL_ABILITIES] = abilities
    attacks = _attacks(given)
    if attacks is not None and attacks != [
        _trimmed(attack) for attack in before[ATTACKS]
    ]:
        after[ATTACKS] = attacks
    return after


def _change_lines(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """What the log says under a refinement: each number that changed, then
    that the attacks or the special abilities did."""
    said = words().log
    lines = [
        said.stat_change.format(stat=label, before=before[name], after=after[name])
        for name, label in stat_labels().items()
        if before[name] != after[name]
    ]
    if before[ATTACKS] != after[ATTACKS]:
        lines.append(said.refined_attacks)
    if before[SPECIAL_ABILITIES] != after[SPECIAL_ABILITIES]:
        lines.append(said.refined_abilities)
    return lines


def refine_figure(
    expedition_id: int, actor: Any, figure_id: int, given: Mapping[str, object]
) -> ExpeditionEvent | None:
    """Change a monster's own stat block to what the Refine form says.

    What the figure has lost stays as it is, so a pool made smaller leaves it
    hurt by as much as before.

    The form says which block it was drawn from (``was``), and is refused
    when the figure's block is no longer that one: another tab or another
    Game Master has changed it since, and a save of every box would write
    the old values back over theirs. The notes box is held the same way.

    Args:
        expedition_id: The expedition's primary key.
        actor: The account making the change.
        figure_id: The figure.
        given: The form's fields (:func:`refined_stats`), and ``was``.

    Returns:
        The log line, with what changed under it; ``None`` when the form
        says what the stat block already holds, and nothing was written.

    Raises:
        ExpeditionFigure.DoesNotExist: No such figure stands here.
        ExpeditionRefusal: The figure is a person, whose numbers are their
            sheet's; the form was drawn from a block the figure no longer
            has, or does not say which; or it holds something a stat block
            may not.
    """
    with locked(expedition_id, actor) as expedition:
        figure = standing_figure(expedition, figure_id)
        if not figure.is_monster:
            raise ExpeditionRefusal(
                words().refusals.refine_person.format(name=figure.display_name)
            )
        before = copy.deepcopy(figure.stats)
        if given.get(WAS) != block_mark(before):
            raise ExpeditionRefusal(words().refusals.changed_elsewhere)
        after = refined_stats(before, given)
        if after == before:
            return None
        # What the refusals above let through is a stat block the board can
        # seat; anything else is a fault here, not something he typed.
        validate_stats(after)
        saved = save_on_record(figure)
        figure.stats = after
        figure.save(update_fields=["stats"])
        return record_event(
            expedition,
            KIND_FIGURE_REFINED,
            actor=actor,
            payload={
                PAYLOAD_FIGURE: figure.pk,
                PAYLOAD_BEFORE: before,
                PAYLOAD_AFTER: after,
                **last_save_change(saved, figure),
            },
            lines=_change_lines(before, after),
            name=figure.display_name,
        )
