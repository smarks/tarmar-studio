/**
 * A mark left on a page that a reload would wipe, for a spec that has to
 * prove a change was drawn in place rather than by loading the page again.
 */

/**
 * Leave a mark on the page that a reload would wipe.
 *
 * @param {import('@playwright/test').Page} page
 */
async function markThePage(page) {
    await page.evaluate(() => { window.notReloadedSinceMark = true; });
}

/**
 * Whether the mark left by markThePage is still there.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<boolean>}
 */
async function stillTheSamePage(page) {
    return page.evaluate(() => window.notReloadedSinceMark === true);
}

module.exports = { markThePage, stillTheSamePage };
