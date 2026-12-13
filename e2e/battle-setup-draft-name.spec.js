/**
 * E2E for a resumed battle draft being called by its name (issue #339, item 27).
 *
 * The setup page's heading, title and trail said "New battle" even for a
 * draft that had been named and left, which made a resumed draft look like a
 * fresh one. Only an unnamed draft is a "New battle" now.
 */

const { test, expect, untilAnswered, POSTS } = require('./fixtures');
const { uniqueName } = require('./unique-name');

test('a named draft is called by its name when the setup page is reopened', async ({ adminPage: page }) => {
    const battleName = uniqueName('E2E Siege');
    await page.goto('/tarmar/battles/');
    await page.click('.battle-list-masthead button[type="submit"]');
    await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);
    // A new draft arrives with its default name (tarmar-studio #331), and is
    // called by it from the start.
    const defaultName = await page.locator('input[name="name"]').inputValue();
    await expect(page.locator('h1')).toHaveText(defaultName);

    const nameInput = page.locator('input[name="name"]');
    await nameInput.fill(battleName);
    await untilAnswered(nameInput, POSTS.setupUpdate, () => nameInput.blur());

    await page.reload();

    await expect(page.locator('h1')).toHaveText(battleName);
    await expect(page.locator('.breadcrumb [aria-current="page"]')).toHaveText(battleName);
    await expect(page).toHaveTitle(new RegExp(battleName));
});
