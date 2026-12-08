/**
 * E2E for the gate's hint after repeated wrong passphrases (issue #55).
 *
 * What only a browser proves: that after GATE_HINT_AFTER_WRONG_GUESSES wrong
 * submits on the real gate page the hint is drawn, visible, under "The doors
 * remain shut." The unit tests (common/tests/test_gate.py GateHintTest) pin
 * the counting -- no hint below the threshold, the hint from it on, the hint
 * on the 429 -- and are not repeated here. The browser arrives from an
 * address of this worker's own (e2e/django.js specClientAddress), so no
 * other spec's guesses, and no other spec's release of its row, reach the
 * counter the hint is drawn from; on the address every spec shares,
 * gate-post-guard.spec.js deleted that row in its `finally` while this spec
 * was guessing. A retry in the same worker may still meet a counter its
 * earlier attempt charged, so this spec asserts only that the hint is
 * present after its own guesses, never that it was absent before, and it
 * deletes its own row when the test ends, so retries and back-to-back runs
 * inside the limiter's window start from zero.
 *
 * The hints are configuration, not code: config/gate-hints.txt, loaded into
 * settings.GATE_HINTS at startup, and one is drawn at random for every
 * response (issue #77), so the spec checks membership, not one sentence. The
 * hints and the threshold are read from the running settings rather than
 * mirrored here: the file is Spencer's to edit, with no Python and no spec.
 *
 * The tests after it are the pictured door on a phone (issue #312), once for
 * each screen in PHONE_SCREENS: the picture clear of the card, the line under
 * the hint naming where to write, and the page fitting the screen in every
 * state it has, the lockout included. The unit tests
 * (common/tests/test_gate_door.py) pin when the line shows and what it says;
 * what only a browser proves is that it is drawn, that a thumb can hit it,
 * and that everything fits.
 */

const { test, expect } = require('./fixtures');
const {
    readDjangoJson,
    runDjangoShell,
    specClientAddress,
    clientAddressHeaders,
} = require('./django');

const WRONG_PASSPHRASE = 'gandalf';

/**
 * settings.GATE_HINTS and settings.GATE_HINT_AFTER_WRONG_GUESSES, as the server
 * in hand has them, with the gate's path and the limiter's counter key for
 * `clientAddress` (common/gate.py, common/middleware.py), so neither is
 * retyped here. The shell prints its own "N objects imported" line first, so
 * the values follow a marker, the way seedCharacterFromExport reads an id.
 * @param {string} clientAddress
 * @returns {{hints: string[], wrongGuessesBeforeHint: number, path: string, counterKey: string, guessingBudget: number, helpAddress: string}}
 */
function gateHintSettings(clientAddress) {
    return readDjangoJson(`
import json
from django.conf import settings
from common.gate import GATE_PATH
from common.middleware import GateRateLimitMiddleware, gate_counter_key
from common.refusal_words import refusal_words
print('GATE_HINT_SETTINGS', json.dumps({
    'hints': list(settings.GATE_HINTS),
    'wrongGuessesBeforeHint': settings.GATE_HINT_AFTER_WRONG_GUESSES,
    'path': GATE_PATH,
    'counterKey': gate_counter_key(${JSON.stringify(clientAddress)}),
    'guessingBudget': GateRateLimitMiddleware.MAX_ATTEMPTS,
    'helpAddress': refusal_words().gate.help_address,
}))
`, 'GATE_HINT_SETTINGS');
}

/**
 * Give the door one wrong passphrase and wait for its answer.
 *
 * The click waits for the navigation it starts, so whatever is checked next
 * runs against the new document; the response wait is there so a POST the
 * click did not start is never mistaken for one it did.
 * @param {import('@playwright/test').Page} page - showing the door's form
 * @param {string} path - the gate's own path, from gateHintSettings
 * @returns {Promise<import('@playwright/test').Response>} the gate's answer
 */
async function guessWrong(page, path) {
    await page.locator('input[name="passphrase"]').fill(WRONG_PASSPHRASE);
    const [answer] = await Promise.all([
        page.waitForResponse(response =>
            response.request().method() === 'POST' && new URL(response.url()).pathname === path),
        page.click('button[type="submit"]'),
    ]);
    return answer;
}

