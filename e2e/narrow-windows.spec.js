/**
 * No page scrolls sideways on a narrow window, at the default text size or
 * at twice it (issue #377, and the sweep that went with #253).
 *
 * Large browser text ran the header off the side of a narrow window: the
 * role badges would not wrap, the site's name would not either, and every
 * breakpoint was in pixels, so a window too narrow for the text kept the
 * desktop layout. The sweep found the same at twice the text on the
 * reference pages, the home page's guide, the journal, the character list,
 * the bestiary, the character sheet and the error pages, and the bestiary's
 * cards ran past a 320px window even at the default size, as the sheet's
 * tables did a window a little wider than a phone.
 *
 * Each page is opened in a browser whose own text size is set
 * (e2e/large-text.js) and measured at every width the sweep measured.
 * The battle page is not here: its own specs hold it (#378, #392), and the
 * expeditions are not here while their dashboard is reworked.
 */

const { test, expect, createCharacter, scrollsSideways } = require('./fixtures');
const { DEFAULT_TEXT, DOUBLE_TEXT, launchWithTextSize } = require('./large-text');

/**
 * The widths each text size is measured at: the phone widths, the edges of
 * the layouts' breakpoints, and a window just past the phone rule, where the
 * character sheet's tables got their full-size inputs back and ran past it.
 */
const SIZES = [
    { textSize: DEFAULT_TEXT, widths: [320, 500] },
    { textSize: DOUBLE_TEXT, widths: [320, 360, 390, 480, 600, 640, 641, 768, 1000] },
];
const WINDOW_HEIGHT = 800;

/** Stands for the character sheet the test creates, in PAGES. */
const SHEET = 'the character sheet';

/** One page of each kind the sweep found too wide, read by a Game Master. */
const PAGES = [
    '/tarmar/about/',
    '/tarmar/',
    '/tarmar/journal/',
    '/tarmar/characters/',
    '/tarmar/gm/bestiary/',
    '/tarmar/reference/',
    '/tarmar/reference/public-rules/characters/attributes/',
    '/tarmar/reference/search/?q=tarmar',
    // An error page: the address answers GET with "method not allowed".
    '/tarmar/characters/import/',
    SHEET,
];
/** And the pages a visitor sees, whose header has no name or badges. */
const VISITOR_PAGES = ['/tarmar/', '/tarmar/accounts/login/', '/tarmar/reference/'];

/**
 * Open each of ``paths`` and say at which widths it scrolls sideways.
 * @param {import('@playwright/test').Page} page
 * @param {string[]} paths
 * @param {number[]} widths
 * @returns {Promise<string[]>} one line per page and width that does.
 */
async function sidewaysAt(page, paths, widths) {
    const found = [];
    for (const path of paths) {
        await page.goto(path);
        for (const width of widths) {
            await page.setViewportSize({ width, height: WINDOW_HEIGHT });
            if (await scrollsSideways(page)) {
                found.push(`${path} at ${width}px`);
            }
        }
    }
    return found;
}

test.describe('Narrow windows', () => {
    for (const { textSize, widths } of SIZES) {
        test(`no page scrolls sideways with ${textSize}px text`, async ({ adminPage, baseURL }) => {
            test.setTimeout(120000);
            await createCharacter(adminPage);
            const sheet = new URL(adminPage.url()).pathname;
            const signedIn = await adminPage.context().storageState();
            const visitor = {
                ...signedIn,
                cookies: signedIn.cookies.filter((cookie) => cookie.name !== 'sessionid'),
            };
            const browser = await launchWithTextSize(textSize);
            try {
                const found = [];
                for (const [state, paths] of [[signedIn, PAGES], [visitor, VISITOR_PAGES]]) {
                    const context = await browser.newContext({ storageState: state, baseURL });
                    const page = await context.newPage();
                    await page.goto('/tarmar/about/');
                    await expect(page.locator('html')).toHaveCSS('font-size', `${textSize}px`);
                    const resolved = paths.map((path) => (path === SHEET ? sheet : path));
                    found.push(...await sidewaysAt(page, resolved, widths));
                    await context.close();
                }
                expect(found).toEqual([]);
            } finally {
                await browser.close();
            }
        });
    }
});
