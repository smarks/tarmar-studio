/**
 * The reference search results on a phone (issue #253).
 *
 * The search page listed the whole contents tree beside its results, with
 * none of the article page's folding, so on a phone the tree held the page
 * open sideways and the results were squeezed into a sliver. Both pages draw
 * one sidebar now (reference/_sidebar.html): on a narrow window the tree
 * folds under a Contents button above the results, and on a laptop it stands
 * beside them as before. A Game Master is signed in because a Game Master's
 * tree is the longest, and it was a Game Master's that ran past the edge.
 */

const { test, expect, scrollsSideways } = require('./fixtures');
const { LAPTOP_SCREEN } = require('./phone-layout');

const SEARCH_URL = '/tarmar/reference/search/?q=tarmar';
const CONTENTS_TOGGLE = '#tocToggle';
const CONTENTS_LIST = '#tocList';
const RESULTS = 'main article.content';
/** The phone widths the page was measured too wide at, and the smallest. */
const PHONE_WIDTHS = [320, 360, 375, 414];
const PHONE_HEIGHT = 740;

test.describe('Reference search on a phone', () => {
    for (const width of PHONE_WIDTHS) {
        test(`folds its contents and does not scroll sideways at ${width}px`, async ({ adminPage }) => {
            await adminPage.setViewportSize({ width, height: PHONE_HEIGHT });
            await adminPage.goto(SEARCH_URL);
            await expect(adminPage.locator(RESULTS)).toBeVisible();
            expect(await scrollsSideways(adminPage), `closed, ${width}px`).toBe(false);

            const toggle = adminPage.locator(CONTENTS_TOGGLE);
            const list = adminPage.locator(CONTENTS_LIST);
            await expect(toggle).toBeVisible();
            await expect(list).toBeHidden();

            await toggle.click();
            await expect(list).toBeVisible();
            await expect(toggle).toHaveAttribute('aria-expanded', 'true');
            expect(await scrollsSideways(adminPage), `open, ${width}px`).toBe(false);
        });
    }

    test('keeps its contents beside the results on a laptop', async ({ adminPage }) => {
        await adminPage.setViewportSize(LAPTOP_SCREEN);
        await adminPage.goto(SEARCH_URL);
        await expect(adminPage.locator(CONTENTS_TOGGLE)).toBeHidden();
        await expect(adminPage.locator(CONTENTS_LIST)).toBeVisible();
        const contents = await adminPage.locator(CONTENTS_LIST).boundingBox();
        const results = await adminPage.locator(RESULTS).boundingBox();
        expect(contents.x + contents.width).toBeLessThanOrEqual(results.x);
    });
});
