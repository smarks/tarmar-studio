/**
 * The turn menu names what stops a blow (issue #361).
 *
 * An unarmoured duelist wears no armour and stops a blow with the
 * main-gauche the catalog files under shields, yet the menu read "less 1
 * armour" for her: the number right, the source wrong. Here a Game Master
 * plays one duelist beside another, and its ATTACK line says the shield
 * stops the blow, in the configured words, and names no armour.
 */

const { test, expect, createBattleViaSetup, escaped, advanceTurn } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { menuWords, sentencePattern, menuLine } = require('./turn-menu');
const { battleIdFromUrl, optionRow, waitingOn } = require('./battle-turn');

/**
 * Stand the two duelists side by side, the first played by hand and the
 * second by the AI, unable to walk off; and read what the second's
 * main-gauche stops.
 *
 * @param {number} battleId
 * @returns {{striker: string, duelist: string, armourStops: number, shieldStops: number}}
 */
function duelistsSideBySide(battleId) {
    return readDjangoJson(`
import json
from battle import control, profiles
from battle.engine import hexes
from battle.models import Battle
from battle.persistence import dump_state
from battle.services import set_combatant_control_mode
battle = Battle.objects.get(pk=${battleId})
state = profiles.for_battle(battle).load(battle.state_json)
striker, duelist = state.combatants
striker.position, duelist.position = (0, 0), (1, 0)
striker.facing = hexes.direction_towards(striker.position, duelist.position)
duelist.facing = hexes.direction_towards(duelist.position, striker.position)
duelist.move_walk = duelist.move_jog = duelist.move_run = duelist.move_sprint = 0
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
set_combatant_control_mode(battle.pk, duelist.combatant_id, control.AUTOMATIC)
print("BOARD", json.dumps({
    "striker": striker.name,
    "duelist": duelist.name,
    "armourStops": duelist.stops - duelist.shield_stops,
    "shieldStops": duelist.shield_stops,
}))
`, 'BOARD');
}

test.describe('What stops a blow', () => {
    test('is named as the shield for a duelist with no armour', async ({ adminPage: page }) => {
        await createBattleViaSetup(page, {
            name: uniqueName('E2E Stops named'),
            fighters: ['unarmoured duelist', 'unarmoured duelist'],
            controlMode: 'manual',
            // Rolled from one seed (#528): a fighter too weak for the load
            // is dealt no main-gauche, and the odds turn on the striker's DEX.
            seed: 42,
        });
        const battleId = battleIdFromUrl(page);
        const { striker, duelist, armourStops, shieldStops } = duelistsSideBySide(battleId);
        // The board this spec is about: the duelist's stops are all the
        // main-gauche's.
        expect(armourStops).toBe(0);
        expect(shieldStops).toBeGreaterThan(0);
        await page.reload();
        await advanceTurn(page);
        await expect(page.locator('#advance-turn')).toHaveText(waitingOn(striker));

        const attack = optionRow(page, 'ATTACK');
        await expect(attack).toHaveCount(1);
        const { shared, tarmar } = menuWords();
        const plain = attack.locator('.turn-option-plain');
        // Any odds sentence with stops to name, filled with the shield's
        // stops and the shield's words alone.
        const odds = ['odds_armoured', 'odds_armoured_natural_only']
            .map((key) => sentencePattern(tarmar[key], {
                stops: String(shieldStops), sources: escaped(shared.shield_stops),
            }))
            .join('|');
        await expect(plain).toHaveText(menuLine(shared.with_odds, {
            line: sentencePattern(shared.attack, { aimed: escaped(duelist) }),
            odds: `(?:${odds})`,
        }));
        await expect(plain).not.toContainText(shared.armour_stops);
    });
});
