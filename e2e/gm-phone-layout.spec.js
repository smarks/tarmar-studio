/**
 * E2E for the Game Master page on a phone (issue #206).
 *
 * At 375 x 812 the conversation got 212px, about a quarter of the screen: the
 * session search, the mode's description, the session's name and the command
 * bar took the rest, and base.css's stacked form put Send on a row of its own.
 * Those tools now fold behind one control in the mode strip, "Session tools",
 * which a keyboard reaches and which says whether it is open (aria-expanded).
 * They fold from the first paint, never show and then vanish, stay open while
 * anything in them shows an error, and fold nothing without JavaScript. The
 * message box and Send share a row at every width. Sizes are measured, never
 * assumed.
 */

const {
    test, expect, TEST_USER, loginAs, passGateOnCurrentPage, untilAnswered, POSTS,
} = require('./fixtures');
const { runDjangoShell, readDjangoJson } = require('./django');

const PHONE = { width: 375, height: 812 };
const DESKTOP = { width: 1440, height: 900 };

/**
 * The least share of the window the conversation may take on a phone. The
 * header, the trail and the footer are the site's, on every page, and take
 * 185px (23%) at this size; the chat's own column leaves the conversation
 * 58% with its tools folded. 55% is "most of the screen" with a margin, fails
 * the old layout's 26% by a wide one, and still fails if any one of the
 * folded tools (the command bar alone is 45px, 6%) comes back unfolded.
 */
const CONVERSATION_SHARE_MINIMUM = 0.55;

/** Where the page's script is served, held back to see the first paint. */
const CHAT_SCRIPT = /\/js\/chat\.js(\?|$)/;
/** Where the session's name is saved, answered with a refusal. */
const SESSION_SAVE = '**/tarmar/gm/save/';
/** The refusal, in words the spec invents. */
const SAVE_REFUSAL = 'That name could not be kept';

/**
 * Whether Send sits on the message box's row, beside it: its top within the
 * box's height and its left edge past the box's right one.
 * @param {import('@playwright/test').Page} page
 */
async function expectSendBesideBox(page) {
    const box = await page.locator('#user-input').boundingBox();
    const send = await page.locator('#send-btn').boundingBox();
    expect(send.y).toBeGreaterThanOrEqual(box.y - 1);
    expect(send.y).toBeLessThan(box.y + box.height);
    expect(send.x).toBeGreaterThanOrEqual(box.x + box.width);
}

/**
 * A page for the test account with JavaScript turned off, through the gate
 * and logged in.
 * @param {import('@playwright/test').Browser} browser
 */
async function pageWithoutScripts(browser) {
    const context = await browser.newContext({
        javaScriptEnabled: false,
        baseURL: test.info().project.use.baseURL,
    });
    const page = await context.newPage();
    await page.goto('/tarmar/');
    await passGateOnCurrentPage(page);
    await loginAs(page, TEST_USER);
    return { context, page };
}

/** The session the spec opens, by a name it removes it by afterwards. */
const SESSION_NAME = 'Phone layout check';
/** Enough turns that the transcript scrolls on a phone. */
const TURNS = 30;

/** The tools that fold, by ids the control names in aria-controls. */
const FOLDED_TOOLS = ['#gm-mode-note', '#gm-session-header', '#gm-command-bar'];
/** The phone bar's session search, which folds inside the session menu. */
const FOLDED_SEARCH = '#session-menu-picker-search';

/**
 * Make the spec's session for the test account and return its id.
 * @returns {number}
 */
