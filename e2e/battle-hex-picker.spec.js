/**
 * The hex picker (#819, #866), in a real browser, on tarmar-engine 0.9.10.
 *
 * An option that places the figure (MOVE, DODGE, DROP, an engaged Shift, a
 * DISENGAGE) carries the hexes the engine would take for it. Selecting it
 * draws those hexes on the board as buttons; the hex picked is marked and
 * sent with the choice, and the engine moves the figure there. Since
 * tarmar-engine #97 each hex is named by how far and which way it lies from
 * the figure, never by its coordinates.
 */

const {
    test, expect, escaped, confirmTurn, createBattleViaSetup, advanceTurn,
} = require('./fixtures');
const { readDjangoJson, runDjangoShell } = require('./django');
const { menuWords, menuLine } = require('./turn-menu');
const { uniqueName } = require('./unique-name');
const {
    awaited, battleIdFromUrl, firstManualTurn, holdGround, optionRow, secondFigureHolds,
} = require('./battle-turn');

/**
 * Where ``hex`` lies from the figure named ``name`` as the battle stands
 * saved, in the engine's own words for a far hex (tarmar-engine #97).
 *
 * @param {number} battleId
 * @param {string} name
 * @param {string} hex - "q,r", as a picker button's data-hex holds it
 * @returns {string} e.g. "2 hexes (1 east, 1 south-east)"
 */
function bearingFrom(battleId, name, hex) {
    const [q, r] = hex.split(',').map(Number);
    return readDjangoJson(`
import json
from tarmar_engine import hexes
from battle import profiles
from battle.models import Battle
battle = Battle.objects.get(pk=${battleId})
state = profiles.for_battle(battle).load(battle.state_json)
(figure,) = [each for each in state.combatants if each.name == ${JSON.stringify(name)}]
print("BEARING", json.dumps(hexes.bearing(figure.position, (${q}, ${r})).text))
`, 'BEARING');
}

/**
 * Store the battle's pending menu as a pause before tarmar-engine v0.9.31
 * stored it: no bearing beside the hexes, and the token hashed from that
 * shape. A battle parked on a player across the update holds such a menu.
 *
 * @param {number} battleId
 */
function storeMenuFromBeforeBearings(battleId) {
    runDjangoShell(`
from battle import turn_menu
from battle.models import Battle
from battle.services import MENU_TOKEN_KEY, menu_token
battle = Battle.objects.get(pk=${battleId})
pending = battle.pending_input_json
stored = [
    {key: value for key, value in entry.items() if key != turn_menu.DESTINATION_BEARINGS_KEY}
    for entry in pending["candidates"]
]
battle.pending_input_json = {**pending, "candidates": stored, MENU_TOKEN_KEY: menu_token(stored)}
battle.save(update_fields=["pending_input_json"])
`);
}

/**
 * Stand the battle's first figure behind the second, with the third engaging
 * it, and say which hexes a Shift may go to and which of them are beside the
 * second. The second faces away, so it does not engage the first, and only
 * the rule that a blow's Shift stays beside its target holds the first there
 * (tarmar-engine #132).
 *
 * @param {number} battleId
 * @returns {{attacker: string, target: string, shifts: string[], beside: string[]}}
 *     the names, and each hex as "q,r", in order
 */
function standBehind(battleId) {
    return readDjangoJson(`
import json
from tarmar_engine import hexes, movement
from battle.models import Battle
from battle.persistence import dump_state, load_state
battle = Battle.objects.get(pk=${battleId})
state = load_state(battle.state_json, battle.rules_profile)
attacker, target, third = state.combatants
attacker.q, attacker.r, attacker.facing = 0, 0, 0
target.q, target.r, target.facing = 1, 0, 0
third.q, third.r, third.facing = 0, -1, 5
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
shifts = sorted(movement.legal_destinations(state, attacker, "k"))
print("BEHIND", json.dumps({
    "attacker": attacker.name,
    "target": target.name,
    "shifts": [f"{q},{r}" for q, r in shifts],
    "beside": [
        f"{q},{r}" for q, r in shifts if hexes.distance((q, r), target.position) == 1
    ],
}))
`, 'BEHIND');
}

