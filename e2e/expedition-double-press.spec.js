/**
 * A double press on the adventure dashboard (issue #561). The answer to the
 * last Accept takes its set away and the page moves up, so another control
 * comes under the pointer: Next turn, a day more, End combat. The second half
 * of the press does nothing there, wherever across the button it falls, by
 * mouse or by touch, at each width; and a press elsewhere works at once. Nor
 * does it work the same control again, save Roll, which is meant for it.
 *
 * The presses are real ones. Only the page's clock is held between the two,
 * so that the answer is always drawn before the second, however slow the run,
 * and what is pressed is put at a stated height on the screen (standAt).
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter,
} = require('./fixtures');
const { pinDice } = require('./dice');
const { uniqueName } = require('./unique-name');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed, armWithASword,
    partyCards, othersCards, fighterRef, fatigueOf, memberRow, setFatigue, savesOf, saveRow, SAVE_ROLLS,
    INITIATIVE_ROLLS, INITIATIVE_ROW, COMBAT, WORKBENCH_ROLL, WORKBENCH_LINE, chooseThePricedAttack, daysThatMeetNothing,
    initiativeRow, savesLink, untilPainted, untilNothingPending, DOUBLE_PRESS_DAY, choosePartyNamed, inTheDatabase, CONFIRM_PANEL,
    CONFIRM_YES, CONFIRM_NO, END_EXPEDITION, REOPEN_EXPEDITION, EXPEDITION_MENU_BUTTON, NEAR_THE_FOOT, NEAR_THE_TOP, standAt, STAGE_TITLE, addPeople, figureCards, openExpeditionMenu, EXPEDITIONS_PATH,
    beginNextTurn, NEXT_TURN, WORKBENCH_ROLL_THROWN, setMonsterBody,
} = require('./expedition');

const DAYS_MORE = '#expedition-days-more';
const VIEWPORTS = [
    { width: 390, height: 664 }, { width: 414, height: 720 }, { width: 820, height: 1180 }, { width: 1280, height: 800 },
];
/** Where across a button a press falls, as a share of its width. */
const ACROSS = { mouse: [0.02, 0.25, 0.5, 0.75, 0.98], touch: [0.05, 0.5, 0.95] };
/** How far down the screen the last save's Accept all may stand when it is
 *  pressed, as shares of its height: what comes under the pointer differs. */
const DOWN = [0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65];

