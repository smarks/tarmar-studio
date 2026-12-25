/**
 * E2E tests for reference rules tables.
 *
 * The prior-experience skill-track table is nine columns wide. It used to sit
 * inside a horizontally scrolling wrapper, which hid most of those columns.
 * These tests assert the whole table is on screen at every width: no sideways
 * scrolling anywhere, and every column present either as a real column or, on
 * a phone, as a labelled line in the restacked row.
 */

const { test, expect } = require('./fixtures');
const { SMALL_PHONE_SCREEN, TABLET_SCREEN, inEitherFont } = require('./phone-layout');

const SKILL_TRACKS_PATH =
    '/tarmar/reference/public-rules/characters/prior-experience/skill-tracks/';
const TRACK_COLUMNS = [
    'Year',
    'Merchant',
    'Campaigner',
    'Laborer',
    'Magic',
    'Underworld',
    'Civil Service',
    'Craft',
    'Hunter/Gatherer',
];

/**
 * Widest horizontal overflow in the rules content, in pixels.
 *
 * Covers the tables themselves, anything wrapping them, and the page as a
 * whole — the three places a reintroduced scrollbar could hide columns.
 */
async function widestHorizontalOverflow(page) {
    return page.evaluate(() => {
        const suspects = [
            document.documentElement,
            ...document.querySelectorAll('.content, .content *'),
        ];
        return suspects.reduce(
            (worst, element) =>
                Math.max(worst, element.scrollWidth - element.clientWidth),
            0
        );
    });
}

const RULES_INDEX_PATH = '/tarmar/reference/';
const PUBLIC_RULES_PATH = `${RULES_INDEX_PATH}public-rules/`;
/** The phones every rules page is held to. */
const PHONE_WIDTHS = [SMALL_PHONE_SCREEN.width, 375];
/** The least of its cell a piece of text that wraps must spread across. */
const LEAST_SHARE_OF_CELL = 0.5;

/**
 * Every public rules page, read from the links the pages themselves show.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>}
 */
async function publicRulesPages(page) {
    await page.goto(RULES_INDEX_PATH);
    const paths = await page.evaluate(
        prefix => [...document.querySelectorAll('a[href]')]
            .map(link => new URL(link.href).pathname)
            .filter(path => path.startsWith(prefix)),
        PUBLIC_RULES_PATH
    );
    return [...new Set(paths)].sort();
}

/**
 * The cells whose words are squeezed into a column narrower than the cell.
 *
 * A sentence with a link in it is three pieces. Laid out as text, a piece that
 * wraps runs to the cell's edge; laid out as columns side by side, each piece
 * wraps in its own sliver.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>} the start of each such cell's text
 */
async function crushedCells(page) {
    return page.evaluate(leastShare => {
        const crushed = [];
        for (const cell of document.querySelectorAll('.content td')) {
            const style = getComputedStyle(cell);
            const room = cell.clientWidth
                - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
            const pieces = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
            while (pieces.nextNode()) {
                const range = document.createRange();
                range.selectNodeContents(pieces.currentNode);
                const lines = new Set(
                    [...range.getClientRects()].map(line => Math.round(line.top))
                );
                const spread = range.getBoundingClientRect().width;
                if (lines.size > 2 && spread < room * leastShare) {
                    crushed.push(cell.textContent.trim().slice(0, 60));
                    break;
                }
            }
        }
        return crushed;
    }, LEAST_SHARE_OF_CELL);
}

test.describe('Reference rules tables', () => {
    for (const width of PHONE_WIDTHS) {
        test(`every rules page fits a phone ${width} pixels wide`, async ({ page }) => {
            test.slow();
            await page.setViewportSize({ width, height: SMALL_PHONE_SCREEN.height });
            const paths = await publicRulesPages(page);
            expect(paths.length).toBeGreaterThan(20);
            for (const path of paths) {
                await page.goto(path);
                await inEitherFont(page, async font => {
                    expect.soft(
                        await widestHorizontalOverflow(page),
                        `${path} scrolls sideways${font}`
                    ).toBeLessThanOrEqual(1);
                    expect.soft(
                        await crushedCells(page),
                        `${path} crushes a cell${font}`
                    ).toEqual([]);
                });
            }
        });
    }

    test('skill-track table is annotated with its columns', async ({ page }) => {
        await page.goto(SKILL_TRACKS_PATH);
        const table = page.locator('.content table').first();
        await expect(table).toHaveAttribute('data-columns', '9');
        for (const columnName of TRACK_COLUMNS) {
            const labelled = table.locator(`td[data-label="${columnName}"]`);
            expect(await labelled.count()).toBeGreaterThan(0);
        }
    });

    test('nothing scrolls sideways on a wide desktop', async ({ page }) => {
        await page.setViewportSize({ width: 1440, height: 900 });
        await page.goto(SKILL_TRACKS_PATH);
        expect(await widestHorizontalOverflow(page)).toBeLessThanOrEqual(1);
    });

    test('every column heading is visible on a wide desktop', async ({ page }) => {
        await page.setViewportSize({ width: 1440, height: 900 });
        await page.goto(SKILL_TRACKS_PATH);
        const headings = page.locator('.content table').first().locator('th');
        await expect(headings).toHaveCount(TRACK_COLUMNS.length);
        for (let index = 0; index < TRACK_COLUMNS.length; index += 1) {
            await expect(headings.nth(index)).toBeVisible();
        }
    });

    test('nothing scrolls sideways in the awkward tablet band', async ({ page }) => {
        await page.setViewportSize(TABLET_SCREEN);
        await page.goto(SKILL_TRACKS_PATH);
        expect(await widestHorizontalOverflow(page)).toBeLessThanOrEqual(1);
    });

    test('rows restack with their column names on a phone', async ({ page }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.goto(SKILL_TRACKS_PATH);

        expect(await widestHorizontalOverflow(page)).toBeLessThanOrEqual(1);

        const firstCell = page
            .locator('.content table td[data-label="Hunter/Gatherer"]')
            .first();
        await expect(firstCell).toBeVisible();

        // The column name is rendered by ::before from data-label.
        const renderedLabel = await firstCell.evaluate(
            (cell) => getComputedStyle(cell, '::before').content
        );
        expect(renderedLabel).toContain('Hunter/Gatherer');
    });

    test('narrow tables restack too and keep every value', async ({ page }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.goto(
            '/tarmar/reference/public-rules/characters/prior-experience/'
        );
        const levelsTable = page.locator('.content table').first();
        await expect(levelsTable).toHaveAttribute('data-columns', '3');
        // Ten experience levels, three cells each, all still rendered.
        await expect(levelsTable.locator('td')).toHaveCount(30);
        expect(await widestHorizontalOverflow(page)).toBeLessThanOrEqual(1);
    });
});
