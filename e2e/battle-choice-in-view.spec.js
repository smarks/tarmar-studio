/**
 * What a player has chosen stays in sight on a phone (#365).
 *
 * The menu is longer than a phone there, the button that takes the choice
 * keeps to the window's bottom edge, and what an aimed spell would do grows
 * beside it. So a spell pressed low on the screen must come clear of that,
 * with what it opened, as must CAST SPELL with its spells (#391), and
 * "Back to…" must lead to the choice it names and not to the top of the
 * menu.
 *
 * Only a browser lays the page out, so each claim here is read from where
 * things stand in the window.
 */

const { test, expect, TEST_USER } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { openTheWizardsStage, stageSpell } = require('./wizard-stage');
const { BESIDE_ALL_THREE, PAST_THE_SHIFT, SHIFT_TO, placeToAim } = require('./place-to-aim');
const {
    awaited, holdGround, optionRow, settled, whollyOnScreen,
} = require('./battle-turn');
const { startOn } = require('./two-fighters-board');
const {
    trueMagicFacts, seedATrueMage, claimWithCharacter, placeTheMage,
} = require('./true-magic');
const { battleWord } = require('./rulings');
const { FONTS, expectFont, inFont, wearFont } = require('./fonts');

const PHONES = [{ width: 390, height: 844 }, { width: 844, height: 390 }];
/** A hex beside the foe and nobody else (placeToAim). */
const PAST_THE_FOE = [3, -2];
/** Names that take what a spell would do onto as many lines as they come to. */
const LONG_NAMES = {
    friend: 'Bartholomew of the Three Bridges, Sworn to Wend',
    foe: 'Marguerite Undershaw, Warden of the Lower Gates',
};
/** How much less room than it needs a spell is opened in. */
const TOO_LOW_BY = 20;
/** How near the footer a reader brings a row before they press it. */
const JUST_ABOVE = 4;

/**
 * Whether the top and the bottom of ``control`` are in the window with
 * nothing drawn over them, once the page has settled.
 * @param {import('@playwright/test').Locator} control
 * @returns {Promise<{top: boolean, bottom: boolean}>}
 */
async function edgesShow(control) {
    await settled(control.page());
    return control.evaluate((node) => {
        const { top, bottom, left, right } = node.getBoundingClientRect();
        const shows = (y) => {
            const there = document.elementFromPoint((left + right) / 2, y);
            return bottom > top && Boolean(there)
                && (node.contains(there) || there.contains(node))
                && !there.closest('.turn-footer');
        };
        return { top: top >= 0 && shows(top + 3), bottom: shows(bottom - 3) };
    });
}

const ALL_OF_IT = { top: true, bottom: true };

/**
 * Whether CAST SPELL and the spells it opened fit above the footer of what
 * scrolls them, and whether CAST SPELL stands at that scroller's top, to a
 * whole pixel (tarmar-studio #391).
 * @param {import('@playwright/test').Locator} cast
 * @returns {Promise<{fits: boolean, atTheTop: boolean}>}
 */
async function castAndSpells(cast) {
    await settled(cast.page());
    return cast.evaluate((node) => {
        const scrolls = (element) => /(auto|scroll)/.test(getComputedStyle(element).overflowY)
            && element.scrollHeight > element.clientHeight;
        let scroller = node.parentElement;
        while (scroller && !scrolls(scroller)) { scroller = scroller.parentElement; }
        const top = scroller && scroller !== document.documentElement
            ? scroller.getBoundingClientRect().top : 0;
        const footer = document.querySelector('#turn-panel .turn-footer');
        const foot = footer ? footer.getBoundingClientRect().top : window.innerHeight;
        const cast = node.getBoundingClientRect();
        const stage = document.querySelector('.turn-cast-stage').getBoundingClientRect();
        return {
            fits: stage.bottom - cast.top <= foot - top,
            atTheTop: Math.abs(cast.top - top) <= 1,
        };
    });
}

/**
 * Press ``control`` where it stands, as a finger does: nothing is scrolled
 * first, as a locator's own click would.
 * @param {import('@playwright/test').Page} page
 * @param {import('@playwright/test').Locator} control
 */
async function pressWhereItIs(page, control) {
    expect(await edgesShow(control)).toEqual(ALL_OF_IT);
    const { x, y, width, height } = await control.boundingBox();
    await page.mouse.click(x + width / 2, y + height / 2);
    await settled(page);
}

/** Scroll the page until ``control`` is the last thing above the footer. */
async function bringToTheFoot(page, control) {
    await control.evaluate((node, gap) => {
        node.scrollIntoView({ block: 'center' });
        const footer = document.querySelector('#turn-panel .turn-footer');
        window.scrollBy(0, node.getBoundingClientRect().bottom
            - footer.getBoundingClientRect().top + gap);
    }, JUST_ABOVE);
    await settled(page);
}

