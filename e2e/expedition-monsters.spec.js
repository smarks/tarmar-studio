/**
 * The adventure dashboard's encounters and monsters (tarmar-studio #427), as
 * a Game Master uses them at the table: roll an encounter for the terrain,
 * read the figures it stood and what each can do, wound one, rename one,
 * vary one, take one away, and clear the encounter when it is over; and add
 * a beast by hand, by name or at random.
 *
 * Nothing is typed in as a stat and nothing is made up: a roll is the site's
 * own tables with the site's dice (pinned here, e2e/dice.js), and a figure is
 * the bestiary's beast. So every expectation is read from the server: what
 * the generator says of the pinned dice, and what the bestiary holds for the
 * beast. No table row and no beast's numbers are written in this file.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, scrollsSideways,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson, readDjangoJsonOnce } = require('./django');
const { pinDice } = require('./dice');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, TABLET_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, openExpeditionMenu, figureCards, addBeastNamed, pinnedBand,
    deleteExpeditionsNamed, LOG_ENTRY, expeditionIdOf, MONSTERS_PANEL, LOG_UNDER,
    BY_HAND, foldOf, openByHand,
} = require('./expedition');

const ROLL = '#expedition-encounter-roll';
const TERRAIN = '#expedition-terrain';
const DAYS_TERRAIN = '#expedition-days-terrain';
const ENCOUNTER = '.expedition-encounter';
const NO_MONSTERS = '#expedition-no-monsters';
const ROLL_ADDRESS = '**/encounters/roll/';

/**
 * Dice for each kind of encounter the specs need, found by asking the
 * generator itself, with what it says those dice name and what the bestiary
 * holds for the beast. The tables and the catalog do not change under a
 * running server, so this is read once for the worker.
 * @returns {{pack: object, noStatBlock: object, catalog: object}}
 */
