/**
 * One setup page open in two tabs (tarmar-studio #349).
 *
 * The setup page names a roster line by its position. A tab drawn before
 * the other tab removed a line used to remove or change whichever line had
 * slid into that position. Only a browser shows the whole of it: two real
 * tabs on one draft, the stale one's Remove and "Played by" refused in the
 * configured words, the roster the other tab left standing untouched, and
 * the refused tab, reloaded, saving its change at the version it now draws.
 */

const { test, expect, chooseLinePlayer, linePlayers } = require('./fixtures');
const { battleWord } = require('./rulings');
const { refusal } = require('./refusals');

/**
 * The muster's names, in order.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>}
 */
async function musterNames(page) {
    return (await page.locator('.muster-entry .muster-name').allTextContents())
        .map((name) => name.trim());
}

/**
 * Press Remove on roster line ``index`` and confirm it in the app's panel.
 * @param {import('@playwright/test').Page} page
 * @param {number} index
 */
async function removeLine(page, index) {
    const remove = { name: battleWord('battle_setup', 'remove_button'), exact: true };
    await page.locator('.muster-entry').nth(index).getByRole('button', remove).click();
    await page.locator('.notice-confirm').getByRole('button', remove).click();
}

test.describe('Two tabs on one battle setup', () => {
    test('a tab drawn before the other removed a line changes nothing and says why', async ({ authenticatedPage: tabA }) => {
        await tabA.goto('/tarmar/battles/');
        await tabA.click('.battle-list-masthead button[type="submit"]');
        await tabA.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);
        const setupUrl = tabA.url();
        for (const nth of [0, 1, 2]) {
            await tabA.locator('.setup-fighter-grid form button').nth(nth).click();
            await tabA.waitForURL(setupUrl);
        }
        const [first, second, third] = await musterNames(tabA);

        // Tab B, the same draft, removes the first line.
        const tabB = await tabA.context().newPage();
        await tabB.goto(setupUrl);
        await removeLine(tabB, 0);
        await tabB.waitForURL(setupUrl);
        await expect(tabB.locator('.muster-entry')).toHaveCount(2);

        // Tab A still shows three lines and removes the second, which is
        // now the third figure's position. It is refused, and the page it
        // gets back is the roster as tab B left it.
        await expect(tabA.locator('.muster-entry')).toHaveCount(3);
        await removeLine(tabA, 1);
        await expect(tabA.locator('.setup-error'))
            .toHaveText(refusal('battle', 'services', 'roster_changed'));
        expect(await musterNames(tabA)).toEqual([second, third]);

        // Tab B adds a line; tab A, drawn before it, changes a "Played by"
        // menu. The autosave is refused in its own words, and nothing moves.
        await tabB.locator('.setup-fighter-grid form button').nth(0).click();
        await tabB.waitForURL(setupUrl);
        const menuField = tabA.locator(`[data-field="${linePlayers().key}-1"]`);
        await menuField.locator('select').selectOption(linePlayers().runner);
        await expect(menuField.locator('.autosave-error'))
            .toHaveText(refusal('battle', 'services', 'roster_changed_reload'));
        await tabB.reload();
        await expect(tabB.locator(`[data-field="${linePlayers().key}-1"] select`))
            .toHaveValue(linePlayers().ai);
        expect(await musterNames(tabB)).toEqual([second, third, first]);

        // Reloaded, tab A draws the roster at its new version, and the same
        // change saves.
        await tabA.reload();
        expect(await musterNames(tabA)).toEqual([second, third, first]);
        await chooseLinePlayer(tabA, 1, linePlayers().runner);
        await tabB.reload();
        await expect(tabB.locator(`[data-field="${linePlayers().key}-1"] select`))
            .toHaveValue(linePlayers().runner);
        await tabB.close();
    });
});