test.describe('A double press on the adventure dashboard', () => {
    test.use({ hasTouch: true });

    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];
    /** How far on the page's clock was last stopped: it only goes forward. */
    let minutes = 0;

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /** An armed member and a beast at the table, on a touch screen. */
    async function aTable(page, viewport, prefix) {
        minutes = 0;
        await page.clock.install({ time: DOUBLE_PRESS_DAY });
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        await page.setViewportSize(viewport);
        return {
            dashboard, member,
            memberRef: await fighterRef(partyCards(page).first()),
            beastRef: await fighterRef(othersCards(page).first()),
        };
    }

    /** Stop the page's clock, a minute further on than the last time. */
    const holdTheClock = async (page) => {
        minutes += 1;
        await page.clock.pauseAt(new Date(Date.parse(DOUBLE_PRESS_DAY) + minutes * 60000));
    };

    /** Every post the page makes while something is done, by its path. */
    async function postsDuring(page, action) {
        const posts = [];
        const posted = (request) => { if (request.method() === 'POST') posts.push(new URL(request.url()).pathname); };
        page.on('request', posted);
        await action();
        await page.clock.resume();
        await untilNothingPending(page);
        page.off('request', posted);
        return posts;
    }

    /** Click a control now, not at a person's pace (e2e/answered.js). */
    async function clickAtOnce(page, control, clickCount = 1) {
        const box = await page.locator(control).boundingBox();
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
        await page.mouse.down({ clickCount });
        await page.mouse.up({ clickCount });
    }

    /**
     * Press a control that asks first twice: the question stands with the
     * keyboard on its Yes, and nothing is posted. Near the foot of the screen
     * the question is out of sight until the page moves up to show it, and the
     * second press falls on whatever has come there, or on nothing.
     * @param {string} by - 'mouse' or 'Enter'
     * @param {number} down - where it stands, as standAt takes it
     */
    async function asksOnce(page, control, by, down) {
        const button = page.locator(control);
        await untilNothingPending(page);
        await button.focus();
        await standAt(page, button, down);
        const box = await button.boundingBox();
        const at = [box.x + box.width / 2, box.y + box.height / 2];
        await holdTheClock(page);
        const posts = await postsDuring(page, async () => {
            for (const clickCount of [1, 2]) {
                if (by === 'Enter') await page.keyboard.press('Enter');
                else {
                    await page.mouse.move(...at);
                    await page.mouse.down({ clickCount });
                    await page.mouse.up({ clickCount });
                }
                await expect(page.locator(CONFIRM_YES), `${control} by ${by}, ${down} down, press ${clickCount}`).toBeFocused();
            }
        });
        expect(posts, `${control} by ${by}, ${down} down`).toEqual([]);
        await expect(page.locator(CONFIRM_PANEL)).toHaveCount(1);
    }

    /**
     * Press a control that asks first twice, near the foot of the screen and
     * near its top: a later press of the same kind on its Yes posts once.
     * @param {string} by - 'mouse' or 'Enter'
     */
    async function asksThenAnswers(page, control, post, by) {
        await asksOnce(page, control, by, NEAR_THE_FOOT);
        await page.click(CONFIRM_NO);
        await asksOnce(page, control, by, NEAR_THE_TOP);
        const answered = page.waitForRequest((request) => request.method() === 'POST' && request.url().endsWith(post));
        if (by === 'Enter') await page.keyboard.press('Enter');
        else await page.click(CONFIRM_YES);
        await answered;
        await expect(page.locator(CONFIRM_PANEL)).toHaveCount(0);
    }

    /**
     * Press a control twice in one place, its answer drawn between the two.
     * @param {object} asked
     * @param {number} [asked.down] - how far down the screen to have it, as
     *     standAt takes it; left out, in the middle.
     * @returns {Promise<{posts: string[], under: string}>} under: the control
     *     that came to stand there by the second press, by its id; "" for none.
     */
    async function pressTwice(page, {
        control, gone, by, across, down,
    }) {
        await untilNothingPending(page);
        const button = page.locator(control);
        await standAt(page, button, down);
        const box = await button.boundingBox();
        const at = [box.x + box.width * across, box.y + box.height / 2];
        await holdTheClock(page);
        let under = '';
        const press = async (clickCount) => {
            if (by === 'touch') await page.touchscreen.tap(...at);
            else {
                await page.mouse.move(...at);
                await page.mouse.down({ clickCount });
                await page.mouse.up({ clickCount });
            }
        };
        const posts = await postsDuring(page, async () => {
            await press(1);
            await expect(page.locator(gone)).toHaveCount(0);
            under = await page.evaluate(([x, y]) => {
                const pressed = document.elementFromPoint(x, y)?.closest('button:not([disabled]), a[href], input, select, summary');
                return pressed ? pressed.id || pressed.textContent.trim() || pressed.tagName : '';
            }, at);
            await press(2);
        });
        return { posts, under };
    }

    /**
     * Sweep both of a set's buttons, by mouse and by touch.
     * @param {object} asked
     * @param {function(string): Promise<object>} asked.ready - makes ready the
     *     last roll for 'accept' or 'accept-all', and says what pressTwice
     *     presses and the path that takes it.
     */
    async function sweep(page, ready) {
        for (const by of ['mouse', 'touch']) {
            for (const button of ['accept', 'accept-all']) {
                for (const across of ACROSS[by]) {
                    const { control, gone, post } = await ready(button);
                    const pressed = await pressTwice(page, {
                        control, gone, by, across,
                    });
                    const where = `${button} by ${by}, ${across} across, over "${pressed.under}"`;
                    expect(pressed.posts.map((path) => path.endsWith(post)), `${where}: ${pressed.posts}`).toEqual([true]);
                }
            }
        }
    }

    /**
     * Press a control twice, the first press's answer drawn between.
     * @returns {Promise<string[]>} the paths posted to
     */
    async function twice(page, control, post, by) {
        await untilNothingPending(page);
        const button = page.locator(control);
        await standAt(page, button);
        if (by === 'Enter') await button.focus();
        else await button.hover();
        await holdTheClock(page);
        return postsDuring(page, async () => {
            for (const clickCount of [1, 2]) {
                const answered = clickCount === 1
                    && page.waitForResponse((response) => response.url().endsWith(post));
                if (by === 'Enter') await page.keyboard.press('Enter');
                else {
                    await page.mouse.down({ clickCount });
                    await page.mouse.up({ clickCount });
                }
                if (answered) await (await answered).finished();
                await expect(page.locator('[data-expedition-pending]')).toHaveCount(0);
            }
        });
    }

    test('Next turn and a day more pressed twice post once, and Roll twice', async ({ page }) => {
        test.setTimeout(120000);
        const { member, memberRef } = await aTable(page, { width: 1280, height: 800 }, 'E2E Double same');
        const { maximum: whole } = await fatigueOf(memberRow(page, member));
        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        // Both down, so that each turn is over as it begins (#583) and Next
        // turn is drawn again where it was pressed.
        await setFatigue(page, member, 0);
        await setMonsterBody(page, 0);
        for (const by of ['mouse', 'Enter']) {
            for (const [control, post] of [[DAYS_MORE, EXPEDITION_POSTS.days], [NEXT_TURN, EXPEDITION_POSTS.nextTurn]]) {
                const posts = await twice(page, control, post, by);
                expect(posts.map((path) => path.endsWith(post)), `${control} by ${by}: ${posts}`).toEqual([true]);
            }
        }
        await setFatigue(page, member, -whole);
        for (const by of ['mouse', 'Enter']) {
            const posts = await twice(page, `${saveRow(memberRef)}-again`, EXPEDITION_POSTS.reroll, by);
            expect(posts.map((path) => path.endsWith(EXPEDITION_POSTS.reroll)), `Roll by ${by}: ${posts}`).toEqual([true, true]);
        }
    });

    test('a double press spanning a late answer goes no further than the answer', async ({ page }) => {
        test.setTimeout(120000);
        const { member, memberRef } = await aTable(page, VIEWPORTS[0], 'E2E Double late');
        const { maximum: whole } = await fatigueOf(memberRow(page, member));
        await setFatigue(page, member, -whole);
        const { lives } = await savesOf(page, memberRef);
        const under = [];
        for (const down of DOWN) {
            await beginNextTurn(page);
            await page.locator(`${saveRow(memberRef)}-total`).fill(String(lives.total));
            let letGo;
            const held = new Promise((resolve) => { letGo = resolve; });
            const address = `**${EXPEDITION_POSTS.fighterSave}`;
            await page.route(address, async (route) => { await held; await route.fallback(); });
            const button = page.locator(`${SAVE_ROLLS}-accept-all`);
            await standAt(page, button, down);
            const box = await button.boundingBox();
            const at = [box.x + box.width * 0.98, box.y + box.height / 2];
            await holdTheClock(page);
            const pressed = await page.evaluate(() => new Date().getTime());
            const posts = await postsDuring(page, async () => {
                await page.mouse.click(...at);
                await page.clock.pauseAt(pressed + 850);
                await page.mouse.click(...at);
                letGo();
                await expect(page.locator(SAVE_ROLLS)).toHaveCount(0);
                await page.clock.pauseAt(pressed + 1244);
                under.push(await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest('button')?.id, at));
                await page.mouse.click(...at);
            });
            await page.unroute(address);
            expect(posts.map((path) => path.endsWith(EXPEDITION_POSTS.fighterSave)), `${down} down: ${posts}`).toEqual([true]);
        }
        expect(under).toContain('expedition-end-combat');
    });

    for (const viewport of [VIEWPORTS[0], VIEWPORTS[3]]) {
        const size = `${viewport.width}x${viewport.height}`;

        test(`what asks first is not answered by the press that asked, at ${size}`, async ({ page }) => {
            test.setTimeout(180000);
            const { dashboard, member } = await aTable(page, viewport, 'E2E Double asks');
            for (const by of ['mouse', 'Enter']) {
                await beginNextTurn(page);
                await asksThenAnswers(page, '#expedition-end-combat', EXPEDITION_POSTS.endCombat, by);
                // Mark dead asks nothing: it takes a cause and posts, once,
                // and the Revive drawn in its place is not pressed.
                const card = '.expedition-member';
                await page.locator(card).filter({ hasText: member }).locator('[data-focus-key^="dead-"]').click();
                await page.locator(card).filter({ hasText: member }).locator('input[name="cause"]').fill('A fall');
                const marked = await twice(page, `${card} [data-focus-key^="mark-dead-"]`, EXPEDITION_POSTS.markDead, by);
                expect(marked.map((path) => path.endsWith(EXPEDITION_POSTS.markDead)), `${marked}`).toEqual([true]);
                await expect(page.locator(CONFIRM_PANEL)).toHaveCount(0);
                await asksThenAnswers(page, `${card} [data-focus-key^="revive-"]`, EXPEDITION_POSTS.revive, by);
                await untilNothingPending(page);
                await asksThenAnswers(page, END_EXPEDITION, '/end/', by);
                await expect(page.locator(REOPEN_EXPEDITION)).toBeVisible();
                await asksThenAnswers(page, REOPEN_EXPEDITION, '/reopen/', by);
                await expect(page.locator(END_EXPEDITION)).toBeVisible();
                await openExpeditionMenu(page);
                await asksThenAnswers(page, '#expedition-delete', '/delete/', by);
                await page.waitForURL(`**${EXPEDITIONS_PATH}`);
                inTheDatabase(`
from expeditions.models import Expedition
Expedition.objects.filter(pk=${Number(dashboard.match(/(\d+)\/$/)[1])}).update(is_deleted=False)
`);
                await page.goto(dashboard);
            }
        });

        test(`every control that asks first keeps the keyboard on its question, wherever it stands, at ${size}`, async ({ page }) => {
            test.setTimeout(240000);
            const { member } = await aTable(page, viewport, 'E2E Double every');
            await addPeople(page, 'guard', 1);
            // One of each brought down, so that Revive stands beside the rest.
            for (const [card, post] of [
                [memberRow(page, member), EXPEDITION_POSTS.markDead],
                [figureCards(page).first(), EXPEDITION_POSTS.fighterMarkDead],
            ]) {
                const dead = card.locator(`details:has(> form[action$="/mark-dead/"])`);
                await dead.locator('summary').click();
                await dead.locator('input[name="cause"]').fill('A fall');
                await untilPainted(page, post, () => dead.locator('button[type="submit"]').click());
            }
            await beginNextTurn(page);
            // The newest line stood a figure, which Undo asks about, and it is
            // a beast on its feet, which Vary is for.
            const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
            await addBeastNamed(page, beast, 1);
            await untilNothingPending(page);

            // Whatever asks, now or later added, is on the list by itself.
            const asking = await page.locator('form:is([data-confirm], [data-expedition-confirm])').evaluateAll((forms) => forms
                .filter((form) => form.querySelector('button[type="submit"]:not([disabled])'))
                .map((form) => form.getAttribute('action')));
            for (const path of [
                /\/\d+\/revive\/$/, /\/combat\/revive\/$/, /\/combat\/end\/$/, /\/combat\/end-turn\/$/, /\/figures\/\d+\/remove\/$/,
                /\/party\/\d+\/remove\/$/, /\/vary\/$/, /\/clear\/$/, /\/undo\/$/, /\/delete\/$/, /\/\d+\/end\/$/,
            ]) {
                expect(asking.some((action) => path.test(action)), `something asks before ${path}: ${asking}`).toBe(true);
            }
            for (const action of new Set(asking)) {
                const form = `form[action="${action}"]`;
                for (const down of [NEAR_THE_FOOT, NEAR_THE_TOP]) {
                    // The menu and the folds, which a press elsewhere may shut.
                    await page.locator(form).evaluate((one) => {
                        for (let fold = one.closest('details'); fold; fold = fold.parentElement.closest('details')) fold.open = true;
                    });
                    await asksOnce(page, `${form} button[type="submit"]`, 'mouse', down);
                    await page.click(CONFIRM_NO);
                    await expect(page.locator(CONFIRM_PANEL)).toHaveCount(0);
                }
            }
        });

        for (const by of ['mouse', 'Enter']) {
            test(`choosing a party is not answered by the press that asked, by ${by}, at ${size}`, async ({ page }) => {
                test.setTimeout(120000);
                const { dashboard } = await aTable(page, viewport, 'E2E Double party');
                const other = uniqueName('E2E Double other');
                await page.goto('/tarmar/parties/create/');
                await page.fill('#id_name', other);
                await page.click('.party-form button[type="submit"]');
                await page.waitForURL(/\/tarmar\/parties\/\d+\//);
                inTheDatabase(`
from parties.models import Party
Party.objects.filter(name=${JSON.stringify(expeditionNames.at(-1))}).delete()
`);
                await page.goto(dashboard);
                await choosePartyNamed(page, other);
                await asksThenAnswers(page, '.expedition-choose-party button[type="submit"]', '/party/choose/', by);
                await expect(page.locator('#expedition-party-line a')).toHaveText(other);
            });
        }

        test(`a double press of a link to the waiting saves, or of a fold, presses nothing it brings, at ${size}`, async ({ page }) => {
            test.setTimeout(180000);
            const { member, memberRef } = await aTable(page, viewport, 'E2E Double link');
            const { maximum: whole } = await fatigueOf(memberRow(page, member));
            await setFatigue(page, member, -whole);
            await beginNextTurn(page);
            /** Double-click a place; what it posted, and what came there. */
            const doubleClick = async (at) => {
                await untilNothingPending(page);
                await holdTheClock(page);
                let under;
                const posts = await postsDuring(page, async () => {
                    await page.mouse.move(...at);
                    for (const clickCount of [1, 2]) {
                        await page.mouse.down({ clickCount });
                        await page.mouse.up({ clickCount });
                        under ??= await page.evaluate(([x, y]) => {
                            const button = document.elementFromPoint(x, y)?.closest('button');
                            return button ? button.id || button.textContent.trim() : '';
                        }, at);
                    }
                });
                return { posts, under };
            };

            for (const place of ['days', 'turn', 'workbench', 'undo', memberRef]) {
                const link = page.locator(savesLink(place));
                await expect(link, place).toHaveCount(1);
                await standAt(page, link);
                // Where Accept all, or failing that another button, comes to
                // stand when the link is followed: the link is scrolled there.
                const at = await link.evaluate((one) => {
                    const middle = (box) => box.top + box.height / 2;
                    document.querySelector(one.getAttribute('href')).scrollIntoView();
                    const boxes = ['[data-roll-set-accept]', '[data-roll-accept]', '.button:is(button):not([disabled])']
                        .flatMap((kind) => Array.from(document.querySelectorAll(kind)))
                        .map((button) => [button, button.getBoundingClientRect()])
                        // Seen, whole, and with nothing over it.
                        .filter(([button, box]) => box.height && box.top >= 0 && box.bottom <= window.innerHeight
                            && [box.left + 5, box.right - 5].every((x) => document.elementFromPoint(x, middle(box))?.closest('button') === button))
                        .map(([, box]) => box);
                    const words = one.getClientRects()[0];
                    for (const box of boxes) {
                        const left = Math.max(box.left, words.left) + 5;
                        if (left > Math.min(box.right, words.right)) continue;
                        window.scrollBy(0, middle(one.getClientRects()[0]) - middle(box));
                        // Only a place the link did come to.
                        if (Math.abs(middle(one.getClientRects()[0]) - middle(box)) < 2) return [left, middle(box)];
                    }
                    return null;
                });
                const { posts, under } = await doubleClick(at);
                expect(under, `what the link at ${place} brings`).toMatch(/./);
                if (viewport.width < 768) expect(under).toBe('expedition-saves-rolls-accept-all');
                expect(posts, `${place}, over "${under}"`).toEqual([]);
            }

            // A fold shut near the foot of the page draws the page down with
            // it: one that brings a button under the pointer is found by
            // shutting each, at several heights on the screen. The page has
            // its own end for it, and not the room standAt gave it.
            const fold = await page.evaluate(() => {
                document.body.style.paddingBlock = '';
                const folds = Array.from(document.querySelectorAll('#expedition-dashboard details'));
                folds.forEach((one) => { one.open = true; });
                for (const one of folds) {
                    const summary = one.querySelector(':scope > summary');
                    for (let top = 0; top < window.innerHeight; top += 20) {
                        window.scrollBy(0, summary.getBoundingClientRect().top - top);
                        const from = window.scrollY;
                        const box = summary.getBoundingClientRect();
                        const at = [box.left + Math.min(box.width / 2, 60), box.top + box.height / 2];
                        if (document.elementFromPoint(...at)?.closest('summary') !== summary) continue;
                        one.open = false;
                        const button = document.elementFromPoint(...at)?.closest('button:not([disabled])');
                        one.open = true;
                        window.scrollTo(0, from);
                        if (button) return { at, name: summary.textContent.trim() };
                    }
                }
                return null;
            });
            expect(fold, 'a fold that brings a button under the pointer').not.toBeNull();
            const shut = await doubleClick(fold.at);
            expect(shut.under, fold.name).toMatch(/./);
            expect(shut.posts, fold.name).toEqual([]);
        });

        test(`what is meant is heard at once: the menu's item, by key and by mouse, and a No, at ${size}`, async ({ page }) => {
            await aTable(page, viewport, 'E2E Double meant');
            const question = page.locator(CONFIRM_PANEL);
            // The menu opened and Tab to its Delete, all in one instant.
            await page.locator(EXPEDITION_MENU_BUTTON).focus();
            await holdTheClock(page);
            await page.keyboard.press('Enter');
            await page.keyboard.press('Tab');
            await page.keyboard.press('Tab');
            await expect(page.locator('#expedition-delete')).toBeFocused();
            await page.keyboard.press('Enter');
            await expect(question).toHaveCount(1);
            // Back to its Cancel, and that pressed.
            await page.keyboard.press('Shift+Tab');
            await expect(page.locator(CONFIRM_NO)).toBeFocused();
            await page.keyboard.press('Enter');
            await expect(question).toHaveCount(0);
            await page.clock.resume();
            await page.click(EXPEDITION_MENU_BUTTON);
            await expect(page.locator('#expedition-delete')).toBeHidden();
            await untilNothingPending(page);
            await standAt(page, EXPEDITION_MENU_BUTTON);
            await holdTheClock(page);
            await clickAtOnce(page, EXPEDITION_MENU_BUTTON);
            await expect(page.locator('#expedition-delete')).toBeVisible();
            await clickAtOnce(page, '#expedition-delete');
            await expect(question).toHaveCount(1);
            await page.clock.resume();
            await page.click(CONFIRM_NO);
            await expect(question).toHaveCount(0);

            // The menu opened, and a press on words elsewhere shuts it at once.
            await page.keyboard.press('Escape');
            await expect(page.locator('#expedition-delete')).toBeHidden();
            await untilNothingPending(page);
            await standAt(page, EXPEDITION_MENU_BUTTON, NEAR_THE_TOP);
            await holdTheClock(page);
            await clickAtOnce(page, EXPEDITION_MENU_BUTTON);
            await expect(page.locator('#expedition-delete')).toBeVisible();
            await clickAtOnce(page, STAGE_TITLE);
            await expect(page.locator('#expedition-delete')).toBeHidden();
            // And a double click there selects a word.
            await page.locator(STAGE_TITLE).dblclick({ position: { x: 10, y: 8 } });
            expect(await page.evaluate(() => window.getSelection().toString().trim())).not.toBe('');
            await page.clock.resume();
        });
    }

    test('Enter held down is one press: the question of End stays, and Roll throws once', async ({ page }) => {
        const { member, memberRef } = await aTable(page, VIEWPORTS[3], 'E2E Double held');
        const { maximum: whole } = await fatigueOf(memberRow(page, member));
        await setFatigue(page, member, -whole);
        // Two seconds of a key's repeats, thirty a second. Playwright's down
        // of a key already down is a repeat of it.
        const hold = async (key, control) => {
            await untilNothingPending(page);
            await page.locator(control).focus();
            await holdTheClock(page);
            return postsDuring(page, async () => {
                for (let repeats = 0; repeats < 60; repeats += 1) {
                    await page.keyboard.down(key);
                    await page.clock.runFor(33);
                }
                await page.keyboard.up(key);
            });
        };
        for (const key of ['Enter', 'Space']) {
            const thrown = await hold(key, `${saveRow(memberRef)}-again`);
            expect(thrown.map((path) => path.endsWith(EXPEDITION_POSTS.reroll)), `Roll by ${key}: ${thrown}`).toEqual([true]);
            expect(await hold(key, END_EXPEDITION), `End by ${key}`).toEqual([]);
            await expect(page.locator(CONFIRM_PANEL)).toHaveCount(1);
            await page.click(CONFIRM_NO);
        }
        // A link to the saves followed, and after a pause Accept pressed.
        await page.click(savesLink('days'));
        await untilPainted(page, EXPEDITION_POSTS.fighterSave, () => page.click(`${saveRow(memberRef)}-accept`));
    });

    test('a number typed since makes an Enter count, and two bare ones count once', async ({ page }) => {
        const { member } = await aTable(page, { width: 1280, height: 800 }, 'E2E Double typed');
        const box = memberRow(page, member).locator('input[name="fatigue"]');
        await memberRow(page, member).locator('details.expedition-control').first().locator('summary').click();
        await untilNothingPending(page);
        await box.focus();
        await holdTheClock(page);
        const enter = async (typed) => {
            const answered = page.waitForResponse((response) => response.url().endsWith(EXPEDITION_POSTS.pools));
            if (typed) {
                await box.selectText();
                await page.keyboard.type(typed);
            }
            await page.keyboard.press('Enter');
            await (await answered).finished();
            await expect(page.locator('[data-expedition-pending]')).toHaveCount(0);
            await expect(box).toBeFocused();
        };
        const posts = await postsDuring(page, async () => {
            await enter('3');
            await enter('4');
            await page.keyboard.press('Enter');
        });
        expect(posts).toHaveLength(2);
        await expect(memberRow(page, member).locator('.expedition-pool-fatigue .expedition-pool-figure')).toContainText('4/');
    });

    for (const viewport of VIEWPORTS) {
        const size = `${viewport.width}x${viewport.height}`;

        test(`the last save, in a fight and out of one, at ${size}`, async ({ page }) => {
            test.setTimeout(240000);
            const { member, memberRef } = await aTable(page, viewport, 'E2E Double save');
            const { maximum: whole } = await fatigueOf(memberRow(page, member));
            await setFatigue(page, member, -whole);
            // The beast down too: nobody can act, and Next turn is there.
            await setMonsterBody(page, 0);
            const { lives } = await savesOf(page, memberRef);
            await pinDice(page, '**/days/', daysThatMeetNothing().seed);
            const save = (first) => async (button) => {
                if (await page.locator(saveRow(memberRef)).count() === 0) await first();
                await page.locator(`${saveRow(memberRef)}-total`).fill(String(lives.total));
                return {
                    control: button === 'accept' ? `${saveRow(memberRef)}-accept` : `${SAVE_ROLLS}-accept-all`,
                    gone: SAVE_ROLLS,
                    post: EXPEDITION_POSTS.fighterSave,
                };
            };
            // The next day asks for another, then the next turn does.
            await sweep(page, save(() => untilPainted(page, EXPEDITION_POSTS.days, () => page.click(DAYS_MORE))));
            const nextTurn = () => beginNextTurn(page);
            await nextTurn();
            await sweep(page, save(nextTurn));
            // Wherever on the screen it stood: End combat comes under its right
            // side at some of them on a phone, and is not pressed.
            const under = [];
            for (const down of DOWN) {
                const { control: acceptAll, gone, post } = await save(nextTurn)('accept-all');
                const pressed = await pressTwice(page, {
                    control: acceptAll, gone, by: 'mouse', across: 0.98, down,
                });
                expect(pressed.posts.map((path) => path.endsWith(post)), `${down} down: ${pressed.posts}`).toEqual([true]);
                under.push(pressed.under);
            }
            if (viewport.width < 768) expect(under).toContain('expedition-end-combat');

            // Next turn itself, right after an Accept and elsewhere on the
            // screen, is a press of its own.
            const { control } = await save(nextTurn)('accept');
            await standAt(page, control, NEAR_THE_TOP);
            await holdTheClock(page);
            const posts = await postsDuring(page, async () => {
                await page.click(control);
                await expect(page.locator(SAVE_ROLLS)).toHaveCount(0);
                await standAt(page, NEXT_TURN, NEAR_THE_FOOT);
                await clickAtOnce(page, NEXT_TURN);
                await expect(page.locator(SAVE_ROLLS)).toHaveCount(1);
            });
            expect(posts).toHaveLength(2);
            expect(posts[1].endsWith(EXPEDITION_POSTS.nextTurn)).toBe(true);
        });

        test(`the last roll for initiative, at ${size}`, async ({ page }) => {
            test.setTimeout(240000);
            const { memberRef, beastRef } = await aTable(page, viewport, 'E2E Double initiative');
            await sweep(page, async (button) => {
                await beginNextTurn(page);
                if (button === 'accept') {
                    await untilPainted(page, EXPEDITION_POSTS.rollInitiative, () => page.click(`${initiativeRow(beastRef)}-accept`));
                    await expect(page.locator(INITIATIVE_ROW)).toHaveCount(1);
                }
                return {
                    control: button === 'accept' ? `${initiativeRow(memberRef)}-accept` : `${INITIATIVE_ROLLS}-accept-all`,
                    gone: INITIATIVE_ROLLS,
                    post: EXPEDITION_POSTS.rollInitiative,
                };
            });
        });

        test(`the last die of a blow, at ${size}`, async ({ page }) => {
            test.setTimeout(240000);
            const {
                dashboard, memberRef, beastRef,
            } = await aTable(page, viewport, 'E2E Double blow');
            let written = false;
            await sweep(page, async (button) => {
                if (written) await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
                written = true;
                const bench = await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
                // One short of the number that hits: the d20 is all it rolls.
                const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
                await page.locator(`${COMBAT} ${WORKBENCH_ROLL}-total`).fill(String(face - 1));
                return {
                    control: `${WORKBENCH_ROLL}-${button}`,
                    gone: WORKBENCH_ROLL_THROWN,
                    post: button === 'accept' ? EXPEDITION_POSTS.workbenchState : EXPEDITION_POSTS.workbenchResolve,
                };
            });
        });
    }
});
