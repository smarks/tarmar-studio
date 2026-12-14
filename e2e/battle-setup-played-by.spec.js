/**
 * Who plays each figure, chosen on the setup page (tarmar-studio #338).
 *
 * Every roster line but an open place carries a "Played by" menu of what
 * that line is offered, saved as it is chosen by the page's own autosave.
 * Only a browser proves the whole path a player takes: choose from the
 * menus, see the choices still there after a reload (they are the draft's
 * state, not the page's), begin, and find the battle page's players panel
 * saying the same thing and the turn waiting on the figure kept by hand.
 * Every expected word is read from the configuration, never typed here.
 */

const { test, expect, advanceTurn, chooseLinePlayer, linePlayers } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { battleWord } = require('./rulings');
const { waitingOn } = require('./battle-turn');

/** ``text`` with its first letter capitalised, as Django's capfirst does. */
const capitalised = (text) => text.charAt(0).toUpperCase() + text.slice(1);

/**
 * Roster line ``index``'s "Played by" menu on the setup page.
 * @param {import('@playwright/test').Page} page
 * @param {number} index
 * @returns {import('@playwright/test').Locator}
 */
function playedBy(page, index) {
    return page.locator(`[data-field="${linePlayers().key}-${index}"] select`);
}

test.describe('Played by, on the setup page', () => {
    test('a player gives one figure to themself and one to the AI, and the battle keeps it', async ({ authenticatedPage: page }) => {
        const players = linePlayers();
        await page.goto('/tarmar/battles/');
        await page.click('.battle-list-masthead button[type="submit"]');
        await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);
        for (const nth of [0, 1]) {
            await page.locator('.setup-fighter-grid form button').nth(nth).click();
            await page.waitForURL(/\/setup\/\d+\/$/);
        }
        await page.click(`button:has-text(${JSON.stringify(battleWord('battle_setup', 'add_open_place'))})`);
        await page.waitForURL(/\/setup\/\d+\/$/);

        // A generated fighter goes to the AI or to whoever runs the battle,
        // and its menu is named for its line, with a (?) of its own.
        const first = playedBy(page, 0);
        const firstName = (await page.locator('.muster-entry .muster-name').first().textContent()).trim();
        await expect(page.getByRole('combobox', {
            name: battleWord('battle_setup', 'entry_player_label', {
                entry: battleWord('battle_setup', 'entry_numbered', { number: 1, name: firstName }),
            }),
            exact: true,
        })).toHaveCount(1);
        await expect(first.locator('option')).toHaveText([
            capitalised(battleWord('control', 'ai_owner')),
            capitalised(battleWord('control', 'you')),
        ]);
        await expect(first).toHaveValue(players.ai);
        await expect(page.locator('details.help[data-help="played_by"]')).toHaveCount(2);
        // An open place is played by whoever takes it: no menu, a sentence.
        await expect(playedBy(page, 2)).toHaveCount(0);
        await expect(page.locator('.muster-player-open'))
            .toHaveText(battleWord('battle_setup', 'open_place_player'));

        await chooseLinePlayer(page, 0, players.runner);
        await chooseLinePlayer(page, 1, players.ai);

        // The choices are the draft's: a reload draws them again.
        await page.reload();
        await expect(playedBy(page, 0)).toHaveValue(players.runner);
        await expect(playedBy(page, 1)).toHaveValue(players.ai);

        // Remove the open place so the battle begins at once, then begin.
        // Removing asks first; the question's own Remove confirms it.
        const remove = { name: battleWord('battle_setup', 'remove_button'), exact: true };
        await page.locator('.muster-entry').nth(2).getByRole('button', remove).click();
        await page.locator('.notice-confirm').getByRole('button', remove).click();
        await expect(page.locator('.muster-entry')).toHaveCount(2);
        await expect(playedBy(page, 0)).toHaveValue(players.runner);
        await page.fill('input[name="name"]', uniqueName('E2E Played by'));
        await page.click('.setup-begin');
        await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);

        // The players panel says the same: the first figure is the
        // player's, the second the AI's.
        const disclosure = page.locator('#battle-control .control-combatants-disclosure');
        if (!await disclosure.evaluate((node) => node.open)) {
            await disclosure.locator('summary').click();
        }
        const rows = page.locator('#battle-control .control-combatant');
        await expect(rows).toHaveCount(2);
        await expect(rows.nth(0).locator('select[name="control_mode"]')).toHaveValue('manual');
        await expect(rows.nth(1).locator('select[name="control_mode"]')).toHaveValue('automatic');
        await expect(page.locator('#battle-control .control-count'))
            .toHaveText(battleWord('control', 'waiting_count', { count: 1, total: 2 }));

        // And the turn waits on the player's figure.
        const mine = (await rows.nth(0).locator('.control-combatant-name').textContent()).trim();
        await advanceTurn(page);
        await expect(page.locator('#advance-turn')).toHaveText(waitingOn(mine));
        await expect(page.locator('#advance-turn')).toBeDisabled();
    });
});
