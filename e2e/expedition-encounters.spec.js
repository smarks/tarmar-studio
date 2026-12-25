/**
 * The adventure dashboard's Encounters panel beside the days panel
 * (tarmar-studio #490), as a Game Master uses it at the table: generate an
 * encounter for a terrain, starting at the expedition's own, and edit what
 * it stood on the figure cards beside it; and add a beast or a person by
 * hand, each Add switched off, saying why beside it, until its form names
 * something to add (Spencer's rule, #493).
 *
 * The dice are pinned (e2e/dice.js) and every expectation is read from the
 * server: what the generator says of the pinned dice, what the bestiary
 * holds, and what the dashboard says (config/expeditions.toml). No table
 * row, beast or sentence is written in this file.
 */

const { test, expect, loginAs, TEST_ADMIN, untilAnswered } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson, readDjangoJsonOnce } = require('./django');
const { pinDice } = require('./dice');
const {
    EXPEDITION_POSTS, startExpedition, figureCards, deleteExpeditionsNamed, expeditionIdOf,
    MONSTERS_PANEL,
} = require('./expedition');

const GENERATE = '#expedition-encounter-roll';
const GENERATE_FOR = '#expedition-terrain';
const DAYS_TERRAIN = '#expedition-days-terrain';
/** A figure card's disclosures, by their own hooks. */
const RENAME_CONTROL = 'details[data-expedition-details^="figure-rename-"]';
const POOLS_CONTROL = 'details[data-expedition-details^="figure-pools-"]';
const ENCOUNTER = '.expedition-encounter';
const ROLL_ADDRESS = '**/encounters/roll/';
const BY_NAME = '#expedition-beast-by-name';
const AT_RANDOM = '#expedition-beast-at-random';
const PEOPLE = '#expedition-people-by-hand';
/** Each Add, and the line beside it that says why it is off. */
const BEAST_ADD = '#expedition-beast-add';
const BEAST_WHY = '#expedition-beast-add-why';
const RANDOM_ADD = '#expedition-random-add';
const RANDOM_WHY = '#expedition-random-add-why';
const PERSON_ADD = '#expedition-person-add';
const PERSON_WHY = '#expedition-person-add-why';

/** The first word of the line what() prints. */
const WHAT_TAG = 'ENCOUNTERS_PANEL_WHAT';

/**
 * What the specs need from the server, read once for the worker: the
 * panel's words and the refusals each Add says beside it, the terrains, a
 * catalog beast, dice that generate a pack of a beast for a terrain the
 * expedition does not start on, a kind and a difficulty the pick finds no
 * beast for, and someone the site cannot build, with its refusal.
 * @returns {{words: object, terrains: string[], starting: string,
 *     beast: string, pack: {terrain: string, seed: number, entry: string,
 *     count: number, beast: string}, gap: {kind: string, difficulty: string},
 *     nobody: {written: string, refusal: string}}}
 */
function what() {
    return readDjangoJsonOnce(`
import json
from bestiary.generation import DIFFICULTY_BANDS, catalog_queryset, pick_base
from bestiary.models import CATEGORY_CHOICES, Beast
from encounters.generation import TERRAINS, generate_encounter
from expeditions.encounters import MAX_ADDED_AT_ONCE, person_asked_for
from expeditions.services import ExpeditionRefusal
from expeditions.models import STARTING_TERRAIN
from expeditions.wording import words

refusals = words().refusals
panel = words().encounters_panel

def a_pack(terrain):
    for seed in range(1, 400):
        rolled = generate_encounter(terrain, seed=seed)
        if rolled.entry.beast_slug and (rolled.count or 0) >= 2:
            beast = catalog_queryset().get(slug=rolled.entry.beast_slug)
            return {"terrain": terrain, "seed": seed, "entry": rolled.entry.name, "count": rolled.count, "beast": beast.name}
    raise SystemExit("no pack for " + terrain)

def no_beast(kind, difficulty):
    try:
        pick_base(category=kind, difficulty=difficulty)
    except Beast.DoesNotExist:
        return True
    return False

def refusal_for(person):
    try:
        person_asked_for(person)
    except ExpeditionRefusal as refusal:
        return str(refusal)
    raise SystemExit("the site builds " + person)

# A kind and a difficulty the bestiary has no beast for, asked of the pick
# itself: elementals at easy where that is one.
gaps = [
    (kind, difficulty)
    for kind, _label in CATEGORY_CHOICES
    for difficulty in DIFFICULTY_BANDS
    if no_beast(kind, difficulty)
]
gap = ("elementals", "easy") if ("elementals", "easy") in gaps else gaps[0]
nobody = "Xyzzy Plugh"
terrain = next(each for each in TERRAINS if each != STARTING_TERRAIN)
print("${WHAT_TAG} " + json.dumps({
    "words": {
        "generate_label": panel.generate_label,
        "roll_button": panel.roll_button,
        "beast_name_required": refusals.beast_name_required,
        "unknown_beast": refusals.unknown_beast,
        "count_out_of_range": refusals.count_out_of_range.format(maximum=MAX_ADDED_AT_ONCE),
        "person_required": refusals.person_required,
        "no_beast_matches": refusals.no_beast_matches,
        "person_checking": panel.person_checking,
        "request_failed": words().dashboard.request_failed,
    },
    "gap": {"kind": gap[0], "difficulty": gap[1]},
    "nobody": {"written": nobody, "refusal": refusal_for(nobody)},
    "max_added": MAX_ADDED_AT_ONCE,
    "terrains": list(TERRAINS),
    "starting": STARTING_TERRAIN,
    "beast": catalog_queryset().order_by("name").first().name,
    "pack": a_pack(terrain),
}))
`, WHAT_TAG);
}

