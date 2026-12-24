/**
 * A control the page greys says why, where a phone shows it (tarmar-studio
 * #405), and an engaged figure's menu says who engages it (#360).
 *
 * A reason kept in a tooltip cannot be read on a phone, and a screen reader
 * does not reach it once the control is disabled. Each reason below is a
 * line of text on the page, tied to its control by aria-describedby. What
 * the server and battle.js put on the page is tested in
 * battle/tests/test_unavailable_controls.py, battle/tests/test_engaged_line.py
 * and battle.test.js; what only a browser shows is that the line is there to
 * be seen, at a phone's width as on a laptop's.
 */

const { test, expect } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { openTheWizardsStage, stageSpell } = require('./wizard-stage');
const { placeToAim } = require('./place-to-aim');
const { menuWords, menuLine } = require('./turn-menu');
const { rulingWords } = require('./rulings');
const { refusal } = require('./refusals');
const { PHONE_SCREEN, LAPTOP_SCREEN } = require('./phone-layout');

/**
 * The wizard's stage open on a board set by placeToAim.
 * @param {import('@playwright/test').Page} adminPage
 * @param {import('@playwright/test').Browser} browser
 * @param {string} name - the battle's
 * @param {object} [placing] - placeToAim's options
 */
async function openTheStage(adminPage, browser, name, placing) {
    let figures = null;
    const page = await openTheWizardsStage(adminPage, browser, uniqueName(name), {
        fighters: 2,
        beforeTurn: (id) => { figures = placeToAim(id, placing); },
    });
    return { page, figures, panel: page.locator('#turn-panel') };
}

test.describe('A control the page greys says why', () => {
    test('an engaged wizard\'s menu names who engages him, on a phone (#360)', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        // The one beside him turned to face him: he is engaged by that one.
        const { page, figures, panel } = await openTheStage(
            adminPage, browser, 'E2E Engaged line', { engaged: true }
        );
        await page.setViewportSize(PHONE_SCREEN);
        const line = panel.locator('#turn-engaged');
        await expect(line).toBeVisible();
        await expect(line).toHaveText(
            menuLine(menuWords().shared.engaged, { names: figures.friend.name })
        );
        await expect(panel.locator('.turn-options')).toHaveAttribute('aria-describedby', 'turn-engaged');
        await page.context().close();
    });

    test('a dimmed step of the aim says why on a phone, and goes with the steps on a laptop (#405)', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const { page } = await openTheStage(adminPage, browser, 'E2E Aim step closed');
        await page.setViewportSize(PHONE_SCREEN);
        const ball = stageSpell(page, 'Fire Ball');
        await ball.row.click();
        await ball.aHex.click();
        // The aimable hex furthest east: nothing east of it can be aimed at,
        // so the step east from it moves nothing.
        const hexes = await page.locator('.arena-aim-hex').evaluateAll(
            (marked) => marked.map((hex) => hex.dataset.hex.split(',').map(Number))
        );
        const [q, r] = hexes.reduce((east, hex) => (hex[0] > east[0] ? hex : east));
        await page.locator(`.arena-aim-hex[data-hex="${q},${r}"]`).click();
        const bar = page.locator('#arena-aim-bar');
        const east = bar.getByRole('button', {
            name: menuLine(menuWords().panel.aim_step, { direction: 'east' }),
            exact: true,
        });
        await expect(east).toHaveAttribute('aria-disabled', 'true');
        await expect(east).toHaveAttribute('aria-describedby', 'arena-aim-closed');
        const closed = bar.locator('#arena-aim-closed');
        await expect(closed).toBeVisible();
        await expect(closed).toHaveText(menuWords().panel.aim_step_closed);
        // A laptop's mouse needs no steps, and the line goes with them.
        await page.setViewportSize(LAPTOP_SCREEN);
        await expect(east).toBeHidden();
        await expect(closed).toBeHidden();
        await page.context().close();
    });

    test('a full roster greys every add and says why beside them, on a phone (#405)', async ({ adminPage: page }) => {
        test.setTimeout(120000);
        await page.setViewportSize(PHONE_SCREEN);
        await page.goto('/tarmar/battles/');
        await page.click('.battle-list-masthead button[type="submit"]');
        await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);
        const addOpen = page.locator('form:has(input[name="kind"][value="open_seat"]) .setup-add-button');
        let added = 0;
        while (await addOpen.isEnabled()) {
            await addOpen.click();
            await page.waitForURL(/\/setup\/\d+\/$/);
            added += 1;
            expect(added).toBeLessThan(100);
        }
        const line = page.locator('#setup-roster-full');
        await expect(line).toBeVisible();
        await expect(line).toHaveText(rulingWords().battle_setup.roster_full.replace(
            '{full}', refusal('battle', 'services', 'muster_full', { most: added })
        ));
        const adds = page.locator('.setup-add-button[disabled]');
        expect(await adds.count()).toBeGreaterThan(1);
        for (const add of await adds.all()) {
            await expect(add).toHaveAttribute('aria-describedby', 'setup-roster-full');
        }
    });
});
