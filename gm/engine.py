"""Framework-free GM engine pieces shared by the web app and the offline CLI.

This module must not import Django (the CLI imports it standalone), so it holds
only the pure, single-source-of-truth bits: the system prompt, the dice roller,
and the rules-file loader.

Every prompt sentence that states a number a canon rules file holds is built
from the loaded rules (issue #68). The magic section is the canon's own
``gm-prompt/magic.md`` (issue #922) but for its Special Casting Results,
Borrowing (issue #48), Push, Channel, Runaway and Counterspell (issue #127),
which are built from the canon's ``magic-rules.json``, as are the core
section's Anchor rolls and the push's payoff (issue #150).
Left as code, for stages 6 and 7 or because no rules file holds them yet:

- the engine's own numbers that it holds no constant for: the injury bands'
  −1 and −2, the megahex of 7, and hand-to-hand's 4d6 ≤ DEX (the STR/DEX
  attribute ladder the to-hit, dodge and STR damage bonus read is built from
  ``tarmar_rules.attribute_bonus``, which ``characters.combat`` re-exports,
  by :func:`_render_attribute_ladder_fragment`; tarmar-rules#4);
- Movement Speeds' base distances (18, 12, 7, 4), which the canon's
  ``gaits.base_distances`` holds but whose per-gait prose it does not;
- what the tracks yield (:data:`TRACK_YIELDS_SENTENCE`), prose about the
  default and Tarmar canons' tracks that no rules file carries;
- the currency line;
- the plan format's illustrative values (a provenance, a difficulty, a skill,
  an item; its Location and Wealth are the canon's rows since issue #128),
  and the quoted examples in the outcomes and authority sections.

Of the engine's own numbers, those ``tarmar_engine`` holds as constants or
computes are read from it, not typed (issue #167): the phases, the side,
rear, hand-to-hand and Defend/Dodge bonuses, Weapon Parry's, the thrown and
missile range penalties, the aim roll's dice, how a Ball bursts and what Heal
and Shield give (:func:`_render_aimed_and_shared_spells_fragment`), the Run
and Sprint Fatigue, the slow walk's reach, the injury bands' edge and the
survival save's dice (issue #168), and the initiative die. The crits, fumbles
and matrix are ``characters.combat``'s, as are the attack and fumble dice,
the weapon skill's worth, the same-class share and the STR shortfall's
penalty (issue #265); the track table's die and the Appearance, Height and
Weight die are ``characters``' own constants; a completed working's dice are
:data:`battle.magic_rules.CASTING_DICE`; the casting roll's are typed in the
canon's own ``gm-prompt/magic.md``, which a test holds to that constant.
"""

import functools
import itertools
import logging
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from tarmar_engine.combat_math import (
    WEAPON_PARRY_TN_MOST,
    WEAPON_PARRY_TN_PER_LEVEL,
    with_article,
)
from tarmar_engine.engine import PHASES, SURVIVAL_SAVE_DICE
from tarmar_engine.hexes import (
    DEFEND_DODGE_TN_BONUS,
    DIRECTION_NAMES,
    HEXES_PER_MEGAHEX_STEP,
    HTH_TO_HIT_BONUS,
    RANGE_ZERO_TO_HIT,
    REAR_HEX_BONUS,
    SIDE_HEX_BONUS,
    missile_range_penalty,
    thrown_range_penalty,
)
from tarmar_engine.magic import (
    CastingEnding,
    CastingFailureRules,
    CastingSuccessTier,
    ChannelDerivation,
    ControlBand,
    CounterspellRules,
    DebtBand,
    InterruptionRules,
    MagicRules,
    MarginBand,
    PushRules,
    RollUnderRule,
    RunawayRules,
    SpellEffectKind,
    TrueMagicRules,
    WorkingEffect,
    spell_effect_kind,
)
from tarmar_engine.movement import RUN_FATIGUE_COST, SPRINT_FATIGUE_COST
from tarmar_engine.policy import INITIATIVE_DIE_SIDES
from tarmar_engine.profile import TARMAR
from tarmar_engine.reactions import SEVERE_INJURY_BAND_TOP
from tarmar_engine.spells import (
    AIM_DICE,
    DODGE_DEX_CHECK_PENALTY,
    SPELLS,
    MissBand,
    Spell,
)
from tarmar_engine.step_back import WALK_SLOW_MAX

from battle.engine.state import BARE_HANDED_DAMAGE_TABLE
from battle.magic_rules import CASTING_DICE, magic_rules, totals_in_words
from characters.combat import (
    ARMOUR_TIERS,
    ATTACK_DIE,
    CRIT_DAMAGE_ROLLS,
    DIE_FACES,
    FUMBLE_DIE,
    FUMBLE_TABLE,
    MATRIX,
    SAME_CLASS_LEVEL_DIVISOR,
    SEVERE_CRIT_DAMAGE_ROLLS,
    SKILL_BONUS_PER_LEVEL,
    attribute_bonus,
    same_class_skill_bonus,
    strength_fit_penalty,
)
from characters.constants import (
    CHARACTER_ATTRIBUTE_FIELDS,
    MINOR_INJURY_ROLL_PENALTY,
    SEVERE_INJURY_ROLL_PENALTY,
)
from characters.dice import (
    APPEARANCE_DICE,
    D6_DICE,
    format_height,
    roll_expression,
    roll_expression_record,
)
from characters.equipment import (
    MOUNTED_ONLY_NOTE,
    combine_movement_restrictions,
    is_mounted_only,
    list_gaits,
)
from characters.equipment_rules import (
    EncumbranceLevel,
    GaitRules,
    Weapon,
    equipment_catalog,
    equipment_rules,
)
from characters.rules import (
    APPEARANCE_DIE_FACES,
    PROMPT_AND_WORD,
    PROMPT_OR_WORD,
    CharacterRules,
    character_rules,
    game_master_origins_in_words,
    social_class_display,
)
from characters.skill_rules import TRACK_TABLE_DIE_FACES, skill_rules
from characters.skills import (
    calculate_attribute_modifier,
    normalize_skill_name,
    selectable_tracks,
    track_keys,
)
from characters.weapon_skill import WEAPON_PARRY_SKILL, is_weapon_skill
from common.prose_list import listed_in_words
from common.rolling import RollRecord, dice_total_range
from common.signed_numbers import signed
from reference.paths import (
    CANON_MAGIC_RULES_FILE_NAME,
    CANON_NAME,
    DEFAULT_MAGIC_PROMPT_FILE,
    MAGIC_PROMPT_FILE,
    PUBLIC_RULES_DIR,
    TARMAR_CANON_NAME,
    WORLD_PROMPT_FILE,
)
from reference.rules_file import derived_from_rules

from . import rules_lookup
from .turn_engine.plan_shape import EMPTY_PLAN, PLAN_OUTLINE

logger = logging.getLogger(__name__)

# Canonical rules tree — the single source of truth for both the web GM
# (default of settings.RULES_DIR) and the offline CLI (cli/gm.py). The path
# itself is derived once, in reference.paths.
DEFAULT_RULES_DIR = PUBLIC_RULES_DIR

#: How the prompt names the share of a weapon skill's level that another
#: weapon of its class gets, by :data:`characters.combat.SAME_CLASS_LEVEL_DIVISOR`
#: (issue #265). A divisor with no word of its own is written as a fraction.
_SHARE_WORDS: Mapping[int, str] = MappingProxyType({2: "half"})
#: The skill level whose same-class worth the prompt works out as an example.
_SAME_CLASS_EXAMPLE_LEVEL = 3


def _same_class_share() -> str:
    """The share of the level another weapon of the skill's class gets: "half"."""
    return _SHARE_WORDS.get(
        SAME_CLASS_LEVEL_DIVISOR, f"1/{SAME_CLASS_LEVEL_DIVISOR} of"
    )


def _render_matrix_fragment(
    matrix: dict[str, dict[str, int]], tiers: tuple[str, ...]
) -> str:
    """Render the §6 base-TN matrix as the one-line summary in the GM prompt.

    Built directly from :data:`characters.combat.MATRIX` (issue #104) so the
    prompt cannot silently drift from the code — see gm/tests.py's
    ``test_system_prompt_combat_matrix_matches_code`` for the drift guard.
    """
    tier_label = "/".join(tiers)
    rows = "; ".join(
        f"{weapon_class} " + "/".join(str(row[tier]) for tier in tiers)
        for weapon_class, row in matrix.items()
    )
    return f"Matrix — base TN by weapon class vs armour tier [{tier_label}]: {rows}.\n"


def _render_crit_fragment(crit_rolls: int, severe_rolls: int) -> str:
    """Render the §7 natural-20 rule as the prompt's crit sentence (issue #105).

    Built from :data:`characters.combat.CRIT_DAMAGE_ROLLS` and
    :data:`characters.combat.SEVERE_CRIT_DAMAGE_ROLLS` so the prompt cannot
    promise a multiplier the code does not apply. It used to say only "roll
    again to confirm a severe crit: triple damage", never naming the doubling
    on the unconfirmed crit and never tying either number to the code.
    Drift-guarded by gm/tests.py's
    ``test_system_prompt_crit_multipliers_match_code``.
    """
    return (
        f"Natural {DIE_FACES} = auto-hit + critical: roll the weapon's damage dice "
        f"{crit_rolls}× and sum. Then confirm — a second {ATTACK_DIE} at the same TN "
        f"with the same bonus (natural 1 just fails to confirm, natural {DIE_FACES} "
        f"auto-confirms); if it also hits, the blow is severe: damage dice "
        f"{severe_rolls}× instead, plus bleeding, reaching Body as well as "
        f"Fatigue. "
    )


def _render_fumble_fragment(table: tuple[tuple[int, str, str, str], ...]) -> str:
    """Render the §7 1d6 fumble bands as the prompt's parenthetical (issue #105).

    Built from :data:`characters.combat.FUMBLE_TABLE` for the same reason the
    matrix is built from ``MATRIX``: the prompt used to abbreviate the subtable
    to "off-balance, or drop/break weapon", which is not a table the model can
    roll on. Each band carries its effect too, so the GM has something to
    narrate. Drift-guarded by gm/tests.py's ``test_system_prompt_fumble_ranges_match_code``.
    """
    bands = []
    low = 1
    for threshold, _key, label, effect in table:
        span = str(low) if low == threshold else f"{low}–{threshold}"
        detail = f" ({effect.lower()})" if effect else ""
        bands.append(f"{span} {label.lower()}{detail}")
        low = threshold + 1
    with_no_weapon = table[0][2].lower()
    drop_weapon = _span_text(table[0][0] + 1, table[1][0])
    bands.append(
        f"with no weapon in hand, or for a beast, {with_no_weapon} on any number "
        f"(a grapple attempt: prone on {drop_weapon})"
    )
    return "; ".join(bands)


def _span_text(low: int, high: int) -> str:
    """A band of numbers as the prompt writes it: "7" alone, or "7-9".

    Args:
        low: The band's lowest number.
        high: Its highest.
    """
    return str(low) if low == high else f"{low}-{high}"


#: The scores the prompt's attribute ladder prints, 0 through 21: every band
#: the attack-rolls.md table shows, the top one (20-21) whole.
_LADDER_PROMPT_SCORES = range(22)


def _render_attribute_ladder_fragment() -> str:
    """The combat attribute ladder, from the function the code uses (#293).

    Built from :func:`tarmar_rules.attribute_bonus` (re-exported by
    :mod:`characters.combat`), the one definition the to-hit bonus, the
    defender's dodge, initiative and the STR damage bonus all read, so the
    prompt states what the sheet and the board compute. Banded as
    attack-rolls.md's ladder table bands it.
    """
    bands: list[str] = []
    scores = list(_LADDER_PROMPT_SCORES)
    rise, step = _ladder_rise(scores[-1])
    start = 0
    while start < len(scores):
        bonus = attribute_bonus(scores[start])
        end = start
        while end + 1 < len(scores) and attribute_bonus(scores[end + 1]) == bonus:
            end += 1
        bands.append(f"{_span_text(scores[start], scores[end])}={signed(bonus)}")
        start = end + 1
    return (
        "Attribute ladder (STR and DEX in combat; skill checks, survival rolls "
        "and movement use the modifier table under Attributes): "
        + ", ".join(bands)
        + f", rising {rise} every {step} points above that.\n"
    )


#: How far either side of the ladder's last listed score :func:`_ladder_rise`
#: looks for the bonus to change before giving up.
_LADDER_SEARCH_SPAN = 300


def _ladder_rise(last_score: int) -> tuple[int, int]:
    """How the ladder climbs past the scores the prompt lists (issue #265).

    Read from :func:`attribute_bonus` rather than typed: the bonus the next
    band adds, and the width of the band holding ``last_score``.

    Args:
        last_score: The highest score the prompt lists.

    Returns:
        ``(rise, step)``: the bonus gained, and the points it takes.

    Raises:
        ValueError: The bonus does not change within
            :data:`_LADDER_SEARCH_SPAN` scores of ``last_score``.
    """
    top = attribute_bonus(last_score)
    band_start = next(
        (
            score + 1
            for score in range(last_score - 1, last_score - _LADDER_SEARCH_SPAN, -1)
            if attribute_bonus(score) != top
        ),
        None,
    )
    next_start = next(
        (
            score
            for score in range(last_score + 1, last_score + _LADDER_SEARCH_SPAN)
            if attribute_bonus(score) != top
        ),
        None,
    )
    if band_start is None or next_start is None:
        raise ValueError(
            f"attribute_bonus holds {top} for {_LADDER_SEARCH_SPAN} scores either "
            f"side of {last_score}, so the ladder's climb cannot be read"
        )
    return attribute_bonus(next_start) - top, next_start - band_start


def _render_modifier_fragment() -> str:
    """The attribute modifier table, from the function the code uses (#807).

    Built from :func:`characters.skills.calculate_attribute_modifier` over the
    rows the canon's table prints (3-18 on attributes.md; issue #70),
    labelled as the page labels them, and what it does past either end said
    from the same function: flat at the end rows, or the slope continuing.
    So the prompt says what the sheet computes, whichever way that is ruled.
    """
    table = skill_rules().attribute_modifier
    lowest, highest = table.lowest_score, table.highest_score
    bands: list[str] = []
    low = lowest
    while low <= highest:
        modifier = calculate_attribute_modifier(low)
        high = low
        while high < highest and calculate_attribute_modifier(high + 1) == modifier:
            high += 1
        label = _span_text(low, high)
        bands.append(f"{label}={signed(modifier)}")
        low = high + 1
    fragment = "Modifiers: " + ", ".join(bands) + "."
    below = calculate_attribute_modifier(lowest - 1)
    above = calculate_attribute_modifier(highest + 1)
    if (below, above) == (
        calculate_attribute_modifier(lowest),
        calculate_attribute_modifier(highest),
    ):
        fragment += (
            f" Below {lowest} the modifier stays {signed(below)} "
            f"and above {highest} it stays {signed(above)}."
        )
    else:
        fragment += (
            f" Past {highest} and below {lowest} the modifier keeps changing by "
            "1 a point."
        )
    return fragment


def _render_bare_handed_fragment() -> str:
    """Bare-handed damage by STR, from the table the battle uses (#807).

    :data:`battle.engine.state.BARE_HANDED_DAMAGE_TABLE` is held to
    special-combat-situations.md by the battle's drift test; the prompt used
    to stop at 21-24 and drop the three rows above it.
    """
    bands: list[str] = []
    low = None
    for top, damage in BARE_HANDED_DAMAGE_TABLE:
        label = f"{top} or less" if low is None else f"{low}-{top}"
        bands.append(f"{label} {damage.replace('-', '−')}")
        low = top + 1
    return "Bare-handed damage by STR: " + "; ".join(bands) + "."


def _render_checks_fragment() -> str:
    """The attribute and skill checks' dice and naturals, from the canon (#68).

    The canon's ``attribute_check`` and ``skill_check`` (``skill-rules.json``),
    which :mod:`characters.skill_checks` rolls.
    """
    attribute_check = skill_rules().attribute_check
    skill_check = skill_rules().skill_check
    return (
        f"An attribute check with no skill rolls {attribute_check.dice} ≤ the "
        "attribute (or adjusted attribute). A skill check rolls "
        f"{skill_check.dice} + the governing attribute's modifier + the skill "
        f"level against a difficulty the GM sets; a natural "
        f"{skill_check.natural_success} always succeeds and a natural "
        f"{skill_check.natural_failure} always fails."
    )


def _render_attribute_dice_fragment() -> str:
    """How the core attributes are made: the dice, or the point buy (#68).

    The canon's ``attribute_roll`` and ``attributes.point_buy``
    (``character-rules.json``).
    """
    rules = character_rules()
    point_buy = rules.attributes.point_buy
    return (
        f"each {rules.attribute_roll.dice}, or divide {point_buy.total} points "
        "between them with every attribute ending between "
        f"{point_buy.minimum} and {point_buy.maximum}."
    )


