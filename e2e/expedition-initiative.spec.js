/**
 * Initiative on the adventure dashboard's combat panel (tarmar-studio #427):
 * rolled for a turn by the engine's own rule, rolled again each turn begun,
 * taken back by Undo, and rolled for a fighter who joins in the middle of a
 * turn while everyone else keeps what they rolled. Next turn puts the combat
 * workbench on the first of the order it rolls (issue #545).
 *
 * Nothing is rolled here and no number is this file's. The dice are pinned
 * (X-E2E-Dice-Seed, e2e/dice.js), and what the page lists is held to what
 * the engine gives on the same seed, asked through a Django shell
 * (expeditions.initiative.roll), and to what the server kept.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { pinDice } = require('./dice');
const { readDjangoJson } = require('./django');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWithASword, expeditionIdOf, untilPainted, chooseOnTheWorkbench, LOG_ENTRY, COMBAT, CONFIRM_YES,
    BY_HAND, openByHand,
} = require('./expedition');

const STRIP = '#expedition-initiative';
const ORDER = `${STRIP} .expedition-initiative-order li`;
const ROLL = '#expedition-roll-initiative';
const ROLL_JOINED = '#expedition-roll-joined';
/** The fact in the bar across the top of the page that says the fight's turn. */
const FACT_COMBAT = '#expedition-fact-combat';
/** A seed for the pinned dice; any whole number will do. */
const SEED = 427;

/** The order the page lists: each fighter's reference and total. */
async function listed(page) {
    const rows = page.locator(ORDER);
    const count = await rows.count();
    const order = [];
    for (let index = 0; index < count; index += 1) {
        const row = rows.nth(index);
        order.push({
            ref: await row.getAttribute('data-initiative-ref'),
            total: Number(await row.getAttribute('data-initiative-total')),
        });
    }
    return order;
}

/**
 * What the server keeps for the turn's initiative and, when a seed is given,
 * what the engine would roll for the table on it, asked before the page
 * rolls.
 */
function onTheRecord(dashboard, seed = null) {
    const id = expeditionIdOf(dashboard);
    return readDjangoJson(`
import json
from common.rolling import Roller
from expeditions import combat, initiative
from expeditions.models import Expedition

expedition = Expedition.objects.get(pk=${id})
kept = initiative.of_turn(expedition) or []
seed = ${seed === null ? 'None' : seed}
would = None
if seed is not None:
    rolled = initiative.roll(
        combat.seats_at_the_table(expedition), expedition.turn, Roller(seed), kept
    )
    would = rolled.kept[initiative.ORDER] if rolled else None
print("INITIATIVE " + json.dumps({
    "turn": expedition.turn,
    "kept": [{"ref": entry["ref"], "total": entry["total"]} for entry in kept],
    "would": [{"ref": entry["ref"], "total": entry["total"]} for entry in would or []],
}))
`, 'INITIATIVE');
}