/** Release the wrong guesses this spec charged against its own address. */
function releaseGateGuesses(counterKey) {
    runDjangoShell(`
from common.models import RateLimitCounter
deleted, _ = RateLimitCounter.objects.filter(key=${JSON.stringify(counterKey)}).delete()
print(f'Released {deleted} gate counter row(s) for the spec client')
`);
}

test('the gate offers its hint under the refusal after enough wrong guesses', async ({ browser }, testInfo) => {
    // The shared `page` fixture answers the gate before every test, so a
    // visitor who has not is a context of this spec's own, arriving from this
    // worker's address.
    const clientAddress = specClientAddress(testInfo);
    const { hints, wrongGuessesBeforeHint, path, counterKey } = gateHintSettings(clientAddress);
    const context = await browser.newContext({
        extraHTTPHeaders: clientAddressHeaders(clientAddress),
    });
    try {
        const page = await context.newPage();
        await page.goto('/tarmar/');
        const passphraseField = page.locator('input[name="passphrase"]');
        await expect(passphraseField).toBeVisible();

        expect(wrongGuessesBeforeHint).toBeGreaterThan(0);
        expect(hints.length).toBeGreaterThan(0);
        for (let guess = 0; guess < wrongGuessesBeforeHint; guess += 1) {
            await guessWrong(page, path);
            await expect(page.locator('.error')).toBeVisible();
        }

        const hint = page.locator('.hint');
        await expect(hint).toBeVisible();
        expect(hints).toContain((await hint.textContent()).trim());
    } finally {
        // The release first: it is what the header promises, and it must not
        // depend on the browser context closing cleanly.
        releaseGateGuesses(counterKey);
        await context.close();
    }
});

/**
 * The screens the pictured door is held to. An upright phone is what it shows
 * of a page while the browser's own bars are up, and there every state has
 * to share one screen, with the picture above the card. On its side a phone
 * is too short to promise one screen for whatever a hint may say, so there
 * nothing may scroll sideways and the picture has to stand beside the card
 * where the screen is wide enough for the two. The smallest phone on its
 * side is not: its picture goes above the card if the card leaves a
 * thumbnail's room, which depends on the font, so the spec says nothing of
 * whether it is drawn. The last is an upright phone whose keyboard has
 * shrunk the page: short, like a phone on its side, too narrow for the two
 * side by side, and with no room above the card either.
 * `picture` is where the picture is before any guess. `pictureWithHint` is
 * true where the layout leaves it room whatever the hint and the font: on a
 * phone, where the card with its longest hint still leaves a third of the
 * screen, and beside the card, where the picture's size never depends on
 * what the card holds. A small phone is left out on purpose: there a long
 * hint in a wide font may take the picture's room, and the page is right to
 * give it up.
 */
const PHONE_SCREENS = [
    { name: 'a phone', width: 390, height: 664, oneScreen: true, picture: 'above', pictureWithHint: true },
    { name: 'a small phone', width: 320, height: 568, oneScreen: true, picture: 'above', pictureWithHint: false },
    { name: 'a phone on its side', width: 844, height: 390, oneScreen: false, picture: 'beside', pictureWithHint: true },
    { name: 'a small phone on its side', width: 664, height: 390, oneScreen: false, picture: 'beside', pictureWithHint: true },
    { name: 'the smallest phone on its side', width: 568, height: 320, oneScreen: false, picture: 'above, if there is room', pictureWithHint: false },
    { name: 'a phone with its keyboard up', width: 360, height: 300, oneScreen: false, picture: 'left out', pictureWithHint: false },
];
/** The least a control may measure, top to bottom, for a thumb to hit it. */
const TOUCH_TARGET_HEIGHT = 44;
/** The smallest text a phone leaves alone when a field takes focus. */
const FIELD_FONT_SIZE = 16;
/**
 * A wide typeface forced on the whole page, so the fit is measured in more
 * than the font this machine happens to have: the page asks for the system's
 * sans-serif, which is narrow here and wide on the Linux machines that run
 * this spec for a merge. Verdana where there is one, DejaVu Sans where not.
 */
const WIDE_FONT = '* { font-family: Verdana, "DejaVu Sans", sans-serif !important; }';