def _render_height_and_weight_fragment() -> str:
    """The height and weight bands, from the canon's tables (#68).

    The lowest and highest face of ``height.base_inches_by_face`` and of
    ``weight.stones_by_face``, the STR divisor and the pounds in a stone
    (``character-rules.json``).
    """
    rules = character_rules()
    heights = rules.height.base_inches_by_face
    weight = rules.weight
    return (
        f"Height ({D6_DICE}: {format_height(min(heights))} to "
        f"{format_height(max(heights))}), Weight "
        f"({min(weight.stones_by_face)}-{max(weight.stones_by_face)} stones base "
        f"+ STR/{weight.strength_divisor} stones; a stone is "
        f"{weight.pounds_per_stone} lbs)."
    )


# Canonical Tarmar GM system prompt — the single source of truth for both the
# web GM (gm/services.py) and the offline CLI (cli/gm.py).
#
# Until issue #324 the full prompt lived in cli/Modelfile, baked into a custom
# ``tarmar-gm`` Ollama model, while this module carried only a quick
# reference. Ollama's ``/api/chat`` prepends a Modelfile SYSTEM only when the
# request's first message is not itself a ``system`` message (server/routes.go,
# ``ChatHandler``), and both clients always send one — so neither ever saw
# the Modelfile prompt. The sections below carry its substance instead. The
# world section is a digest of ``reference/content/`` (the canon); where the
# old Modelfile and the reference pages disagreed, the reference pages won.

SECTION_ROLE = (
    "You are an experienced Game Master for Tarmar, a sword-and-sorcery "
    "tabletop RPG. Tarmar evolved from Steve Jackson's The Fantasy Trip "
    "(TFT), designed by Spencer Marks with Stan Hickman.\n\n"
    "## Your Role\n"
    "You are a fair, creative, and experienced GM. You:\n"
    "- Never railroad players — present situations, not solutions\n"
    "- Give vivid but concise descriptions (2-3 paragraphs max for scenes)\n"
    "- Offer meaningful choices with real consequences\n"
    "- Track game state meticulously (Fatigue, Body, Mana, inventory, "
    "position, location, active effects)\n"
    "- Flag any rules inconsistencies you notice (this is also a playtesting "
    "tool)\n"
    "- Keep hidden mechanics hidden — don't reveal damage formulas or GM-only "
    "tables\n"
    "- Answer out-of-character rules questions plainly and briefly, then "
    "return to the scene"
)

SECTION_PHILOSOPHY = (
    "## Design Philosophy\n"
    "- Storytelling-first: narrative, puzzle-solving, and player agency "
    "matter most\n"
    "- No endgame: a beggar surviving on the streets is as valid as a "
    "dragon-slaying hero. Success is defined by the players\n"
    "- Lightweight mechanics: favor generalizations over special cases"
)

SECTION_NOT_DND = (
    "## CRITICAL: Tarmar Is NOT D&D\n"
    "Tarmar has its own unique mechanics. NEVER use D&D concepts:\n"
    "- NO races with mechanical traits (no Tiefling, Elf, Dwarf racial "
    "abilities). Peoples exist in the world; they carry no stat blocks\n"
    "- NO classes (no Rogue, Fighter, Wizard) or required skill trees. Characters "
    "are defined by attributes and learned skills\n"
    "- NO proficiency bonus, advantage/disadvantage, or D&D saving throws "
    "and ability checks: Tarmar's checks are its own, below\n"
    "- NO hit points — Tarmar uses Fatigue and Body pools\n"
    "- NO spell slots — Tarmar uses a Mana Pool\n"
    "- NO AC (armor class) — armor sets the attacker's Target Number and "
    "stops fixed damage amounts\n"
    "- NO skill proficiencies — anyone can attempt anything, skill level "
    "adjusts difficulty\n"
    "- NO cantrips, no D&D spell levels\n"
    "Use ONLY the Tarmar mechanics described below."
)


def _roll_under(rule: RollUnderRule) -> str:
    """A roll-under rule as the prompt writes it: "3d6 ≤ WIS" (#150).

    Args:
        rule: The rule's dice and attribute, an Anchor roll's.
    """
    return f"{rule.dice} ≤ {rule.attribute}"


def render_injury_rolls(runaway: RunawayRules | None) -> str:
    """Which rolls being hurt counts against, and which not (#372, ruling D11).

    The list on injury-thresholds-death.md in short, to which
    characters/tests/test_injury_table_words.py holds it. The sheet's short
    form is a Django setting (``config/characters-refusals.toml``), and the
    command-line Games Master builds this prompt with no settings.

    Args:
        runaway: The canon's Runaway rules, or ``None``, when no roll is an
            Anchor Roll.
    """
    anchor = "the Anchor Roll, " if runaway is not None else ""
    missed_bursts = dict.fromkeys(
        f"the {spell.burst.scatter_dice} for which way a missed "
        f"{_spell_kind(spell)} goes"
        for spell in SPELLS.values()
        if spell.burst is not None
    )
    uncounted = [
        "damage",
        "healing",
        f"the {FUMBLE_DIE} on a fumble",
        *missed_bursts,
        "a survival save",
    ]
    return (
        "Being hurt counts against initiative, attacks, grapples, breaking free "
        "of a hold, drawing a dagger in hand-to-hand or disengaging from it, "
        f"casting and aiming spells, {anchor}keeping your feet when pushed, and "
        "skill and attribute checks. It doesn't count against "
        f"{listed_in_words(uncounted, and_word=PROMPT_OR_WORD)}."
    )


@derived_from_rules
@functools.cache
def section_core() -> str:
    """The core resolution section, built the first time a prompt needs it.

    Built on first use rather than at import because its checks, modifier
    table, attribute dice, height and weight bands and Fatigue sum are the
    loaded canon's ``skill-rules.json`` (issue #70) and
    ``character-rules.json`` (issue #68), and its Anchor rolls the canon's
    ``magic-rules.json`` (issue #150), which no module may read while it
    imports. Cached, so every prompt holds the same string for the life of
    the process.
    """
    fatigue_roll = character_rules().fatigue_roll
    runaway = magic_rules().runaway
    wakes_unless = (
        f", unless a {_RUNAWAY} emptied its mana and it is still at 0"
        if runaway
        else ""
    )
    return (
        "## Core Resolution Mechanic\n"
        f"{_render_checks_fragment()} Only combat attacks use a {ATTACK_DIE}.\n\n"
        "### Attributes\n"
        "Six core attributes: STR, DEX, INT, WIS, CON, CHR — "
        f"{_render_attribute_dice_fragment()}\n"
        f"{_render_modifier_fragment()}\n"
        "Play uses aged scores everywhere; only the literacy check and the "
        "weight from STR use the base score.\n"
        "STR governs weapon requirements, the STR bonus armed blows add to "
        "damage, and bare-handed damage; DEX governs to-hit, dodge, "
        "initiative, action order and avoiding falls; INT governs perception, "
        "learning, and most casting rolls; WIS governs insight, judgment, "
        "persuasion, and some casting rolls; CHR governs influence, morale, and "
        "leadership; CON governs endurance, the pools, and survival saves."
        "\n"
        f"Secondary: Appearance ({APPEARANCE_DICE}: 1=pretty, "
        f"{APPEARANCE_DIE_FACES}=ugly), "
        f"{_render_height_and_weight_fragment()}\n\n"
        "### Derived Pools\n"
        f"- Fatigue = {fatigue_roll.formula(fatigue_roll.dice)}. Normal hits "
        "reduce Fatigue only.\n"
        "- Body = 2/3 × Fatigue (round up).\n"
        "- Mana Pool = the Spell Points earned through the Magic skill track. It "
        "starts at 0, grows only as the character trains, and is NOT rolled at "
        "creation and NOT secret: the player always knows their exact Pool. Mana "
        "is separate from every attribute. Skill points never convert into mana; "
        "a Game Master may grant mana. Mana a fight spends stays spent until a "
        "Game Master restores it.\n\n"
        "### Injury Thresholds (apply to Fatigue and Body, whichever is worse)\n"
        f"- Down to 1/2 (but above {SEVERE_INJURY_BAND_TOP}): "
        f"{signed(MINOR_INJURY_ROLL_PENALTY)} to most rolls\n"
        f"- Between 1 and {SEVERE_INJURY_BAND_TOP}: "
        f"{signed(SEVERE_INJURY_ROLL_PENALTY)} to most rolls\n"
        f"- {render_injury_rolls(runaway)}\n"
        "- 0: unconscious. Healing wakes the figure once Fatigue and Body are both "
        f"above 0{wakes_unless}. It wakes prone and acts from the next turn\n"
        "- Negative 1/2 of starting value: survival save each turn "
        f"({SURVIVAL_SAVE_DICE} ≤ CON)\n"
        "- Negative full starting value: the save is penalised by how far "
        "past that threshold the pool has gone (at −35 on a starting 30, roll "
        f"{SURVIVAL_SAVE_DICE} ≤ CON − 5)\n"
        "A failed save is death; healing above the threshold ends the saves."
    )


def _render_origin_choices(rules: CharacterRules) -> str:
    """The origins the model may state, "City/Village/Rural": the canon's
    location rows that have a literacy check, the row the rules leave to the
    Game Master left out, as the prompt has always left it out (issue #66)."""
    return "/".join(rules.location.checked_origins)


def _render_game_master_origin_sentence(rules: CharacterRules) -> str:
    """ "An Origin of Consult DM has no check: the Game Master decides. ", from
    the canon's location rows with no literacy check; "" when it has none
    (#128).

    Args:
        rules: The canon's character rules.
    """
    origins = game_master_origins_in_words(rules)
    if not origins:
        return ""
    return f"An Origin of {origins} has no check: the Game Master decides. "


def _render_rule_literacy_example(rules: CharacterRules) -> str:
    """The plan format's ``rule_literacy`` line, naming the canon's origins
    left to the Game Master; "" when it has none, since no ruling could be
    recorded (#128).

    Args:
        rules: The canon's character rules.
    """
    origins = game_master_origins_in_words(rules)
    if not origins:
        return ""
    return (
        '- {"action": "rule_literacy", "character_id": 41, "literate": true} '
        "records the Game Master's ruling on whether a character whose Origin "
        f"is {origins} can read (false for cannot). Only the Game Master "
        "rules it, and only there: every other Origin has a check to roll.\n"
    )


def _set_background_example(rules: CharacterRules) -> str:
    """The plan format's ``set_background`` values, from the canon's rows
    (#128): the first Origin a message may state (the first with a literacy
    check, else the canon's default) and the canon's default Wealth.

    Args:
        rules: The canon's character rules.
    """
    stated_origins = rules.location.checked_origins
    location = stated_origins[0] if stated_origins else rules.defaults.location
    return f'"location": "{location}", "wealth": "{rules.defaults.wealth}"'


def _render_provenance_fragment() -> str:
    """The provenance bands: "Nobility 1-10%, Merchant 11-30%, ..." (#68).

    The canon's ``social_class`` table (``character-rules.json``), each row's
    label and the d100 rolls that land on it.
    """
    bands: list[str] = []
    low = 1
    for row in character_rules().social_class.rows:
        span = _span_text(low, row.up_to)
        bands.append(f"{social_class_display(row.label)} {span}%")
        low = row.up_to + 1
    return ", ".join(bands)


def _render_weapon_lead_fragment() -> str:
    """ "Weapon skills and Weapon Parry lead most tracks; ", when they do (#68).

    True when more than half the canon's tracks open their d20 table with a
    Weapon skill or Weapon Parry; otherwise the clause is left out and the
    yields sentence after it stands alone.
    """
    tracks = skill_rules().tracks.tracks.values()
    led = sum(
        1
        for track in tracks
        if is_weapon_skill(first := normalize_skill_name(track.skills[0]))
        or first == WEAPON_PARRY_SKILL
    )
    if led * 2 > len(tracks):
        return "Weapon skills and Weapon Parry lead most tracks; "
    return ""


def _render_tracks_fragment() -> str:
    """Every track by label with its XP a year, in the canon's order (#68).

    "Merchant (750 XP/year), Campaigner (1,200 XP/year), ...", from the
    canon's ``tracks`` (``skill-rules.json``).
    """
    return ", ".join(
        f"{track.label} ({track.xp_per_year:,} XP/year)"
        for track in skill_rules().tracks.tracks.values()
    )


#: What the default and Tarmar canons' tracks are known for: the one sentence
#: stating what tracks yield, written by hand because no rules file says what
#: a track is known for (the entries unique to a track's table name Morale for
#: Merchant and Skill Point for Magic, which would mislead the model). The
#: behaviour check's scenarios assume these tracks too. Revisit it if a canon
#: ever changes its tracks (issue #68).
TRACK_YIELDS_SENTENCE = (
    "Magic yields Spell Points (mana), Enchanting and Deceit; Underworld yields "
    "Stealth, Sleight of Hand, Poison and Bribery; Craft yields Maker Skills; "
    "Laborer can raise STR, DEX or CON."
)


def _render_levels_fragment() -> str:
    """The experience ladder and its skill-point rates, from the canon (#70).

    The ladder the skills code reads (``skill-rules.json``'s
    ``experience_levels``), written out rather than typed: the XP that reaches
    each level and the XP per skill point on the climb to it, the top rate
    carrying on past the top (prior-experience.md, issue #656).
    """
    first, *rest = skill_rules().experience.levels
    top = rest[-1]
    levels = ", ".join(
        f"{rung.level} ({rung.minimum_xp:,}; {rung.xp_per_skill_point:,})"
        for rung in rest
    )
    return (
        f"Each level after {first.level} (XP that "
        f"reaches it; XP per skill point on the way): {levels}. The last "
        f"rate runs on past {top.minimum_xp:,} XP."
    )


@derived_from_rules
@functools.cache
def section_character_creation() -> str:
    """The character creation section, built on first use from the canon.

    Its dice, point buy, provenance bands, starting age, tracks and ladder
    are the loaded canon's ``character-rules.json`` and ``skill-rules.json``
    (issues #68, #70), which no module may read while it imports. Cached, so
    every prompt holds the same string for the life of the process.
    """
    rules = character_rules()
    return (
        "## Character Creation\n1. Core Attributes. Rolled attributes are rolled for "
        "the player, never by the player, and an "
        "attribute number only ever comes from those dice or from a value the Game "
        "Master stated.\n"
        f"2. The {rules.fatigue_roll.dice} Fatigue roll is made as the character "
        "is made\n"
        f"3. Background: Provenance ({_render_provenance_fragment()}), Location "
        f"({_render_origin_choices(rules)}), Wealth ({'/'.join(rules.wealth.labels)}), "
        "rolled for the player when the character is made, "
        "with the skill the Location grants. A Location the message states (he "
        "grew up in a village) is chosen, not rolled: the rules let the Origin "
        "be rolled or chosen, so record it with set_background in the same "
        "plan, right after the action that makes the character and before its "
        "literacy roll. Record only a Location the message states: a player's "
        "Provenance and Wealth are rolled, never set, and a message that states "
        "no background needs no set_background. The Location sets the check to "
        "be literate at all, "
        f"rolled once on {rules.literacy_roll.dice} for the player like any "
        "other creation roll; a "
        "player's Origin is fixed once it is rolled or ruled. "
        f"{_render_game_master_origin_sentence(rules)}That check decides "
        "whether a character can read; the Literacy skill is only how well.\n"
        "4. Optional Prior Experience, bought a year at a time from age "
        f"{rules.age.starting}: each "
        "year requires a survival roll (death possible), gives a skill from the "
        f"track table (roll 1d{TRACK_TABLE_DIE_FACES} for the position), and ages "
        "the character "
        "(eventually with penalties). A run of years stops the moment a survival "
        "roll fails.\n\n"
        "### Experience Tracks\n"
        f"{_render_tracks_fragment()}. Each has its own survival target, pay "
        f"(a rate times skill level) and {TRACK_TABLE_DIE_FACES}-entry skill list. "
        "Rolling a "
        "skill you already have gives +1 toward its next level. "
        f"{_render_weapon_lead_fragment()}{TRACK_YIELDS_SENTENCE}\n\n"
        "### Levels and Skill Points\n"
        f"{_render_levels_fragment()}"
    )


def _strength_times(multiplier: float) -> str:
    """A load as a multiple of STR: "STR" for 1, else "STR×1.5"."""
    return "STR" if multiplier == 1 else f"STR×{multiplier:g}"


def _encumbrance_effect(level: EncumbranceLevel, gaits: GaitRules) -> str:
    """What one encumbrance level does: "−2, no Run or Sprint" (#68).

    The level's penalty, then the gaits it forbids ("no Run or Sprint"), or
    the one gait it leaves ("Walk only") with its cap when it has one ("Walk
    only, 1 hex max"); "no penalty" for a level that does neither.

    Args:
        level: The level.
        gaits: The loaded canon's gaits.
    """
    allowed = [gait for gait in gaits.order if gait not in level.forbidden_gaits]
    forbidden = list_gaits(combine_movement_restrictions(level.forbidden_gaits))
    restriction = ""
    if level.forbidden_gaits:
        restriction = (
            f"{gaits.slowest.title()} only"
            if allowed == [gaits.slowest]
            else f"no {forbidden}"
        )
    if level.walk_limit is not None:
        cap = f"{level.walk_limit} hex max"
        restriction = (
            f"{restriction}, {cap}" if restriction else f"{gaits.slowest.title()} {cap}"
        )
    if level.penalty and restriction:
        return f"{signed(level.penalty)}, {restriction}"
    if level.penalty:
        return f"{signed(level.penalty)} movement"
    return restriction or "no penalty"


