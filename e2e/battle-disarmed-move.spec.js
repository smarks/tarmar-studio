/**
 * A seated figure with no weapon in hand goes for the weapon on the ground
 * (tarmar-engine 0.9.29, engine #115).
 *
 * Since that engine the MOVE and the DODGE of a disarmed figure name no
 * enemy to close on: the move is the option's own hex, the one a weapon
 * lying on the ground can be picked up from. The server put the player's
 * hex in its place, which is no hex when none was picked, so the figure
 * stood where it was while the menu read "toward the nearest enemy". Here a
 * Game Master plays a disarmed figure by hand, picks MOVE and no hex, reads
 * a line that names the Broadsword, and sees the figure run to it.
 */

const { test, expect, createBattleViaSetup, escaped, advanceTurn, confirmTurn } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { menuWords, sentencePattern, menuLine } = require('./turn-menu');

/** The hex the engine's own move makes for: beside the Broadsword. */
const PICK_UP_FROM = '(-3, 0)';

/**
 * Stand the first figure bare-handed at the centre, lay a Broadsword four
 * hexes west of it, and stand the other east of it in plate, sword in hand:
 * an armed enemy the first may not take into hand-to-hand. The plate holds
 * the foe to a walk of one hex, so the disarmed figure chooses with nobody
 * beside it whichever of them the initiative dice put first.
 *
 * @param {number} battleId
 * @returns {{disarmed: string, foe: string}} the two figures' names
 */
function disarmTheFirstFigure(battleId) {
    return readDjangoJson(`
import json
from battle import profiles
from battle.engine.state import GroundWeapon, WeaponState
from battle.models import Battle
from battle.persistence import dump_state
from battle.services import _catalog_weapon
battle = Battle.objects.get(pk=${battleId})
state = profiles.for_battle(battle).load(battle.state_json)
disarmed, foe = state.combatants
disarmed.position, foe.position = (0, 0), (5, 0)
disarmed.weapon, disarmed.spare_weapons = WeaponState(), []
disarmed.move_jog, disarmed.move_run = 6, 10
foe.weapon, foe.spare_weapons = _catalog_weapon("broadsword"), []
foe.armour_tier, foe.stops = "Heavy", 6
foe.move_walk, foe.move_jog, foe.move_run, foe.move_sprint = 1, 1, 0, 0
state.ground_weapons.append(GroundWeapon(q=-4, r=0, weapon=_catalog_weapon("broadsword")))
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
print("BOARD", json.dumps({"disarmed": disarmed.name, "foe": foe.name}))
`, 'BOARD');
}

/**
 * The awaited figure's name, once the turn waits on someone other than
 * ``previous``.
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} previous - the figure that has just chosen, or ''
 * @returns {Promise<string>}
 */
async function awaited(page, previous) {
    const button = page.locator('#advance-turn');
    if (previous) {
        await expect(button).not.toHaveText(`Waiting on ${previous}'s move`);
    }
    await expect(button).toHaveText(/^Waiting on .+'s move$/);
    return (await button.textContent()).replace('Waiting on ', '').replace("'s move", '').trim();
}

test.describe('A figure with no weapon in hand', () => {
    test('runs for the weapon on the ground when MOVE is picked with no hex', async ({ adminPage: page }) => {
        await createBattleViaSetup(page, {
            name: uniqueName('E2E Disarmed'),
            fighters: ['unarmoured duelist', 'unarmoured duelist'],
            seed: 42,
            controlMode: 'manual',
        });
        const battleId = Number(new URL(page.url()).pathname.match(/battles\/(\d+)\//)[1]);
        const { disarmed, foe } = disarmTheFirstFigure(battleId);
        await page.reload();
        await advanceTurn(page);

        const panel = page.locator('#turn-panel');
        const row = (name) => panel.locator('.turn-option').filter({
            has: page.locator('.turn-option-name', { hasText: new RegExp(`^${escaped(name)}$`) }),
        });
        const { tarmar } = menuWords();
        const broadsword = sentencePattern(tarmar.weapon_on_the_ground, { weapon: 'Broadsword' });

        let previous = '';
        for (let chooser = 0; chooser < 2; chooser += 1) {
            const figure = await awaited(page, previous);
            if (figure === disarmed) {
                // The lines say where the engine's own move goes.
                await expect(row('MOVE').locator('.turn-option-plain'))
                    .toHaveText(menuLine(tarmar.run, { hexes: '\\d+', aimed: broadsword }));
                await expect(row('DODGE').locator('.turn-option-plain'))
                    .toHaveText(new RegExp(`${broadsword}$`));
                // MOVE, and no hex picked on the board.
                await row('MOVE').click();
                await expect(page.locator('#battle-arena .arena-destination').first()).toBeVisible();
                await expect(page.locator('#battle-arena .arena-destination.is-chosen')).toHaveCount(0);
            } else {
                expect(figure).toBe(foe);
                await row('DODGE').click();
            }
            await confirmTurn(panel.locator('.turn-confirm'));
            previous = figure;
        }

        await expect(page.locator('#battle-turn')).toHaveText('1');
        const lines = (await page.locator('.turn-group[data-turn="1"] .battle-event').allTextContents())
            .map((line) => line.replace(/\s+/g, ' ').trim());
        expect(lines).toContain(
            `${disarmed} runs 3 hex(es) to ${PICK_UP_FROM}, ending 3 hex(es) from its start`
        );
    });
});
