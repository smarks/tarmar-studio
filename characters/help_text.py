"""Short help text for game-specific UI elements on the character sheet.

Rendered next to each labelled element by `characters/templates/characters/_help.html`
as a `<details>` disclosure so the panel is state-driven (persists until the
user closes it) and needs no JavaScript.

Keep entries short: a few short sentences. The wiki has the full rules.

Every sentence of every entry is configured wording, in the ``[help_text]``
table of ``config/characters-refusals.toml`` (tarmar-studio #230, #208, #201),
and this module writes none: it fills the loaded rules' numbers and the role
names into the sentences. The numbers a canon rules file holds are built from
the loaded rules when the help is first asked for (issue #68), never at
import. The entries that state no number a rules file holds (the injury bands
and the survival save, the casting dice, Body's 2/3, Physical and Mental's
halves, the Appearance roll, the skill cost ladder (1, 3, 6, ...), and the aim
and dodge formulas, which are the engine's, stages 6 and 7) are the keys
ending ``_help``, each filled with the role names and the engine's survival
save and casting dice (issue #168) only. What is said of the
skills only a Game Master starts is filled with the canon's list. Each core
attribute's help is what the Attributes rules page says it governs, then its
part in Fatigue, how it counts in checks and, for INT, the literacy check,
each filled from the loaded rules; the checks sentences are the skill check's
help's too, so the rule is stated once. The words that join a list ("and",
"or") are the battle page's (``common.and_word`` and ``common.or_word`` in
``config/battle-rulings.toml``).

The words are Django settings and are read only when the help is first asked
for: this module is imported where there are none (the command-line Games
Master), so nothing here may read them while it imports.
"""

import functools
from collections.abc import Mapping
from dataclasses import fields, replace
from types import MappingProxyType
from typing import TYPE_CHECKING

from tarmar_engine.engine import CASTING_DICE, SURVIVAL_SAVE_DICE

from characters.constants import (
    CORE_ATTRIBUTE_FIELDS,
    MINOR_INJURY_ROLL_PENALTY,
    SEVERE_INJURY_ROLL_PENALTY,
)
from characters.equipment_rules import equipment_rules
from characters.rules import (
    LITERACY_ATTRIBUTE,
    character_rules,
    game_master_origins_in_words,
)
from characters.skill_rules import skill_rules
from characters.skills import ARCANE_SKILL_NAME
from common.number_words import number_in_words
from common.prose_list import listed_in_words
from common.roles import with_role_names
from common.signed_numbers import signed
from reference.rules_file import derived_from_rules

if TYPE_CHECKING:
    # Only for annotations: this module is imported where there are no
    # Django settings (the command-line Games Master).
    from characters.refusal_words import HelpTextWords, InjuryTableWords

#: What ends the ``[help_text]`` key of an entry that states no number a rules
#: file holds: ``body_help`` is the help beside Body, whole.
WRITTEN_KEY_SUFFIX = "_help"

#: What ends the ``[help_text]`` key that says what an attribute governs:
#: ``strength_governs`` for STR, and so on for each field name.
GOVERNS_KEY_SUFFIX = "_governs"


def _written_help(words: "HelpTextWords") -> Mapping[str, str]:
    """The entries that state no number a rules file holds: each ``*_help``
    key of the configured words, under its name without the ending, with the
    engine's survival save and casting dice filled in where it names them
    (issue #168).

    Args:
        words: The configured help words.
    """
    # Imported here: the words' module reads Django settings, and this module
    # is imported where there are none (the command-line Games Master).
    from characters.refusal_words import CASTING_DICE_NAME, SURVIVAL_SAVE_DICE_NAME

    dice = {
        SURVIVAL_SAVE_DICE_NAME: SURVIVAL_SAVE_DICE,
        CASTING_DICE_NAME: CASTING_DICE,
    }
    return {
        word_field.name.removesuffix(WRITTEN_KEY_SUFFIX): with_role_names(
            getattr(words, word_field.name), **dice
        )
        for word_field in fields(words)
        if word_field.name.endswith(WRITTEN_KEY_SUFFIX)
    }


def _governed_by_a_skill(field_name: str) -> bool:
    """Whether any skill rides on the attribute, by the canon's skill table.

    Args:
        field_name: The attribute's field name, as the skill check's
            governing attributes name it.
    """
    check = skill_rules().skill_check
    return field_name in {
        *check.governing_attributes.values(),
        *check.implied_governing_attributes.values(),
    }