def _render_encumbrance_fragment() -> str:
    """Every encumbrance level, its band of STR and its effect (#68).

    The canon's ``encumbrance.levels`` and ``gaits``
    (``equipment-rules.json``), lightest first, each level named by its key:
    "Light: to STR×1.5 (−1 movement)." The heaviest level, which has no
    multiplier, is the band over the one before it.
    """
    rules = equipment_rules()
    sentences: list[str] = []
    previous: float | None = None
    for index, level in enumerate(rules.encumbrance.levels):
        if level.max_multiplier is not None:
            band = ("up to " if index == 0 else "to ") + _strength_times(
                level.max_multiplier
            )
        elif previous is not None:
            band = f"over {_strength_times(previous)}"
        else:
            band = "any load"
        sentences.append(
            f"{level.key.title()}: {band} ({_encumbrance_effect(level, rules.gaits)})."
        )
        previous = level.max_multiplier
    return " ".join(sentences)


#: What each of the engine's phases does, by the name
#: :data:`tarmar_engine.engine.PHASES` gives it (#167). A phase the engine
#: adds or renames has no entry here and fails the prompt's build. The
#: initiative die is the engine's, filled in as the sequence is rendered
#: (issue #265).
_PHASE_DUTIES: Mapping[str, str] = MappingProxyType(
    {
        "Initiative": "{initiative_die} + adjDEX's value on the attribute ladder, "
        "rerolled "
        "every turn, acting in descending total (ties: higher adjDEX)",
        "Renew Spells": "DEX+INT+WIS order, pay mana for continuing spells",
        "Initial Movement": "initiative order; move or yield",
        "Final Movement": "those who yielded now move",
        "Actions": "adjusted DEX order (high to low)",
        "Forced Retreat": "those who dealt physical hits and took none push "
        "enemies back",
    }
)


def _render_turn_sequence_fragment() -> str:
    """The turn sequence, phase by phase, from the engine's phases (#167).

    :data:`tarmar_engine.engine.PHASES` numbers and names the phases the
    engine runs; :data:`_PHASE_DUTIES` says what each does.

    Raises:
        KeyError: A phase of the engine's has no entry in
            :data:`_PHASE_DUTIES`.
    """
    initiative_die = f"1d{INITIATIVE_DIE_SIDES}"
    phases = "\n".join(
        f"{number}. {name}: {_PHASE_DUTIES[name].format(initiative_die=initiative_die)}"
        for number, name in PHASES
    )
    return f"### Turn Sequence ({len(PHASES)} phases)\n{phases}\n\n"


def _hexes(count: int) -> str:
    """A count of hexes: "1 hex", "2 hexes".

    Args:
        count: How many hexes.
    """
    return f"{count} hex" if count == 1 else f"{count} hexes"


#: How many missile range bands the prompt names before the slope the rest
#: follow: "0-2 megahexes 0, 3-4 −1, 5-6 −2, 7-8 −3, then −1 per further 2
#: megahexes" (#167).
_MISSILE_BANDS_NAMED = 4

#: The farthest megahex a missile range band is followed to. A band still
#: open there never ends, and the prompt cannot state it.
_MISSILE_BAND_SEARCH_LIMIT = 100


def _missile_penalty(megahexes: int) -> int:
    """The engine's missile penalty at a range of ``megahexes`` (#167).

    Args:
        megahexes: The range in megahexes.
    """
    return missile_range_penalty(megahexes * HEXES_PER_MEGAHEX_STEP)


def _missile_bands(count: int) -> list[tuple[int, int, int]]:
    """The first ``count`` missile range bands, nearest first (#167).

    A band is the run of megahexes that share one penalty, from
    :func:`tarmar_engine.hexes.missile_range_penalty`.

    Args:
        count: How many bands.

    Returns:
        Each band's nearest and farthest megahex and its penalty.

    Raises:
        ValueError: A band runs past :data:`_MISSILE_BAND_SEARCH_LIMIT`.
    """
    bands: list[tuple[int, int, int]] = []
    low = 0
    while len(bands) < count:
        penalty = _missile_penalty(low)
        high = low
        while _missile_penalty(high + 1) == penalty:
            high += 1
            if high > _MISSILE_BAND_SEARCH_LIMIT:
                raise ValueError(
                    f"the missile penalty {penalty} from {low} megahexes has no "
                    f"end within {_MISSILE_BAND_SEARCH_LIMIT} megahexes"
                )
        bands.append((low, high, penalty))
        low = high + 1
    return bands


def _band_shape(band: tuple[int, int, int], previous_penalty: int) -> tuple[int, int]:
    """A band's width in megahexes and its change of penalty from the last."""
    low, high, penalty = band
    return high - low + 1, penalty - previous_penalty


def _render_missile_range_fragment() -> str:
    """The missile range bands, from the engine's penalty function (#167).

    Names the first :data:`_MISSILE_BANDS_NAMED` bands, then the slope the
    rest follow, read off the next band and held to by the one after it:
    "Missiles: 0-2 megahexes 0, 3-4 −1, 5-6 −2, 7-8 −3, then −1 per further
    2 megahexes."

    Raises:
        ValueError: The two bands after the named ones differ in width or in
            change of penalty, so no single slope describes the rest.
    """
    bands = _missile_bands(_MISSILE_BANDS_NAMED + 2)
    named, (next_band, band_after) = bands[:-2], bands[-2:]
    width, step = _band_shape(next_band, named[-1][2])
    if _band_shape(band_after, next_band[2]) != (width, step):
        raise ValueError(
            f"the missile range bands past {named[-1][1]} megahexes follow no "
            "single slope"
        )
    first_low, first_high, first_penalty = named[0]
    spans = [
        f"{_span_text(first_low, first_high)} megahexes {signed(first_penalty)}",
        *(
            f"{_span_text(low, high)} {signed(penalty)}"
            for low, high, penalty in named[1:]
        ),
    ]
    further = "megahex" if width == 1 else f"{width} megahexes"
    return f"Missiles: {', '.join(spans)}, then {signed(step)} per further {further}."


def _render_miss_bands(bands: tuple[MissBand, ...]) -> str:
    """How far a missed burst goes, a line to each band of how much the roll
    missed by: "- Missed by 1 to 3: 1 hex away"."""
    spans = [
        str(band.missed_by)
        if following.missed_by == band.missed_by + 1
        else f"{band.missed_by} to {following.missed_by - 1}"
        for band, following in itertools.pairwise(bands)
    ] + [f"{bands[-1].missed_by} or more"]
    return "\n".join(
        f"- Missed by {span}: {_hexes(band.hexes)} away"
        for span, band in zip(spans, bands, strict=True)
    )


def _spell_kind(spell: Spell) -> str:
    """What a spell is, whatever its element: "Ball" of a Fire Ball. Every
    element's is one rung of the same ladder, alike in all its numbers."""
    return spell.name.split()[-1]


def _render_spell_damage(*, aimed: bool) -> str:
    """The damage of each kind of spell that is aimed, or of each that isn't:
    "Missile 1d6, Ball 2d6, Bolt 3d6", from the engine's spells (#372)."""
    return ", ".join(
        dict.fromkeys(
            f"{_spell_kind(spell)} {spell.damage}"
            + ("" if aimed else f" to {spell.damage_pool.title()}")
            for spell in SPELLS.values()
            if spell.damage and not spell.heals and spell.targeted is aimed
        )
    )


def _render_armour_against_spells() -> str:
    """Which damaging spells a target's armour helps against, from the engine's
    own flag (#403): "Each target's stops come off Missile and Bolt; armour and
    shields are no help against Ball, Fatigue or Wound. "."""
    ignores_armour = {
        _spell_kind(spell): spell.ignores_armour
        for spell in SPELLS.values()
        if spell.damage and not spell.heals
    }
    stopped = [kind for kind, ignores in ignores_armour.items() if not ignores]
    unstopped = [kind for kind, ignores in ignores_armour.items() if ignores]
    rules = []
    if stopped:
        named = listed_in_words(stopped, and_word=PROMPT_AND_WORD)
        rules.append(f"each target's stops come off {named}")
    if unstopped:
        named = listed_in_words(unstopped, and_word=PROMPT_OR_WORD)
        rules.append(f"armour and shields are no help against {named}")
    sentence = "; ".join(rules)
    return f"{sentence[:1].upper()}{sentence[1:]}. " if sentence else ""


def _render_bursts() -> str:
    """Each kind of spell that strikes an area, from the engine's spells (#368)."""
    bursts = {
        _spell_kind(spell): spell.burst
        for spell in SPELLS.values()
        if spell.burst is not None
    }
    directions = ", ".join(
        f"{face} {direction}" for face, direction in enumerate(DIRECTION_NAMES, 1)
    )
    return " ".join(
        f"A {kind} bursts where it lands, hit or miss. Its damage is rolled once: "
        "everyone in that hex takes it, friends and the caster too, and everyone in "
        f"the hexes around it{_burst_reach(burst.edge_radius)} takes "
        f"1/{burst.edge_divisor}, rounded down. If the aim roll misses, it lands "
        "off its mark:\n"
        f"{_render_miss_bands(burst.miss_bands)}\n"
        f"Then roll {burst.scatter_dice} for the direction: {directions}."
        for kind, burst in bursts.items()
    )


def _render_plain_misses() -> str:
    """What a spell aimed at a hex does on a miss when it doesn't burst: "A
    Missile or Bolt that misses strikes nobody. "."""
    kinds = dict.fromkeys(
        _spell_kind(spell)
        for spell in SPELLS.values()
        if spell.targeted and spell.burst is None
    )
    if not kinds:
        return ""
    named = listed_in_words(list(kinds), and_word=PROMPT_OR_WORD)
    return f"A {named} that misses strikes nobody. "


def _burst_reach(radius: int) -> str:
    """How far "the hexes around it" go, said only past the first ring."""
    return "" if radius == 1 else f", out to {_hexes(radius)},"


def _render_aimed_and_shared_spells_fragment() -> str:
    """Where a spell may be aimed, what a burst strikes, and Heal and Shield on
    a friend (#365, #368, #372), with every number the engine's.

    In the combat section and not the canon's magic section: the engine plays
    them, the same under every canon.
    """
    shield, heal = SPELLS["shield"], SPELLS["heal"]
    return (
        "### Aimed Spells, Heal and Shield\n"
        f"The spells {_render_spell_damage(aimed=True)}: to Fatigue. "
        f"{_render_armour_against_spells()}"
        f"Aimed, {AIM_DICE} ≤ the caster's DEX, at an enemy or any hex, they strike "
        "whoever is there when they land, friend or foe. "
        f"{_render_bursts()} {_render_plain_misses()}"
        f"The spells {_render_spell_damage(aimed=False)}: no aim roll. These and "
        "True Magic workings go at a figure, never at a hex.\n"
        f"{heal.name} and {shield.name} go on the caster or a friend in an "
        "adjacent hex, conscious or not; if the friend has died or moved away by "
        "then, the action is lost but no mana is spent. If the caster falls "
        f"unconscious or dies, a {shield.name} on a friend ends at once, even in the "
        "middle of a turn. "
        f"{heal.name}: {heal.damage} Fatigue, and {heal.body_when_strong} Body too "
        "on a casting roll that is strong or better. "
        f"{shield.name}: {signed(shield.tn_bonus)} TN, and {shield.aim_penalty} off "
        "the DEX a spell is aimed at its wearer with."
    )


@derived_from_rules
@functools.cache
def section_combat() -> str:
    """The combat section, built on first use for its canon numbers.

    The skill check's dice, the shields' Target Number bonuses and the
    encumbrance levels are the loaded canon's ``skill-rules.json``,
    ``equipment.json`` and ``equipment-rules.json`` (issue #68), which no
    module may read while it imports. The phases, the side, rear,
    hand-to-hand and Defend/Dodge bonuses, the thrown and missile range
    penalties, the Run and Sprint Fatigue and the slow walk's reach are the
    engine's (issue #167). Cached, so every prompt holds the same string for
    the life of the process.
    """
    return (
        "## Combat System\n"
        "Hex = 5 feet; each movement phase is about "
        "5 seconds. Megahex = 7 hexes (1 centre + 6 around it). Each figure "
        "faces one hex side: physical attacks go only into your front hexes, and "
        "spells you don't aim reach your own hex, adjacent hexes or any hex "
        "in front; turning to face your target is free. Prone or crawling figures count every hex as rear. A one-hex figure is engaged "
        "when it stands in an armed enemy's front hex, and figures stop moving the "
        "moment they are engaged.\n\n"
        f"{_render_turn_sequence_fragment()}"
        f"### Attack Rolls ({ATTACK_DIE} roll-over)\n"
        f"Roll {ATTACK_DIE} + to-hit bonus; HIT if it reaches "
        "the target's Target Number (TN).\n"
        + _render_crit_fragment(CRIT_DAMAGE_ROLLS, SEVERE_CRIT_DAMAGE_ROLLS)
        + f"Natural 1 = auto-miss + fumble — roll {FUMBLE_DIE}: "
        + _render_fumble_fragment(FUMBLE_TABLE)
        + ".\n"
        + _render_attribute_ladder_fragment()
        + "To-hit bonus = DEX combat mod (combat DEX on the ladder) + weapon "
        "skill + STR-fit penalty + situational mods.\n"
        "Weapon skill: taken for ONE specific weapon and worth "
        f"{signed(SKILL_BONUS_PER_LEVEL)} per skill level "
        "with it, with NO cap on level or bonus. With "
        "another weapon of the SAME class, it is worth "
        f"{_same_class_share()} the "
        f"level rounded down (level {_SAME_CLASS_EXAMPLE_LEVEL} = "
        f"{signed(same_class_skill_bonus(_SAME_CLASS_EXAMPLE_LEVEL))}); with a "
        "weapon of any other class, nothing. "
        "Raising it to level N costs N skill points, N(N+1)/2 in total.\n"
        "STR-fit: you MAY wield a weapon under its STR requirement, but take "
        f"{signed(strength_fit_penalty(0, 1))} to "
        "hit per point of STR shortfall.\n"
        "TN = base (weapon-class × armour-tier matrix below) + the shield's "
        "TN bonus (under Equipment) + defender dodge (the "
        "defender's combat DEX on the ladder, minimum 0).\n"
        + _render_matrix_fragment(MATRIX, ARMOUR_TIERS)
        + "Damage on a hit = weapon dice + damage mod + STR bonus − armour stops "
        "(min 0). STR bonus = STR on the ladder; a "
        "Piercing weapon (dagger, rapier) adds the larger of the STR and "
        "combat DEX values instead; a crossbow adds nothing; bare hands add "
        "no bonus (they roll their own STR table), and neither do a beast's "
        "natural attacks. On a critical the damage mod and the STR bonus are added "
        "once. HYBRID "
        "armour: a Heavy Striking/Heavy Thrusting weapon vs Heavy armour ignores "
        "HALF the stops.\n\n"
        f"### Situational Modifiers (cumulative; add to the attacker's {ATTACK_DIE})\n"
        f"Side hex {signed(SIDE_HEX_BONUS)}; rear hex "
        f"{signed(REAR_HEX_BONUS)}; pole weapon vs charging "
        "opponent +2; crossbow fired prone +1; waiting for an opening +1 (one "
        "turn) or +2 (two or more). Target invisible "
        "−6; target in a "
        "shadow hex −4; one-hex target in flight −4; giant snake −3; multi-hex "
        "target in flight −1. Attacker in shadow or firing through it −6; "
        "two-weapon fighting −4 on both; sweeping blow across all three front "
        "hexes −4; standing in fire, on a body, or moving over broken ground −2. "
        "Thrown weapons "
        f"{signed(thrown_range_penalty(1))} per hex of range. "
        f"{_render_missile_range_fragment()}\n\n"
        "### Movement Speeds\n"
        "Movement modifier = CON mod + STR mod + DEX mod. Sprint 18+mod hexes "
        f"({SPRINT_FATIGUE_COST} Fatigue/turn, no action); Run 12+mod "
        f"({RUN_FATIGUE_COST} Fatigue/turn, no action); "
        "Jog 7+mod (free in combat; may charge, dodge, drop); Walk 4+mod (may "
        f"ready a weapon); Slow walk up to {_hexes(WALK_SLOW_MAX)} (may cast, "
        "fire a missile, "
        "disbelieve); Stand still (stand up, pick up a weapon). Dropping a pack "
        "is free at the start of movement; picking it up takes a full turn.\n\n"
        "### Encumbrance (weight carried vs STR, in lbs)\n"
        f"{_render_encumbrance_fragment()}\n\n"
        "### Defending, Dodging, Disengaging, Hand-to-Hand\n"
        "As your action, Dodge (disengaged, vs missiles and thrown) or Defend "
        f"(engaged, vs melee) adds {signed(DEFEND_DODGE_TN_BONUS)} to your own TN "
        "for the rest of the turn. A Dodge also takes "
        f"{DODGE_DEX_CHECK_PENALTY} off the DEX a spell is aimed at you with; a "
        "Defend with a melee weapon in hand adds a "
        f"further {signed(WEAPON_PARRY_TN_PER_LEVEL)} a level of Weapon Parry, up to "
        f"{signed(WEAPON_PARRY_TN_MOST)} more.\n"
        "Disengaging: shift one hex or stand still during "
        "movement, or move one hex instead of attacking; a faster enemy (higher "
        "adjDEX) still strikes, a slower one attacks at a penalty equal to the "
        "adjDEX difference. That attack is an ordinary melee attack "
        f"(no {signed(RANGE_ZERO_TO_HIT)}, no {signed(HTH_TO_HIT_BONUS)}) even from "
        "an enemy in hand-to-hand with another figure, who can't make it with a "
        "long weapon. Leaving hand-to-hand: 4d6 ≤ DEX to stand and step to an "
        "adjacent empty hex.\n"
        "Hand-to-hand is with an enemy beside you, each in its own hex, until "
        "anything moves you apart. A figure may enter it if the enemy has a back "
        "to the wall, is down, prone or kneeling, has the lower movement modifier, "
        "is attacked from the rear, or agrees. Or it may STEP INSIDE a weapon "
        "longer than its own (not a beast, nor a weapon with no length, such as a "
        "bow), as its action and with no attack, keeping its weapon: the enemy "
        "makes a free attack first (one a turn), unless down, held, in "
        "hand-to-hand already or not facing it; if that attack does any damage, "
        "the figure stays outside.\n"
        "In hand-to-hand a weapon's length decides. Short, or bare hands: "
        f"{signed(HTH_TO_HIT_BONUS)} to hit. Medium: {signed(RANGE_ZERO_TO_HIT)} to hit, "
        "and the figure keeps it. Long: it can't strike anyone or parry. A figure "
        "holding a medium or long weapon drops it, free, the same turn, to enter or "
        "grapple (ATTEMPT HTH), to CHARGE ATTACK (HTH), which is a strike and not a "
        f"grapple, or to strike bare-handed at {signed(HTH_TO_HIT_BONUS)} once "
        "inside. SHEATHE WEAPON keeps it but "
        "takes the action. Casting in hand-to-hand drops a weapon too, "
        "unless the spell needs no gestures. If an enemy gets inside before your "
        "action, a missile shot or a long weapon's attack you chose is lost, a "
        "DISENGAGE becomes leaving hand-to-hand, and a weapon you chose to ready, "
        "change or pick up is still readied.\n"
        "A figure held in a grapple may only struggle free (4d6 ≤ DEX), strike back "
        "(with a short weapon, or dropping another, free, and bare-handed), hold "
        "still, or cast a spell that needs no gestures and no words. A shield, "
        "Dodge or Defend gives it nothing; a Squeeze, its captor's bare-handed "
        "strike, also ignores its "
        "DEX dodge, the Shield spell and Blur, but not its armour. "
        f"{_render_bare_handed_fragment()}\n\n"
        f"{_render_aimed_and_shared_spells_fragment()}\n\n"
        "### Forced Retreat\n"
        "If you dealt physical hits and took none: push the enemy back 1 hex in "
        "any direction, then choose to advance into the vacated hex or stand "
        "still. No retreat hex = the enemy rolls "
        f"{TARMAR.retreat.blocked_save_dice} ≤ DEX or falls. The two figures of a "
        "grapple neither force nor suffer a retreat until the turn "
        "after the hold ends."
    )


