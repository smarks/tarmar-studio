/**
 * The board holds still while a spell is aimed (#365, #368).
 *
 * The line that says whom the spell would strike runs from a few words to
 * several lines, and it is above the board. Here the board is pressed hex
 * after hex with the pointer left where it pressed, in windows of each kind
 * the page lays out differently: the board must be where it was, so that the
 * next press lands where it is pointed, and what is drawn must be the hex
 * aimed at, not a neighbour that slid under the pointer.
 */

const { test, expect } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { openTheWizardsStage, stageSpell } = require('./wizard-stage');
const { BESIDE_ALL_THREE, FOE_AT, FRIEND_AT, placeToAim } = require('./place-to-aim');
const { whollyOnScreen } = require('./battle-turn');
const { menuWords, menuLine } = require('./turn-menu');

/** Names that take the line onto more lines than one. */
const LONG_NAMES = {
    friend: 'Bartholomew of the Three Bridges, Sworn to Wend',
    foe: 'Marguerite Undershaw, Warden of the Lower Gates',
};

/** Hexes with nobody by them, with one by them, and with all three. */
const PRESSED = [[-3, 0], BESIDE_ALL_THREE, [-3, 1], FRIEND_AT, [4, -1], FOE_AT, [0, -1]];

/**
 * Windows wide or narrow, high or low; `pins` where the menu is pinned once
 * the spell is open. Where the room kept for the line leaves too little for
 * the menu, it comes off as the spell opens, and not at an aim.
 */
const WINDOWS = [
    // High enough that the menu shows whole.
    { width: 1920, height: 2200, pins: true },
    { width: 1920, height: 1200, pins: true },
    { width: 1280, height: 720, pins: true },
    { width: 1280, height: 620, pins: true },
    { width: 700, height: 900, pins: true },
    { width: 700, height: 620, pins: false },
    { width: 844, height: 390, pins: false },
    { width: 390, height: 844, pins: false },
];

/** The middle of `locator` in the window, to the pixel. */
const middleOf = (locator) => locator.evaluate((node) => {
    const { left, top, width, height } = node.getBoundingClientRect();
    return { x: Math.round(left + width / 2), y: Math.round(top + height / 2) };
});

/**
 * Where the board is in the window, and how large, as it is laid out. Not
 * rounded: the browser draws it on whole pixels, so a small part of one moves
 * it by one or not at all, as the height of what is above it has it.
 */
const placeOf = (board) => board.evaluate((node) => {
    const { left, top, width, height } = node.getBoundingClientRect();
    return [left, top, width, height];
});

/** Once the page has been laid out and measured again after a change. */
const settled = (page) => page.evaluate(() => new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
}));

async function openWithLongNames(adminPage, browser, name, placing = {}) {
    const page = await openTheWizardsStage(adminPage, browser, uniqueName(name), {
        fighters: 2,
        beforeTurn: (id) => { placeToAim(id, { names: LONG_NAMES, ...placing }); },
    });
    const panel = page.locator('#turn-panel');
    return {
        page,
        panel,
        ball: stageSpell(page, 'Fire Ball'),
        confirm: panel.locator('.turn-confirm'),
        board: page.locator('#battle-arena'),
        hexAt: ([q, r]) => page.locator(`.arena-aim-hex[data-hex="${q},${r}"]`),
        pinned: () => page.locator('#battle-pinned').evaluate(
            (block) => getComputedStyle(block).position === 'sticky'
        ),
    };
}