/** Scroll down to the log, past the menu and the board. */
async function scrollToLog(page) {
    await page.locator('.battle-log-panel').evaluate((log) => log.scrollIntoView());
    await settled(page);
}

/**
 * Draw ``page`` again in ``font``, and every page after it. The menu comes
 * back as it first was, with no cast stage open.
 */
async function drawnIn(page, font) {
    await wearFont(page.context(), font);
    await page.reload();
    await expectFont(page, font);
}

/**
 * The wizard's stage open in ``font``, on a board set by placeToAim, in a
 * window of ``size``.
 * @param {import('@playwright/test').Page} adminPage
 * @param {import('@playwright/test').Browser} browser
 * @param {{width: number, height: number}} size
 * @param {?string} font - one of FONTS
 * @param {object} [placing] - placeToAim's options
 */
async function openToAim(adminPage, browser, size, font, placing = {}) {
    const page = await openTheWizardsStage(adminPage, browser, uniqueName('E2E Choice in view'), {
        fighters: 2,
        beforeTurn: (id) => { placeToAim(id, { names: LONG_NAMES, ...placing }); },
    });
    await page.setViewportSize(size);
    await drawnIn(page, font);
    const panel = page.locator('#turn-panel');
    await panel.locator('.turn-option-cast').click();
    const ball = stageSpell(page, 'Fire Ball');
    const confirm = panel.locator('.turn-confirm');
    const wayBack = page.locator('#menu-return');
    return {
        page,
        panel,
        ball,
        hexAt: ([q, r]) => page.locator(`.arena-aim-hex[data-hex="${q},${r}"]`),
        /** "Back to cast Fire Ball", and what it leads to. */
        goBack: async () => {
            await expect(wayBack).toContainText('Fire Ball');
            await wayBack.click();
            await settled(page);
            await expect(wayBack).toBeHidden();
            await expect(confirm).toBeFocused();
            expect(await edgesShow(ball.row)).toEqual(ALL_OF_IT);
            expect(await edgesShow(ball.open)).toEqual(ALL_OF_IT);
            expect(await whollyOnScreen(confirm)).toBe(true);
            expect(await whollyOnScreen(panel.locator('.turn-cast-note'))).toBe(true);
        },
    };
}

