"""Short help text for game-specific UI elements on the character sheet.

Rendered next to each labelled element by `characters/templates/characters/_help.html`
as a `<details>` disclosure so the panel is state-driven (persists until the
user closes it) and needs no JavaScript.

Keep entries short — one or two sentences. The wiki has the full rules.

Every sentence that states a number a canon rules file holds is built from the
loaded rules when the help is first asked for (issue #68), never at import.
What is said of the skills only a Game Master starts is configured wording
(``config/characters-refusals.toml``, tarmar-studio #208), filled with the
canon's list.
Each core attribute's help is what the Attributes rules page says it governs,
followed by what the loaded rules make of it: its part in Fatigue, its checks,
and (for STR and INT) the creation and literacy rolls (tarmar-studio #201).
Left as written, because no rules file holds them: the injury bands and the
survival save, the casting dice, Body's 2/3, Physical and Mental's halves, the
Appearance roll, the skill cost ladder (1, 3, 6, ...), and the aim and dodge
formulas, which are the engine's (stages 6 and 7).
"""

import functools
from collections.abc import Mapping
from types import MappingProxyType

from characters.constants import CORE_ATTRIBUTE_FIELDS
from characters.equipment_rules import equipment_rules
from characters.rules import character_rules, game_master_origins_in_words
from characters.skill_rules import skill_rules
from characters.skills import ARCANE_SKILL_NAME
from common.number_words import number_in_words
from reference.rules_file import derived_from_rules

#: What a skill cost multiple is called in prose; any other multiple is "N×".
_COST_MULTIPLE_WORDS = {2: "double", 3: "triple"}


#: The entries that state no number a rules file holds, as written.
_WRITTEN_HELP: Mapping[str, str] = MappingProxyType(
    {
        # Derived
        "body": (
            "Hit-point pool that absorbs physical damage. 2/3 of Fatigue, rounded up. "
            "At zero Body you are unconscious; dying starts once you pass minus half "
            "your starting Body (see Injury Thresholds)."
        ),
        "injury_thresholds": (
            "Breakpoints for either pool as it drops: -1 to all rolls at or below "
            "half its starting value, -2 from 5 down to 1, unconscious at 0, a "
            "survival save (3d6 ≤ CON) every turn past minus half, and penalized "
            "saves past minus the full starting value. Whichever pool is worse "
            "governs. The line above the table shows where your pools stand now."
        ),
        "survival_save": (
            "Roll 3d6 each turn against CON. Past minus your full starting pool the "
            "roll is penalized by how far past that mark you are, so at -35 with a "
            "starting 30 you need 3d6 ≤ CON - 5. Saves continue every turn until "
            "you are healed above the threshold or you fail one and die."
        ),
        "physical": (
            "Composite of bodily prowess. Half the sum of effective STR, DEX, and "
            "CON, rounded up."
        ),
        "mental": (
            "Composite of mental acuity. Half the sum of effective WIS, INT, and "
            "CHA, rounded up."
        ),
        # Physical
        "appearance": (
            "Roll 1d6: 1 is pretty, 6 is ugly, 2-5 unremarkable. A 1 or 6 stands "
            "as rolled — ask the GM to further qualify what it means."
        ),
        # Provenance / wealth
        "provenance_class": (
            "Social class and title from the Provenance roll (Nobility, Merchant, "
            "or Commoner, plus a rolled detail). Descriptive only — the app wires "
            "no starting equipment, coin, or roll modifiers to it; see the "
            "Provenance rules page."
        ),
        # Skills / experience
        "free_spell_points": (
            "The Mana Pool: the Magic track's Spell Point results, plus any mana a "
            "Game Master grants. Skill points do not convert into it. Spells are "
            "learned by putting skill points into them (level I casts the spell); "
            "casting costs mana equal to the spell's level and rolls 3d6 ≤ INT or "
            "WIS."
        ),
        "experience_term": (
            "Years of past life lived before play. Each year picks a track (Merchant, "
            "Laborer, Magic, etc.), rolls a skill and a survival check, and grants XP."
        ),
        "total_xp": (
            "Lifetime experience. Drives your level. Earned in play and prior "
            "experience; only a Game Master can change it by hand."
        ),
        # Combat / equipment
        "armor_stops": (
            "Damage reduction subtracted from each hit before it touches your Body. "
            "Summed across your worn armor and the shield in use: one shield, "
            "carried outside the pack, and none beside a two-handed weapon."
        ),
        "armor_dex_penalty": (
            "Negative modifier applied to all DEX checks. Summed across your "
            "worn armor and the shield in use (one shield, carried outside the "
            "pack). Heavier gear = larger penalty."
        ),
        "weapon_to_hit": (
            "The to-hit modifier of the weapon in hand: the one you ready in the "
            "equipment list, else the first carried outside the pack. A swing "
            "gets its own weapon's modifier, never a sum of several."
        ),
        "dex_combat_mod": (
            "Your aim: floor((combat DEX - 10) / 2), added to every attack d20. "
            "Combat DEX is your DEX after aging penalties and after the Armor DEX "
            "Penalty of your worn armor and shield, so heavy gear drags your aim "
            "down as well as protecting you."
        ),
        "dodge_modifier": (
            "What you add to an attacker's Target Number when someone swings at "
            "you — the same combat DEX modifier as your DEX Combat Mod (aging and "
            "armor included), floored at zero, so a clumsy or heavily armored "
            "character never makes themselves easier to hit."
        ),
        "attack_resolution": (
            "Rolls one d20 attack on the server and shows the whole breakdown: "
            "Target Number (weapon class vs the defender's armor, plus shield and "
            "dodge), your to-hit total, the roll, and damage after stops. A natural "
            "20 rolls to confirm a severe critical; a natural 1 rolls the fumble "
            "subtable. The four 'GM supplies' fields describe your target — ask the "
            "GM for them. The skill added is decided from the weapon: a Weapon skill "
            "gives its full level with the weapon it was taken for and half with "
            "another of the same class; Archery covers bows and crossbows. The "
            "to-hit and damage "
            "modifiers used are the selected weapon's own, not the inventory-wide "
            "sums the tiles above show."
        ),
    }
)


