/**
 * E2E: a narration cut off at its reply cap says so, and the notice stays
 * (tarmar-studio #251).
 *
 * The server caps each narration at GM_NARRATE_NUM_PREDICT tokens. A reply
 * Ollama ends there, with done_reason "length", is kept, and the player is
 * told it was cut off: in the reply as the turn ends, and in the session's
 * own history, so the notice is still there after a reload rather than going
 * away on a timer.
 *
 * This plays a real turn through the dev server against the fake Ollama
 * (e2e/fake-ollama.js), which ends the narration of a message saying "run on
 * and on" with done_reason "length". The words are the configured
 * [views] narration_cut sentence of config/gm-refusals.toml, read through
 * e2e/refusals.js, never typed here.
 *
 * The spec signs in as its own user, named for the worker and the repeat, so
 * a turn it starts never holds up another spec's account (issue #889).
 */

const { test, expect, loginAs } = require('./fixtures');
const { runDjangoShell } = require('./django');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');
const { refusal } = require('./refusals');
const { SERVER_SLACK_MS } = require('./fake-ollama-pauses');

/** The fake's narration, and the notice a cut one carries. */
const NARRATION = 'The crypt is quiet, and nothing stirs.';
const CUT_OFF = refusal('gm', 'views', 'narration_cut');
/**
 * The cut narration's two options, and "Something else…" for its third: the
 * fake ends its list that way until #341 is fixed (see e2e/fake-ollama.js).
 */
const CHOICE_BUTTONS = 3;

/** This worker's and this repeat's own account (issue #889). */
const readerFor = (testInfo) => specAccount('cutreader', 'cutreader-pass-251', testInfo);
let READER;

test.describe.configure({ mode: 'serial' });

test.describe('Turn chat — a narration cut off at its length limit', () => {
    test.beforeEach(({}, testInfo) => {
        READER = readerFor(testInfo);
        runDjangoShell(`
from django.contrib.auth import get_user_model
from gm.models import GMSession
user, _created = get_user_model().objects.get_or_create(username=${JSON.stringify(READER.username)})
user.set_password(${JSON.stringify(READER.password)})
user.save()
GMSession.objects.filter(user=user).delete()
`);
    });

    test.afterAll(({}, testInfo) => {
        runDjangoShell(deleteSpecAccountsScript([readerFor(testInfo)]));
    });

    test('the reply is kept with its choices and the player is told, live and after a reload', async ({ page }) => {
        // The turn, then the reload, each with its slack.
        test.setTimeout(4 * SERVER_SLACK_MS);

        await loginAs(page, READER);
        await page.goto('/tarmar/gm/');
        await page.fill('#user-input', 'Tell me about the crypt, and run on and on');
        await page.click('#send-btn');

        const messages = page.locator('.chat-messages');
        await expect(messages).toContainText(NARRATION, { timeout: SERVER_SLACK_MS });
        const live = page.locator('.message.assistant .grounding-notice');
        await expect(live).toContainText(CUT_OFF, { timeout: SERVER_SLACK_MS });
        await expect(page.locator('#gm-status')).toBeHidden({ timeout: SERVER_SLACK_MS });
        const choices = page.locator('.message.assistant:not(.notice) .choice-bar .choice-btn');
        await expect(choices).toHaveCount(CHOICE_BUTTONS);

        // State, not an event: the notice is filed with the reply, so the
        // page draws it again from the session's history.
        await page.reload();
        const filed = page.locator('.chat-messages .message.assistant.notice');
        await expect(filed).toContainText(CUT_OFF, { timeout: SERVER_SLACK_MS });
        await expect(filed.locator('.message-role')).toHaveText('Notice');
        await expect(messages).toContainText(NARRATION);
        // The notice filed after the reply leaves the reply's question open.
        await expect(choices).toHaveCount(CHOICE_BUTTONS);
        await expect(filed.locator('.choice-bar')).toHaveCount(0);
    });

    test('a reply that ended itself carries no notice', async ({ page }) => {
        test.setTimeout(4 * SERVER_SLACK_MS);

        await loginAs(page, READER);
        await page.goto('/tarmar/gm/');
        await page.fill('#user-input', 'Tell me about the crypt');
        await page.click('#send-btn');

        const messages = page.locator('.chat-messages');
        await expect(messages).toContainText(NARRATION, { timeout: SERVER_SLACK_MS });
        await expect(page.locator('#gm-status')).toBeHidden({ timeout: SERVER_SLACK_MS });
        await expect(messages).not.toContainText(CUT_OFF);

        await page.reload();
        await expect(messages).toContainText(NARRATION, { timeout: SERVER_SLACK_MS });
        await expect(messages).not.toContainText(CUT_OFF);
    });
});
