/**
 * The hex picker (#819, #866), in a real browser, on tarmar-engine 0.9.10.
 *
 * An option that places the figure (MOVE, DODGE, DROP, an engaged Shift, a
 * DISENGAGE) carries the hexes the engine would take for it. Selecting it
 * draws those hexes on the board as buttons; the hex picked is marked and
 * sent with the choice, and the engine moves the figure there.
 */

const { test, expect, escaped, confirmTurn } = require('./fixtures');
const { menuWords, menuLine } = require('./turn-menu');
const {
    awaited, firstManualTurn, optionRow, secondFigureHolds,
} = require('./battle-turn');

test.describe('The hex picker', () => {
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
        const [q, r] = hex.split(',');
        await expect(panel.locator('.turn-destination-line'))
            .toHaveText(menuLine(menuWords().panel.moving_to, { hex: escaped(`(${q}, ${r})`) }));

        await confirmTurn(panel.locator('.turn-confirm'));
        await awaited(adminPage, mover);
        await expect(arena.locator('.arena-destination')).toHaveCount(0);
        // The second duelist holds its ground so the turn commits.
        await secondFigureHolds(adminPage, mover);

        const turnOne = adminPage.locator('.turn-group[data-turn="1"]');
        await expect(turnOne).toBeVisible();
        const lines = (await turnOne.locator('.battle-event').allTextContents())
            .map((line) => line.replace(/\s+/g, ' ').trim());
        // Since tarmar-engine 0.9.16 a counted move also says how far it
        // ended from where it began; a route round an obstacle can end
        // nearer than the hexes it ran, so that figure is any number.
        expect(lines.some((line) => new RegExp(
            `^${mover} runs \\d+ hex\\(es\\) to \\(${q}, ${r}\\), ending \\d+ hex\\(es\\) from its start$`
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
