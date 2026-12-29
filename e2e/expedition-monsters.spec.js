/**
 * The adventure dashboard's encounters and monsters (tarmar-studio #427), as
 * a Game Master uses them at the table: roll an encounter for the terrain,
 * read the figures it stood and what each can do, wound one, rename one,
 * take one away, and clear the encounter when it is over; and add a beast by
 * hand, by name or at random. Each monster arrives with its numbers varied
 * from its beast's (#598), and the encounter's heading counts who is on its
 * list, the dead named (#591).
 *
 * Nothing is typed in as a stat and nothing is made up: a roll is the site's
 * own tables with the site's dice (pinned here, e2e/dice.js), and a figure is
 * the bestiary's beast. So every expectation is read from the server: what
 * the generator says of the pinned dice, and what its arithmetic makes of the
 * bestiary's beast with the dice after them. No table row and no beast's
 * numbers are written in this file.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, scrollsSideways, POSTS,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson, readDjangoJsonOnce } = require('./django');
const { pinDice } = require('./dice');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, TABLET_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, endExpedition, figureCards, addBeastNamed, pinnedBand,
    addMember, memberRow,
    deleteExpeditionsNamed, LOG_ENTRY, expeditionIdOf, MONSTERS_PANEL, LOG_UNDER,
    BY_HAND, foldOf, openByHand, EDIT_PANEL, openEditorOf,
    EDIT_PANEL_CLOSE, addPeople, untilPainted,
} = require('./expedition');

const ROLL = '#expedition-encounter-roll';
const TERRAIN = '#expedition-terrain';
const DAYS_TERRAIN = '#expedition-days-terrain';
const ENCOUNTER = '.expedition-encounter';
const NO_MONSTERS = '#expedition-no-monsters';
const ROLL_ADDRESS = '**/encounters/roll/';

/**
 * The stat blocks `count` of the named beast arrive with, and how their card
 * shows them: Python, run with `roller` pinned at the dice the server draws
 * them from, after whatever chose the beast.
 */
const ARRIVALS = `
SHOWN = {"STR": "strength", "DEX": "dexterity", "CON": "constitution", "stops": "stops", "movement": "movement", "armour_tier": "armour_tier"}

def arrivals(row, roller, count):
    draws = RollerDraws(roller, purpose="x")
    blocks = [{**stats_of(row), **varied_fields(row, draws)} for _each in range(count)]
    return [
        {
            "stats": block,
            "shown": {label: block[name] for label, name in SHOWN.items()},
            "fatigue": block["fatigue_pool"],
            "body": block["body_pool"],
        }
        for block in blocks
    ]
`;

const ARRIVAL_IMPORTS = `
import json
from bestiary.generation import catalog_queryset, pick_base, varied_fields
from common.rolling import Roller, RollerDraws
from expeditions.figures import stats_of
`;

/**
 * Dice for each kind of encounter the specs need, found by asking the
 * generator itself, with what it says those dice name, what the bestiary
 * holds for the beast and what each monster arrives with. The tables and the
 * catalog do not change under a running server, so this is read once for the
 * worker.
 * @returns {{pack: object, noStatBlock: object, catalog: object}}
 */
