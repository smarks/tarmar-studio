/**
 * A Game Master's ruling for a seat's figure goes with the figure (#211), in a
 * real browser.
 *
 * A player claims a lobby seat, and the Game Master lifts a magic bound for
 * the figure in it. The Game Master releases the seat and claims it with
 * another figure, then starts the fight: the battle's bounds panel lists
 * nothing lifted, where it used to show the first figure's ruling under the
 * second figure's name. The lobby page has no rulings panel, so the lift is
 * posted to the ruling's endpoint as a script caller would, and the check is
 * made on the started battle's page, which renders the panel from the record.
 */

const {
    test, expect, TEST_USER, loginAs, submitPassphrase, createBattleViaSetup,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { startCoverage, stopCoverage } = require('./coverage');
const { battleWord, offeredBounds, magicBoundsFields } = require('./rulings');

/** Claim the page's one open seat with a generated archer. */
async function claimTheOpenSeat(page) {
    await page.locator(`.lobby-seat.is-open summary:has-text(${JSON.stringify(battleWord('lobby', 'take_place'))})`).click();
    await page.selectOption('select[name="archetype"]', 'archer');
    await page.click('button:has-text("Join with a generated fighter")');
    await expect(page.locator('.lobby-seat.is-you')).toBeVisible();
}

test.describe('A released seat', () => {
    test('drops the magic bounds lifted for the figure that held it', async ({ adminPage, browser }, testInfo) => {
        test.setTimeout(120000);
        const [bound] = offeredBounds();
        test.skip(bound === undefined, 'the loaded canon imposes no magic bound to lift');
        const fields = magicBoundsFields();
        await createBattleViaSetup(adminPage, {
            name: uniqueName('E2E Released Ruling'), fighters: 1, seed: 53, playerSeats: 1,
        });
        const battleUrl = adminPage.url();

        // A player claims the seat.
        const playerContext = await browser.newContext();
        const playerPage = await playerContext.newPage();
        await startCoverage(playerPage);
        await submitPassphrase(playerPage);
        await loginAs(playerPage, TEST_USER);
        await playerPage.goto(battleUrl);
        await claimTheOpenSeat(playerPage);
        await stopCoverage(playerPage, `${testInfo.title} (player context)`);
        await playerContext.close();

        // The Game Master lifts a bound for the figure in it, once their
        // lobby has reloaded itself on the claim: going to it again raced
        // that reload (#452).
        const release = adminPage.locator(`form:has(button:has-text(${JSON.stringify(battleWord('lobby', 'release_place'))}))`);
        await expect(release).toBeVisible({ timeout: 15000 });
        const seatId = Number(
            (await release.getAttribute('action')).match(/\/seats\/(\d+)\//)[1]
        );
        const lifted = await adminPage.evaluate(async ({ path, body }) => {
            const response = await fetch(path, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content,
                },
                body: JSON.stringify(body),
            });
            return { status: response.status, payload: await response.json() };
        }, {
            path: `${new URL(battleUrl).pathname}magic-bounds/`,
            body: { [fields.combatant]: seatId, [fields.bounds]: [bound], [fields.lifted]: true },
        });
        expect(lifted.status).toBe(200);
        expect(lifted.payload.rulings_html['battle-magic-bounds']).toContain('magic-bounds-lifting');

        // The Game Master releases the seat and claims it with another figure.
        await adminPage.click(`button:has-text(${JSON.stringify(battleWord('lobby', 'release_place'))})`);
        await adminPage.locator(`.notice-confirm button:has-text(${JSON.stringify(battleWord('lobby', 'release_confirm_button'))})`).click();
        await expect(adminPage.locator('.lobby-seat.is-open')).toHaveCount(1);
        await claimTheOpenSeat(adminPage);
        await adminPage.click('button:has-text("I\'m ready")');
        await expect(adminPage.locator('.lobby-ready-chip.is-ready')).toBeVisible();
        await adminPage.click('.battle-start-form button[type="submit"]');
        await expect(adminPage.locator('#battle-status')).toHaveText('Setup');

        // Nothing is lifted for the figure now in the seat.
        const panel = adminPage.locator('#battle-magic-bounds');
        await expect(panel.locator('.magic-bounds-line')).toBeVisible();
        await expect(panel.locator('.magic-bounds-lifting')).toHaveCount(0);
    });
});
