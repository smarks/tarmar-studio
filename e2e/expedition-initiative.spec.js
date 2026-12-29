/**
 * Initiative on the adventure dashboard's combat panel (tarmar-studio #427):
 * ordered for a turn by the engine's own rule, rolled again each turn begun,
 * taken back by Undo, and rolled for a fighter who joins in the middle of a
 * turn while everyone else keeps what they rolled. Once the turn's rolls are
 * accepted the combat workbench is on the first of the order (issue #545).
 * The rolls waiting to be accepted, one by one, are
 * expedition-roll-initiative.spec.js's.
 *
 * Nothing is rolled here. The dice are pinned (X-E2E-Dice-Seed,
 * e2e/dice.js), and what the page lists is held to what the engine gives on
 * the same seed or the same numbers, asked through a Django shell
 * (expeditions.initiative.accepted), and to what the server kept.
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
    EXPEDITION_POSTS, startExpedition, throwOtherNumbers, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWithASword, expeditionIdOf, untilPainted, chooseOnTheWorkbench, LOG_ENTRY, COMBAT, CONFIRM_YES,
    BY_HAND, openByHand, INITIATIVE_ROW, openOthersInitiative, WORKBENCH_WAITS, initiativeRow, initiativeWaiting,
    acceptEveryInitiative, nextTurnAndItsInitiative,
    beginNextTurn,
} = require('./expedition');

const STRIP = '#expedition-initiative';
const ORDER = `${STRIP} .expedition-initiative-order li[data-initiative-total]`;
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
 * What the server keeps for the turn's initiative and, asked before the rolls
 * waiting are accepted, the order the engine would give with them in it: each
 * at the number given for its fighter, or, given a seed, at what the site's
 * dice throw on it (`thrown`).
 * @param {string} dashboard
 * @param {{seed?: number, numbers?: Object<string, number>}} [waiting]
 */
