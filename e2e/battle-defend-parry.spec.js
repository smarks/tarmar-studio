/**
 * A DEFEND counts the Weapon Parry skill, and the turn menu says so (#372),
 * in a real browser.
 *
 * Two duelists stand side by side, one with Weapon Parry and one without.
 * The first one's DEFEND line gives the whole bonus and its two parts, the
 * other's the plain bonus alone, and the turn's log gives the same numbers
 * when both defend.
 */

const { test, expect, createBattleViaSetup, escaped, advanceTurn, confirmTurn } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoShell } = require('./django');
const { menuWords, menuLine, sentencePattern } = require('./turn-menu');
const { awaited, battleIdFromUrl, optionRow } = require('./battle-turn');

/**
 * Stand the battle's two figures side by side, broadswords in hand, and give
 * the first Weapon Parry 2.
 *
 * @param {number} battleId
 * @returns {{parrier: string, other: string, whole: string, plain: string, parts: string}}
 *     the two names, what each one's DEFEND adds, and the first one's parts,
 *     all as the engine has them
 */
function standSideBySide(battleId) {
    const output = readDjangoShell(`
import json
from tarmar_engine import combat_math
from battle import profiles
from battle.engine import hexes
from battle.models import Battle
from battle.persistence import dump_state
from battle.services import _catalog_weapon
battle = Battle.objects.get(pk=${battleId})
state = profiles.for_battle(battle).load(battle.state_json)
parrier, other = state.combatants
parrier.position, other.position = (0, 0), (1, 0)
for fighter, foe in ((parrier, other), (other, parrier)):
    fighter.weapon = _catalog_weapon("broadsword")
    fighter.facing = hexes.direction_towards(fighter.position, foe.position)
parrier.weapon_parry_level = 2
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
print("SIDE", json.dumps({
    "parrier": parrier.name,
    "other": other.name,
    "whole": f"+{combat_math.defend_bonus(parrier)}",
    "plain": f"+{combat_math.defend_bonus(other)}",
    "parts": combat_math.defend_parts_text(parrier),
}))
`);
    return JSON.parse(output.split('SIDE ')[1]);
}

test.describe('The DEFEND line', () => {
    test('adds Weapon Parry and names both parts, as the log does', async ({ adminPage: page }) => {
        await createBattleViaSetup(page, {
            name: uniqueName('E2E Defend parry'),
            fighters: Array(2).fill('unarmoured duelist'),
            seed: 42,
            controlMode: 'manual',
        });
        const { parrier, other, whole, plain, parts } = standSideBySide(battleIdFromUrl(page));
        expect([whole, plain]).toEqual(['+6', '+4']);
        await page.reload();
        await advanceTurn(page);

        const { tarmar } = menuWords();
        const defend = (bonus) => sentencePattern(tarmar.defend, {
            bonus: escaped(bonus),
            guards: sentencePattern(tarmar.defend_guards),
        });
        const expected = {
            [parrier]: menuLine(tarmar.defend_parts, {
                line: defend(whole),
                parts: escaped(parts),
            }),
            [other]: new RegExp(`^\\s*${defend(plain)}\\s*$`),
        };
        const panel = page.locator('#turn-panel');
        const defendRow = optionRow(page, 'DEFEND');
        let previous = '';
        for (let turn = 0; turn < 2; turn += 1) {
            const fighter = await awaited(page, previous);
            expect(Object.keys(expected)).toContain(fighter);
            await expect(defendRow.locator('.turn-option-plain')).toHaveText(expected[fighter]);
            await defendRow.click();
            await confirmTurn(panel.locator('.turn-confirm'));
            previous = fighter;
        }

        await expect(page.locator('#battle-turn')).toHaveText('1');
        const lines = (await page.locator('.turn-group[data-turn="1"] .battle-event').allTextContents())
            .map((line) => line.replace(/\s+/g, ' ').trim());
        const defends = (name) => lines.find((line) => line.includes(`${name} defends`));
        expect(defends(parrier)).toContain(whole);
        expect(defends(parrier)).toContain(parts);
        expect(defends(other)).toContain(plain);
        expect(defends(other)).not.toContain('Weapon Parry');
    });
});
