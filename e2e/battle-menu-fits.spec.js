/**
 * The way to act is on the screen whatever the window and the reader's text
 * size (tarmar-studio #359).
 *
 * The block battle.css pins holds the command bar and the menu in half the
 * window. With larger text, long names or a notice in the bar the two do not
 * fit in it, and the menu ran out of its bottom over the board, "Take this
 * action" with it: the same dead end the issue reported. It is pinned only
 * where it fits, and everywhere else the way back to the menu is there.
 *
 * Text size is the browser's own setting, which a page's styles cannot
 * stand in for: media queries in em follow it and nothing else.
 */

const { chromium } = require('@playwright/test');
const { test, expect, TEST_ADMIN } = require('./fixtures');
const { readDjangoJson } = require('./django');
const { optionRow } = require('./battle-turn');
const { LONG_NAME, WINDOWS } = require('./battle-windows');
const { FONTS, expectFont, inFont, wearFont } = require('./fonts');
const { uniqueName, uniqueStamp } = require('./unique-name');

/** The browser's text sizes a reader can choose: its default and up. */
const TEXT_SIZES = [16, 20, 24, 32];
const LARGEST_TEXT = Math.max(...TEXT_SIZES);
/**
 * Every size in the machine's own font, and the largest, which runs out of
 * width first, in the fonts of other machines too.
 */
const LETTERING = TEXT_SIZES.flatMap((textSize) => FONTS
    .filter((font) => !font || textSize === LARGEST_TEXT)
    .map((font) => ({ textSize, font })));
/** How far down the page to look, as shares of its length. */
const DEPTHS = [0, 0.3, 0.6, 1];

/**
 * Two figures of the admin's own, waiting on the first. With ``crowded`` the
 * names are long and the records have moved under the fight, so the command
 * bar carries the stale-pools notice.
 * @param {boolean} crowded
 * @returns {number} the battle's id
 */