function createSession() {
    const username = JSON.stringify(TEST_USER.username);
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from gm.models import GMSession
user = get_user_model().objects.get(username=${username})
GMSession.objects.filter(user=user, name=${JSON.stringify(SESSION_NAME)}).delete()
history = []
for index in range(${TURNS}):
    history.append({'role': 'user', 'content': f'I look around, turn {index}.'})
    history.append({'role': 'assistant', 'content': f'The road runs on, turn {index}.'})
session = GMSession.objects.create(user=user, name=${JSON.stringify(SESSION_NAME)}, mode='play')
session.history = history
session.save()
print('SESSION_ID', json.dumps(session.pk))
`.trim(), 'SESSION_ID');
}

/** Remove the spec's session, so later specs for this account never meet it. */
function removeSession() {
    const username = JSON.stringify(TEST_USER.username);
    runDjangoShell(`
from django.contrib.auth import get_user_model
from gm.models import GMSession
user = get_user_model().objects.get(username=${username})
GMSession.objects.filter(user=user, name=${JSON.stringify(SESSION_NAME)}).delete()
`.trim());
}

test.describe('the Game Master page on a phone (issue #206)', () => {
    let sessionId;

    test.beforeAll(() => {
        sessionId = createSession();
    });

    test.afterAll(() => {
        removeSession();
    });

    test('the conversation takes most of the screen and the reply box is in view', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(PHONE);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);

        const toggle = page.locator('#gm-tools-toggle');
        await expect(toggle).toBeVisible();
        await expect(toggle).toHaveAttribute('aria-expanded', 'false');
        for (const selector of FOLDED_TOOLS) {
            await expect(page.locator(selector)).toBeHidden();
        }

        const conversation = await page.locator('#messages').boundingBox();
        expect(conversation.height / PHONE.height).toBeGreaterThanOrEqual(
            CONVERSATION_SHARE_MINIMUM,
        );
        await expect(page.locator('#user-input')).toBeInViewport();
        await expect(page.locator('#send-btn')).toBeInViewport();
        await expectSendBesideBox(page);
        // The mode stays named and switchable without opening anything.
        await expect(page.locator('#gm-mode-select')).toBeVisible();
        const overflow = await page.evaluate(
            () => document.scrollingElement.scrollHeight - window.innerHeight,
        );
        expect(overflow).toBeLessThanOrEqual(1);
    });

    test('the control names what it folds', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(PHONE);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);

        const toggle = page.locator('#gm-tools-toggle');
        await expect(toggle).toHaveText('Session tools');
        const controlled = (await toggle.getAttribute('aria-controls')).split(/\s+/);
        for (const id of controlled) {
            await expect(page.locator(`#${id}`)).toHaveCount(1);
        }
        for (const selector of FOLDED_TOOLS) {
            expect(controlled).toContain(selector.slice(1));
        }
        // The session search folds inside the menu the control names.
        const menu = page.locator(`#${controlled[0]}`);
        await expect(menu.locator(FOLDED_SEARCH)).toHaveCount(1);
    });

    test('the tools are folded from the first paint, before chat.js runs', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(PHONE);
        let release;
        const held = new Promise((resolve) => { release = resolve; });
        await page.route(CHAT_SCRIPT, async (route) => {
            await held;
            await route.continue();
        });
        await page.goto(`/tarmar/gm/?session=${sessionId}`, { waitUntil: 'commit' });
        await page.locator('#gm-command-bar').waitFor({ state: 'attached' });

        // chat.js has not run: the page carries no state of its own yet.
        expect(await page.locator('.chat-page').getAttribute('data-session-tools')).toBeNull();
        await expect(page.locator('#gm-tools-toggle')).toBeVisible();
        for (const selector of [...FOLDED_TOOLS, FOLDED_SEARCH]) {
            await expect(page.locator(selector)).toBeHidden();
        }

        release();
        await expect(page.locator('.chat-page')).toHaveAttribute('data-session-tools', 'closed');
        for (const selector of FOLDED_TOOLS) {
            await expect(page.locator(selector)).toBeHidden();
        }
    });

    test('a failed save keeps the tools open, or opens them, with the error in view', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(PHONE);
        await page.route(SESSION_SAVE, (route) => route.fulfill({
            status: 400,
            contentType: 'application/json',
            body: JSON.stringify({ ok: false, error: SAVE_REFUSAL }),
        }));
        await page.goto(`/tarmar/gm/?session=${sessionId}`);
        const toggle = page.locator('#gm-tools-toggle');
        const error = page.locator('#gm-session-header .autosave-error');

        // Tapping the control to fold the tools is what takes the focus from
        // the name, so the refusal comes back after they have folded.
        await toggle.click();
        await page.fill('#session-name', 'A name the server refuses');
        await untilAnswered(page, POSTS.sessionSave, () => toggle.click(), { expectStatus: 400 });
        await expect(error).toContainText(SAVE_REFUSAL);
        await expect(error).toBeVisible();
        await expect(toggle).toHaveAttribute('aria-expanded', 'true');

        // While it shows, the control does not fold them over it, and says
        // why in its label (configured, so read rather than repeated here),
        // which still fits the phone's width.
        await expect(toggle).not.toHaveText('Session tools');
        await toggle.click();
        await expect(error).toBeVisible();
        await expect(toggle).toHaveAttribute('aria-expanded', 'true');
        await expect(toggle).toBeInViewport({ ratio: 1 });
        const sideways = await page.evaluate(
            () => document.scrollingElement.scrollWidth - window.innerWidth,
        );
        expect(sideways).toBeLessThanOrEqual(0);
    });

    test('the control opens and closes the session tools from the keyboard', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(PHONE);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);

        const toggle = page.locator('#gm-tools-toggle');
        await toggle.focus();
        await page.keyboard.press('Enter');
        await expect(toggle).toHaveAttribute('aria-expanded', 'true');
        for (const selector of FOLDED_TOOLS) {
            await expect(page.locator(selector)).toBeVisible();
        }
        await expect(page.locator('#session-menu-picker-search')).toBeVisible();
        await expect(page.locator('#session-name')).toHaveValue(SESSION_NAME);
        // Every control the tools hold is reachable once they are open.
        const roll = page.locator('#gm-command-bar [data-command="roll"]');
        await roll.focus();
        await expect(roll).toBeFocused();
        await expect(page.locator('#user-input')).toBeInViewport();

        await toggle.focus();
        await page.keyboard.press('Space');
        await expect(toggle).toHaveAttribute('aria-expanded', 'false');
        for (const selector of FOLDED_TOOLS) {
            await expect(page.locator(selector)).toBeHidden();
        }
    });

    test('folding the tools keeps the latest turn in view', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(PHONE);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);
        const lastTurn = page.locator('#messages .message').last();
        await expect(lastTurn).toBeInViewport();
        // The page lands at the very end, though the footer parsed after
        // chat.js shrinks the transcript's box once it has scrolled.
        await expect.poll(() => page.evaluate(() => {
            const messages = document.getElementById('messages');
            return messages.scrollHeight - messages.scrollTop - messages.clientHeight;
        })).toBeLessThanOrEqual(2);

        await page.click('#gm-tools-toggle');
        await expect(page.locator('#gm-command-bar')).toBeVisible();
        await expect(lastTurn).toBeInViewport();
        await page.click('#gm-tools-toggle');
        await expect(page.locator('#gm-command-bar')).toBeHidden();
        await expect(lastTurn).toBeInViewport();
    });

    test('/save opens the folded tools at the session name', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(PHONE);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);
        await expect(page.locator('#session-name')).toBeHidden();

        await page.fill('#user-input', '/save');
        await page.keyboard.press('Enter');
        await expect(page.locator('#gm-tools-toggle')).toHaveAttribute('aria-expanded', 'true');
        await expect(page.locator('#session-name')).toBeVisible();
        await expect(page.locator('#session-name')).toBeFocused();
    });

    test('on a desktop nothing folds, there is no control, and Send sits beside the box', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(DESKTOP);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);

        await expect(page.locator('#gm-tools-toggle')).toBeHidden();
        for (const selector of FOLDED_TOOLS) {
            await expect(page.locator(selector)).toBeVisible();
        }
        await expectSendBesideBox(page);
    });

    test('without JavaScript nothing folds, and the mode control keeps one row', async ({ browser }) => {
        const { context, page } = await pageWithoutScripts(browser);
        try {
            await page.setViewportSize(PHONE);
            await page.goto(`/tarmar/gm/?session=${sessionId}`);
            await expect(page.locator('#gm-tools-toggle')).toBeHidden();
            for (const selector of [...FOLDED_TOOLS, FOLDED_SEARCH]) {
                await expect(page.locator(selector)).toBeVisible();
            }

            await page.setViewportSize(DESKTOP);
            const select = await page.locator('#gm-mode-select').boundingBox();
            const button = await page.locator('.gm-mode-switch button[type="submit"]').boundingBox();
            // The button sits beside the select, not under it.
            expect(button.y).toBeLessThan(select.y + select.height);
            expect(button.x).toBeGreaterThanOrEqual(select.x + select.width);
            await expectSendBesideBox(page);
        } finally {
            await context.close();
        }
    });
});
