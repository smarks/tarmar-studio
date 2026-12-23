/**
 * A browser whose own text size is set, as a reader with large text has it.
 *
 * Text size is the browser's setting (Chromium's defaultFontSize), not page
 * zoom: the page's rem and em follow it, and so do its em media queries,
 * while the window keeps its width in pixels. Playwright sets it only at
 * launch, so a spec at a text size of its own launches a browser for it.
 */

const { chromium } = require('@playwright/test');

/** The browser's default text size, in pixels. */
const DEFAULT_TEXT = 16;
/** Twice the default: the largest text a spec holds the pages to. */
const DOUBLE_TEXT = DEFAULT_TEXT * 2;
/** The text sizes a reader can choose, from the default up to the largest. */
const TEXT_SIZES = [DEFAULT_TEXT, 20, 24, DOUBLE_TEXT];

/**
 * Launch a Chromium whose default text is ``textSize`` pixels.
 * @param {number} textSize
 * @returns {Promise<import('@playwright/test').Browser>} close it when done.
 */
function launchWithTextSize(textSize) {
    return chromium.launch({ args: [`--blink-settings=defaultFontSize=${textSize}`] });
}

module.exports = { DEFAULT_TEXT, DOUBLE_TEXT, TEXT_SIZES, launchWithTextSize };