def _checks_help(words: "HelpTextWords", attribute: str, *, governed: bool) -> str:
    """How an attribute counts in checks, in the configured sentences filled
    with the canon's dice: the one statement of the rule, for an attribute's
    help and the skill check's alike (tarmar-studio #201).

    Args:
        words: The configured help words.
        attribute: What the sentences name: an attribute's short name, or
            the configured words for any attribute.
        governed: Whether a skill rides on it, so the skill sentence applies.
    """
    rules = skill_rules()
    attribute_check = words.attribute_check.format(
        attribute=attribute, dice=rules.attribute_check.dice
    )
    if not governed:
        return attribute_check
    skill_modifier = words.skill_modifier.format(
        attribute=attribute, dice=rules.skill_check.dice
    )
    return f"{skill_modifier} {attribute_check}"


def _fatigue_part(words: "HelpTextWords", short_name: str, and_word: str) -> str:
    """Whether the attribute counts toward Fatigue, from the canon's sum, in
    the configured words; "" when it does not.

    Args:
        words: The configured help words.
        short_name: The attribute as the rules file names it ("CON").
        and_word: The word before the last of a list ("and").
    """
    fatigue = character_rules().fatigue_roll
    # A best_of of one is added plainly, as the formula writes it.
    if short_name in fatigue.attributes or fatigue.best_of == (short_name,):
        return f" {words.fatigue_counts}"
    if short_name in fatigue.best_of:
        best_of = words.fatigue_counts_best_of.format(
            attributes=listed_in_words(fatigue.best_of, and_word=and_word)
        )
        return f" {best_of}"
    return ""


def _attribute_help(
    words: "HelpTextWords", field_name: str, short_name: str, and_word: str
) -> str:
    """One core attribute's help (tarmar-studio #201): what it governs, the
    literacy check for INT, its part in Fatigue and how it counts in checks.

    Args:
        words: The configured help words.
        field_name: The attribute's field name ("constitution").
        short_name: The attribute as the rules file names it ("CON").
        and_word: The word before the last of a list ("and").
    """
    governs = getattr(words, f"{field_name}{GOVERNS_KEY_SUFFIX}")
    literacy = ""
    if short_name == LITERACY_ATTRIBUTE:
        check = character_rules().literacy_roll.check_text(0)
        literacy = f" {words.literacy_check.format(check=check)}"
    checks = _checks_help(words, short_name, governed=_governed_by_a_skill(field_name))
    fatigue_part = _fatigue_part(words, short_name, and_word)
    return f"{governs}{literacy}{fatigue_part} {checks}"


def _fatigue_help(words: "HelpTextWords") -> str:
    """Fatigue's help, with the canon's sum."""
    formula = character_rules().fatigue_roll.formula(words.fatigue_roll_term)
    return with_role_names(words.fatigue, formula=formula)


def _fatigue_roll_help(words: "HelpTextWords") -> str:
    """The Fatigue roll's help, with the canon's dice."""
    return with_role_names(words.fatigue_roll, dice=character_rules().fatigue_roll.dice)


def _wealth_level_help(words: "HelpTextWords") -> str:
    """Wealth's help, with each level's starting coin from the canon."""
    coins = ", ".join(
        f"{row.label} {row.coin_text}" for row in character_rules().wealth.rows
    )
    return with_role_names(words.wealth_level, coins=coins)


def _origin_grant_moves(words: "HelpTextWords") -> str:
    """What changing the origin does to its granted skill's points."""
    points = character_rules().location.skill_points
    if points == 1:
        return words.grant_moves_one
    return with_role_names(words.grant_moves_many, points=number_in_words(points))


def _origin_grants(words: "HelpTextWords", or_word: str) -> str:
    """What each origin grants, read off the canon's location table (#151).

    "City grants Street Smarts; Village grants Street Smarts or Survival —
    your choice, rename the granted skill to switch; Rural grants Survival."
    on the public pages; "" when no origin grants a skill.

    Args:
        words: The configured help words.
        or_word: The word between a grant's skills ("or").
    """
    grants = []
    for row in character_rules().location.rows:
        if not row.skills:
            continue
        grant = with_role_names(
            words.origin_grant, origin=row.label, skills=f" {or_word} ".join(row.skills)
        )
        if len(row.skills) > 1:
            grant = with_role_names(words.origin_grant_choice, grant=grant)
        grants.append(grant)
    return (
        with_role_names(words.origin_grants, grants="; ".join(grants)) if grants else ""
    )