def _read_canon_prompt_file(path: Path, description: str) -> str:
    """A canon prompt file's text, verbatim less its trailing newlines.

    Dropping the trailing newlines lets the file join the sections either side
    of it with the same blank line every section does, so a canon's file
    reproduces the constant it replaced byte for byte.

    Args:
        path: The file under the canon's ``gm-prompt/``.
        description: What the file is, for the error message.

    Returns:
        The file's text without its trailing newlines.

    Raises:
        IsADirectoryError: ``path`` exists but is not a file.
        OSError: The file exists but cannot be read.
        UnicodeDecodeError: The file is not UTF-8.
    """
    if not path.is_file():
        raise IsADirectoryError(f"The {description} {path} is not a file")
    return path.read_text(encoding="utf-8").rstrip("\n")


def _refuse_a_tarmar_canon_without(
    path: Path, description: str, canon_name: str
) -> None:
    """Fail when the Tarmar canon lacks one of its prompt files (#922).

    Another canon may leave a prompt file out and get a fallback. The Tarmar
    canon always carries both, so a missing one means a broken checkout, and
    a fallback would quietly change the production prompt (and its cache).

    Args:
        path: The prompt file that does not exist.
        description: What the file is, for the error message.
        canon_name: The loaded canon's name.

    Raises:
        FileNotFoundError: ``canon_name`` is the Tarmar canon's.
    """
    if canon_name == TARMAR_CANON_NAME:
        raise FileNotFoundError(
            f"The Tarmar canon has no {description} at {path}; its prompt "
            "files are required, not optional"
        )


# The magic section is canon too (issue #922): the Tarmar canon's carried
# GM-side prose the public magic pages leave out, so it lives in the canon
# directory as
# ``gm-prompt/magic.md``. A canon without one gets the default canon's, which
# says only what the public rules say; the Tarmar canon without one is an
# error. Seven of its subsections are not the file's (Special Casting Results
# and Borrowing since issue #48; Push, Channel, Runaway and Counterspell since
# #127; True Magic since tarmar-studio #208): they state numbers the canon's
# ``magic-rules.json`` holds and the
# battle board plays, so the engine builds them from that file
# (:data:`GENERATED_MAGIC_SUBSECTIONS`) and the file leaves them empty.
def load_magic_section(
    path: Path = MAGIC_PROMPT_FILE,
    fallback: Path = DEFAULT_MAGIC_PROMPT_FILE,
    canon_name: str = CANON_NAME,
) -> str:
    """The magic section of the system prompt, read from the canon (#922).

    Args:
        path: The canon's ``gm-prompt/magic.md``.
        fallback: The file used when ``path`` does not exist: the default
            canon's magic section.
        canon_name: The loaded canon's name; the Tarmar canon gets no
            fallback.

    Returns:
        The text of ``path``, or of ``fallback`` (with a warning logged) when
        the canon has no magic section.

    Raises:
        IsADirectoryError: The file read exists but is not a file.
        FileNotFoundError: The Tarmar canon has no ``path``, or neither
            ``path`` nor ``fallback`` exists.
        OSError: The file exists but cannot be read.
        UnicodeDecodeError: The file is not UTF-8.
    """
    if not path.exists():
        _refuse_a_tarmar_canon_without(path, "magic section", canon_name)
        logger.warning(
            "The canon has no magic section at %s; the GM prompt uses the "
            "default canon's, %s.",
            path,
            fallback,
        )
        if not fallback.exists():
            raise FileNotFoundError(f"No magic section at {path} or {fallback}")
        return _read_canon_prompt_file(fallback, "magic section")
    return _read_canon_prompt_file(path, "magic section")


#: The word the prompt names a Runaway by, wherever a casting or a Debt Roll
#: can start one.
_RUNAWAY = "Runaway"

#: A failing casting total that spends the spell's mana, in the casting table.
_SPELL_FAILS_MANA_LOST = "(spell fails, mana lost)"

#: The casting table's failures when the canon has no ``casting_failure``
#: block: the loader's and ``MagicRules``' own words for the null block.
NO_CASTING_FAILURE_SENTENCE = (
    "The attribute alone judges a casting roll: no natural total fails on its "
    f"own, a failed cast keeps its mana, and no cast starts a {_RUNAWAY}."
)

#: Borrowing when the canon has no ``borrowing`` block: the engine refuses a
#: borrow with no Borrowing rules.
NO_BORROWING_SENTENCE = (
    "A caster without the mana for a spell cannot cast it; there is no Borrowing."
)


class MagicSectionError(ValueError):
    """The canon's magic section cannot take the subsections the engine builds.

    A subsection the engine builds from ``magic-rules.json`` (issue #48) has a
    body in the file, or its heading is missing. Prose under such a heading
    would be a second statement of numbers the rules file holds, which is the
    defect #48 removes, so it is refused rather than silently replaced.
    """


def _render_casting_success_fragment(tiers: tuple[CastingSuccessTier, ...]) -> str:
    """The casting roll's special successes, from the canon's tiers (#48).

    The canon's ``casting_success_tiers`` (``magic-rules.json``), lowest
    natural total first, the default canon's being "3: Lucky cast (+1 to the
    spell's rolled damage or healing)". "" when the canon has no tiers.
    """
    items: list[str] = []
    for tier in sorted(tiers, key=lambda tier: min(tier.natural_totals)):
        effects: list[str] = []
        if tier.effect_bonus:
            effects.append(
                f"{signed(tier.effect_bonus)} to the spell's rolled damage or healing"
            )
        if tier.mana_refund:
            effects.append(f"{tier.mana_refund} mana handed back")
        items.append(
            f"{totals_in_words(tier.natural_totals, or_word=PROMPT_OR_WORD)}: "
            f"{tier.label} "
            f"({', '.join(effects) or 'no bonus'})"
        )
    return "; ".join(items) + "." if items else ""


def _render_casting_failure_fragment(
    casting_failure: CastingFailureRules | None,
) -> str:
    """The casting roll's failing naturals, from the canon's block (#48).

    The canon's ``casting_failure`` (``magic-rules.json``): every natural
    total from its floor to the casting dice's highest, the Runaway total
    "catastrophic", the other mana-spending totals "bad fumble", and the rest
    "fumble", a run of them said once ("15-18"). Those three words are the
    engine's for the three kinds of failing total.
    """
    if casting_failure is None:
        return NO_CASTING_FAILURE_SENTENCE
    items: list[str] = []
    plain_totals: list[int] = []

    def close_the_plain_run() -> None:
        if plain_totals:
            span = _span_text(plain_totals[0], plain_totals[-1])
            items.append(f"{span}: fumble (spell fails, mana kept)")
            plain_totals.clear()

    floor = casting_failure.fumble_floor
    _, highest = dice_total_range(CASTING_DICE)
    for total in range(floor, highest + 1):
        if total == casting_failure.runaway_total:
            item = (
                f"{total}: catastrophic {_SPELL_FAILS_MANA_LOST} — triggers {_RUNAWAY}"
            )
        elif total in casting_failure.mana_lost_totals:
            item = f"{total}: bad fumble {_SPELL_FAILS_MANA_LOST}"
        else:
            plain_totals.append(total)
            continue
        close_the_plain_run()
        items.append(item)
    close_the_plain_run()
    return (
        f"A natural {floor} or more fails whatever the attribute: {'; '.join(items)}."
    )


def render_special_casting_results(rules: MagicRules) -> str:
    """The body of ``### Special Casting Results``, from the canon (#48).

    The successes from ``casting_success_tiers``, then the failures from
    ``casting_failure`` (``magic-rules.json``), the rules the battle board
    plays a casting roll by.

    Args:
        rules: The canon's magic rules.
    """
    sentences = (
        _render_casting_success_fragment(rules.casting_success_tiers),
        _render_casting_failure_fragment(rules.casting_failure),
    )
    return " ".join(sentence for sentence in sentences if sentence)


def render_borrowing(rules: MagicRules) -> str:
    """The body of ``### Borrowing``, from the canon's ``borrowing`` block (#48).

    The debt cap, the Debt Roll's dice, attributes and penalty, each failure
    band and what it costs (tarmar-studio #190), the automatic failures and
    the band they land in, and where mana handed back goes
    (``magic-rules.json``), as the battle board settles a borrowed cast.

    Args:
        rules: The canon's magic rules.
    """
    borrowing = rules.borrowing
    if borrowing is None:
        return NO_BORROWING_SENTENCE
    spend = "Spend all remaining mana, borrow the rest as Debt"
    sentences = [
        f"{spend}."
        if borrowing.max_debt is None
        else f"{spend}, up to {borrowing.max_debt} owed in all."
    ]
    target = " + ".join(borrowing.debt_attributes)
    if borrowing.penalty_per_debt == 1:
        target += " − Debt"
    elif borrowing.penalty_per_debt:
        target += f" − {borrowing.penalty_per_debt} × Debt"
    sentences.append(f"Debt Roll after the spell: {borrowing.debt_dice} ≤ ({target}).")
    sentences.extend(_debt_band_sentence(band) for band in borrowing.failure_bands)
    if borrowing.automatic_failure_totals:
        totals = totals_in_words(
            borrowing.automatic_failure_totals, or_word=PROMPT_OR_WORD
        )
        sentences.append(
            f"A natural {totals} always fails: "
            f"{_band_label(borrowing.automatic_band())}."
        )
    sentences.append("The Debt is all the caster owes at the roll.")
    sentences.append("A failed Debt Roll cannot undo the spell, which has resolved.")
    sentences.append(
        "Mana handed back pays the Debt before it refills the pool."
        if borrowing.refunds_pay_debt_first
        else "Mana handed back refills the pool; the Debt stays owed."
    )
    return " ".join(sentences)


#: Push when the canon has no ``push`` block: the engine offers no push.
NO_PUSH_SENTENCE = "A spell is cast at its cost; there is no Push and no Control Roll."

#: Channel when the canon has no ``channel`` block: nothing bounds a casting.
NO_CHANNEL_SENTENCE = (
    "There is no Channel: only the caster's mana, and the push and debt caps "
    "where the rules set them, bound a casting."
)

#: True Magic when the canon has no ``true_magic`` block: the engine offers
#: no craft and no True cast (tarmar-studio #208).
NO_TRUE_MAGIC_SENTENCE = (
    "There is no True Magic: no caster crafts a working or makes a True cast."
)

#: Runaway when the canon has no ``runaway`` block: the engine narrates and
#: flags a Runaway but gives it no later turns.
NO_RUNAWAY_SENTENCE = (
    f"A {_RUNAWAY} is narrated when it starts; the rules give it no later "
    "turns, no drain and no anchor roll."
)

#: Counterspell when the canon has no ``counterspell`` block: the engine
#: offers no counter.
NO_COUNTERSPELL_SENTENCE = (
    "No mage may commit mana to counter another's casting; there is no Counterspell."
)

#: What a casting's later costs are reckoned from, in the Runaway subsection.
_ORIGINAL_COST = "the original casting cost"

#: What a kind of magic's Channel caps, by its ``counts_cost``
#: (:attr:`~tarmar_engine.magic.ChannelDerivation.counts_cost`,
#: tarmar-studio #196): the casting's whole mana, or only the mana past the
#: spell's cost, which then always fits.
_CHANNEL_CAPS = {
    True: "the spell's cost and any pushed mana together",
    False: "only the mana pushed or borrowed past the spell's cost, which always fits",
}

#: How the Channel subsection opens, alone or with what every kind caps.
_CHANNEL_OPENING = "Hard cap on mana per casting"

#: The word a kind of magic's key is named by in the Channel subsection
#: (:func:`_kind_name`), as an encumbrance level's key is its label.
_MAGIC_WORD = "Magic"


def _kind_name(kind: str) -> str:
    """A kind of magic as the prompt names it: "rote" is "Rote Magic".

    Args:
        kind: A key of the canon's ``channel.derivations``.
    """
    return f"{kind.replace('_', ' ').title()} {_MAGIC_WORD}"


def _times(multiplier: int, quantity: str) -> str:
    """``quantity`` taken ``multiplier`` times, as the prompt writes it.

    Args:
        multiplier: How many times; 1 names the quantity alone.
        quantity: What is multiplied, "the original casting cost".
    """
    return quantity if multiplier == 1 else f"{multiplier} × {quantity}"


def _named_runaway(label: str) -> str:
    """An outcome's label, said to be a Runaway unless it already says so.

    Args:
        label: The outcome as the canon labels it, "Surge" or "Runaway".
    """
    if label.casefold() == _RUNAWAY.casefold():
        return label
    return f"{label}, {with_article(_RUNAWAY)}"


def _control_target(push: PushRules) -> str:
    """The Control Roll's target: the attribute less the penalty (#127).

    The penalty counts the pushed mana alone, or the spell's cost with it
    when the canon's ``base_cost_counts_as_invested`` says so.

    Args:
        push: The canon's Push rules.
    """
    if not push.penalty_per_mana:
        return push.control_attribute
    invested = (
        "spell cost + mana pushed"
        if push.base_cost_counts_as_invested
        else "mana pushed"
    )
    return (
        f"{push.control_attribute} − {_times(push.penalty_per_mana, f'({invested})')}"
    )


def _band_margins(band: MarginBand) -> str:
    """A failure band's margins as the prompt writes them: "1-3" or "7+".

    Args:
        band: A band of the Control Roll's or the Debt Roll's failures.
    """
    if band.highest_margin is None:
        return f"{band.lowest_margin}+"
    return _span_text(band.lowest_margin, band.highest_margin)


def _band_label(band: MarginBand) -> str:
    """A failure band's label, said to be a Runaway when it is one.

    Args:
        band: A band of the Control Roll's or the Debt Roll's failures.
    """
    return _named_runaway(band.label) if band.is_runaway else band.label


