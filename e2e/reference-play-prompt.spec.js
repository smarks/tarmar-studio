/**
 * The invitation to play at the foot of a reference page (issue #312).
 *
 * Spencer's flow sends the curious from the home page into the compendium,
 * and a reader who decides to play finds the way in where the reading ends:
 * the home page's invitation, in a box under the article. The unit tests
 * (reference/tests/test_play_prompt.py) pin which pages carry it, for whom,
 * and what it says. What only a browser proves is how it sits on a screen:
 * under the article and not in the folded contents, inside the page on a
 * phone with its buttons wrapped and tall enough for a thumb, beside the
 * contents on a laptop, and gone for a visitor who is signed in. It is also
 * where axe reads a reference page: no other spec holds one to WCAG 2.1 AA,
 * and this one adds a named box to it.
 *
 * The spec reaches the Introduction the way a visitor does, by the home
 * page's first path, so no address is typed here; and the page's words are
 * configuration, so nothing is found by its text.
 */

const { test, expect, loginAs, scrollsSideways, TEST_WATCHER } = require('./fixtures');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, LAPTOP_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const { CURIOUS_BUTTON, LOG_IN_BUTTON, CREATE_ACCOUNT_BUTTON } = require('./play-invitation');
const { violations, describe } = require('./axe');

const HOME_URL = '/tarmar/';

const ARTICLE = 'main article.content';
const CONTENTS = '.sidebar';
const CONTENTS_TOGGLE = '#tocToggle';
const CONTENTS_LIST = '#tocList';
const PROMPT = '#play-prompt';
const PROMPT_BUTTONS = `${PROMPT} .button`;

/**
 * Open the Introduction as the home page's first path does.
 * @param {import('@playwright/test').Page} page
 */
async function followTheCuriousPath(page) {
    await page.goto(HOME_URL);
    await page.locator(CURIOUS_BUTTON).click();
    await expect(page.locator(`${ARTICLE} h1`)).toBeVisible();
}

/**
 * The box is inside the screen's width, and so is each button inside the
 * box, none drawn over another: side by side where there is room, the second
 * under the first where there is not.
 * @param {import('@playwright/test').Page} page
 * @param {string} state - names the state in a failure
 */
async function expectThePromptToFit(page, state) {
    const screenWidth = page.viewportSize().width;
    const prompt = await page.locator(PROMPT).boundingBox();
    expect(prompt, `${state}: the invitation is not drawn`).not.toBeNull();
    expect(prompt.x, `${state}: the box starts off the screen`).toBeGreaterThanOrEqual(0);
    expect(prompt.x + prompt.width, `${state}: the box runs off the screen`).toBeLessThanOrEqual(screenWidth);

    const buttons = [];
    for (const button of await page.locator(PROMPT_BUTTONS).all()) {
        buttons.push(await button.boundingBox());
    }
    expect(buttons.length, `${state}: the invitation has two buttons`).toBe(2);
    for (const button of buttons) {
        expect(button.x, `${state}: a button starts outside the box`).toBeGreaterThanOrEqual(prompt.x);
        expect(button.x + button.width, `${state}: a button runs outside the box`)
            .toBeLessThanOrEqual(prompt.x + prompt.width);
        expect(button.y + button.height, `${state}: a button hangs below the box`)
            .toBeLessThanOrEqual(prompt.y + prompt.height);
    }
    const [first, second] = buttons;
    const sideBySide = second.x >= first.x + first.width;
    const stacked = second.y >= first.y + first.height;
    expect(sideBySide || stacked, `${state}: one button is drawn over the other`).toBe(true);
    expect(await scrollsSideways(page), `${state}: the page scrolls sideways`).toBe(false);
}

