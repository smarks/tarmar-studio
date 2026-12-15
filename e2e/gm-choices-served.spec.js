/**
 * E2E: a play turn whose reply ends in numbered options shows them as
 * buttons, whoever says the list is open (issue #341).
 *
 * After a play turn's options the server adds the configured line that says
 * they are not the only ones (config/gm-open-choices.toml), unless the model
 * said so itself. Either line used to hide the choice bar, which read only a
 * list that closed the reply. e2e/gm-choices.spec.js stubs the stream and so
 * never saw it; this plays real turns through the dev server against the
 * fake Ollama (e2e/fake-ollama.js), live and after a reload.
 *
 * The spec signs in as its own user, named for the worker and the repeat, so
 * a turn it starts never holds up another spec's account (issue #889).
 */

const { test, expect, loginAs } = require('./fixtures');
const { runDjangoShell, readDjangoJson } = require('./django');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');
const { freshGmPlayersScript, sendAndAwaitSavedReply } = require('./gm-session');
const { SERVER_SLACK_MS } = require('./fake-ollama-pauses');

/** The fake's two options, then the bar's own button. */
const BUTTONS = [/Light a torch/, /Wait in the dark/, /Something else/];

/** This worker's and this repeat's own account (issue #889). */
const playerFor = (testInfo) => specAccount('choiceplayer', 'choiceplayer-pass-341', testInfo);
let PLAYER;
let SERVERS_LINE;

test.describe('GM choice bar on a turn the server played', () => {
    test.beforeAll(() => {
        SERVERS_LINE = readDjangoJson(`
import json
from gm.open_choices import open_choices
print('OPEN_CHOICES', json.dumps(open_choices().line))
`, 'OPEN_CHOICES');
    });

    test.beforeEach(({}, testInfo) => {
        PLAYER = playerFor(testInfo);
        runDjangoShell(freshGmPlayersScript([PLAYER]));
    });

    test.afterAll(({}, testInfo) => {
        runDjangoShell(deleteSpecAccountsScript([playerFor(testInfo)]));
    });

    const TURNS = [
        { who: 'the server', message: 'I look around. What can I do?', addsLine: true },
        { who: 'the model', message: 'I look around. What else can I do?', addsLine: false },
    ];
    for (const { who, message, addsLine } of TURNS) {
        test(`the options are buttons when ${who} says the list is open, live and after a reload`, async ({ page }) => {
            test.setTimeout(4 * SERVER_SLACK_MS);

            await loginAs(page, PLAYER);
            await page.goto('/tarmar/gm/');
            await sendAndAwaitSavedReply(page, message);

            const reply = page.locator('.message.assistant').last();
            const buttons = reply.locator('.choice-bar .choice-btn');
            const check = async () => {
                // Which of the two lines follows the list, so each test is
                // the case it names.
                if (addsLine) await expect(reply).toContainText(SERVERS_LINE);
                else await expect(reply).not.toContainText(SERVERS_LINE);
                await expect(buttons).toHaveText(BUTTONS);
            };
            await check();

            await page.reload();
            await check();
        });
    }
});
