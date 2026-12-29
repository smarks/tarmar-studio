/**
 * The adventure dashboard's party panel (tarmar-studio #427), as a Game
 * Master uses it at the table: start an expedition, add the party, read each
 * member's health, open a whole sheet, set a member's pools, roll a dying
 * member's save, record a death and undo it with a revive, and take a member
 * off the roster. Everything on the page is drawn from the records, so each
 * change is checked again after a reload, and against the party's own page.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, logout, createNamedCharacter, TEST_ADMIN, TEST_USER,
    untilAnswered, scrollsSideways, searchPicker,
} = require('./fixtures');
const { uniqueName, uniqueStamp } = require('./unique-name');
const { runDjangoShell } = require('./django');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, TABLET_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITIONS_PATH, EXPEDITION_POSTS, CONFIRM_YES, NEW_EXPEDITION, END_EXPEDITION, startExpedition, openExpeditionMenu, shutExpeditionMenu, endExpedition, memberRow, addMember,
    setFatigue, fatigueOf, choosePartyNamed, inTheDatabase, deleteExpeditionsNamed, LOG_ENTRY,
    SAVE_ROW, GRAVE, untilPainted, NEAR_THE_TOP, standAt,
    EDIT_PANEL, EDIT_PANEL_CLOSE, OPENS_EDITOR, openEditorOf,
} = require('./expedition');
const { readDjangoJson } = require('./django');

const SEARCH = '#expedition-character-filter';

/**
 * Scroll the Add list to its end and wait for the next page to come in.
 * @param {import('@playwright/test').Locator} list
 * @param {import('@playwright/test').Locator} rows
 */
async function scrollForMore(list, rows) {
    const before = await rows.count();
    await list.evaluate((element) => { element.scrollTop = element.scrollHeight; });
    await expect.poll(() => rows.count()).toBeGreaterThan(before);
}

/** Names for the Add list to be measured with: a short one, and two that take
 *  three lines there, by their length and by their wide letters. */
const SHORT_NAME = 'Mira Quickhand';
const LONG_NAMES = ['Brother Aldwin of the Broken Hills', 'E2E Listed wwwwwwwwwwwww 12'];

/**
 * How many of the Add list's rows are in view at once when everybody in it is
 * called `name`. A row is as tall as its name makes it, and a name made for a
 * run is wide on one run and narrow on the next (#556), so the list is
 * measured with a name that never changes: written over the rows' own and
 * taken back in one step, which nothing else on the page sees.
 * @param {import('@playwright/test').Locator} list
 * @param {string} name
 * @returns {Promise<number>}
 */
async function rowsInView(list, name) {
    return list.evaluate((element, everybody) => {
        const drawn = Array.from(element.querySelectorAll('li strong'));
        const own = drawn.map((label) => label.textContent);
        drawn.forEach((label) => { label.textContent = everybody; });
        const rows = Array.from(element.querySelectorAll('li'));
        const tallest = Math.max(...rows.map((row) => row.getBoundingClientRect().height));
        const inView = element.clientHeight / tallest;
        drawn.forEach((label, index) => { label.textContent = own[index]; });
        return inView;
    }, name);
}

/**
 * Every row the Add list has drawn, whoever made it, comes in the order the
 * database's own clock gives: newest first, the pk breaking a tie. Other
 * workers make and delete characters meanwhile, so the check is over the rows
 * drawn, not over which they are: a row drawn twice (one made between pages)
 * counts once, and one deleted since is left out. A row the paging skipped
 * leaves the order as it was. And when more are made between the two pages
 * than a page holds, the second brings some of them: a row brought after the
 * first page and made since that page was asked for is left out (#556).
 * @param {import('@playwright/test').Locator} rows
 * @param {number} firstPage - how many rows were drawn before the list grew
 * @param {number} askedAt - when the page was asked for, in seconds, by the
 *   server's clock
 */