#: What each core attribute governs, as the public Attributes rules page
#: states it (tarmar-studio #201), by field name. The help that follows each
#: (Fatigue, checks, the creation and literacy rolls) is built from the
#: loaded rules by :func:`_attribute_help`.
_ATTRIBUTE_GOVERNS: Mapping[str, str] = MappingProxyType(
    {
        "strength": (
            "Physical power: how heavy a weapon you can wield, how much you can "
            "carry, physical tasks, and the damage of physical attacks."
        ),
        "dexterity": (
            "Agility: the order you act in each turn after movement, your aim "
            "with a physical attack and your dodge, keeping your footing, and "
            "part of your movement. Armor reduces effective DEX (see Armor DEX "
            "Penalty)."
        ),
        "intelligence": (
            "Smarts: perceiving and inferring, learning skills, spell casting "
            "rolls, and resisting certain effects."
        ),
        "wisdom": (
            "Judgment: insight, awareness, persuasion, learning, and the casting "
            "rolls of certain spells."
        ),
        "constitution": (
            "Health and endurance: how much damage you can take, and your "
            "survival saves when dying."
        ),
        "charisma": (
            "Personality: attracting, influencing and inspiring others, which "
            "shows in persuasion, morale and leadership."
        ),
    }
)


def _in_a_series(names: tuple[str, ...]) -> str:
    """Names as prose lists them: "DEX and STR", "DEX, STR and CON"."""
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _creation_clause() -> str:
    """How the six are made at creation, with the canon's dice and budget."""
    rules = character_rules()
    return (
        " At creation the six core attributes are either rolled "
        f"{rules.attribute_roll.dice} in order or bought by dividing "
        f"{rules.attributes.point_buy.total} points among them."
    )


def _literacy_clause() -> str:
    """The literacy check rolled on INT at creation, with the canon's dice."""
    check = character_rules().literacy_roll.check_text(0)
    return (
        " At creation it decides whether you can read at all: the literacy "
        f"check is {check}, less any penalty your origin carries."
    )


def _fatigue_clause(short_name: str) -> str:
    """Whether the attribute counts toward Fatigue, from the canon's sum; ""
    when it does not.

    Args:
        short_name: The attribute as the rules file names it ("CON").
    """
    fatigue = character_rules().fatigue_roll
    # A best_of of one is added plainly, as the formula writes it.
    if short_name in fatigue.attributes or fatigue.best_of == (short_name,):
        return " Part of your Fatigue, and so of your Body."
    if short_name in fatigue.best_of:
        which = "higher" if len(fatigue.best_of) == 2 else "highest"
        return (
            " Part of your Fatigue, and so of your Body, when it is the "
            f"{which} of {_in_a_series(fatigue.best_of)}."
        )
    return ""


