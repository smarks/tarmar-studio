/**
 * The adventure dashboard's day count, its notes and its name box
 * (tarmar-studio #427), as a Game Master uses them at the table: count a day,
 * take one back with Undo, set the count outright, jot a note, rename the
 * expedition. There is no button for a day fewer (Spencer, 2026-12-23). A new
 * expedition starts on the plains (#490), and a day added rolls the loaded
 * canon's encounter checks for its terrain; one that meets something stands
 * the encounter.
 * Everything on the page is drawn from the records, so each change is checked
 * again after a reload, and against the database.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, createNamedCharacter, TEST_ADMIN, untilAnswered, scrollsSideways, untilAborted,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson, readDjangoJsonOnce, runDjangoShell } = require('./django');
const { pinDice } = require('./dice');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, TABLET_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITIONS_PATH, EXPEDITION_POSTS, CONFIRM_YES, END_EXPEDITION, REOPEN_EXPEDITION, startExpedition, openExpeditionMenu, endExpedition, reopenExpedition, daysCount, saveBox, addMember,
    memberRow, setFatigue, fatigueOf, deleteExpeditionsNamed, LOG_ENTRY, expeditionIdOf,
    PARTY_PANEL, DAYS_PANEL, daysThatMeetNothing, expectOutcome,
    BY_HAND, foldOf, openByHand, untilPainted,
} = require('./expedition');

const MORE = '#expedition-days-more';
const STEPS = `${DAYS_PANEL} input[name="step"]`;
const DAY_CHECK = '#expedition-days-check';
const UNDO = '#expedition-undo';
const SET_COUNT = '#expedition-days-set-count';
const SET = '#expedition-days-set';
const NOTES = '#expedition-notes';
const NAME = '#expedition-name';
const ROLL = '#expedition-encounter-roll';
const TERRAIN = '#expedition-terrain';
const ENCOUNTER = '.expedition-encounter';
const PERSON = '.expedition-figure.expedition-person';
const DAYS_TERRAIN = '#expedition-days-terrain';
/** Beside each control, the line that says why it is switched off (#490). */
const MORE_WHY = '#expedition-days-more-why';
const SET_WHY = '#expedition-days-set-why';
/** Under the terrain's list: that what it shows is not set yet (#578). */
const TERRAIN_HELD = '#expedition-days-terrain-held';
const DAYS_ADDRESS = '**/days/';
/** The first word of the line the database read prints (e2e/django.js). */
const RECORD_TAG = 'EXPEDITION_RECORD';
/** The same for the dice of a day that meets something. */
const MEETS_TAG = 'DAY_MEETS';
const ROAD_TAG = 'ROAD_DAY';

/**
 * Dice for a day whose check by day meets something, found from the loaded
 * canon's own page of checks, with what the days panel says of the terrain's
 * checks and the line the check writes; and, read off the page's own table,
 * what the die shows, its name, and the first and last of each run of faces
 * that mean an encounter or mean none, all of which that line must say
 * (#549). The check is the first roll the request makes, so it is the first
 * draw of the pinned seed.
 * @returns {{terrain: string, seed: number, note: string, line: string,
 *     rolled: number, faces: string[], die: string, percentile: boolean,
 *     percentile_words: string}}
 */
function aDayThatMeets() {
    return readDjangoJson(`
import json
import random
from encounters.generation import TERRAINS
from expeditions import days as day_count
from expeditions.encounter_checks import load_checks
from expeditions.models import Expedition
from expeditions.wording import words
from ruins.tables import face_runs

def found():
    checks = load_checks() or {}
    for terrain in TERRAINS:
        here = checks.get(terrain)
        # A die that can come out either way, so its line has both to say.
        if here is None or not (here.by_day.encounter_faces and here.by_day.no_encounter_faces):
            continue
        for seed in range(1, 500):
            face = random.Random(seed).randint(1, here.by_day.table.die_sides)
            if here.by_day.meets(face):
                return {
                    "terrain": terrain,
                    "seed": seed,
                    "note": day_count.check_note(Expedition(terrain=terrain)),
                    "line": day_count.check_line(here.by_day, 1, face),
                    "rolled": face,
                    "faces": [
                        str(end)
                        for faces in (here.by_day.encounter_faces, here.by_day.no_encounter_faces)
                        for run in face_runs(faces)
                        for end in run
                    ],
                    "die": here.by_day.table.die,
                    "percentile": here.by_day.table.die_sides == 100,
                    "percentile_words": words().dice.percentile,
                }
    raise SystemExit("the loaded canon checks no terrain by day")

print("${MEETS_TAG} " + json.dumps(found()))
`, MEETS_TAG);
}