function pinnedEncounters() {
    return readDjangoJsonOnce(`${ARRIVAL_IMPORTS}
from encounters.generation import generate_encounter
from expeditions.groups import load_groups
${ARRIVALS}
def found(terrain, wanted):
    for seed in range(1, 400):
        roller = Roller(seed=seed)
        rolled = generate_encounter(terrain, roller=roller)
        if not wanted(rolled):
            continue
        beast = None
        arrived = None
        if rolled.entry.beast_slug:
            row = catalog_queryset().get(slug=rolled.entry.beast_slug)
            arrived = arrivals(row, roller, rolled.count or 1)
            # A pack whose second and third differ from the first, so a
            # card that showed the bestiary's numbers, or another's, fails.
            if len({block["fatigue"] for block in arrived}) < 3:
                continue
            beast = {
                "name": row.name,
                "attacks": row.attacks,
                "special_abilities": row.special_abilities,
            }
        return {
            "terrain": terrain,
            "seed": seed,
            "entry": rolled.entry.name,
            "count": rolled.count,
            "rolls": len(rolled.rolls),
            "beast": beast,
            "arrivals": arrived,
        }
    raise SystemExit("no such dice for " + terrain)

first = catalog_queryset().order_by("name").first()
print("PINNED_ENCOUNTERS " + json.dumps({
    "pack": found("forest", lambda rolled: rolled.entry.beast_slug and (rolled.count or 0) >= 4),
    "noStatBlock": found("plains", lambda rolled: not rolled.entry.beast_slug and rolled.count and rolled.entry.name not in load_groups()),
    "catalog": {"name": first.name, "category": first.category},
}))
`, 'PINNED_ENCOUNTERS');
}

/** The dice the two adds by hand below are pinned to. */
const BY_NAME_SEED = 5;
const AT_RANDOM_SEED = 9;

/**
 * What the beasts added by hand arrive with: two of the named one, then one
 * picked at random among its kind.
 * @param {{name: string, category: string}} catalog
 */
function addedByHand(catalog) {
    return readDjangoJson(`${ARRIVAL_IMPORTS}
${ARRIVALS}
row = catalog_queryset().get(name=${JSON.stringify(catalog.name)})
by_name = arrivals(row, Roller(seed=${BY_NAME_SEED}), 2)
roller = Roller(seed=${AT_RANDOM_SEED})
picked = pick_base(category=${JSON.stringify(catalog.category)}, rng=RollerDraws(roller, purpose="x"))
print("ADDED_BY_HAND " + json.dumps({"byName": by_name, "atRandom": arrivals(picked, roller, 1)}))
`, 'ADDED_BY_HAND');
}

/**
 * An encounter's heading in the configured words.
 * @param {string} entry - what the encounter is
 * @param {number} count - who is on its list
 * @param {number} [dead] - how many of them are dead
 */
function heading(entry, count, dead = 0) {
    return readDjangoJson(`
import json
from expeditions.wording import words

said = words().monsters_panel
title = said.encounter_title.format(entry=${JSON.stringify(entry)}, count=${count})
if ${dead}:
    title = said.encounter_title_dead.format(title=title, dead=${dead})
print("HEADING " + json.dumps(title))
`, 'HEADING');
}

/**
 * The name on a character's own record.
 * @param {string} id
 */
function characterName(id) {
    return readDjangoJson(`
import json
from characters.models import Character
print("NAMED " + json.dumps(Character.objects.get(pk=${Number(id)}).name))
`, 'NAMED');
}

/**
 * A card shows the numbers its monster arrived with, unhurt.
 * @param {import('@playwright/test').Locator} card
 * @param {{shown: object, fatigue: number, body: number}} arrived
 */
async function expectArrived(card, arrived) {
    for (const [stat, value] of Object.entries(arrived.shown)) {
        await expect(card.locator(`dd[data-stat="${stat}"]`), stat).toHaveText(String(value));
    }
    await expect(card.locator('.expedition-pool-fatigue .expedition-pool-figure'))
        .toHaveText(`${arrived.fatigue}/${arrived.fatigue}`);
    await expect(card.locator('.expedition-pool-body .expedition-pool-figure'))
        .toHaveText(`${arrived.body}/${arrived.body}`);
}

/**
 * What the database holds for the expedition a dashboard path names.
 * @param {string} dashboard - the dashboard's path
 */