def _game_master_origin_help(words: "HelpTextWords") -> str:
    """What happens at an origin the rules leave to the Game Master, named as
    the canon's location table names it (#151); "" when it has none."""
    origins = game_master_origins_in_words(character_rules())
    if not origins:
        return ""
    return with_role_names(words.game_master_origin, origins=origins)


def _hardest_origin_help(words: "HelpTextWords") -> str:
    """Which origin makes letters hardest to come by, read off the canon's
    location table: the one row with the largest literacy penalty (#151).

    ", so the Rural origin makes letters hardest to come by" on the public
    pages; "" when fewer than two origins have a check or the largest
    penalty is shared, since then no one origin is hardest.
    """
    checked = [
        row
        for row in character_rules().location.rows
        if row.literacy_modifier is not None
    ]
    if len(checked) < 2:
        return ""
    largest = max(row.literacy_modifier or 0 for row in checked)
    hardest = [row.label for row in checked if row.literacy_modifier == largest]
    if len(hardest) != 1:
        return ""
    return with_role_names(words.hardest_origin, origin=hardest[0])


def _location_help(words: "HelpTextWords", or_word: str) -> str:
    """The origin's help, with what each origin grants, the grant's points,
    the literacy dice and the origin left to the Game Master, all from the
    loaded canon.

    Args:
        words: The configured help words.
        or_word: The word between a grant's skills ("or").
    """
    rules = with_role_names(
        words.location_rules,
        moves=_origin_grant_moves(words),
        dice=character_rules().literacy_roll.dice,
        hardest_origin=_hardest_origin_help(words),
    )
    parts = (
        words.location_intro,
        _origin_grants(words, or_word),
        rules,
        _game_master_origin_help(words),
    )
    return " ".join(part for part in parts if part)


def _game_master_started_help(game_master_started_words: str) -> str:
    """What the free points' help says of the skills only a Game Master
    starts (tarmar-studio #208); nothing under a canon that names none.

    Args:
        game_master_started_words: The configured sentence, which names the
            skills at ``{skills}``.
    """
    started = skill_rules().game_master_started
    if not started:
        return ""
    skills = ", ".join(skill_name.title() for skill_name in started)
    return game_master_started_words.format(skills=skills)


def _multiple_in_words(words: "HelpTextWords", multiple: int) -> str:
    """A skill cost multiple as prose: the configured "double" and "triple",
    and "N×" for any other.

    Args:
        words: The configured help words.
        multiple: The multiple, over one.
    """
    named = {2: words.cost_double, 3: words.cost_triple}
    return named.get(multiple) or with_role_names(words.cost_times, multiplier=multiple)


def _free_skill_points_help(words: "HelpTextWords") -> str:
    """Free points' help, with Arcane's cost multiple and the skills only a
    Game Master starts, both from the canon.

    Args:
        words: The configured help words.
    """
    multiple = skill_rules().skill_cost.multiplier_for(ARCANE_SKILL_NAME)
    arcane_cost = (
        ""
        if multiple == 1
        else with_role_names(
            words.arcane_cost,
            skill=ARCANE_SKILL_NAME.title(),
            multiple=_multiple_in_words(words, multiple),
        )
    )
    entry = with_role_names(words.free_skill_points, arcane_cost=arcane_cost)
    started = _game_master_started_help(words.game_master_started_skills)
    return " ".join(part for part in (entry, started) if part)


def _skill_check_help(words: "HelpTextWords") -> str:
    """The skill check's help, with the canon's dice and naturals, ending in
    the configured checks sentences every attribute's help shares.

    Args:
        words: The configured help words.
    """
    check = skill_rules().skill_check
    return with_role_names(
        words.skill_check,
        dice=check.dice,
        success=check.natural_success,
        failure=check.natural_failure,
        checks=_checks_help(words, words.any_attribute, governed=True),
    )


def _load_bound(words: "HelpTextWords", multiplier: float | None) -> str:
    """A load level's top: "≤STR", "≤1.5×STR", or "above" for the last."""
    if multiplier is None:
        return words.load_bound_above
    if multiplier == 1:
        return words.load_bound_strength
    return with_role_names(words.load_bound_multiple, multiplier=f"{multiplier:g}")


