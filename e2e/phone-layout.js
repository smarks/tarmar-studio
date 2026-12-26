/**
 * What the specs that hold a page to a phone share: the screens they measure
 * on, the least a control may measure for a thumb, and a second, wider font
 * to measure in.
 *
 * The pages ask for the system's sans-serif, which is narrow on the machines
 * the specs are written on and wide on the Linux machines that run them for a
 * merge. A fit measured in one font alone says nothing of the other, so a
 * check of how a page fits runs through inEitherFont.
 */

const { expect } = require('./fixtures');

/** What a phone shows of a page while the browser's own bars are up. */
const PHONE_SCREEN = { width: 390, height: 664 };
/** The same of the smallest phone still in use. */
const SMALL_PHONE_SCREEN = { width: 320, height: 568 };
/** A tablet held upright: inside the pages' tablet band, outside the phone's. */
const TABLET_SCREEN = { width: 820, height: 1180 };
/** A laptop, for what a spec holds a page to once there is room. */
const LAPTOP_SCREEN = { width: 1280, height: 800 };
/** The least a control may measure, top to bottom, for a thumb to hit it. */
const TOUCH_TARGET_HEIGHT = 44;
/** A wide typeface forced on the whole page: Verdana where there is one, DejaVu Sans where not. */
const WIDE_FONT = '* { font-family: Verdana, "DejaVu Sans", sans-serif !important; }';
/** What inEitherFont adds to a state's name for the second run. */
const IN_A_WIDE_FONT = ', in a wide font';

/**
 * Run a check in the font the page asks for, then again in a wide one.
 * @param {import('@playwright/test').Page} page
 * @param {(font: string) => Promise<void>} check - given '' for the page's
 *     own font and IN_A_WIDE_FONT for the wide one, to name a failure by
 */
async function inEitherFont(page, check) {
    await check('');
    const wideFont = await page.addStyleTag({ content: WIDE_FONT });
    try {
        await check(IN_A_WIDE_FONT);
    } finally {
        await wideFont.evaluate(style => style.remove());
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

module.exports = {
    PHONE_SCREEN,
    SMALL_PHONE_SCREEN,
    TABLET_SCREEN,
    LAPTOP_SCREEN,
    TOUCH_TARGET_HEIGHT,
    inEitherFont,
    expectTouchTarget,
};