test.describe('The adventure dashboard: initiative', () => {
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    test('rolled by the engine, rolled again each turn, undone, and rolled for one who joins', async ({ page }) => {
        test.setTimeout(180000);
        const member = uniqueName('Swordhand');
        const name = uniqueName('E2E Initiative');
        expeditionNames.push(name);
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const combat = page.locator(COMBAT);

        // None rolled: the strip says so and offers the roll.
        await expect(combat.locator(STRIP)).toHaveAttribute('data-initiative-rolled', '0');
        await expect(combat.locator(ORDER)).toHaveCount(0);

        // Rolled on pinned dice: the page lists what the engine gives on
        // them, in its order, and the button is gone.
        let record = onTheRecord(dashboard, SEED);
        expect(record.would).toHaveLength(2);
        await pinDice(page, '**/combat/roll-initiative/', SEED);
        await untilAnswered(page, EXPEDITION_POSTS.rollInitiative, () => page.click(ROLL));
        await expect(combat.locator(ORDER)).toHaveCount(2);
        expect(await listed(page)).toEqual(record.would);
        expect(onTheRecord(dashboard).kept).toEqual(record.would);
        await expect(combat.locator(ROLL)).toHaveCount(0);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'initiative_rolled');

        // Next turn rolls it again for the turn it begins.
        await untilAnswered(page, EXPEDITION_POSTS.nextTurn, () => page.click('#expedition-next-turn'));
        record = onTheRecord(dashboard);
        expect(record.turn).toBe(1);
        expect(record.kept).toHaveLength(2);
        expect(await listed(page)).toEqual(record.kept);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'initiative_rolled');

        // Undo takes back the turn's roll: the turn has none, and offers it.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(combat.locator(STRIP)).toHaveAttribute('data-initiative-rolled', '0');
        await expect(combat.locator(ROLL)).toBeVisible();
        expect(onTheRecord(dashboard).kept).toEqual([]);
        await untilAnswered(page, EXPEDITION_POSTS.rollInitiative, () => page.click(ROLL));
        const before = onTheRecord(dashboard).kept;
        expect(before).toHaveLength(2);

        // A second beast stands in the middle of the turn: it is named as
        // not rolled, and rolls alone; the others keep their totals.
        await addBeastNamed(page, beast, 1);
        await expect(combat.locator(ROLL_JOINED)).toBeVisible();
        record = onTheRecord(dashboard, SEED);
        expect(record.would).toHaveLength(3);
        await page.unroute('**/combat/roll-initiative/');
        await pinDice(page, '**/combat/roll-initiative/', SEED);
        await untilAnswered(page, EXPEDITION_POSTS.rollInitiative, () => page.click(ROLL_JOINED));
        await expect(combat.locator(ORDER)).toHaveCount(3);
        const after = await listed(page);
        expect(after).toEqual(record.would);
        for (const kept of before) {
            expect(after).toContainEqual(kept);
        }
        await expect(combat.locator(ROLL_JOINED)).toHaveCount(0);

        // The Game Master sets the last to move to a total past everyone's:
        // the engine orders them first, and Undo puts the order back.
        const last = after[after.length - 1].ref;
        // The control is folded under its line; its box holds the total of
        // whoever the list shows (issue #553).
        await openByHand(page, BY_HAND.initiative);
        const fighter = combat.locator('#expedition-initiative-fighter');
        const total = combat.locator('#expedition-initiative-total');
        for (const { ref, total: theirs } of after) {
            await fighter.selectOption(ref);
            await expect(total).toHaveValue(String(theirs));
        }
        // Set to what it is: said beside the button, and no line written.
        await untilAnswered(page, EXPEDITION_POSTS.setInitiative, () => page.click('#expedition-set-initiative'));
        await expect(combat.locator(`${BY_HAND.initiative} [data-expedition-unchanged]`)).toBeVisible();
        await expect(page.locator(LOG_ENTRY).first()).not.toHaveAttribute('data-event-kind', 'initiative_set');
        await fighter.selectOption(last);
        await total.fill('50');
        await untilAnswered(page, EXPEDITION_POSTS.setInitiative, () => page.click('#expedition-set-initiative'));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'initiative_set');
        await expect(combat.locator(ORDER).first()).toHaveAttribute('data-initiative-ref', last);
        await expect(combat.locator(ORDER).first()).toHaveAttribute('data-initiative-total', '50');
        expect(onTheRecord(dashboard).kept[0]).toEqual({ ref: last, total: 50 });
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        expect(await listed(page)).toEqual(after);
        // Still open after both redraws, and the box holds the total put back.
        await fighter.selectOption(last);
        await expect(total).toBeVisible();
        await expect(total).toHaveValue(String(after[after.length - 1].total));
    });

    test('Next turn puts the workbench on the first of the new order, nothing chosen for them (#545)', async ({ page }) => {
        test.setTimeout(150000);
        const member = uniqueName('Swordhand');
        const name = uniqueName('E2E First To Act');
        expeditionNames.push(name);
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const combat = page.locator(COMBAT);
        const actor = combat.locator('#expedition-workbench-actor');
        const target = combat.locator('#expedition-workbench-target');
        const nextTurn = () => untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click('#expedition-next-turn'));

        // Each of the two in turn is left on the workbench with a target, an
        // option and a response chosen, whoever the dice put first: either
        // way the new turn is on its own first, and nothing is chosen.
        await nextTurn();
        const [first, second] = (await listed(page)).map((entry) => entry.ref);
        for (const [left, other] of [[first, second], [second, first]]) {
            await chooseOnTheWorkbench(page, { actor: left, target: other });
            await expect(target).toHaveValue(other);
            await nextTurn();
            await expect(actor).toHaveValue((await listed(page))[0].ref);
            await expect(target).toHaveValue('');
            await expect(target).toBeEnabled();
            await expect(combat.locator('#expedition-workbench-options input[name="letter"]')).toHaveCount(0);
        }

        // The roll taken back, and rolled again: the workbench stays where
        // it is, and takes a choice from the page as drawn.
        const chosen = await actor.inputValue();
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(combat.locator(STRIP)).toHaveAttribute('data-initiative-rolled', '0');
        await expect(actor).toHaveValue(chosen);
        await untilPainted(page, EXPEDITION_POSTS.rollInitiative, () => page.click(ROLL));
        await expect(actor).toHaveValue(chosen);
        const other = chosen === first ? second : first;
        await chooseOnTheWorkbench(page, { actor: chosen, target: other });
        await expect(target).toHaveValue(other);
    });

    test('the bar shows the fight from its first initiative, at turn 0, until it is undone or ended (#540)', async ({ page }) => {
        test.setTimeout(90000);
        const member = uniqueName('Swordhand');
        const name = uniqueName('E2E Turn Nought');
        expeditionNames.push(name);
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const fact = page.locator(FACT_COMBAT);
        const rolled = async () => {
            await untilPainted(page, EXPEDITION_POSTS.rollInitiative, () => page.click(ROLL));
            await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '0');
            await expect(fact).toHaveAttribute('data-turn', '0');
            await expect(fact).toBeVisible();
        };

        // Figures standing are no fight yet; the first roll is one.
        await expect(fact).toHaveCount(0);
        await rolled();

        // Undone, it is none again.
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(fact).toHaveCount(0);

        // Rolled again, and still there when the page is loaded again.
        await rolled();
        await page.reload();
        await expect(fact).toHaveAttribute('data-turn', '0');

        // Ended before its first turn: gone, though the turn is 0 as it was.
        await page.click('#expedition-end-combat');
        await untilPainted(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await expect(fact).toHaveCount(0);
        await page.reload();
        await expect(fact).toHaveCount(0);
    });
});