/**
 * Nothing scrolls sideways, and on an upright phone the page is one screen.
 * @param {import('@playwright/test').Page} page
 * @param {{oneScreen: boolean}} screen - one of PHONE_SCREENS
 * @param {string} state - names the state in a failure
 */
async function expectToFit(page, screen, state) {
    const size = await page.evaluate(() => ({
        pageWidth: document.documentElement.scrollWidth,
        pageHeight: document.documentElement.scrollHeight,
        screenWidth: document.documentElement.clientWidth,
        screenHeight: window.innerHeight,
    }));
    expect(size.pageWidth, `${state}: scrolls sideways`).toBeLessThanOrEqual(size.screenWidth);
    if (screen.oneScreen) {
        expect(size.pageHeight, `${state}: taller than the screen`).toBeLessThanOrEqual(size.screenHeight);
    }
}

/**
 * The page fits in the font it asks for and in a wide one.
 * @param {import('@playwright/test').Page} page
 * @param {{oneScreen: boolean}} screen - one of PHONE_SCREENS
 * @param {string} state - names the state in a failure
 * @param {((state: string) => Promise<void>)?} alsoExpect - anything else
 *     that has to hold in each font, given the state's name for a failure
 */
async function expectToFitInEitherFont(page, screen, state, alsoExpect = null) {
    await expectToFit(page, screen, state);
    if (alsoExpect) await alsoExpect(state);
    const wideFont = await page.addStyleTag({ content: WIDE_FONT });
    try {
        await expectToFit(page, screen, `${state}, in a wide font`);
        if (alsoExpect) await alsoExpect(`${state}, in a wide font`);
    } finally {
        await wideFont.evaluate(style => style.remove());
    }
}

/**
 * The page fits whichever hint the server might have drawn.
 *
 * The hint on the page was drawn at random, and the hints are not one
 * length, so a fit measured on it alone would pass or fail with the draw.
 * Each configured hint is written into the hint's own paragraph in turn and
 * the fit asserted for every one, in either font. The page is left showing
 * the last of them.
 * @param {import('@playwright/test').Page} page - showing a hint
 * @param {{oneScreen: boolean}} screen - one of PHONE_SCREENS
 * @param {string[]} hints - settings.GATE_HINTS
 * @param {string} state - names the state in a failure
 * @param {((state: string) => Promise<void>)?} alsoExpect - anything else
 *     that has to hold for every hint in each font
 */
async function expectToFitWithAnyHint(page, screen, hints, state, alsoExpect = null) {
    const hintParagraph = page.locator('.hint');
    for (const [index, hint] of hints.entries()) {
        await hintParagraph.evaluate((paragraph, text) => { paragraph.textContent = text; }, hint);
        await expectToFitInEitherFont(page, screen, `${state}, hint ${index + 1} of ${hints.length}`, alsoExpect);
    }
}

/**
 * The control is tall enough for a thumb.
 * @param {import('@playwright/test').Locator} control
 * @param {string} name - names the control in a failure
 */
async function expectTouchTarget(control, name) {
    const box = await control.boundingBox();
    expect(box, `${name} is not drawn`).not.toBeNull();
    expect(box.height, `${name} is too short to touch`).toBeGreaterThanOrEqual(TOUCH_TARGET_HEIGHT);
}