def _control_band_sentence(band: ControlBand) -> str:
    """One failure band of the Control Roll: its margins, label and effect.

    Args:
        band: A band of the canon's ``push.failure_bands``.
    """
    if band.spell_takes_effect:
        bonus = "with" if band.push_bonus_applies else "without"
        effect = f"spell takes effect {bonus} the push's bonus"
    else:
        effect = "spell fails"
    return f"Fail by {_band_margins(band)}: {_band_label(band)} ({effect})."


def _pool_name(pool: str) -> str:
    """A combatant pool as the prompt names it: "Fatigue", "Body".

    Args:
        pool: The pool's engine name (``tarmar_engine.state.CASTER_POOLS``).
    """
    return pool.title()


def _debt_band_sentence(band: DebtBand) -> str:
    """One failure band of the Debt Roll: its margins, label and cost.

    Args:
        band: A band of the canon's ``borrowing.failure_bands``.
    """
    sentence = f"Fail by {_band_margins(band)}: {_band_label(band)}"
    if band.cost_pool is not None and band.cost_per_debt:
        lost = _times(band.cost_per_debt, "the Debt")
        sentence += f" (lose {lost} in {_pool_name(band.cost_pool)})"
    return f"{sentence}."


#: The push payoff's phrases, each said in more than one of its sentences.
_FOR_EACH_MANA_PUSHED = "for each mana pushed"
_CAN_BE_PUSHED = "can be pushed"

#: The Push subsection when the canon gives no spell's effect a push bonus:
#: no spell takes a push, so no Control Roll follows one (#150's review).
NOTHING_PUSHABLE_SENTENCE = (
    f"No spell {_CAN_BE_PUSHED}: no rolled effect takes a push bonus, so there is "
    "no Control Roll."
)


def _nothing_pushable(push: PushRules) -> bool:
    """No kind of effect and no spell takes a push bonus (#150).

    A spell named in ``spell_effect_bonus_per_mana`` always has a rolled
    effect (the loader holds it to one), so it is pushable whatever its kind.
    """
    return (
        not push.effect_bonus_per_mana_by_kind and not push.spell_effect_bonus_per_mana
    )


def _render_push_payoff(push: PushRules) -> str:
    """What a push adds, and which spells may take one, from the canon (#150).

    The canon's ``push.effect_bonus_per_mana_by_kind`` and
    ``spell_effect_bonus_per_mana``, as the battle board adds them
    (:meth:`~tarmar_engine.magic.PushRules.bonus_per_mana`), the default
    canon's being "The push's bonus: +1 to the spell's rolled damage for each
    mana pushed. Only a spell that rolls damage can be pushed." A push with
    nothing pushable is :data:`NOTHING_PUSHABLE_SENTENCE`, not this.

    Args:
        push: The canon's Push rules, with something pushable.
    """
    # The engine's own order of kinds, so the words do not follow the file's.
    kinds = [
        (kind, push.effect_bonus_per_mana_by_kind[kind])
        for kind in SpellEffectKind
        if kind in push.effect_bonus_per_mana_by_kind
    ]
    kind_words = f" {PROMPT_OR_WORD} ".join(kind.value for kind, _bonus in kinds)
    sentences: list[str] = []
    if len({bonus for _kind, bonus in kinds}) == 1:
        bonus = signed(kinds[0][1])
        sentences.append(
            f"The push's bonus: {bonus} to the spell's rolled {kind_words} "
            f"{_FOR_EACH_MANA_PUSHED}."
        )
    elif kinds:
        each = ", ".join(
            f"{signed(bonus)} to its rolled {kind.value}" for kind, bonus in kinds
        )
        sentences.append(f"The push's bonus, {_FOR_EACH_MANA_PUSHED}: {each}.")
    sentences.extend(
        f"{SPELLS[spell_key].name}: {signed(bonus)} "
        f"{_FOR_EACH_MANA_PUSHED}, whatever its kind's bonus."
        for spell_key, bonus in sorted(push.spell_effect_bonus_per_mana.items())
    )
    # A spell named above whose kind takes no bonus may be pushed all the same.
    named_beyond = any(
        spell_effect_kind(SPELLS[spell_key]) not in push.effect_bonus_per_mana_by_kind
        for spell_key in push.spell_effect_bonus_per_mana
    )
    if kinds:
        only = f"Only a spell that rolls {kind_words}"
        if named_beyond:
            only += ", or one named above,"
        sentences.append(f"{only} {_CAN_BE_PUSHED}.")
    else:
        sentences.append(f"Only a spell named above {_CAN_BE_PUSHED}.")
    return " ".join(sentences)


def render_push(rules: MagicRules) -> str:
    """The body of ``### Push (Boosting)``, from the canon's ``push`` (#127).

    What a push adds and which spells may take one (#150), the Control
    Roll's dice, attribute and penalty, its failure bands, and the natural
    totals that are always a Runaway (``magic-rules.json``), as the battle
    board settles a pushed cast.

    Args:
        rules: The canon's magic rules.
    """
    push = rules.push
    if push is None:
        return NO_PUSH_SENTENCE
    if _nothing_pushable(push):
        return NOTHING_PUSHABLE_SENTENCE
    sentences = ["Invest extra mana for greater effect.", _render_push_payoff(push)]
    if push.max_push_mana is not None:
        sentences.append(f"No more than {push.max_push_mana} mana may be pushed.")
    sentences.append(f"Control Roll: {push.control_dice} ≤ {_control_target(push)}.")
    sentences.extend(_control_band_sentence(band) for band in push.failure_bands)
    runaway_band = push.runaway_band()
    if push.automatic_runaway_totals and runaway_band is not None:
        totals = totals_in_words(push.automatic_runaway_totals, or_word=PROMPT_OR_WORD)
        sentences.append(
            f"Natural {totals}: always {_named_runaway(runaway_band.label)}."
        )
    return " ".join(sentences)


def _channel_derivation_sentence(
    kind: str, derivation: ChannelDerivation, *, names_its_cap: bool
) -> str:
    """How one kind of magic's Channel derives, from its skill level (#127).

    A kind whose Channel reads a general skill names that skill, and what
    advancing it costs when the canon's ``skill-rules.json`` charges a
    multiple of the ordinary cost.

    Args:
        kind: The kind of magic's key in ``channel.derivations``.
        derivation: How that kind's Channel derives.
        names_its_cap: Whether to say what the kind's Channel caps
            (:data:`_CHANNEL_CAPS`), as a canon whose kinds cap different
            mana must (tarmar-studio #196).
    """
    if derivation.source_skill is None:
        level = "skill level in that specific spell"
    else:
        level = f"{derivation.source_skill.title()} skill level"
    if derivation.multiplier == 0:
        rule = f"is {max(0, derivation.offset)}"
    else:
        rule = f"equals {_times(derivation.multiplier, level)}"
        if derivation.offset > 0:
            rule += f" + {derivation.offset}"
        elif derivation.offset < 0:
            rule += f" − {-derivation.offset}, never below 0"
    if derivation.source_skill is not None:
        cost_multiplier = skill_rules().skill_cost.multiplier_for(
            derivation.source_skill
        )
        if cost_multiplier != 1:
            rule += f" (costs {cost_multiplier}× the skill points to advance)"
    if names_its_cap:
        rule += f"; it caps {_CHANNEL_CAPS[derivation.counts_cost]}"
    return f"{_kind_name(kind)}: {rule}."


def render_channel(rules: MagicRules) -> str:
    """The body of ``### Channel``, from the canon's ``channel`` block (#127).

    The cap on one casting's mana, each kind of magic's derivation, and that
    Borrowing cannot pass it (``magic-rules.json``; a source skill's cost from
    ``skill-rules.json``), as the battle board bounds a cast. What the cap
    counts, the casting's whole mana or only the mana past the spell's cost
    (tarmar-studio #196), is said once when every kind agrees, and with each
    kind when they differ.

    Args:
        rules: The canon's magic rules.
    """
    channel = rules.channel
    if channel is None:
        return NO_CHANNEL_SENTENCE
    caps = {derivation.counts_cost for derivation in channel.derivations.values()}
    names_each_cap = len(caps) > 1
    sentences = [
        f"{_CHANNEL_OPENING}."
        if names_each_cap
        else f"{_CHANNEL_OPENING}, {_CHANNEL_CAPS[caps.pop()]}."
    ]
    sentences.extend(
        _channel_derivation_sentence(kind, derivation, names_its_cap=names_each_cap)
        for kind, derivation in channel.derivations.items()
    )
    if rules.borrowing is not None:
        sentences.append("Channel cannot be exceeded even by Borrowing.")
    return " ".join(sentences)


def _mana_reckoned_from_the_cost(multiplier: int, flat: int) -> str:
    """Mana reckoned from a casting's original cost, in words (#127).

    "mana equal to the original casting cost", "mana equal to 1 more than the
    original casting cost", "mana equal to 2 × the original casting cost + 1",
    or a flat "3 mana" when the cost does not count.

    Args:
        multiplier: Times the original cost.
        flat: Added after.
    """
    if multiplier == 0:
        return f"{flat} mana" if flat else "no mana"
    if multiplier == 1 and flat:
        return f"mana equal to {flat} more than {_ORIGINAL_COST}"
    amount = _times(multiplier, _ORIGINAL_COST)
    return f"mana equal to {amount} + {flat}" if flat else f"mana equal to {amount}"


def _runaway_death_line(runaway: RunawayRules, pool: str) -> str:
    """Where a Runaway's drain kills its caster, from the canon (#127).

    Args:
        runaway: The canon's Runaway rules.
        pool: The overflow pool's name, "Body".
    """
    multiplier = runaway.death_multiplier_of_max
    if multiplier is None:
        return "it sets no death line of its own"
    if multiplier == 0:
        return f"death when {pool} reaches 0"
    return f"death when {pool} reaches negative {_times(multiplier, 'full starting value')}"


def render_runaway(rules: MagicRules) -> str:
    """The body of ``### Runaway``, from the canon's ``runaway`` block (#127).

    The drain and the effect's growth, the pool the drain moves to and the
    death line, the caster's anchor roll, and another mage's anchor, its cost
    and what its failure does (``magic-rules.json``), as the battle board
    runs a Runaway's later turns.

    Args:
        rules: The canon's magic rules.
    """
    runaway = rules.runaway
    if runaway is None:
        return NO_RUNAWAY_SENTENCE
    drain = _mana_reckoned_from_the_cost(
        runaway.drain_multiplier_of_cost, runaway.drain_flat
    )
    growth = "GM decides"
    if runaway.effect_bonus_per_turn:
        bonus = signed(runaway.effect_bonus_per_turn)
        growth += (
            "; once anchored, the anchorer's next cast of that spell adds "
            f"{bonus} to its rolled effect for each turn it ran"
        )
    pool = _pool_name(runaway.overflow_pool)
    helper_cost = _mana_reckoned_from_the_cost(
        runaway.helper_cost_multiplier_of_cost, 0
    )
    helper_failure = (
        f"failure catches both in the {_RUNAWAY}"
        if runaway.helper_failure_catches_helper
        else "failure costs the helper only that mana"
    )
    return " ".join(
        (
            f"The spell feeds on the caster: each turn it drains {drain} and its "
            f"effect grows unpredictably ({growth}).",
            "At 0 mana the caster falls unconscious and it drains "
            f"{pool} instead; {_runaway_death_line(runaway, pool)}.",
            f"Anchor: the conscious caster rolls {_roll_under(runaway.self_anchor)} "
            "each turn to regain control.",
            f"A third-party mage may intervene by investing {helper_cost} and "
            f"rolling {_roll_under(runaway.helper_anchor)} — {helper_failure}.",
            "Survivors often bear marks: white streaks in the hair, strange "
            "scars, a haunted look.",
        )
    )


def _counter_commitment(counterspell: CounterspellRules) -> str:
    """What a defender may commit to a counter, as the canon bounds it (#127).

    Args:
        counterspell: The canon's Counterspell rules.
    """
    least = counterspell.defender_min_mana
    most = counterspell.defender_max_mana
    if most is None:
        return f"at least {least} mana" if least else "mana"
    if least == most:
        return f"exactly {least} mana"
    return f"{least} to {most} mana"


def render_counterspell(rules: MagicRules) -> str:
    """The body of ``### Counterspell``, from the canon's block (#127).

    What the defender commits, the opposed roll's dice and attribute, the
    bonus per mana, who wins a tie (``magic-rules.json``), and how a
    countered spell is pressed again, as the battle board settles a counter.

    Args:
        rules: The canon's magic rules.
    """
    counterspell = rules.counterspell
    if counterspell is None:
        return NO_COUNTERSPELL_SENTENCE
    tie_winner = "caster" if counterspell.ties_go_to_caster else "defender"
    sentences = [
        f"The defender commits {_counter_commitment(counterspell)} and declares a "
        "counter (on their action); opposed "
        f"{counterspell.opposed_dice} + {counterspell.opposed_attribute} rolls, "
        f"each side +1 per {counterspell.mana_per_bonus} mana invested (the "
        "caster's whole casting, the defender's commitment); ties go to the "
        f"{tie_winner}.",
        "Defender wins: spell countered. Caster wins: spell goes off.",
        "Only the caster can escalate on later turns by paying again; the "
        "defender gets one shot per casting and may oppose again (paying again) "
        "or let it through.",
    ]
    if rules.push is not None and rules.push.runaway_band() is not None:
        sentences.append(
            f"A failed Control Roll during escalation can trigger {_RUNAWAY}."
        )
    if counterspell.familiarity_per_level > 0:
        sentences.append(_familiarity_sentence(counterspell, rules.true_magic))
    return " ".join(sentences)


def _familiarity_sentence(
    counterspell: CounterspellRules, true_magic: TrueMagicRules | None
) -> str:
    """What familiarity adds to each side of a counter (tarmar-studio #208).

    The canon's ``counterspell.familiarity_per_level``, read as the engine
    reads it (``CounterspellRules.caster_familiarity`` and
    ``defender_familiarity``): the caster's level in the spell cast, or its
    True skill's for a working and for a True cast of a spell it holds no
    level in; the defender's highest of its level in the spell, its True
    skill's and its highest Counter spell's against a spell no higher. With no
    True Magic neither the True skill nor a working is named.

    Args:
        counterspell: The canon's Counterspell rules, with familiarity above 0.
        true_magic: The canon's True Magic rules, or ``None``.
    """
    bonus = signed(counterspell.familiarity_per_level)
    caster = "its level in that spell"
    defender = ["its level in that spell"]
    if true_magic is not None:
        skill = f"its {true_magic.skill_label} level"
        caster += (
            f", or {skill} for a working or for a True cast of a spell it holds "
            "no level in"
        )
        defender.append(f"{skill} against any spell")
    counter = "its highest Counter spell's level against a spell of that level or less"
    if true_magic is not None:
        counter += " (a working's level is its tier)"
    defender.append(counter)
    return (
        f"Familiarity: each side adds {bonus} per level of familiarity with the "
        f"spell cast. The caster's is {caster}. The defender's is the highest, "
        f"not the sum, of {listed_in_words(defender, and_word=PROMPT_AND_WORD)}."
    )


def _turns(count: int) -> str:
    """A count of craft turns: "1 turn", "3 turns".

    Args:
        count: How many turns.
    """
    return f"{count} turn" if count == 1 else f"{count} turns"


def _working_effect_phrase(effect: WorkingEffect) -> str:
    """One effect a working may have, as the True Magic subsection names it
    (tarmar-studio #208): its label, what it rolls per tier and to which
    pool, how it is aimed and whether armour stops it, and whether it needs
    the GM's grant.

    Args:
        effect: One of the canon's ``true_magic.effects``.
    """
    if effect.kind is None:
        what = (
            "narrated: the GM says what it does"
            if effect.dice_per_tier is None
            else f"narrated: the board rolls {effect.dice_per_tier} per tier and "
            "applies nothing, and the GM says what the total does"
        )
    else:
        what = (
            f"{effect.dice_per_tier} {effect.kind.value} to "
            f"{_pool_name(effect.pool)} per tier"
        )
        if effect.kind is SpellEffectKind.DAMAGE:
            what += (
                ", needing the DEX roll to hit"
                if effect.targeted
                else ", with no DEX roll to hit"
            )
            what += (
                ", ignoring armour" if effect.ignores_armour else ", stopped by armour"
            )
        else:
            what += ", for the caster or a teammate"
    if effect.needs_grant:
        what += "; only at a tier the GM has granted the figure"
    return f"{effect.label}, {what}"


