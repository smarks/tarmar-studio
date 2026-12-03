/**
 * E2E for the two roles' names (issue #198).
 *
 * Spencer's decision of 2026-12-02: the person running the table is the Game
 * Master, informally the DM, and the AI carries an AI- prefix on both, so a
 * newcomer can tell the person from the AI. The names come from
 * config/role-names.toml, read here through role-names.js, so these checks
 * hold whatever the site is configured to call the roles: the header badge
 * and the profile's role checkbox name the person, and the chat page names
 * the AI in its title, its trail, its menu link and the label on its replies.
 */

const { test, expect } = require('./fixtures');
const { ROLE_NAMES } = require('./role-names');

/** The header badge whose whole text is ``name`` (hasText alone matches
 * substrings, and "Admin" holds "dm"). */
function badge(page, name) {
    const exact = new RegExp(`^${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`);
    return page.locator('header .role-badge').filter({ hasText: exact });
}

function sseBody(fullResponse) {
    return [
        `data: ${JSON.stringify({ token: fullResponse })}`,
        '',
        `data: ${JSON.stringify({ done: true, full_response: fullResponse })}`,
        '',
    ].join('\n');
}

test.describe('role names', () => {
    test('the header badge and the profile checkbox name the person informally', async ({ adminPage: page }) => {
        await page.goto('/tarmar/accounts/profile/');

        await expect(badge(page, ROLE_NAMES.human.informal)).toHaveCount(1);
        await expect(page.locator('label[for="id_is_dm"]')).toHaveText(ROLE_NAMES.human.informal);
        await expect(page.getByRole('checkbox', { name: ROLE_NAMES.human.informal, exact: true })).toBeChecked();
    });

    test('a player carries no badge for the person running the table', async ({ authenticatedPage: page }) => {
        await page.goto('/tarmar/');

        await expect(page.locator('header .role-badge').first()).toBeVisible();
        await expect(badge(page, ROLE_NAMES.human.informal)).toHaveCount(0);
    });

    test('the chat page names the AI with its prefix, and so do its replies', async ({ authenticatedPage: page }) => {
        await page.goto('/tarmar/gm/');

        await expect(page).toHaveTitle(`${ROLE_NAMES.ai.formal} — Tarmar Studio`);
        await expect(page.locator('.breadcrumb [aria-current="page"]')).toHaveText(ROLE_NAMES.ai.formal);
        await expect(page.locator('#menu a.submenu', { hasText: ROLE_NAMES.ai.informal })).toHaveText(ROLE_NAMES.ai.informal);
        await expect(page.locator('#gm-mode-indicator .gm-mode-name')).toContainText(ROLE_NAMES.ai.informal);

        await page.route('**/tarmar/gm/stream/', (route) => route.fulfill({
            status: 200, contentType: 'text/event-stream', body: sseBody('The gate is shut.'),
        }));
        await page.fill('#user-input', 'I knock on the gate');
        await page.click('#send-btn');

        const reply = page.locator('.message.assistant').last();
        await expect(reply).toContainText('The gate is shut.');
        await expect(reply.locator('.message-role')).toHaveText(ROLE_NAMES.ai.informal);
        await expect(page.locator('.message.user .message-role').last()).toHaveText('You');
    });
});