def _check_clause(field_name: str, short_name: str) -> str:
    """How the attribute is rolled in checks, with the canon's dice: a skill
    that rides on it adds its modifier, and a check with no skill is rolled
    under the attribute itself.

    Args:
        field_name: The attribute's field name, as the skill check's
            governing attributes name it.
        short_name: The attribute as the rules file names it ("CON").
    """
    rules = skill_rules()
    attribute_check = (
        f"a check on {short_name} is {rules.attribute_check.dice} ≤ {short_name}."
    )
    governed = {
        *rules.skill_check.governing_attributes.values(),
        *rules.skill_check.implied_governing_attributes.values(),
    }
    if field_name not in governed:
        return f" {attribute_check[0].upper()}{attribute_check[1:]}"
    return (
        f" A skill that rides on {short_name} adds {short_name}'s modifier to its "
        f"{rules.skill_check.dice} check; with no skill to use, {attribute_check}"
    )


def _attribute_help(field_name: str, short_name: str) -> str:
    """One core attribute's help: what it governs, then what the loaded
    rules make of it (tarmar-studio #201).

    Args:
        field_name: The attribute's field name ("constitution").
        short_name: The attribute as the rules file names it ("CON").
    """
    special = {"strength": _creation_clause, "intelligence": _literacy_clause}
    extra = special[field_name]() if field_name in special else ""
    return (
        f"{_ATTRIBUTE_GOVERNS[field_name]}{extra}"
        f"{_fatigue_clause(short_name)}{_check_clause(field_name, short_name)}"
    )


def _fatigue_help() -> str:
    """Fatigue's help, with the canon's sum."""
    return (
        "Total stamina pool. Spent for spells, special maneuvers, and exhaustion. "
        f"Formula: {character_rules().fatigue_roll.formula('fatigue roll')}."
    )


def _fatigue_roll_help() -> str:
    """The Fatigue roll's help, with the canon's dice."""
    return (
        f"The {character_rules().fatigue_roll.dice} roll folded into Fatigue. "
        "Rolled once, by the server: roll it here, or in a Games Master "
        "session. Only a Game Master can have it rolled again."
    )


def _wealth_level_help() -> str:
    """Wealth's help, with each level's starting coin from the canon."""
    coins = ", ".join(
        f"{row.label} {row.coin_text}" for row in character_rules().wealth.rows
    )
    return (
        "Lifestyle tier you can sustain between adventures — rolled separately "
        f"from Provenance. Sets starting coin: {coins}."
    )


def _origin_grant_moves() -> str:
    """What changing the origin does to its granted skill's points."""
    points = character_rules().location.skill_points
    if points == 1:
        return (
            "the one point the old origin gave is taken back, points you bought "
            "stay, and the new origin's point is added"
        )
    spelled = number_in_words(points)
    return (
        f"the {spelled} points the old origin gave are taken back, points you "
        f"bought stay, and the new origin's {spelled} are added"
    )


def _origin_grants() -> str:
    """What each origin grants, read off the canon's location table (#151).

    "City grants Street Smarts; Village grants Street Smarts or Survival —
    your choice, rename the granted skill to switch; Rural grants Survival."
    on the public pages; "" when no origin grants a skill.
    """
    grants = []
    for row in character_rules().location.rows:
        if not row.skills:
            continue
        grant = f"{row.label} grants {' or '.join(row.skills)}"
        if len(row.skills) > 1:
            grant += " — your choice, rename the granted skill to switch"
        grants.append(grant)
    return f" {'; '.join(grants)}." if grants else ""


def _game_master_origin_help() -> str:
    """What happens at an origin the rules leave to the Game Master, named as
    the canon's location table names it (#151); "" when it has none."""
    origins = game_master_origins_in_words(character_rules())
    if not origins:
        return ""
    return (
        f" {origins} has no check to roll: the Game Master rules whether the "
        "character can read, and that ruling fixes the origin the way a roll does."
    )


def _hardest_origin_help() -> str:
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
    return f", so the {hardest[0]} origin makes letters hardest to come by"


def _location_help() -> str:
    """The origin's help, with what each origin grants, the grant's points,
    the literacy dice and the origin left to the Game Master, all from the
    loaded canon."""
    return (
        f"Where your character grew up.{_origin_grants()} Changing the origin "
        f"moves the grant: {_origin_grant_moves()}. Roll or choose the origin "
        "before rolling literacy; a rolled origin is final, and only a Game "
        "Master can change it. The literacy check is "
        "the check to read at all, not the Literacy skill, and the origin's "
        "number is a penalty on it — added to the "
        f"{character_rules().literacy_roll.dice} roll, equivalently taken "
        f"off INT{_hardest_origin_help()}. Roll "
        "it once with Roll literacy; a Game Master may roll it again. Once "
        "it is rolled only a Game Master can change the origin, and doing so "
        f"rolls literacy again against the new one.{_game_master_origin_help()}"
    )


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
    return f" {game_master_started_words.format(skills=skills)}"


