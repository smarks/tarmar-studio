/**
 * Two duelists played by hand on a board laid out for a spec: how far apart
 * they stand, whether they are in hand-to-hand, and what each one holds.
 */

const { createBattleViaSetup, advanceTurn } = require('./fixtures');
const { readDjangoJson } = require('./django');
const { uniqueName } = require('./unique-name');
const { battleIdFromUrl, awaited } = require('./battle-turn');

/** What each figure holds unless a test says otherwise, by catalog id. */
const BOTH_BROADSWORDS = { first: 'broadsword', second: 'broadsword' };

/**
 * Lay the battle's two figures out for one board, and read what the spec
 * checks against: the figures' names, their weapons' names as the menu names
 * them, the range-zero penalty and the hand-to-hand bonus as the menu writes
 * them, and the words the engine's attack line uses for range zero.
 *
 * ``close``: side by side, facing, in hand-to-hand. ``engaged``: side by
 * side, facing, not in hand-to-hand. ``apart``: four hexes apart, the second
 * figure the slower, so the first may CHARGE ATTACK into hand-to-hand with it
 * (hand-to-hand-and-grappling.md: an enemy with the lower movement modifier
 * may be entered upon).
 *
 * @param {number} battleId
 * @param {'close'|'engaged'|'apart'} board
 * @param {{first: string, second: string}} held - each one's weapon, by id
 * @returns {{first: string, second: string, weapon: string, theirWeapon: string,
 *     penalty: string, bonus: string, rangeZero: string}}
 */
function layOut(battleId, board, held) {
    return readDjangoJson(`
import json
from tarmar_engine import combat_math, hexes
from battle.models import Battle
from battle.persistence import dump_state, load_state
from battle.services import _catalog_weapon
from gm.rules_lookup import signed
battle = Battle.objects.get(pk=${battleId})
state = load_state(battle.state_json, battle.rules_profile)
first, second = state.combatants
board = ${JSON.stringify(board)}
held = json.loads(${JSON.stringify(JSON.stringify(held))})
for figure, weapon in ((first, held["first"]), (second, held["second"])):
    figure.weapon = _catalog_weapon(weapon)
    figure.spare_weapons = []
first.q, first.r, first.facing = 0, 0, 0
second.q, second.r, second.facing = (4 if board == "apart" else 1), 0, 3
if board == "close":
    first.hth_with = [second.combatant_id]
    second.hth_with = [first.combatant_id]
if board == "apart":
    second.movement_modifier = first.movement_modifier - 1
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
print("LAID_OUT", json.dumps({
    "first": first.name,
    "second": second.name,
    "weapon": first.weapon.name,
    "theirWeapon": second.weapon.name,
    "penalty": signed(hexes.RANGE_ZERO_TO_HIT),
    "bonus": signed(hexes.HTH_TO_HIT_BONUS),
    "rangeZero": combat_math.RANGE_ZERO_WORDS,
}))
`, 'LAID_OUT');
}

/**
 * Start a two-duelist battle played by hand on ``board`` and stop at the
 * first figure the turn waits on.
 *
 * @param {import('@playwright/test').Page} page - a Game Master's page
 * @param {string} label - names the battle
 * @param {'close'|'engaged'|'apart'} board
 * @param {{first: string, second: string}} [held] - each one's weapon, by id
 * @returns {Promise<{first: string, second: string, weapon: string, theirWeapon: string,
 *     penalty: string, bonus: string, rangeZero: string, up: string}>}
 */
async function startOn(page, label, board, held = BOTH_BROADSWORDS) {
    await createBattleViaSetup(page, {
        name: uniqueName(`E2E ${label}`),
        fighters: ['unarmoured duelist', 'unarmoured duelist'],
        seed: 42,
        controlMode: 'manual',
    });
    const laid = layOut(battleIdFromUrl(page), board, held);
    await advanceTurn(page);
    return { ...laid, up: await awaited(page, '') };
}

module.exports = { startOn };
