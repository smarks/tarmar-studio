/**
 * The adventure dashboard's day count, its notes and its name box
 * (tarmar-studio #427), as a Game Master uses them at the table: count a day,
 * take one back, set the count outright, jot a note, rename the expedition.
 * Everything on the page is drawn from the records, so each change is checked
 * again after a reload, and against the database.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, createNamedCharacter, TEST_ADMIN, untilAnswered, scrollsSideways,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITIONS_PATH, EXPEDITION_POSTS, CONFIRM_YES, startExpedition, daysCount,
    saveBox, addMember, memberRow, setFatigue, fatigueOf, deleteExpeditionsNamed,
} = require('./expedition');

const LOG_ENTRY = '#expedition-log .expedition-log-entry';
const FEWER = '#expedition-days-fewer';
const MORE = '#expedition-days-more';
const SET_COUNT = '#expedition-days-set-count';
const SET = '#expedition-days-set';
const NOTES = '#expedition-notes';
const NAME = '#expedition-name';
const DAYS_PANEL = '[data-expedition-panel="days"]';
const TABLET_SCREEN = { width: 820, height: 1180 };
/** The first word of the line the database read prints (e2e/django.js). */
const RECORD_TAG = 'EXPEDITION_RECORD';

/**
 * What the database holds for the expedition a dashboard path names.
 * @param {string} dashboard - the dashboard's path
 * @returns {{name: string, days: number, notes: string, kinds: string[]}}
 */
function onTheRecord(dashboard) {
    const id = Number(dashboard.match(/(\d+)\/$/)[1]);
    return readDjangoJson(`
import json
from expeditions.models import Expedition

expedition = Expedition.objects.get(pk=${id})
print("${RECORD_TAG} " + json.dumps({
    "name": expedition.name,
    "days": expedition.days_in_wilderness,
    "notes": expedition.notes,
    "kinds": list(expedition.events.values_list("kind", flat=True)),
}))
`, RECORD_TAG);
}

