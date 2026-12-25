/**
 * A spec waits for the server's answer to a post before it checks the page.
 *
 * The gate failed five specs at once under a loaded machine: an expectation
 * after Advance, a chosen move, a name's autosave or a Game Master's pools
 * found the page still waiting, with Advance disabled and the name "saving".
 * Nothing on the page was wrong. The expectation's five seconds had been
 * covering the server's round trip as well as the repaint, and a stalled
 * server missed them. ``untilAnswered`` (e2e/answered.js) waits for the
 * answer first, so the expectation after it times the page alone. On the
 * adventure dashboard ``untilPainted`` and ``chooseAndPaint``
 * (e2e/expedition.js) wrap it and wait for the page's paint as well, so a
 * line through either counts as waited for.
 *
 * The first test slows the answer to Advance past an expectation's timeout
 * and plays a turn through the helper: it passes only if the helper waits for
 * the answer. The second does the same for a post the spec aborts
 * (``untilAborted``, issue #376). The third reads e2e/ for the
 * actions it can recognise without running them: a click on Advance or on a turn's confirm, which always post,
 * and a blur, which posts whenever the field autosaves. A blur that posts
 * nothing, or whose answer the spec holds back on purpose, says so on its
 * line or the one above with "no answer awaited:" and the reason.
 * The fourth finds a spec that aborts a request and waits for no failure.
 *
 * What the reading does not catch, because which control posts is the
 * page's business and not visible in a spec's text: a click on any other
 * button that posts (a roll, an attach, Spend Luck), a check or select on an
 * autosaving control, an Enter or Tab press that commits a field, a fill the
 * page saves as it is typed, and any of these written through a variable,
 * such as ``advance.click()``. Nor does it catch Advance or a turn's confirm
 * reached by role or text (``getByRole('button', { name: 'Advance' })``), a
 * ``keyboard.press('Enter')`` on a focused confirm, or a blur sent with
 * ``dispatchEvent('blur')``. Those were converted by running the suite with
 * every POST traced to the action that sent it (F1); a new one is caught only
 * in review, or by the gate when a loaded machine makes it fail.
 */

const fs = require('fs');
const path = require('path');
const { test, expect, createBattleViaSetup, advanceTurn, POSTS, untilAborted } = require('./fixtures');
const { uniqueName } = require('./unique-name');

// Longer than Playwright's default expectation timeout (5s), which the
// config leaves as it is.
const SLOW_ANSWER_MS = 6000;

// Actions that post, written without the helper that waits for the answer.
const UNANSWERED_POSTS = [
    /\.click\(\s*['"]#advance-turn['"]/,
    /['"]#advance-turn['"]\s*\)\s*\.click\(/,
    /\.click\(\s*['"][^'"]*\.turn-confirm['"]/,
    /\.turn-confirm['"]\s*\)\s*\.click\(/,
    /\.blur\(\)/,
];
const ANSWERED = /until(?:Answered|Painted)\(|chooseAndPaint\(/;
const EXCUSED = /\/\/ no answer awaited: \S/;
// A request the spec aborts, and what waits for the browser to fail it.
const ABORTS = /\.abort\(/;
const ABORT_AWAITED = /untilAborted\(/;
const ABORT_EXCUSED = /\/\/ no abort awaited: \S/;
// The helpers themselves, and this file, which names the patterns.
const HELPER_FILES = ['answered.js', path.basename(__filename)];

const HELPER_RULE = 'post through untilAnswered, advanceTurn or confirmTurn '
    + '(e2e/answered.js), which wait for the server to answer, or on the adventure '
    + 'dashboard through untilPainted or chooseAndPaint (e2e/expedition.js), which '
    + 'also wait for the page to paint it; a blur that posts '
    + 'nothing says "// no answer awaited: <why>" on its line or the one above';

const ABORT_RULE = 'a spec that aborts a request waits for the browser to fail it, '
    + 'through untilAborted (e2e/answered.js); one that looks for nothing the '
    + 'failure does says "// no abort awaited: <why>" on the '
    + 'line above';

/** Every line of the specs, with its file's text and the line above it. */
function specLines() {
    return fs.readdirSync(__dirname)
        .filter((file) => file.endsWith('.js') && !HELPER_FILES.includes(file))
        .flatMap((file) => {
            const text = fs.readFileSync(path.join(__dirname, file), 'utf8');
            const lines = text.split('\n');
            return lines.map((line, index) => ({
                text, line, above: lines[index - 1] || '', at: `${file}:${index + 1}`,
            }));
        });
}

const named = ({ at, line }) => `${at}: ${line.trim()}`;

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

        await advanceTurn(adminPage);

        await expect(adminPage.locator('.turn-group[data-turn="1"]')).toBeVisible();
        await expect(adminPage.locator('#battle-turn')).toHaveText('1');
    });

    test('a post the browser is slow to fail is waited for too', async ({ authenticatedPage: page }) => {
        await page.goto('/tarmar/gm/');
        await page.route(`**${POSTS.turn}`, async (route) => {
            await new Promise((resolve) => setTimeout(resolve, SLOW_ANSWER_MS));
            await route.abort('failed');
        });
        await page.fill('#user-input', 'I knock on the gate');

        await untilAborted(page, POSTS.turn, () => page.click('#send-btn'));

        await expect(page.locator('.notice').getByRole('button', { name: 'Retry' })).toBeVisible();
    });

    test('no e2e file posts but through the helpers', () => {
        const offenders = specLines()
            .filter(({ line }) => UNANSWERED_POSTS.some((pattern) => pattern.test(line)))
            .filter(({ line, above }) => !ANSWERED.test(line)
                && !EXCUSED.test(line) && !EXCUSED.test(above))
            .map(named);

        expect(offenders, HELPER_RULE).toEqual([]);
    });

    test('no e2e file aborts a request without waiting for the browser to fail it', () => {
        const offenders = specLines()
            .filter(({ line }) => ABORTS.test(line))
            .filter(({ text, above }) => !ABORT_AWAITED.test(text) && !ABORT_EXCUSED.test(above))
            .map(named);

        expect(offenders, ABORT_RULE).toEqual([]);
    });
});
