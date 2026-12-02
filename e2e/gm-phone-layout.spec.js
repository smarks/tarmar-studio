/**
 * E2E for the Game Master page on a phone (issue #206).
 *
 * At 375 x 812 the conversation got 212px, about a quarter of the screen: the
 * session search, the mode's description, the session's name and the command
 * bar took the rest, and base.css's stacked form put Send on a row of its own.
 * Those tools now fold behind one control in the mode strip, Tools, which a
 * keyboard reaches and which says whether it is open (aria-expanded). Sizes
 * are measured, never assumed.
 */

const { test, expect, TEST_USER } = require('./fixtures');
const { runDjangoShell, readDjangoJson } = require('./django');

const PHONE = { width: 375, height: 812 };
const DESKTOP = { width: 1440, height: 900 };

/**
 * The least share of the window the conversation may take on a phone. The
 * header, the trail and the footer are the site's, on every page, and take
 * 185px (23%) at this size; the chat's own column leaves the conversation
 * 58% with its tools folded. Half the window is "most of the screen", fails
 * the old layout's 26% by a wide margin, and leaves room for the message box
 * to grow a line or a notice to land without the check failing.
 */
const CONVERSATION_SHARE_MINIMUM = 0.5;

/** The session the spec opens, by a name it removes it by afterwards. */
const SESSION_NAME = 'Phone layout check';
/** Enough turns that the transcript scrolls on a phone. */
const TURNS = 30;

/** The tools that fold, by the ids Tools names in aria-controls. */
const FOLDED_TOOLS = ['#gm-mode-note', '#gm-session-header', '#gm-command-bar'];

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
        // The mode stays named and switchable without opening anything.
        await expect(page.locator('#gm-mode-select')).toBeVisible();
        const overflow = await page.evaluate(
            () => document.scrollingElement.scrollHeight - window.innerHeight,
        );
        expect(overflow).toBeLessThanOrEqual(1);
    });

    test('Tools opens and closes the session tools from the keyboard', async ({ authenticatedPage: page }) => {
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

    test('on a desktop nothing folds and there is no Tools control', async ({ authenticatedPage: page }) => {
        await page.setViewportSize(DESKTOP);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);

        await expect(page.locator('#gm-tools-toggle')).toBeHidden();
        for (const selector of FOLDED_TOOLS) {
            await expect(page.locator(selector)).toBeVisible();
        }
    });
});