function seedWaitingFight(crowded) {
    const names = ['Aldwin', 'Berengar'].map((name) => (
        `${name} ${uniqueStamp()} ${crowded ? LONG_NAME : ''}`.trim().slice(0, 100)
    ));
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle.services import advance_turn, create_battle
from characters.models import Character
from common.test_helpers import create_character
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
made = [create_character(owner, name=name).pk for name in ${JSON.stringify(names)}]
battle = create_battle(
    owner, name=${JSON.stringify(uniqueName('E2E MenuFits'))}, count=2, seed=5,
    character_ids=tuple(made), manual_character_ids=tuple(made), auto_start=True,
)
battle, _events = advance_turn(battle.pk)
if ${crowded ? 'True' : 'False'}:
    Character.objects.filter(pk__in=made).update(fatigue_damage=7)
print("seeded " + json.dumps({"battle": battle.pk, "status": battle.status}))
`, 'seeded').battle;
}

/**
 * Where the menu and the ways to it stand.
 * @param {import('@playwright/test').Page} page
 */
function standing(page) {
    return page.evaluate(() => {
        const seen = (node) => {
            if (!node || node.hidden) { return false; }
            const { top, bottom, left, right } = node.getBoundingClientRect();
            const there = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
            return top >= -1 && bottom <= window.innerHeight + 1 && right <= window.innerWidth + 1
                && Boolean(there) && node.contains(there);
        };
        const block = document.querySelector('#battle-pinned');
        const { top, bottom } = block.getBoundingClientRect();
        return {
            pinned: getComputedStyle(block).position === 'sticky',
            takesTheAction: seen(document.querySelector('.turn-confirm')),
            wayBack: seen(document.querySelector('#menu-return')),
            waitingButton: seen(document.querySelector('#advance-turn.is-way-to-menu')),
            overHalf: bottom - top > window.innerHeight / 2 + 1,
            spills: document.querySelector('.turn-footer').getBoundingClientRect().bottom > bottom + 1,
            // The page's masthead is another matter: only what is here.
            sideways: Math.floor(Math.max(...[...block.querySelectorAll('*')]
                .map((node) => node.getBoundingClientRect().right)) - window.innerWidth),
        };
    });
}

/** Let the page draw twice, so whatever a change set off has settled. */
function settled(page) {
    return page.evaluate(() => new Promise((done) => {
        requestAnimationFrame(() => requestAnimationFrame(done));
    }));
}

/** How often the block is pinned and unpinned over the next half second. */
function changesOfMind(page) {
    return page.evaluate(() => new Promise((done) => {
        const block = document.querySelector('#battle-pinned');
        let position = getComputedStyle(block).position;
        let changes = 0;
        let frames = 30;
        const look = () => {
            const now = getComputedStyle(block).position;
            if (now !== position) { changes += 1; position = now; }
            frames -= 1;
            if (frames) { requestAnimationFrame(look); } else { done(changes); }
        };
        requestAnimationFrame(look);
    }));
}

/**
 * The wrongs of the page as it stands at every depth: no way to act in sight,
 * the menu out of its block, the block over its share, the page too wide.
 * @param {import('@playwright/test').Page} page
 * @param {string} where - for the report
 * @returns {Promise<{wrongs: string[], pinned: boolean}>}
 */
async function walkDown(page, where) {
    const wrongs = [];
    let pinned = false;
    for (const depth of DEPTHS) {
        await page.evaluate((share) => window.scrollTo(
            0, share * (document.documentElement.scrollHeight - window.innerHeight)
        ), depth);
        await settled(page);
        const now = await standing(page);
        pinned = now.pinned;
        const say = (wrong) => wrongs.push(`${where} at ${depth}: ${wrong} ${JSON.stringify(now)}`);
        if (!now.takesTheAction && !now.wayBack && !now.waitingButton) { say('no way to act'); }
        if (now.takesTheAction && now.wayBack) { say('led to what is in sight'); }
        if (now.pinned && (now.spills || now.overHalf)) { say('out of its block'); }
        if (now.sideways > 0) { say('wider than the window'); }
        if (!now.takesTheAction && now.wayBack) {
            await page.locator('#menu-return').click();
            await settled(page);
            if (!(await standing(page)).takesTheAction) { say('the way back does not reach it'); }
        }
    }
    return { wrongs, pinned };
}

/** The window's width, in the reader's text size, at which a long word of a
 *  name may be wider than its card: a 320px phone with the largest text. */
const WORDS_MAY_BREAK_EM = 10;

/**
 * The actions' names with a word broken over two lines, where the window has
 * room for every word. The figure an option strikes is named in a piece of
 * its own (#415), which may break: a figure's name may be one long word.
 * @param {import('@playwright/test').Page} page
 * @param {number} textSize
 * @returns {Promise<string[]>}
 */
async function brokenNames(page, textSize) {
    if (page.viewportSize().width <= WORDS_MAY_BREAK_EM * textSize) { return []; }
    return page.locator('#turn-panel .turn-option-name').evaluateAll((names) => names
        .filter((name) => Array.from(name.childNodes)
            .filter((piece) => piece.nodeType === Node.TEXT_NODE)
            .some((piece) => Array.from(piece.data.matchAll(/[^\s-]+/g)).some((word) => {
                const range = document.createRange();
                range.setStart(piece, word.index);
                range.setEnd(piece, word.index + word[0].length);
                const tops = Array.from(range.getClientRects(), ({ top }) => Math.round(top));
                return new Set(tops).size > 1;
            })))
        .map((name) => name.textContent));
}

for (const { textSize, font } of LETTERING) {
    for (const crowded of [false, true]) {
        const holding = crowded ? 'long names and a notice in the bar' : 'an ordinary fight';
        test(`Take this action, or the way to it, is always in sight: ${textSize}px text, ${holding}${inFont(font)}`,
            async ({ adminPage, baseURL }) => {
                test.setTimeout(180000);
                const battle = seedWaitingFight(crowded);
                const storageState = await adminPage.context().storageState();
                const browser = await chromium.launch({
                    args: [`--blink-settings=defaultFontSize=${textSize}`],
                });
                try {
                    const context = await browser.newContext({ storageState, baseURL });
                    await wearFont(context, font);
                    const page = await context.newPage();
                    const wrongs = [];
                    const pinnedAt = [];
                    for (const [width, height] of WINDOWS) {
                        const where = `${width}x${height}`;
                        await page.setViewportSize({ width, height });
                        await page.goto(`/tarmar/battles/${battle}/`);
                        await expect(page.locator('#turn-panel .turn-option').first()).toBeAttached();
                        expect(await page.evaluate(
                            () => getComputedStyle(document.documentElement).fontSize
                        )).toBe(`${textSize}px`);
                        await expectFont(page, font);
                        await expect(page.locator('#battle-stale-pools')).toHaveCount(crowded ? 1 : 0);

                        (await brokenNames(page, textSize)).forEach((name) => {
                            wrongs.push(`${where}: "${name}" breaks inside a word`);
                        });
                        const asOpened = await walkDown(page, where);
                        wrongs.push(...asOpened.wrongs);
                        if (asOpened.pinned) { pinnedAt.push(where); }

                        // An option that asks for a hex brings its
                        // instruction to the footer, which must not cost the
                        // reader the menu they are choosing from.
                        await optionRow(page, 'MOVE').click();
                        await expect(page.locator('.turn-destination-line')).toBeAttached();
                        const choosing = await walkDown(page, `${where}, choosing`);
                        wrongs.push(...choosing.wrongs);
                        if (asOpened.pinned !== choosing.pinned) {
                            wrongs.push(`${where}: pressing an option changed whether it is pinned`);
                        }
                        const changes = await changesOfMind(page);
                        if (changes) { wrongs.push(`${where}: pinned and unpinned ${changes} times`); }
                    }
                    expect(wrongs).toEqual([]);
                    // Where there is plainly room, it is pinned.
                    const room = { 16: '1280x720', 20: '1147x1064', 24: '1920x1200' }[textSize];
                    if (room && !crowded) { expect(pinnedAt).toContain(room); }

                    // Dragged across every height, a pixel at a time around
                    // where it lets go, each height has one answer.
                    await page.setViewportSize({ width: 1920, height: 1200 });
                    await settled(page);
                    const isPinned = async (height) => {
                        await page.setViewportSize({ width: 1920, height });
                        await settled(page);
                        expect(await changesOfMind(page)).toBe(0);
                        return (await standing(page)).pinned;
                    };
                    let letsGo = 1200;
                    while (letsGo > 300 && await isPinned(letsGo)) { letsGo -= 40; }
                    for (const height of [letsGo + 1, letsGo, letsGo - 1, letsGo]) {
                        expect(await isPinned(height), `at ${height}`).toBe(false);
                    }
                    expect((await standing(page)).wayBack || (await standing(page)).takesTheAction
                        || (await standing(page)).waitingButton).toBe(true);
                } finally {
                    await browser.close();
                }
            });
    }
}
