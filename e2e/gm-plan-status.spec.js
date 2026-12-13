/**
 * E2E: the working line moves from reading to deciding as the plan begins
 * (tarmar-studio #251).
 *
 * Most of a turn's planning wait is the model reading the conversation
 * before it writes a word of its plan, so the line said the same thing for
 * the whole of it. The server now tells the page when the plan's first token
 * arrives, and the line says so until the turn's next status replaces it.
 *
 * This plays a real turn through the dev server against the fake Ollama
 * (e2e/fake-ollama.js), whose plan for a message saying "weigh it up" waits
 * before its first token and again after it. The words are the configured
 * [turn_status] sentences of config/gm-refusals.toml, read through
 * e2e/refusals.js, never typed here.
 *
 * The spec signs in as its own user, named for the worker and the repeat, so
 * a turn it starts never holds up another spec's account (issue #889).
 */

const { test, expect, loginAs } = require('./fixtures');
const { runDjangoShell } = require('./django');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');
const { refusal } = require('./refusals');
const { MARKER_PAUSE_MS } = require('./fake-ollama-pauses');

/**
 * What a loaded machine may add to the fake's pauses before the page shows
 * the next thing: the dev server's own work around each model call.
 */
const SERVER_SLACK_MS = 20000;

/** This worker's and this repeat's own account (issue #889). */
const watcherFor = (testInfo) => specAccount('planwatcher', 'planwatcher-pass-251', testInfo);
let WATCHER;

test.describe.configure({ mode: 'serial' });

test.describe('Turn chat — while the plan is read and then decided', () => {
    test.beforeEach(({}, testInfo) => {
        WATCHER = watcherFor(testInfo);
        runDjangoShell(`
from django.contrib.auth import get_user_model
from gm.models import GMSession
user, _created = get_user_model().objects.get_or_create(username=${JSON.stringify(WATCHER.username)})
user.set_password(${JSON.stringify(WATCHER.password)})
user.save()
GMSession.objects.filter(user=user).delete()
`);
    });

    test.afterAll(({}, testInfo) => {
        runDjangoShell(deleteSpecAccountsScript([watcherFor(testInfo)]));
    });

    test('the line says reading, then deciding, before the narration lands', async ({ page }) => {
        // The fake holds the plan twice, and each wait below has its slack.
        test.setTimeout(2 * MARKER_PAUSE_MS + 4 * SERVER_SLACK_MS);
        const reading = refusal('gm', 'turn_status', 'reading');
        const deciding = refusal('gm', 'turn_status', 'deciding');
        const narration = 'The crypt is quiet, and nothing stirs.';

        await loginAs(page, WATCHER);
        await page.goto('/tarmar/gm/');
        await page.fill('#user-input', 'Weigh it up before you answer');
        await page.click('#send-btn');

        const status = page.locator('#gm-status');
        const messages = page.locator('.chat-messages');
        await expect(status).toContainText(reading, { timeout: SERVER_SLACK_MS });
        await expect(status).not.toContainText(deciding);

        // The fake holds the rest of the plan after its first token, so no
        // narration can have arrived while the line says deciding.
        await expect(status).toContainText(deciding, { timeout: MARKER_PAUSE_MS + SERVER_SLACK_MS });
        await expect(messages).not.toContainText(narration);

        await expect(messages).toContainText(narration, { timeout: MARKER_PAUSE_MS + SERVER_SLACK_MS });
        await expect(status).toBeHidden({ timeout: SERVER_SLACK_MS });
    });
});