async function drawnNewestFirst(rows, firstPage, askedAt) {
    const shownIds = await rows.locator('input[name="character_id"]').evaluateAll(
        (inputs) => [...new Set(inputs.map((input) => Number(input.value)))],
    );
    const order = readDjangoJson(`
import json
from characters.models import Character
shown = ${JSON.stringify(shownIds)}
made = dict(Character.objects.filter(pk__in=shown).values_list("pk", "created_at"))
def age(pk):
    return (made[pk], pk)
first_page = set(shown[:${firstPage}])
listed = [
    pk for pk in shown
    if pk in made and (pk in first_page or made[pk].timestamp() < ${askedAt})
]
print("ORDER " + json.dumps({
    "shown": listed,
    "newest_first": sorted(listed, key=age, reverse=True),
}))
`, 'ORDER');
    expect(order.shown.length).toBeGreaterThan(1);
    expect(order.shown).toEqual(order.newest_first);
}

test.describe('The adventure dashboard: the party panel', () => {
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

    test('those who may be added are listed before anything is typed, the list scrolls for more, and typing narrows it', async ({ page }) => {
        test.setTimeout(150000);
        // A dozen characters of this run's own, made at once on the server.
        const stamp = uniqueName('E2E Listed');
        const names = Array.from({ length: 12 }, (_, index) => `${stamp} ${String(index + 1).padStart(2, '0')}`);
        runDjangoShell(`
from django.contrib.auth import get_user_model
from common.test_helpers import create_character

owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
for name in ${JSON.stringify(names)}:
    create_character(owner, name=name)
`);
        await loginAs(page, TEST_ADMIN);
        const askedAt = readDjangoJson(`
import json, time
print("ASKED " + json.dumps(time.time()))
`, 'ASKED');
        await startExpedition(page, named('E2E Listed Expedition'));
        const list = page.locator('#expedition-addable-list');
        const rows = list.locator('.party-addable-row');
        const status = page.locator('#expedition-character-picker [data-picker-status]');
        const search = page.locator(SEARCH);

        // Nothing typed: the addable characters are listed, the first page
        // of them. Other workers make and delete characters as the same
        // admin while this runs, so which rows these are is not this test's
        // to know: that they come newest first is checked against the
        // database once the list has grown (drawnNewestFirst), and that its
        // own twelve are all offered, newest first, once it is narrowed to
        // them, a list nobody else can shrink.
        await expect(search).toHaveValue('');
        await expect(rows.first()).toBeVisible();
        const shownAtFirst = await rows.count();
        expect(shownAtFirst).toBeGreaterThanOrEqual(5);
        expect(shownAtFirst).toBeLessThan(12);
        const box = await list.evaluate((element) => ({
            height: element.clientHeight,
            all: element.scrollHeight,
        }));
        expect(box.all).toBeGreaterThan(box.height);
        // How many there are is a status, said as it changes.
        await expect(status).toHaveAttribute('role', 'status');
        expect(Number((await status.textContent()).match(/\d+/)[0])).toBeGreaterThanOrEqual(12);

        // Scrolled to its end, the list brings the next page in after it:
        // the rows already there stay where they were.
        const firstShown = await rows.first().locator('input[name="character_id"]').inputValue();
        await scrollForMore(list, rows);
        await expect(rows.first().locator('input[name="character_id"]')).toHaveValue(firstShown);
        await drawnNewestFirst(rows, shownAtFirst, askedAt);

        // Typing narrows that same list, in place: to this test's twelve,
        // every one offered, newest first.
        await searchPicker(page, SEARCH, stamp);
        await expect(list).toBeVisible();
        expect(Number((await status.textContent()).match(/\d+(?!.*\d)/)[0])).toBe(12);
        while (await rows.count() < names.length) await scrollForMore(list, rows);
        await expect(rows.locator('strong')).toHaveText([...names].reverse());
        // A handful of them are in view, however long their names. Measured
        // on this test's own rows: one another spec left in a battle says so,
        // and is taller for it.
        await inEitherFont(page, async (font) => {
            expect(await rowsInView(list, SHORT_NAME), `rows in view with short names${font}`).toBeLessThanOrEqual(7);
            for (const name of [SHORT_NAME, ...LONG_NAMES]) {
                expect(await rowsInView(list, name), `rows in view, each called ${name}${font}`).toBeGreaterThanOrEqual(3);
            }
        });
        await expect(rows.locator('strong')).toHaveText([...names].reverse());
        await searchPicker(page, SEARCH, names[2]);
        await expect(rows).toHaveCount(1);
        await expect(rows.first()).toContainText(names[2]);
        // Nobody of that name: the status says so, and no row is offered.
        await searchPicker(page, SEARCH, `${stamp} nobody`);
        await expect(page.locator('.party-addable-row')).toHaveCount(0);
        await expect(status).not.toBeEmpty();

        // The keyboard: down from the box into the list, down again, Enter.
        await searchPicker(page, SEARCH, stamp);
        await search.focus();
        await page.keyboard.press('ArrowDown');
        await expect(rows.nth(0).locator('button')).toBeFocused();
        await page.keyboard.press('ArrowDown');
        await expect(rows.nth(1).locator('button')).toBeFocused();
        await expect(rows.nth(1)).toContainText(names[10]);
        // The button says who it adds to somebody who cannot see the row.
        await expect(rows.nth(1).locator('button')).toHaveAttribute('aria-label', new RegExp(names[10]));
        await page.keyboard.press('ArrowUp');
        await page.keyboard.press('ArrowUp');
        await expect(search).toBeFocused();
        await page.keyboard.press('ArrowDown');
        await page.keyboard.press('ArrowDown');
        await untilAnswered(page, EXPEDITION_POSTS.add, () => page.keyboard.press('Enter'));
        await expect(memberRow(page, names[10])).toBeVisible();

        // A member is not offered again, by the list or by a search.
        await expect(page.locator('.party-addable-row', { hasText: names[10] })).toHaveCount(0);
        await searchPicker(page, SEARCH, names[10]);
        await expect(page.locator('.party-addable-row')).toHaveCount(0);
    });

    test('a Game Master runs the party from one page', async ({ page }) => {
        test.setTimeout(120000);
        // One stamp for the two, so one search finds both and nobody else's.
        const stamp = uniqueStamp();
        const first = `E2E Pathfinder ${stamp}`;
        const second = `E2E Rearguard ${stamp}`;
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, first);
        await createNamedCharacter(page, second);

        // The site menu's Admin part leads to the list, and the list to the form.
        await page.goto('/tarmar/');
        await page.click('#menuToggle');
        await page.click(`nav a[href="${EXPEDITIONS_PATH}"]`);
        await page.waitForURL(`**${EXPEDITIONS_PATH}`);
        await page.click(`a[href="${EXPEDITIONS_PATH}create/"]`);
        await page.waitForURL(`**${EXPEDITIONS_PATH}create/`);
        // The form warns that players will read the name.
        await expect(page.locator('#expedition-name-note')).toBeVisible();

        const expeditionName = named('E2E Expedition');
        const dashboard = await startExpedition(page, expeditionName);
        // A new party of the same name, with nobody in it yet.
        await expect(page.locator('#expedition-party-line a')).toHaveText(expeditionName);
        await expect(page.locator('#expedition-no-members')).toBeVisible();
        await expect(page.locator(LOG_ENTRY)).toHaveCount(1);

        // Adding is a list and a search both: those who may be added are
        // listed before anything is typed, and a search says how many it
        // found where a screen reader hears it.
        const search = page.locator(SEARCH);
        await expect(search).toBeVisible();
        await expect(page.locator(`label[for="expedition-character-filter"]`)).not.toBeEmpty();
        await expect(page.locator('.party-addable-row').first()).toBeVisible();
        await addMember(page, first);
        // Added, they are off the list and the box is ready for the next name.
        await expect(page.locator('.party-addable-row', { hasText: first })).toHaveCount(0);
        await expect(search).toBeFocused();
        await expect(search).toHaveValue('');
        // The list narrowed to this test's own two: a character another spec
        // left in a battle has a link to it before their Add button (#556).
        await searchPicker(page, SEARCH, stamp);
        await expect(page.locator('#expedition-character-picker [data-picker-status]')).toHaveAttribute('role', 'status');
        // An added character is no longer found; the other still is.
        await expect(page.locator('.party-addable-row')).toHaveCount(1);
        await expect(page.locator('.party-addable-row')).toContainText(second);
        // By keyboard: from the box, Tab reaches the first result's Add button.
        await search.focus();
        await page.keyboard.press('Tab');
        await expect(page.locator('.party-addable-row button').first()).toBeFocused();
        await addMember(page, second);
        await expect(page.locator('.expedition-member')).toHaveCount(2);

        // Health at a glance: both pools, current over maximum, and unhurt.
        const row = memberRow(page, first);
        const unhurt = await fatigueOf(row);
        expect(unhurt.current).toBe(unhurt.maximum);
        await expect(row.locator('.expedition-pool-body .expedition-pool-figure')).toHaveText(/^\d+\/\d+$/);
        await expect(row.locator('.expedition-member-state')).not.toBeEmpty();

        // Set Fatigue: the card, the log, the live status, a reload and the
        // party agree; the control stays open with the focus still on it.
        const wounded = unhurt.maximum - 7;
        await setFatigue(page, first, wounded);
        expect(await fatigueOf(row)).toEqual({ current: wounded, maximum: unhurt.maximum });
        await expect(row.locator('details.expedition-control').first()).toHaveAttribute('open', '');
        await expect(row.locator('form[action$="/pools/"] button[type="submit"]')).toBeFocused();
        await expect(page.locator(LOG_ENTRY)).toHaveCount(4);
        const newest = page.locator(LOG_ENTRY).first();
        await expect(newest).toContainText(first);
        await expect(newest).toHaveAttribute('value', '4');
        await expect(page.locator('#expedition-status')).toHaveText(
            await newest.locator('.expedition-log-line').textContent()
        );
        await page.reload();
        expect(await fatigueOf(memberRow(page, first))).toEqual({ current: wounded, maximum: unhurt.maximum });

        // A death, and the revive that alone undoes it. Dead, the member has
        // no pools control: the record would refuse it.
        const fallen = memberRow(page, second);
        await fallen.locator('details.expedition-control').nth(1).locator('summary').click();
        await fallen.locator('input[name="cause"]').fill('a fall in the dark');
        await untilAnswered(page, EXPEDITION_POSTS.markDead, () => (
            fallen.locator('form[action$="/mark-dead/"] button[type="submit"]').click()
        ));
        await expect(fallen).toHaveClass(/expedition-member-dead/);
        await expect(fallen.locator('.expedition-member-state')).toContainText('a fall in the dark');
        await expect(fallen.locator('form[action$="/pools/"]')).toHaveCount(0);
        await expect(fallen.locator('.expedition-member-name')).toBeFocused();
        await fallen.locator('form[action$="/revive/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.revive, () => page.click(CONFIRM_YES));
        await expect(memberRow(page, second)).not.toHaveClass(/expedition-member-dead/);

        // Removing a member is a real party change: the party's page agrees.
        // The focus goes to the card that is left.
        await memberRow(page, first).locator('form[action$="/remove/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.remove, () => page.click(CONFIRM_YES));
        await expect(memberRow(page, first)).toHaveCount(0);
        await expect(memberRow(page, second).locator('.expedition-member-name')).toBeFocused();
        await page.click('#expedition-party-line a');
        await page.waitForURL(/\/tarmar\/parties\/\d+\//);
        await expect(page.locator('.party-member', { hasText: second })).toBeVisible();
        await expect(page.locator('.party-member', { hasText: first })).toHaveCount(0);

        // Ended, the expedition is a record: the sheet still opens, nothing changes.
        await page.goto(dashboard);
        await endExpedition(page);
        await expect(page.locator('.expedition-member-controls')).toHaveCount(0);
        await expect(memberRow(page, second).locator('.expedition-member-name')).toBeVisible();
    });

    test('a refusal is written on the card that was refused, and a dying member\'s save is rolled', async ({ page }) => {
        test.setTimeout(120000);
        const names = ['E2E First', 'E2E Second', 'E2E Dying'].map(uniqueName);
        await loginAs(page, TEST_ADMIN);
        for (const name of names) await createNamedCharacter(page, name);
        await startExpedition(page, named('E2E Refused Expedition'));
        for (const name of names) await addMember(page, name);
        const dying = memberRow(page, names[2]);
        const whole = await fatigueOf(dying);

        // On a phone, where the cards stack: the last card's refusal must be
        // on that card, in view, not at the top of a panel scrolled away.
        await page.setViewportSize(PHONE_SCREEN);
        await dying.locator('details.expedition-control').first().locator('summary').click();
        // Both boxes emptied: nothing to set, which only the server can say.
        await dying.locator('input[name="fatigue"]').fill('');
        await dying.locator('input[name="body"]').fill('');
        // Pressed near the top of the screen: the refusal, higher on the card,
        // is out of sight until the page shows it.
        const set = dying.locator('form[action$="/pools/"] button[type="submit"]');
        await standAt(page, set, NEAR_THE_TOP);
        await untilAnswered(page, EXPEDITION_POSTS.pools, () => (
            set.click()
        ), { expectStatus: 400 });
        const refusal = dying.locator('[data-expedition-error]');
        await expect(refusal).toBeVisible();
        await expect(refusal).toBeInViewport();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        // Nobody else's card, and not the panel's top, says anything.
        await expect(page.locator('[data-expedition-error]:visible')).toHaveCount(1);
        expect(await fatigueOf(dying)).toEqual(whole);
        // It stays until it is put away.
        await page.waitForTimeout(1500);
        await expect(refusal).toBeVisible();
        await refusal.locator('[data-expedition-error-dismiss]').click();
        await expect(refusal).toBeHidden();
        await page.setViewportSize({ width: 1280, height: 900 });

        // Far enough down, the injury table has the member making survival
        // saves; the save is the server's one roll, and the log keeps it.
        const owed = page.locator(SAVE_ROW);
        await expect(owed).toHaveCount(0);
        await setFatigue(page, names[2], -whole.maximum);
        await expect(owed).toHaveCount(1);
        await expect(owed.locator('[data-roll-verdict]')).toContainText(names[2]);
        const toDie = await owed.getAttribute(GRAVE) !== null;
        const before = await page.locator(LOG_ENTRY).count();
        await untilPainted(page, EXPEDITION_POSTS.fighterSave, () => owed.locator('[data-roll-accept]').click());
        await expect(page.locator(LOG_ENTRY)).toHaveCount(before + 1);
        const saveLine = page.locator(LOG_ENTRY).first();
        await expect(saveLine).toHaveAttribute('data-event-kind', 'survival_save');
        await expect(saveLine).toContainText(names[2]);
        await expect(owed).toHaveCount(0);
        // Whichever way the dice fell, the card says what the roll said
        // before it was accepted.
        await expect(dying.locator('form[action$="/revive/"]')).toHaveCount(toDie ? 1 : 0);
        expect(await dying.evaluate((card) => card.classList.contains('expedition-member-dead'))).toBe(toDie);
    });

    test('an expedition takes an existing party, and one press makes a character for it that Undo takes back after asking', async ({ page }) => {
        test.setTimeout(120000);
        const veteran = uniqueName('E2E Veteran');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, veteran);
        // A party that stands already, with a member.
        const partyName = uniqueName('E2E Standing Party');
        await page.goto('/tarmar/parties/create/');
        await page.fill('#id_name', partyName);
        await page.click('.party-form button[type="submit"]');
        await page.waitForURL(/\/tarmar\/parties\/\d+\//);
        await searchPicker(page, '#party-character-filter', veteran);
        await page.locator('.party-addable-row', { hasText: veteran }).locator('button').click();
        await expect(page.locator('.party-member', { hasText: veteran })).toBeVisible();

        const outing = named('E2E Second Outing');
        const dashboard = await startExpedition(page, outing, { party: partyName });
        await expect(page.locator('#expedition-party-line a')).toHaveText(partyName);
        await expect(memberRow(page, veteran)).toBeVisible();
        await expect(page.locator('.expedition-member')).toHaveCount(1);

        // One press, and no trip to the creator: the page stays where it is
        // and a second member's card is drawn, with the line in the log.
        await untilAnswered(page, EXPEDITION_POSTS.createCharacter, () => page.click('#expedition-create-character'));
        await expect(page).toHaveURL(new RegExp(`${dashboard}$`));
        await expect(page.locator('.expedition-member')).toHaveCount(2);
        const made = readDjangoJson(`
import json
from characters.models import Character
from expeditions.models import ExpeditionEvent
event = ExpeditionEvent.objects.filter(expedition__name=${JSON.stringify(outing)}, kind="character_created").get()
character = Character.objects.get(pk=event.payload["character_id"])
print("MADE " + json.dumps({"id": character.pk, "name": character.name, "owner": character.user.username, "line": event.message}))
`, 'MADE');
        expect(made.owner).toBe(TEST_ADMIN.username);
        await expect(memberRow(page, made.name)).toBeVisible();
        const newest = page.locator(LOG_ENTRY).first();
        await expect(newest).toHaveAttribute('data-event-kind', 'character_created');
        await expect(newest).toContainText(made.line);
        // On the record: after a reload it is a member like any other.
        await page.reload();
        await expect(memberRow(page, made.name)).toBeVisible();
        await expect(memberRow(page, veteran)).toBeVisible();

        // Undo asks first, naming the line, and sends nothing until answered.
        await page.click('#expedition-undo');
        const question = page.locator('.notice-confirm');
        await expect(question).toBeVisible();
        await expect(question).toContainText(made.line);
        await expect(page.locator('.expedition-member')).toHaveCount(2);
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(memberRow(page, made.name)).toHaveCount(0);
        await expect(memberRow(page, veteran)).toBeVisible();
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');
        // Nobody had taken it up, so the character is retired with it.
        const retired = readDjangoJson(`
import json
from characters.models import Character
print("RETIRED " + json.dumps(Character.objects.get(pk=${made.id}).is_deleted))
`, 'RETIRED');
        expect(retired).toBe(true);
    });

    test('an expedition is deleted and restored, and outlives its party', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('E2E Survivor');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        const expeditionName = named('E2E Lasting Expedition');
        const dashboard = await startExpedition(page, expeditionName);
        await addMember(page, member);

        // Deleted, it leaves the list and waits under it to be restored.
        await openExpeditionMenu(page);
        await page.click('#expedition-delete');
        await page.click(CONFIRM_YES);
        await page.waitForURL(`**${EXPEDITIONS_PATH}`);
        await expect(page.locator('.expedition-table', { hasText: expeditionName })).toHaveCount(0);
        const deleted = page.locator('#expedition-deleted-list li', { hasText: expeditionName });
        await expect(deleted).toBeVisible();
        expect((await page.goto(dashboard)).status()).toBe(404);
        await page.goto(EXPEDITIONS_PATH);
        await deleted.locator('button').click();
        await page.click(CONFIRM_YES);
        await page.waitForURL(`**${dashboard}`);
        await expect(memberRow(page, member)).toBeVisible();

        // Its party disbanded: the page stands, says so, and offers the way
        // back; restored, the members are there again.
        inTheDatabase(`
from parties.models import Party
Party.objects.filter(name=${JSON.stringify(expeditionName)}).update(is_deleted=True)
`);
        await page.reload();
        await expect(page.locator('#expedition-party-disbanded')).toBeVisible();
        await expect(page.locator('.expedition-member')).toHaveCount(0);
        await expect(page.locator(SEARCH)).toHaveCount(0);
        await page.click('#expedition-party-disbanded button');
        await page.waitForURL(/\/tarmar\/parties\/\d+\//);
        await page.goto(dashboard);
        await expect(page.locator('#expedition-party-disbanded')).toHaveCount(0);
        await expect(memberRow(page, member)).toBeVisible();

        // Its party gone for good: the log is kept, and another party is chosen.
        const otherParty = uniqueName('E2E Other Party');
        await page.goto('/tarmar/parties/create/');
        await page.fill('#id_name', otherParty);
        await page.click('.party-form button[type="submit"]');
        await page.waitForURL(/\/tarmar\/parties\/\d+\//);
        inTheDatabase(`
from parties.models import Party
Party.objects.filter(name=${JSON.stringify(expeditionName)}).delete()
`);
        await page.goto(dashboard);
        await expect(page.locator('#expedition-no-party')).toBeVisible();
        await expect(page.locator(LOG_ENTRY)).toHaveCount(2);
        // On a tablet a thumb can hit what chooses the party: the search, the
        // list and the button (#526).
        const desk = page.viewportSize();
        await page.setViewportSize(TABLET_SCREEN);
        const choosing = page.locator('.expedition-choose-party :is(input:not([type="hidden"]), select, button):visible');
        const count = await choosing.count();
        expect(count).toBeGreaterThanOrEqual(3);
        for (let index = 0; index < count; index += 1) {
            await expectTouchTarget(choosing.nth(index), `control ${index} of the party chooser`);
        }
        await page.setViewportSize(desk);
        await choosePartyNamed(page, otherParty);
        // Asked first, by the party's name; a no changes nothing.
        await page.click('.expedition-choose-party button[type="submit"]');
        await expect(page.locator('.notice-confirm')).toContainText(otherParty);
        await page.click('.notice-confirm .confirm-actions button.secondary');
        await expect(page.locator('.expedition-choose-party')).toBeVisible();
        await page.click('.expedition-choose-party button[type="submit"]');
        await page.click(CONFIRM_YES);
        await page.waitForURL(`**${dashboard}`);
        await expect(page.locator('#expedition-party-line a')).toHaveText(otherParty);
        await expect(page.locator('#expedition-no-party')).toHaveCount(0);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(3);
    });

    test('a member removed comes back by Undo as they were, and one added is taken out again', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('E2E Undone Member');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        const dashboard = await startExpedition(page, named('E2E Roster Undone'));
        await addMember(page, member);
        await setFatigue(page, member, 5);
        const row = memberRow(page, member);
        const wounded = await fatigueOf(row);

        await row.locator('form[action$="/remove/"] button').click();
        await untilPainted(page, EXPEDITION_POSTS.remove, () => page.click(CONFIRM_YES));
        await expect(row).toHaveCount(0);
        await expect(page.locator('#expedition-undo-would')).toContainText(member);

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(row).toBeVisible();
        expect(await fatigueOf(row)).toEqual(wounded);
        // In the party itself, as its own page has it.
        await page.click('#expedition-party-line a');
        await page.waitForURL(/\/tarmar\/parties\/\d+\//);
        await expect(page.locator('.party-member', { hasText: member })).toBeVisible();

        // Then the wound, then the member added.
        await page.goto(dashboard);
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(row).toBeVisible();
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(row).toHaveCount(0);
        await page.reload();
        await expect(page.locator('#expedition-no-members')).toBeVisible();
    });

    test('a party chosen is let go by Undo, and another can be chosen where the page stands', async ({ page }) => {
        test.setTimeout(120000);
        const expeditionName = named('E2E Party Undone');
        const other = uniqueName('E2E Party Chosen');
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, expeditionName);
        inTheDatabase(`
from django.contrib.auth import get_user_model
from parties.models import Party
Party.objects.filter(name=${JSON.stringify(expeditionName)}).delete()
Party.objects.create(name=${JSON.stringify(other)}, owner=get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)}))
`);
        const partyLine = page.locator('#expedition-party-line a');
        const notice = page.locator('#expedition-no-party');
        const choose = async () => {
            await choosePartyNamed(page, other);
            await page.click('.expedition-choose-party button[type="submit"]');
            await page.click(CONFIRM_YES);
            await expect(partyLine).toHaveText(other);
            await expect(notice).toHaveCount(0);
        };
        await page.goto(dashboard);
        await choose();

        // No reload: the notice, its search and the bar are drawn by the answer.
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(notice).toBeVisible();
        await expect(partyLine).toHaveCount(0);
        await expect(page.locator(SEARCH)).toHaveCount(0);
        await choose();
    });

    test('on a phone the page keeps to the screen and a thumb can hit its controls', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('E2E Phone Member');
        const spare = uniqueName('E2E Phone Spare');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        await createNamedCharacter(page, spare);
        await startExpedition(page, named('E2E Phone Expedition'));
        await addMember(page, member);
        await page.setViewportSize(PHONE_SCREEN);
        await page.reload();
        const row = memberRow(page, member);
        await row.locator('details.expedition-control').first().locator('summary').click();
        // A search with a result, so its Add button is among what is measured.
        await searchPicker(page, SEARCH, spare);
        // The top bar's menu open, so Delete in it is too. Opened
        // last: on a phone it is drawn over the first of the party's cards.
        await openExpeditionMenu(page);

        const controls = page.locator([
            '.expedition-member button:visible',
            '.expedition-member summary:visible',
            '.expedition-member input[type="number"]:visible',
            `${SEARCH}`,
            '.party-addable-row button',
            '#expedition-create-character',
            NEW_EXPEDITION,
            END_EXPEDITION,
            '#expedition-delete',
        ].join(', '));
        await inEitherFont(page, async (font) => {
            expect(await scrollsSideways(page), `the page scrolls sideways${font}`).toBe(false);
            const count = await controls.count();
            expect(count).toBeGreaterThan(8);
            for (let index = 0; index < count; index += 1) {
                const box = await controls.nth(index).boundingBox();
                await expectTouchTarget(controls.nth(index), `control ${index}${font}`);
                expect(box.x + box.width, `control ${index} ends on the screen${font}`)
                    .toBeLessThanOrEqual(PHONE_SCREEN.width);
            }
        });

        // The smallest phone still in use: the cards narrow with it.
        await page.setViewportSize(SMALL_PHONE_SCREEN);
        await inEitherFont(page, async (font) => {
            expect(await scrollsSideways(page), `the page scrolls sideways at 320px${font}`).toBe(false);
        });
        await page.setViewportSize(PHONE_SCREEN);

        // The edit panel takes the whole screen, and its close button is in
        // reach. The menu is shut first: open, it is drawn over the member's
        // card.
        await shutExpeditionMenu(page);
        await openEditorOf(page, row);
        const drawn = await page.locator(EDIT_PANEL).boundingBox();
        expect(Math.round(drawn.width)).toBe(PHONE_SCREEN.width);
        await expect(page.locator(EDIT_PANEL_CLOSE)).toBeFocused();
        await page.click(EDIT_PANEL_CLOSE);
        await expect(page.locator(EDIT_PANEL)).toBeHidden();
        await expect(row.locator(OPENS_EDITOR)).toBeFocused();
    });

    test('a player has no dashboard: no menu entry and no page', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Closed Expedition'));
        await logout(page);

        await loginAs(page, TEST_USER);
        await page.goto('/tarmar/');
        await page.click('#menuToggle');
        await expect(page.locator(`nav a[href="${EXPEDITIONS_PATH}"]`)).toHaveCount(0);
        for (const path of [EXPEDITIONS_PATH, `${EXPEDITIONS_PATH}create/`, dashboard]) {
            const response = await page.goto(path);
            expect(response.status(), path).toBe(403);
        }
    });
});
