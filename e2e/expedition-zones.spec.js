/**
 * The adventure dashboard's skeleton (tarmar-studio #526): a bar across the
 * top, and under it three parts.
 *
 * The bar says the expedition's name, its party, the day, the terrain and,
 * while a fight is on, its turn. New expedition, the menu (the name's box
 * and Delete) and End, or Reopen once it has ended, are at its far end
 * (#548). The parts are who is on the field, the stage (the days, the
 * encounters, the combat) and the log with the notes. With room they stand
 * side by side in that order; below the tablet's breakpoint they stack, the
 * log and the notes go under the stage where their title folds them away,
 * and every control is tall enough for a thumb.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml). No number of any canon is this
 * file's: the day, the terrain and the turn the bar shows are held to what
 * the panels under it show and to the record.
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, scrollsSideways, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { pinDice } = require('./dice');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, TABLET_SCREEN, LAPTOP_SCREEN, TOUCH_TARGET_HEIGHT, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, CONFIRM_PANEL, CONFIRM_YES, CONFIRM_NO, startExpedition, openExpeditionMenu, shutExpeditionMenu, addBeastNamed, daysCount, saveBox,
    daysThatMeetNothing, deleteExpeditionsNamed, onTheRecord, untilPainted, EXPEDITION_MENU,
    EXPEDITION_MENU_BUTTON, EXPEDITION_MENU_BODY, PARTY_PANEL, MONSTERS_PANEL, DAYS_PANEL, COMBAT,
    LOG_ENTRY, addMember, addPeople, armWithASword, chooseOnTheWorkbench, partyCards, othersCards,
    fighterRef, inTheDatabase, endExpedition, reopenExpedition,
    NEW_EXPEDITION, END_EXPEDITION, REOPEN_EXPEDITION, EXPEDITIONS_PATH,
    BY_HAND, openByHand, nextTurnAndItsInitiative, NEAR_THE_FOOT, standAt, STAGE_TITLE,
    beginNextTurn, untilNothingPending,
} = require('./expedition');

const FIELD = '#expedition-zone-field';
const STAGE = '#expedition-zone-stage';
const SIDE = '#expedition-zone-side';
const SIDE_FOLD = '#expedition-zone-side-fold';
const SIDE_TITLE = '#expedition-zone-side-title';
const ENCOUNTERS_PANEL = '[data-expedition-panel="encounters"]';
const LOG_PANEL = '[data-expedition-panel="log"]';
const NOTES = '#expedition-notes';
const FACT_DAY = '#expedition-fact-day';
const FACT_TERRAIN = '#expedition-fact-terrain';
const FACT_COMBAT = '#expedition-fact-combat';
const DAYS_TERRAIN = '#expedition-days-terrain';
/** The name's field in the menu, and the reason written under it when a save is refused. */
const NAME = '#expedition-name';
const NAME_FIELD = `${EXPEDITION_MENU_BODY} [data-field="name"]`;
const NAME_REFUSAL = `${NAME_FIELD} .autosave-error`;
/** A wide desk, the widest the page is laid out for. */
const DESK_SCREEN = { width: 1440, height: 900 };
/** The narrowest window that still has the three parts side by side, and the one a pixel under it. */
const NARROWEST_SIDE_BY_SIDE = { width: 1100, height: 800 };
const WIDEST_STACKED = { width: 1099, height: 800 };
/** What is pressed in the bar of an expedition under way, in the order it stands there. */
const BAR_BUTTONS = [NEW_EXPEDITION, EXPEDITION_MENU_BUTTON, END_EXPEDITION];
/** The question End or Reopen asks: in the bar, beside its button. */
const BAR_QUESTION = `#expedition-bar-actions > ${CONFIRM_PANEL}`;
/** The widths the bar is held to, and a phone smaller than any of them. */
const BAR_SCREENS = [
    { width: 1400, height: 900 }, NARROWEST_SIDE_BY_SIDE, TABLET_SCREEN, PHONE_SCREEN, SMALL_PHONE_SCREEN,
];
/** Everything that folds, in the bar and the parts. */
const FOLDS = ':is(.expedition-top-bar, .expedition-zone) details';
/** Everything that is pressed, chosen from, typed in or followed: in the bar, in the parts and in a notice over them. Every link, not only one drawn as a button. */
const CONTROLS = ':is(.expedition-top-bar, .expedition-zone, .expedition-notice) :is(button, input:not([type="hidden"]), select, textarea, summary, a)';
/** The party's own page, linked from the bar, and the notice that its party is disbanded, with the way back. */
const PARTY_LINK = '#expedition-party-line a';
const DISBANDED_NOTICE = '#expedition-party-disbanded';
/** How far two edges that should line up may differ: less than a pixel. */
const LINED_UP = 1;

/**
 * Where a part or a panel is drawn.
 * @param {import('@playwright/test').Page} page
 * @param {string} selector
 * @returns {Promise<{x: number, y: number, width: number, height: number, right: number, bottom: number}>}
 */
async function drawn(page, selector) {
    const box = await page.locator(selector).boundingBox();
    expect(box, `${selector} is not drawn`).not.toBeNull();
    return { ...box, right: box.x + box.width, bottom: box.y + box.height };
}