test.describe('The adventure dashboard: days, notes and the name', () => {
    /** The names each test's expeditions go by, deleted when the test is over. */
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

    test('a Game Master counts the days, and the count is the record\'s', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Day Count'));

        // A new expedition has been out no days, and there is none to take
        // back: the button is switched off, and looks it.
        await expect(daysCount(page)).toHaveText('0');
        await expect(page.locator(FEWER)).toBeDisabled();
        await expect(page.locator(FEWER)).toHaveCSS('cursor', 'not-allowed');
        expect(Number(await page.locator(FEWER).evaluate((button) => getComputedStyle(button).opacity)))
            .toBeLessThan(0.6);
        await expect(page.locator(MORE)).toHaveCSS('opacity', '1');
        await expect(page.locator(LOG_ENTRY)).toHaveCount(1);

        // A day more, by the keyboard: the button keeps the focus, so the
        // next day is one more press.
        await page.locator(MORE).focus();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(MORE)).toBeFocused();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(daysCount(page)).toHaveText('2');
        await expect(page.locator(FEWER)).toBeEnabled();
        // Each change is a line in the log, newest first, and is said aloud.
        await expect(page.locator(LOG_ENTRY)).toHaveCount(3);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'days');
        const said = (await page.locator(`${LOG_ENTRY} .expedition-log-line`).first().textContent()).trim();
        expect(said).toContain('2');
        await expect(page.locator('#expedition-status')).toHaveText(said);

        // Back to none: the button that did it is switched off, and the
        // focus is on the next one that can be pressed, not lost.
        await page.locator(FEWER).focus();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(page.locator(FEWER)).toBeFocused();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(daysCount(page)).toHaveText('0');
        await expect(page.locator(FEWER)).toBeDisabled();
        await expect(page.locator(MORE)).toBeFocused();

        // Set outright.
        await page.fill(SET_COUNT, '14');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(SET));
        await expect(daysCount(page)).toHaveText('14');
        await expect(page.locator(SET_COUNT)).toHaveValue('14');

        // The same after a reload, and in the database.
        await page.reload();
        await expect(daysCount(page)).toHaveText('14');
        await expect(page.locator(SET_COUNT)).toHaveValue('14');
        await expect(page.locator(LOG_ENTRY)).toHaveCount(6);
        const record = onTheRecord(dashboard);
        expect(record.days).toBe(14);
        expect(record.kinds).toEqual(['started', 'days', 'days', 'days', 'days', 'days']);
    });

    test('a count the server refuses is said on the days panel and stays until put away', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Day Refusal'));
        await page.fill(SET_COUNT, '3');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(SET));
        await expect(daysCount(page)).toHaveText('3');

        // Set to what it already is: no fault and no change. The page says
        // so plainly, shows no refusal and writes no line.
        const lines = await page.locator(LOG_ENTRY).count();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(SET));
        const refusal = page.locator(`${DAYS_PANEL} [data-expedition-error]`);
        await expect(refusal).toBeHidden();
        await expect(page.locator('#expedition-status')).toContainText('3');
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines);
        await expect(daysCount(page)).toHaveText('3');

        // A count past the most the server holds (the box's own limit taken
        // off, as a stale or scripted page would send it): refused in words.
        await page.locator(SET_COUNT).evaluate((box) => box.removeAttribute('max'));
        await page.fill(SET_COUNT, '10000');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(SET), { expectStatus: 400 });
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        // On its own panel, not on the party's.
        await expect(page.locator('[data-expedition-panel="party"] [data-expedition-error]:visible')).toHaveCount(0);
        await expect(daysCount(page)).toHaveText('3');
        await page.waitForTimeout(1500);
        await expect(refusal).toBeVisible();
        await refusal.locator('[data-expedition-error-dismiss]').click();
        await expect(refusal).toBeHidden();

        // A typed figure that was never sent is not there after a reload.
        await page.fill(SET_COUNT, '77');
        await page.reload();
        await expect(page.locator(SET_COUNT)).toHaveValue('3');
        expect(onTheRecord(dashboard).days).toBe(3);
    });

    test('notes save when the box is left, and are not drawn over by a change elsewhere', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Notes'));
        const notes = 'The ford is out.\nGo round by the mill <b>before dusk</b> & keep the mule.';

        await saveBox(page, NOTES, notes);
        await expect(page.locator('[data-field="notes"]')).toHaveClass(/saved/);
        expect(onTheRecord(dashboard).notes).toBe(notes);
        // Notes are the Game Master's scratch: no line in the log.
        await expect(page.locator(LOG_ENTRY)).toHaveCount(1);

        // Typing more, then pressing a day's button without leaving the box
        // first: the press leaves it, both are saved, and what was typed is
        // still in the box when the panels are drawn again.
        const more = `${notes}\nDay two: wolves at dusk.`;
        await page.locator(NOTES).fill(more);
        const saved = page.waitForResponse((response) => (
            response.request().method() === 'POST' && EXPEDITION_POSTS.field.test(new URL(response.url()).pathname)
        ));
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        expect((await saved).ok()).toBe(true);
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(NOTES)).toHaveValue(more);

        await page.reload();
        await expect(page.locator(NOTES)).toHaveValue(more);
        await expect(daysCount(page)).toHaveText('1');
        // As text, never as markup.
        await expect(page.locator('.expedition-notes b')).toHaveCount(0);
        const record = onTheRecord(dashboard);
        expect(record.notes).toBe(more);
        expect(record.days).toBe(1);

        // Emptied again.
        await saveBox(page, NOTES, '');
        await page.reload();
        await expect(page.locator(NOTES)).toHaveValue('');
        expect(onTheRecord(dashboard).notes).toBe('');
    });

    test('a rename shows wherever the name does, is written in the log, and an empty name is refused', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const first = named('E2E Before Rename');
        const second = named('E2E After Rename');
        const dashboard = await startExpedition(page, first);
        await expect(page.locator(NAME)).toHaveValue(first);

        await saveBox(page, NAME, second);
        await expect(page.locator('h1')).toHaveText(second);
        await expect(page.locator('.breadcrumb [aria-current="page"]')).toHaveText(second);
        await expect(page).toHaveTitle(second);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(2);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'renamed');
        const line = (await page.locator(`${LOG_ENTRY} .expedition-log-line`).first().textContent()).trim();
        expect(line).toContain(first);
        expect(line).toContain(second);
        await expect(page.locator('#expedition-status')).toHaveText(line);

        // An empty name is refused beside the box, and the name stands.
        await saveBox(page, NAME, '   ', { expectStatus: 400 });
        await expect(page.locator('[data-field="name"]')).toHaveClass(/error/);
        await expect(page.locator('h1')).toHaveText(second);
        expect(onTheRecord(dashboard).name).toBe(second);

        // After a reload, and on the list.
        await page.reload();
        await expect(page.locator('h1')).toHaveText(second);
        await expect(page.locator(NAME)).toHaveValue(second);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(2);
        await page.goto(EXPEDITIONS_PATH);
        await expect(page.locator(`a[href="${dashboard}"]`)).toHaveText(second);
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'renamed']);
    });

    test('a rename saved by pressing End is kept, and the question still stands', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const first = named('E2E Rename Then End');
        const second = named('E2E Renamed And Ended');
        const dashboard = await startExpedition(page, first);

        // Straight from the name box to the End button: leaving the box
        // saves it, and the rename's answer draws the log in while the
        // question is open. The question must still be there to answer.
        await page.locator(NAME).fill(second);
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.click('#expedition-end'));
        await expect(page.locator('h1')).toHaveText(second);
        await expect(page.locator(CONFIRM_YES)).toBeVisible();
        await page.click(CONFIRM_YES);
        await expect(page.locator('#expedition-ended-notice')).toBeVisible();
        const record = onTheRecord(dashboard);
        expect(record.name).toBe(second);
        expect(record.kinds).toEqual(['started', 'renamed', 'ended']);
    });

    test('what is typed and not sent is not drawn over by a change elsewhere', async ({ page }) => {
        test.setTimeout(120000);
        const first = uniqueName('E2E Typing One');
        const second = uniqueName('E2E Typing Two');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, first);
        await createNamedCharacter(page, second);
        await startExpedition(page, named('E2E Typing Kept'));
        await addMember(page, first);
        await addMember(page, second);

        // A Fatigue half typed on the second member's card, and a name half
        // typed in the search.
        const typing = memberRow(page, second);
        await typing.locator('details.expedition-control').first().locator('summary').click();
        await typing.locator('input[name="fatigue"]').fill('7');
        await page.locator('#expedition-character-filter').fill('zzz not yet sent');

        // A day counted: the party panel is not drawn again at all.
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await expect(daysCount(page)).toHaveText('1');
        await expect(typing.locator('input[name="fatigue"]')).toHaveValue('7');
        await expect(page.locator('#expedition-character-filter')).toHaveValue('zzz not yet sent');

        // The first member's pools set: that card alone is drawn again.
        const { maximum } = await fatigueOf(memberRow(page, first));
        await setFatigue(page, first, maximum - 2);
        await expect(memberRow(page, first).locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${maximum - 2}/${maximum}`);
        await expect(typing.locator('input[name="fatigue"]')).toHaveValue('7');
        await expect(typing.locator('details.expedition-control').first()).toHaveAttribute('open', '');
        await expect(page.locator('#expedition-character-filter')).toHaveValue('zzz not yet sent');

        // The first member removed: the whole party panel is drawn again,
        // and the figure typed on the card that stays is still typed.
        await memberRow(page, first).locator('form[action$="/remove/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.remove, () => page.click(CONFIRM_YES));
        await expect(memberRow(page, first)).toHaveCount(0);
        await expect(memberRow(page, second).locator('input[name="fatigue"]')).toHaveValue('7');
    });

    test('a page gone stale cannot write over newer notes, and keeps what was typed', async ({ page, context }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Stale Notes'));
        await saveBox(page, NOTES, 'As both tabs opened it.');

        // A second tab on the same expedition saves first.
        const other = await context.newPage();
        await other.goto(dashboard);
        await saveBox(other, NOTES, 'Written in the other tab.');
        await other.close();

        // This tab still shows the old text. Its save is refused in words,
        // beside the box, and what was typed stays in the box.
        const typed = 'As both tabs opened it. And a long paragraph typed here.';
        await saveBox(page, NOTES, typed, { expectStatus: 400 });
        await expect(page.locator('[data-field="notes"]')).toHaveClass(/error/);
        await expect(page.locator('[data-field="notes"] [role="alert"]')).not.toBeEmpty();
        await expect(page.locator(NOTES)).toHaveValue(typed);
        expect(onTheRecord(dashboard).notes).toBe('Written in the other tab.');

        // Reloaded, the page shows the newer notes, and saves over them.
        await page.reload();
        await expect(page.locator(NOTES)).toHaveValue('Written in the other tab.');
        await saveBox(page, NOTES, 'Written in the other tab. And this.');
        expect(onTheRecord(dashboard).notes).toBe('Written in the other tab. And this.');
    });

    test('a page gone stale counts no day twice', async ({ page, context }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Stale Days'));
        await expect(daysCount(page)).toHaveText('0');

        // A second tab on the same expedition counts the day first.
        const other = await context.newPage();
        await other.goto(dashboard);
        await untilAnswered(other, EXPEDITION_POSTS.days, () => other.click(MORE));
        await expect(daysCount(other)).toHaveText('1');
        await other.close();

        // This tab still shows 0. Its day is the one already counted: the
        // press is refused in words on the days panel, and no day is added.
        const refusal = page.locator(`${DAYS_PANEL} [data-expedition-error]`);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE), { expectStatus: 400 });
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        expect(onTheRecord(dashboard).days).toBe(1);
        expect(onTheRecord(dashboard).kinds.filter((kind) => kind === 'days')).toHaveLength(1);

        // Reloaded, the page shows the count, and counts on from it.
        await page.reload();
        await expect(daysCount(page)).toHaveText('1');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await expect(daysCount(page)).toHaveText('2');
        expect(onTheRecord(dashboard).days).toBe(2);
    });

    test('an ended expedition keeps its count and its notes and offers no way to change them', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Ended Notes'));
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await saveBox(page, NOTES, 'Home by the north road.\n\nNobody lost.');
        await page.click('#expedition-end');
        await page.click(CONFIRM_YES);
        await expect(page.locator('#expedition-ended-notice')).toBeVisible();

        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator('#expedition-notes-kept')).toContainText('Home by the north road.');
        await expect(page.locator('#expedition-notes-kept')).toContainText('Nobody lost.');
        for (const gone of [FEWER, MORE, SET, SET_COUNT, NOTES, NAME]) {
            await expect(page.locator(gone), gone).toHaveCount(0);
        }
        expect(onTheRecord(dashboard).days).toBe(1);

        // The way back: reopened, it takes changes again, with everything
        // as it was left, and the log says it was reopened.
        await page.click('#expedition-reopen');
        await page.click(CONFIRM_YES);
        await expect(page.locator('#expedition-ended-notice')).toHaveCount(0);
        await expect(page.locator('#expedition-reopen')).toHaveCount(0);
        await expect(page.locator('#expedition-end')).toBeVisible();
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(NOTES)).toHaveValue('Home by the north road.\n\nNobody lost.');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await expect(daysCount(page)).toHaveText('2');
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'days', 'ended', 'reopened', 'days']);
    });

    test('on a phone and a tablet the new panels keep to the screen and a thumb can hit their controls', async ({ page }) => {
        test.setTimeout(120000);
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Phone Days'));
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await saveBox(page, NOTES, 'A long line of notes that has to wrap on a narrow screen without pushing the page sideways at all.');

        const controls = page.locator([FEWER, MORE, SET, SET_COUNT, NAME].join(', '));
        for (const screen of [PHONE_SCREEN, TABLET_SCREEN]) {
            await page.setViewportSize(screen);
            await page.reload();
            await inEitherFont(page, async (font) => {
                expect(await scrollsSideways(page), `the page scrolls sideways at ${screen.width}px${font}`).toBe(false);
                expect(await controls.count()).toBe(5);
                for (let index = 0; index < 5; index += 1) {
                    await expectTouchTarget(controls.nth(index), `control ${index} at ${screen.width}px${font}`);
                    const box = await controls.nth(index).boundingBox();
                    expect(box.x + box.width, `control ${index} ends on the screen${font}`)
                        .toBeLessThanOrEqual(screen.width);
                }
                const notes = await page.locator(NOTES).boundingBox();
                expect(notes.x + notes.width, `the notes end on the screen${font}`).toBeLessThanOrEqual(screen.width);
            });
        }

        // On the tablet the count sits beside the notes; on the phone above them.
        const beside = async () => {
            const days = await page.locator('.expedition-days').boundingBox();
            const notes = await page.locator('.expedition-notes').boundingBox();
            return days.x + days.width <= notes.x;
        };
        expect(await beside()).toBe(true);
        await page.setViewportSize(PHONE_SCREEN);
        expect(await beside()).toBe(false);

        // The smallest phone still in use.
        await page.setViewportSize(SMALL_PHONE_SCREEN);
        await inEitherFont(page, async (font) => {
            expect(await scrollsSideways(page), `the page scrolls sideways at 320px${font}`).toBe(false);
        });
    });
});
