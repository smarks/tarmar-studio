/**
 * E2E tests for section links in the rules pages (issues #294, #295).
 *
 * A link such as "attribute ladder" on the movement page names a section of
 * the attack rolls page. Its headings used to carry no ids, so the link
 * opened the top of the page; and a link one "../" short opened a page that
 * does not exist. Following each link here must land on the named heading.
 */

const { test, expect } = require('./fixtures');

const MOVEMENT_PATH =
    '/tarmar/reference/public-rules/combat/action-options/movement/';
const DERIVED_POOLS_PATH =
    '/tarmar/reference/public-rules/characters/derived-pools/';
const ATTACK_ROLLS_PATH =
    '/tarmar/reference/public-rules/combat/action-options/attack-rolls/';

test.describe('Reference section links', () => {
    test('a cross-page section link opens at its heading', async ({ page }) => {
        await page.goto(MOVEMENT_PATH);
        await page
            .locator('.content a', { hasText: 'attribute ladder' })
            .first()
            .click();

        await expect(page).toHaveURL(
            new RegExp(`${ATTACK_ROLLS_PATH}#the-attribute-ladder$`)
        );
        const heading = page.locator('#the-attribute-ladder');
        await expect(heading).toHaveText('The Attribute Ladder');
        await expect(heading).toBeInViewport();
    });

    test('the derived pools link to attack rolls opens that page', async ({
        page,
    }) => {
        await page.goto(DERIVED_POOLS_PATH);
        await page.locator('.content a', { hasText: 'Attack Rolls' }).click();

        await expect(page).toHaveURL(new RegExp(`${ATTACK_ROLLS_PATH}$`));
        await expect(page.locator('.content')).not.toContainText(
            'Content not found'
        );
        await expect(page.locator('.content h1')).toHaveText('Attack Rolls');
    });
});
