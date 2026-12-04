/**
 * A form written as a row renders as a row (tarmar-studio #236).
 *
 * base.css makes every form a column. Forms whose own sheet wrote wrapping,
 * alignment and a gap for a row, but no flex-direction, kept the column: the
 * generators' controls stacked against the right edge, the combatant's select
 * and Set button sat one above the other. common/tests/test_form_direction.py
 * reads the sheets; this reads the browser, so a rule that names a direction
 * and then loses the cascade is caught too. At a phone's 375 the page must
 * still fit.
 */

const {
    test, expect, createBattleViaSetup, scrollsSideways, TEST_ADMIN,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { runDjangoShell } = require('./django');
const { trueMagicFacts, seedATrueMage } = require('./true-magic');

const DESKTOP = { width: 1280, height: 900 };
const PHONE = { width: 375, height: 812 };

/** Forms on pages that need nothing seeded: [page, selector]. */
const FORMS_ON_PLAIN_PAGES = [
    ['/tarmar/gm/ruins/', '.generator-form'],
    ['/tarmar/gm/hooks/', '.generator-form'],
    ['/tarmar/gm/bestiary/', '.bestiary-toolbar form'],
    ['/tarmar/gm/encounters/', '.bestiary-toolbar form'],
    ['/tarmar/gm/reviews/', '.gm-reviews-filter'],
    ['/tarmar/reference/', '.search-form'],
];

/**
 * Every visible form matching ``selector`` runs as a row.
 * @param {import('@playwright/test').Page} page
 * @param {string} selector
 */
async function expectRows(page, selector) {
    const forms = page.locator(selector);
    await expect(forms.first(), selector).toBeVisible();
    for (const form of await forms.all()) {
        if (!await form.isVisible()) continue;
        await expect(form, selector).toHaveCSS('flex-direction', 'row');
    }
}

test.describe('Forms that are rows', () => {
    for (const [url, selector] of FORMS_ON_PLAIN_PAGES) {
        test(`${selector} on ${url} is a row, and fits a phone`, async ({ adminPage: page }) => {
            await page.setViewportSize(DESKTOP);
            await page.goto(url);
            await expectRows(page, selector);

            await page.setViewportSize(PHONE);
            await expectRows(page, selector);
            expect(await scrollsSideways(page)).toBe(false);
        });
    }

    test('the search form on the reference results page is a row, inside a phone', async ({ adminPage: page }) => {
        await page.setViewportSize(DESKTOP);
        await page.goto('/tarmar/reference/search/?q=tarmar');
        await expectRows(page, '.search-form');

        // The page's own width is not asserted: its sidebar lists every
        // reference entry with no Contents toggle, which runs past 375 on its
        // own, apart from this form. The form itself stays on the screen.
        await page.setViewportSize(PHONE);
        await expectRows(page, '.search-form');
        const box = await page.locator('.search-form').boundingBox();
        expect(box.x + box.width).toBeLessThanOrEqual(PHONE.width);
    });

    test('the import form on the character list is a row once opened', async ({ adminPage: page }) => {
        await page.setViewportSize(DESKTOP);
        await page.goto('/tarmar/characters/');
        await page.click('#import-character-toggle');
        await expectRows(page, '.import-form');

        await page.setViewportSize(PHONE);
        await expectRows(page, '.import-form');
        expect(await scrollsSideways(page)).toBe(false);
    });

    test('the Games Master panel pickers are rows', async ({ adminPage: page }) => {
        await page.setViewportSize(DESKTOP);
        await page.goto('/tarmar/gm/');
        await page.locator('#gm-panel-tab-battle').click();
        await expectRows(page, '#gm-fight-form');
        await page.locator('#gm-panel-tab-characters').click();
        await expectRows(page, '#gm-character-picker');
    });

    test('a battle page\'s ruling and control forms are rows, and fit a phone', async ({ adminPage: page }) => {
        test.setTimeout(120000);
        await createBattleViaSetup(page, {
            name: uniqueName('E2E Form Rows'),
            fighters: ['unarmoured duelist', 'unarmoured duelist'],
            seed: 42,
        });
        // The control forms sit in a closed disclosure.
        await page.locator('.control-combatants-disclosure summary').click();

        const selectors = [
            '.agreement-add-form', '.magic-bounds-lift-form', '.control-combatant-form',
        ];
        for (const size of [DESKTOP, PHONE]) {
            await page.setViewportSize(size);
            for (const selector of selectors) {
                await expectRows(page, selector);
            }
            if (size === PHONE) {
                expect(await scrollsSideways(page)).toBe(false);
            }
        }
    });

    test('the working-grant form is a row, and fits a phone', async ({ adminPage: page }) => {
        test.setTimeout(150000);
        const facts = trueMagicFacts();
        test.skip(
            facts === null || facts.granted === null,
            "the loaded canon's True Magic has no working that needs a grant"
        );
        const mageName = uniqueName('E2E Row Mage');
        await seedATrueMage(page, TEST_ADMIN, mageName, facts);
        await createBattleViaSetup(page, {
            name: uniqueName('E2E Grant Row'),
            characterNames: [mageName],
            fighters: ['unarmoured duelist'],
            seed: 42,
        });

        for (const size of [DESKTOP, PHONE]) {
            await page.setViewportSize(size);
            await expectRows(page, '.working-grant-form');
        }
        expect(await scrollsSideways(page)).toBe(false);
    });

    test('the muster roll\'s team form is a row, and fits a phone', async ({ adminPage: page }) => {
        test.setTimeout(120000);
        await page.goto('/tarmar/battles/');
        await page.click('.battle-list-masthead button[type="submit"]');
        await page.waitForURL(/\/tarmar\/battles\/setup\/(\d+)\/$/);
        const draftId = page.url().match(/setup\/(\d+)\//)[1];
        for (const archetype of ['unarmoured duelist', 'unarmoured duelist']) {
            await page.click(`.setup-fighter-grid form:has(input[value="${archetype}"]) button`);
            await page.waitForURL(/\/setup\/\d+\/$/);
        }
        // A team is what makes each entry offer a move form.
        runDjangoShell(`
from battle.models import BattleDraft
draft = BattleDraft.objects.get(pk=${draftId})
draft.teams_json = ["Wolves"]
draft.save()
`);
        await page.reload();

        for (const size of [DESKTOP, PHONE]) {
            await page.setViewportSize(size);
            await expectRows(page, '.muster-team-form');
        }
        expect(await scrollsSideways(page)).toBe(false);
    });
});