function onTheRecord(dashboard) {
    const id = expeditionIdOf(dashboard);
    return readDjangoJson(`
import json
from expeditions.models import Expedition

expedition = Expedition.objects.get(pk=${id})
print("MONSTERS_RECORD " + json.dumps({
    "terrain": expedition.terrain,
    "kinds": list(expedition.events.values_list("kind", flat=True)),
    "standing": [
        {
            "name": figure.display_name,
            "species": figure.species,
            "category": figure.beast.category if figure.beast else "",
            "fatigue": figure.current_fatigue if figure.is_monster else None,
            "stats": figure.stats,
        }
        for figure in expedition.figures.filter(encounter__cleared_at__isnull=True).order_by("pk")
    ],
    "cleared": expedition.encounters.filter(cleared_at__isnull=False).count(),
}))
`, 'MONSTERS_RECORD');
}

/**
 * Roll an encounter for a terrain with the dice pinned.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {{terrain: string, seed: number}} pinned
 */
async function rollPinned(page, pinned) {
    await page.unroute(ROLL_ADDRESS);
    await pinDice(page, ROLL_ADDRESS, pinned.seed);
    await page.selectOption(TERRAIN, pinned.terrain);
    await untilAnswered(page, EXPEDITION_POSTS.encounterRoll, () => page.click(ROLL));
}