// How tall each part is, and what fits with it, turns on the machine's text.
for (const font of FONTS) {
    test.describe(`What a player has chosen, on a phone${inFont(font)}`, () => {
        for (const { focuses, browsers } of [
            { focuses: true, browsers: 'where a press gives it the focus' },
            { focuses: false, browsers: 'where it does not, as in Safari' },
        ]) {
            test(`mana pressed in more than there is room for stays under the finger, ${browsers}`, async ({ adminPage, browser }) => {
                test.setTimeout(120000);
                const { page, ball } = await openToAim(
                    adminPage, browser, { width: 320, height: 640 }, font
                );
                if (!focuses) {
                    await page.evaluate(() => {
                        // no answer awaited: no field has the focus, so nothing saves
                        document.activeElement.blur();
                        document.addEventListener('mousedown', (event) => event.preventDefault(), true);
                    });
                }
                await ball.row.click();
                // What opened is as tall as this machine's text makes it, so the
                // window is made too low for it by what it came to.
                const needed = async () => {
                    await settled(page);
                    const parts = [ball.open, page.locator('.turn-footer')];
                    const boxes = await Promise.all(parts.map((part) => part.boundingBox()));
                    return boxes.reduce((sum, { height }) => sum + height, 0);
                };
                const height = Math.floor(await needed()) - TOO_LOW_BY;
                await page.setViewportSize({ width: 320, height });
                expect(await needed()).toBeGreaterThan(height);
                const oneMana = ball.open.locator('.turn-push-amount').nth(1);
                await bringToTheFoot(page, oneMana);
                const { y } = await oneMana.boundingBox();
                await pressWhereItIs(page, oneMana);
                await expect(oneMana).toHaveAttribute('aria-pressed', 'true');
                expect((await oneMana.boundingBox()).y).toBe(y);
                await page.context().close();
            });
        }

        for (const size of PHONES) {
            const at = `at ${size.width}x${size.height}`;
            test(`CAST SPELL pressed low on the screen shows the spells it opened, ${at} (#391)`, async ({ adminPage, browser }) => {
                test.setTimeout(120000);
                const { page, panel } = await openToAim(adminPage, browser, size, font);
                const cast = panel.locator('.turn-option-cast');
                // Shut, as the menu first comes.
                await cast.click();
                await expect(cast).toHaveAttribute('aria-expanded', 'false');
                await bringToTheFoot(page, cast);
                await pressWhereItIs(page, cast);
                await expect(cast).toHaveAttribute('aria-expanded', 'true');
                // CAST SPELL clear of the footer, and as much of its spells as
                // there is room for: all of them, the last clear of the
                // footer too, or, with more than the room holds, CAST SPELL
                // at the top of what scrolls. (The first spell alone is in
                // sight at some sizes before any scroll, so it proves
                // nothing.)
                expect(await edgesShow(cast)).toEqual(ALL_OF_IT);
                const { fits, atTheTop } = await castAndSpells(cast);
                if (fits) {
                    const lastSpell = panel.locator('.turn-cast-stage .turn-spell').last();
                    expect(await edgesShow(lastSpell)).toEqual(ALL_OF_IT);
                } else {
                    expect(atTheTop).toBe(true);
                }
                await page.context().close();
            });

            test(`a pressed spell shows with what it opened, ${at}`, async ({ adminPage, browser }) => {
                test.setTimeout(120000);
                const { page, ball } = await openToAim(adminPage, browser, size, font);
                await bringToTheFoot(page, ball.row);
                await pressWhereItIs(page, ball.row);
                await expect(ball.aHex).toBeVisible();
                expect(await edgesShow(ball.row)).toEqual(ALL_OF_IT);
                expect(await edgesShow(ball.open)).toEqual(ALL_OF_IT);

                // Nothing hidden, nothing moved: the row is where it was when
                // a target is pressed in it.
                const { y } = await ball.row.boundingBox();
                await pressWhereItIs(page, ball.targets.first());
                expect(await edgesShow(ball.open)).toEqual(ALL_OF_IT);
                expect((await ball.row.boundingBox()).y).toBe(y);

                // Another spell, opened while one above it closes, stays
                // under the finger as far as there is room.
                const shield = stageSpell(page, 'Shield');
                await bringToTheFoot(page, shield.row);
                await pressWhereItIs(page, shield.row);
                expect(await edgesShow(shield.row)).toEqual(ALL_OF_IT);
                // And closed again, it is under the finger still.
                const pressedAt = (await shield.row.boundingBox()).y;
                await pressWhereItIs(page, shield.row);
                await expect(shield.row).toHaveAttribute('aria-expanded', 'false');
                expect(Math.abs((await shield.row.boundingBox()).y - pressedAt)).toBeLessThan(1);
                await page.context().close();
            });

            test(`"Back to" leads to the spell, aimed at a hex and at a figure, ${at}`, async ({ adminPage, browser }) => {
                test.setTimeout(120000);
                const { page, ball, hexAt, goBack } = await openToAim(adminPage, browser, size, font);
                await ball.row.click();
                await ball.aHex.click();
                await hexAt(BESIDE_ALL_THREE).click();
                // The board may fill the window, so what leads back says there
                // that the caster and a friend would be struck, and not once
                // only the foe would be.
                const warning = page.locator('#menu-return .battle-menu-return-warning');
                await expect(warning).toHaveText(battleWord('turn_panel', 'to_cast_own_side'));
                expect(await whollyOnScreen(warning)).toBe(true);
                await hexAt(PAST_THE_FOE).click();
                await expect(warning).toHaveCount(0);
                await hexAt(BESIDE_ALL_THREE).click();
                await expect(warning).toBeVisible();
                await goBack();

                await ball.targets.first().click();
                await expect(ball.targets.first()).toHaveAttribute('aria-pressed', 'true');
                await scrollToLog(page);
                await goBack();
                await page.context().close();
            });

            test(`a press on what "Back to" warns of counts as the page scrolls, ${at}`, async ({ adminPage, browser }) => {
                test.setTimeout(120000);
                const { page, ball, hexAt } = await openToAim(adminPage, browser, size, font);
                await ball.row.click();
                await ball.aHex.click();
                await hexAt(BESIDE_ALL_THREE).click();
                await scrollToLog(page);
                const wayBack = page.locator('#menu-return');
                const warning = wayBack.locator('.battle-menu-return-warning');
                expect(await whollyOnScreen(warning)).toBe(true);
                const { x, y, width, height } = await warning.boundingBox();
                await page.mouse.move(x + width / 2, y + height / 2);
                await page.mouse.down();
                await page.evaluate(() => window.scrollBy(0, -3));
                await settled(page);
                await page.mouse.up();
                await expect(wayBack).toBeHidden();
                await expect(page.locator('#turn-panel .turn-confirm')).toBeFocused();
                await page.context().close();
            });

            test(`"Back to" leads to the spell with a Shift before it, ${at}`, async ({ adminPage, browser }) => {
                test.setTimeout(120000);
                const { page, panel, ball, hexAt, goBack } = await openToAim(
                    adminPage, browser, size, font, { engaged: true }
                );
                await ball.row.click();
                await ball.aHex.click();
                await hexAt(PAST_THE_SHIFT).click();
                await panel.locator('[data-focus-key="board-shifts"]').click();
                await page.locator(`.arena-destination[data-hex="${SHIFT_TO}"]`).click();
                await expect(panel.locator('.turn-destination-line')).toBeVisible();
                await goBack();
                await page.context().close();
            });

            test(`a craft shows with what it opened, and "Back to" leads to it, ${at}`, async ({ adminPage, browser }) => {
                test.setTimeout(120000);
                const facts = trueMagicFacts();
                test.skip(
                    facts === null || facts.damaging === null,
                    'the loaded canon has no working for a mage to craft over turns'
                );
                const mageName = uniqueName('E2E Mage in view');
                await seedATrueMage(adminPage, TEST_USER, mageName, facts);
                const page = await openTheWizardsStage(adminPage, browser, uniqueName('E2E Craft in view'), {
                    claim: (claimant) => claimWithCharacter(claimant, mageName),
                    beforeTurn: (id) => {
                        placeTheMage(id, mageName, { foeAt: [4, 0], foeStill: true });
                    },
                });
                await page.setViewportSize(size);
                await drawnIn(page, font);
                await page.locator('#turn-panel .turn-option-cast').click();
                const tier = page.locator(`.turn-craft-tier[data-working="${facts.damaging.key}"]`);
                const opened = page.locator('.turn-craft-picked');
                await bringToTheFoot(page, tier);
                await pressWhereItIs(page, tier);
                await expect(tier).toHaveAttribute('aria-pressed', 'true');
                expect(await edgesShow(tier)).toEqual(ALL_OF_IT);
                expect(await edgesShow(opened)).toEqual(ALL_OF_IT);

                await scrollToLog(page);
                await page.locator('#menu-return').click();
                await settled(page);
                await expect(tier).toBeFocused();
                expect(await edgesShow(tier)).toEqual(ALL_OF_IT);
                expect(await edgesShow(opened)).toEqual(ALL_OF_IT);
                expect(await whollyOnScreen(page.locator('#turn-panel .turn-confirm'))).toBe(true);
                await page.context().close();
            });

            test(`"Back to" leads to whichever action is chosen, ${at}`, async ({ adminPage: page }) => {
                test.setTimeout(120000);
                await page.setViewportSize(size);
                await drawnIn(page, font);
                const wayBack = page.locator('#menu-return');
                const confirm = page.locator('#turn-panel .turn-confirm');
                /** Choose, go and look at the board, and come back. */
                const thereAndBack = async (option) => {
                    await bringToTheFoot(page, option);
                    await pressWhereItIs(page, option);
                    await expect(option).toHaveAttribute('aria-pressed', 'true');
                    expect(await edgesShow(option)).toEqual(ALL_OF_IT);
                    const hexes = page.locator('#battle-arena .arena-destination');
                    if (await hexes.count()) { await hexes.first().click(); }
                    await scrollToLog(page);
                    await wayBack.click();
                    await settled(page);
                    await expect(wayBack).toBeHidden();
                    await expect(option).toBeFocused();
                    expect(await edgesShow(option)).toEqual(ALL_OF_IT);
                    expect(await whollyOnScreen(confirm)).toBe(true);
                };

                /** The second figure's move, where it comes first. */
                const untilTheFirst = async ({ up, first }) => {
                    if (up === first) { return; }
                    await holdGround(page);
                    await awaited(page, up);
                };

                await untilTheFirst(await startOn(page, 'Back to a move', 'apart'));
                await thereAndBack(optionRow(page, 'MOVE'));

                await untilTheFirst(await startOn(
                    page, 'Back to a step', 'engaged', { first: 'dagger', second: 'great_sword' }
                ));
                await thereAndBack(optionRow(page, 'STEP INSIDE'));
                // And every other action open to that figure.
                const open = page.locator('#turn-panel .turn-option:not(:disabled):not(.turn-option-cast)');
                const count = await open.count();
                expect(count).toBeGreaterThan(3);
                for (let index = 0; index < count; index += 1) {
                    const option = open.nth(index);
                    if (await option.getAttribute('aria-pressed') !== 'true') {
                        await thereAndBack(option);
                    }
                }
            });
        }
    });
}