for (const screen of PHONE_SCREENS) {
    test(`on ${screen.name} the pictured door fits and says where to write under its hint`, async ({ browser }, testInfo) => {
        const clientAddress = specClientAddress(testInfo);
        const {
            hints, wrongGuessesBeforeHint, path, counterKey, guessingBudget, helpAddress,
        } = gateHintSettings(clientAddress);
        const context = await browser.newContext({
            viewport: { width: screen.width, height: screen.height },
            extraHTTPHeaders: clientAddressHeaders(clientAddress),
        });
        try {
            const page = await context.newPage();
            await page.goto('/tarmar/');
            const passphraseField = page.locator('input[name="passphrase"]');
            const enter = page.locator('button[type="submit"]').first();
            const picture = page.locator('.door-picture img');
            const card = page.locator('.door-card');
            const help = page.locator('.help');

            /**
             * Wherever the picture is drawn, it is clear of the card: above
             * it, or beside it on a phone on its side. A card that needs the
             * room may have squeezed it out altogether, which is no overlap.
             */
            const expectPictureClearOfCard = async () => {
                if (!await picture.isVisible()) return;
                const pictureBox = await picture.boundingBox();
                const cardBox = await card.boundingBox();
                if (screen.picture === 'beside') {
                    expect(pictureBox.x + pictureBox.width).toBeLessThanOrEqual(cardBox.x);
                } else {
                    expect(pictureBox.y + pictureBox.height).toBeLessThanOrEqual(cardBox.y);
                }
            };

            // The door before any guess: the picture has loaded, with no
            // passphrase given, and is where this screen has room for it.
            await expect(passphraseField).toBeVisible();
            expect(await picture.evaluate(image => image.complete && image.naturalWidth > 0)).toBe(true);
            if (screen.picture === 'left out') {
                await expect(picture).toBeHidden();
            } else if (screen.picture === 'above' || screen.picture === 'beside') {
                await expect(picture).toBeVisible();
            }
            await expectPictureClearOfCard();
            await expect(enter).toHaveText('Enter');
            await expectTouchTarget(passphraseField, 'the passphrase field');
            await expectTouchTarget(enter, 'Enter');
            const fieldFontSize = await passphraseField.evaluate(field => parseFloat(getComputedStyle(field).fontSize));
            expect(fieldFontSize).toBeGreaterThanOrEqual(FIELD_FONT_SIZE);
            // A page that was only fetched never carries the line, whatever the
            // counter holds, so its absence here is safe to assert on a retry.
            await expect(help).toHaveCount(0);
            await expectToFitInEitherFont(page, screen, 'the door before any guess');

            expect(wrongGuessesBeforeHint).toBeGreaterThan(0);
            expect(guessingBudget).toBeGreaterThan(wrongGuessesBeforeHint);
            expect(hints.length).toBeGreaterThan(0);
            for (let guess = 1; guess <= wrongGuessesBeforeHint; guess += 1) {
                await guessWrong(page, path);
                await expect(page.locator('.error')).toBeVisible();
            }

            // From the guess the hint starts at: the line under it, its address a
            // link that opens an email, and the page fitting whatever the hint.
            // (The guesses before it draw the same page without those two
            // paragraphs, so a fit here is a fit there.)
            const hint = page.locator('.hint');
            const address = help.locator('a');
            await expect(hint).toBeVisible();
            await expect(help).toBeVisible();
            await expect(address).toHaveText(helpAddress);
            await expect(address).toHaveAttribute('href', `mailto:${helpAddress}`);
            const hintBox = await hint.boundingBox();
            const helpBox = await help.boundingBox();
            expect(hintBox.y + hintBox.height).toBeLessThanOrEqual(helpBox.y);
            await expectTouchTarget(address, 'the address in the help line');
            await expectPictureClearOfCard();
            // Where the layout leaves the picture room whatever the card
            // holds, a hint must not take it away: the rule that leaves a
            // squeezed picture out would pass every other check here if it
            // left this one out too.
            const expectPictureStillDrawn = screen.pictureWithHint
                ? async (state) => {
                    await expect(picture, `${state}: the picture is gone`).toBeVisible();
                    await expectPictureClearOfCard();
                }
                : null;
            await expectToFitWithAnyHint(
                page, screen, hints, 'the door with its hint and help line', expectPictureStillDrawn,
            );

            // Spend the rest of the budget, a retry's earlier guesses included:
            // the door answers until the count is full, then the lockout page
            // does, carrying the same line.
            let answer = null;
            for (let guess = wrongGuessesBeforeHint; guess <= guessingBudget; guess += 1) {
                answer = await guessWrong(page, path);
                if (answer.status() === 429) break;
            }
            expect(answer.status()).toBe(429);
            await expect(page.locator('.hint')).toBeVisible();
            await expect(address).toHaveText(helpAddress);
            await expect(address).toHaveAttribute('href', `mailto:${helpAddress}`);
            await expectTouchTarget(address, 'the address on the lockout page');
            for (const wayOn of await page.locator('.ways-on a').all()) {
                await expectTouchTarget(wayOn, `"${await wayOn.textContent()}" on the lockout page`);
            }
            await expectToFitWithAnyHint(page, screen, hints, 'the lockout page');
        } finally {
            releaseGateGuesses(counterKey);
            await context.close();
        }
    });
}
