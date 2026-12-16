/**
 * The battle page in the faces other machines draw it in.
 *
 * static/css/base.css asks for the machine's own face, so a Mac, a Windows
 * PC and the Linux CI runs on each lay the page out with different widths: a
 * layout checked in one can be too wide or a line taller in another. These
 * stand for the rest, and every Mac has them. Arial and Courier New are as
 * wide as Liberation Sans and Liberation Mono, which CI draws in; Verdana is
 * about as wide as DejaVu Sans, Linux's other usual face.
 */

const { expect } = require('@playwright/test');

/** The machine's own face, then the two that stand for other machines'. */
const FONTS = [null, 'Arial', 'Verdana'];
/** The fixed-width face that goes with either of those two. */
const MONO_FONT = '"Courier New"';

/**
 * Draw every page of ``context`` opened from now on in ``font``.
 * @param {import('@playwright/test').BrowserContext} context
 * @param {?string} font - one of FONTS; null leaves the machine's own
 */
async function wearFont(context, font) {
    if (!font) { return; }
    await context.route('**/css/base.css*', async (route) => {
        const response = await route.fetch();
        const styles = await response.text();
        await route.fulfill({
            response,
            body: `${styles}
:root { --font-body: ${font}, sans-serif; --font-mono: ${MONO_FONT}, monospace; }
`,
        });
    });
}

/**
 * Assert that the page is drawn in ``font``, or a test in it proves nothing.
 * @param {import('@playwright/test').Page} page
 * @param {?string} font - one of FONTS
 */
async function expectFont(page, font) {
    if (!font) { return; }
    await expect(page.locator('body')).toHaveCSS('font-family', `${font}, sans-serif`);
}

/**
 * The end of a test's name that says which font it is in.
 * @param {?string} font - one of FONTS
 * @returns {string}
 */
function inFont(font) {
    return font ? `, in ${font}` : '';
}

module.exports = { FONTS, expectFont, inFont, wearFont };