test.describe('The board while a spell is aimed', () => {
    test('stays where it is, and shows the hex aimed at', async ({ adminPage, browser }) => {
        test.setTimeout(150000);
        const { page, ball, confirm, board, hexAt, pinned } = await openWithLongNames(
            adminPage, browser, 'E2E Aim still'
        );
        for (const { pins, ...size } of WINDOWS) {
            await test.step(`${size.width} by ${size.height}`, async () => {
                await page.mouse.move(0, 0);
                await page.setViewportSize(size);
                await page.evaluate(() => window.scrollTo(0, 0));
                await ball.row.click();
                await ball.aHex.click();
                // What the keyboard is on is on the screen.
                expect(await whollyOnScreen(page.locator(':focus'))).toBe(true);
                expect(await pinned()).toBe(pins);
                const place = await placeOf(board);
                let presses = 0;
                for (const hex of PRESSED) {
                    if (!await whollyOnScreen(hexAt(hex))) { continue; }
                    presses += 1;
                    const { x, y } = await middleOf(hexAt(hex));
                    await page.mouse.click(x, y);
                    await expect(hexAt(hex)).toHaveAttribute('aria-pressed', 'true');
                    await settled(page);
                    expect(await placeOf(board)).toEqual(place);
                    expect(await pinned()).toBe(pins);
                    expect(await middleOf(page.locator('.arena-struck-full')))
                        .toEqual(await middleOf(hexAt(hex)));
                    if (pins) { expect(await whollyOnScreen(confirm)).toBe(true); }
                }
                expect(presses).toBeGreaterThan(2);
                // Closed, for the next window.
                await ball.row.click();
                await expect(page.locator('.arena-aim')).toHaveCount(0);
            });
        }
        await page.context().close();
    });

    test('stays at the first aim too, which brings the choice of mana', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const { page, panel, ball, board, hexAt, pinned } = await openWithLongNames(
            adminPage, browser, 'E2E Aim first', { befriended: false }
        );
        // Safari does not keep the reader's place when what is above it grows.
        await page.addStyleTag({ content: '* { overflow-anchor: none !important; }' });
        for (const { pins, ...size } of [
            // A monitor on its end, where the menu shows whole and could grow.
            { width: 1000, height: 2600, pins: true },
            { width: 390, height: 844, pins: false },
        ]) {
            await test.step(`${size.width} by ${size.height}`, async () => {
                await page.setViewportSize(size);
                await page.evaluate(() => window.scrollTo(0, 0));
                await ball.row.click();
                await expect(panel.locator('.turn-push-amount')).toHaveCount(0);
                await board.evaluate((node) => {
                    if (node.getBoundingClientRect().bottom > window.innerHeight) {
                        node.scrollIntoView({ block: 'start' });
                    }
                });
                // Scrolled on, a pinned menu has the board stuck beneath it.
                if (pins) { await page.evaluate(() => window.scrollTo(0, 200)); }
                await settled(page);
                if (pins) {
                    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(20);
                }
                expect(await pinned()).toBe(pins);
                const place = await placeOf(board);
                const { x, y } = await middleOf(hexAt(BESIDE_ALL_THREE));
                await page.mouse.click(x, y);
                await expect(panel.locator('.turn-push-amount')).not.toHaveCount(0);
                await settled(page);
                expect(await placeOf(board)).toEqual(place);
                expect(await middleOf(page.locator('.arena-struck-full')))
                    .toEqual(await middleOf(hexAt(BESIDE_ALL_THREE)));
                await ball.row.click();
                await expect(page.locator('.arena-aim')).toHaveCount(0);
            });
        }
        await page.context().close();
    });

    test('by the step buttons on a touch screen, beneath a pinned menu', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const { page, ball, board, hexAt, pinned } = await openWithLongNames(
            adminPage, browser, 'E2E Aim touch'
        );
        const devtools = await page.context().newCDPSession(page);
        await devtools.send('Emulation.setTouchEmulationEnabled', { enabled: true });
        await page.setViewportSize({ width: 1180, height: 820 });
        expect(await page.evaluate(() => matchMedia('(pointer: coarse)').matches)).toBe(true);
        await ball.row.click();
        await ball.aHex.click();
        expect(await pinned()).toBe(true);
        const step = (direction) => page.locator('#arena-aim-bar').getByRole('button', {
            name: menuLine(menuWords().panel.aim_step, { direction }), exact: true,
        });
        expect(await whollyOnScreen(step('west'))).toBe(true);
        expect(await whollyOnScreen(board)).toBe(true);
        const place = await placeOf(board);
        await step('west').click();
        await expect(hexAt(BESIDE_ALL_THREE)).toHaveAttribute('aria-pressed', 'true');
        expect(await placeOf(board)).toEqual(place);

        // On to the board's edge, where the button keeps the keyboard.
        for (let steps = 0; steps < 20; steps += 1) {
            if (await step('west').getAttribute('aria-disabled')) { break; }
            await step('west').press('Enter');
            await expect(step('west')).toBeFocused();
        }
        await expect(step('west')).toHaveAttribute('aria-disabled', 'true');
        expect(await placeOf(board)).toEqual(place);
        await page.context().close();
    });
});