test.describe('The adventure dashboard: encounters and monsters', () => {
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

    test('a rolled encounter stands the table\'s beasts, and each arrives varied, is wounded, renamed, killed, removed and cleared', async ({ page }) => {
        test.setTimeout(120000);
        const { pack } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Monsters'));
        await expect(page.locator(NO_MONSTERS)).toBeVisible();
        const daysTerrain = await page.locator(DAYS_TERRAIN).inputValue();

        await rollPinned(page, pack);

        // As many figures as the row's dice said, each the row's beast.
        const cards = figureCards(page);
        await expect(cards).toHaveCount(pack.count);
        await expect(page.locator(NO_MONSTERS)).toHaveCount(0);
        await expect(cards.first().locator('.expedition-figure-name')).toHaveText(pack.beast.name);
        const names = await cards.locator('.expedition-figure-name').allTextContents();
        expect(new Set(names).size).toBe(pack.count);
        // Each unhurt, with its own numbers varied from the bestiary's by the
        // dice after the tables', and no button to vary them again.
        for (const [index, arrived] of pack.arrivals.entries()) {
            await expectArrived(cards.nth(index), arrived);
        }
        await expect(page.locator('form[action$="/vary/"]')).toHaveCount(0);
        // Every attack printed whole, and the special abilities with them.
        const attacks = cards.first().locator('.expedition-figure-attacks li');
        await expect(attacks).toHaveCount(pack.beast.attacks.length);
        for (const [index, attack] of pack.beast.attacks.entries()) {
            await expect(attacks.nth(index)).toContainText(attack.name);
            await expect(attacks.nth(index)).toContainText(attack.weapon_class);
            if (attack.damage) await expect(attacks.nth(index)).toContainText(attack.damage);
        }
        if (pack.beast.special_abilities) {
            await expect(cards.first().locator('.expedition-figure-abilities'))
                .toHaveText(pack.beast.special_abilities);
        }
        // The dice that led there: one line for each roll, on the encounter
        // and under its line in the log, and the line is said aloud.
        const encounter = page.locator(ENCOUNTER);
        await expect(encounter).toHaveCount(1);
        const title = encounter.locator('.expedition-encounter-title');
        await expect(title).toHaveText(heading(pack.entry, pack.count));
        await expect(encounter.locator('.expedition-encounter-chain li')).toHaveCount(pack.rolls);
        const line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'encounter_rolled');
        await expect(line.locator(LOG_UNDER)).toHaveCount(pack.rolls);
        const said = (await line.locator('.expedition-log-line').textContent()).trim();
        expect(said).toContain(pack.entry);
        await expect(page.locator('#expedition-status')).toHaveText(said);
        // The terrain rolled for is a one-off: the days are still checked in
        // the expedition's own (#490).
        await expect(page.locator(DAYS_TERRAIN)).toHaveValue(daysTerrain);
        let record = onTheRecord(dashboard);
        expect(record.terrain).toBe(daysTerrain);
        expect(record.standing).toHaveLength(pack.count);
        expect(record.standing.map((figure) => figure.stats))
            .toEqual(pack.arrivals.map((arrived) => arrived.stats));

        // A figure half typed on the third's card, not yet sent.
        const halfTyped = cards.nth(2);
        await halfTyped.locator('details.expedition-control').first().locator('summary').click();
        await halfTyped.locator('input[name="body"]').fill('1');

        // Wound the second: its own card changes, and no other.
        const second = cards.nth(1);
        const wounded = pack.arrivals[1].fatigue - 3;
        await second.locator('details.expedition-control').first().locator('summary').click();
        await second.locator('input[name="fatigue"]').fill(String(wounded));
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            second.locator('form[action$="/pools/"] button[type="submit"]').click()
        ));
        await expect(second.locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${wounded}/${pack.arrivals[1].fatigue}`);
        await expect(cards.first().locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${pack.arrivals[0].fatigue}/${pack.arrivals[0].fatigue}`);
        // The disclosure that was open is still open, and the focus is on
        // the button pressed.
        await expect(second.locator('form[action$="/pools/"] button[type="submit"]')).toBeFocused();
        // What was being typed on the third's card is still there.
        await expect(halfTyped.locator('input[name="body"]')).toHaveValue('1');

        // A pool above its maximum is refused by the server, on that card.
        await second.locator('input[name="fatigue"]').evaluate((box) => box.removeAttribute('max'));
        await second.locator('input[name="fatigue"]').fill(String(pack.arrivals[1].fatigue + 5));
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            second.locator('form[action$="/pools/"] button[type="submit"]').click()
        ), { expectStatus: 400 });
        await expect(second.locator('[data-expedition-error]').first()).toBeVisible();
        await expect(cards.first().locator('[data-expedition-error]').first()).toBeHidden();
        await second.locator('[data-expedition-error-dismiss]').first().click();
        await expect(second.locator('[data-expedition-error]').first()).toBeHidden();

        // Rename the first; it still says what it is.
        const first = cards.first();
        const newName = 'Old One-Eye';
        await first.locator('details.expedition-control').nth(1).locator('summary').click();
        await first.locator('input[name="name"]').fill(newName);
        await untilAnswered(page, EXPEDITION_POSTS.figureRename, () => (
            first.locator('form[action$="/rename/"] button[type="submit"]').click()
        ));
        await expect(first.locator('.expedition-figure-name')).toHaveText(newName);
        await expect(first.locator('.expedition-figure-species')).toHaveText(pack.beast.name);

        // The third is killed: the heading names the dead among those listed.
        const third = cards.nth(2);
        const dead = third.locator('details:has(> form[action$="/mark-dead/"])');
        await dead.locator('summary').click();
        await dead.locator('input[name="cause"]').fill('A fall');
        await untilAnswered(page, EXPEDITION_POSTS.fighterMarkDead, () => (
            dead.locator('button[type="submit"]').click()
        ));
        await expect(title).toHaveText(heading(pack.entry, pack.count, 1));

        // All of it is there after a reload.
        await page.reload();
        await expect(figureCards(page)).toHaveCount(pack.count);
        await expect(figureCards(page).first().locator('.expedition-figure-name')).toHaveText(newName);
        await expect(figureCards(page).nth(1).locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${wounded}/${pack.arrivals[1].fatigue}`);
        await expect(title).toHaveText(heading(pack.entry, pack.count, 1));
        record = onTheRecord(dashboard);
        expect(record.standing[0].name).toBe(newName);
        expect(record.standing[1].fatigue).toBe(wounded);

        // Remove the wounded one, by the keyboard: asked first, and the
        // focus lands on a card that is still there.
        await figureCards(page).nth(1).locator('form[action$="/remove/"] button').focus();
        await page.keyboard.press('Enter');
        await untilAnswered(page, EXPEDITION_POSTS.figureRemove, () => page.click(CONFIRM_YES));
        await expect(figureCards(page)).toHaveCount(pack.count - 1);
        await expect(title).toHaveText(heading(pack.entry, pack.count - 1, 1));
        expect(await page.locator(MONSTERS_PANEL).evaluate((panel) => (
            Boolean(document.activeElement.closest('.expedition-figure')) && panel.contains(document.activeElement)
        ))).toBe(true);

        // Clear the encounter when it is over: its figures leave the page,
        // and the log keeps every line.
        const lines = await page.locator(LOG_ENTRY).count();
        await page.locator(`${ENCOUNTER} .expedition-encounter-clear button`).click();
        await untilAnswered(page, EXPEDITION_POSTS.encounterClear, () => page.click(CONFIRM_YES));
        await expect(figureCards(page)).toHaveCount(0);
        await expect(page.locator(NO_MONSTERS)).toBeVisible();
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines + 1);
        await page.reload();
        await expect(page.locator(NO_MONSTERS)).toBeVisible();
        record = onTheRecord(dashboard);
        expect(record.standing).toHaveLength(0);
        expect(record.cleared).toBe(1);
        expect(record.kinds).toEqual([
            'started', 'encounter_rolled', 'figure_pools', 'figure_renamed', 'death',
            'figure_removed', 'encounter_cleared',
        ]);
    });

    test('a row the bestiary has no beast for is recorded with its count and stands nothing', async ({ page }) => {
        const { noStatBlock, pack } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E No Stat Block'));

        await rollPinned(page, noStatBlock);

        const encounter = page.locator(ENCOUNTER);
        await expect(encounter).toHaveCount(1);
        // With no list, the heading says how many appeared.
        await expect(encounter.locator('.expedition-encounter-title'))
            .toHaveText(heading(noStatBlock.entry, noStatBlock.count));
        await expect(encounter.locator('.expedition-encounter-no-stats')).toBeVisible();
        await expect(encounter.locator('.expedition-encounter-chain li')).toHaveCount(noStatBlock.rolls);
        await expect(figureCards(page)).toHaveCount(0);
        expect(onTheRecord(dashboard).standing).toHaveLength(0);

        // Folded away, it stays folded when another encounter arrives open
        // above it.
        await encounter.locator('summary').click();
        await expect(encounter.locator('.expedition-encounter-no-stats')).toBeHidden();
        await rollPinned(page, pack);
        await expect(page.locator(ENCOUNTER)).toHaveCount(2);
        await expect(page.locator(ENCOUNTER).first().locator('.expedition-figure')).toHaveCount(pack.count);
        await expect(page.locator(ENCOUNTER).nth(1).locator('.expedition-encounter-no-stats')).toBeHidden();
        expect(await page.locator(ENCOUNTER).nth(1).evaluate((details) => details.open)).toBe(false);
        expect(await page.locator(ENCOUNTER).first().evaluate((details) => details.open)).toBe(true);
    });

    test('a band of people is split by the group tables, and each head is a figure', async ({ page }) => {
        test.setTimeout(120000);
        const band = pinnedBand();
        test.skip(band === null, 'the loaded canon has no group tables to split a band by');
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Band'));

        await rollPinned(page, band);

        // As many figures as the encounter's dice said, each named by the
        // role the tables rolled for it; the band's strength above them.
        const encounter = page.locator(ENCOUNTER);
        await expect(encounter).toHaveCount(1);
        await expect(encounter.locator('.expedition-encounter-title')).toContainText(band.entry);
        await expect(encounter.locator('.expedition-encounter-strength')).toHaveText(band.strength);
        await expect(encounter.locator('.expedition-encounter-no-stats')).toHaveCount(0);
        const cards = figureCards(page);
        await expect(cards).toHaveCount(band.count);
        const names = await cards.locator('.expedition-figure-name').allTextContents();
        expect(new Set(names).size).toBe(band.count);
        band.roles.forEach((role, index) => expect(names[index].trim().startsWith(role), `${names[index]} is a ${role}`).toBe(true));
        const people = page.locator('.expedition-figure.expedition-person');
        await expect(people).toHaveCount(band.people);
        // The tables' rolls, then the strength roll and one for each other head.
        const line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'encounter_rolled');
        const under = await line.locator(LOG_UNDER).count();
        expect(under).toBeGreaterThanOrEqual(band.count + 2);
        await expect(encounter.locator('.expedition-encounter-chain li')).toHaveCount(under);

        const person = people.first();
        const personName = (await person.locator('.expedition-figure-name').textContent()).trim();
        // A person is a real character: their name opens the whole sheet.
        await openEditorOf(page, person);
        await page.keyboard.press('Escape');
        await expect(page.locator(EDIT_PANEL)).toBeHidden();
        await expect(person.locator('.expedition-figure-name')).toBeFocused();

        // Their pools are set on their own record, and the card shows it.
        const figure = (await person.locator('.expedition-pool-fatigue .expedition-pool-figure').textContent()).trim();
        const maximum = Number(figure.split('/')[1]);
        await person.locator('details.expedition-control').first().locator('summary').click();
        await person.locator('input[name="fatigue"]').fill(String(maximum - 5));
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            person.locator('form[action$="/pools/"] button[type="submit"]').click()
        ));
        await expect(person.locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${maximum - 5}/${maximum}`);
        await page.reload();
        const again = page.locator('.expedition-figure.expedition-person', { hasText: personName });
        await expect(again.locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${maximum - 5}/${maximum}`);
        // Removed, asked first: one figure fewer.
        await again.locator('form[action$="/remove/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.figureRemove, () => page.click(CONFIRM_YES));
        await expect(figureCards(page)).toHaveCount(band.count - 1);
        const record = onTheRecord(dashboard);
        expect(record.standing).toHaveLength(band.count - 1);
    });

    test('a death recorded on a person\'s sheet is counted in the heading', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Heading Sheet'));
        await addPeople(page, 'guard', 2);
        const title = page.locator(`${ENCOUNTER} .expedition-encounter-title`);
        const entry = (await title.textContent()).split(' \u00d7 ')[0].trim();
        await expect(title).toHaveText(heading(entry, 2));

        // Only their card is drawn again when the panel is shut.
        const sheet = await openEditorOf(page, figureCards(page).first());
        await sheet.locator('#mark-dead-btn').click();
        const prompt = sheet.locator('.notice-prompt');
        await prompt.locator('input, textarea').first().fill('A fall');
        await untilAnswered(page, POSTS.markDead, () => prompt.locator('button:has-text("Mark dead")').click());
        await untilAnswered(page, EXPEDITION_POSTS.figureSheetChanged, () => page.click(EDIT_PANEL_CLOSE));

        await expect(title).toHaveText(heading(entry, 2, 1));
    });

    test('a person who is also in the party, killed from their member card, is counted in the heading', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Heading Member'));
        await addPeople(page, 'guard', 2);
        const title = page.locator(`${ENCOUNTER} .expedition-encounter-title`);
        const entry = (await title.textContent()).split(' \u00d7 ')[0].trim();
        const met = figureCards(page).first();
        // The party's picker lists them by their character's own name, which
        // need not be the figure's.
        const name = characterName(await met.getAttribute('data-character-id'));
        await addMember(page, name);
        await expect(title).toHaveText(heading(entry, 2));

        const row = memberRow(page, name);
        const dead = row.locator('details:has(> form[action$="/mark-dead/"])');
        await dead.locator('summary').click();
        await dead.locator('input[name="cause"]').fill('A fall');
        await untilAnswered(page, EXPEDITION_POSTS.markDead, () => (
            dead.locator('button[type="submit"]').click()
        ));

        // No reload: the heading, and their own card among the monsters.
        await expect(title).toHaveText(heading(entry, 2, 1));
        await expect(met.locator('form[action$="/combat/revive/"]')).toHaveCount(1);
    });

    test('a beast is added by name, a name the bestiary lacks is refused, and one is picked at random', async ({ page }) => {
        const { catalog } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E By Hand'));
        const added = addedByHand(catalog);
        await pinDice(page, '**/encounters/add/', BY_NAME_SEED);
        await pinDice(page, '**/encounters/add-random/', AT_RANDOM_SEED);

        // The box suggests the bestiary's names as one is typed.
        await expect(page.locator('#expedition-beast-names option').first()).toHaveAttribute('value', catalog.name);

        await addBeastNamed(page, catalog.name, 2);
        await expect(figureCards(page)).toHaveCount(2);
        for (const [index, arrived] of added.byName.entries()) {
            await expectArrived(figureCards(page).nth(index), arrived);
        }
        // The box is cleared for the next name.
        await expect(page.locator('#expedition-beast-name')).toHaveValue('');
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'beasts_added');

        // A name the bestiary lacks: refused beside that form, and it stays.
        // Add is switched off for it (the encounters spec drives that), so
        // the form is sent past it, as a stale or scripted page would.
        await addBeastNamed(page, 'No Such Beast Anywhere', 1, { expectStatus: 400, sentAnyway: true });
        const byName = foldOf(page, BY_HAND.beastByName);
        await expect(byName.locator('[data-expedition-error]')).toBeVisible();
        await openByHand(page, BY_HAND.beastAtRandom);
        await expect(foldOf(page, BY_HAND.beastAtRandom).locator('[data-expedition-error]')).toBeHidden();
        await expect(figureCards(page)).toHaveCount(2);
        await byName.locator('[data-expedition-error-dismiss]').click();

        // One picked at random among a kind is of that kind.
        const random = page.locator(BY_HAND.beastAtRandom);
        await random.locator('select[name="category"]').selectOption(catalog.category);
        await untilAnswered(page, EXPEDITION_POSTS.beastsAddRandom, () => (
            random.locator('button[type="submit"]').click()
        ));
        await expect(figureCards(page)).toHaveCount(3);
        await expect(page.locator(ENCOUNTER)).toHaveCount(2);
        // What it was picked among is written on the encounter and in the log.
        await expect(page.locator(ENCOUNTER).first().locator('.expedition-encounter-chain li')).toHaveCount(1);
        const record = onTheRecord(dashboard);
        expect(record.standing).toHaveLength(3);
        expect(record.standing[2].category).toBe(catalog.category);
        expect(record.standing.map((figure) => figure.stats))
            .toEqual([...added.byName, ...added.atRandom].map((arrived) => arrived.stats));
        expect(record.kinds).toEqual(['started', 'beasts_added', 'beasts_added']);
    });

    test('monsters removed one by one come back one by one, and a cleared encounter comes back whole', async ({ page }) => {
        const { catalog } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Removed Undone'));
        await addBeastNamed(page, catalog.name, 5);
        const names = page.locator('.expedition-figure .expedition-figure-name');
        await expect(names).toHaveCount(5);
        const stood = await names.allTextContents();
        const before = onTheRecord(dashboard).standing;

        for (let left = 4; left >= 0; left -= 1) {
            await figureCards(page).first().locator('form[action$="/remove/"] button').click();
            await untilPainted(page, EXPEDITION_POSTS.figureRemove, () => page.click(CONFIRM_YES));
            await expect(names).toHaveCount(left);
        }

        // Undo names the last one removed, not the encounter, and each press
        // brings back one, with no question asked.
        for (let back = 1; back <= 5; back += 1) {
            const expected = stood.slice(5 - back);
            await expect(page.locator('#expedition-undo-would')).toContainText(expected[0]);
            await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
            await expect(names).toHaveText(expected);
        }
        expect(onTheRecord(dashboard).standing).toEqual(before);

        // One renamed has its name back.
        const first = figureCards(page).first();
        await first.locator('details[data-expedition-details^="figure-rename-"] summary').click();
        await first.locator('form[action$="/rename/"] input[name="name"]').fill('Old One-Eye');
        await untilPainted(page, EXPEDITION_POSTS.figureRename, () => (
            first.locator('form[action$="/rename/"] button[type="submit"]').click()
        ));
        await expect(names.first()).toHaveText('Old One-Eye');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(names).toHaveText(stood);

        await page.locator(`${ENCOUNTER} .expedition-encounter-clear button`).click();
        await untilPainted(page, EXPEDITION_POSTS.encounterClear, () => page.click(CONFIRM_YES));
        await expect(page.locator(NO_MONSTERS)).toBeVisible();
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(names).toHaveText(stood);
        await page.reload();
        await expect(names).toHaveText(stood);
        const record = onTheRecord(dashboard);
        expect(record.standing).toEqual(before);
        expect(record.cleared).toBe(0);
        // Only now would Undo take back their arrival, and it asks first.
        await expect(page.locator('.expedition-undo[data-expedition-confirm]')).toHaveCount(1);
    });

    test('an ended expedition shows what it met and offers no way to change it', async ({ page }) => {
        const { catalog } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Ended Monsters'));
        await addBeastNamed(page, catalog.name, 2);
        await endExpedition(page);

        await expect(figureCards(page)).toHaveCount(2);
        for (const gone of [
            ROLL, TERRAIN, '#expedition-beast-by-name', '#expedition-beast-at-random',
            '.expedition-figure form', '.expedition-encounter-clear', '.expedition-figure details',
        ]) {
            await expect(page.locator(gone), gone).toHaveCount(0);
        }
    });

    test('on a phone and a tablet the monsters keep to the screen and a thumb can hit their controls', async ({ page }) => {
        test.setTimeout(150000);
        const { pack } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Phone Monsters'));
        await rollPinned(page, pack);

        for (const screen of [PHONE_SCREEN, TABLET_SCREEN]) {
            await page.setViewportSize(screen);
            await page.reload();
            await openByHand(page, BY_HAND.beastByName, BY_HAND.beastAtRandom);
            const card = figureCards(page).first();
            for (const summary of await card.locator('details.expedition-control summary').all()) {
                await summary.click();
            }
            const controls = page.locator([
                ROLL, TERRAIN,
                '#expedition-beast-by-name input', '#expedition-beast-by-name button',
                '#expedition-beast-at-random select', '#expedition-beast-at-random input',
                '#expedition-beast-at-random button',
                '.expedition-encounter > summary',
                '.expedition-encounter-clear button',
                '.expedition-figure:first-child button:visible',
                '.expedition-figure:first-child summary:visible',
                '.expedition-figure:first-child input:visible',
            ].join(', '));
            await inEitherFont(page, async (font) => {
                expect(await scrollsSideways(page), `the page scrolls sideways at ${screen.width}px${font}`).toBe(false);
                const count = await controls.count();
                expect(count).toBeGreaterThan(14);
                for (let index = 0; index < count; index += 1) {
                    await expectTouchTarget(controls.nth(index), `control ${index} at ${screen.width}px${font}`);
                    const box = await controls.nth(index).boundingBox();
                    expect(box.x + box.width, `control ${index} ends on the screen${font}`)
                        .toBeLessThanOrEqual(screen.width);
                }
                const cards = await figureCards(page).count();
                for (let index = 0; index < cards; index += 1) {
                    const box = await figureCards(page).nth(index).boundingBox();
                    expect(box.x + box.width, `card ${index} ends on the screen${font}`)
                        .toBeLessThanOrEqual(screen.width);
                }
            });
        }

        // The smallest phone still in use.
        await page.setViewportSize(SMALL_PHONE_SCREEN);
        await inEitherFont(page, async (font) => {
            expect(await scrollsSideways(page), `the page scrolls sideways at 320px${font}`).toBe(false);
        });
    });
});