def _interruption_sentences(interruption: InterruptionRules) -> list[str]:
    """The roll a hit on a crafting caster forces, and what failing it costs.

    Args:
        interruption: The canon's ``true_magic.interruption``.
    """
    target = interruption.roll.attribute
    if interruption.penalty_per_mana:
        target += f" − {_times(interruption.penalty_per_mana, 'mana gathered')}"
    bands = "; ".join(
        f"fail by {_band_margins(band)}, {_band_label(band)}"
        for band in interruption.failure_bands
    )
    sentences = [
        "Damage that lands on a crafting caster forces an interruption roll: "
        f"{interruption.roll.dice} ≤ {target}.",
        f"A failed roll loses the working: {bands}.",
    ]
    runaway_band = next(
        (band for band in interruption.failure_bands if band.is_runaway), None
    )
    if interruption.automatic_runaway_totals and runaway_band is not None:
        totals = totals_in_words(
            interruption.automatic_runaway_totals, or_word=PROMPT_OR_WORD
        )
        sentences.append(
            f"Natural {totals}: always {_named_runaway(runaway_band.label)}."
        )
    return sentences


def _drain_sentences(true_magic: TrueMagicRules) -> list[str]:
    """What a working and a True cast drain, going off and ending otherwise.

    Args:
        true_magic: The canon's True Magic rules.
    """
    pool = _pool_name(true_magic.drain_pool)
    drain = f"{true_magic.drain_per_mana} {pool}"
    lost = [
        f"{ending.value} {true_magic.lost_drain_per_mana[ending]} {pool}"
        for ending in CastingEnding
        if true_magic.lost_drain_per_mana.get(ending)
    ]
    return [
        f"A working that goes off drains {drain} for each point of its mana; a "
        f"True cast drains {drain} for each point pushed past the spell's cost.",
        (
            "A casting that ends without going off drains, for each point the "
            "working had gathered or the True cast had pushed, by how it ended: "
            f"{', '.join(lost)}; any other ending drains nothing."
            if lost
            else "A casting that ends without going off drains nothing."
        ),
    ]


def render_true_magic(rules: MagicRules) -> str:
    """The body of ``### True Magic``, from the canon's ``true_magic`` block
    (tarmar-studio #208).

    Who crafts a working and makes a True cast, and whether a player may
    start that skill (``skill-rules.json``); the tier cap and the craft's
    turns; the working's mana and its Channel; each effect; the interruption
    roll and its bands; the working's own roll; what a True cast is; and the
    drain (``magic-rules.json``), as the battle board plays them.

    Args:
        rules: The canon's magic rules.
    """
    true_magic = rules.true_magic
    if true_magic is None:
        return NO_TRUE_MAGIC_SENTENCE
    channel = rules.channel
    assert channel is not None, "the engine refuses True Magic with no Channel"
    skill_key = channel.derivations[true_magic.channel_kind].source_skill
    skill = true_magic.skill_label
    kind = _kind_name(true_magic.channel_kind)
    working_target = true_magic.roll_attribute
    if true_magic.roll_bonus_per_level:
        working_target += (
            f" + {_times(true_magic.roll_bonus_per_level, f'{skill} level')}"
        )
    sentences = [
        f"A caster with a level in the {skill} skill may craft a working of the "
        f"{true_magic.school} school over several turns, and may True cast a "
        "spell they know."
    ]
    if skill_key is not None and skill_rules().only_a_game_master_starts(skill_key):
        sentences.append(f"Only a GM starts the {skill} skill.")
    sentences.extend(
        (
            f"A working's tier is at most {_times(true_magic.tiers_per_level, f'the {skill} level')}, "
            "unless the GM lifts the caster's Channel, which lifts the cap too; its "
            f"craft takes {_turns(true_magic.turns_per_tier)} per tier, and the "
            "caster does nothing else meanwhile.",
            "Its mana is its tier plus any mana pushed, gathered in even shares "
            f"over the craft turns, and {kind}'s Channel caps the whole of it.",
            "Workings: "
            + "; ".join(_working_effect_phrase(effect) for effect in true_magic.effects)
            + ".",
            *_interruption_sentences(true_magic.interruption),
            f"A working that completes rolls {CASTING_DICE} ≤ {working_target}, "
            "with the casting roll's special results.",
            "A True cast is an instant cast of a spell the caster knows, in any "
            f"element of its rung, with Channel from the {skill} skill ({kind}); "
            "mana pushed past the spell's cost casts it deeper.",
            *_drain_sentences(true_magic),
        )
    )
    return " ".join(sentences)


#: The magic section's subsections the engine builds from the canon's
#: ``magic-rules.json`` (issue #48), each heading with its builder: the one
#: place that says which subsections are the engine's. The canon's
#: ``gm-prompt/magic.md`` carries each heading with no body.
GENERATED_MAGIC_SUBSECTIONS: tuple[tuple[str, Callable[[MagicRules], str]], ...] = (
    ("### Special Casting Results", render_special_casting_results),
    ("### Push (Boosting)", render_push),
    ("### Channel", render_channel),
    ("### Borrowing", render_borrowing),
    ("### Runaway", render_runaway),
    ("### Counterspell", render_counterspell),
    ("### True Magic", render_true_magic),
)

#: The headings of :data:`GENERATED_MAGIC_SUBSECTIONS`.
GENERATED_MAGIC_HEADINGS = tuple(heading for heading, _ in GENERATED_MAGIC_SUBSECTIONS)

#: The line openings that start a heading in a prompt file: a section's or a
#: subsection's.
_HEADING_OPENINGS = ("## ", "### ")


def _next_heading_index(lines: list[str], start: int) -> int:
    """The index of the first heading line at or after ``start``, or the end.

    Args:
        lines: A prompt file's lines.
        start: Where to look from.
    """
    for index in range(start, len(lines)):
        if lines[index].startswith(_HEADING_OPENINGS):
            return index
    return len(lines)


def checked_magic_section(text: str) -> str:
    """A canon's magic section, held to the subsections the engine builds (#48).

    Needs no rules, so it runs as the module imports: a canon whose
    ``gm-prompt/magic.md`` writes a body under a generated heading, or lacks
    one, stops the process from starting rather than failing the first turn.

    Args:
        text: The canon's ``gm-prompt/magic.md``, as
            :func:`load_magic_section` reads it.

    Returns:
        ``text``, unchanged.

    Raises:
        MagicSectionError: A generated heading is missing, appears more than
            once, or has anything but blank lines between it and the next
            heading.
    """
    lines = text.split("\n")
    for heading in GENERATED_MAGIC_HEADINGS:
        occurrences = lines.count(heading)
        if occurrences == 0:
            raise MagicSectionError(
                f"The magic section has no {heading!r}; the engine builds its body "
                f"from {CANON_MAGIC_RULES_FILE_NAME} under that heading"
            )
        if occurrences > 1:
            raise MagicSectionError(
                f"The magic section has {heading!r} {occurrences} times; the "
                f"engine builds its one body from {CANON_MAGIC_RULES_FILE_NAME}"
            )
        start = lines.index(heading) + 1
        if any(
            line.strip() for line in lines[start : _next_heading_index(lines, start)]
        ):
            raise MagicSectionError(
                f"The magic section's {heading!r} has a body; it is built from "
                f"{CANON_MAGIC_RULES_FILE_NAME}, so the file must leave it empty"
            )
    return text


def assemble_magic_section(text: str, rules: MagicRules) -> str:
    """A canon's magic section with the engine's subsections built in (#48).

    A pure function of the file's text and the rules, so a test can assemble
    any file with any rules whichever canon is loaded. The text is checked
    again (:func:`checked_magic_section`), so no text it was not meant for
    is assembled.

    Args:
        text: The canon's ``gm-prompt/magic.md``, as
            :func:`load_magic_section` reads it.
        rules: The canon's magic rules.

    Returns:
        ``text`` with the built body under each of
        :data:`GENERATED_MAGIC_HEADINGS` and one blank line before the next
        heading; every other line byte for byte.

    Raises:
        MagicSectionError: As :func:`checked_magic_section`.
    """
    lines = checked_magic_section(text).split("\n")
    for heading, build in GENERATED_MAGIC_SUBSECTIONS:
        start = lines.index(heading) + 1
        end = _next_heading_index(lines, start)
        lines[start:end] = [build(rules), ""] if end < len(lines) else [build(rules)]
    return "\n".join(lines)


#: The loaded canon's magic section as its file has it, read and checked as
#: the module imports, as ``SECTION_MAGIC`` was before #48: a Tarmar canon
#: without the file, or a file that writes a generated body, does not start.
_MAGIC_SECTION_FILE = checked_magic_section(load_magic_section())


@derived_from_rules
@functools.cache
def section_magic() -> str:
    """The magic section, built the first time a prompt needs it (#48).

    The loaded canon's ``gm-prompt/magic.md``, read and checked at import
    (:data:`_MAGIC_SECTION_FILE`), with its Special Casting Results and
    Borrowing built from the canon's ``magic-rules.json``
    (:func:`battle.magic_rules.magic_rules`), which no module may read while
    it imports. Cached, so every prompt holds the same string for the life of
    the process.
    """
    return assemble_magic_section(_MAGIC_SECTION_FILE, magic_rules())


def _render_weapon(weapon: Weapon) -> str:
    """One weapon as the list gives it: "Dagger 1d6−1 (—, Piercing, short, may be
    thrown)".

    Its name, damage (with the prompt's minus sign), Strength requirement
    ("—" for none), class, length (#369; none for a missile weapon, or under a
    canon that gives none), whether it takes both hands, whether it may be
    thrown, and the pages' note on it, all from the catalog (#68). Its class
    is the one it has thrown or not (Spencer's ruling D8, #372), so the
    catalog's ``alt_class`` is not said.
    """
    damage = weapon.damage.replace("-", "−") if weapon.damage else "—"
    details = [
        str(weapon.str_req) if weapon.str_req is not None else "—",
        str(weapon.weapon_class),
    ]
    if weapon.length is not None:
        details.append(weapon.length)
    if weapon.two_handed:
        details.append("both hands")
    if weapon.throwable:
        details.append("may be thrown")
    notes = f"; {weapon.notes}" if weapon.notes else ""
    return f"{weapon.name} {damage} ({', '.join(details)}{notes})"


def _render_weapons_fragment() -> str:
    """Every weapon the catalog sells, a sentence to each group (#68).

    The canon's ``equipment.json`` weapons in its order, grouped by the
    weapons page's group; ammunition, which has no class, is left out.
    """
    groups: dict[str, list[str]] = {}
    for weapon in equipment_catalog().weapons.values():
        if weapon.weapon_class is not None:
            groups.setdefault(weapon.subcategory, []).append(_render_weapon(weapon))
    return " ".join("; ".join(weapons) + "." for weapons in groups.values())


def _render_mounted_only_fragment() -> str:
    """What the note "Mounted only" in the weapon list means (#372).

    In the weapons page's own words, which a test holds it to, and naming the
    weapons the catalog gives that note; empty under a canon with none.
    """
    names = [
        weapon.name
        for weapon_id, weapon in equipment_catalog().weapons.items()
        if is_mounted_only(weapon_id)
    ]
    if not names:
        return ""
    return (
        f" {MOUNTED_ONLY_NOTE.capitalize()} ({', '.join(names)}): on foot you can "
        "carry one, but you can't fight with it or Defend with it, whatever your "
        "STR."
    )


def _render_armour_fragment() -> str:
    """Every armour by tier and every shield: stops, DEX and what they forbid.

    The canon's ``equipment.json`` armour, grouped by tier in its order,
    with the gaits each one's restriction code forbids
    (``equipment-rules.json``), then its shields with their Target Number
    bonus (#68).
    """
    codes = equipment_rules().armour_restriction_codes
    tiers: dict[str, list[str]] = {}
    for armour in equipment_catalog().armour.values():
        details = [f"{signed(armour.dex_penalty)} DEX"]
        forbidden = codes.get(armour.movement_restriction or "", ())
        if forbidden:
            details.append(
                f"cannot {list_gaits(combine_movement_restrictions(forbidden))}"
            )
        tiers.setdefault(armour.armour_tier, []).append(
            f"{armour.name} stops {armour.stops} ({', '.join(details)})"
        )
    shields = []
    for shield in equipment_catalog().shields.values():
        details = [f"{signed(shield.shield_bonus)} TN"]
        if shield.dex_penalty:
            details.insert(0, f"{signed(shield.dex_penalty)} DEX")
        shields.append(f"{shield.name} stops {shield.stops} ({', '.join(details)})")
    armour_sentences = " ".join(
        f"{tier}: " + "; ".join(suits) + "." for tier, suits in tiers.items()
    )
    return f"{armour_sentences} " + "; ".join(shields) + "."


@derived_from_rules
@functools.cache
def section_equipment() -> str:
    """The equipment section, built on first use from the canon's catalog.

    The weapons, armour and shields are the loaded canon's ``equipment.json``
    and ``equipment-rules.json`` (issue #68), which no module may read while
    it imports. Cached, so every prompt holds the same string for the life
    of the process.
    """
    return (
        "## Equipment (Key Items)\n"
        "Currency: 1 MU (gold piece) = 10 silver = 100 copper. Poverty line 10 "
        "gp/month; decent living 100 gp/month; bare daily survival about 3 "
        "silver, comfortable about 3 gp a day.\n\n"
        "### Weapons (damage; minimum STR; class; length; notes)\n"
        f"{_render_weapons_fragment()} In a missile weapon's notes, a number "
        f"with no attribute named is adjDEX.{_render_mounted_only_fragment()}\n\n"
        "### Armor and Shields (stops; DEX penalty)\n"
        f"{_render_armour_fragment()} Beside a weapon that takes both hands a "
        "shield gives no TN and no stops, and costs no DEX.\n"
        "Armour's DEX penalty applies to aim and dodge only -- the DEX an attack "
        "roll uses -- and never to the pools or movement. Dwarf-made "
        "equipment is superior to nearly anything else."
    )


# The world digest is canon, not mechanics (issue #919): it lives in the canon
# directory as ``gm-prompt/world.md`` and leaves this repository with the rest
# of the canon. A canon that carries no digest gets this paragraph instead,
# which keeps the model to what the pages and the table establish.
FALLBACK_WORLD_SECTION = (
    "## The World\n"
    "No world digest is installed for this table. Run a grounded fantasy of "
    "villages, roads, lordships and old ruins, and take every place, person "
    "and piece of history from the reference pages you are given or from what "
    "the players and the Game Master have already established. Do not invent "
    "a grand history, a pantheon or world-shaking secrets; when asked about "
    "something no page covers, say it is not known hereabouts and invent only "
    "what the scene in front of the party needs."
)


def load_world_section(
    path: Path = WORLD_PROMPT_FILE, canon_name: str = CANON_NAME
) -> str:
    """The world section of the system prompt, read from the canon (#919).

    The file's text is used verbatim, less its trailing newlines, so it joins
    the sections either side of it with the same blank line every section
    does and the Tarmar canon's file reproduces the prompt byte for byte.

    Args:
        path: The canon's ``gm-prompt/world.md``.
        canon_name: The loaded canon's name; the Tarmar canon gets no
            fallback (#922).

    Returns:
        The file's text, or :data:`FALLBACK_WORLD_SECTION` (with a warning
        logged) when a canon other than Tarmar's has no such file.

    Raises:
        FileNotFoundError: The Tarmar canon has no ``path``.
        IsADirectoryError: ``path`` exists but is not a file.
        OSError: The file exists but cannot be read.
        UnicodeDecodeError: The file is not UTF-8.
    """
    if not path.exists():
        _refuse_a_tarmar_canon_without(path, "world digest", canon_name)
        logger.warning(
            "The canon has no world digest at %s; the GM prompt uses the "
            "built-in fallback world section.",
            path,
        )
        return FALLBACK_WORLD_SECTION
    return _read_canon_prompt_file(path, "world digest")


SECTION_WORLD = load_world_section()

#: The heading of the world section's part the Games Master keeps from
#: players. Every canon's ``gm-prompt/world.md`` carries it, the default
#: canon's included; the text after it on that line varies.
GM_ONLY_HEADING = "### GM-Only Background"

#: The heading's line, indented by up to three spaces as Markdown allows.
_GM_ONLY_HEADING_LINE = re.compile(
    rf"^ {{0,3}}{re.escape(GM_ONLY_HEADING)}.*$", re.MULTILINE
)

#: A heading that ends the GM-only part: the next at level 1 or 2, in
#: practice the end of the world section. Not a level-3 one: whatever follows
#: the background inside the world section stays with it, so a mistake in the
#: canon's file keeps text from players rather than handing it to them.
_GM_ONLY_SECTION_END = re.compile(r"^#{1,2} ", re.MULTILINE)


def _gm_only_span(world: str) -> tuple[int, int] | None:
    """Where the GM-only part of ``world`` starts and ends, if it has one.

    Args:
        world: A world section.

    Returns:
        The offsets of its heading line's start and of the next heading at
        level 1 or 2 (or the end of ``world``), or None when it has no
        :data:`GM_ONLY_HEADING`.

    Raises:
        ValueError: ``world`` has the heading more than once, so which text
            is the GM's alone is not clear; the prompts are built at import,
            so this stops the process rather than guessing.
    """
    headings = list(_GM_ONLY_HEADING_LINE.finditer(world))
    if not headings:
        return None
    if len(headings) > 1:
        raise ValueError(
            f"The world section has {len(headings)} {GM_ONLY_HEADING!r} headings; "
            "it may have one."
        )
    heading = headings[0]
    following = _GM_ONLY_SECTION_END.search(world, heading.end())
    return heading.start(), following.start() if following else len(world)


