/**
 * The home page's two paths and its guide to the site (issue #312).
 *
 * The page a visitor meets once past the passphrase: what the game is, a path
 * for the curious and one for the player, and a row for every part of the
 * site. The unit tests (accounts/tests/test_home_page.py) pin what the page
 * says and where each link leads. What only a browser proves is how it sits
 * on a screen: both paths, buttons and all, on a phone's first screen; the
 * guide's rows stacked on a phone and run across a laptop; every link tall
 * enough for a thumb; nothing scrolling sideways; and the paths leading where
 * they say when clicked.
 *
 * The page's words are configuration, so nothing here is found by its text:
 * the paths by their ids, the guide's rows by their data-guide keys, and the
 * invitation's two buttons by their classes (./play-invitation).
 */

const { test, expect, loginAs, scrollsSideways, TEST_WATCHER } = require('./fixtures');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, LAPTOP_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const { GUIDE_ROWS } = require('./home-guide');
const {
    CURIOUS_PATH, CURIOUS_BUTTON, LOG_IN_BUTTON, CREATE_ACCOUNT_BUTTON,
} = require('./play-invitation');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');
const { runDjangoShell, readDjangoJson } = require('./django');

const HOME_URL = '/tarmar/';

const PLAY_PATH = '#path-play';
const PATH_BUTTONS = '.home-path .path-actions .button';

/**
 * A player whose name is as long as an account's can be, with no space to
 * break at. The sign-up form takes fewer characters, so the account is made
 * in the Django shell, the name padded out to the column's own length.
 * @param {import('@playwright/test').TestInfo} testInfo
 * @returns {{username: string, password: string}}
 */
function createLongNamedPlayer(testInfo) {
    const seed = specAccount('longname', 'longname-pass-312', testInfo);
    const { username } = readDjangoJson(`
import json
from django.contrib.auth import get_user_model
User = get_user_model()
longest = User._meta.get_field('username').max_length
username = ${JSON.stringify(seed.username)}.ljust(longest, 'w')
user, _created = User.objects.get_or_create(username=username)
user.set_password(${JSON.stringify(seed.password)})
user.save()
print('LONG_NAMED_PLAYER', json.dumps({'username': username}))
`, 'LONG_NAMED_PLAYER');
    return { username, password: seed.password };
}

/**
 * Both paths end, buttons and all, on the first screen.
 * @param {import('@playwright/test').Page} page - at the top of the home page
 * @param {string} state - names the state in a failure
 */
async function expectBothPathsOnTheFirstScreen(page, state) {
    const screenHeight = page.viewportSize().height;
    for (const path of [CURIOUS_PATH, PLAY_PATH]) {
        const box = await page.locator(path).boundingBox();
        expect(box, `${state}: ${path} is not drawn`).not.toBeNull();
        expect(box.y + box.height, `${state}: ${path} runs below the first screen`)
            .toBeLessThanOrEqual(screenHeight);
    }
}

/**
 * Every row of the guide stacks: its name, then what it is, then its account.
 * @param {import('@playwright/test').Page} page
 */
async function expectGuideRowsStacked(page) {
    const rows = await page.locator(GUIDE_ROWS).all();
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
        const key = await row.getAttribute('data-guide');
        const name = await row.locator('.guide-name').boundingBox();
        const line = await row.locator('.guide-line').boundingBox();
        const account = await row.locator('.guide-account').boundingBox();
        expect(name.y + name.height, `${key}: its line is not under its name`).toBeLessThanOrEqual(line.y);
        expect(line.y + line.height, `${key}: its account is not under its line`).toBeLessThanOrEqual(account.y);
    }
}

