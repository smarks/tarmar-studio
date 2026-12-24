/**
 * E2E for playing the arena without an account (#305).
 *
 * What only a real browser can prove: that a visitor who has answered no
 * passphrase and holds no session can land on the arena, assemble a
 * muster, start a battle and advance a turn — and that the three things a
 * guest may not do are *visible and explained* on the page rather than
 * silently missing, which is the half of the requirement no server test
 * can check.
 *
 * These tests deliberately do NOT use the shared `page` fixture: it
 * submits the passphrase for every test, which is exactly the barrier
 * under examination. Each one opens its own clean browser context.
 */

const { refusal } = require('./refusals');
const { battleWord } = require('./rulings');
const {
    test,
    expect,
    advanceTurn,
    battleRowOnList,
    chooseLinePlayer,
    createBattleViaSetup,
    linePlayers,
} = require('./fixtures');
const { awaited, expectWaitingOnViewer } = require('./battle-turn');
const { uniqueName } = require('./unique-name');
const { startCoverage, stopCoverage } = require('./coverage');
const { E2E_GUEST_BATTLE_PREFIX, resetGuestBattleRate } = require('./cleanup');
const { specClientAddress, clientAddressHeaders } = require('./django');

/**
 * A page in a brand-new context: no gate cookie, no login, no guest key,
 * arriving from this worker's own address (see the describe block below).
 */
async function openAsGuest(browser, testInfo) {
    const context = await browser.newContext({
        extraHTTPHeaders: clientAddressHeaders(specClientAddress(testInfo)),
    });
    const page = await context.newPage();
    await startCoverage(page);
    return { context, page };
}

