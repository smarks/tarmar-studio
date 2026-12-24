/**
 * The loaded canon's equipment catalog and equipment rules, and what the
 * server makes of them for a character, read where the server reads them
 * (issue #75).
 *
 * The specs that check the sheet's catalog picker, its load and movement, and
 * the attack panel choose their items and scenarios from the loaded files
 * here, and take every value the page should show from the server for the
 * character in question, so they type no catalog value or rule number and
 * restate none of the server's arithmetic: that the server's arithmetic
 * follows the rules is the Python drift and seated tests' business. The shell
 * inherits this run's environment, TARMAR_CANON_DIR included, so it loads the
 * canon the dev server loaded.
 */

const { readDjangoJson, readDjangoJsonOnce, readDjangoJsonOnceTogether } = require('./django');
const { refusal } = require('./refusals');

// The read behind ``loadedEquipment``.
const LOADED_EQUIPMENT = { tag: 'EQUIPMENT', script: `
import json
from characters.equipment_rules import CATALOG_GROUPS, equipment_catalog, equipment_rules
catalog = equipment_catalog()
rules = equipment_rules()
labels = dict(CATALOG_GROUPS)
print("EQUIPMENT " + json.dumps({
    "groups": [
        {
            "key": group,
            "label": labels[group],
            "items": [dict(item.as_dict(), id=identifier) for identifier, item in items.items()],
        }
        for group, items in catalog.groups.items()
    ],
    "gait_order": list(rules.gaits.order),
    "armour_restriction_codes": {
        code: list(gaits) for code, gaits in rules.armour_restriction_codes.items()
    },
    "missile_classes": sorted(rules.missile_classes),
    "defender_dodge": {
        "minimum": rules.defender_dodge.minimum,
        "maximum": rules.defender_dodge.maximum,
    },
}))
` };

/**
 * The loaded catalog and rules, for choosing what a spec seeds and picks.
 *
 * ``groups`` are the picker's groups in order, each with its label and its
 * items as the file holds them (``id`` added); ``gait_order`` the gaits,
 * fastest first; ``armour_restriction_codes`` each code's forbidden gaits;
 * ``missile_classes`` the Missile classes; ``defender_dodge`` the dodge
 * bounds. Read once per worker (readDjangoJsonOnce): the canon does not
 * change under a running server.
 * @returns {object}
 */
function loadedEquipment() {
    return readDjangoJsonOnce(LOADED_EQUIPMENT.script, LOADED_EQUIPMENT.tag);
}

/**
 * The loaded group ``key``.
 * @param {string} key
 * @returns {object}
 */
function group(key) {
    return loadedEquipment().groups.find((candidate) => candidate.key === key);
}

/**
 * The loaded item ``id``, whatever its group.
 * @param {string} id
 * @returns {object}
 */
function item(id) {
    for (const candidate of loadedEquipment().groups) {
        const found = candidate.items.find((entry) => entry.id === id);
        if (found) return found;
    }
    throw new Error(`the loaded catalog has no item ${id}`);
}

// The read behind ``movementCostingLoad``.
const MOVEMENT_COSTING_LOAD = { tag: 'LOAD', script: `
import json
from characters.equipment_rules import equipment_catalog, equipment_rules
from characters.models import MIN_ATTRIBUTE_VALUE
from characters.rules import character_rules
catalog = equipment_catalog()
encumbrance = equipment_rules().encumbrance
candidates = [
    (group, identifier, item)
    for group, items in catalog.groups.items()
    if group != "armor"
    for identifier, item in items.items()
]
group, identifier, heaviest = max(candidates, key=lambda candidate: candidate[2].weight)
def costs_movement(strength):
    level = next(
        level for level in encumbrance.levels
        if level.key == encumbrance.level_for(heaviest.weight, strength)
    )
    return level is not encumbrance.heaviest and level.penalty and level.forbidden_gaits
strength = next(
    (
        score
        for score in range(MIN_ATTRIBUTE_VALUE, character_rules().attributes.maximum + 1)
        if costs_movement(score)
    ),
    None,
)
print("LOAD " + json.dumps({
    "item": dict(heaviest.as_dict(), id=identifier, group=group),
    "strength": strength,
}))
` };

/**
 * A load that costs movement: the heaviest item the canon sells outside the
 * armour (worn armour adds its own restriction), and the least STR, from the
 * attribute floor to the canon's ceiling, at which carrying it puts a
 * character at a level with a penalty and a forbidden gait that is not the
 * heaviest level. The server's own ``level_for`` chooses; nothing here
 * restates it.
 * @returns {{item: object, strength: number}}
 */
function movementCostingLoad() {
    return readDjangoJsonOnce(MOVEMENT_COSTING_LOAD.script, MOVEMENT_COSTING_LOAD.tag);
}

/**
 * Read ``loadedEquipment`` and ``movementCostingLoad`` in one Django shell,
 * for a spec's ``beforeAll`` that needs both (issue #462); later calls of
 * either take the answer read here.
 */
function readEquipmentRules() {
    readDjangoJsonOnceTogether([LOADED_EQUIPMENT, MOVEMENT_COSTING_LOAD]);
}

// The Python that reads what the sheet shows for ``character``: its import,
// and the dict of values (``sheetValues``). A script that has just written a
// character reads them in the same Django shell (issue #462), so a spec pays
// one shell's boot for both inside its time budget.
const SHEET_VALUES_IMPORT = 'from characters.purse import format_purse';
const SHEET_VALUES_OF_CHARACTER = `{
    "carried_weight": character.carried_weight,
    "encumbrance_label": character.encumbrance_label,
    "movement_penalty": character.movement_penalty,
    "movement_restriction_label": character.movement_restriction_label,
    "movement_modifier": character.movement_modifier,
    "gait_readout": character.gait_readout,
    "lightest_load_limit": character.lightest_load_limit,
    "purse": str(character.purse),
    "purse_text": format_purse(character),
}`;

