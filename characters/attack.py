"""Orchestration for one resolved attack — the caller of ``characters.combat``.

Issue #101: the d20 engine in :mod:`characters.combat` was fully tested and
entirely unused. This module is the production caller. It takes a character, a
dict of already-parsed request parameters, and a ``roller`` (any object with
``characters.dice``'s three logged-roll functions), and returns one itemized
payload: every number the sheet's Attack Resolution panel prints, computed
here so the browser only formats what the server decided.

Two deliberate boundaries:

* **No Django imports beyond the model's own duck type.** The service reads
  attributes off the character and raises :class:`AttackValidationError`; the
  view turns that into the house ``_json_error`` shape. That keeps the whole
  breakdown unit-testable with a scripted roller and no HTTP.
* **Dice are injected.** ``roller`` defaults to :mod:`characters.dice`; tests
  pass a stub that returns a scripted sequence, so every branch (crit, confirm
  hit/miss, fumble, hybrid bypass) is exercised deterministically.

Modifier sourcing, deliberately narrow: the to-hit and damage modifiers used
here are **the selected item's own** ``to_hit_mod`` / ``damage_mod``, never
``Character.weapon_to_hit_mod`` / ``weapon_damage_mod``. Those properties read
the weapon in hand (issue #846; they used to sum every weapon carried), and the
panel may resolve a swing with another weapon the player picks, so the swing
reads the weapon swung.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Protocol

from tarmar_engine.dice import with_added_modifier

from common.helpers import whole_number
from common.signed_numbers import signed

from . import combat, dice
from .constants import MAX_ARMOR_STOPS
from .equipment import barred_on_foot, get_item, get_shield_bonus
from .equipment_rules import equipment_rules
from .equipment_service import mounted_only_refusal
from .refusal_words import refusal_words
from .services import append_dice_log
from .skill_checks import injury_penalty, unconscious_refusal
from .weapon_skill import resolve_weapon_skill

# The bound on the situational modifier the GM supplies: the band issue #101
# flagged as never exercised by any caller. The other number the GM supplies,
# the defender's dodge, is bounded by the loaded canon's
# ``equipment-rules.json`` ``defender_dodge`` (issue #75).
MAX_SITUATIONAL = 20


def damage_is_rollable(item_data: Mapping[str, Any]) -> bool:
    """Is this catalog weapon's ``damage`` an expression ``dice`` can roll?

    Five catalog weapons carry a ``weapon_class`` but no rollable damage: club
    and lasso say "varies", cestus "by STR", torch (weapon) "1d6 fire", and
    bola has no ``damage`` at all. Those entries are correct — the rules leave
    those weapons' damage to the GM — but there is nothing for
    :func:`characters.dice.parse_dice_expression` to parse, and calling it
    anyway would raise a bare ``ValueError`` that no caller here is catching.

    Both layers consult this: ``CharacterEditView`` omits these weapons from
    the panel's select (and names them in a footnote), and
    :func:`_selected_weapon` refuses one that arrives anyway.
    """
    damage = item_data.get("damage")
    if not isinstance(damage, str):
        return False
    try:
        dice.parse_dice_expression(damage)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class BlowDamageBonus:
    """What one armed blow adds to its damage from its wielder (issue #293).

    Attributes:
        value: The bonus, added once to the blow's damage; negative for a
            weak arm.
        finesse: True when a finesse weapon took the combat DEX value because
            it beat the STR value, so the breakdown can name it.
    """

    value: int
    finesse: bool


NO_BLOW_DAMAGE_BONUS = BlowDamageBonus(value=0, finesse=False)


def blow_damage_bonus(
    item_data: Mapping[str, Any] | None, *, strength: int, combat_dexterity: int
) -> BlowDamageBonus:
    """The STR (or finesse) bonus a blow with this catalog weapon adds.

    attack-rolls.md, STR and Damage (tarmar-rules#4): an armed blow adds the
    wielder's STR on the attribute ladder; a Piercing weapon the larger of
    the STR and combat DEX values; a crossbow nothing. Those three cases are
    ``tarmar_rules.weapon_damage_bonus``'s, so the ladder is never restated
    here. What this adds is the sheet's own "never": nothing for anything
    that is not a catalog weapon with a matrix class (bare hands, a custom
    item), and nothing for a weapon whose damage is not a roll (the cestus's
    "by STR", the club's "varies"). A beast never swings on a sheet; the
    battle board leaves its natural attacks out through the engine's
    ``blow_damage_bonus``.

    Args:
        item_data: The weapon's catalog entry, or None for no catalog item.
        strength: The wielder's effective STR.
        combat_dexterity: The wielder's combat DEX, armour penalty included:
            the DEX the sheet's to-hit reads.

    Returns:
        The bonus and whether finesse chose DEX.
    """
    if not item_data or item_data.get("category") != "weapons":
        return NO_BLOW_DAMAGE_BONUS
    weapon_class = item_data.get("weapon_class")
    if weapon_class not in combat.MATRIX or not damage_is_rollable(item_data):
        return NO_BLOW_DAMAGE_BONUS
    value = combat.weapon_damage_bonus(
        strength=strength, dexterity=combat_dexterity, weapon_class=weapon_class
    )
    # Finesse chose DEX when the rule's own answer is more than STR alone
    # would give; the comparison itself stays in tarmar_rules.
    finesse = weapon_class in combat.FINESSE_CLASSES and value > combat.attribute_bonus(
        strength
    )
    return BlowDamageBonus(value=value, finesse=finesse)


def blow_damage_expression(item_data: Mapping[str, Any], bonus: int) -> str:
    """The weapon's catalog damage with ``bonus`` folded in (``2d6+1``).

    The engine's own :func:`tarmar_engine.dice.with_added_modifier`, so the
    sheet spells a blow's damage the way the battle board's forecasts do.
    The weapon must have rollable damage (:func:`damage_is_rollable`).
    """
    return with_added_modifier(str(item_data["damage"]), bonus)


def blow_damage_term(bonus: BlowDamageBonus) -> str:
    """The word that names the bonus in the breakdown: STR, or finesse."""
    words = refusal_words().attack
    return words.finesse_damage_term if bonus.finesse else words.strength_damage_term


class AttackValidationError(ValueError):
    """A caller-supplied attack parameter is missing, mistyped or out of range.

    Carries the message the endpoint shows the player verbatim, so the
    validation wording lives with the rule it enforces rather than in the view.
    """


def _bounded_int(params, key, minimum, maximum, label, default=0):
    """Read ``key`` off ``params`` as an int within ``[minimum, maximum]``.

    An absent or empty key means ``default``: the optional modifiers' neutral
    value, 0, or for the defender's dodge the canon's least (issue #75).
    Every value, the default included, is held to the band, so a canon whose
    band leaves out the default is refused rather than read. Anything present
    but unparseable or out of band raises rather than being coerced, so a typo
    can never quietly change a roll.
    """
    raw = params.get(key)
    if raw is None or raw == "":
        value = default
    else:
        try:
            value = whole_number(raw)
        except ValueError:
            raise AttackValidationError(
                refusal_words().common.invalid_number.format(field=label)
            ) from None
    if not minimum <= value <= maximum:
        raise AttackValidationError(
            refusal_words().attack.out_of_range.format(
                field=label, minimum=minimum, maximum=maximum
            )
        )
    return value


def _selected_weapon(character, weapon_index):
    """The equipment entry at ``weapon_index``, if it is a catalog weapon.

    Returns ``(index, equipment_item, catalog_data, weapon_class)``.

    Raises:
        AttackValidationError: if the index misses, or the item is not a
            catalog weapon with a ``weapon_class``. Custom weapons have no
            catalog entry and therefore no class, so they are refused here with
            a message rather than crashing on a ``MATRIX`` KeyError later.
    """
    words = refusal_words().attack
    equipment = character.equipment or []
    try:
        index = whole_number(weapon_index)
    except ValueError:
        raise AttackValidationError(words.invalid_weapon_index) from None
    if index < 0 or index >= len(equipment):
        raise AttackValidationError(words.invalid_weapon_index) from None

    item = equipment[index]
    item_data = get_item(item.get("item_id", ""))
    if item_data is None:
        # A custom item: no catalog entry, therefore no weapon class, therefore
        # no row in the §6 matrix. Refused here with a message rather than
        # allowed through to a KeyError deeper in.
        raise AttackValidationError(words.custom_item)
    if item_data.get("category") != "weapons":
        raise AttackValidationError(words.not_a_weapon)
    weapon_class = item_data.get("weapon_class")
    if not weapon_class or weapon_class not in combat.MATRIX:
        raise AttackValidationError(words.no_combat_class)
    # Defence in depth: the panel does not offer these, but a hand-rolled
    # request could still name one, and letting it through would raise a plain
    # ValueError out of the dice parser — a 500, not a 400.
    if not damage_is_rollable(item_data):
        raise AttackValidationError(words.damage_not_rollable)
    # Used mounted only, and no Game Master has put it in this hand (#372).
    if barred_on_foot(item):
        raise AttackValidationError(mounted_only_refusal(item["item_id"]))
    return index, item, item_data, weapon_class


def _validated_armour_tier(params):
    tier = params.get("armour_tier") or "None"
    if tier not in combat.ARMOUR_TIERS:
        raise AttackValidationError(
            refusal_words().attack.unknown_armour_tier.format(tier=tier)
        )
    return tier


def _validated_shield(params):
    """``(shield_item_id, shield_bonus)`` for the defender's shield, or none.

    The bonus is looked up from the catalog rather than accepted as a number,
    so a client cannot type its own Target Number adjustment.
    """
    shield_item_id = params.get("shield_item_id") or ""
    if not shield_item_id:
        return "", 0
    # A catalog id is text; a list here was an unhashable dict key (#767).
    if not isinstance(shield_item_id, str):
        raise AttackValidationError(refusal_words().attack.unknown_shield)
    # The catalog's singular "shield" — the JSON's top-level *group* is
    # "shields" but each item's own category is not.
    shield_data = get_item(shield_item_id)
    if shield_data is None or shield_data.get("category") != "shield":
        raise AttackValidationError(
            refusal_words().attack.unknown_named_shield.format(shield=shield_item_id)
        )
    return shield_item_id, get_shield_bonus(shield_item_id)


def _roll_damage(roller, expression, multiplier, damage_mod, strength_bonus, term):
    """Roll ``expression``'s dice ``multiplier`` times, adding its modifiers once.

    attack-rolls.md: a critical rolls "the weapon's damage **dice** twice" (a
    confirmed severe one, three times). The first roll is the whole catalog
    expression, modifier included; every later roll is the dice alone, so a
    mace's ``2d6-1`` counts its -1 once on a critical, not twice (issue #875,
    #865). This is how tarmar-engine 0.9.5's ``resolve_attack`` rolls the same
    swing on the battle board (#824, the severe case read the same way:
    coordinator's ruling under the standing rule, Spencer may overrule), so the
    sheet and the board agree. The item's own ``damage_mod`` is likewise added
    once, and so is ``strength_bonus``, the wielder's STR (or finesse) bonus
    (:func:`blow_damage_bonus`; attack-rolls.md: "On a critical the STR bonus,
    like ``damage_mod``, is added once"), logged under ``term``.

    Returns ``(rolls, raw_total, log_lines, rolled)``. ``rolls`` is the flat
    list of individual dice across every repetition, so the panel can show
    what was actually thrown on a crit. ``rolled`` is each repetition's
    ``(label, dice)``, the dice in the dice log's shape, for the character's
    dice log (issue #147). A multiplier of 0 (a miss) rolls nothing.
    """
    words = refusal_words().attack_dice_log
    rolls: list[int] = []
    raw_total = 0
    log_lines: list[str] = []
    rolled: list[tuple[str, str]] = []
    dice_count, dice_sides, expression_modifier = dice.parse_dice_expression(expression)
    dice_only = expression if expression_modifier == 0 else f"{dice_count}d{dice_sides}"
    for repetition in range(multiplier):
        repetition_expression = expression if repetition == 0 else dice_only
        repetition_rolls, repetition_total, log = roller.roll_expression_logged(
            repetition_expression
        )
        rolls.extend(repetition_rolls)
        raw_total += repetition_total
        label = (
            dice.ATTACK_REPEATED_DAMAGE_PART.format(
                repetition=repetition + 1, rolls=multiplier
            )
            if multiplier > 1
            else dice.ATTACK_DAMAGE_PART
        )
        line = (
            words.damage_dice_only
            if repetition and expression_modifier
            else words.damage
        )
        log_lines.append(line.format(label=label, roll=log))
        rolled.append((label, log))
    if multiplier:
        raw_total += damage_mod + strength_bonus
        if damage_mod:
            log_lines.append(words.weapon_modifier.format(modifier=signed(damage_mod)))
        if strength_bonus:
            log_lines.append(
                words.strength_bonus.format(term=term, bonus=signed(strength_bonus))
            )
    return rolls, max(0, raw_total), log_lines, rolled


class AttackRoller(Protocol):
    """The three logged rolls an attack makes; :mod:`characters.dice` is one."""

    def roll_d20_logged(self) -> tuple[int, str]: ...

    def roll_fumble_logged(self) -> tuple[int, str]: ...

    def roll_expression_logged(self, expression: str) -> tuple[list[int], int, str]: ...


def resolve(character, params, roller: AttackRoller | ModuleType = dice) -> dict:
    """Resolve one attack and return the full itemized breakdown.

    Args:
        character: The attacking :class:`~characters.models.Character`.
        params: Already-parsed request parameters — ``weapon_index``,
            ``armour_tier``, ``shield_item_id``, ``defender_stops``,
            ``defender_dodge``, ``situational``. Every one is validated here.
            The skill is not a parameter: which skill applies to the weapon
            in hand is the character record's to say, through
            :func:`characters.weapon_skill.resolve_weapon_skill` — the same
            function the battle board seats a fighter with (issue #753).
        roller: Anything exposing ``roll_d20_logged``, ``roll_fumble_logged`` and
            ``roll_expression_logged``. Defaults to :mod:`characters.dice`.

    Every die thrown is added to ``character.dice_log`` (issue #147), which
    the caller saves; nothing else on the character changes.

    Returns:
        A dict with ``weapon``, ``defender``, ``target_number``, ``to_hit``,
        ``attack_roll``, ``confirm``, ``damage``, ``fumble``, ``severe``,
        ``bleeding``, ``reaches_body``, ``dice_log`` and ``log_entry``.

    Raises:
        AttackValidationError: on any bad parameter. The message is safe to
            show the player.
    """
    # An unconscious or dead character swings at nothing (the #840 review):
    # the one roll left to the unconscious is the survival save.
    unconscious = unconscious_refusal(character)
    if unconscious is not None:
        raise AttackValidationError(unconscious)
    weapon_index, item, item_data, weapon_class = _selected_weapon(
        character, params.get("weapon_index")
    )
    attack_weapon_id = item.get("item_id", "")
    weapon_skill = resolve_weapon_skill(character.skills, attack_weapon_id)
    armour_tier = _validated_armour_tier(params)
    shield_item_id, shield_bonus = _validated_shield(params)
    # The defender's fields go by the panel's labels for them (#297).
    panel_words = refusal_words().attack_panel
    defender_stops = _bounded_int(
        params, "defender_stops", 0, MAX_ARMOR_STOPS, panel_words.stops_label
    )
    dodge_bounds = equipment_rules().defender_dodge
    defender_dodge = _bounded_int(
        params,
        "defender_dodge",
        dodge_bounds.minimum,
        dodge_bounds.maximum,
        panel_words.dodge_label,
        default=dodge_bounds.minimum,
    )
    situational = _bounded_int(
        params,
        "situational",
        -MAX_SITUATIONAL,
        MAX_SITUATIONAL,
        refusal_words().attack.situational_modifier,
    )

    # --- The two numbers the d20 is measured against ---------------------
    base_target_number = combat.MATRIX[weapon_class][armour_tier]
    total_target_number = combat.target_number(
        weapon_class,
        armour_tier,
        shield_bonus=shield_bonus,
        defender_dodge=defender_dodge,
    )

    # This item's own modifier, not the inventory-wide sum (see module docstring).
    weapon_to_hit_mod = int(item.get("to_hit_mod", 0) or 0)
    weapon_damage_mod = int(item.get("damage_mod", 0) or 0)

    dex_modifier = combat.dex_modifier(character.combat_dexterity)
    strength_fit_penalty = combat.strength_fit_penalty(
        character.effective_strength, item_data.get("str_req")
    )
    # The injury table's -1 or -2 (issue #840), as the board's
    # attack roll takes it (tarmar_engine's _attack_roll_penalty).
    injured = injury_penalty(character)
    core_bonus = (
        dex_modifier + weapon_skill.bonus + strength_fit_penalty + situational + injured
    )
    total_bonus = core_bonus + weapon_to_hit_mod

    # --- Dice -------------------------------------------------------------
    attack_die, attack_log = roller.roll_d20_logged()
    confirm_die = confirm_log = None
    fumble_die = fumble_log = None
    if attack_die == combat.DIE_FACES:
        confirm_die, confirm_log = roller.roll_d20_logged()
    elif attack_die == 1:
        fumble_die, fumble_log = roller.roll_fumble_logged()

    outcome = combat.resolve_attack(
        attack_die,
        total_target_number,
        total_bonus,
        confirm_roll=confirm_die,
        fumble_roll=fumble_die,
    )

    # The panel's lines read each die as its face ("attack 1d20: 17 +5 = 22
    # vs TN 19 -> hit"), in the words of [attack_dice_log] (#297); the
    # character's dice log keeps the roller's own record of it (below, #147).
    log_words = refusal_words().attack_dice_log
    injured_note = (
        " " + log_words.injured.format(penalty=signed(injured)) if injured else ""
    )
    dice_log = [
        log_words.attack.format(
            dice=dice.D20_DICE,
            face=attack_die,
            modifier=signed(total_bonus),
            injured=injured_note,
            total=outcome["total"],
            target=total_target_number,
            outcome=outcome["outcome"],
        )
    ]
    confirm = None
    if outcome["confirm"] is not None:
        confirm = dict(outcome["confirm"], log=confirm_log)
        verdicts = refusal_words().attack_breakdown
        dice_log.append(
            log_words.confirm.format(
                dice=dice.D20_DICE,
                face=confirm_die,
                modifier=signed(total_bonus),
                total=confirm["total"],
                target=total_target_number,
                verdict=verdicts.confirmed
                if confirm["hit"]
                else verdicts.not_confirmed,
            )
        )
    fumble = None
    if outcome["fumble_detail"] is not None:
        # The row again, through combat's lookup: it builds off-balance's
        # effect from the engine's penalty, where the package's row spells
        # the number out (#266).
        fumble = dict(
            combat.fumble_result(outcome["fumble_detail"]["die"]), log=fumble_log
        )
        dice_log.append(
            log_words.fumble.format(
                dice=dice.D6_DICE, face=fumble_die, result=fumble["label"]
            )
        )

    # --- Damage -----------------------------------------------------------
    multiplier = outcome["damage_multiplier"]
    # Guaranteed parseable: _selected_weapon refused anything else.
    damage_expression = item_data["damage"]
    strength_bonus = blow_damage_bonus(
        item_data,
        strength=character.effective_strength,
        combat_dexterity=character.combat_dexterity,
    )
    strength_bonus_term = blow_damage_term(strength_bonus)
    damage_rolls, raw_total, damage_log, damage_dice = _roll_damage(
        roller,
        damage_expression,
        multiplier,
        weapon_damage_mod,
        strength_bonus.value,
        strength_bonus_term,
    )
    dice_log.extend(damage_log)
    applied_stops = combat.applied_armour_stops(
        defender_stops, weapon_class, armour_tier
    )
    final_damage = combat.damage_after_armour(
        raw_total, defender_stops, weapon_class, armour_tier
    )
    if multiplier:
        dice_log.append(
            log_words.armour.format(
                raw_total=raw_total, applied=applied_stops, final=final_damage
            )
        )

    # Every die the swing threw, in the character's dice log (issue #147), as
    # the sheet's other rolls keep theirs, each as the roller logged it; the
    # caller saves it.
    weapon_name = item_data.get("name", attack_weapon_id)
    rolled = [(dice.ATTACK_TO_HIT_PART, attack_log)]
    if confirm_log is not None:
        rolled.append((dice.ATTACK_CONFIRM_PART, confirm_log))
    if fumble_log is not None:
        rolled.append((dice.ATTACK_FUMBLE_PART, fumble_log))
    for part, rolled_dice in [*rolled, *damage_dice]:
        label = dice.ATTACK_LOG_LABEL.format(weapon=weapon_name, part=part)
        append_dice_log(character, dice.dice_log_line(label, rolled_dice))

    result = {
        "weapon": {
            "index": weapon_index,
            "item_id": attack_weapon_id,
            "name": weapon_name,
            "weapon_class": weapon_class,
            "damage_expression": damage_expression,
            "str_req": item_data.get("str_req"),
            "to_hit_mod": weapon_to_hit_mod,
            "damage_mod": weapon_damage_mod,
        },
        "defender": {
            "armour_tier": armour_tier,
            "shield_item_id": shield_item_id,
            "shield_bonus": shield_bonus,
            "stops": defender_stops,
            "dodge": defender_dodge,
        },
        "skill": {
            "name": weapon_skill.skill_name,
            "level": weapon_skill.level,
            "weapon_id": weapon_skill.trained_weapon_id,
            "rule": weapon_skill.rule,
        },
        "target_number": {
            "base": base_target_number,
            "shield_bonus": shield_bonus,
            "defender_dodge": defender_dodge,
            "total": total_target_number,
        },
        "to_hit": {
            "dex_modifier": dex_modifier,
            "skill_bonus": weapon_skill.bonus,
            "strength_fit_penalty": strength_fit_penalty,
            "situational": situational,
            "injury_penalty": injured,
            "weapon_mod": weapon_to_hit_mod,
            "total": total_bonus,
        },
        "attack_roll": {
            "die": attack_die,
            "log": attack_log,
            "total": outcome["total"],
            "outcome": outcome["outcome"],
            "hit": outcome["hit"],
            "critical": outcome["critical"],
            "fumble": outcome["fumble"],
        },
        "confirm": confirm,
        "damage": {
            "rolls": damage_rolls,
            "multiplier": multiplier,
            "raw_total": raw_total,
            "weapon_mod": weapon_damage_mod,
            "weapon_mod_term": refusal_words().attack.weapon_damage_term,
            # The wielder's STR (or finesse) bonus, added once (issue #293),
            # with the word the panel names it by.
            "strength_bonus": strength_bonus.value,
            "strength_bonus_term": strength_bonus_term,
            "stops": defender_stops,
            "applied_stops": applied_stops,
            "hybrid_bypass": combat.hybrid_bypass_applies(weapon_class, armour_tier),
            "final": final_damage,
        },
        "fumble": fumble,
        "severe": outcome["severe"],
        "bleeding": outcome["bleeding"],
        # Report-only, exactly as the spec's §7 note says: nothing here
        # persists damage or ticks bleeding. The character's current Fatigue
        # and Body are on the record (#751), written by a fight on the board
        # and set by a Game Master; one roll resolved on the sheet is not a
        # ruling on either.
        #
        # Damage applies to Fatigue first (attack-rolls.md, Damage and
        # Armour); only a severe critical also reaches Body. Matches
        # tarmar_engine.engine.apply_damage's reaches_body=result["severe"].
        "reaches_body": outcome["severe"] and final_damage > 0,
        "dice_log": dice_log,
    }
    return result


def log_entry(result: dict, username: str, timestamp: str) -> dict:
    """The compact record of ``result`` that ``Character.combat_log`` stores.

    Only server-decided values, and only the ones the sheet's log section
    renders — the full breakdown is far too big to keep twenty of.
    """
    damage = result["damage"]
    return {
        "ts": timestamp,
        "by": username,
        "weapon": result["weapon"]["name"],
        "armour_tier": result["defender"]["armour_tier"],
        "outcome": result["attack_roll"]["outcome"],
        "die": result["attack_roll"]["die"],
        "total": result["attack_roll"]["total"],
        "target_number": result["target_number"]["total"],
        "damage": damage["final"],
        "fumble": result["fumble"]["label"] if result["fumble"] else "",
    }
