/**
 * The adventure dashboard's people and its Refine form (tarmar-studio #427),
 * as a Game Master uses them at the table: add people by hand and open one's
 * sheet, roll the canon's tables for a person met, and change a monster's
 * own stat block by hand.
 *
 * Nothing is made up. A person is a character the site's generator rolls; who
 * they are is the loaded canon's tables, rolled with the site's dice (pinned
 * here, e2e/dice.js); and a refinement is what the Game Master typed, held to
 * the rules' own armour tiers and weapon classes. Every expectation is read
 * from the server: what the tables say of the pinned dice, and what the
 * bestiary holds for the beast. No row of any canon is written in this file.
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
const { PHONE_SCREEN, inEitherFont, expectTouchTarget } = require('./phone-layout');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, figureCards, addBeastNamed, addPeople,
    deleteExpeditionsNamed, LOG_ENTRY, expeditionIdOf, LOG_UNDER,
    BY_HAND, foldOf, openByHand, EDIT_PANEL, openEditorOf, untilPainted,
} = require('./expedition');

const PERSON = '.expedition-figure.expedition-person';
const TABLES_ADDRESS = '**/figures/*/tables/';

/**
 * A catalog beast to refine, and the rules' own choices for it. Read once
 * for the worker: neither changes under a running server.
 * @returns {{name: string, stops: number, attacks: number,
 *     otherTier: string, weaponClass: string, maxAttacks: number}}
 */
function refineSubject() {
    return readDjangoJsonOnce(`
import json
from bestiary.generation import catalog_queryset
from characters.combat import ARMOUR_TIERS, MATRIX
from expeditions.refine import MAX_ATTACKS

beast = catalog_queryset().order_by("name").first()
print("REFINE_SUBJECT " + json.dumps({
    "name": beast.name,
    "stops": beast.stops,
    "attacks": len(beast.attacks),
    "otherTier": next(tier for tier in ARMOUR_TIERS if tier != beast.armour_tier),
    "weaponClass": list(MATRIX)[-1],
    "maxAttacks": MAX_ATTACKS,
}))
`, 'REFINE_SUBJECT');
}

/**
 * What the loaded canon's tables for a person met say of two seeds' dice, or
 * null when the canon has no such tables. Read once for the worker.
 * @returns {{title: string, first: object, second: object}|null}
 */
function pinnedPersonTables() {
    return readDjangoJsonOnce(`
import json
from expeditions.person_tables import person_tables_page, rolled_page
from ruins.table_rolls import roll_table_page

def found():
    page = person_tables_page()
    if page is None:
        return None
    first = rolled_page(roll_table_page(page, seed=1))
    for seed in range(2, 200):
        second = rolled_page(roll_table_page(page, seed=seed))
        if second != first:
            return {"title": page.title, "first": {"seed": 1, **first}, "second": {"seed": seed, **second}}
    return None

print("PINNED_PERSON_TABLES " + json.dumps(found()))
`, 'PINNED_PERSON_TABLES');
}