/**
 * What the database holds for the expedition a dashboard path names.
 * @param {string} dashboard - the dashboard's path
 */
function onTheRecord(dashboard) {
    return readDjangoJson(`
import json
from expeditions.models import Expedition

expedition = Expedition.objects.get(pk=${expeditionIdOf(dashboard)})
print("ENCOUNTERS_RECORD " + json.dumps({
    "terrain": expedition.terrain,
    "kinds": list(expedition.events.values_list("kind", flat=True)),
    "standing": list(
        expedition.figures.filter(encounter__cleared_at__isnull=True).values_list("display_name", flat=True)
    ),
}))
`, 'ENCOUNTERS_RECORD');
}

test.describe('The adventure dashboard: the Encounters panel beside the days', () => {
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

    test('beside the days, an encounter is generated for a terrain, and what it stood is edited on the cards beside it', async ({ page }) => {
        test.setTimeout(90000);
        const { words, starting, pack } = what();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Generate'));

        // The days, what to generate an encounter for, and what stands, in
        // a row and in that order.
        const days = await page.locator('.expedition-days').boundingBox();
        const encounters = await page.locator('.expedition-encounters').boundingBox();
        const monsters = await page.locator('.expedition-monsters').boundingBox();
        expect(days.x + days.width).toBeLessThanOrEqual(encounters.x);
        expect(encounters.x + encounters.width).toBeLessThanOrEqual(monsters.x);
        expect(Math.abs(encounters.y - days.y)).toBeLessThan(1);
        expect(Math.abs(monsters.y - days.y)).toBeLessThan(1);

        // "Generate for" starts at the terrain the expedition is in, and the
        // button may be pressed.
        await expect(page.locator(`label:has(${GENERATE_FOR})`)).toContainText(words.generate_label);
        await expect(page.locator(GENERATE_FOR)).toHaveValue(starting);
        await expect(page.locator(GENERATE)).toHaveText(words.roll_button);
        await expect(page.locator(GENERATE)).toBeEnabled();

        // Another terrain chosen, the dice pinned: the table's pack stands
        // beside the panel, met in that terrain.
        await pinDice(page, ROLL_ADDRESS, pack.seed);
        await page.selectOption(GENERATE_FOR, pack.terrain);
        await untilAnswered(page, EXPEDITION_POSTS.encounterRoll, () => page.click(GENERATE));
        const encounter = page.locator(`${MONSTERS_PANEL} ${ENCOUNTER}`);
        await expect(encounter).toHaveCount(1);
        await expect(encounter.locator('.expedition-encounter-title')).toContainText(pack.entry);
        const terrainShown = pack.terrain.charAt(0).toUpperCase() + pack.terrain.slice(1);
        await expect(encounter.locator('.expedition-encounter-met')).toContainText(terrainShown);
        const cards = figureCards(page);
        await expect(cards).toHaveCount(pack.count);
        await expect(cards.first().locator('.expedition-figure-name')).toHaveText(pack.beast);
        // Generating for a terrain is a one-off: the days are still checked
        // in the terrain the expedition started in, on the page and on the
        // record.
        expect(pack.terrain).not.toBe(starting);
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(starting);
        let record = onTheRecord(dashboard);
        expect(record.terrain).toBe(starting);

        // Edit what stood, on the cards beside the panel: one renamed, one
        // wounded. The cards are the monsters panel's own.
        const first = cards.first();
        const newName = 'Old One-Eye';
        await first.locator(RENAME_CONTROL).locator('summary').click();
        await first.locator('input[name="name"]').fill(newName);
        await untilAnswered(page, EXPEDITION_POSTS.figureRename, () => (
            first.locator('form[action$="/rename/"] button[type="submit"]').click()
        ));
        await expect(first.locator('.expedition-figure-name')).toHaveText(newName);
        const second = cards.nth(1);
        await second.locator(POOLS_CONTROL).locator('summary').click();
        await second.locator('input[name="fatigue"]').fill('1');
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            second.locator('form[action$="/pools/"] button[type="submit"]').click()
        ));
        await expect(second.locator('.expedition-pool-fatigue .expedition-pool-figure')).toContainText('1/');

        record = onTheRecord(dashboard);
        expect(record.standing).toContain(newName);
        expect(record.kinds).toEqual(['started', 'encounter_rolled', 'figure_renamed', 'figure_pools']);
    });

    test('each Add is off, saying why beside it, until its form names something to add', async ({ page }) => {
        const {
            words, beast, max_added: maxAdded, gap, nobody,
        } = what();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Adds Switched'));
        const byName = page.locator(BY_NAME);

        // Nothing written: a beast's Add and a person's are off, and say so.
        await expect(page.locator(BEAST_ADD)).toBeDisabled();
        await expect(page.locator(BEAST_WHY)).toHaveText(words.beast_name_required);
        await expect(page.locator(PERSON_ADD)).toBeDisabled();
        await expect(page.locator(PERSON_WHY)).toHaveText(words.person_required);

        // A name the bestiary lacks: still off, naming it.
        const lacking = 'No Such Beast Anywhere';
        await byName.locator('input[name="beast"]').fill(lacking);
        await expect(page.locator(BEAST_ADD)).toBeDisabled();
        await expect(page.locator(BEAST_WHY)).toHaveText(words.unknown_beast.replace('{name}', lacking));
        // One it has, written in any case: on, the reason put away.
        await byName.locator('input[name="beast"]').fill(beast.toLowerCase());
        await expect(page.locator(BEAST_ADD)).toBeEnabled();
        await expect(page.locator(BEAST_WHY)).toBeHidden();
        // A count the box does not take: off again, saying so.
        await byName.locator('input[name="count"]').fill(String(maxAdded + 1));
        await expect(page.locator(BEAST_ADD)).toBeDisabled();
        await expect(page.locator(BEAST_WHY)).toHaveText(words.count_out_of_range);
        await byName.locator('input[name="count"]').fill('2');
        await expect(page.locator(BEAST_ADD)).toBeEnabled();

        // Pressed from the keyboard: two stand beside the panel, the name box
        // is drawn empty for the next, so Add is off again and the focus is
        // in that box.
        await page.locator(BEAST_ADD).focus();
        await untilAnswered(page, EXPEDITION_POSTS.beastsAdd, () => page.keyboard.press('Enter'));
        await expect(figureCards(page)).toHaveCount(2);
        await expect(byName.locator('input[name="beast"]')).toHaveValue('');
        await expect(page.locator(BEAST_ADD)).toBeDisabled();
        await expect(page.locator(BEAST_WHY)).toHaveText(words.beast_name_required);
        await expect(byName.locator('input[name="beast"]')).toBeFocused();

        // At random: on as drawn, off for a count the box does not take.
        await expect(page.locator(RANDOM_ADD)).toBeEnabled();
        await expect(page.locator(RANDOM_WHY)).toBeHidden();
        await page.locator(AT_RANDOM).locator('input[name="count"]').fill('0');
        await expect(page.locator(RANDOM_ADD)).toBeDisabled();
        await expect(page.locator(RANDOM_WHY)).toHaveText(words.count_out_of_range);

        await page.locator(AT_RANDOM).locator('input[name="count"]').fill('1');
        await expect(page.locator(RANDOM_ADD)).toBeEnabled();
        // A kind and a difficulty no beast is both: off, in the server's words.
        await page.locator(AT_RANDOM).locator('select[name="category"]').selectOption(gap.kind);
        await page.locator(AT_RANDOM).locator('select[name="difficulty"]').selectOption(gap.difficulty);
        await expect(page.locator(RANDOM_ADD)).toBeDisabled();
        await expect(page.locator(RANDOM_WHY)).toHaveText(words.no_beast_matches);
        await page.locator(AT_RANDOM).locator('select[name="category"]').selectOption('');
        await page.locator(AT_RANDOM).locator('select[name="difficulty"]').selectOption('');
        await expect(page.locator(RANDOM_ADD)).toBeEnabled();

        // A person: the server is asked whether it can build who is written,
        // and Add follows its answer, in its words.
        const who = page.locator(PEOPLE).locator('input[name="person"]');
        await who.fill(nobody.written);
        await expect(page.locator(PERSON_ADD)).toBeDisabled();
        await expect(page.locator(PERSON_WHY)).toHaveText(nobody.refusal);
        await who.fill('guard');
        await expect(page.locator(PERSON_ADD)).toBeEnabled();
        await expect(page.locator(PERSON_WHY)).toBeHidden();
        // A check that gets no answer leaves Add off, saying so; the next
        // key asks again.
        // The check is a GET, which untilAborted (posts only) does not
        // watch: the wait is on the browser's own requestfailed event.
        const isCheck = (url) => url.pathname.endsWith('/encounters/person-check/');
        await page.route(isCheck, (route) => route.abort());
        const checkFailed = page.waitForEvent(
            'requestfailed', (request) => isCheck(new URL(request.url())),
        );
        await who.fill('bandit');
        await checkFailed;
        await expect(page.locator(PERSON_ADD)).toBeDisabled();
        await expect(page.locator(PERSON_WHY)).toHaveText(words.request_failed);
        await page.unroute(isCheck);
        await who.fill('bandit ');
        await expect(page.locator(PERSON_ADD)).toBeEnabled();

        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'beasts_added']);
    });
});