/**
 * Every control the page shows, with how tall it is drawn.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<Array<{control: string, height: number}>>}
 */
function controlsDrawn(page) {
    return page.locator(CONTROLS).evaluateAll((all) => all
        .filter((control) => control.checkVisibility())
        .map((control) => ({
            control: [
                control.tagName.toLowerCase(),
                control.id && `#${control.id}`,
                control.getAttribute('name') && `[name=${control.getAttribute('name')}]`,
                control.className && `.${control.className}`,
                control.parentElement.id && ` in #${control.parentElement.id}`,
            ].filter(Boolean).join(''),
            height: control.getBoundingClientRect().height,
        })));
}

/**
 * Whether two boxes as drawn have any part of the screen in common.
 * @param {{x: number, y: number, right: number, bottom: number}} one
 * @param {{x: number, y: number, right: number, bottom: number}} other
 */
function overlap(one, other) {
    return one.x < other.right && other.x < one.right && one.y < other.bottom && other.y < one.bottom;
}

/**
 * Hold the bar's buttons, and the question one of them asks once it is open,
 * to the screen: each inside it, none over another, the question under the
 * button that asked it with its own words and both answers in view.
 * @param {import('@playwright/test').Page} page
 * @param {string[]} buttons - in the order they stand in the bar
 * @param {string} at - names the state in a failure
 * @param {{asked?: string}} [options] - the button whose question is open
 */
async function expectBarFits(page, buttons, at, { asked } = {}) {
    expect(await scrollsSideways(page), `the page scrolls sideways ${at}`).toBe(false);
    const bar = await drawn(page, '#expedition-top-bar');
    const parts = [...buttons, '#expedition-top-bar h1', '#expedition-facts'];
    if (asked) parts.push(BAR_QUESTION);
    const boxes = await Promise.all(parts.map((part) => drawn(page, part)));
    boxes.forEach((box, index) => {
        expect(box.x, `${parts[index]} starts in the bar ${at}`).toBeGreaterThanOrEqual(bar.x);
        expect(box.right, `${parts[index]} ends in the bar ${at}`).toBeLessThanOrEqual(bar.right);
        expect(box.bottom, `${parts[index]} is inside the bar ${at}`).toBeLessThanOrEqual(bar.bottom);
        boxes.slice(index + 1).forEach((other, later) => {
            expect(overlap(box, other), `${parts[index]} is over ${parts[index + 1 + later]} ${at}`).toBe(false);
        });
    });
    if (!asked) return;
    const question = page.locator(BAR_QUESTION);
    const button = boxes[buttons.indexOf(asked)];
    const box = boxes[boxes.length - 1];
    expect(box.y, `the question is under its button ${at}`).toBeGreaterThanOrEqual(button.bottom);
    expect(box.y - button.bottom, `the question is beside its button ${at}`).toBeLessThan(button.height);
    expect(await question.evaluate((panel) => panel.scrollWidth <= panel.clientWidth
        && panel.scrollHeight <= panel.clientHeight), `the question is not cut off ${at}`).toBe(true);
    for (const answer of [CONFIRM_NO, CONFIRM_YES]) await expect(page.locator(answer)).toBeInViewport({ ratio: 1 });
}

/** Those of them too short for a thumb. */
function tooShort(controls) {
    return controls.filter(({ height }) => height < TOUCH_TARGET_HEIGHT);
}

/** The three parts, as drawn. */
async function theParts(page) {
    return { field: await drawn(page, FIELD), stage: await drawn(page, STAGE), side: await drawn(page, SIDE) };
}

