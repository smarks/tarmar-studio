/**
 * A finished battle says who won and how each loser went down (#366), the
 * moment it ends and on a reload, on the battle page and in the Game Master's
 * Battle tab; a restart takes it away. It stands above the board, outside the
 * block the page pins (#359), so it fits every window that block was fitted to
 * and takes none of the room the board and the log have.
 */

const { test, expect, advanceTurn, untilAnswered, POSTS } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { battleWord } = require('./rulings');
const { awaited } = require('./battle-turn');
const { WINDOWS } = require('./battle-windows');
const { measurePinned, scrollToFoot, placeOf, expectKept } = require('./reading-place');
const { seedRunawayEnding } = require('./runaway-ending');

/** How far under the pinned block the line being read stands, or near it. */
const READ_AT = 60;

/** The result names the winner, and what put the loser down. */
async function expectResult(page, { winner, loser, spell }) {
    const result = page.locator('#battle-result');
    await expect(result).toBeVisible();
    await expect(result.locator('.battle-result-headline'))
        .toHaveText(battleWord('battle_result', 'winner', { name: winner }));
    await expect(result.locator('li')).toHaveText([
        battleWord('battle_result', 'fallen_because', {
            name: loser,
            state: battleWord('figure_state', 'unconscious'),
            cause: battleWord('battle_result', 'own_runaway', { spell }),
        }),
    ]);
}

test('the result is said as the battle ends, on a reload, and not after a restart', async ({ adminPage: page }) => {
    const fight = seedRunawayEnding(uniqueName('Result'));
    await page.goto(`/tarmar/battles/${fight.battle}/`);
    await expect(page.locator('#battle-result')).toBeHidden();
    await advanceTurn(page);
    await expectResult(page, fight);
    await page.reload();
    await expectResult(page, fight);
    await page.click('#restart-battle');
    await page.click('#restart-confirm');
    await expect(page.locator('#battle-turn')).toHaveText('0');
    await expect(page.locator('#battle-result')).toBeHidden();
});

test('the Game Master\'s Battle tab says the same', async ({ adminPage: page }) => {
    const fight = seedRunawayEnding(uniqueName('Result in a session'));
    await page.goto(`/tarmar/gm/?session=${fight.session}`);
    await page.click('#gm-panel-tab-battle');
    await expect(page.locator('#battle-result')).toBeHidden();
    await advanceTurn(page);
    await expectResult(page, fight);
    await page.reload();
    await expectResult(page, fight);
});

for (const longNames of [false, true]) {
    test(`the result is whole, and clear of the bar, in every window${longNames ? ', with long names' : ''}`,
        async ({ adminPage: page }) => {
            test.setTimeout(120000);
            const fight = seedRunawayEnding(uniqueName('Result fits'), { longNames });
            await measurePinned(page);
            await page.goto(`/tarmar/battles/${fight.battle}/`);
            await advanceTurn(page);
            const result = page.locator('#battle-result');
            for (const [width, height] of WINDOWS) {
                await page.setViewportSize({ width, height });
                // Opened afresh: a reload would keep the last window's scroll.
                await page.goto('about:blank');
                await page.goto(`/tarmar/battles/${fight.battle}/`);
                await expectResult(page, fight);
                // Nothing is waited for: no menu, and no way to one.
                await expect(page.locator('#turn-panel')).toBeHidden();
                await expect(page.locator('#menu-return')).toBeHidden();
                const { between, right, clipped } = await result.evaluate((box) => ({
                    between: box.getBoundingClientRect().top
                        - document.querySelector('#battle-pinned').getBoundingClientRect().bottom,
                    right: box.getBoundingClientRect().right - window.innerWidth,
                    clipped: box.scrollWidth - box.clientWidth,
                }));
                const where = `at ${width}x${height}`;
                expect(between, `${where}, under the bar`).toBeGreaterThanOrEqual(0);
                expect(right, `${where}, within the window`).toBeLessThanOrEqual(0);
                expect(clipped, `${where}, within its own edges`).toBeLessThanOrEqual(0);
                // Scrolled up to the bar it is still whole on the screen, and
                // the board follows it.
                await scrollToFoot(result, 'top', 0);
                expect(await result.evaluate((box) => {
                    const { top, bottom } = box.getBoundingClientRect();
                    return top >= window.coveredTo() - 1 && bottom <= window.innerHeight;
                }), `${where}, whole`).toBe(true);
                expect(await page.locator('.battle-layout').evaluate((layout) => (
                    layout.getBoundingClientRect().top
                        - document.querySelector('#battle-result').getBoundingClientRect().bottom
                )), `${where}, above the board`).toBeGreaterThanOrEqual(0);
            }
        });
}

for (const size of [
    { width: 1280, height: 800 }, { width: 1147, height: 1064 }, { width: 800, height: 900 },
]) {
    test(`at ${size.width}x${size.height}, the choice that ends the battle takes the menu and leaves the reader's line`,
        async ({ adminPage: page }) => {
            const fight = seedRunawayEnding(
                uniqueName('Last choice'), { winnerPlayed: true, linesBefore: 60 }
            );
            await measurePinned(page);
            await page.setViewportSize(size);
            await page.goto(`/tarmar/battles/${fight.battle}/`);
            await advanceTurn(page);
            expect(await awaited(page, '')).toBe(fight.winner);
            const pinned = page.locator('#battle-pinned');
            await expect(pinned).toHaveCSS('position', 'sticky');
            await page.locator('#turn-panel .turn-option:not(:disabled)').first().click();

            const line = page.locator('#battle-log li.battle-event', { hasText: 'Line 30 from' });
            await line.evaluate((item) => item.scrollIntoView({ block: 'center' }));
            await scrollToFoot(line, 'top', READ_AT);
            const id = await line.getAttribute('id');
            const reading = await placeOf(page, id);
            // Partway down the log, whose top is behind the menu.
            expect(reading.top).toBeGreaterThan(reading.foot);
            expect((await placeOf(page, 'battle-log')).top).toBeLessThan(reading.foot);
            const withMenu = (await pinned.boundingBox()).height;

            // Pressed where it stands, in the pinned block: Playwright's own
            // click may scroll, and the reader's place with it.
            await untilAnswered(page, POSTS.act, () => (
                page.locator('.turn-confirm').evaluate((button) => button.click())
            ));
            await expectResult(page, fight);
            await expect(page.locator('#turn-panel')).toBeHidden();
            await expect(page.locator('#menu-return')).toBeHidden();
            expect((await pinned.boundingBox()).height).toBeLessThan(withMenu);
            await expectKept(page, reading);

            // The result came in above them, off the screen or behind the bar.
            // "Battle over" leads up to it.
            const result = page.locator('#battle-result');
            const inSight = () => result.evaluate((box) => (
                box.getBoundingClientRect().bottom > window.coveredTo()
            ));
            expect(await inSight()).toBe(false);
            const over = page.getByRole('button', { name: battleWord('control', 'battle_over') });
            await expect(over).toHaveAttribute('title', battleWord('turn_panel', 'to_result'));
            await over.click();
            await expect(result).toBeInViewport({ ratio: 1 });
            await expect(result).toBeFocused();
            const shown = await placeOf(page, 'battle-result');
            expect(shown.top).toBeGreaterThanOrEqual(shown.foot);
        });
}
