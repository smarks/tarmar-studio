/**
 * The action menu stays on the screen while the battle waits on you
 * (tarmar-studio #359).
 *
 * The command bar was pinned and the menu under it was not: scrolled down to
 * the board or the log, the page showed a disabled "Waiting on X's move" and
 * no way to make it. The bar and the menu are one pinned block now, capped so
 * the board and the log are still there to use. A phone and a very short
 * window have no room for that, so there the way back to the menu is what
 * stays on the screen.
 *
 * Only a browser lays the page out, so each claim here is read from where
 * things stand in the window.
 */

const {
    test, expect, createBattleViaSetup, advanceTurn, confirmTurn, untilAnswered, POSTS,
} = require('./fixtures');
const { battleWord } = require('./rulings');
const { uniqueName } = require('./unique-name');
const {
    awaited, battleIdFromUrl, firstManualTurn, optionRow, secondFigureHolds, waitingOn,
} = require('./battle-turn');
const { FONTS, expectFont, inFont, wearFont } = require('./fonts');
const { measurePinned, scrollToFoot } = require('./reading-place');
const { openTheWizardsStage } = require('./wizard-stage');
const { runDjangoShell } = require('./django');

/** The window the issue was reported from. */
const REPORTED = { width: 1147, height: 1064 };
/** A laptop's screen. */
const LAPTOP = { width: 1280, height: 720 };
const PHONE = { width: 390, height: 844 };
/** The same phone on its side: wide enough to pin, far too short. */
const PHONE_SIDEWAYS = { width: 844, height: 390 };
/** The least height of board or log that is worth having under the menu. */
const USABLE_HEIGHT = 280;
/** Figures in the fight whose menus follow one another through a turn. */
const FIGHTERS = 6;

/**
 * Scroll the window to the event log, as a reader following the fight does:
 * its top under whatever is pinned, or at the window's top.
 * @param {import('@playwright/test').Page} page
 */
async function scrollToLog(page) {
    await page.locator('.battle-log-panel').evaluate((panel) => {
        panel.scrollIntoView();
        const block = document.querySelector('.battle-pinned').getBoundingClientRect();
        const below = Math.max(0, block.bottom + 12);
        window.scrollBy(0, panel.getBoundingClientRect().top - below);
    });
    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
}

/**
 * Whether the whole of ``locator`` is in the window with nothing drawn over
 * its middle.
 * @param {import('@playwright/test').Locator} locator
 * @returns {Promise<boolean>}
 */
function whollyOnScreen(locator) {
    return locator.evaluate((node) => {
        const { top, bottom, left, right } = node.getBoundingClientRect();
        const there = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
        return top >= 0 && bottom <= window.innerHeight
            && Boolean(there) && (node.contains(there) || there.contains(node));
    });
}

/**
 * Assert that the menu, its button and a usable board and log share the
 * window.
 *
 * A menu shorter than the one before it leaves the reader of the log where
 * they are, and the log's box, grown by as much, may end below the window:
 * ``wholeLog`` false asks only that the log begin on the screen.
 * @param {import('@playwright/test').Page} page
 * @param {{wholeLog?: boolean}} [wanted]
 */
async function expectMenuOverUsableBoard(page, { wholeLog = true } = {}) {
    const panel = page.locator('#turn-panel');
    expect(await whollyOnScreen(panel)).toBe(true);
    expect(await whollyOnScreen(panel.locator('.turn-confirm'))).toBe(true);
    const boxes = await page.evaluate(() => Object.fromEntries(
        ['.battle-pinned', '#battle-arena', '#battle-log'].map((selector) => {
            const { top, bottom } = document.querySelector(selector).getBoundingClientRect();
            return [selector, { top, bottom }];
        })
    ));
    const block = boxes['.battle-pinned'];
    for (const selector of ['#battle-arena', '#battle-log']) {
        const box = boxes[selector];
        expect(box.top, `${selector} starts below the menu`).toBeGreaterThanOrEqual(block.bottom);
        const mustShow = wholeLog || selector !== '#battle-log' ? box.bottom : box.top;
        expect(mustShow, `${selector} is in the window`)
            .toBeLessThanOrEqual(page.viewportSize().height);
    }
    const arena = boxes['#battle-arena'];
    expect(arena.bottom - arena.top).toBeGreaterThan(USABLE_HEIGHT);
}