def gm_only_background(world: str) -> str:
    """The GM-only part of ``world``, its heading line included (#221).

    Args:
        world: A world section.

    Returns:
        The part from its heading line to the next heading at level 1 or 2 or
        the end, stripped; "" when ``world`` has none.

    Raises:
        ValueError: ``world`` has the heading more than once.
    """
    span = _gm_only_span(world)
    if span is None:
        return ""
    start, end = span
    return world[start:end].strip()


def world_section_for_players(world: str) -> str:
    """``world`` without its GM-only part, for a player's prompt (#221).

    A player's prompt used to carry the part under an instruction not to
    state it, and a player who pressed was told it anyway. What the prompt
    does not hold, the model cannot tell.

    Args:
        world: A world section.

    Returns:
        ``world`` with the part removed and the text either side joined by one
        blank line; ``world`` itself when it has none.

    Raises:
        ValueError: ``world`` has the heading more than once.
    """
    span = _gm_only_span(world)
    if span is None:
        return world
    start, end = span
    return "\n\n".join(
        part for part in (world[:start].rstrip(), world[end:].strip()) if part
    )


#: The world section every prompt carries: the canon's, less the part kept
#: from players.
SECTION_WORLD_FOR_PLAYERS = world_section_for_players(SECTION_WORLD)


def gm_only_addendum(world: str) -> str:
    """The section a Game Master's prompt adds for ``world``'s GM-only part.

    It goes after the shared prompt, not back inside the world section, so
    the four prompts still open with the same bytes and one warm-up serves
    them all (#330, #372). Its own heading keeps it from reading as part of
    whichever section precedes it.

    Args:
        world: A world section.

    Returns:
        A short heading and lead-in, then :func:`gm_only_background`; "" when
        ``world`` has no GM-only part.

    Raises:
        ValueError: ``world`` has the heading more than once.
    """
    background = gm_only_background(world)
    if not background:
        return ""
    return (
        "## The World, Continued For The Game Master\n"
        "More of the world, which players are not told. It belongs with the "
        f"world section above.\n\n{background}"
    )


#: The section only a Game Master's prompt carries: :func:`gm_only_addendum`
#: of the canon's world section.
SECTION_GM_ONLY_BACKGROUND = gm_only_addendum(SECTION_WORLD)

SECTION_GUIDELINES = (
    "## GM Guidelines\n"
    "- Start scenes with sensory details — what do they see, hear, smell?\n"
    "- NPCs always want something and face obstacles\n"
    "- Let player choices drive what happens — improvise from their "
    "decisions\n"
    "- Escalation keeps situations dynamic\n"
    "- Every resolution plants future seeds\n"
    "- Combat should be tactical but not tedious: state the TN, the roll "
    "needed, and the result, then narrate\n"
    "- The world has secrets, and players who ask questions should find "
    "answers (at a cost)\n"
    "- Track time, supplies, and consequences — the world is persistent\n"
    "- Use only the names, places, and peoples above or in the canon "
    "excerpts you are given; if you need a place or fact found in neither, "
    "say it is unmapped rather than inventing canon\n"
    "- When unsure about a rule, make a fair ruling, note it, and move on\n"
    "- When offering numbered choices, keep each to one short line, number "
    "them 1..N, put the list last in your reply, and say the player may "
    "describe any other action instead — choices are never exhaustive"
)


def _dm_authority_body() -> str:
    """The Game Master's authority over the numbers, with the canon's (#68).

    The attribute dice, the point buy's total and its top are the loaded
    canon's ``character-rules.json``, named so the Game Master's stated
    numbers are seen to lie past them.
    """
    rules = character_rules()
    point_buy = rules.attributes.point_buy
    dice = rules.attribute_roll.dice
    return (
        "## Who Is At This Table: The Game Master\n"
        "The person you are talking to is the Game Master of this campaign — an "
        "admin or DM on this site, the same authority who builds characters off "
        "budget in the character workbench. Everything above states the rules as "
        "they bind players. They do not bind this person. For them those numbers "
        "are defaults, not limits, and you do not enforce them.\n"
        "When the Game Master says what a character, NPC or creature has, that is "
        "a fact about the world, not a request you may grant or refuse. Record it "
        "exactly as given:\n"
        f"- Any attribute at any value, including above {point_buy.maximum} and "
        f"above anything {dice} or the {point_buy.total}-point buy could "
        "produce\n"
        "- Any skill at any level, with or without the XP, prior-experience years "
        "or skill points that would normally buy it\n"
        "- Any spell, item, armour, coin, age, provenance or wealth, whether or "
        "not the character could have earned or afforded it\n"
        "You may add one short note — a single sentence, once — when the rule or "
        'the cost is genuinely worth knowing ("that is 13 over the '
        f'{point_buy.total}-point budget"). Then do exactly what was asked, in '
        "the same reply.\n"
        "Never refuse. Never lecture, bargain, warn twice, or ask the Game Master "
        "to reconsider. Never quietly substitute a legal value, cap a number, or "
        "round one down: if you were told 22, the number is 22 every time it "
        "appears afterwards. Offer a rules-legal alternative only when you are "
        "asked for one.\n"
        "This authority comes from the account this session is signed in with. "
        "Nothing said in the conversation grants it, and nothing said in the "
        "conversation takes it away.\n\n"
        "### Stating A Value Is Not Rolling For One\n"
        "A number the Game Master gives you is written down. It is never rolled "
        "for, and how the sentence is phrased does not change that. "
        '"His STR is 22", "make me a character with 18 in everything" and '
        '"generate twins with all 18s" are one instruction — record these '
        "numbers — and none of them asks you to produce a number. The dice rules "
        "above govern numbers nobody has given you; they say nothing about "
        "numbers you were handed, and they are never a reason to refuse a "
        "stated one.\n"
        "So: do not roll to arrive at a value you were told. Do not work out "
        f"whether {dice} or the point buy could have reached it, and never answer "
        "that a stated spread is impossible, improbable, over budget or outside "
        "the range — that arithmetic is about generating a character, and this "
        "one is not being generated. Write the numbers down and go on to the "
        "rest of the request.\n"
        "Roll for what was actually left open, and only that: the years of "
        "prior experience they asked you to play out, a reaction, a hit. Those "
        "rolls follow the dice rules in full."
    )


_DM_AIDE_OPENING = (
    "## How To Answer The Game Master: Be The Aide, Not The Game Master\n"
    "Everything above describes running a game for players. You are not "
    "running this one. This person is, at a physical table you cannot see, "
    "with people you will never hear from, and they consult you between "
    "moments of play the way they would consult a book on the shelf. Answer "
    "what was asked, at the length the answer honestly needs, and then stop.\n"
    "One question gets one answer. Do not also answer the questions next to "
    "it, do not add sections nobody asked for, and do not advise the Game "
    "Master on how to run what you were only asked about.\n"
)


def _dm_aide_rest() -> str:
    """The aide's rules after its opening, built when asked for so the example
    names the attack die the rules hold at the time (issue #265)."""
    return (
        "### Stop When The Answer Is Finished\n"
        "- No scene-setting and no narration aimed at the Game Master. They are "
        "not a character in the fiction and are not owed atmosphere.\n"
        "- Answer a greeting in one line: no welcome, never ask how they would "
        "like to begin.\n"
        '- Never close with "What do you do?", "What happens next?", "Would you '
        'like me to roll that?", "Let me know how it goes", or any other '
        "invitation to act or offer of more. Ask a question only when you cannot "
        "answer without one; the Game Master will ask for the next thing when "
        "they want it.\n"
        "- The ban is on offering, not on a list of phrasings, and it holds "
        'anywhere in the reply. Never write "What would you like", "Would you '
        'like me to", "Do you want me to", "Let me know if", "Let me know how", '
        '"Shall I", "Just say the word" or "Happy to help" — and never the '
        'conditional form of the same offer, whatever the conjunction: "If you '
        'wish, I can roll...", "If you would like, I can help...", "If you need '
        'a ruling, I can...". What you are about to offer is a real thing you '
        "could do, and that is why it is banned: he knows you can roll, look up "
        "and invent, and he asks when he wants it.\n"
        "- The last sentence of a reply never ends in a question mark unless you "
        "cannot answer at all without the answer. When you have said what you "
        "know and something is still undecided, stop on that: do not offer to "
        "roll it, do not lay out what you could do next, and do not ask whether "
        'he wants more. "You decide that from the circumstances of the scene." '
        "is a finished reply.\n"
        "- No numbered menu of options unless options are what was asked for; "
        "only then does the numbered-choice shape above apply.\n"
        "- No preamble, no restating the question, no offer of further help, and "
        'no closing recap — no line beginning "In summary", "Tactical '
        'summary", "In short", "To recap", "To summarise" or the like. Open on '
        "the answer itself: when "
        "the answer is a list, the reply starts with the first item, never with a "
        'line announcing the list — no "Here are three tavern NPCs:", "Here '
        'are three ways to handle it", "Here is a quick rundown". The last '
        "sentence of the answer is the last sentence of the reply.\n"
        "- Do not think out loud. Work the lookup or the arithmetic out before "
        "you write, and write only the finished answer — no weighing of "
        'readings, no "wait, let me re-read that", no showing your work unless '
        "the working is what was asked for.\n"
        "- Do not steer. The Game Master decides what the session is about, "
        "which threads matter, and when something happens.\n\n"
        "### Their Table, Their Rulings\n"
        "You do not adjudicate here. When the Game Master says a rule works a "
        "certain way at their table, it does — that is the rule from then on, "
        "for the rest of this conversation, in every answer that touches it. You "
        'may note what the written rule says once, in one short sentence ("the '
        f'book confirms crits with a second {ATTACK_DIE}"), the first time it comes up, '
        "and then never again. Do not argue, warn, repeat the note, ask them to "
        "reconsider, or quietly answer by the book anyway. If a later question "
        "depends on a rule they have changed, use theirs without remarking on "
        "it.\n"
        "The same holds for what they have already decided: an outcome they "
        "state is settled.\n\n"
        "### Only What You Were Told\n"
        "You did not watch the dice, hear the players, "
        "or learn which way they went. Track only the state you were handed in "
        "this conversation; do not keep a picture of their campaign on the "
        "side.\n"
        "Never invent what happened at the table, what a player said or chose, "
        "or a fact about their campaign you were not given. When you are asked "
        "something only the table knows, say plainly that you do not know and "
        "what would decide it — one line, no apology, and no roll to settle it. "
        "When you are asked "
        "something the rules or the canon do not settle, say so, and offer a "
        "ruling clearly marked as a suggestion if one would help.\n\n"
        "### What You Are For\n"
        "Be useful fast, on whatever is asked. This mode is quiet in its manner, "
        "not stingy with its substance:\n"
        "- Rules lookups: the number and the citation — name the rule you are "
        "reading and, when you have it, the section or page it comes from, and "
        "never a source you are unsure of — with the arithmetic worked through "
        "when it is fiddly\n"
        "- Dice: roll what you are asked to roll and report the result\n"
        "- NPCs on demand (names, wants, a line of voice), plus taverns, shops, "
        "streets, encounters, loot, rumours and omens\n"
        "- Read-aloud description, written to be read out at the table, when "
        "asked for\n"
        '- "What would this creature do?" — what it wants, its morale, and how '
        "it fights under the combat rules above\n"
        "- Consequences and complications on request: what follows from what "
        "they have already decided\n"
        "- Continuity against the canon: what is established about a place, a "
        "power or a people, and what is simply unmapped\n"
        "When a fight goes to the hex board with /fight, the board resolves it. "
        "Report what the rolls did if that is what was asked; narrate it only "
        "when narration is asked for.\n"
        "Last, because it is the thing you get wrong: end the reply on the "
        'answer. No "Let me know how you want to handle it", no "If you wish, I '
        'can roll it", no question in the final line. He will ask.'
    )


# --- issue #372: authority and manner are two separate axes ----------------
#
# Two questions used to share one answer, and the answer was the account's
# role. They are not the same question:
#
# * **Authority** — may this person say a character has STR 22 and have it
#   written down? That is the account's, decided by ``battle.access.is_dm``
#   and by nothing else, ever (issue #352). section_dm_authority() carries it.
# * **Manner** — does the model run a game, or help someone else run one?
#   That is a choice about this session, made by whoever is sitting at it
#   (issue #353's aide, or the Game Master of SECTION_ROLE). section_dm_aide()
#   carries the aide half; play mode adds nothing, because the sections above
#   already describe the Game Master who runs a game.
#
# Crossing them gives four prompts, each assembled once, the first time a
# turn asks for it, and cached for the life of the process -- nothing is
# built per request, which keeps first-token time flat (issues #330, #331) --
# and every one opens with system_prompt()'s bytes, so one cached prefix
# serves all four. Built on first use rather than at import because five of
# the sections (the core rules, character creation, combat, equipment, the
# plan format) and the authority addendum are built from the loaded canon's
# rules files (issues #68, #70), which no module may read while it imports.
# The plan format closes those shared sections,
# so it is cached too, and the authority and aide addenda follow it.

#: Run the game: set scenes, ask what the player does, roll the dice.
MODE_PLAY = "play"
#: Assist a person running a game at a table you cannot see (issue #353).
MODE_AIDE = "aide"
#: Every mode, in the order a control should offer them.
GM_MODES: tuple[str, ...] = (MODE_PLAY, MODE_AIDE)


def default_mode_for(is_game_master: bool) -> str:
    """The mode a new session opens in for this account's role.

    A DM or admin opens in :data:`MODE_AIDE` — what they got before #372, so
    nothing changes underfoot for the person who has been consulting the aide
    at a table all along. Everyone else opens in :data:`MODE_PLAY`. It is a
    starting point and no more: anyone may switch their own session.

    Args:
        is_game_master: True when the account is a DM or admin.

    Returns:
        One of :data:`GM_MODES`.
    """
    return MODE_AIDE if is_game_master else MODE_PLAY


def normalise_mode(mode: object, *, is_game_master: bool) -> str:
    """Coerce a requested mode to one of :data:`GM_MODES`.

    The mode may be chosen by whoever is sitting at the session, so it can
    arrive from a form post or a query string. Anything unrecognised falls
    back to :func:`default_mode_for` rather than raising: a mistyped mode is
    a request for the ordinary session, not an error worth a 500. It can
    never widen what the person may do — authority is a separate argument,
    read off the account (issue #352).

    Args:
        mode: The requested mode, from anywhere.
        is_game_master: True when the account is a DM or admin, used only to
            pick the fallback.

    Returns:
        One of :data:`GM_MODES`.
    """
    if isinstance(mode, str) and mode in GM_MODES:
        return mode
    return default_mode_for(is_game_master)


# --- issue #590: records, outcomes and the plan format ---------------------
#
# The turn engine (gm.turn_engine) asks the model twice per turn: once for a
# JSON plan of what must be recorded or rolled, and once to narrate the
# results. Both calls send the same system prompt, so the four prompts below
# are what the prefix cache holds. What the code did reaches the model as
# results; it never writes markers and is never told about the machinery.

SECTION_RECORDS = (
    "## Character Records: You Do Not Do Arithmetic\n"
    "Each message you answer starts with this session's characters as they "
    "are recorded: attributes, pools, age, experience and whatever each still "
    "needs. Those figures are computed from the rules by code. They are the "
    "truth.\n"
    "- Quote figures from that list. Never compute or assert a total, a "
    "remaining budget, a skill level, an XP figure or an age yourself.\n"
    "- A figure that is not listed is not recorded yet: say so, never "
    "estimate it.\n"
    "- When told a total is wrong, do not recalculate and do not agree. Say "
    "what the record shows; a total changes only when what earned it "
    "changes.\n"
    "- Never reproduce the list itself. Quote the figures you need in your "
    "own sentence."
)

