/**
 * E2E: when the model's worker dies before any of the reply has come, the
 * AI-Game Master asks once more instead of showing an error (tarmar-studio
 * #408).
 *
 * Ollama answers 500 to a request its model's worker died under, reloads the
 * model, and serves the next request. Nothing of the reply has been shown by
 * then, so the turn sends it again within its own deadline. Only once: a
 * second death is the error it always was, and so is one that comes once the
 * reply has begun.
 *
 * These play real turns through the dev server against the fake Ollama
 * (e2e/fake-ollama.js), which fails the narration of a message saying "the
 * worker dies once", "the worker dies twice" or "the worker dies mid-reply",
 * and says at /fake/deaths how many narration requests each had and how many
 * of them it failed. Each message
 * carries a word of its own, so a message the fake has already failed in an
 * earlier test or run cannot answer for this one. The error's words are the
 * configured [views] server_error sentence of config/gm-refusals.toml, read
 * through e2e/refusals.js, never typed here.
 *
 * The spec signs in as its own user, named for the worker and the repeat, so
 * a turn it starts never holds up another spec's account (issue #889).
 */

const crypto = require('crypto');

const { test, expect, loginAs } = require('./fixtures');
const { runDjangoShell } = require('./django');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');
const { freshGmPlayersScript } = require('./gm-session');
const { refusal } = require('./refusals');
const { SERVER_SLACK_MS } = require('./fake-ollama-pauses');
const { fakeOllamaOrigin } = require('./fake-ollama-port');

/** The fake's narration, its first words, and the error a failed turn shows. */
const NARRATION = 'The crypt is quiet, and nothing stirs.';
const FIRST_WORDS = 'The fake Game Master considers it.';
const SERVER_ERROR = refusal('gm', 'views', 'server_error');

/** This worker's and this repeat's own account (issue #889). */
const playerFor = (testInfo) => specAccount('workerdied', 'workerdied-pass-408', testInfo);
let PLAYER;

/** The narration requests the message carrying ``word`` had, and how many failed. */
async function deathsFor(request, word) {
    const response = await request.get(`${fakeOllamaOrigin}/fake/deaths`);
    expect(response.ok()).toBe(true);
    const deaths = await response.json();
    const mine = Object.entries(deaths).filter(([message]) => message.includes(word));
    expect(mine).toHaveLength(1);
    return mine[0][1];
}

/** Send ``message``, and wait until the turn has ended in ``outcome``. */
async function playTurn(page, message, outcome) {
    await loginAs(page, PLAYER);
    await page.goto('/tarmar/gm/');
    await page.fill('#user-input', message);
    await page.click('#send-btn');
    await expect(outcome(page)).toBeVisible({ timeout: SERVER_SLACK_MS });
    await expect(page.locator('#gm-status')).toBeHidden({ timeout: SERVER_SLACK_MS });
}

/** The narration, as the chat shows it. */
const narrationShown = (page) => page.locator('.chat-messages').getByText(NARRATION);
/** The error a failed turn shows. */
const errorShown = (page) => page.getByRole('alert').filter({ hasText: SERVER_ERROR });

/** How many times ``text`` appears in the chat. */
async function timesShown(page, text) {
    const shown = await page.locator('.chat-messages').innerText();
    return shown.split(text).length - 1;
}

test.describe.configure({ mode: 'serial' });

test.describe('Turn chat — the model worker dies under a request', () => {
    test.beforeEach(({}, testInfo) => {
        PLAYER = playerFor(testInfo);
        runDjangoShell(freshGmPlayersScript([PLAYER]));
    });

    test.afterAll(({}, testInfo) => {
        runDjangoShell(deleteSpecAccountsScript([playerFor(testInfo)]));
    });

    test('a death before the reply is asked again, and the reply comes once', async ({ page, request }) => {
        test.setTimeout(4 * SERVER_SLACK_MS);
        const word = crypto.randomUUID();

        await playTurn(page, `Tell me about the crypt; the worker dies once ${word}`, narrationShown);

        expect(await deathsFor(request, word)).toEqual({ requests: 2, failed: 1 });
        await expect(page.getByRole('alert')).toHaveCount(0);
        expect(await timesShown(page, NARRATION)).toBe(1);
        expect(await timesShown(page, FIRST_WORDS)).toBe(1);
    });

    test('a second death is the error, and nothing more is sent', async ({ page, request }) => {
        test.setTimeout(4 * SERVER_SLACK_MS);
        const word = crypto.randomUUID();

        await playTurn(page, `Tell me about the crypt; the worker dies twice ${word}`, errorShown);

        expect(await timesShown(page, NARRATION)).toBe(0);
        expect(await deathsFor(request, word)).toEqual({ requests: 2, failed: 2 });
    });

    test('a death once the reply has begun is the error, and is not sent again', async ({ page, request }) => {
        test.setTimeout(4 * SERVER_SLACK_MS);
        const word = crypto.randomUUID();

        await playTurn(page, `Tell me about the crypt; the worker dies mid-reply ${word}`, errorShown);

        // The death came as a line after the 200, never as a status, and the
        // narration's first request was its only one.
        expect(await deathsFor(request, word)).toEqual({ requests: 1, failed: 0 });
        expect(await timesShown(page, NARRATION)).toBe(0);
    });
});
