/**
 * A blow only a critical gets through says so on the turn menu (issue #307).
 *
 * A dagger's 1d6 against plate that stops 6 can never pass 0 on an ordinary
 * hit, yet the menu read "1d6 less 6 armour (about 2 a hit)": the average is
 * all a natural 20's critical, whose dice are rolled twice or three times,
 * and nothing on the line said so. Here a Game Master plays a figure with a
 * dagger beside a foe in plate, and its ATTACK line says the average comes
 * only on a natural 20.
 */

const { test, expect, createBattleViaSetup, escaped, advanceTurn } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { menuWords, sentencePattern, menuLine } = require('./turn-menu');

/** The hits the foe's plate stops: the most a dagger's one die can roll. */
const PLATE_STOPS = 6;

/**
 * Stand the first figure at the centre with a dagger and no bonus to its
 * damage, so its blow is the dagger's one die, and the other beside it in
 * plate, played by the AI and unable to walk off.
 *
 * @param {number} battleId
 * @returns {{stabber: string, plated: string}} the two figures' names
 */
function daggerAgainstPlate(battleId) {
    return readDjangoJson(`
import json
from battle import control, profiles
from battle.engine import hexes
from battle.models import Battle
from battle.persistence import dump_state
from battle.services import _catalog_weapon, set_combatant_control_mode
battle = Battle.objects.get(pk=${battleId})
state = profiles.for_battle(battle).load(battle.state_json)
stabber, plated = state.combatants
stabber.position, plated.position = (0, 0), (1, 0)
stabber.weapon, stabber.spare_weapons = _catalog_weapon("dagger"), []
stabber.strength, stabber.dexterity = 13, 12
stabber.facing = hexes.direction_towards(stabber.position, plated.position)
plated.armour_tier, plated.stops = "Heavy", ${PLATE_STOPS}
plated.facing = hexes.direction_towards(plated.position, stabber.position)
plated.move_walk = plated.move_jog = plated.move_run = plated.move_sprint = 0
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
set_combatant_control_mode(battle.pk, plated.combatant_id, control.AUTOMATIC)
print("BOARD", json.dumps({"stabber": stabber.name, "plated": plated.name}))
`, 'BOARD');
}

test.describe('A blow only a critical gets through', () => {
    test('reads its average as coming only on a natural 20', async ({ adminPage: page }) => {
        await createBattleViaSetup(page, {
            name: uniqueName('E2E Critical only'),
            fighters: ['unarmoured duelist', 'unarmoured duelist'],
            seed: 42,
            controlMode: 'manual',
        });
        const battleId = Number(new URL(page.url()).pathname.match(/battles\/(\d+)\//)[1]);
        const { stabber, plated } = daggerAgainstPlate(battleId);
        await page.reload();
        await advanceTurn(page);
        await expect(page.locator('#advance-turn')).toHaveText(`Waiting on ${stabber}'s move`);

        const attack = page.locator('#turn-panel .turn-option').filter({
            has: page.locator('.turn-option-name', { hasText: /^ATTACK$/ }),
        });
        await expect(attack).toHaveCount(1);
        // The configured words: an attack at the foe with the dagger, and the
        // odds sentence of a blow whose ordinary hits the armour stops.
        const { shared, tarmar } = menuWords();
        const average = `(?:${sentencePattern(shared.about, { damage: '\\d+' })}`
            + `|${sentencePattern(shared.under_one)})`;
        await expect(attack.locator('.turn-option-plain')).toHaveText(menuLine(shared.with_odds, {
            line: sentencePattern(shared.attack, {
                aimed: escaped(plated),
                weapon: sentencePattern(shared.the_weapon, { weapon: 'Dagger' }),
            }),
            odds: sentencePattern(tarmar.odds_armoured_natural_only, {
                faces: '\\d+', sides: '20', dice: '1d6', stops: String(PLATE_STOPS), average,
            }),
        }));
    });
});
