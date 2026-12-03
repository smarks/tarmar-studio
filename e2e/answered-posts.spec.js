/**
 * A spec waits for the server's answer to a post before it checks the page.
 *
 * The gate failed five specs at once under a loaded machine: an expectation
 * after Advance, a chosen move, a name's autosave or a Game Master's pools
 * found the page still waiting, with Advance disabled and the name "saving".
 * Nothing on the page was wrong. The expectation's five seconds had been
 * covering the server's round trip as well as the repaint, and a stalled
 * server missed them. ``untilAnswered`` (e2e/fixtures.js) waits for the
 * answer first, so the expectation after it times the page alone.
 *
 * The first test slows the answer to Advance past an expectation's timeout
 * and plays a turn through the helper: it passes only if the helper waits for
 * the answer. The second keeps the battle pages' posts on the helpers.
 */

const fs = require('fs');
const path = require('path');
const { test, expect, createBattleViaSetup, advanceTurn } = require('./fixtures');
const { uniqueName } = require('./unique-name');

// Longer than Playwright's default expectation timeout (5s), which the
// config leaves as it is.
const SLOW_ANSWER_MS = 6000;

// Clicks that post a turn, written without the helper that waits for the
// answer. A click through a variable (``advance.click()``) is not seen here.
const UNANSWERED_TURN_CLICKS = [
    /\.click\(\s*['"]#advance-turn['"]/,
    /['"]#advance-turn['"]\s*\)\s*\.click\(/,
    /\.click\(\s*['"][^'"]*\.turn-confirm['"]/,
    /\.turn-confirm['"]\s*\)\s*\.click\(/,
];

const HELPER_RULE = 'press Advance with advanceTurn and confirm a move with '
    + 'confirmTurn (e2e/fixtures.js), which wait for the server to answer';

test.describe('Waiting for the answer to a post', () => {
    test('a turn whose answer is slower than an expectation still plays', async ({ adminPage }) => {
        await createBattleViaSetup(adminPage, {
            name: uniqueName('E2E Slow answer'),
            fighters: 2,
            seed: 42,
            controlMode: 'automatic',
        });
        await adminPage.route('**/advance/', async (route) => {
            await new Promise((resolve) => setTimeout(resolve, SLOW_ANSWER_MS));
            await route.continue();
        });

        const response = await advanceTurn(adminPage);

        expect(response.ok()).toBe(true);
        await expect(adminPage.locator('.turn-group[data-turn="1"]')).toBeVisible();
        await expect(adminPage.locator('#battle-turn')).toHaveText('1');
    });

    test('no e2e file posts a turn but through the helpers', () => {
        const directory = __dirname;
        const offenders = fs.readdirSync(directory)
            .filter((file) => file.endsWith('.js') && file !== 'fixtures.js'
                && file !== path.basename(__filename))
            .flatMap((file) => fs.readFileSync(path.join(directory, file), 'utf8')
                .split('\n')
                .map((line, index) => ({ line, at: `${file}:${index + 1}` }))
                .filter(({ line }) => UNANSWERED_TURN_CLICKS.some((pattern) => pattern.test(line)))
                .map(({ at, line }) => `${at}: ${line.trim()}`));

        expect(offenders, HELPER_RULE).toEqual([]);
    });
});
