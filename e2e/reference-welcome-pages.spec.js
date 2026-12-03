/**
 * The welcome pages open with their welcome (issue #197).
 *
 * The Introduction and Get Started each opened with a developer version line
 * ("Version <date>, committed to main as <commit>") before their first
 * sentence. A logged-out newcomer reads the heading and then the prose; the
 * build's version stays in the site footer, where it is shown on purpose.
 */

const fs = require('fs');
const path = require('path');
const { test, expect } = require('./fixtures');

// One pattern, shared with reference/tests/test_no_version_stamps.py, which
// reads the same file and tests each source line as this spec tests each
// rendered block. No u flag: \W, \d and \b stay ASCII, as the Python side
// compiles it with re.ASCII, so the two catch the same lines.
const VERSION_STAMP = new RegExp(
    fs
        .readFileSync(path.join(__dirname, '..', 'reference', 'tests', 'version_stamp_pattern.txt'), 'utf8')
        .trim(),
    'i',
);
// Every block of rendered prose, each tested on its own like a source line.
const PROSE_BLOCKS = ':is(h1, h2, h3, h4, p, li, td, th, blockquote)';

const WELCOME_PAGES = [
    { url: '/tarmar/reference/introduction/', heading: 'Welcome to Tarmar' },
    { url: '/tarmar/reference/get-started/', heading: 'Get Started' },
];

test.describe('Welcome pages', () => {
    for (const { url, heading } of WELCOME_PAGES) {
        test(`${heading} opens with prose, not a version line`, async ({ page }) => {
            await page.goto(url);
            const article = page.locator('main article.content');
            await expect(article.locator('h1')).toContainText(heading);
            // The paragraph straight after the heading is the first prose.
            const firstParagraph = article.locator('h1 + p');
            await expect(firstParagraph).toBeVisible();
            await expect(firstParagraph).not.toContainText(VERSION_STAMP);
            const blocks = await article.locator(PROSE_BLOCKS).allTextContents();
            expect(blocks.length).toBeGreaterThan(1);
            expect(blocks.filter((block) => VERSION_STAMP.test(block.trim()))).toEqual([]);
        });
    }
});