/**
 * What the server says the sheet shows for character ``characterId`` as it
 * is stored now: the load, the level's wording, the penalty, the restriction
 * label, the movement modifier, each gait's readout, the carrying capacity and
 * the purse.
 * @param {number} characterId
 * @returns {object}
 */
function sheetValues(characterId) {
    return readDjangoJson(`
import json
from characters.models import Character
${SHEET_VALUES_IMPORT}
character = Character.objects.get(pk=${characterId})
print("SHEET " + json.dumps(${SHEET_VALUES_OF_CHARACTER}))
`, 'SHEET');
}

/**
 * The server's Target Number for ``weaponId`` against ``armourTier`` with the
 * shield ``shieldId`` and ``dodge``, and the matrix's base for it.
 * @param {string} weaponId
 * @param {string} armourTier
 * @param {string} shieldId
 * @param {number} dodge
 * @returns {{base: number, shield: number, total: number}}
 */
function targetNumber(weaponId, armourTier, shieldId, dodge) {
    return readDjangoJsonOnce(`
import json
from characters import combat
from characters.equipment import get_shield_bonus, get_weapon_class
weapon_class = get_weapon_class(${JSON.stringify(weaponId)})
shield = get_shield_bonus(${JSON.stringify(shieldId)})
tier = ${JSON.stringify(armourTier)}
print("TARGET " + json.dumps({
    "base": combat.MATRIX[weapon_class][tier],
    "shield": shield,
    "total": combat.target_number(weapon_class, tier, shield_bonus=shield, defender_dodge=${Number(dodge)}),
}))
`, 'TARGET');
}

/**
 * What a blow with ``weaponId`` adds to its damage for character
 * ``characterId`` as stored now (issue #293): the bonus, whether finesse chose
 * DEX, the word the breakdown names it by, the catalog expression's own
 * modifier, the expression with the bonus folded in, and both configured
 * words, so a spec can say which one it expected.
 * @param {number} characterId
 * @param {string} weaponId
 * @returns {{bonus: number, finesse: boolean, term: string, modifier: number,
 *   expression: string, strength_term: string, finesse_term: string}}
 */
function blowDamage(characterId, weaponId) {
    return readDjangoJson(`
import json
from characters.models import Character
${BLOW_DAMAGE_PRELUDE}
print("BLOW " + json.dumps(${blowDamageOfCharacter(weaponId)}))
`, 'BLOW');
}

// The Python behind ``blowDamage``: a definition, and the call that reads it
// for ``character``, so a script that has just seeded a character reads the
// blow in the same Django shell (issue #462).
const BLOW_DAMAGE_PRELUDE = `
from characters.attack import blow_damage_bonus, blow_damage_expression, blow_damage_term
from characters.dice import parse_dice_expression
from characters.equipment import get_item
from characters.refusal_words import refusal_words
def blow_damage_of(character, weapon_id):
    item_data = get_item(weapon_id)
    bonus = blow_damage_bonus(
        item_data,
        strength=character.effective_strength,
        combat_dexterity=character.combat_dexterity,
    )
    words = refusal_words().attack
    return {
        "bonus": bonus.value,
        "finesse": bonus.finesse,
        "term": blow_damage_term(bonus),
        "modifier": parse_dice_expression(item_data["damage"])[2],
        "expression": blow_damage_expression(item_data, bonus.value),
        "strength_term": words.strength_damage_term,
        "finesse_term": words.finesse_damage_term,
    }
`;

/**
 * The Python expression, of ``character``, that ``blowDamage`` reads.
 * @param {string} weaponId
 * @returns {string}
 */
function blowDamageOfCharacter(weaponId) {
    return `blow_damage_of(character, ${JSON.stringify(weaponId)})`;
}

/**
 * ``weaponId`` as the Attack panel's weapon list words it for ``characterId``
 * as stored now: "Dagger (Piercing, 1d6+2, short)". The damage is a blow's,
 * the STR or finesse bonus folded in (#293), and the length is the catalog's
 * (#369): a missile weapon has none, nor has any weapon of a canon that gives
 * none, and then nothing is said. The words around them are the config's.
 * @param {number} characterId
 * @param {string} weaponId
 * @param {{inHand?: boolean, blow?: object}} [options] - whether it is the
 *     weapon in hand, which its choice says; and the blow's damage when the
 *     spec has read it already (``blowDamage``), so no second shell reads it
 * @returns {string}
 */
function weaponChoice(characterId, weaponId, {
    inHand = false, blow = blowDamage(characterId, weaponId),
} = {}) {
    const weapon = item(weaponId);
    const length = weapon.length
        ? refusal('characters', 'attack', 'choice_length', { length: weapon.length })
        : '';
    return refusal('characters', 'attack_panel', inHand ? 'weapon_choice_in_hand' : 'weapon_choice', {
        name: weapon.name,
        weapon_class: weapon.weapon_class,
        damage: blow.expression,
        length,
    });
}

module.exports = {
    blowDamage, BLOW_DAMAGE_PRELUDE, blowDamageOfCharacter, loadedEquipment, group, item, movementCostingLoad,
    readEquipmentRules, sheetValues, targetNumber,
    SHEET_VALUES_IMPORT, SHEET_VALUES_OF_CHARACTER,
    weaponChoice,
};