/** Every column's text a roll of the tables reads, in page order. */
function textsOf(rolled) {
    return rolled.rolls.flatMap((roll) => roll.cells.map(([, text]) => text));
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
print("PEOPLE_RECORD " + json.dumps({
    "kinds": list(expedition.events.values_list("kind", flat=True)),
    "standing": [
        {
            "name": figure.display_name,
            "person": not figure.is_monster,
            "played": figure.character.is_played if figure.character else None,
            "owner": figure.character.user.username if figure.character else None,
            "stops": figure.stats["stops"] if figure.is_monster else None,
            "tier": figure.stats["armour_tier"] if figure.is_monster else None,
            "attacks": figure.stats["attacks"] if figure.is_monster else None,
            "tables": figure.person_tables,
        }
        for figure in expedition.figures.filter(encounter__cleared_at__isnull=True)
    ],
    "cleared_people_deleted": [
        figure.character.is_deleted
        for figure in expedition.figures.filter(
            encounter__cleared_at__isnull=False, character__isnull=False
        )
    ],
}))
`, 'PEOPLE_RECORD');
}

test.describe('The adventure dashboard: people, and refining a monster', () => {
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

    test('people are added by hand, each a character with a sheet, and no one the site cannot build', async ({ page }) => {
        test.setTimeout(120000);
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E People'));

        // The box suggests what the site builds a person as.
        await expect(page.locator('#expedition-person-callings option').first()).toHaveAttribute('value', /\S/);

        await addPeople(page, 'bandits', 2);
        const people = page.locator(PERSON);
        await expect(people).toHaveCount(2);
        await expect(figureCards(page)).toHaveCount(2);
        const names = (await people.locator('.expedition-figure-name').allTextContents()).map((name) => name.trim());
        expect(names[1]).toBe(`${names[0]} (2)`);
        // The box is cleared for the next, and the log says who each is.
        await expect(page.locator('#expedition-person-calling')).toHaveValue('');
        const line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'people_added');
        await expect(line.locator(LOG_UNDER)).toHaveCount(2);

        // A person is a real character: their name opens the whole sheet.
        await openEditorOf(page, people.first());
        await page.keyboard.press('Escape');
        await expect(page.locator(EDIT_PANEL)).toBeHidden();
        await expect(people.first().locator('.expedition-figure-name')).toBeFocused();

        // No one the site can build: Add is off, saying why beside it, as
        // the server's check answers; sent anyway, the add refuses it beside
        // that form, and no one stands.
        await openByHand(page, BY_HAND.people);
        await page.locator('#expedition-person-calling').fill('guard dog');
        await expect(page.locator('#expedition-person-add')).toBeHidden();
        await expect(page.locator('#expedition-person-add-why')).toHaveText(/guard dog/);
        await addPeople(page, 'guard dog', 1, { expectStatus: 400, sentAnyway: true });
        await expect(foldOf(page, BY_HAND.people).locator('[data-expedition-error]')).toBeVisible();
        await expect(page.locator('#expedition-person-calling')).toHaveValue('guard dog');
        await expect(figureCards(page)).toHaveCount(2);

        await page.reload();
        await expect(page.locator(PERSON)).toHaveCount(2);
        const record = onTheRecord(dashboard);
        expect(record.kinds).toEqual(['started', 'people_added']);
        expect(record.standing.map((figure) => figure.name)).toEqual(names);
        expect(record.standing.every((figure) => figure.person && figure.played === false)).toBe(true);
        expect(record.standing.every((figure) => figure.owner === TEST_ADMIN.username)).toBe(true);

        // Cleared, asked first: the encounter leaves the page, and its
        // people's characters, which nobody has taken up, are deleted.
        await page.locator('.expedition-encounter-clear button').click();
        await untilAnswered(page, EXPEDITION_POSTS.encounterClear, () => page.click(CONFIRM_YES));
        await expect(figureCards(page)).toHaveCount(0);
        const cleared = onTheRecord(dashboard);
        expect(cleared.standing).toHaveLength(0);
        expect(cleared.cleared_people_deleted).toEqual([true, true]);
    });

    test('a person removed is brought back by Undo with their character', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Person Undone'));
        await addPeople(page, 'guard', 1);
        const name = page.locator(`${PERSON} .expedition-figure-name`);
        await expect(name).toHaveCount(1);
        const called = await name.textContent();
        const character = readDjangoJson(`
import json
from expeditions.models import ExpeditionFigure
print("CHARACTER " + json.dumps(ExpeditionFigure.objects.get(expedition=${expeditionIdOf(dashboard)}).character_id))
`, 'CHARACTER');
        const deleted = () => readDjangoJson(`
import json
from characters.models import Character
print("DELETED " + json.dumps(Character.objects.get(pk=${character}).is_deleted))
`, 'DELETED');

        await page.locator(`${PERSON} form[action$="/remove/"] button`).click();
        await untilPainted(page, EXPEDITION_POSTS.figureRemove, () => page.click(CONFIRM_YES));
        await expect(name).toHaveCount(0);
        expect(deleted()).toBe(true);

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(name).toHaveText(called);
        expect(deleted()).toBe(false);
        // A whole card again, their sheet's link with it.
        await expect(page.locator(`${PERSON} a[href*="/${character}/"]`).first()).toBeVisible();
    });

    test('the canon\'s tables are rolled for a person with the dice pinned, and rolled again when asked twice', async ({ page }) => {
        test.setTimeout(120000);
        const tables = pinnedPersonTables();
        test.skip(tables === null, 'the loaded canon has no tables to roll for a person');
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Person Tables'));
        await addPeople(page, 'guard', 1);
        const person = page.locator(PERSON);
        await expect(person.locator('.expedition-person-tables')).toHaveCount(0);

        await pinDice(page, TABLES_ADDRESS, tables.first.seed);
        await untilAnswered(page, EXPEDITION_POSTS.figureTables, () => (
            person.locator('form[action$="/tables/"] button').click()
        ));
        // The page's own title, and every row the pinned dice read.
        const rolled = person.locator('.expedition-person-tables');
        await expect(rolled.locator('summary')).toHaveText(tables.title);
        const shown = rolled.locator('.expedition-person-rolls dd');
        await expect(shown).toHaveCount(textsOf(tables.first).length);
        for (const [index, text] of textsOf(tables.first).entries()) {
            await expect(shown.nth(index)).toContainText(text);
        }
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'person_tables_rolled');
        expect(onTheRecord(dashboard).standing[0].tables.rolls).toEqual(tables.first.rolls);

        // A second roll asks first, since it replaces the first.
        await page.unroute(TABLES_ADDRESS);
        await pinDice(page, TABLES_ADDRESS, tables.second.seed);
        await person.locator('form[action$="/tables/"] button').click();
        await untilAnswered(page, EXPEDITION_POSTS.figureTables, () => page.click(CONFIRM_YES));
        for (const [index, text] of textsOf(tables.second).entries()) {
            await expect(shown.nth(index)).toContainText(text);
        }
        await page.reload();
        const again = page.locator(PERSON).locator('.expedition-person-rolls dd');
        await expect(again).toHaveCount(textsOf(tables.second).length);
        expect(onTheRecord(dashboard).standing[0].tables.rolls).toEqual(tables.second.rolls);
    });

    test('a monster\'s stat block is refined by hand, the card shows it, and a refusal changes nothing', async ({ page, context }) => {
        test.setTimeout(120000);
        const subject = refineSubject();
        await loginAs(page, TEST_ADMIN);
        const dashboard = await startExpedition(page, named('E2E Refine'));
        await addBeastNamed(page, subject.name, 2);
        const card = figureCards(page).first();
        const other = figureCards(page).nth(1);
        const form = card.locator('form[action$="/refine/"]');

        // The form holds the block as it stands.
        await card.locator('details.expedition-refine summary').click();
        await expect(form.locator('input[name="stops"]')).toHaveValue(String(subject.stops));
        await expect(form.locator('fieldset.expedition-refine-attack'))
            .toHaveCount(Math.min(subject.attacks + 1, subject.maxAttacks));

        // Better hide, another tier, and one more attack in the spare row.
        const stops = subject.stops + 3;
        const spare = subject.attacks + 1;
        await form.locator('input[name="stops"]').fill(String(stops));
        await form.locator('select[name="armour_tier"]').selectOption(subject.otherTier);
        await form.locator(`input[name="attack_${spare}_name"]`).fill('Tail lash');
        await form.locator(`input[name="attack_${spare}_damage"]`).fill('1d4 and it knocks a man down');
        await form.locator(`select[name="attack_${spare}_weapon_class"]`).selectOption(subject.weaponClass);
        await untilAnswered(page, EXPEDITION_POSTS.figureRefine, () => (
            form.locator('button[type="submit"]').click()
        ));

        await expect(card.locator('dd[data-stat="stops"]')).toHaveText(String(stops));
        await expect(card.locator('dd[data-stat="armour_tier"]')).toHaveText(subject.otherTier);
        await expect(card.locator('.expedition-figure-attacks li')).toHaveCount(subject.attacks + 1);
        await expect(card.locator('.expedition-figure-attacks li').last()).toContainText('Tail lash');
        // Its packmate, the same beast, is as the bestiary has it.
        await expect(other.locator('dd[data-stat="stops"]')).toHaveText(String(subject.stops));
        const line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'figure_refined');
        // The form stays open on the new block, with a spare attack again.
        await expect(form.locator('input[name="stops"]')).toHaveValue(String(stops));
        await expect(form.locator(`input[name="attack_${spare}_name"]`)).toHaveValue('Tail lash');

        // A damage with no name: refused on this card, and nothing changes.
        const next = spare + 1;
        if (next <= subject.maxAttacks) {
            await form.locator(`input[name="attack_${next}_damage"]`).fill('2d6');
            await untilAnswered(page, EXPEDITION_POSTS.figureRefine, () => (
                form.locator('button[type="submit"]').click()
            ), { expectStatus: 400 });
            await expect(card.locator('[data-expedition-error]').first()).toBeVisible();
            await expect(other.locator('[data-expedition-error]').first()).toBeHidden();
            // What was typed is still in its box.
            await expect(form.locator(`input[name="attack_${next}_damage"]`)).toHaveValue('2d6');
        }

        await page.reload();
        await expect(figureCards(page).first().locator('dd[data-stat="stops"]')).toHaveText(String(stops));

        // The same figure refined in another tab: this page's form was drawn
        // from a block the figure no longer has, so its save is refused and
        // what was typed stays in its box.
        const elsewhere = await context.newPage();
        await elsewhere.goto(dashboard);
        const theirs = figureCards(elsewhere).first();
        await theirs.locator('details.expedition-refine summary').click();
        await theirs.locator('form[action$="/refine/"] input[name="movement"]').fill('1');
        await untilAnswered(elsewhere, EXPEDITION_POSTS.figureRefine, () => (
            theirs.locator('form[action$="/refine/"] button[type="submit"]').click()
        ));
        await elsewhere.close();
        const stale = figureCards(page).first();
        await stale.locator('details.expedition-refine summary').click();
        await stale.locator('form[action$="/refine/"] input[name="stops"]').fill(String(stops + 1));
        await untilAnswered(page, EXPEDITION_POSTS.figureRefine, () => (
            stale.locator('form[action$="/refine/"] button[type="submit"]').click()
        ), { expectStatus: 400 });
        await expect(stale.locator('[data-expedition-error]').first()).toBeVisible();
        await expect(stale.locator('form[action$="/refine/"] input[name="stops"]')).toHaveValue(String(stops + 1));

        const record = onTheRecord(dashboard);
        expect(record.kinds).toEqual(['started', 'beasts_added', 'figure_refined', 'figure_refined']);
        expect(record.standing[0].stops).toBe(stops);
        expect(record.standing[0].tier).toBe(subject.otherTier);
        expect(record.standing[0].attacks).toHaveLength(subject.attacks + 1);
        expect(record.standing[0].attacks[subject.attacks]).toEqual({
            name: 'Tail lash', damage: '1d4 and it knocks a man down', weapon_class: subject.weaponClass,
        });
        expect(record.standing[1].stops).toBe(subject.stops);
        expect(record.standing[1].attacks).toHaveLength(subject.attacks);
    });

    test('on a phone the Refine form and a person\'s card keep to the screen and a thumb can hit their controls', async ({ page }) => {
        test.setTimeout(150000);
        const subject = refineSubject();
        const tables = pinnedPersonTables();
        await loginAs(page, TEST_ADMIN);
        await startExpedition(page, named('E2E Phone People'));
        await addBeastNamed(page, subject.name, 1);
        await addPeople(page, 'guard', 1);
        if (tables !== null) {
            await untilAnswered(page, EXPEDITION_POSTS.figureTables, () => (
                page.locator(PERSON).locator('form[action$="/tables/"] button').click()
            ));
        }

        await page.setViewportSize(PHONE_SCREEN);
        await page.reload();
        await openByHand(page, BY_HAND.people);
        await page.locator('.expedition-figure details.expedition-refine summary').click();
        const controls = page.locator([
            '#expedition-people-by-hand input', '#expedition-people-by-hand button',
            '.expedition-refine-form input:visible', '.expedition-refine-form select:visible',
            '.expedition-refine-form button:visible',
            `${PERSON} button:visible`, `${PERSON} summary:visible`,
        ].join(', '));
        await inEitherFont(page, async (font) => {
            expect(await scrollsSideways(page), `the page scrolls sideways${font}`).toBe(false);
            const count = await controls.count();
            expect(count).toBeGreaterThan(18);
            for (let index = 0; index < count; index += 1) {
                await expectTouchTarget(controls.nth(index), `control ${index}${font}`);
                const box = await controls.nth(index).boundingBox();
                expect(box.x + box.width, `control ${index} ends on the screen${font}`)
                    .toBeLessThanOrEqual(PHONE_SCREEN.width);
            }
            const abilities = await page.locator('.expedition-refine-form textarea').boundingBox();
            expect(abilities.x + abilities.width, `the abilities box ends on the screen${font}`)
                .toBeLessThanOrEqual(PHONE_SCREEN.width);
        });
    });
});