test.describe('the home page for a visitor who is not signed in', () => {
    test('a phone\'s first screen holds both paths, and every link is tall enough for a thumb', async ({ page }) => {
        await page.setViewportSize(PHONE_SCREEN);
        await page.goto(HOME_URL);

        await expect(page.locator(`${PLAY_PATH} ${LOG_IN_BUTTON}`)).toBeVisible();
        await expect(page.locator(`${PLAY_PATH} ${CREATE_ACCOUNT_BUTTON}`)).toBeVisible();
        await inEitherFont(page, async (font) => {
            await expectBothPathsOnTheFirstScreen(page, `signed out${font}`);
            expect(await scrollsSideways(page), `the home page scrolls sideways${font}`).toBe(false);
        });
        for (const button of await page.locator(PATH_BUTTONS).all()) {
            await expectTouchTarget(button, `the button "${await button.textContent()}"`);
        }
        for (const name of await page.locator(`${GUIDE_ROWS} .guide-name`).all()) {
            await expectTouchTarget(name, `the guide's link "${await name.textContent()}"`);
        }
        for (const link of await page.locator('.guide-also a').all()) {
            await expectTouchTarget(link, `the link "${await link.textContent()}" under the guide`);
        }
        await expectGuideRowsStacked(page);
    });

    test('on a small phone the guide stacks and nothing scrolls sideways', async ({ page }) => {
        await page.setViewportSize(SMALL_PHONE_SCREEN);
        await page.goto(HOME_URL);

        await inEitherFont(page, async (font) => {
            expect(await scrollsSideways(page), `the home page scrolls sideways${font}`).toBe(false);
            await expectGuideRowsStacked(page);
        });
    });

    test('on a laptop the paths stand side by side and the guide\'s rows run across', async ({ page }) => {
        await page.setViewportSize(LAPTOP_SCREEN);
        await page.goto(HOME_URL);

        const curious = await page.locator(CURIOUS_PATH).boundingBox();
        const play = await page.locator(PLAY_PATH).boundingBox();
        expect(play.y).toBe(curious.y);
        expect(play.x).toBeGreaterThanOrEqual(curious.x + curious.width);
        await expectBothPathsOnTheFirstScreen(page, 'signed out on a laptop');
        const row = page.locator(GUIDE_ROWS).first();
        const name = await row.locator('.guide-name').boundingBox();
        const line = await row.locator('.guide-line').boundingBox();
        const account = await row.locator('.guide-account').boundingBox();
        expect(line.x).toBeGreaterThanOrEqual(name.x + name.width);
        expect(account.x).toBeGreaterThanOrEqual(line.x + line.width);
        expect(await scrollsSideways(page)).toBe(false);
    });

    test('the curious path opens the Introduction', async ({ page }) => {
        await page.goto(HOME_URL);
        const introduction = await page.locator(CURIOUS_BUTTON).getAttribute('href');
        await page.locator(CURIOUS_BUTTON).click();
        await page.waitForURL(url => url.pathname === introduction);
        expect(new URL(page.url()).pathname).toBe(introduction);
        // The reference answers a page it does not have with a 200 and no
        // entry of its contents marked as open, so the address alone proves
        // nothing: the page has to be the one its contents list marks.
        await expect(page.locator('.sidebar a.active')).toHaveAttribute('href', introduction);
        await expect(page.locator('article.content h1')).toBeVisible();
    });

    test('the play path leads to the login page and to the sign-up page', async ({ page }) => {
        await page.goto(HOME_URL);
        await page.locator(`${PLAY_PATH} ${LOG_IN_BUTTON}`).click();
        await expect(page).toHaveURL(/\/tarmar\/accounts\/login\/$/);

        await page.goto(HOME_URL);
        await page.locator(`${PLAY_PATH} ${CREATE_ACCOUNT_BUTTON}`).click();
        await expect(page).toHaveURL(/\/tarmar\/accounts\/register\/$/);
    });
});

test.describe('the home page for a visitor who is signed in', () => {
    test('the second path leads to the journal, and both still share a phone\'s first screen', async ({ page }) => {
        await loginAs(page, TEST_WATCHER);
        await page.setViewportSize(PHONE_SCREEN);
        await page.goto(HOME_URL);

        // No invitation: the one button on the second path is the journal's.
        await expect(page.locator(`${PLAY_PATH} ${LOG_IN_BUTTON}`)).toHaveCount(0);
        await expect(page.locator(`${PLAY_PATH} ${CREATE_ACCOUNT_BUTTON}`)).toHaveCount(0);
        const journalButton = page.locator(`${PLAY_PATH} .button`);
        await expect(journalButton).toHaveCount(1);
        await inEitherFont(page, async (font) => {
            await expectBothPathsOnTheFirstScreen(page, `signed in${font}`);
            expect(await scrollsSideways(page), `the home page scrolls sideways${font}`).toBe(false);
        });
        await expectTouchTarget(journalButton, 'the journal button');

        await journalButton.click();
        await expect(page).toHaveURL(/\/tarmar\/journal\/$/);
        await expect(page.locator('#journal-heading')).toBeVisible();
    });

    test('a name as long as an account can have, with no space in it, never pushes the page sideways', async ({ page }, testInfo) => {
        const player = createLongNamedPlayer(testInfo);
        try {
            await loginAs(page, player);
            for (const screen of [SMALL_PHONE_SCREEN, PHONE_SCREEN, LAPTOP_SCREEN]) {
                await page.setViewportSize(screen);
                await page.goto(HOME_URL);
                // The second path says the whole name, broken wherever it must be.
                await expect(page.locator(`${PLAY_PATH} p`)).toContainText(player.username);
                await inEitherFont(page, async (font) => {
                    expect(
                        await scrollsSideways(page),
                        `the home page scrolls sideways at ${screen.width}px${font}`
                    ).toBe(false);
                });
                const path = await page.locator(PLAY_PATH).boundingBox();
                expect(path.x + path.width).toBeLessThanOrEqual(screen.width);
            }
        } finally {
            runDjangoShell(deleteSpecAccountsScript([player]));
        }
    });
});
