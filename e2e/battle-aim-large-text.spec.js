/**
 * Aiming a spell on a small phone with the largest text (#365, #368).
 *
 * What the spell would do then runs to more lines than the window holds, and
 * the page keeps room for the longest of them, so that the board holds still
 * (e2e/battle-aim-holds-still.spec.js). Kept to the window's bottom edge, as
 * the menu's last line is elsewhere, it lay over the whole menu, and the
 * spell's own buttons could not be pressed.
 *
 * Text size is the browser's own setting, as in e2e/battle-menu-fits.spec.js.
 */

const { chromium } = require('@playwright/test');
const { test, expect } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { openTheWizardsStage, stageSpell } = require('./wizard-stage');
const { PAST_THE_SHIFT, placeToAim } = require('./place-to-aim');
const { whollyOnScreen } = require('./battle-turn');
const { FONTS, expectFont, inFont, wearFont } = require('./fonts');

const SMALL_PHONE = { width: 320, height: 640 };
const LARGEST_TEXT = 32;
const LONG_NAMES = {
    friend: 'Bartholomew of the Three Bridges, Sworn to Wend',
    foe: 'Marguerite Undershaw, Warden of the Lower Gates',
};

/**
 * What of the menu and of the bar beneath the board is wider than the window.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>}
 */
const tooWide = (page) => page.evaluate(() => Array
    .from(document.querySelectorAll('#turn-panel *, #arena-aim-bar *'))
    .filter((node) => node.getBoundingClientRect().right > window.innerWidth)
    .map((node) => `${node.className}: ${node.textContent.trim().slice(0, 60)}`));

test.describe('Aiming a spell on a small phone with the largest text', () => {
    for (const font of FONTS) {
        test(`every step of it can be seen and pressed${inFont(font)}`, async ({ adminPage, browser, baseURL }) => {
            test.setTimeout(90000);
            const seated = await openTheWizardsStage(adminPage, browser, uniqueName('E2E Aim large'), {
                fighters: 2,
                beforeTurn: (id) => { placeToAim(id, { names: LONG_NAMES, engaged: true }); },
            });
            const storageState = await seated.context().storageState();
            const large = await chromium.launch({
                args: [`--blink-settings=defaultFontSize=${LARGEST_TEXT}`],
            });
            try {
                const context = await large.newContext({
                    storageState, baseURL, viewport: SMALL_PHONE,
                });
                context.setDefaultTimeout(10000);
                await wearFont(context, font);
                const page = await context.newPage();
                await page.goto(seated.url());
                await expectFont(page, font);
                await expect(page.locator('html')).toHaveCSS('font-size', `${LARGEST_TEXT}px`);

                const panel = page.locator('#turn-panel');
                const confirm = panel.locator('.turn-confirm');
                await panel.locator('.turn-option-cast').click();
                expect(await tooWide(page)).toEqual([]);
                const ball = stageSpell(page, 'Fire Ball');
                await ball.row.click();
                expect(await tooWide(page)).toEqual([]);
                // What casts it is in sight beside them, and not over them.
                expect(await whollyOnScreen(confirm)).toBe(true);
                expect(await whollyOnScreen(ball.row)).toBe(true);
                // Nothing is aimed yet, and the menu does not show through it.
                await expect(confirm).toBeDisabled();
                await expect(confirm).toHaveCSS('opacity', '1');

                // To the board, where a hex and a button that moves the aim
                // are on the screen with it.
                await ball.aHex.click();
                const board = page.locator('#battle-arena');
                expect(await whollyOnScreen(board)).toBe(true);
                const hex = page.locator(`.arena-aim-hex[data-hex="${PAST_THE_SHIFT}"]`);
                await hex.click();
                await expect(hex).toHaveAttribute('aria-pressed', 'true');
                expect(await whollyOnScreen(page.locator('.arena-aim-step').first())).toBe(true);
                expect(await tooWide(page)).toEqual([]);

                // To a Shift before it, and back to what casts it.
                await panel.locator('[data-focus-key="board-shifts"]').click();
                expect(await whollyOnScreen(board)).toBe(true);
                expect(await tooWide(page)).toEqual([]);
                const wayBack = page.locator('#menu-return');
                await wayBack.click();
                await expect(confirm).toBeFocused();
                await expect(wayBack).toBeHidden();
                expect(await whollyOnScreen(confirm)).toBe(true);
                // With whom it would strike, from its first word.
                const said = await panel.locator('.turn-cast-said').boundingBox();
                expect(said.y).toBeGreaterThanOrEqual(0);
                expect(said.y).toBeLessThan((await confirm.boundingBox()).y);
            } finally {
                await large.close();
                await seated.context().close();
            }
        });
    }
});