def _encumbrance_help(words: "HelpTextWords") -> str:
    """Encumbrance's help, with every level and its multiple of STR; the
    first level's name starts the list, so it is capitalised."""
    level_texts = []
    for position, level in enumerate(equipment_rules().encumbrance.levels):
        name = level.key if position else f"{level.key[:1].upper()}{level.key[1:]}"
        level_texts.append(
            with_role_names(
                words.encumbrance_level,
                level=name,
                bound=_load_bound(words, level.max_multiplier),
            )
        )
    return with_role_names(words.encumbrance, levels=", ".join(level_texts))


def _movement_help(words: "HelpTextWords") -> str:
    """Movement's help, with each gait's base distance and any Walk cap."""
    rules = equipment_rules()
    gaits = rules.gaits
    distances = ", ".join(
        with_role_names(
            words.movement_distance,
            gait=gait.title(),
            distance=gaits.base_distances[gait],
        )
        for gait in gaits.order
    )
    caps = "".join(
        "; "
        + with_role_names(
            words.movement_cap,
            level=level.key.title(),
            gait=gaits.slowest.title(),
            hexes=level.walk_limit,
        )
        for level in rules.encumbrance.levels
        if level.walk_limit is not None
    )
    return with_role_names(words.movement, distances=distances, caps=caps)


def _build_help(
    words: "HelpTextWords", and_word: str, or_word: str
) -> Mapping[str, str]:
    """Every help entry by key: the written entries and the ones built from
    the loaded rules together.

    Args:
        words: The configured help words.
        and_word: The word before the last of a list ("and").
        or_word: The word between a grant's skills ("or").
    """
    return MappingProxyType(
        {
            **_written_help(words),
            **{
                field_name: _attribute_help(words, field_name, short_name, and_word)
                for field_name, short_name in CORE_ATTRIBUTE_FIELDS
            },
            "fatigue": _fatigue_help(words),
            "fatigue_roll": _fatigue_roll_help(words),
            "wealth_level": _wealth_level_help(words),
            "location": _location_help(words, or_word),
            "free_skill_points": _free_skill_points_help(words),
            "skill_check": _skill_check_help(words),
            "encumbrance": _encumbrance_help(words),
            "movement": _movement_help(words),
        }
    )


@derived_from_rules
@functools.cache
def _help_by_wording() -> "dict[tuple[HelpTextWords, str, str], Mapping[str, str]]":
    """The help already built from the loaded rules, by the words it was
    built with; :func:`help_text` fills it.

    Cached, so the sheet renders the same text for the life of the process,
    and cleared with the other values derived from the rules when a canon is
    seated (issue #68). Keyed by the configured words and the two list words,
    which are settings and not rules, so help built under other words is
    never served for these.
    """
    return {}


def help_text() -> Mapping[str, str]:
    """Every help entry by key, built from the loaded rules on first use, in
    the configured words of ``config/characters-refusals.toml``'s
    ``[help_text]`` table (tarmar-studio #230, #208, #201) and the list words
    of ``config/battle-rulings.toml``."""
    # Imported here: the words are Django settings, and this module is
    # imported where there are none (the command-line Games Master).
    from battle.wording import words as battle_words
    from characters.refusal_words import refusal_words

    list_words = battle_words().common
    wording = (refusal_words().help_text, list_words.and_word, list_words.or_word)
    built = _help_by_wording()
    if wording not in built:
        built[wording] = _build_help(*wording)
    return built[wording]


def injury_table_words() -> "InjuryTableWords":
    """The injury table's words with its two rows' penalties filled in (#372).

    One source for the sheet's readout and the export's table; the row that
    says where the pools stand now is ``CurrentCondition.state``.

    Returns:
        The configured ``[injury_table]`` words, ``minus_one_row`` and
        ``minus_two_row`` ready to print.
    """
    from characters.refusal_words import refusal_words

    words = refusal_words().injury_table
    return replace(
        words,
        minus_one_row=words.minus_one_row.format(
            penalty=signed(MINOR_INJURY_ROLL_PENALTY)
        ),
        minus_two_row=words.minus_two_row.format(
            penalty=signed(SEVERE_INJURY_ROLL_PENALTY)
        ),
    )