/**
 * Rename a figure other than ``mover`` from elsewhere, and wait for this
 * page's poll to bring it.
 * @param {import('@playwright/test').Page} page
 * @param {string} mover
 */
async function renameTheOther(page, mover) {
    const renamed = uniqueName('Renamed');
    runDjangoShell(`
from battle.models import Battle
from battle.services import rename_combatant
battle = Battle.objects.get(pk=${battleIdFromUrl(page)})
other = battle.combatants.exclude(display_name=${JSON.stringify(mover)}).first()
rename_combatant(battle.pk, other.pk, ${JSON.stringify(renamed)})
`);
    await expect(page.locator('#battle-roster')).toContainText(renamed, { timeout: 10000 });
}

test.describe('The action menu while the battle waits on you (#359)', () => {
    for (const { rules, rulesProfile } of [
        { rules: 'Tarmar' }, { rules: 'classic', rulesProfile: 'classic-melee' },
    ]) {
        for (const viewport of [REPORTED, LAPTOP]) {
            for (const font of FONTS) {
                test(`stays over the board and the log, ${rules} at ${viewport.width}x${viewport.height}${inFont(font)}`,
                    async ({ adminPage: page }) => {
                        await wearFont(page.context(), font);
                        await page.setViewportSize(viewport);
                        await createBattleViaSetup(page, {
                            name: uniqueName('E2E MenuInView'), fighters: FIGHTERS, seed: 5,
                            controlMode: 'manual', rulesProfile,
                        });
                        await expectFont(page, font);
                        await advanceTurn(page);
                        const mover = await awaited(page, '');
                        await scrollToLog(page);
                        await expectMenuOverUsableBoard(page);

                        // A move is finished on the board: pick the option, the
                        // hex and take the action without scrolling anywhere.
                        const scrolledTo = await page.evaluate(() => window.scrollY);
                        const placing = rulesProfile
                            ? page.locator('#turn-panel .turn-option').first()
                            : optionRow(page, 'MOVE');
                        await placing.click();
                        if (!rulesProfile) {
                            const hexes = page.locator('#battle-arena .arena-destination');
                            await expect(hexes.first()).toBeVisible();
                            for (const hex of await hexes.all()) {
                                expect(await whollyOnScreen(hex)).toBe(true);
                            }
                            await hexes.first().click();
                            const bearing = page.locator('#turn-panel .turn-destination-line');
                            await expect(page.locator('.arena-destination.is-chosen')).toHaveCount(1);
                            expect(await whollyOnScreen(bearing)).toBe(true);
                        }
                        await expectMenuOverUsableBoard(page);
                        expect(await page.evaluate(() => window.scrollY)).toBe(scrolledTo);
                        await confirmTurn(page.locator('#turn-panel .turn-confirm'));

                        // Each next figure's menu is there in its place,
                        // whatever its name and its options make of its height.
                        let chosen = mover;
                        for (let left = FIGHTERS - 1; left > 0; left -= 1) {
                            chosen = await awaited(page, chosen);
                            const option = page.locator(
                                '#turn-panel .turn-option:not(:disabled):not(.turn-option-cast)'
                            ).first();
                            await expect(option).toBeVisible();
                            const wholeLog = left === FIGHTERS - 1;
                            await expectMenuOverUsableBoard(page, { wholeLog });
                            await expect(page.locator('#menu-return')).toBeHidden();
                            if (left > 1) {
                                await option.click();
                                await confirmTurn(page.locator('#turn-panel .turn-confirm'));
                            }
                        }
                    });
            }
        }
    }

    for (const font of FONTS) {
        test(`arrives clear of the board beside a log read from its heading${inFont(font)}`,
            async ({ adminPage: page }) => {
                test.setTimeout(60000);
                await wearFont(page.context(), font);
                await page.setViewportSize(REPORTED);
                await measurePinned(page);
                await createBattleViaSetup(page, {
                    name: uniqueName('E2E MenuArrives'), fighters: FIGHTERS, seed: 5,
                    controlMode: 'manual', rulesProfile: 'classic-melee',
                });
                await expectFont(page, font);
                // Two turns behind it, or the log has no reader to keep.
                for (let turn = 0; turn < 2; turn += 1) {
                    await advanceTurn(page);
                    let chosen = '';
                    for (let left = FIGHTERS; left > 0; left -= 1) {
                        chosen = await awaited(page, chosen);
                        await page.locator('#turn-panel .turn-option:not(:disabled)').first().click();
                        await confirmTurn(page.locator('#turn-panel .turn-confirm'));
                    }
                    await expect(page.locator('#turn-panel')).toBeHidden();
                }
                await page.reload();
                // The log's heading right under the bar, before any menu.
                await scrollToFoot(page.locator('.battle-log-panel'), 'top', 0);
                await untilAnswered(page, POSTS.advance, () => (
                    page.locator('#advance-turn').evaluate((button) => button.click())
                ));
                await awaited(page, '');
                await expectMenuOverUsableBoard(page, { wholeLog: false });
            });
    }

    test('holds the open spells and the scoring, and the page stays where it was',
        async ({ adminPage, browser }) => {
            test.setTimeout(60000);
            const page = await openTheWizardsStage(
                adminPage, browser, uniqueName('E2E SpellsInView'), { fighters: 5 }
            );
            const panel = page.locator('#turn-panel');
            const castOption = panel.locator('.turn-option-cast');
            const firstSpell = panel.locator('.turn-spell').first();
            const scoring = panel.locator('.turn-scoring-toggle');
            for (const viewport of [REPORTED, LAPTOP]) {
                await page.setViewportSize(viewport);
                await scrollToLog(page);
                const scrolledTo = await page.evaluate(() => window.scrollY);

                // The spells open into view, under the option that opens
                // them, and the scoring written above them leaves them there.
                await castOption.click();
                await expect(panel.locator('.turn-cast-stage')).toHaveCount(0);
                await castOption.click();
                expect(await whollyOnScreen(castOption)).toBe(true);
                await expect(firstSpell).toBeInViewport();
                for (const shown of ['true', 'false']) {
                    await scoring.click();
                    await expect(scoring).toHaveAttribute('aria-pressed', shown);
                    await expect(firstSpell).toBeInViewport();
                    await expectMenuOverUsableBoard(page);
                }

                // The last spell of the list is reached inside the block,
                // which stays at it when the choice repaints the menu.
                const ready = panel.locator('.turn-spell:not(:disabled)').last();
                await ready.click();
                await expect(ready).toHaveAttribute('aria-pressed', 'true');
                expect(await whollyOnScreen(ready)).toBe(true);
                await expect(panel.locator('.turn-confirm')).toBeEnabled();
                await expectMenuOverUsableBoard(page);
                expect(await page.evaluate(() => window.scrollY)).toBe(scrolledTo);
                await ready.click();
            }
            await page.context().close();
        });

    test('never covers what the keyboard has reached', async ({ adminPage: page }) => {
        await page.setViewportSize(LAPTOP);
        await firstManualTurn(page, 'MenuFocus');
        // The last control on the page under the board: a Game Master's ruling.
        const start = page.locator('main :is(button, select):visible').last();
        await start.focus();
        await expect(start).toBeFocused();

        // Up the page from its end, which is the way focus meets the block's
        // bottom edge, then on up through the menu itself.
        const hidden = [];
        const walk = [];
        let inMenu = 0;
        let reached = 0;
        for (let press = 0; press < 80 && inMenu < 4; press += 1) {
            await page.keyboard.press('Shift+Tab');
            const at = await page.evaluate(() => {
                const node = document.activeElement;
                const block = document.querySelector('.battle-pinned');
                const { top, bottom } = node.getBoundingClientRect();
                return {
                    name: node.id || node.textContent.trim().slice(0, 40),
                    inMenu: block.contains(node),
                    covered: !block.contains(node)
                        && document.querySelector('main').contains(node)
                        && (top < block.getBoundingClientRect().bottom || bottom > window.innerHeight),
                    reached: node.matches('#battle-roster *, .battle-log-panel *'),
                };
            });
            walk.push(at.name);
            if (at.inMenu) { inMenu += 1; }
            if (at.covered) { hidden.push(at.name); }
            if (at.reached) { reached += 1; }
        }
        expect(hidden, `walked: ${walk.join(' < ')}`).toEqual([]);
        // The walk went through the log and the roster, and into the menu.
        expect(reached).toBeGreaterThan(2);
        expect(inMenu).toBe(4);
        const scrolledTo = await page.evaluate(() => window.scrollY);
        await page.keyboard.press('Shift+Tab');
        expect(await page.evaluate(() => window.scrollY)).toBe(scrolledTo);
    });

    test('never covers what a press on the board or a link in the log opens',
        async ({ adminPage: page }) => {
            await page.setViewportSize(LAPTOP);
            const mover = await firstManualTurn(page, 'MenuLinks');
            await scrollToLog(page);

            // A figure's press opens its roster card, which is up the page.
            const figure = page.locator('#battle-arena [data-combatant]').last();
            const opened = page.locator('#battle-roster details[open]');
            await expect(opened).toHaveCount(0);
            await figure.click();
            await expect(opened).toHaveCount(1);
            const clearOfMenu = (locator) => locator.evaluate((node) => (
                node.getBoundingClientRect().top
                >= document.querySelector('.battle-pinned').getBoundingClientRect().bottom
            ));
            expect(await clearOfMenu(page.locator('#battle-roster [data-combatant]', { has: page.locator('details[open]') })))
                .toBe(true);

            // A death in the log links to the rolls that made it. The turn is
            // played out for a log to link into, and the next one begun for
            // a menu to be over it.
            await secondFigureHolds(page, '');
            await secondFigureHolds(page, mover);
            await expect(page.locator('.turn-group[data-turn="1"]')).toBeVisible();
            await advanceTurn(page);
            await awaited(page, '');
            const line = page.locator('.battle-event[id^="event-"]').first();
            const id = await line.getAttribute('id');
            const broughtOut = async () => {
                await expect.poll(() => clearOfMenu(line)).toBe(true);
                await expect(line).toBeInViewport();
            };
            // Followed, followed again with the number already in the
            // address, and with the page opened at it.
            for (const _time of ['first', 'second']) {
                await scrollToLog(page);
                await page.locator('#battle-log').evaluate((log, hash) => {
                    const link = document.createElement('a');
                    link.href = `#${hash}`;
                    log.append(link);
                    link.click();
                    link.remove();
                }, id);
                await broughtOut();
                expect(new URL(page.url()).hash).toBe(`#${id}`);
            }
            await page.reload();
            await page.goto('about:blank');
            await page.goBack();
            await broughtOut();
            const address = page.url();
            await page.goto('about:blank');
            await page.goto(address);
            await broughtOut();
        });

    for (const viewport of [PHONE, PHONE_SIDEWAYS]) {
        test(`is one press away where it cannot be pinned, at ${viewport.width}x${viewport.height}`,
            async ({ adminPage: page }) => {
                await page.setViewportSize(viewport);
                const mover = await firstManualTurn(page, 'MenuReturn');
                const panel = page.locator('#turn-panel');
                const firstOption = panel.locator('.turn-option').first();
                const wayBack = page.locator('#menu-return');

                // The waiting button is no dead end: it leads to the menu.
                await page.evaluate(() => window.scrollTo(0, 0));
                const waiting = page.locator('#advance-turn');
                await expect(waiting).toHaveText(waitingOn(mover));
                await waiting.click();
                await expect(firstOption).toBeFocused();
                expect(await whollyOnScreen(firstOption)).toBe(true);
                await expect(wayBack).toBeHidden();
                // What it led to is ringed, and stays so when the poll draws
                // the menu again for something that changed elsewhere.
                const ring = () => firstOption.evaluate((option) => getComputedStyle(option).outlineStyle);
                expect(await ring()).toBe('solid');
                await renameTheOther(page, mover);
                await expect(firstOption).toBeFocused();
                expect(await ring()).toBe('solid');

                // Down at the log the menu is gone, and the log has the
                // window; the way back is there, and goes when it has led.
                await scrollToLog(page);
                await expect(panel).not.toBeInViewport();
                await expect(wayBack).toHaveText(
                    battleWord('turn_panel', 'to_menu', { name: mover })
                );
                expect(await whollyOnScreen(wayBack)).toBe(true);
                await wayBack.click();
                await expect(firstOption).toBeFocused();
                expect(await whollyOnScreen(firstOption)).toBe(true);
                await expect(wayBack).toBeHidden();

                // A choice already made is what it leads back to, clear of
                // the button under it that takes the choice.
                const lastOption = panel.locator('.turn-option').last();
                await lastOption.click();
                await scrollToLog(page);
                await wayBack.click();
                await expect(lastOption).toBeFocused();
                const [option, footer] = await Promise.all(
                    [lastOption, panel.locator('.turn-footer')].map((part) => part.boundingBox())
                );
                expect(option.y).toBeGreaterThanOrEqual(0);
                expect(option.y + option.height).toBeLessThanOrEqual(footer.y);
                expect(await whollyOnScreen(panel.locator('.turn-confirm'))).toBe(true);
                await confirmTurn(panel.locator('.turn-confirm'));
                await awaited(page, mover);
            });
    }

    test('whoever runs the battle is led to what they can do about the wait, and the player to the menu',
        async ({ adminPage, browser }) => {
            const playerPage = await openTheWizardsStage(
                adminPage, browser, uniqueName('E2E NotAwaited')
            );
            // The Game Master running it: the player's move, not theirs.
            const waiting = adminPage.locator('#advance-turn');
            await expect(waiting).toHaveText(new RegExp(battleWord('control', 'waiting_on_move', { name: '.+' })));
            await expect(waiting).toBeDisabled();
            await adminPage.setViewportSize(PHONE);
            // They can have the AI choose, and on a phone are led back to it.
            const aiChoose = adminPage.locator('.turn-ai-choose');
            const toAiChoice = adminPage.locator('#menu-return');
            await aiChoose.scrollIntoViewIfNeeded();
            await expect(toAiChoice).toBeHidden();
            await scrollToLog(adminPage);
            await expect(aiChoose).not.toBeInViewport();
            await expect(toAiChoice).toHaveText(
                new RegExp(battleWord('turn_panel', 'to_ai_choice', { name: '.+' }))
            );
            await toAiChoice.click();
            await expect(aiChoose).toBeFocused();
            expect(await whollyOnScreen(aiChoose)).toBe(true);
            await expect(toAiChoice).toBeHidden();

            // The player has no Advance button, and is led back all the same.
            await playerPage.setViewportSize(PHONE);
            await scrollToLog(playerPage);
            await expect(playerPage.locator('#advance-turn')).toHaveCount(0);
            await playerPage.locator('#menu-return').click();
            await expect(playerPage.locator('#turn-panel .turn-option-cast')).toBeInViewport();
            await playerPage.context().close();
        });
});