test.describe('Guest arena', () => {
    // The guest rate limit allows five new battles an hour per address, so a
    // repeat run spent the allowance on its sixth battle and then tested the
    // limit instead of the arena (issue #882). Each test gets a fresh window
    // on an address of its worker's own: on the address every worker shares,
    // one worker's guest battles spent another's budget and its reset wiped
    // the other's count. The limit keeps its own server test.
    test.beforeEach(({}, testInfo) => {
        resetGuestBattleRate(specClientAddress(testInfo));
    });

    test('a visitor with no account and no passphrase plays a battle', async ({ browser }, testInfo) => {
        test.setTimeout(120000);
        const { context, page } = await openAsGuest(browser, testInfo);
        const battleName = uniqueName(`${E2E_GUEST_BATTLE_PREFIX}Bout`);

        // The arena opens on arrival — no gate form anywhere on the way.
        await page.goto('/tarmar/battles/');
        await expect(page.locator('input[name="passphrase"]')).toHaveCount(0);
        await expect(page.locator('h1')).toHaveText(battleWord('battle_list', 'heading'));
        await expect(page.locator('.guest-standing-title')).toHaveText(
            'You are playing as a guest'
        );
        await expect(page.locator('.guest-standing')).toContainText(
            refusal('battle', 'guest_notes', 'keep')
        );

        // New battle is offered, not hidden.
        await page.click('.battle-list-masthead button[type="submit"]');
        await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);
        const setupUrl = page.url();

        // The limits are on the page, at the controls they apply to: a
        // disabled control, the reason, and a way to sign in.
        const characterLimit = page.locator('#guest-limit-characters');
        await expect(characterLimit).toBeVisible();
        await expect(characterLimit).toContainText(
            refusal('battle', 'guest_notes', 'saved_characters')
        );
        await expect(characterLimit.locator('a')).toHaveText('Sign in');
        await expect(
            page.locator(`button:has-text("${battleWord('battle_setup', 'add_saved_character')}")`)
        ).toBeDisabled();
        const partyLimit = page.locator('#guest-limit-parties');
        await expect(partyLimit).toBeVisible();
        await expect(partyLimit).toContainText(refusal('battle', 'guest_notes', 'parties'));
        await expect(
            page.locator('button:has-text("Import as a team")')
        ).toBeDisabled();

        // Muster two generated fighters and march.
        await page.click('.setup-fighter-grid form:has(input[value="archer"]) button');
        await page.waitForURL(setupUrl);
        await page.click('.setup-fighter-grid form:has(input[value="wizard"]) button');
        await page.waitForURL(setupUrl);
        await expect(page.locator('.muster-entry')).toHaveCount(2);
        await page.fill('input[name="name"]', battleName);
        await page.click('.setup-begin');
        await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);
        await expect(page.locator('h1')).toHaveText(battleName);

        // And the guest runs their own battle: the turn advances and the
        // log fills in.
        await expect(page.locator('#advance-turn')).toBeVisible();
        await advanceTurn(page);
        await expect(page.locator('#battle-turn')).toHaveText('1');
        await expect(page.locator('.turn-group')).toHaveCount(1);

        await stopCoverage(page, testInfo.title);
        await context.close();
    });

    test('the menu of a guest who plays a figure stays in view at the log (#359)', async ({ browser }, testInfo) => {
        test.setTimeout(60000);
        const { context, page } = await openAsGuest(browser, testInfo);
        await page.goto('/tarmar/battles/');
        await page.click('.battle-list-masthead button[type="submit"]');
        await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);
        const setupUrl = page.url();
        for (const archetype of ['archer', 'wizard']) {
            await page.click(`.setup-fighter-grid form:has(input[value="${archetype}"]) button`);
            await page.waitForURL(setupUrl);
        }
        await expect(page.locator('.muster-entry')).toHaveCount(2);
        await chooseLinePlayer(page, 0, linePlayers().runner);
        await page.fill('input[name="name"]', uniqueName(`${E2E_GUEST_BATTLE_PREFIX}Menu`));
        await page.click('.setup-begin');
        await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);
        await advanceTurn(page);
        await expectWaitingOnViewer(page, await awaited(page, ''));

        await page.locator('.battle-log-panel').evaluate((panel) => panel.scrollIntoView());
        expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
        await expect(page.locator('#turn-panel')).toBeInViewport({ ratio: 1 });
        await expect(page.locator('#turn-panel .turn-confirm')).toBeInViewport({ ratio: 1 });

        await stopCoverage(page, testInfo.title);
        await context.close();
    });

    test('a guest lobby offers a generated fighter and explains what it will not offer', async ({ browser }, testInfo) => {
        test.setTimeout(120000);
        const { context, page } = await openAsGuest(browser, testInfo);
        const battleName = uniqueName(`${E2E_GUEST_BATTLE_PREFIX}Seat`);

        await page.goto('/tarmar/battles/');
        await page.click('.battle-list-masthead button[type="submit"]');
        await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);
        const setupUrl = page.url();
        await page.click('.setup-fighter-grid form:has(input[value="archer"]) button');
        await page.waitForURL(setupUrl);
        await page.click('.setup-fighter-grid form:has(input[value="wizard"]) button');
        await page.waitForURL(setupUrl);
        await page.click('form:has(input[value="open_seat"]) button');
        await page.waitForURL(setupUrl);
        await page.fill('input[name="name"]', battleName);
        await page.click('.setup-begin');
        await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);

        // The lobby names the limit and still lets the guest sit down.
        await page.click('.seat-claim summary');
        const claimLimit = page.locator('#guest-limit-claim');
        await expect(claimLimit).toBeVisible();
        await expect(claimLimit).toContainText(
            refusal('battle', 'guest_notes', 'claim_character')
        );
        await expect(page.locator('select[name="character_id"]')).toHaveCount(0);
        await page.locator('.seat-claim select[name="archetype"]').selectOption('archer');
        await page.click('.seat-claim button:has-text("Join with a generated fighter")');
        await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);
        await expect(page.locator('.lobby-ready-chip')).toHaveCount(1);

        await stopCoverage(page, testInfo.title);
        await context.close();
    });

    test('a deleted battle frees its place, and restoring it waits for one (#396)', async ({ browser }, testInfo) => {
        test.setTimeout(180000);
        const { context, page } = await openAsGuest(browser, testInfo);
        const limit = page.locator('.guest-standing-limit');
        const newBattle = page.locator('.battle-list-masthead button[type="submit"]');
        const names = [1, 2, 3].map(
            (number) => uniqueName(`${E2E_GUEST_BATTLE_PREFIX}Cap ${number}`)
        );
        // The cap's own sentence, as configured, for a guest with three.
        const capSentence = refusal('battle', 'limits', 'cap', { cap: names.length });
        for (const name of names) {
            await createBattleViaSetup(page, { name, fighters: 2 });
        }

        // At the cap, the list says so over a list of three.
        await page.goto('/tarmar/battles/');
        await expect(limit).toHaveText(capSentence);
        await expect(newBattle).toBeDisabled();

        // Deleting one gives its place back at once: no sentence, and New
        // battle is offered again.
        const row = await battleRowOnList(page, names[0]);
        await row.getByRole('button', { name: 'Delete' }).click();
        await page.locator('.notice-confirm button:has-text("Delete")').click();
        await expect(page.locator('tr', { hasText: names[0] })).toHaveCount(0);
        await expect(limit).toHaveCount(0);
        await expect(newBattle).toBeEnabled();

        // Filling the place again, the deleted battle may not come back:
        // its Restore is disabled, and the sentence it points at says why.
        await createBattleViaSetup(page, {
            name: uniqueName(`${E2E_GUEST_BATTLE_PREFIX}Cap 4`),
            fighters: 2,
        });
        const deletedRow = await battleRowOnList(page, names[0], '/tarmar/battles/?show=deleted');
        const restore = deletedRow.getByRole('button', { name: 'Restore' });
        await expect(restore).toBeDisabled();
        const reason = page.locator(`#${await restore.getAttribute('aria-describedby')}`);
        await expect(reason).toBeVisible();
        await expect(reason).toHaveText(capSentence);

        await stopCoverage(page, testInfo.title);
        await context.close();
    });
});
