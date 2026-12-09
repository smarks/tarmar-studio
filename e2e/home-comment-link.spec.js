/**
 * "Leave a comment" on the home page's guide to the site.
 *
 * What only a browser proves: its row is the guide's last, under the one for
 * playing, at the desktop and laptop widths; the guide stacks instead of
 * pushing the page sideways where it no longer fits; and clicking the link
 * opens the public repository's issue forms in a new tab.
 * GitHub itself is never contacted; the new tab's request is answered
 * locally.
 *
 * Until issue #312 the link ended a row of links across the top of the page,
 * and this spec held it to that row. The guide's rows replaced the row of
 * links, so the spec holds it to its place in the guide. The rows are found
 * by their data-guide keys, since what each is called is page wording, and
 * the keys are read from the server (./home-guide), which declares them.
 */

const { test, expect, submitPassphrase } = require('./fixtures');
const { GUIDE_ROWS, readHomeGuide, guideRow } = require('./home-guide');

const HOME_URL = '/tarmar/';
const ISSUES_URL = 'https://github.com/smarks/tarmar-studio/issues/new/choose';

/** Top edge of a locator's box, rounded to the pixel. */
async function topOf(locator) {
    const box = await locator.boundingBox();
    expect(box).not.toBeNull();
    return Math.round(box.y);
}

test.describe('Leave a comment', () => {
    /** The two rows this spec is about, and the comment row's link. */
    let playKey;
    let commentKey;
    let PLAY_ROW;
    let COMMENT_ROW;
    let COMMENT_LINK;

    test.beforeAll(() => {
        ({ playKey, commentKey } = readHomeGuide());
        PLAY_ROW = guideRow(playKey);
        COMMENT_ROW = guideRow(commentKey);
        COMMENT_LINK = `${COMMENT_ROW} a.guide-name`;
    });

    for (const viewport of [
        { width: 1440, height: 900 },
        { width: 1024, height: 768 },
    ]) {
        test(`is the guide's last row, under Play, at ${viewport.width}px`, async ({ page }) => {
            await page.setViewportSize(viewport);
            await submitPassphrase(page);
            await page.goto(HOME_URL);

            const rows = page.locator(GUIDE_ROWS);
            await expect(rows.last()).toHaveAttribute('data-guide', commentKey);
            await expect(rows.nth(-2)).toHaveAttribute('data-guide', playKey);
            expect(await topOf(page.locator(COMMENT_ROW))).toBeGreaterThan(await topOf(page.locator(PLAY_ROW)));
            // At these widths a row runs across the page: what the part is
            // stands beside its name, not under it.
            const name = await page.locator(COMMENT_LINK).boundingBox();
            const line = await page.locator(`${COMMENT_ROW} .guide-line`).boundingBox();
            expect(line.x).toBeGreaterThanOrEqual(name.x + name.width);
            expect(line.y).toBeLessThan(name.y + name.height);
        });
    }

    test('stacks rather than scrolling sideways at 800px, 390px and 320px', async ({ page }) => {
        await submitPassphrase(page);
        for (const viewport of [
            { width: 800, height: 900 }, { width: 390, height: 844 }, { width: 320, height: 568 },
        ]) {
            await page.setViewportSize(viewport);
            await page.goto(HOME_URL);
            await expect(page.locator(COMMENT_LINK)).toBeVisible();
            const overflow = await page.evaluate(
                () => document.documentElement.scrollWidth - document.documentElement.clientWidth
            );
            expect(overflow, `home scrolls sideways at ${viewport.width}px`).toBeLessThanOrEqual(0);
        }
    });

    test('opens the GitHub issues page in a new tab', async ({ page, context }) => {
        await context.route('https://github.com/**', (route) => route.fulfill({
            status: 200, contentType: 'text/html', body: '<title>issues</title>',
        }));
        await submitPassphrase(page);
        await page.goto(HOME_URL);

        const [issuesTab] = await Promise.all([
            context.waitForEvent('page'),
            page.locator(COMMENT_LINK).click(),
        ]);
        await issuesTab.waitForLoadState();
        expect(issuesTab.url()).toBe(ISSUES_URL);
        await expect(page).toHaveURL(/\/tarmar\/$/);
    });
});