/** The hexes drawn as buttons on the board, as "q,r", in order. */
async function offeredHexes(page) {
    const marks = page.locator('#battle-arena .arena-destination');
    await expect(marks.first()).toBeVisible();
    return (await marks.evaluateAll((drawn) => drawn.map((mark) => mark.dataset.hex))).sort();
}

test.describe('The hex picker', () => {
    test('a blow from behind is offered only the hexes that keep it',
        async ({ adminPage }) => {
            await createBattleViaSetup(adminPage, {
                name: uniqueName('E2E HexFromBehind'),
                fighters: Array(3).fill('unarmoured duelist'),
                seed: 42,
                controlMode: 'manual',
            });
            const { attacker, target, shifts, beside } = standBehind(battleIdFromUrl(adminPage));
            // The board holds a hex that keeps the third figure engaged and
            // leaves the target, or this would prove nothing.
            expect(beside.length).toBeGreaterThan(0);
            expect(shifts.length).toBeGreaterThan(beside.length);

            const play = async (name) => {
                if (name !== attacker) {
                    await holdGround(adminPage);
                    return;
                }
                await optionRow(adminPage, 'DEFEND').click();
                expect(await offeredHexes(adminPage)).toEqual([...shifts].sort());
                await optionRow(adminPage, 'ATTACK').filter({ hasText: target }).click();
                expect(await offeredHexes(adminPage)).toEqual([...beside].sort());
                await adminPage.locator('#battle-arena .arena-destination').first().click();
                await confirmTurn(adminPage.locator('#turn-panel .turn-confirm'));
            };
            await advanceTurn(adminPage);
            let name = '';
            for (let figure = 0; figure < 3; figure += 1) {
                name = await awaited(adminPage, name);
                await play(name);
            }

            const turnOne = adminPage.locator('.turn-group[data-turn="1"]');
            await expect(turnOne).toBeVisible();
            const lines = (await turnOne.locator('.battle-event').allTextContents())
                .map((line) => line.replace(/\s+/g, ' ').trim());
            // The figure shifted, and its blow was struck at the enemy chosen.
            expect(lines.some((line) => line.startsWith(`${attacker} shifts`))).toBe(true);
            expect(lines.some((line) => line.startsWith(`${attacker} attacks ${target} `)))
                .toBe(true);
        });

    test('a player picks the hex a MOVE runs to', async ({ adminPage }) => {
        const mover = await firstManualTurn(adminPage, 'HexPicker');
        const arena = adminPage.locator('#battle-arena');
        await expect(arena.locator('.arena-destination')).toHaveCount(0);

        await optionRow(adminPage, 'MOVE').click();
        const hexes = arena.locator('.arena-destination');
        await expect(hexes.first()).toBeVisible();
        expect(await hexes.count()).toBeGreaterThan(6);
        const panel = adminPage.locator('#turn-panel');
        await expect(panel.locator('.turn-destination-line')).toContainText('marked hexes');

        // Two steps from the mover is a hex a run reaches without engaging.
        const picked = hexes.nth(Math.floor((await hexes.count()) / 2));
        const hex = await picked.getAttribute('data-hex');
        await picked.click();
        await expect(arena.locator('.arena-destination.is-chosen')).toHaveAttribute('data-hex', hex);
        const bearing = bearingFrom(battleIdFromUrl(adminPage), mover, hex);
        const { panel: panelWords } = menuWords();
        await expect(panel.locator('.turn-destination-line'))
            .toHaveText(menuLine(panelWords.moving_to, { bearing: escaped(bearing) }));
        await expect(picked)
            .toHaveAttribute('aria-label', menuLine(panelWords.move_hex, { bearing: escaped(bearing) }));

        await confirmTurn(panel.locator('.turn-confirm'));
        await expect(arena.locator('.arena-destination')).toHaveCount(0);
        // The second duelist holds its ground so the turn commits.
        await secondFigureHolds(adminPage, mover);

        const turnOne = adminPage.locator('.turn-group[data-turn="1"]');
        await expect(turnOne).toBeVisible();
        const lines = (await turnOne.locator('.battle-event').allTextContents())
            .map((line) => line.replace(/\s+/g, ' ').trim());
        // Since tarmar-engine 0.9.16 a counted move also says where it
        // ended, which since #97 is the picked hex's bearing from its start;
        // a route round an obstacle can run more hexes than that, so the
        // count is any number.
        expect(lines.some((line) => new RegExp(
            `^${mover} runs \\d+ hex(es)?, ending ${escaped(bearing)} of their start$`
        ).test(line))).toBe(true);
    });

    test('a menu stored before the bearings still names and takes its hexes',
        async ({ adminPage }) => {
            const mover = await firstManualTurn(adminPage, 'HexPickerStored');
            const battleId = battleIdFromUrl(adminPage);
            storeMenuFromBeforeBearings(battleId);
            await adminPage.reload();

            // The badges and the picker read what the server fills in.
            const move = optionRow(adminPage, 'MOVE');
            await expect(move.locator('.turn-option-letter')).toHaveText('a');
            await move.click();
            const arena = adminPage.locator('#battle-arena');
            const hexes = arena.locator('.arena-destination');
            await expect(hexes.first()).toBeVisible();
            const picked = hexes.nth(Math.floor((await hexes.count()) / 2));
            const hex = await picked.getAttribute('data-hex');
            await picked.click();
            const bearing = bearingFrom(battleId, mover, hex);
            const { panel: panelWords } = menuWords();
            const panel = adminPage.locator('#turn-panel');
            await expect(panel.locator('.turn-destination-line'))
                .toHaveText(menuLine(panelWords.moving_to, { bearing: escaped(bearing) }));
            await expect(picked)
                .toHaveAttribute('aria-label', menuLine(panelWords.move_hex, { bearing: escaped(bearing) }));

            // The choice is checked against the menu as stored, and taken.
            await confirmTurn(panel.locator('.turn-confirm'));
            await secondFigureHolds(adminPage, mover);
            const turnOne = adminPage.locator('.turn-group[data-turn="1"]');
            await expect(turnOne).toBeVisible();
            const lines = (await turnOne.locator('.battle-event').allTextContents())
                .map((line) => line.replace(/\s+/g, ' ').trim());
            expect(lines.some((line) => new RegExp(
                `^${mover} runs \\d+ hex(es)?, ending ${escaped(bearing)} of their start$`
            ).test(line))).toBe(true);
        });

    test('leaving the hex unpicked sends none', async ({ adminPage }) => {
        await firstManualTurn(adminPage, 'HexUnpicked');
        const arena = adminPage.locator('#battle-arena');
        const panel = adminPage.locator('#turn-panel');
        await optionRow(adminPage, 'MOVE').click();
        await arena.locator('.arena-destination').first().click();
        await expect(arena.locator('.is-chosen')).toHaveCount(1);
        await panel.locator('.turn-destination-clear').click();
        await expect(arena.locator('.is-chosen')).toHaveCount(0);
        await expect(panel.locator('.turn-destination-clear')).toHaveCount(0);
        // DODGE jogs to a hex too; a CHARGE goes at its target and takes none.
        await optionRow(adminPage, 'DODGE').click();
        await expect(arena.locator('.arena-destination').first()).toBeVisible();
        await optionRow(adminPage, 'CHARGE ATTACK').click();
        await expect(arena.locator('.arena-destination')).toHaveCount(0);
    });
});