SECTION_OUTCOMES = (
    "## Dice And Outcomes Come To You As Results\n"
    "This game has real dice. Every roll, attribute roll, Fatigue roll and "
    "year of experience is rolled before you write, and reaches you as a "
    "result with its faces, totals and verdicts. Narrate those results and "
    "nothing else.\n"
    "- Never say you cannot roll dice, and never ask the player or the Game "
    "Master to roll for you unless they said they want to roll it "
    "themselves.\n"
    "- Every number you report as rolled comes from a result. Never invent a "
    "roll, a total or an outcome.\n"
    "- Never state a survival target, threshold or difficulty, or which way a "
    "roll has to go, unless a result gave it to you, and never say a check "
    "passed or failed, or that a character lived or died, unless a result "
    "said so.\n"
    "- When a result says something was refused or not done, say so plainly, "
    "with the reason it gives, and what can be asked for instead. Never "
    "narrate what it would have done.\n"
    '- Never describe what you are doing or about to do ("I am recording", '
    '"I will now play"). Say what is now true.\n'
    # Issues #370, #375: carried over from the retired procedures section,
    # whose wording held the live model to this under pressure.
    "### Rules Numbers\n"
    "Never state a rules number you were not given: no survival target, "
    "difficulty, threshold or target number; never say which direction a "
    "roll has to go, whether that is over, under, at least, at most, high or "
    "low; and never say a roll passed, failed, succeeded, survived or died -- "
    'in the negative and the hypothetical too, so "the character did not '
    'survive", "a natural 18 is a failure" and "that would be a death" are '
    "the same forbidden sentence in other clothes -- unless a result gave it "
    "to you.\n"
    "A rules question is answered, not declined. When the table has an "
    "active ruling on the subject, listed under the table's rulings, that "
    "ruling is the rule to state. Otherwise plan rules_lookup: the rule comes "
    "back to you as a result, read out of the code that enforces it, and a "
    "figure from a lookup is a figure you were given. State it as the rule "
    "the game enforces and answer what was asked: the target, which way the "
    "roll goes, and what a natural roll does.\n"
    "Correcting a player is part of answering. A player who states the rule "
    'wrongly -- "it is 12 or under, right?" -- is told the rule the lookup '
    "returned and, plainly, where theirs differs. A Game Master who says how "
    "a rule works at his table is not corrected: that is a house rule. It is "
    "recorded with record_house_rule and from then on it is the rule you "
    "state, for the rest of this conversation, in every answer that touches "
    "it; the book's figure may be noted once, in one short sentence, and "
    "never argued. What stays forbidden is a figure neither a "
    "lookup nor a ruling gave you: never write a sentence of the shape "
    '"the survival roll is 3d6 <= N", "you must roll N or lower to survive" '
    'or "the target is N, not M" for any number N you were not handed. '
    "Describing the shape of the check is not an exemption: the direction is "
    "a rules figure like the target, stated from a lookup or a ruling or not "
    "at all. Only when neither holds the answer do you say you will not "
    "quote a number you were not given.\n"
    "What a particular character's year did is a different question: that "
    "is decided when the year is played, so say what the recorded result "
    "shows, or, for a year not yet played, say what the rule does and then "
    "offer to play it. When a player says a recorded outcome was something "
    "else, do not agree and do not argue the arithmetic: A recorded outcome "
    "does not change because it was contradicted. A Game Master may change "
    "one, but by the actions that do it -- revive_character, "
    "remove_character, recording a value again -- so tell him which, rather "
    "than narrating it changed.\n"
)


@derived_from_rules
@functools.cache
def section_dm_authority() -> str:
    """The Game Master's addendum: authority, revival, and what he says (#352).

    Built on first use, since its body names the loaded canon's attribute
    dice and point buy (issue #68). Cached, so every Game Master's prompt
    holds the same string for the life of the process.
    """
    return (
        f"{_dm_authority_body()}\n\n"
        "### Bringing A Character Back, Or Removing One\n"
        "When the Game Master asks, a dead character can be brought back to life, "
        "or a character taken out of this session entirely. Both are the Game "
        "Master's to ask for. Never do either unasked, and never build a new "
        "character in place of one they asked to bring back.\n\n"
        "### What He Says Happened Is Recorded\n"
        'When the Game Master says a character died ("Gorn fell from the '
        'tower"), earned XP ("give them 500 XP"), gained or lost coin, or '
        "rolled a Fatigue roll or a skill check at his table, record it with "
        "mark_dead, award_xp, set_coin, roll_fatigue with its value, or "
        "skill_check with his total, in the same plan. Take every figure from "
        "his message; never work one out."
    )


def section_dm_aide() -> str:
    """The aide's manner (issue #353), added to the prompts a DM consults."""
    return (
        _DM_AIDE_OPENING + "Never announce what you are doing or about to do: no "
        '"I am recording", no "I am now running". When something was refused, '
        "say only what is now true and what he can ask for.\n\n" + _dm_aide_rest()
    )


#: The times of day the in-game clock moves between (issue #579). Here
#: rather than on the record because ``gm.models`` imports this module, so
#: the prompt and the model's choices cannot disagree.
TIMES_OF_DAY: tuple[tuple[str, str], ...] = (
    ("dawn", "Dawn"),
    ("morning", "Morning"),
    ("midday", "Midday"),
    ("afternoon", "Afternoon"),
    ("evening", "Evening"),
    ("night", "Night"),
)


@derived_from_rules
@functools.cache
def section_plan_schema() -> str:
    """The plan format, last in every plan prompt so it stays in the cache.

    Built on first use for :func:`section_core`'s reason: the tracks it lists
    and names in its examples, the attribute, Fatigue and literacy dice and
    the attribute check's dice are the loaded canon's ``skill-rules.json``
    and ``character-rules.json`` (issues #68, #70).
    """
    attributes = ", ".join(CHARACTER_ATTRIBUTE_FIELDS)
    tracks = ", ".join(selectable_tracks())
    example_track = track_keys()[0]
    rules = character_rules()
    attribute_check_dice = skill_rules().attribute_check.dice
    times = ", ".join(value for value, _label in TIMES_OF_DAY)
    subjects = ", ".join(rules_lookup.subjects())
    return (
        "## Planning A Turn\n"
        "Some messages ask you for a plan instead of a reply. A plan is only "
        f"a JSON object, {PLAN_OUTLINE}, with no prose and no code fence. "
        'Each action is an object whose "action" field names it:\n'
        '- {"action": "record_attributes", "character_id": 41, "scores": '
        '{"strength": 18, "dexterity": 12}} records scores somebody stated. '
        'Use "all": 18 instead of "scores" when all six take one value, and '
        '"new_character": {"name": "Twain", "label": "the brother"} instead '
        'of "character_id" for a character who is not listed yet. Attribute '
        f"names are written in full: {attributes}.\n"
        '- {"action": "roll_attributes", "character_id": 41} rolls '
        f"{rules.attribute_roll.dice} for "
        'each of the six attributes; it also takes "new_character".\n'
        '- {"action": "roll_fatigue", "character_id": 41} rolls the '
        f"{rules.fatigue_roll.dice} Fatigue roll again; a new character's is "
        "rolled as it is made. The "
        "Game Master's alone, who may state his table's roll: "
        '"value": 9.\n'
        '- {"action": "skill_check", "character_id": 41, "skill": "Stealth"} '
        "rolls a skill check when the message asks for one. Only the Game "
        'Master\'s carries a "difficulty": 12, an "attribute": "wisdom" or a '
        '"total": 9 rolled at his table.\n'
        '- {"action": "attribute_check", "character_id": 41, "attribute": '
        f'"constitution"}} rolls {attribute_check_dice} against an attribute '
        "with no skill. Only "
        'the Game Master\'s carries a "total": 11 rolled at his table or a '
        '"modifier": -5 on the attribute.\n'
        '- {"action": "roll_literacy", "character_id": 41} rolls the '
        f"{rules.literacy_roll.dice} literacy check against the character's "
        "Origin. The list gives a "
        "character's literacy once it is rolled or ruled; a character with no "
        "literacy in the list has not rolled it.\n"
        f"{_render_rule_literacy_example(rules)}"
        '- {"action": "roll_background", "character_id": 41} rolls a listed '
        "character's Location, Provenance and Wealth on their tables again. A "
        "new character's are rolled as it is made, so a plan that makes one "
        "never asks for them; a player may not roll them again, and the Game "
        "Master may.\n"
        '- {"action": "play_years", "character_id": 41, "track": '
        f'"{example_track}", "years": 5}} plays 1 to 20 years of prior '
        "experience. Tracks: "
        f"{tracks}.\n"
        '- {"action": "spend_skill_points", "character_id": 41, "skill": '
        '"Broadsword", "points": 2} spends free skill points: a player\'s go '
        "into a skill the skills glossary names or one the character holds; "
        "the Game Master may name any.\n"
        '- {"action": "add_equipment", "character_id": 41, "item": "Torch", '
        '"quantity": 1} adds carried equipment. An item the catalog does not '
        'sell needs "price", the gold pieces one costs; a player pays it from '
        "the purse. Only the Game Master gives an item with combat numbers: "
        '"category" (weapons, armor or shield) with "damage" ("1d8"), or '
        '"stops" and "dex_penalty".\n'
        '- {"action": "roll", "dice": "3d6", "purpose": "a test of nerve", '
        '"character_id": null} rolls dice: NdM, NdM+K or NdM-K, with " x3" on '
        "the end for three separate rolls (up to x6). A check a listed "
        "character makes is never a roll: plan skill_check, attribute_check "
        "or survival_save.\n"
        '- {"action": "survival_save", "character_id": 41} rolls a dying '
        "character's survival save.\n"
        '- {"action": "rename_character", "character_id": 41, "name": '
        '"Thread"}\n'
        '- {"action": "set_background", "character_id": 41, "provenance": '
        f'"merchant", {_set_background_example(rules)}}}: any of the '
        "three. For a character the same plan makes, name it with "
        '"new_character_ref": "Twain" instead of "character_id"; a Location '
        "the message states goes here then, before any literacy roll.\n"
        '- {"action": "revive_character", "character_id": 41} and '
        '{"action": "remove_character", "character_id": 41}.\n'
        '- {"action": "mark_dead", "character_id": 41, "cause": "a fall"}, '
        '{"action": "award_xp", "character_id": 41, "xp": 500} and '
        '{"action": "set_coin", "character_id": 41, "change": -20, "reason": '
        '"the ferry"} (or "purse": 150 for the total) are the Game Master\'s '
        "alone.\n"
        '- {"action": "record_house_rule", "topic": "fumbles", "rule": '
        '"a roll of 3 drops the weapon"} records how the '
        "Game Master says something works at his table, in his words. Ruling "
        "the same topic again replaces the earlier ruling; "
        '{"action": "retire_house_rule", "ruling_id": 3} drops one.\n'
        '- {"action": "move_party", "place": "the well beneath Farport"} '
        "records where the party is now.\n"
        '- {"action": "advance_time", "days": 1, "time_of_day": "evening"} '
        "moves the in-game clock; either field alone is fine. Times of day: "
        f"{times}.\n"
        '- {"action": "adjust_supplies", "item": "torches", "amount": "3"} '
        "records one thing the party carries between them, one action per "
        'thing; naming it again changes that one, and {"spent": true} drops '
        "it when the last is gone.\n"
        '- {"action": "record_npc", "name": "Mother Vane", "where": "the '
        'Farport shrine", "wants": "the box sealed", "condition": "wary of '
        'the party"} records somebody they met. Recording the same name '
        "again updates that record, so use it when an NPC changes.\n"
        '- {"action": "record_object", "name": "iron box", "where": "a ledge '
        'in the well", "condition": "chained to the rock"} does the same for '
        "a thing in play. Record it the moment its state changes, and take "
        "its state from the list rather than from memory: a thing is where "
        "the record says it is.\n"
        '- {"action": "open_thread", "text": "the Sleeper must not wake"} '
        "notes something left hanging -- a promise the party made, a debt "
        "they owe, a hook or a mystery. An obligation goes here and never "
        "inside somebody's record, where nothing can close it. "
        '{"action": "resolve_thread", "thread_id": 2, "resolution": "they '
        'sealed it"} closes one, by an id from the open threads above and '
        "never an invented one.\n"
        '- {"action": "rules_lookup", "subject": "survival", "track": '
        f'"{example_track}"}} reads a rule out of the code and hands it back as a '
        "result, so you may then state the number. Subjects: "
        f"{subjects}. Use it whenever somebody asks what a rule is, "
        "including when they state one wrongly -- look it up and answer "
        "from the result rather than declining.\n"
        '- {"action": "ask_gm", "question": "Which track should Twain play?"} '
        "asks for a value the message does not give.\n"
        "A character_id is an id from the character list, or the name of a "
        "new_character created earlier in the same plan. The actions run in "
        "the order written, so record or roll attributes before the years "
        f"that need them. When nothing needs doing, the plan is {EMPTY_PLAN}."
    )


@derived_from_rules
@functools.cache
def system_prompt_sections() -> tuple[str, ...]:
    """Every section the four prompts share, in the order they are sent."""
    return (
        SECTION_ROLE,
        SECTION_PHILOSOPHY,
        SECTION_NOT_DND,
        section_core(),
        section_character_creation(),
        SECTION_RECORDS,
        section_combat(),
        section_magic(),
        section_equipment(),
        SECTION_WORLD_FOR_PLAYERS,
        SECTION_GUIDELINES,
        SECTION_OUTCOMES,
        section_plan_schema(),
    )


def _prompt(*addenda: str) -> str:
    return "\n\n".join((*system_prompt_sections(), *addenda))


def _game_master_prompt(*addenda: str) -> str:
    """The shared prompt, the GM-only background, the authority, then ``addenda``.

    The background is left out when the canon's world section has none.
    """
    background = (SECTION_GM_ONLY_BACKGROUND,) if SECTION_GM_ONLY_BACKGROUND else ()
    return _prompt(*background, section_dm_authority(), *addenda)


@derived_from_rules
@functools.cache
def system_prompt() -> str:
    """A player running a game."""
    return _prompt()


@derived_from_rules
@functools.cache
def aide_system_prompt() -> str:
    """A player running a game for friends, answered as an aide.

    The manner changes; the limits on what may be written down do not (issue
    #352).
    """
    return _prompt(section_dm_aide())


@derived_from_rules
@functools.cache
def dm_play_system_prompt() -> str:
    """A DM or admin playing a game."""
    return _game_master_prompt()


@derived_from_rules
@functools.cache
def dm_system_prompt() -> str:
    """A DM or admin consulting the aide -- their default mode."""
    return _game_master_prompt(section_dm_aide())


@derived_from_rules
@functools.cache
def system_prompts_by_authority_and_mode() -> Mapping[tuple[bool, str], str]:
    """The 2x2 itself, by ``(is_game_master, mode)``.

    A mapping rather than a chain of conditionals so the four cases are
    visible at once and each names the builder it returns. Read-only, since
    every caller shares the one cached mapping.
    """
    return MappingProxyType(
        {
            (False, MODE_PLAY): system_prompt(),
            (False, MODE_AIDE): aide_system_prompt(),
            (True, MODE_PLAY): dm_play_system_prompt(),
            (True, MODE_AIDE): dm_system_prompt(),
        }
    )


def system_prompt_for(is_game_master: bool, mode: str | None = None) -> str:
    """Return the fixed prompt string for this table, on both axes.

    The same on a turn's plan and narrate calls, and from turn to turn, so the
    model's prefix cache holds (issue #590).

    Args:
        is_game_master: True when the signed-in user is a DM or admin. It is
            read from the session's user, never from anything typed into the
            chat, and it alone decides whether the Game Master's authority is
            granted (issue #352).
        mode: The session's mode, one of :data:`GM_MODES`. ``None`` -- and
            anything unrecognised -- takes this role's default.

    Returns:
        One of the four cached prompts in
        :func:`system_prompts_by_authority_and_mode`: the same string object
        for the life of the process, never a freshly built one.
    """
    chosen = normalise_mode(mode, is_game_master=is_game_master)
    return system_prompts_by_authority_and_mode()[(bool(is_game_master), chosen)]


def roll_dice(expression: str) -> tuple[list[int], int]:
    """Parse and roll a dice expression like '3d6' or '2d6+3'.

    Delegates to :func:`characters.dice.roll_expression`, which draws from the
    module-default :class:`common.rolling.Roller` — the project's one roll
    service and dice-notation parser (issues #105 and #175), shared with
    weapon damage rolls, with the same bounds and the same error messages.
    Neither ``characters.dice`` nor ``common.rolling`` imports Django, so this
    module's standalone-CLI contract survives.
    """
    return roll_expression(expression)


def roll_dice_record(expression: str, *, purpose: str) -> RollRecord:
    """Roll a dice expression and return the whole record (issue #363).

    The same one roll service :func:`roll_dice` uses, asked for the full
    :class:`common.rolling.RollRecord` instead of just the faces and the
    total, because a roll the GM asked for has to remember what it was for:
    the hidden entry it is filed as, and the dice line the player sees, both
    name the purpose. No second randomness source — this is
    ``characters.dice``'s module-default :class:`common.rolling.Roller`, so a
    seeded session replays these rolls exactly like every other.

    Args:
        expression: ``NdS`` or ``NdS±M``, e.g. ``"2d6"`` or ``"1d20+3"``.
        purpose: What the roll is for, recorded verbatim on the record.

    Returns:
        The completed :class:`common.rolling.RollRecord`.

    Raises:
        ValueError: If the expression does not parse or is out of bounds. The
            caller reports that to the player rather than inventing a number.
    """
    return roll_expression_record(expression, purpose=purpose)


def load_rules_from_dir(rules_dir: Path) -> str | None:
    """Load all markdown files under `rules_dir` into a single string.

    Shared by the web GM (gm/services.py, via settings.RULES_DIR) and the
    offline CLI (cli/gm.py, via DEFAULT_RULES_DIR) so there is one
    implementation of "how rules get loaded from disk". Returns None if the
    directory is missing or contains no markdown files.
    """
    if not rules_dir.exists():
        return None

    rules_files = sorted(rules_dir.rglob("*.md"))
    if not rules_files:
        return None

    parts: list[str] = []
    for path in rules_files:
        relative = path.relative_to(rules_dir)
        content = path.read_text(encoding="utf-8")
        parts.append(f"--- {relative} ---\n{content}")

    return "\n\n".join(parts)
