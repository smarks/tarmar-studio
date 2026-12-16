/**
 * A finished battle says who is down in words (#366).
 *
 * Spencer, at the end of battle 26: "If the battle's over, how come neither
 * icon shows complete red?" The loser's own runaway spell had knocked them
 * unconscious with most of their gauges left. The roster card and the token on
 * the board now say "Unconscious" or "Dead", and the count of figures the
 * battle waits for a person on goes once it waits for nobody.
 */

const { test, expect, advanceTurn } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { battleWord } = require('./rulings');
const { rosterCard } = require('./battle-turn');
const { seedRunawayEnding } = require('./runaway-ending');

/** The configured word for a figure's state, as a card and a token print it. */
const stateWord = (state) => {
    const word = battleWord('figure_state', state);
    return word[0].toUpperCase() + word.slice(1);
};

/**
 * What the card and the token of the figure that fell say, and what the
 * winner's do not.
 * @param {import('@playwright/test').Page} page
 * @param {{winner: string, loser: string, pools: string[]}} fight
 */
async function expectLoserDownInWords(page, { winner, loser, pools }) {
    const card = rosterCard(page, loser);
    await expect(card.locator('.combatant-status')).toHaveText(stateWord('unconscious'));
    for (const gauge of pools) { await expect(card).toContainText(gauge); }
    await expect(rosterCard(page, winner).locator('.combatant-status'))
        .not.toHaveText(stateWord('unconscious'));
    // One token says it: the one that carries the loser's card's figure.
    const words = page.locator('#battle-arena .arena-state');
    await expect(words).toHaveText([stateWord('unconscious')]);
    const fallen = await card.getAttribute('data-combatant');
    await expect(page.locator(`.arena-combatant[data-combatant="${fallen}"] .arena-state`))
        .toBeVisible();
}

test('a figure down with its gauges long says so on its card and its token, live and on reload', async ({ adminPage: page }) => {
    const fight = seedRunawayEnding(uniqueName('Runaway ending'));
    await page.goto(`/tarmar/battles/${fight.battle}/`);
    await expect(page.locator('#battle-arena .arena-state')).toHaveCount(0);
    const waits = page.locator('#battle-players-lede');
    await expect(waits).toBeVisible();

    await advanceTurn(page);
    await expect(page.locator('#advance-turn')).toHaveText(battleWord('control', 'battle_over'));
    await expectLoserDownInWords(page, fight);
    await expect(waits).toBeHidden();

    await page.reload();
    await expectLoserDownInWords(page, fight);
    await expect(waits).toBeHidden();
});

test('the Game Master\'s Battle tab says it too', async ({ adminPage: page }) => {
    const fight = seedRunawayEnding(uniqueName('Runaway ending in a session'));
    await page.goto(`/tarmar/gm/?session=${fight.session}`);
    await page.click('#gm-panel-tab-battle');
    await advanceTurn(page);
    await expectLoserDownInWords(page, fight);
    await page.reload();
    await expectLoserDownInWords(page, fight);
});