def _free_skill_points_help(game_master_started_words: str) -> str:
    """Free points' help, with Arcane's cost multiple and the skills only a
    Game Master starts, both from the canon.

    Args:
        game_master_started_words: The configured sentence for those skills.
    """
    multiple = skill_rules().skill_cost.multiplier_for(ARCANE_SKILL_NAME)
    arcane = (
        ""
        if multiple == 1
        else (
            ", and Arcane costs "
            f"{_COST_MULTIPLE_WORDS.get(multiple, f'{multiple}×')} all the way up"
        )
    )
    return (
        "Unspent points from earned experience. Allocate via the + button on "
        "any skill. There is no maximum level: each level costs one point more "
        f"than the last (1, 3, 6, 10, 15, 21, ... points in total){arcane}."
        f"{_game_master_started_help(game_master_started_words)}"
    )


def _skill_check_help() -> str:
    """The skill check's help, with the canon's dice and naturals."""
    rules = skill_rules()
    check = rules.skill_check
    return (
        f"Roll {check.dice} + the governing attribute's modifier + your skill "
        f"level against the difficulty the GM sets. A natural "
        f"{check.natural_success} always succeeds, a natural "
        f"{check.natural_failure} always fails; untrained, you add the attribute "
        "modifier alone. A check on an attribute with no skill is "
        f"{rules.attribute_check.dice} ≤ the attribute instead."
    )


def _load_bound(multiplier: float | None) -> str:
    """A load level's top: "≤STR", "≤1.5×STR", or "above" for the last."""
    if multiplier is None:
        return "above"
    if multiplier == 1:
        return "≤STR"
    return f"≤{multiplier:g}×STR"


def _encumbrance_help() -> str:
    """Encumbrance's help, with every level and its multiple of STR."""
    levels = ", ".join(
        f"{level.key} ({_load_bound(level.max_multiplier)})"
        for level in equipment_rules().encumbrance.levels
    )
    return (
        f"Carry-weight tier based on STR. {levels[:1].upper()}{levels[1:]}. Each "
        "tier applies movement penalties and restricts faster gaits."
    )


def _movement_help() -> str:
    """Movement's help, with each gait's base distance and any Walk cap."""
    rules = equipment_rules()
    gaits = rules.gaits
    distances = ", ".join(
        f"{gait.title()} {gaits.base_distances[gait]}" for gait in gaits.order
    )
    caps = "".join(
        f"; {level.key.title()} caps {gaits.slowest.title()} at "
        f"{level.walk_limit} hex regardless of the formula"
        for level in rules.encumbrance.levels
        if level.walk_limit is not None
    )
    return (
        f"Hexes moved per gait: base distance ({distances}) "
        "plus your movement modifier (CON + STR + DEX modifiers), minus any "
        "encumbrance movement penalty. A struck-through gait is forbidden by "
        f"encumbrance or worn armor{caps}."
    )


def _build_help(game_master_started_words: str) -> Mapping[str, str]:
    """Every help entry by key: the written entries and the ones built from
    the loaded rules together.

    Args:
        game_master_started_words: The configured sentence for the skills
            only a Game Master starts.
    """
    return MappingProxyType(
        {
            **_WRITTEN_HELP,
            **{
                field_name: _attribute_help(field_name, short_name)
                for field_name, short_name in CORE_ATTRIBUTE_FIELDS
            },
            "fatigue": _fatigue_help(),
            "fatigue_roll": _fatigue_roll_help(),
            "wealth_level": _wealth_level_help(),
            "location": _location_help(),
            "free_skill_points": _free_skill_points_help(game_master_started_words),
            "skill_check": _skill_check_help(),
            "encumbrance": _encumbrance_help(),
            "movement": _movement_help(),
        }
    )


@derived_from_rules
@functools.cache
def _help_by_wording() -> dict[str, Mapping[str, str]]:
    """The help already built from the loaded rules, by the configured
    sentence it was built with; :func:`help_text` fills it.

    Cached, so the sheet renders the same text for the life of the process,
    and cleared with the other values derived from the rules when a canon is
    seated (issue #68). Keyed by the configured words, which are settings and
    not rules, so help built under other words is never served for these.
    """
    return {}


def help_text() -> Mapping[str, str]:
    """Every help entry by key, built from the loaded rules on first use, with
    the configured words for the skills only a Game Master starts
    (``config/characters-refusals.toml``, tarmar-studio #208)."""
    # Imported here: the words are Django settings, and this module is
    # imported where there are none (the command-line Games Master).
    from characters.refusal_words import refusal_words

    words = refusal_words().help_text.game_master_started_skills
    built = _help_by_wording()
    if words not in built:
        built[words] = _build_help(words)
    return built[words]