/**
 * Dice for a day on a road whose check by day meets a band of people the
 * loaded canon's groups page has, found as the server will draw them: the
 * check, then the encounter's tables, from the one pinned source. With the
 * terrain's line on the log and what the days panel says of its checks.
 * @returns {{terrain: string, seed: number, note: string, entry: string, logged: string}}
 */
function aRoadDayThatMeetsPeople() {
    return readDjangoJson(`
import json
from common.rolling import Roller, pinned_dice
from encounters.generation import ROADS, generate_encounter
from expeditions import days as day_count
from expeditions.encounter_checks import BY_DAY, load_checks
from expeditions.groups import load_groups
from expeditions.models import Expedition
from expeditions.wording import words

def found():
    checks = load_checks() or {}
    bands = load_groups()
    for road in ROADS:
        here = checks.get(road)
        if here is None or not here.by_day.encounter_faces:
            continue
        for seed in range(1, 2000):
            with pinned_dice(seed):
                face = Roller().roll(
                    here.by_day.dice, purpose=day_count.CHECK_PURPOSES[BY_DAY]
                ).total
                met = generate_encounter(road, roller=Roller())
            if here.by_day.meets(face) and met.entry.name in bands:
                return {
                    "terrain": road,
                    "seed": seed,
                    "note": day_count.check_note(Expedition(terrain=road)),
                    "entry": met.entry.name,
                    "logged": words().log.terrain_set.format(terrain=road),
                }
    raise SystemExit("the loaded canon checks no road that meets a band")

print("${ROAD_TAG} " + json.dumps(found()))
`, ROAD_TAG);
}

/**
 * What the database holds for the expedition a dashboard path names.
 * @param {string} dashboard - the dashboard's path
 * @returns {{name: string, days: number, notes: string, kinds: string[]}}
 */
