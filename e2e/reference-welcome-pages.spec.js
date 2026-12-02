/**
 * The welcome pages open with their welcome (issue #197).
 *
 * The Introduction and Get Started each opened with a developer version line
 * ("Version <date>, committed to main as <commit>") before their first
 * sentence. A logged-out newcomer reads the heading and then the prose; the
 * build's version stays in the site footer, where it is shown on purpose.
 */

const { test, expect } = require('./fixtures');

const VERSION_STAMP = /Version \d{4}-\d{2}-\d{2}|(?:committed|merged) to main as [0-9a-f]{7,40}/i;

const WELCOME_PAGES = [
    { path: '/tarmar/reference/introduction/', heading: 'Welcome to Tarmar' },
    { path: '/tarmar/reference/get-started/', heading: 'Get Started' },
];

test.describe('Welcome pages', () => {
    for (const { path, heading } of WELCOME_PAGES) {
        test(`${heading} opens with prose, not a version line`, async ({ page }) => {
            await page.goto(path);
            const article = page.locator('main article.content');
            await expect(article.locator('h1')).toContainText(heading);
            // The paragraph straight after the heading is the first prose.
            const firstParagraph = article.locator('h1 + p');
            await expect(firstParagraph).toBeVisible();
            await expect(firstParagraph).not.toContainText(VERSION_STAMP);
            await expect(article).not.toContainText(VERSION_STAMP);
        });
    }
});