function pinnedEncounters() {
    return readDjangoJsonOnce(`
import json
from bestiary.generation import catalog_queryset, varied_fields
from common.rolling import Roller, RollerDraws
from encounters.generation import generate_encounter
from expeditions.groups import load_groups

SHOWN = {"STR": "strength", "DEX": "dexterity", "CON": "constitution", "stops": "stops", "movement": "movement", "armour_tier": "armour_tier"}

def a_variation_that_changes(row):
    """Dice for Vary, as the server rolls them, that leave the beast changed."""
    for seed in range(1, 200):
        numbers = varied_fields(row, RollerDraws(Roller(seed=seed), purpose="x"))
        changed = [name for name, value in numbers.items() if value != getattr(row, name)]
        if len(changed) >= 3 and numbers["fatigue_pool"] != row.fatigue_pool:
            return {
                "seed": seed,
                "changed": changed,
                "shown": {label: numbers[name] for label, name in SHOWN.items()},
                "fatigue": numbers["fatigue_pool"],
            }
    raise SystemExit("no dice vary " + row.name)

def found(terrain, wanted):
    for seed in range(1, 400):
        rolled = generate_encounter(terrain, seed=seed)
        if wanted(rolled):
            beast = None
            varied = None
            if rolled.entry.beast_slug:
                row = catalog_queryset().get(slug=rolled.entry.beast_slug)
                beast = {
                    "name": row.name,
                    "fatigue": row.fatigue_pool,
                    "body": row.body_pool,
                    "attacks": row.attacks,
                    "special_abilities": row.special_abilities,
                }
                varied = a_variation_that_changes(row)
            return {
                "terrain": terrain,
                "seed": seed,
                "entry": rolled.entry.name,
                "count": rolled.count,
                "rolls": len(rolled.rolls),
                "beast": beast,
                "varied": varied,
            }
    raise SystemExit("no such dice for " + terrain)

first = catalog_queryset().order_by("name").first()
print("PINNED_ENCOUNTERS " + json.dumps({
    "pack": found("forest", lambda rolled: rolled.entry.beast_slug and (rolled.count or 0) >= 4),
    "noStatBlock": found("plains", lambda rolled: not rolled.entry.beast_slug and rolled.count and rolled.entry.name not in load_groups()),
    "catalog": {"name": first.name, "fatigue": first.fatigue_pool, "category": first.category},
}))
`, 'PINNED_ENCOUNTERS');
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
            "same_as_catalog": bool(figure.beast) and all(
                figure.stats[key] == getattr(figure.beast, key) for key in figure.stats
            ),
        }
        for figure in expedition.figures.filter(encounter__cleared_at__isnull=True)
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

    test('a rolled encounter stands the table\'s beasts, and each is wounded, renamed, varied, removed and cleared', async ({ page }) => {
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
        // Unhurt, at the bestiary's own pools.
        await expect(cards.first().locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${pack.beast.fatigue}/${pack.beast.fatigue}`);
        await expect(cards.first().locator('.expedition-pool-body .expedition-pool-figure'))
            .toHaveText(`${pack.beast.body}/${pack.beast.body}`);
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
        await expect(encounter.locator('.expedition-encounter-title')).toContainText(pack.entry);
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
        expect(record.standing.every((figure) => figure.same_as_catalog)).toBe(true);

        // A figure half typed on the third's card, not yet sent.
        const halfTyped = cards.nth(2);
        await halfTyped.locator('details.expedition-control').first().locator('summary').click();
        await halfTyped.locator('input[name="body"]').fill('1');

        // Wound the second: its own card changes, and no other.
        const second = cards.nth(1);
        const wounded = pack.beast.fatigue - 3;
        await second.locator('details.expedition-control').first().locator('summary').click();
        await second.locator('input[name="fatigue"]').fill(String(wounded));
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            second.locator('form[action$="/pools/"] button[type="submit"]').click()
        ));
        await expect(second.locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${wounded}/${pack.beast.fatigue}`);
        await expect(cards.first().locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${pack.beast.fatigue}/${pack.beast.fatigue}`);
        // The disclosure that was open is still open, and the focus is on
        // the button pressed.
        await expect(second.locator('form[action$="/pools/"] button[type="submit"]')).toBeFocused();
        // What was being typed on the third's card is still there.
        await expect(halfTyped.locator('input[name="body"]')).toHaveValue('1');

        // A pool above its maximum is refused by the server, on that card.
        await second.locator('input[name="fatigue"]').evaluate((box) => box.removeAttribute('max'));
        await second.locator('input[name="fatigue"]').fill(String(pack.beast.fatigue + 5));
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

        // Vary the third: asked first, then its numbers are the bestiary
        // generator's for the dice the server rolled. The dice are pinned
        // (the pin rides on the POST the confirm panel sends), and a seed
        // was found that changes the figure, so a Vary that did nothing, or
        // drew its numbers from anywhere else, fails here.
        const third = cards.nth(2);
        const varied = pack.varied;
        expect(varied.changed.length).toBeGreaterThan(0);
        await pinDice(page, '**/figures/*/vary/', varied.seed);
        await third.locator('form[action$="/vary/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.figureVary, () => page.click(CONFIRM_YES));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'figure_varied');
        for (const [stat, value] of Object.entries(varied.shown)) {
            await expect(third.locator(`dd[data-stat="${stat}"]`), stat).toHaveText(String(value));
        }
        await expect(third.locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${varied.fatigue}/${varied.fatigue}`);
        // One line under the log entry for each number that changed.
        await expect(page.locator(LOG_ENTRY).first().locator(LOG_UNDER))
            .toHaveCount(varied.changed.length);
        // Its packmates keep the bestiary's numbers.
        await expect(cards.nth(3).locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${pack.beast.fatigue}/${pack.beast.fatigue}`);
        await expect(third.locator('.expedition-figure-attacks li')).toHaveCount(pack.beast.attacks.length);

        // All of it is there after a reload.
        await page.reload();
        await expect(figureCards(page)).toHaveCount(pack.count);
        await expect(figureCards(page).first().locator('.expedition-figure-name')).toHaveText(newName);
        await expect(figureCards(page).nth(1).locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${wounded}/${pack.beast.fatigue}`);
        record = onTheRecord(dashboard);
        expect(record.standing[0].name).toBe(newName);
        expect(record.standing[1].fatigue).toBe(wounded);

        // Remove the wounded one, by the keyboard: asked first, and the
        // focus lands on a card that is still there.
        await figureCards(page).nth(1).locator('form[action$="/remove/"] button').focus();
        await page.keyboard.press('Enter');
        await untilAnswered(page, EXPEDITION_POSTS.figureRemove, () => page.click(CONFIRM_YES));
        await expect(figureCards(page)).toHaveCount(pack.count - 1);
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
            'started', 'encounter_rolled', 'figure_pools', 'figure_renamed', 'figure_varied',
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
        await expect(encounter.locator('.expedition-encounter-title')).toContainText(noStatBlock.entry);
        await expect(encounter.locator('.expedition-encounter-title')).toContainText(String(noStatBlock.count));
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

        // A person is a real character: the whole sheet opens in the drawer.
        const person = people.first();
        const personName = (await person.locator('.expedition-figure-name').textContent()).trim();
        await person.locator('.expedition-figure-name').click();
        const drawer = page.locator('#expedition-sheet-drawer');
        await expect(drawer.locator('.gm-sheet')).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(drawer).toBeHidden();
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
        // A person has no bestiary numbers to vary.
        await expect(again.locator('form[action$="/vary/"]')).toHaveCount(0);

        // Removed, asked first: one figure fewer.
        await again.locator('form[action$="/remove/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.figureRemove, () => page.click(CONFIRM_YES));
        await expect(figureCards(page)).toHaveCount(band.count - 1);
        const record = onTheRecord(dashboard);
        expect(record.standing).toHaveLength(band.count - 1);
    });

    test('a beast is added by name, a name the bestiary lacks is refused, and one is picked at random', async ({ page }) => {
        const { catalog } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E By Hand'));

        // The box suggests the bestiary's names as one is typed.
        await expect(page.locator('#expedition-beast-names option').first()).toHaveAttribute('value', catalog.name);

        await addBeastNamed(page, catalog.name, 2);
        await expect(figureCards(page)).toHaveCount(2);
        await expect(figureCards(page).first().locator('.expedition-pool-fatigue .expedition-pool-figure'))
            .toHaveText(`${catalog.fatigue}/${catalog.fatigue}`);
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
        expect(record.standing.every((figure) => figure.same_as_catalog)).toBe(true);
        expect(record.kinds).toEqual(['started', 'beasts_added', 'beasts_added']);
    });

    test('an ended expedition shows what it met and offers no way to change it', async ({ page }) => {
        const { catalog } = pinnedEncounters();
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Ended Monsters'));
        await addBeastNamed(page, catalog.name, 2);
        await openExpeditionMenu(page);
        await page.click('#expedition-end');
        await page.click(CONFIRM_YES);
        await expect(page.locator('#expedition-ended-notice')).toBeVisible();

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