function onTheRecord(dashboard) {
    const id = expeditionIdOf(dashboard);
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

/** The first word of the line panelWords's read prints. */
const PANEL_WORDS_TAG = 'DAYS_PANEL_WORDS';

/**
 * What the days panel says beside a control it has switched off (#490), read
 * from the server: the words are configuration. Those that name a count or a
 * terrain come with their placeholder, for fill() to fill. Also the most days
 * set at once past the count while each is checked, and the page's own line
 * for a control off when the page cannot tell why (dashboard
 * off_without_reason).
 * @returns {{no_terrain: string, more_at_most: string, set_same: string,
 *     terrain_held: string, too_many: string,
 *     most_added: number, off_without_reason: string}}
 */
function panelWords() {
    return readDjangoJsonOnce(`
import json
from expeditions.days import MAX_DAYS_CHECKED_AT_ONCE
from expeditions.models import MAX_DAYS_IN_WILDERNESS
from expeditions.wording import words

said = words().days_panel
print("${PANEL_WORDS_TAG} " + json.dumps({
    "no_terrain": words().day_encounters.no_terrain,
    "too_many": words().day_encounters.too_many.format(maximum=MAX_DAYS_CHECKED_AT_ONCE),
    "most_added": MAX_DAYS_CHECKED_AT_ONCE,
    "more_at_most": said.more_at_most.format(maximum=MAX_DAYS_IN_WILDERNESS),
    "set_same": said.set_same,
    "terrain_held": said.terrain_held,
    "off_without_reason": words().dashboard.off_without_reason,
}))
`, PANEL_WORDS_TAG);
}

/**
 * A sentence of panelWords with its one placeholder filled.
 * @param {string} sentence
 * @param {string} name - the placeholder, as "days"
 * @param {string|number} value
 * @returns {string}
 */
function fill(sentence, name, value) {
    return sentence.replace(`{${name}}`, String(value));
}

/**
 * Pin dice on the days address under which every day `page` adds meets
 * nothing (expedition.js daysThatMeetNothing): a new expedition is out on the
 * plains, whose checks would otherwise stand an encounter by chance.
 * @param {import('@playwright/test').Page} page
 * @param {{terrain?: string, days?: number}} [options] - the terrain the days
 *     are added in, and the most one press adds
 */
async function pinQuietDays(page, options) {
    await pinDice(page, DAYS_ADDRESS, daysThatMeetNothing(options).seed);
}

/**
 * Write the expedition a dashboard path names straight to its record, as no
 * control does: how a spec reaches a count the page could only reach by
 * adding more days at once than may each be checked, or an expedition with
 * no terrain, which only a row written before #490 (or by the release before
 * it, during a deploy) has.
 * @param {string} dashboard - the dashboard's path
 * @param {{days?: number, terrain?: string}} fields - what to write
 */
function writeStraightToTheRecord(dashboard, fields) {
    const columns = {};
    if (fields.days !== undefined) columns.days_in_wilderness = fields.days;
    if (fields.terrain !== undefined) columns.terrain = fields.terrain;
    runDjangoShell(`
import json
from expeditions.models import Expedition

Expedition.objects.filter(pk=${expeditionIdOf(dashboard)}).update(**json.loads(${JSON.stringify(JSON.stringify(columns))}))
`);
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
        const quiet = daysThatMeetNothing();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Day Count'));

        // A new expedition has been out no days, on the plains, and the panel
        // says how a day added there is checked. The one step there is, is a
        // day more: a day added by mistake is taken back by Undo.
        await expect(daysCount(page)).toHaveText('0');
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(quiet.terrain);
        await expect(page.locator(DAY_CHECK)).toHaveText(quiet.note);
        await expect(page.locator(STEPS)).toHaveCount(1);
        await expect(page.locator(MORE)).toBeEnabled();
        await expect(page.locator(MORE)).toHaveCSS('opacity', '1');
        await expect(page.locator(LOG_ENTRY)).toHaveCount(1);

        // A day more, by the keyboard, under dice whose checks meet nothing:
        // the button keeps the focus, so the next day is one more press.
        await pinDice(page, DAYS_ADDRESS, quiet.seed);
        await page.locator(MORE).focus();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(MORE)).toBeFocused();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(daysCount(page)).toHaveText('2');
        // Each change is a line in the log, newest first, and is said aloud;
        // under the first day's, the day's two checks, each meeting nothing.
        await expect(page.locator(LOG_ENTRY)).toHaveCount(3);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'days');
        await expect(page.locator(`${LOG_ENTRY}[data-event-kind="days"]`).last()
            .locator('.expedition-log-under > li')).toHaveText(quiet.lines);
        const said = (await page.locator(`${LOG_ENTRY} .expedition-log-line`).first().textContent()).trim();
        expect(said).toContain('2');
        await expect(page.locator('#expedition-status')).toHaveText(said);

        // The day added by mistake: Undo takes it back, one press.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click(UNDO));
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');

        // At the most the count holds (the set box's own limit), a day more
        // is gone, a line in its place and nothing under it moved, and the
        // focus goes on to the next control, not lost. The count is put one short of it in the
        // database: set there from the page, it would add more days at once
        // than may each be checked.
        const mostDays = Number(await page.locator(SET_COUNT).getAttribute('max'));
        writeStraightToTheRecord(dashboard, { days: mostDays - 1 });
        await page.reload();
        const steps = page.locator('.expedition-days-steps');
        const { height } = await steps.boundingBox();
        await page.locator(MORE).focus();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(daysCount(page)).toHaveText(String(mostDays));
        await expect(page.locator(MORE)).toHaveCount(0);
        expect((await steps.boundingBox()).height).toBeCloseTo(height, 0);
        await expect(page.locator(MORE_WHY)).toHaveText(panelWords().more_at_most);
        const setFold = foldOf(page, BY_HAND.daysCount);
        await expect(setFold.locator('summary')).toBeFocused();

        // Set outright, the fold opened from the keyboard where it stands.
        await page.keyboard.press('Enter');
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
        expect(record.kinds).toEqual(['started', 'days', 'days', 'undone', 'days', 'days']);
    });

    test('a day that meets an encounter stands it, and Undo takes it back with the day', async ({ page }) => {
        const meets = aDayThatMeets();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Day Meets'));

        // An encounter rolled for a terrain sets the terrain the days are
        // checked in, and the panel says how.
        await page.selectOption(TERRAIN, meets.terrain);
        await untilAnswered(page, EXPEDITION_POSTS.encounterRoll, () => page.click(ROLL));
        await expect(page.locator(DAY_CHECK)).toHaveText(meets.note);
        const standing = await page.locator(ENCOUNTER).count();
        expect(standing).toBeGreaterThan(0);

        // A day more, with dice whose check by day meets something: the
        // check's line is the first under the day's, and the encounter it
        // met stands on the page without a reload.
        await pinDice(page, DAYS_ADDRESS, meets.seed);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await expect(daysCount(page)).toHaveText('1');
        const day = page.locator(`${LOG_ENTRY}[data-event-kind="days"]`).first();
        const check = day.locator('.expedition-log-under > li').first();
        await expect(check).toHaveText(meets.line);
        // What came up, and which faces mean each outcome (#549), with a
        // hundred-sided die called percentile dice; and that it met
        // something, in the colour for what is bad for the party (#551).
        await expectOutcome(check, 'bad');
        const numbers = (await check.textContent()).replace(meets.die, '').match(/\d+/g);
        for (const face of [String(meets.rolled), ...meets.faces]) expect(numbers).toContain(face);
        await expect(check).toContainText(meets.percentile ? meets.percentile_words : meets.die);
        if (meets.percentile) await expect(check).not.toContainText(meets.die);
        await expect.poll(() => page.locator(ENCOUNTER).count()).toBeGreaterThan(standing);
        const afterTheDay = await page.locator(ENCOUNTER).count();
        const record = onTheRecord(dashboard);
        expect(record.days).toBe(1);
        expect(record.kinds.filter((kind) => kind === 'encounter_rolled').length)
            .toBe(1 + afterTheDay - standing);

        // Undo asks first, since the day stood an encounter, and takes back
        // the day and everything it stood.
        await page.click(UNDO);
        await expect(page.locator('.notice-confirm')).toBeVisible();
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(daysCount(page)).toHaveText('0');
        await expect(page.locator(ENCOUNTER)).toHaveCount(standing);
        await page.reload();
        await expect(page.locator(ENCOUNTER)).toHaveCount(standing);
        expect(onTheRecord(dashboard).days).toBe(0);
    });

    test('a road set on the days panel is where a day is checked, and a day that meets people stands them', async ({ page }) => {
        const road = aRoadDayThatMeetsPeople();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Road Day'));

        // The terrain is chosen on the days panel itself: logged, and the
        // panel says how the days are now checked.
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, road.terrain));
        await expect(page.locator(DAY_CHECK)).toHaveText(road.note);
        await expect(page.locator(`${LOG_ENTRY}[data-event-kind="terrain_set"]`)).toContainText(road.logged);
        await expect(page.locator(TERRAIN)).toHaveValue(road.terrain);
        expect(onTheRecord(dashboard).kinds).toContain('terrain_set');

        // A day on the road whose check by day meets a band: its people
        // stand on the page without a reload, each a character.
        await pinDice(page, DAYS_ADDRESS, road.seed);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(ENCOUNTER).filter({ hasText: road.entry }).first()).toBeVisible();
        await expect.poll(() => page.locator(PERSON).count()).toBeGreaterThan(0);

        // Undo takes back the day and its people, then the terrain.
        await page.click(UNDO);
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(daysCount(page)).toHaveText('0');
        await expect(page.locator(PERSON)).toHaveCount(0);
        // Undone, the terrain is the plains the expedition started on.
        const { note: onThePlains } = daysThatMeetNothing();
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click(UNDO));
        await expect(page.locator(DAY_CHECK)).toHaveText(onThePlains);
        await page.reload();
        await expect(page.locator(DAY_CHECK)).toHaveText(onThePlains);
    });

    test('a day more from a tab gone stale adds no second day, and says so with the count as it is', async ({ page, context }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Stale Day'));
        const other = await context.newPage();
        await other.goto(dashboard);
        await expect(daysCount(other)).toHaveText('0');
        // Days whose checks meet nothing, so no figure stands by chance.
        await pinQuietDays(page);
        await pinQuietDays(other);

        // A day added in the first tab; the second still shows none.
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await expect(daysCount(page)).toHaveText('1');
        await expect(daysCount(other)).toHaveText('0');

        // Its press is refused: no day is added, and the panel is drawn
        // again with the count as it is, the refusal said on it.
        await untilAnswered(other, EXPEDITION_POSTS.days, () => other.click(MORE), { expectStatus: 409 });
        await expect(daysCount(other)).toHaveText('1');
        const refusal = other.locator(`${DAYS_PANEL} [data-expedition-error]`);
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        expect(onTheRecord(dashboard).days).toBe(1);

        // Pressed again from the count it now shows, it counts.
        await untilAnswered(other, EXPEDITION_POSTS.days, () => other.click(MORE));
        await expect(daysCount(other)).toHaveText('2');
        expect(onTheRecord(dashboard).days).toBe(2);
        await other.close();
    });

    test('a day more from a tab whose terrain is stale checks no day in a terrain it never showed', async ({ page, context }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Stale Terrain'));
        const other = await context.newPage();
        await other.goto(dashboard);

        // Another terrain set in the first tab; the second still shows the
        // plains it started on.
        const started = await other.locator(DAYS_TERRAIN).inputValue();
        const terrain = await page.locator(`${DAYS_TERRAIN} option:not([value="${started}"])`).first().getAttribute('value');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, terrain));
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(terrain);
        await expect(other.locator(DAYS_TERRAIN)).toHaveValue(started);
        await pinQuietDays(other, { terrain });

        // Its day more is refused: no day added or checked, and the panel
        // drawn again shows the terrain as it is, the refusal said on it.
        await untilAnswered(other, EXPEDITION_POSTS.days, () => other.click(MORE), { expectStatus: 409 });
        await expect(daysCount(other)).toHaveText('0');
        await expect(other.locator(DAYS_TERRAIN)).toHaveValue(terrain);
        const refusal = other.locator(`${DAYS_PANEL} [data-expedition-error]`);
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        expect(onTheRecord(dashboard).days).toBe(0);

        // Pressed again from the terrain it now shows, it counts.
        await untilAnswered(other, EXPEDITION_POSTS.days, () => other.click(MORE));
        await expect(daysCount(other)).toHaveText('1');
        expect(onTheRecord(dashboard).days).toBe(1);
        await other.close();
    });

    test('a count the server refuses is said on the days panel and stays until put away', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Day Refusal'));
        await pinQuietDays(page, { days: 3 });
        await openByHand(page, BY_HAND.daysCount);
        await page.fill(SET_COUNT, '3');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(SET));
        await expect(daysCount(page)).toHaveText('3');

        // Set to what it already is would be no change, so Set is off and
        // says why beside it (#490); the server answers such a press with no
        // change all the same, for a page gone stale (expeditions unit tests).
        await expect(page.locator(SET)).toBeHidden();
        await expect(page.locator(SET_WHY)).toHaveText(fill(panelWords().set_same, 'days', 3));
        const refusal = page.locator(`${DAYS_PANEL} [data-expedition-error]`);
        await expect(refusal).toBeHidden();

        // More above the count than may each be checked at once: Set is
        // off, saying so.
        const { most_added: mostAdded } = panelWords();
        await page.fill(SET_COUNT, String(3 + mostAdded + 1));
        await expect(page.locator(SET)).toBeHidden();
        await expect(page.locator(SET_WHY)).toHaveText(panelWords().too_many);
        // A count past the most the server holds, sent anyway (the box's own
        // limit taken off, the form sent past its switched-off button, as a
        // stale or scripted page would send it): with no limit the page
        // cannot tell, so Set stays off with the page's own line, and the
        // server refuses it in words.
        await page.locator(SET_COUNT).evaluate((box) => box.removeAttribute('max'));
        await page.fill(SET_COUNT, '10000');
        await expect(page.locator(SET)).toBeHidden();
        await expect(page.locator(SET_WHY)).toHaveText(panelWords().off_without_reason);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => (
            page.locator(SET_COUNT).evaluate((box) => box.form.requestSubmit())
        ), { expectStatus: 400 });
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        // On its own panel, not on the party's.
        await expect(page.locator(`${PARTY_PANEL} [data-expedition-error]:visible`)).toHaveCount(0);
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

    test('no control on the days panel is there unless using it would do something, what is wanting is said, and nothing moves as one comes and goes', async ({ page }) => {
        const said = panelWords();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Days Switched'));

        // The box holds the count: Set is away, and that is said under it.
        // Another count brings it; the count again takes it away.
        await openByHand(page, BY_HAND.daysCount);
        await expect(page.locator(SET)).toBeHidden();
        await expect(page.locator(SET_WHY)).toHaveText(fill(said.set_same, 'days', 0));
        await expect(page.locator(SET_COUNT)).toHaveAccessibleDescription(fill(said.set_same, 'days', 0));
        // Enter in the box sends nothing while there is nothing to set; read
        // at the end, once a count sent the same way has been answered.
        const sent = [];
        page.on('request', (request) => {
            if (request.method() === 'POST' && request.url().includes(EXPEDITION_POSTS.days)) sent.push(request.postDataJSON().days);
        });
        await page.locator(SET_COUNT).press('Enter');
        const box = await page.locator(SET_COUNT).boundingBox();
        await page.fill(SET_COUNT, '2');
        await expect(page.locator(SET)).toBeVisible();
        await expect(page.locator(SET)).toBeEnabled();
        await expect(page.locator(SET_WHY)).toBeHidden();
        // The box typed in has not moved, and the button came to its own room.
        expect(await page.locator(SET_COUNT).boundingBox()).toEqual(box);
        // The plains' days are checked, so no more may be set at once past
        // the count than may each be checked: one more than that is off, and
        // says why.
        await page.fill(SET_COUNT, String(said.most_added + 1));
        await expect(page.locator(SET)).toBeHidden();
        await expect(page.locator(SET_WHY)).toHaveText(said.too_many);
        await page.fill(SET_COUNT, String(said.most_added));
        await expect(page.locator(SET)).toBeEnabled();
        await page.fill(SET_COUNT, '0');
        await expect(page.locator(SET)).toBeHidden();
        await expect(page.locator(SET_WHY)).toBeVisible();

        // An outlined secondary button that may be pressed looks it: whole,
        // with the pointer, words that read on its own fill, and a ring that
        // stands out from the panel behind it (3:1, as for any part of a
        // control). Pointed at, it is still all of those.
        const looks = (selector) => page.locator(selector).evaluate((button) => {
            const style = getComputedStyle(button);
            const channels = (value) => value.match(/[\d.]+/g).slice(0, 3).map(Number);
            const luminance = (rgb) => {
                const [red, green, blue] = rgb.map((channel) => {
                    const fraction = channel / 255;
                    return fraction <= 0.03928 ? fraction / 12.92 : ((fraction + 0.055) / 1.055) ** 2.4;
                });
                return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
            };
            const contrast = (one, other) => {
                const [lighter, darker] = [luminance(channels(one)), luminance(channels(other))]
                    .sort((first, second) => second - first);
                return (lighter + 0.05) / (darker + 0.05);
            };
            // The first fill behind the button that is not see-through.
            let behind = button.parentElement;
            while (behind && /rgba\([^)]*,\s*0\)|transparent/.test(getComputedStyle(behind).backgroundColor)) {
                behind = behind.parentElement;
            }
            const ground = behind ? getComputedStyle(behind).backgroundColor : 'rgb(255, 255, 255)';
            return {
                opacity: Number(style.opacity),
                cursor: style.cursor,
                fill: style.backgroundColor,
                words: contrast(style.color, style.backgroundColor),
                ring: style.boxShadow === 'none' ? 0 : contrast(style.boxShadow, ground),
            };
        });
        await page.fill(SET_COUNT, '2');
        await expect(page.locator(SET)).toBeEnabled();
        const live = await looks(SET);
        expect(live.opacity).toBe(1);
        expect(live.cursor).toBe('pointer');
        expect(live.words).toBeGreaterThanOrEqual(4.5);
        expect(live.ring).toBeGreaterThanOrEqual(3);
        await page.hover(SET);
        const pointedAt = await looks(SET);
        expect(pointedAt.fill).not.toBe(live.fill);
        expect(pointedAt.opacity).toBe(1);
        expect(pointedAt.words).toBeGreaterThanOrEqual(4.5);
        expect(pointedAt.ring).toBeGreaterThanOrEqual(3);

        expect(onTheRecord(dashboard).kinds).toEqual(['started']);
        await pinQuietDays(page, { days: 2 });
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.locator(SET_COUNT).press('Enter'));
        await expect(daysCount(page)).toHaveText('2');
        expect(sent).toEqual(['2']);
    });

    /** The terrains the list offers but the one it shows, in its order. */
    async function otherTerrains(page) {
        return page.locator(DAYS_TERRAIN).evaluate((list) => (
            Array.from(list.options, (option) => option.value).filter((value) => value !== list.value)
        ));
    }

    /**
     * Hold each terrain post until it is let go.
     * @returns {Promise<() => Promise<void>>} lets the oldest held go on
     */
    async function holdTerrains(page) {
        const held = [];
        const waiting = [];
        await page.route(DAYS_ADDRESS, async (route) => {
            if (!('terrain' in route.request().postDataJSON())) return route.fallback();
            const next = waiting.shift();
            if (next) next(route);
            else held.push(route);
            return undefined;
        });
        return async () => {
            const route = held.shift() || await new Promise((resolve) => { waiting.push(resolve); });
            await route.continue();
        };
    }

    test('choosing a terrain sets it with no button, and Undo takes it back', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Terrain Chosen'));
        const started = await page.locator(DAYS_TERRAIN).inputValue();
        const [another] = await otherTerrains(page);
        await expect(page.locator('[data-expedition-days-terrain] button:visible')).toHaveCount(0);

        await untilPainted(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, another));
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(another);
        await expect(page.locator(TERRAIN_HELD)).toBeEmpty();
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'terrain_set']);

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(UNDO));
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(started);
    });

    test('going through the shut list by the keyboard sets one terrain, once the list is left or Enter pressed', async ({ page }) => {
        const said = panelWords();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Terrain By Keyboard'));
        const [first, second] = await otherTerrains(page);
        const list = page.locator(DAYS_TERRAIN);
        /** The value the shut list changes to at a letter typed: every
         *  platform's browser does that, where an arrow key opens it on a Mac. */
        const typeTo = async (terrain) => {
            const name = await list.locator(`option[value="${terrain}"]`).textContent();
            await page.keyboard.press(name.trim().slice(0, 1).toLowerCase());
            await expect(list).toHaveValue(terrain);
        };

        await list.focus();
        await typeTo(first);
        await expect(page.locator(TERRAIN_HELD)).toHaveText(said.terrain_held);
        expect(onTheRecord(dashboard).kinds).toEqual(['started']);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Enter'));
        await expect(list).toHaveValue(first);
        await expect(list).toBeFocused();
        await expect(page.locator(TERRAIN_HELD)).toBeEmpty();
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'terrain_set']);

        await typeTo(second);
        await expect(page.locator(TERRAIN_HELD)).toHaveText(said.terrain_held);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.keyboard.press('Tab'));
        await expect(list).toHaveValue(second);
        await expect(page.locator(TERRAIN_HELD)).toBeEmpty();
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'terrain_set', 'terrain_set']);
    });

    test('two terrains chosen quickly end on the last, and a day more pressed straight after is checked in it', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Terrain Quickly'));
        const [first, second] = await otherTerrains(page);
        await pinQuietDays(page, { terrain: second });
        const letOneGo = await holdTerrains(page);

        await page.selectOption(DAYS_TERRAIN, first);
        await page.selectOption(DAYS_TERRAIN, second);
        const counted = page.waitForResponse((response) => (
            new URL(response.url()).pathname.endsWith(EXPEDITION_POSTS.days)
            && response.request().method() === 'POST' && 'step' in response.request().postDataJSON()
        ));
        await page.click(MORE);
        await letOneGo();
        await letOneGo();
        expect((await counted).request().postDataJSON().seen_terrain).toBe(second);
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(second);
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'terrain_set', 'terrain_set', 'days']);
    });

    test('Undo pressed with a terrain on its way undoes nothing, and offers the terrain for the next press', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Terrain Then Undo'));
        await pinQuietDays(page);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        const offered = await page.locator('#expedition-undo-would').textContent();
        const started = await page.locator(DAYS_TERRAIN).inputValue();
        const [another] = await otherTerrains(page);
        const letOneGo = await holdTerrains(page);
        const undone = [];
        page.on('request', (request) => {
            if (EXPEDITION_POSTS.undo.test(new URL(request.url()).pathname)) undone.push(request);
        });

        await page.selectOption(DAYS_TERRAIN, another);
        await page.click(UNDO);
        const set = page.waitForResponse((response) => response.url().endsWith(EXPEDITION_POSTS.days));
        await letOneGo();
        await set;
        await expect(page.locator('#expedition-undo-would')).not.toHaveText(offered);
        await expect(page.locator('[data-expedition-error]:visible')).toHaveCount(0);
        await expect(page.locator(UNDO)).toBeFocused();
        await expect(daysCount(page)).toHaveText('1');
        expect(undone).toHaveLength(0);

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(UNDO));
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(started);
        expect(onTheRecord(dashboard).days).toBe(1);
    });

    test('a terrain refused, or one that never reaches the site, leaves the list on the terrain that stands and says why', async ({ page, context }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Terrain Refused'));
        const started = await page.locator(DAYS_TERRAIN).inputValue();
        const [first, second] = await otherTerrains(page);
        await page.setViewportSize(PHONE_SCREEN);
        const refusal = page.locator(`${DAYS_PANEL} [data-expedition-error]`);

        // It never reaches the site.
        await page.route(DAYS_ADDRESS, (route) => route.abort());
        await untilAborted(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, first));
        await expect(refusal).toBeVisible();
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(started);
        await page.unroute(DAYS_ADDRESS);
        expect(onTheRecord(dashboard).kinds).toEqual(['started']);

        // Another tab set one since: refused, and the list shows that one.
        const other = await context.newPage();
        await other.goto(dashboard);
        await untilPainted(other, EXPEDITION_POSTS.days, () => other.selectOption(DAYS_TERRAIN, first));
        await other.close();
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, second), { expectStatus: 409 });
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(first);
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        await expect(refusal).toBeVisible();
        expect(await scrollsSideways(page), 'the page scrolls sideways').toBe(false);
        await expectTouchTarget(page.locator(DAYS_TERRAIN), 'the terrain list');
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'terrain_set']);

        // Chosen again from there, it is set.
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, second));
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(second);
        await expect(refusal).toBeHidden();
    });

    test('with no terrain no day can be added, and the panel says why beside the button until one is set', async ({ page }) => {
        const said = panelWords();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E No Terrain'));
        // An expedition with no terrain, as one written before #490 has, five
        // days out.
        writeStraightToTheRecord(dashboard, { days: 5, terrain: '' });
        await page.reload();

        // "+1 day" is not there, and a line says why in its place; the line under the count
        // that would say the same is left out.
        await expect(page.locator(MORE)).toHaveCount(0);
        await expect(page.locator(MORE_WHY)).toHaveText(said.no_terrain);
        await expect(page.locator(DAY_CHECK)).toHaveCount(0);
        // So is a count set higher; a count set lower may still be set.
        await openByHand(page, BY_HAND.daysCount);
        await page.fill(SET_COUNT, '6');
        await expect(page.locator(SET)).toBeHidden();
        await expect(page.locator(SET_WHY)).toHaveText(said.no_terrain);
        await page.fill(SET_COUNT, '4');
        await expect(page.locator(SET)).toBeEnabled();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(SET));
        await expect(daysCount(page)).toHaveText('4');

        // The list shows no terrain until one is chosen, which sets it.
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue('');
        const terrain = await page.locator(`${DAYS_TERRAIN} option:not([value=""])`).first().getAttribute('value');
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.selectOption(DAYS_TERRAIN, terrain));

        // A terrain set, a day may be added again.
        await expect(page.locator(MORE)).toBeEnabled();
        await expect(page.locator(MORE_WHY)).toHaveCount(0);
        await expect(page.locator(DAY_CHECK)).toBeVisible();
        await pinQuietDays(page, { terrain });
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await expect(daysCount(page)).toHaveText('5');
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'days', 'terrain_set', 'days']);
    });

    test('notes save when the box is left, and are not drawn over by a change elsewhere', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Notes'));
        await pinQuietDays(page);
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

        await openExpeditionMenu(page);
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
        await openExpeditionMenu(page);
        await page.locator(NAME).fill(second);
        await untilAnswered(page, EXPEDITION_POSTS.field, () => page.click(END_EXPEDITION));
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
        await pinQuietDays(page);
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

    test('an ended expedition keeps its count and its notes and offers no way to change them', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Ended Notes'));
        await pinQuietDays(page);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await saveBox(page, NOTES, 'Home by the north road.\n\nNobody lost.');
        await endExpedition(page);

        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator('#expedition-notes-kept')).toContainText('Home by the north road.');
        await expect(page.locator('#expedition-notes-kept')).toContainText('Nobody lost.');
        for (const gone of [MORE, SET, SET_COUNT, NOTES, NAME, DAY_CHECK]) {
            await expect(page.locator(gone), gone).toHaveCount(0);
        }
        expect(onTheRecord(dashboard).days).toBe(1);

        // The way back: reopened, it takes changes again, with everything
        // as it was left, and the log says it was reopened.
        await reopenExpedition(page);
        await expect(page.locator(REOPEN_EXPEDITION)).toHaveCount(0);
        await expect(page.locator(END_EXPEDITION)).toBeVisible();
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
        await pinQuietDays(page);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        await saveBox(page, NOTES, 'A long line of notes that has to wrap on a narrow screen without pushing the page sideways at all.');

        const controls = page.locator([MORE, SET, SET_COUNT, NAME].join(', '));
        for (const screen of [PHONE_SCREEN, TABLET_SCREEN]) {
            await page.setViewportSize(screen);
            await page.reload();
            await openByHand(page, BY_HAND.daysCount);
            // The name's box is in the top bar's menu: open, it is measured too.
            await openExpeditionMenu(page);
            await inEitherFont(page, async (font) => {
                expect(await scrollsSideways(page), `the page scrolls sideways at ${screen.width}px${font}`).toBe(false);
                expect(await controls.count()).toBe(4);
                for (let index = 0; index < 4; index += 1) {
                    await expectTouchTarget(controls.nth(index), `control ${index} at ${screen.width}px${font}`);
                    const box = await controls.nth(index).boundingBox();
                    expect(box.x + box.width, `control ${index} ends on the screen${font}`)
                        .toBeLessThanOrEqual(screen.width);
                }
                const notes = await page.locator(NOTES).boundingBox();
                expect(notes.x + notes.width, `the notes end on the screen${font}`).toBeLessThanOrEqual(screen.width);
            });
        }

        // On the tablet the count sits beside what to generate an encounter
        // for (#490); on the phone above it.
        const beside = async () => {
            const days = await page.locator('.expedition-days').boundingBox();
            const encounters = await page.locator('.expedition-encounters').boundingBox();
            return days.x + days.width <= encounters.x;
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
