/**
 * Where a reader of the battle page is, and whether they were left there as
 * the page changed under them (#359, #364): at the same place in the window, or
 * lower, by no more than the block pinned over the page has grown, which would
 * cover the first lines they had; never higher, and never behind the block.
 */

const { expect } = require('@playwright/test');

/** How far a kept line may land from where it was, for part pixels. */
const A_PIXEL = 1;

/**
 * Give the page ``window.coveredTo()``: how far down the window something
 * pinned over the page covers what scrolls beneath it, 0 where nothing is. It
 * asks what is drawn at the window's top, not for a block by name, so it
 * answers for whatever the page pins there.
 * @param {import('@playwright/test').Page} page
 */
async function measurePinned(page) {
    await page.addInitScript(() => {
        window.coveredTo = () => {
            let foot = 0;
            let element = document.elementFromPoint(window.innerWidth / 2, 0);
            for (; element; element = element.parentElement) {
                if (getComputedStyle(element).position === 'sticky') {
                    foot = element.getBoundingClientRect().bottom;
                }
            }
            return foot;
        };
    });
}

/**
 * Scroll the page until an element's edge stands ``offset`` below the foot of
 * what is pinned over it.
 * @param {import('@playwright/test').Locator} locator
 * @param {'top'|'bottom'} edge
 * @param {number} offset
 */
async function scrollToFoot(locator, edge, offset) {
    // Twice: the first scroll is what pins the block.
    for (let scroll = 0; scroll < 2; scroll += 1) {
        await locator.evaluate((element, to) => {
            window.scrollBy(0, element.getBoundingClientRect()[to.edge]
                - window.coveredTo() - to.offset);
        }, { edge, offset });
    }
}

/**
 * Where a line stands in the window, and how far down it the page is covered.
 * @param {import('@playwright/test').Page} page
 * @param {string} id - the line's element id
 * @returns {Promise<{id: string, top: number, foot: number}>}
 */
async function placeOf(page, id) {
    const place = await page.locator(`#${id}`).evaluate((line) => ({
        top: line.getBoundingClientRect().top, foot: window.coveredTo(),
    }));
    return { id, ...place };
}

/**
 * The reader was left on their line, once the page has settled a frame or two.
 * @param {import('@playwright/test').Page} page
 * @param {{id: string, top: number, foot: number}} before - see placeOf
 * @returns {Promise<{id: string, top: number, foot: number}>} where it is now
 */
async function expectKept(page, before) {
    await page.evaluate(() => new Promise((settled) => {
        requestAnimationFrame(() => requestAnimationFrame(settled));
    }));
    const now = await placeOf(page, before.id);
    const moved = `line at ${before.top}, then ${now.top}; foot ${before.foot}, then ${now.foot}`;
    const grown = Math.max(0, now.foot - before.foot);
    const clear = before.top >= before.foot ? now.foot : before.top;
    expect(now.top, moved).toBeGreaterThanOrEqual(Math.max(before.top, clear) - A_PIXEL);
    expect(now.top, moved).toBeLessThanOrEqual(before.top + grown + A_PIXEL);
    return now;
}

/**
 * The whole of a line can be read: under what is pinned over the page, above
 * the window's foot, and within the log's own box.
 * @param {import('@playwright/test').Page} page
 * @param {string} id - the line's element id
 */
async function expectInSight(page, id) {
    const [above, below] = await page.locator(`#${id}`).evaluate((line) => {
        const { top, bottom } = line.getBoundingClientRect();
        const log = line.closest('#battle-log').getBoundingClientRect();
        return [
            top - Math.max(window.coveredTo(), log.top),
            Math.min(window.innerHeight, log.bottom) - bottom,
        ];
    });
    expect(above, 'the line\'s top, under what is over it').toBeGreaterThanOrEqual(-A_PIXEL);
    expect(below, 'the line\'s foot, above what cuts it off').toBeGreaterThanOrEqual(-A_PIXEL);
}

module.exports = {
    A_PIXEL, measurePinned, scrollToFoot, placeOf, expectKept, expectInSight,
};
