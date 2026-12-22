/**
 * The canon's books under the Reference overview (issue #425).
 *
 * Which books exist is the loaded canon's, not this repository's: the default
 * canon carries two stand-ins, one for everyone and one for Game Masters, and
 * the Tarmar canon carries whatever its manifest lists, which may be none. So
 * nothing here names a book. The spec reads the loaded manifest's download
 * addresses and which of them are for Game Masters alone from the server, then
 * holds the page to them: a guest and a player are offered exactly the public
 * books and a Game Master every book, in the manifest's order; each opens as a
 * PDF for a reader it is offered to; and a Game Master's book is not found for
 * a player or a guest. Only under the default canon does the spec know there
 * is at least one of each.
 *
 * The unit tests (reference/tests/test_books.py) pin the manifest, who may
 * have which book, and the page's markup. What only a browser proves is that
 * the links the page draws open, and that the block fits a phone.
 *
 * Each account signs in once here: the login limiter counts every sign-in
 * from the worker's address.
 */

const {
    test, expect, loginAs, passGateOnCurrentPage, loadedCanon, scrollsSideways,
    DEFAULT_CANON, TEST_USER, TEST_ADMIN,
} = require('./fixtures');
const { PHONE_SCREEN, SMALL_PHONE_SCREEN, inEitherFont } = require('./phone-layout');
const { violations, describe } = require('./axe');
const { readDjangoJsonOnce } = require('./django');

const OVERVIEW_URL = '/tarmar/reference/';
const BOOKS = '#reference-books';
const BOOK_LINKS = `${BOOKS} li a`;
const PDF = 'application/pdf';
const NOT_FOUND = 404;

/**
 * Open the overview and read the book links it offers.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>} each link's address, in the page's order
 */
async function offeredBooks(page) {
    await page.goto(OVERVIEW_URL);
    await expect(page.locator('main article.content h1')).toBeVisible();
    return page.locator(BOOK_LINKS).evaluateAll(
        (links) => links.map((link) => link.getAttribute('href'))
    );
}

/**
 * The loaded canon's books, as download addresses in the manifest's order:
 * those for everyone, and every one. Read from the server's own manifest
 * (reference.books.load_books), so a book the page wrongly offers or wrongly
 * hides is caught under any canon, and no title is written here.
 * @returns {{publicBooks: string[], everyBook: string[]}}
 */
function loadedBooks() {
    return readDjangoJsonOnce(`
import json
from django.urls import reverse
from reference.books import load_books
books = [
    (reverse("reference:book", args=[book.slug]), book.game_master_only)
    for book in load_books()
]
print("CANON_BOOKS " + json.dumps({
    "publicBooks": [address for address, private in books if not private],
    "everyBook": [address for address, _private in books],
}))
`, 'CANON_BOOKS');
}

/**
 * A page of its own, past the gate and signed in as ``account``.
 * @param {import('@playwright/test').Browser} browser
 * @param {string} baseURL
 * @param {{username: string, password: string}} account
 * @returns {Promise<import('@playwright/test').Page>}
 */
async function signedInPage(browser, baseURL, account) {
    const context = await browser.newContext({ baseURL });
    const page = await context.newPage();
    await page.goto('/');
    await passGateOnCurrentPage(page);
    await loginAs(page, account);
    return page;
}

/**
 * Ask for each address with the page's own cookies, and read the answers.
 * @param {import('@playwright/test').Page} page
 * @param {string[]} addresses
 * @returns {Promise<{address: string, status: number, type: string}[]>}
 */
async function answersTo(page, addresses) {
    const answers = [];
    for (const address of addresses) {
        const response = await page.request.get(address);
        answers.push({
            address,
            status: response.status(),
            type: response.headers()['content-type'] || '',
        });
    }
    return answers;
}

test.describe('the books under the Reference overview', () => {
    test('each reader is offered exactly the books they may have, and only those open', async ({ page: guest, browser, baseURL }) => {
        const { publicBooks, everyBook } = loadedBooks();
        const privateBooks = everyBook.filter((address) => !publicBooks.includes(address));
        const player = await signedInPage(browser, baseURL, TEST_USER);
        const gameMaster = await signedInPage(browser, baseURL, TEST_ADMIN);
        try {
            // Each reader is offered exactly the books the manifest gives them,
            // in its order: the public ones to a guest and a player, every one
            // to a Game Master.
            expect(await offeredBooks(guest), 'the books offered to a guest').toEqual(publicBooks);
            expect(await offeredBooks(player), 'the books offered to the player').toEqual(publicBooks);
            expect(await offeredBooks(gameMaster), 'the books offered to the Game Master')
                .toEqual(everyBook);

            // Every book opens, as a PDF, for a reader it is offered to.
            for (const [reader, page, addresses] of [
                ['the player', player, publicBooks],
                ['the Game Master', gameMaster, everyBook],
            ]) {
                for (const answer of await answersTo(page, addresses)) {
                    expect(answer.status, `${answer.address} for ${reader}`).toBe(200);
                    expect(answer.type, `${answer.address} for ${reader}`).toBe(PDF);
                }
            }
            // A Game Master's book is not there for anyone else.
            for (const [reader, page] of [['the player', player], ['a guest', guest]]) {
                for (const answer of await answersTo(page, privateBooks)) {
                    expect(answer.status, `${answer.address} for ${reader}`).toBe(NOT_FOUND);
                    expect(answer.type, `${answer.address} for ${reader}`).not.toBe(PDF);
                }
            }

            if (await loadedCanon(guest) === DEFAULT_CANON) {
                // The default canon's stand-ins: one for everyone, one more
                // for Game Masters.
                expect(publicBooks.length).toBeGreaterThanOrEqual(1);
                expect(privateBooks.length).toBeGreaterThanOrEqual(1);
            }
        } finally {
            await player.context().close();
            await gameMaster.context().close();
        }
    });

    for (const [screenName, screen] of [['a phone', PHONE_SCREEN], ['a small phone', SMALL_PHONE_SCREEN]]) {
        test(`on ${screenName} the list sits in the article and fits the screen`, async ({ page }) => {
            await page.setViewportSize(screen);
            const books = await offeredBooks(page);
            if (books.length === 0) {
                // Nothing offered to a guest under this canon: no block at all.
                await expect(page.locator(BOOKS)).toHaveCount(0);
                return;
            }
            const block = page.locator(BOOKS);
            await block.scrollIntoViewIfNeeded();
            await expect(block).toBeVisible();
            await expect(page.locator(`main article.content ${BOOKS}`)).toHaveCount(1);

            await inEitherFont(page, async (font) => {
                const state = `${screenName}${font}`;
                const blockBox = await block.boundingBox();
                expect(blockBox.x, `${state}: the list starts off the screen`).toBeGreaterThanOrEqual(0);
                expect(blockBox.x + blockBox.width, `${state}: the list runs off the screen`)
                    .toBeLessThanOrEqual(screen.width);
                for (const link of await page.locator(BOOK_LINKS).all()) {
                    const linkBox = await link.boundingBox();
                    expect(linkBox, `${state}: a book's link is not drawn`).not.toBeNull();
                    expect(linkBox.x + linkBox.width, `${state}: a book's link runs off the screen`)
                        .toBeLessThanOrEqual(screen.width);
                }
                expect(await scrollsSideways(page), `${state}: the page scrolls sideways`).toBe(false);
            });

            const found = await violations(page);
            expect(found, describe(found)).toEqual([]);
        });
    }
});