test.describe('The adventure dashboard: the top bar and the three parts', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    function named(prefix) {
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        return name;
    }

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    test('each panel is in its part, whatever the width', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Parts'));
        for (const [part, panels] of [
            [FIELD, [PARTY_PANEL, MONSTERS_PANEL]],
            [STAGE, [DAYS_PANEL, ENCOUNTERS_PANEL, COMBAT]],
            [SIDE, [LOG_PANEL, NOTES]],
        ]) {
            for (const panel of panels) {
                await expect(page.locator(panel), `${panel} is on the page once`).toHaveCount(1);
                await expect(page.locator(`${part} ${panel}`), `${panel} is in ${part}`).toHaveCount(1);
            }
            // Each part is a region named by the title written over it.
            const title = await page.locator(part).getAttribute('aria-labelledby');
            await expect(page.locator(`${part} #${title}`)).not.toBeEmpty();
        }
        // The panel the menu's controls used to be in is gone.
        await expect(page.locator('#expedition-manage-heading')).toHaveCount(0);
    });

    test('with room the three parts stand side by side: the field, the stage, the log and notes', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Side By Side'));
        for (const screen of [DESK_SCREEN, LAPTOP_SCREEN, NARROWEST_SIDE_BY_SIDE]) {
            await page.setViewportSize(screen);
            await inEitherFont(page, async (font) => {
                const at = `at ${screen.width}px${font}`;
                const { field, stage, side } = await theParts(page);
                expect(field.right, `the field ends before the stage ${at}`).toBeLessThanOrEqual(stage.x);
                expect(stage.right, `the stage ends before the log ${at}`).toBeLessThanOrEqual(side.x);
                expect(Math.abs(stage.y - field.y), `the stage starts level with the field ${at}`).toBeLessThan(LINED_UP);
                expect(Math.abs(side.y - field.y), `the log starts level with the field ${at}`).toBeLessThan(LINED_UP);
                // The stage is the widest: it is where the play is.
                expect(stage.width, `the stage is wider than the field ${at}`).toBeGreaterThan(field.width);
                expect(stage.width, `the stage is wider than the log ${at}`).toBeGreaterThan(side.width);
                expect(side.right, `the log ends on the screen ${at}`).toBeLessThanOrEqual(screen.width);
                expect(await scrollsSideways(page), `the page scrolls sideways ${at}`).toBe(false);
                // The bar is over all three.
                const bar = await drawn(page, '#expedition-top-bar');
                expect(bar.bottom, `the bar is above the parts ${at}`).toBeLessThanOrEqual(field.y);
                expect(bar.x, `the bar starts where the field does ${at}`).toBeLessThanOrEqual(field.x + LINED_UP);
                expect(bar.right, `the bar ends where the log does ${at}`).toBeGreaterThanOrEqual(side.right - LINED_UP);
                // On the stage the combat is under the days.
                const days = await drawn(page, '.expedition-days');
                const combat = await drawn(page, '.expedition-combat');
                expect(days.bottom, `the combat is under the days ${at}`).toBeLessThanOrEqual(combat.y);
            });
        }
        // On the wide desk the days have the encounters beside them.
        await page.setViewportSize(DESK_SCREEN);
        const days = await drawn(page, '.expedition-days');
        const encounters = await drawn(page, '.expedition-encounters');
        expect(days.right).toBeLessThanOrEqual(encounters.x);
        expect(Math.abs(encounters.y - days.y)).toBeLessThan(LINED_UP);
    });

    test('below the tablet breakpoint the parts stack, the log folds under the stage, and a thumb can hit every control', async ({ page }) => {
        test.setTimeout(90000);
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Stacked'));
        for (const screen of [WIDEST_STACKED, TABLET_SCREEN, PHONE_SCREEN]) {
            await page.setViewportSize(screen);
            await page.reload();
            await openExpeditionMenu(page);
            await inEitherFont(page, async (font) => {
                const at = `at ${screen.width}px${font}`;
                const { field, stage, side } = await theParts(page);
                expect(field.bottom, `the stage is under the field ${at}`).toBeLessThanOrEqual(stage.y);
                expect(stage.bottom, `the log is under the stage ${at}`).toBeLessThanOrEqual(side.y);
                for (const [name, part] of [['the stage', stage], ['the log', side]]) {
                    expect(Math.abs(part.x - field.x), `${name} starts where the field does ${at}`).toBeLessThan(LINED_UP);
                    expect(Math.abs(part.width - field.width), `${name} is as wide as the field ${at}`).toBeLessThan(LINED_UP);
                }
                expect(side.right, `the log ends on the screen ${at}`).toBeLessThanOrEqual(screen.width);
                expect(await scrollsSideways(page), `the page scrolls sideways ${at}`).toBe(false);

                // The bar's buttons, what its menu holds, and the title that
                // folds the log away.
                for (const button of BAR_BUTTONS) {
                    await expectTouchTarget(page.locator(button), `${button} ${at}`);
                }
                await expectTouchTarget(page.locator(SIDE_TITLE), `the log's title ${at}`);
                const held = page.locator(`${EXPEDITION_MENU_BODY} :is(input:not([type="hidden"]), button)`);
                expect(await held.count(), `the menu holds the name and Delete ${at}`).toBe(2);
                for (let index = 0; index < 2; index += 1) {
                    await expectTouchTarget(held.nth(index), `control ${index} of the menu ${at}`);
                    const box = await held.nth(index).boundingBox();
                    expect(box.x, `control ${index} of the menu starts on the screen ${at}`).toBeGreaterThanOrEqual(0);
                    expect(box.x + box.width, `control ${index} of the menu ends on the screen ${at}`)
                        .toBeLessThanOrEqual(screen.width);
                }
            });
        }

        // On the tablet the title folds the log and the notes away, and
        // brings them back.
        await page.setViewportSize(TABLET_SCREEN);
        await page.reload();
        await expect(page.locator(SIDE_FOLD)).toHaveAttribute('open', '');
        await expect(page.locator(LOG_ENTRY).first()).toBeVisible();
        await expect(page.locator(NOTES)).toBeVisible();
        await page.click(SIDE_TITLE);
        await expect(page.locator(SIDE_FOLD)).not.toHaveAttribute('open', '');
        await expect(page.locator(LOG_ENTRY).first()).toBeHidden();
        await expect(page.locator(NOTES)).toBeHidden();
        await expect(page.locator(SIDE_TITLE)).toBeVisible();
        await page.click(SIDE_TITLE);
        await expect(page.locator(LOG_ENTRY).first()).toBeVisible();
        await expect(page.locator(NOTES)).toBeVisible();
    });

    test('on a tablet a thumb can hit every control of the bar and the parts, with all that folds open and a fight on', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('E2E Thumb Member');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        await startExpedition(page, named('E2E Thumb'));
        // Someone on every kind of card, a fight on with its order rolled,
        // and the workbench with an actor and a target, so each panel draws
        // all it has: the cards' forms, the order's own, the options, the dice.
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 2);
        await addPeople(page, 'guard', 1);
        await nextTurnAndItsInitiative(page);
        await chooseOnTheWorkbench(page, {
            actor: await fighterRef(partyCards(page).first()),
            target: await fighterRef(othersCards(page).first()),
        });
        await openByHand(page, BY_HAND.initiative);
        await expect(page.locator('#expedition-initiative-fighter')).toBeVisible();

        await page.setViewportSize(TABLET_SCREEN);
        await page.reload();
        // All that folds is opened at once, not pressed one by one as a Game
        // Master would: what is held to account here is how tall each control
        // is drawn, and the menu shuts when anything else is pressed.
        await page.locator(FOLDS).evaluateAll((folds) => folds.forEach((fold) => { fold.open = true; }));
        await expect(page.locator('#expedition-initiative-total')).toBeVisible();
        await expect(page.locator('#expedition-name')).toBeVisible();
        // The bar's link to the party is one of them: a link is a control too.
        await expect(page.locator(PARTY_LINK)).toBeVisible();
        expect(await page.locator(CONTROLS).evaluateAll(
            (all, link) => all.includes(document.querySelector(link)), PARTY_LINK,
        ), 'the link to the party is measured').toBe(true);
        await inEitherFont(page, async (font) => {
            const controls = await controlsDrawn(page);
            // The cards' forms, the order's, the workbench's and the menu's
            // are all among them.
            expect(controls.length, `controls measured${font}`).toBeGreaterThan(40);
            expect(tooShort(controls), `controls too short to touch at ${TABLET_SCREEN.width}px${font}`).toEqual([]);
            expect(await scrollsSideways(page), `the page scrolls sideways${font}`).toBe(false);
        });
    });

    test('on a tablet a thumb can hit the way back that a notice offers when the party is disbanded', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const name = named('E2E Thumb Notice');
        await startExpedition(page, name);
        // The expedition's party is named as it is (startExpedition).
        inTheDatabase(`
from parties.models import Party
assert Party.objects.filter(name=${JSON.stringify(name)}).update(is_deleted=True) == 1
`);
        try {
            await page.setViewportSize(TABLET_SCREEN);
            await page.reload();
            const restore = page.locator(`${DISBANDED_NOTICE} button`);
            await expect(restore).toBeVisible();
            expect(await page.locator(CONTROLS).evaluateAll(
                (all, button) => all.includes(document.querySelector(button)), `${DISBANDED_NOTICE} button`,
            ), 'the notice\'s button is measured').toBe(true);
            await inEitherFont(page, async (font) => {
                await expectTouchTarget(restore, `the notice's button${font}`);
                expect(tooShort(await controlsDrawn(page)), `controls too short to touch${font}`).toEqual([]);
            });
        } finally {
            // Restored: the party is left as the expedition made it.
            inTheDatabase(`
from parties.models import Party
Party.objects.filter(name=${JSON.stringify(name)}).update(is_deleted=False)
`);
        }
    });

    test('the bar says the day, the terrain and the turn of a fight, and each is drawn again as it changes', async ({ page }) => {
        test.setTimeout(90000);
        await loginAs(page, TEST_ADMIN);
        const name = named('E2E Top Bar');
        const dashboard = await startExpedition(page, name);

        // As it starts: the name, the party, no day yet, the terrain the
        // days panel shows, and no fight.
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(name);
        await expect(page.locator('#expedition-party-line a')).toBeVisible();
        const started = await page.locator(DAYS_TERRAIN).inputValue();
        await expect(page.locator(FACT_DAY)).toHaveAttribute('data-day', '0');
        await expect(page.locator(FACT_TERRAIN)).toHaveAttribute('data-terrain', started);
        await expect(page.locator(FACT_TERRAIN)).not.toBeEmpty();
        await expect(page.locator(FACT_COMBAT)).toHaveCount(0);

        // A day more, whose checks meet nothing: the bar counts it with the
        // days panel.
        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(FACT_DAY)).toHaveAttribute('data-day', '1');
        await expect(page.locator(FACT_DAY)).toContainText('1');

        // Another terrain set: the bar names it.
        const terrain = await page.locator(`${DAYS_TERRAIN} option:not([value="${started}"])`).first().getAttribute('value');
        const before = (await page.locator(FACT_TERRAIN).textContent()).trim();
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, terrain));
        await expect(page.locator(FACT_TERRAIN)).toHaveAttribute('data-terrain', terrain);
        await expect(page.locator(FACT_TERRAIN)).not.toHaveText(before);
        await expect(page.locator(FACT_DAY)).toHaveAttribute('data-day', '1');

        // Undo takes back the newest line, the terrain's: the bar says the
        // terrain the expedition started on again.
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(page.locator(FACT_TERRAIN)).toHaveAttribute('data-terrain', started);
        await expect(page.locator(FACT_TERRAIN)).toHaveText(before);

        // A fight: its turn comes into the bar with the first turn, counts
        // with the combat panel, and leaves when the fight is ended.
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        await expect(page.locator(FACT_COMBAT)).toHaveCount(0);
        for (const turn of ['1', '2']) {
            await beginNextTurn(page);
            await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', turn);
            await expect(page.locator(FACT_COMBAT)).toHaveAttribute('data-turn', turn);
            await expect(page.locator(FACT_COMBAT)).toContainText(turn);
        }
        expect(onTheRecord(dashboard).turn).toBe(2);
        await page.click('#expedition-end-combat');
        await untilPainted(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await expect(page.locator(FACT_COMBAT)).toHaveCount(0);
        expect(onTheRecord(dashboard).turn).toBe(0);

        // Loaded again, the bar says what it said.
        await page.reload();
        await expect(page.locator(FACT_DAY)).toHaveAttribute('data-day', '1');
        await expect(page.locator(FACT_TERRAIN)).toHaveAttribute('data-terrain', started);
        await expect(page.locator(FACT_COMBAT)).toHaveCount(0);
    });

    test('ended with a fight on, the bar names no fight, and reopened it names the same one', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Ended In A Fight'));
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        await beginNextTurn(page);
        await expect(page.locator(FACT_COMBAT)).toHaveAttribute('data-turn', '1');

        // Ended without End combat: the record keeps the turn, and the bar
        // does not say a fight is on.
        await endExpedition(page);
        await expect(page.locator(FACT_DAY)).toBeVisible();
        await expect(page.locator(FACT_COMBAT)).toHaveCount(0);
        expect(onTheRecord(dashboard).turn).toBe(1);

        // Reopened, the fight goes on where it was.
        await reopenExpedition(page);
        await expect(page.locator(FACT_COMBAT)).toHaveAttribute('data-turn', '1');
    });

    test('New expedition is on the bar under way and ended, and leaves the expedition as it was', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Bar New'));
        const under = onTheRecord(dashboard).kinds;
        await page.click(NEW_EXPEDITION);
        await page.waitForURL(`**${EXPEDITIONS_PATH}create/`);
        expect(onTheRecord(dashboard).kinds).toEqual(under);

        await page.goto(dashboard);
        await expect(page.locator('#expedition-ended-notice')).toHaveCount(0);
        await endExpedition(page);
        const ended = onTheRecord(dashboard).kinds;
        await page.click(NEW_EXPEDITION);
        await page.waitForURL(`**${EXPEDITIONS_PATH}create/`);
        expect(onTheRecord(dashboard).kinds).toEqual(ended);
    });

    test('End is on the bar and asks first, beside itself; ended, Reopen stands in its place and asks too', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Bar End'));
        const menu = page.locator(EXPEDITION_MENU);
        for (const [button, other, kind] of [
            [END_EXPEDITION, REOPEN_EXPEDITION, 'ended'],
            [REOPEN_EXPEDITION, END_EXPEDITION, 'reopened'],
        ]) {
            const before = onTheRecord(dashboard).kinds;
            // In sight with the menu shut, and the only one of the two.
            await expect(menu).not.toHaveAttribute('open', '');
            await expect(page.locator(button)).toBeVisible();
            await expect(page.locator(other)).toHaveCount(0);

            // Pressed with the menu open: the menu shuts and does not open
            // over the question. Cancel leaves the expedition as it was.
            await openExpeditionMenu(page);
            await page.click(button);
            await expect(page.locator(BAR_QUESTION)).toBeVisible();
            await expect(page.locator(CONFIRM_PANEL)).toHaveCount(1);
            await expect(menu).not.toHaveAttribute('open', '');
            await page.click(CONFIRM_NO);
            await expect(page.locator(CONFIRM_PANEL)).toHaveCount(0);
            expect(onTheRecord(dashboard).kinds).toEqual(before);

            // Answered, the page is this expedition's own again.
            await page.click(button);
            await page.click(CONFIRM_YES);
            await expect(page.locator(other)).toBeVisible();
            expect(new URL(page.url()).pathname).toBe(dashboard);
            expect(onTheRecord(dashboard).kinds).toEqual([...before, kind]);
        }
    });

    test('a name refused as End is pressed opens the menu again under End\'s question, not over it', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Bar Refused'));
        await openExpeditionMenu(page);
        await page.locator(NAME).fill('');
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.click(END_EXPEDITION), { expectStatus: 400 });
        await expect(page.locator(NAME_REFUSAL)).toBeVisible();
        await expect(page.locator(BAR_QUESTION)).toBeVisible();
        for (const screen of BAR_SCREENS) {
            await page.setViewportSize(screen);
            const at = `at ${screen.width}px`;
            const held = await drawn(page, EXPEDITION_MENU_BODY);
            for (const part of [END_EXPEDITION, BAR_QUESTION]) {
                expect(overlap(held, await drawn(page, part)), `the menu is over ${part} ${at}`).toBe(false);
            }
            expect(held.x, `the menu starts on the screen ${at}`).toBeGreaterThanOrEqual(0);
            expect(held.right, `the menu ends on the screen ${at}`).toBeLessThanOrEqual(screen.width);
        }
        // Both can still be answered.
        await page.click(CONFIRM_NO);
        await expect(page.locator(BAR_QUESTION)).toHaveCount(0);
        await expect(page.locator(NAME_REFUSAL)).toBeVisible();
    });

    test('the bar fits every screen with a long name, its question open or not, and the keyboard goes through it as the eye does', async ({ page }) => {
        test.setTimeout(150000);
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E The Long Road Over the Broken Hills to the Drowned Watchtower'));
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        // A fight on, so the bar says all it can.
        await beginNextTurn(page);
        await expect(page.locator(FACT_COMBAT)).toBeVisible();

        for (const last of [END_EXPEDITION, REOPEN_EXPEDITION]) {
            const buttons = [NEW_EXPEDITION, EXPEDITION_MENU_BUTTON, last];
            const state = last === END_EXPEDITION ? 'under way' : 'ended';
            for (const screen of BAR_SCREENS) {
                await page.setViewportSize(screen);
                await page.goto(dashboard);
                await inEitherFont(page, async (font) => {
                    const at = `${state} at ${screen.width}px${font}`;
                    await expectBarFits(page, buttons, at);
                    // What the menu holds is on the screen too.
                    await openExpeditionMenu(page);
                    const held = await drawn(page, EXPEDITION_MENU_BODY);
                    expect(held.x, `the menu starts on the screen ${at}`).toBeGreaterThanOrEqual(0);
                    expect(held.right, `the menu ends on the screen ${at}`).toBeLessThanOrEqual(screen.width);
                    await page.keyboard.press('Escape');

                    // Asking moves none of the buttons in the bar. (The page
                    // scrolls to show the question: the button is near the
                    // foot of the screen.)
                    const inTheBar = async () => {
                        const bar = await drawn(page, '#expedition-top-bar');
                        const boxes = await Promise.all(buttons.map((button) => drawn(page, button)));
                        return boxes.map((box) => [box.x - bar.x, box.y - bar.y].map(Math.round));
                    };
                    const before = await inTheBar();
                    await standAt(page, last, NEAR_THE_FOOT);
                    await page.click(last);
                    await expectBarFits(page, buttons, `${at}, asked`, { asked: last });
                    expect(await inTheBar(), `the buttons stay ${at}`).toEqual(before);
                    await page.click(CONFIRM_NO);
                });
            }

            // From New expedition the keyboard goes to the menu, then to End
            // or Reopen, and then into its question's answers.
            await page.click(last);
            await page.locator(NEW_EXPEDITION).focus();
            for (const next of [EXPEDITION_MENU_BUTTON, last, CONFIRM_NO, CONFIRM_YES]) {
                await page.keyboard.press('Tab');
                await expect(page.locator(next), `the focus is on ${next}`).toBeFocused();
            }
            await page.click(CONFIRM_NO);
            if (last === END_EXPEDITION) await endExpedition(page);
        }
    });

    test('the menu is shut until its button is pressed, and Delete in it asks first, beside itself', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const name = named('E2E Menu');
        const dashboard = await startExpedition(page, name);

        // Shut: what it holds is on the page and cannot be seen or pressed.
        const menu = page.locator(EXPEDITION_MENU);
        await expect(menu).not.toHaveAttribute('open', '');
        for (const held of [NAME, '#expedition-delete']) {
            await expect(page.locator(`${EXPEDITION_MENU_BODY} ${held}`)).toHaveCount(1);
            await expect(page.locator(held)).toBeHidden();
        }

        // Open, it is drawn under its button and over the page, which does
        // not move for it.
        const stage = await drawn(page, STAGE);
        await openExpeditionMenu(page);
        await expect(menu).toHaveAttribute('open', '');
        const button = await drawn(page, EXPEDITION_MENU_BUTTON);
        const body = await drawn(page, EXPEDITION_MENU_BODY);
        expect(body.y).toBeGreaterThanOrEqual(button.bottom);
        expect(Math.abs(body.right - button.right)).toBeLessThan(LINED_UP);
        expect(await drawn(page, STAGE)).toEqual(stage);
        for (const held of [NAME, '#expedition-delete']) {
            await expect(page.locator(held)).toBeVisible();
            await expect(page.locator(held)).toBeEnabled();
        }

        // Delete asks in the menu, beside its own button; No leaves the
        // expedition as it was.
        await page.click('#expedition-delete');
        const question = page.locator(`${EXPEDITION_MENU_BODY} ${CONFIRM_PANEL}`);
        await expect(question).toBeVisible();
        await expect(page.locator(CONFIRM_PANEL)).toHaveCount(1);
        await page.click(CONFIRM_NO);
        await expect(page.locator(CONFIRM_PANEL)).toHaveCount(0);
        expect(new URL(page.url()).pathname).toBe(dashboard);
        await expect(page.locator('#expedition-delete')).toBeVisible();

        // Pressed again, the button shuts it.
        await page.click(EXPEDITION_MENU_BUTTON);
        await expect(menu).not.toHaveAttribute('open', '');
        await expect(page.locator('#expedition-delete')).toBeHidden();

        // A name saved from the menu is the bar's name at once.
        const renamed = named('E2E Menu Renamed');
        await openExpeditionMenu(page);
        await saveBox(page, '#expedition-name', renamed);
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(renamed);
        await page.reload();
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(renamed);
    });

    test('a rename is undone in the bar and in its box, and the next one is saved from there', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const first = named('E2E Rename First');
        const second = named('E2E Rename Second');
        const third = named('E2E Rename Third');
        await startExpedition(page, first);
        const heading = page.locator('#expedition-top-bar h1');
        await openExpeditionMenu(page);
        await saveBox(page, NAME, second);
        await expect(heading).toHaveText(second);
        await shutExpeditionMenu(page);

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(heading).toHaveText(first);
        await expect(page).toHaveTitle(first);
        await openExpeditionMenu(page);
        await expect(page.locator(NAME)).toHaveValue(first);
        // The server takes a save only from a box that started from what it holds.
        await saveBox(page, NAME, third);
        await expect(heading).toHaveText(third);
        await page.reload();
        await expect(heading).toHaveText(third);
    });

    /**
     * Press Undo and keep the server's answer from the page.
     * @returns {Promise<() => Promise<void>>} gives the page the answer, and comes back once it is painted
     */
    async function undoAndHoldTheAnswer(page) {
        let letGo;
        const held = new Promise((resolve) => { letGo = resolve; });
        let answered;
        const reached = new Promise((resolve) => { answered = resolve; });
        await page.route((url) => EXPEDITION_POSTS.undo.test(url.pathname), async (route) => {
            const answer = await route.fetch();
            answered();
            await held;
            await route.fulfill({ response: answer });
        });
        await page.click('#expedition-undo');
        await reached;
        return async () => {
            const given = page.waitForResponse((response) => EXPEDITION_POSTS.undo.test(new URL(response.url()).pathname));
            letGo();
            await given;
            await untilNothingPending(page);
        };
    }

    test('an Undo answered after a rename made since leaves the new name', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const second = named('E2E Undo Late Second');
        const third = named('E2E Undo Late Third');
        await startExpedition(page, named('E2E Undo Late First'));
        const heading = page.locator('#expedition-top-bar h1');
        const day = page.locator(FACT_DAY);
        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));
        await expect(day).toHaveAttribute('data-day', '1');

        const giveTheAnswer = await undoAndHoldTheAnswer(page);
        await openExpeditionMenu(page);
        await saveBox(page, NAME, second);
        await expect(heading).toHaveText(second);
        await giveTheAnswer();

        await expect(day).toHaveAttribute('data-day', '0');
        await expect(heading).toHaveText(second);
        await openExpeditionMenu(page);
        await expect(page.locator(NAME)).toHaveValue(second);
        await saveBox(page, NAME, third);
        await expect(heading).toHaveText(third);
    });

    test('a name typed while another Game Master changes it is refused, and theirs stands', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const theirs = named('E2E Undo Typed Theirs');
        await startExpedition(page, named('E2E Undo Typed First'));
        const heading = page.locator('#expedition-top-bar h1');
        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));
        const elsewhere = await page.context().newPage();
        await elsewhere.goto(page.url());
        await openExpeditionMenu(elsewhere);
        await saveBox(elsewhere, NAME, theirs);

        // The page has not heard of it, so its Undo is refused, with the page as it now stands.
        const giveTheAnswer = await undoAndHoldTheAnswer(page);
        await openExpeditionMenu(page);
        const mine = named('E2E Undo Typed Mine');
        await page.fill(NAME, mine);
        await giveTheAnswer();
        await expect(heading).toHaveText(theirs);
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.locator(NAME).blur(), { expectStatus: 400 });
        await expect(page.locator(NAME_REFUSAL)).toBeVisible();

        await elsewhere.reload();
        await expect(elsewhere.locator('#expedition-top-bar h1')).toHaveText(theirs);
        await elsewhere.close();
        // The refusal says to copy what was typed, so it is there to copy.
        await expect(page.locator(NAME)).toHaveValue(mine);
    });

    test('Escape shuts the menu, and so does a press or the focus going elsewhere, but not while it asks a question', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Menu Shut'));
        const menu = page.locator(EXPEDITION_MENU);

        // Escape, and the focus is on the menu's button after.
        await openExpeditionMenu(page);
        await page.keyboard.press('Escape');
        await expect(menu).not.toHaveAttribute('open', '');
        await expect(page.locator(EXPEDITION_MENU_BUTTON)).toBeFocused();

        // A press on the page outside it.
        await openExpeditionMenu(page);
        await page.click(STAGE_TITLE);
        await expect(menu).not.toHaveAttribute('open', '');

        // And a press that sends the page no click, as a tablet's does on
        // words nothing is bound to: the menu shuts as the press begins.
        await openExpeditionMenu(page);
        await page.locator(STAGE_TITLE).dispatchEvent('pointerdown');
        await expect(menu).not.toHaveAttribute('open', '');

        // Such a press moves no focus either, so the name's box is left by
        // the menu itself, and what was typed in it is saved.
        const typed = named('E2E Menu Shut Typed');
        await openExpeditionMenu(page);
        await page.fill(NAME, typed);
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.locator(STAGE_TITLE).dispatchEvent('pointerdown'));
        await expect(menu).not.toHaveAttribute('open', '');
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(typed);

        // Tab past the last thing it holds: the focus leaves it.
        await openExpeditionMenu(page);
        await page.locator('#expedition-delete').focus();
        await expect(menu).toHaveAttribute('open', '');
        await page.keyboard.press('Tab');
        await expect(menu).not.toHaveAttribute('open', '');

        // A press elsewhere leaves the name's box, so what was typed in it is
        // saved and not hidden in a shut menu.
        const renamed = named('E2E Menu Shut Renamed');
        await openExpeditionMenu(page);
        await page.fill(NAME, renamed);
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.click(STAGE_TITLE));
        await expect(menu).not.toHaveAttribute('open', '');
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(renamed);

        // Escape cancels it instead: the last saved name is back in the box.
        await openExpeditionMenu(page);
        await page.fill(NAME, `${renamed} and more`);
        await page.keyboard.press('Escape');
        await expect(menu).not.toHaveAttribute('open', '');
        await expect(page.locator(EXPEDITION_MENU_BUTTON)).toBeFocused();
        await expect(page.locator(NAME)).toHaveValue(renamed);

        // A question it asked keeps it open, whatever is pressed, until the
        // question is answered.
        await openExpeditionMenu(page);
        await page.click('#expedition-delete');
        const question = page.locator(`${EXPEDITION_MENU_BODY} ${CONFIRM_PANEL}`);
        await expect(question).toBeVisible();
        await page.click(STAGE_TITLE);
        await page.keyboard.press('Escape');
        await expect(menu).toHaveAttribute('open', '');
        await expect(question).toBeVisible();
        await page.click(CONFIRM_NO);
        await expect(question).toHaveCount(0);
        await expect(menu).toHaveAttribute('open', '');
        await page.keyboard.press('Escape');
        await expect(menu).not.toHaveAttribute('open', '');
        expect(new URL(page.url()).pathname).toBe(dashboard);
    });

    test('a name the server refuses is said in the menu, which stays open, or opens again, to say it', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const name = named('E2E Menu Refused');
        await startExpedition(page, name);
        const menu = page.locator(EXPEDITION_MENU);
        const refusal = page.locator(NAME_REFUSAL);

        // Left for something else in the menu: the refusal is under the box.
        await openExpeditionMenu(page);
        await page.fill(NAME, '   ');
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.keyboard.press('Tab'), { expectStatus: 400 });
        await expect(menu).toHaveAttribute('open', '');
        await expect(page.locator(NAME_FIELD)).toHaveClass(/error/);
        await expect(refusal).toBeVisible();
        await expect(refusal).not.toBeEmpty();

        // While it shows, a press elsewhere leaves the menu open; its own
        // button still shuts it.
        await page.click(STAGE_TITLE);
        await expect(menu).toHaveAttribute('open', '');
        await expect(refusal).toBeVisible();
        await page.click(EXPEDITION_MENU_BUTTON);
        await expect(menu).not.toHaveAttribute('open', '');

        // Back in the box the refusal is cleared, as on any self-saving box.
        await openExpeditionMenu(page);
        await page.locator(NAME).focus();
        await expect(refusal).toHaveCount(0);

        // Left by a press outside the menu: the press shuts the menu and
        // sends the name, and the refusal that comes back opens the menu
        // again, so the reason is in view and not in a shut menu.
        await page.fill(NAME, '   ');
        await standAt(page, EXPEDITION_MENU_BUTTON);
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.click(STAGE_TITLE), { expectStatus: 400 });
        await expect(menu).toHaveAttribute('open', '');
        await expect(refusal).toBeVisible();
        await expect(refusal).toBeInViewport();
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(name);

        // The box keeps what was refused. Escape, from the box or with the
        // refusal showing, puts the last saved name back, sends nothing and
        // shuts the menu.
        let sent = 0;
        page.on('request', (request) => {
            if (request.method() === 'POST') sent += 1;
        });
        await expect(page.locator(NAME)).toHaveValue('   ');
        await page.locator(NAME).focus();
        await page.keyboard.press('Escape');
        await expect(menu).not.toHaveAttribute('open', '');
        await expect(page.locator(NAME)).toHaveValue(name);
        await expect(refusal).toHaveCount(0);
        expect(sent).toBe(0);

        await openExpeditionMenu(page);
        await page.fill(NAME, '   ');
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.keyboard.press('Tab'), { expectStatus: 400 });
        await expect(refusal).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(menu).not.toHaveAttribute('open', '');
        await expect(page.locator(NAME)).toHaveValue(name);
        await expect(refusal).toHaveCount(0);
        expect(sent).toBe(1);

        // The next name typed is saved as any is, and is all that is sent.
        const next = named('E2E Menu Refused Then Named');
        await openExpeditionMenu(page);
        await page.fill(NAME, next);
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.keyboard.press('Tab'));
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(next);
        expect(sent).toBe(2);
        await page.reload();
        await expect(page.locator('#expedition-top-bar h1')).toHaveText(next);
    });
});
