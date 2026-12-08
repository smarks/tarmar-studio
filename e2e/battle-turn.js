/**
 * Whose move a battle played by hand is waiting on.
 *
 * When a turn reaches a figure a person decides for, the Advance button
 * reads "Waiting on <name>'s move" until that figure's choice is confirmed.
 * A spec that plays several figures in one turn reads the name from there,
 * and must not read it again before the button has moved on from the figure
 * that has just chosen.
 */

const { expect } = require('@playwright/test');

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

module.exports = { awaited };