function onTheRecord(dashboard, { seed = null, numbers = {} } = {}) {
    const id = expeditionIdOf(dashboard);
    return readDjangoJson(`
import json
from common.rolling import Roller
from expeditions import combat, initiative
from expeditions.dice import HeldDie
from expeditions.models import Expedition
from expeditions.services import live_fights

expedition = Expedition.objects.get(pk=${id})
fights = live_fights(expedition)
kept = initiative.of_turn(expedition) or []
seed = ${seed === null ? 'None' : seed}
numbers = json.loads('${JSON.stringify(numbers)}')
seats = combat.seats_at_the_table(expedition)
if seed is not None:
    roller = Roller(seed)
    numbers = {
        one.ref: roller.roll(one.owed.dice, purpose=one.owed.purpose).total
        for one in initiative.owing(seats, kept, fights)
    }
would = None
if numbers:
    dice = {ref: HeldDie(number) for ref, number in numbers.items()}
    rolled, _answers = initiative.accepted(seats, expedition.turn, dice, kept, fights)
    would = rolled.kept[initiative.ORDER]
print("INITIATIVE " + json.dumps({
    "turn": expedition.turn,
    "thrown": numbers,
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

        // None accepted: no order, and a roll waiting for each fighter.
        await expect(combat.locator(STRIP)).toHaveAttribute('data-initiative-rolled', '0');
        await expect(combat.locator(ORDER)).toHaveCount(0);
        await expect(combat.locator(INITIATIVE_ROW)).toHaveCount(2);

        // Accepted: the page lists what the engine gives on the numbers the
        // rolls showed, in its order, and none is waiting.
        let record = onTheRecord(dashboard, { numbers: await initiativeWaiting(page) });
        expect(record.would).toHaveLength(2);
        await acceptEveryInitiative(page);
        await expect(combat.locator(ORDER)).toHaveCount(2);
        expect(await listed(page)).toEqual(record.would);
        expect(onTheRecord(dashboard).kept).toEqual(record.would);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'initiative_rolled');

        // Next turn throws again for the turn it begins, on pinned dice: what
        // waits is what the site's dice throw on that seed, and once accepted
        // the order is the engine's on them.
        await pinDice(page, '**/combat/end-turn/', SEED);
        await beginNextTurn(page);
        await expect(combat.locator(ORDER)).toHaveCount(0);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'turn');
        record = onTheRecord(dashboard, { seed: SEED });
        expect(record.turn).toBe(1);
        expect(record.kept).toEqual([]);
        expect(await initiativeWaiting(page)).toEqual(record.thrown);
        await acceptEveryInitiative(page);
        expect(await listed(page)).toEqual(record.would);
        expect(onTheRecord(dashboard).kept).toEqual(record.would);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'initiative_rolled');

        // Undo takes back the turn's rolls: the turn has none, and each
        // fighter has one waiting again.
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(combat.locator(STRIP)).toHaveAttribute('data-initiative-rolled', '0');
        await expect(combat.locator(INITIATIVE_ROW)).toHaveCount(2);
        expect(onTheRecord(dashboard).kept).toEqual([]);
        await acceptEveryInitiative(page);
        const before = onTheRecord(dashboard).kept;
        expect(before).toHaveLength(2);

        // A second beast stands in the middle of the turn: its roll alone
        // waits, under the order, since a roll was undone in this turn
        // (issue #596); the others keep their totals.
        await throwOtherNumbers(page);
        await addBeastNamed(page, beast, 1);
        await expect(combat.locator(INITIATIVE_ROW)).toHaveCount(1);
        expect(await listed(page)).toEqual(before);
        record = onTheRecord(dashboard, { numbers: await initiativeWaiting(page) });
        expect(record.would).toHaveLength(3);
        await acceptEveryInitiative(page);
        await expect(combat.locator(ORDER)).toHaveCount(3);
        const after = await listed(page);
        expect(after).toEqual(record.would);
        for (const kept of before) {
            expect(after).toContainEqual(kept);
        }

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

        // Each of the two in turn is left on the workbench with a target, an
        // option and a response chosen, whoever the dice put first: either
        // way the new turn is on its own first, and nothing is chosen.
        await nextTurnAndItsInitiative(page);
        const [first, second] = (await listed(page)).map((entry) => entry.ref);
        for (const [left, other] of [[first, second], [second, first]]) {
            await chooseOnTheWorkbench(page, { actor: left, target: other });
            await expect(target).toHaveValue(other);
            await nextTurnAndItsInitiative(page);
            await expect(actor).toHaveValue((await listed(page))[0].ref);
            await expect(target).toHaveValue('');
            await expect(target).toBeEnabled();
            await expect(combat.locator('#expedition-workbench-options input[name="letter"]')).toHaveCount(0);
        }

        // The rolls taken back: who moves first is open again, and the
        // workbench goes to the first of the rolls accepted next, though it
        // is another.
        const was = await actor.inputValue();
        const now = was === first ? second : first;
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(combat.locator(STRIP)).toHaveAttribute('data-initiative-rolled', '0');
        await expect(actor).toHaveValue('');
        await expect(combat.locator(WORKBENCH_WAITS)).toBeVisible();
        await openOthersInitiative(page);
        await page.fill(`${initiativeRow(was)}-total`, '1');
        await page.fill(`${initiativeRow(now)}-total`, '6');
        await acceptEveryInitiative(page);
        expect((await listed(page))[0].ref).toBe(now);
        await expect(actor).toHaveValue(now);

        // One the Game Master chose stays, the rolls taken back and accepted
        // again: the workbench takes a choice from the page as drawn.
        await chooseOnTheWorkbench(page, { actor: was, target: now });
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(combat.locator(STRIP)).toHaveAttribute('data-initiative-rolled', '0');
        await expect(actor).toHaveValue(was);
        await acceptEveryInitiative(page);
        await expect(actor).toHaveValue(was);
        await chooseOnTheWorkbench(page, { actor: was, target: now });
        await expect(target).toHaveValue(now);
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
            await acceptEveryInitiative(page);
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