test.describe('a reference page for a visitor who is not signed in', () => {
    test('on a phone the Introduction ends with the invitation, under the article and outside the contents', async ({ page }) => {
        await page.setViewportSize(PHONE_SCREEN);
        await followTheCuriousPath(page);

        const prompt = page.locator(PROMPT);
        await prompt.scrollIntoViewIfNeeded();
        await expect(prompt).toBeVisible();
        await expect(page.locator(`${PROMPT} ${LOG_IN_BUTTON}`)).toBeVisible();
        await expect(page.locator(`${PROMPT} ${CREATE_ACCOUNT_BUTTON}`)).toBeVisible();

        // The last thing in the article, after everything the page says.
        await expect(page.locator(`${ARTICLE} > :last-child`)).toHaveAttribute('id', 'play-prompt');
        await expect(page.locator(`${CONTENTS} ${PROMPT}`)).toHaveCount(0);
        // The contents are folded on a phone, and the box is below them
        // whether they are folded or open.
        await expect(page.locator(CONTENTS_LIST)).toBeHidden();
        for (const contents of ['folded', 'open']) {
            const contentsBox = await page.locator(CONTENTS).boundingBox();
            const articleBox = await page.locator(ARTICLE).boundingBox();
            const promptBox = await prompt.boundingBox();
            expect(articleBox.y, `contents ${contents}: the article is not under the contents`)
                .toBeGreaterThanOrEqual(contentsBox.y + contentsBox.height);
            expect(promptBox.y, `contents ${contents}: the invitation is not under the article's text`)
                .toBeGreaterThan(articleBox.y);
            if (contents === 'folded') {
                await page.locator(CONTENTS_TOGGLE).click();
                await expect(page.locator(CONTENTS_LIST)).toBeVisible();
            }
        }
        await page.locator(CONTENTS_TOGGLE).click();
        await expect(page.locator(CONTENTS_LIST)).toBeHidden();

        await inEitherFont(page, async (font) => {
            await expectThePromptToFit(page, `a phone${font}`);
        });
        for (const button of await page.locator(PROMPT_BUTTONS).all()) {
            await expectTouchTarget(button, `the button "${await button.textContent()}"`);
        }

        // The whole page, box included, as a screen reader and a low-vision
        // reader meet it.
        const found = await violations(page);
        expect(found, describe(found)).toEqual([]);
    });

    test('on a small phone the invitation still fits, its buttons wrapped', async ({ page }) => {
        await page.setViewportSize(SMALL_PHONE_SCREEN);
        await followTheCuriousPath(page);

        await inEitherFont(page, async (font) => {
            await expectThePromptToFit(page, `a small phone${font}`);
        });
        for (const button of await page.locator(PROMPT_BUTTONS).all()) {
            await expectTouchTarget(button, `the button "${await button.textContent()}"`);
        }
    });

    test('on a laptop the invitation stands in the article\'s column, beside the contents', async ({ page }) => {
        await page.setViewportSize(LAPTOP_SCREEN);
        await followTheCuriousPath(page);

        const contents = await page.locator(CONTENTS).boundingBox();
        const article = await page.locator(ARTICLE).boundingBox();
        const prompt = await page.locator(PROMPT).boundingBox();
        expect(prompt.x).toBeGreaterThanOrEqual(contents.x + contents.width);
        expect(prompt.x).toBeGreaterThanOrEqual(article.x);
        expect(prompt.x + prompt.width).toBeLessThanOrEqual(article.x + article.width);
        await expectThePromptToFit(page, 'a laptop');
    });

    test('the two buttons lead to the login page and to the sign-up page', async ({ page }) => {
        await followTheCuriousPath(page);
        const introduction = page.url();
        await page.locator(`${PROMPT} ${LOG_IN_BUTTON}`).click();
        await expect(page).toHaveURL(/\/tarmar\/accounts\/login\/$/);

        await page.goto(introduction);
        await page.locator(`${PROMPT} ${CREATE_ACCOUNT_BUTTON}`).click();
        await expect(page).toHaveURL(/\/tarmar\/accounts\/register\/$/);
    });
});

test.describe('a reference page for a visitor who is signed in', () => {
    test('the Introduction ends with its own last line and no invitation', async ({ page }) => {
        await loginAs(page, TEST_WATCHER);
        await page.setViewportSize(PHONE_SCREEN);
        await followTheCuriousPath(page);

        await expect(page.locator(`${ARTICLE} > :last-child`)).toBeVisible();
        await expect(page.locator(PROMPT)).toHaveCount(0);
        await expect(page.locator(LOG_IN_BUTTON)).toHaveCount(0);
        await expect(page.locator(CREATE_ACCOUNT_BUTTON)).toHaveCount(0);
        expect(await scrollsSideways(page)).toBe(false);
    });
});
