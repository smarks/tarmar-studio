/**
 * On the adventure dashboard a control is there only while using it would do
 * something (#582): one that would be refused or do nothing is left out, not
 * grayed. This walks the dashboard from an expedition with nobody in it to a
 * fight that is over, and at each step looks for a control that is there and
 * disabled. The one exception is the dice of an attack being set up, which
 * keep their place, gray, and say what to choose next.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const {
    BY_HAND, COMBAT, CONFIRM_YES, EXPEDITION_POSTS, INITIATIVE_ROLLS, NEXT_TURN, TURN_OVER, WORKBENCH, WORKBENCH_LINE,
    WORKBENCH_ROLL, WORKBENCH_ROLL_THROWN, WORKBENCH_ROLL_WAITING,
    acceptEveryInitiative, addBeastNamed, addMember, armWith, armWithASword, chooseAndPaint, chooseOnTheWorkbench,
    chooseThePricedAttack, deleteBattlesNamed, deleteExpeditionsNamed, disabledControls, fighterRef, inTheDatabase,
    onALiveBoard, openByHand, othersCards, partyCards, setFatigue, setMonsterBody, startExpedition, stateOnTheWorkbench, untilPainted,
} = require('./expedition');

const ACTOR = '#expedition-workbench-actor';
const TARGET = '#expedition-workbench-target';
const UNDO = '#expedition-undo';
const END_COMBAT = '#expedition-end-combat';

test.describe('The adventure dashboard: no control that cannot be used', () => {
    const expeditionNames = [];
    const battleNames = [];

    test.afterEach(() => {
        expeditionNames.splice(0).forEach(deleteExpeditionsNamed);
        battleNames.splice(0).forEach(deleteBattlesNamed);
    });

    /** Start an expedition, deleted when the test is over. */
    async function started(page, prefix) {
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        return startExpedition(page, name);
    }

    /** No control is there and disabled, in the state named. */
    async function noneDisabled(page, state) {
        expect(await disabledControls(page), state).toEqual([]);
    }

    test('with nobody in it, with no terrain, and as its boxes are typed in', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        const dashboard = await started(page, 'E2E Nothing Disabled');
        await expect(page.locator('#expedition-workbench-nobody')).toBeVisible();
        await expect(page.locator(UNDO)).toHaveCount(0);
        await noneDisabled(page, 'an expedition with nobody in it and nothing to undo');

        // What looks for them finds one, in a shut fold too.
        const set = page.locator('#expedition-days-set');
        await set.evaluate((button) => button.removeAttribute('hidden'));
        expect(await disabledControls(page)).toEqual([expect.stringContaining('expedition-days-set')]);
        await page.reload();

        inTheDatabase(`
from expeditions.models import Expedition
Expedition.objects.filter(pk=${Number(dashboard.match(/(\d+)\/$/)[1])}).update(terrain="")
print("{}")
`);
        await page.reload();
        await expect(page.locator('#expedition-days-more')).toHaveCount(0);
        await noneDisabled(page, 'no terrain');

        for (const [form, field, wrong] of [
            [BY_HAND.beastByName, 'beast', 'No Such Beast Anywhere'],
            [BY_HAND.beastAtRandom, 'count', '0'],
            [BY_HAND.daysCount, 'days', '-1'],
        ]) {
            await openByHand(page, form);
            const box = page.locator(form).locator(`input[name="${field}"]`);
            const before = await box.boundingBox();
            await box.fill(wrong);
            await expect(page.locator(form).locator('button[type="submit"]')).toBeHidden();
            await expect(box).toHaveAccessibleDescription(/\S/);
            await expect(box).toBeFocused();
            const after = await box.boundingBox();
            expect([after.x, after.width], `${field} keeps its place`).toEqual([before.x, before.width]);
            await noneDisabled(page, `${field} typed wrong`);
        }
    });

    test('at every stage of a fight, from the party alone to the combat over', async ({ page }) => {
        test.setTimeout(240000);
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const dashboard = await started(page, 'E2E Fight Undisabled');
        await addMember(page, member);
        await noneDisabled(page, 'the party alone');

        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const bench = page.locator(`${COMBAT} ${WORKBENCH}`);
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        await expect(bench.locator(TARGET)).toHaveCount(0);
        await noneDisabled(page, 'initiative owed');
        await page.locator(`${INITIATIVE_ROLLS} input[name="total"]`).first().fill('99');
        await expect(page.locator(`${INITIATIVE_ROLLS}-accept-all`)).toBeHidden();
        await noneDisabled(page, 'a roll that cannot be');
        await page.reload();
        await acceptEveryInitiative(page);

        // The attack, a choice at a time.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(''));
        await noneDisabled(page, 'no actor');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        await noneDisabled(page, 'an actor');
        await chooseOnTheWorkbench(page, { actor: beastRef, target: memberRef, letter: null });
        await noneDisabled(page, 'a target');
        await chooseAndPaint(page, () => bench.locator('[data-option-attack] input').first().check());
        await expect(bench.locator(WORKBENCH_ROLL_WAITING)).toBeVisible();
        await expect(bench.locator(`${WORKBENCH_ROLL}-accept`)).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-resolve')).toHaveCount(0);
        await noneDisabled(page, 'the dice waiting for a response');
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await expect(bench.locator(WORKBENCH_ROLL_THROWN)).toBeVisible();
        await noneDisabled(page, 'everything chosen');
        await page.locator(`${WORKBENCH_ROLL}-total`).fill('99');
        await expect(bench.locator(`${WORKBENCH_ROLL}-accept`)).toBeHidden();
        await noneDisabled(page, 'a number the die cannot show');

        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a total that misses without a natural 1').toBeGreaterThan(2);
        await stateOnTheWorkbench(page, face);
        await expect(bench.locator('#expedition-workbench-held')).toBeVisible();
        await noneDisabled(page, 'dice held');

        // The beast felled, the dice held for it go no further: what is left
        // is to start over. Then the member has nobody to attack, and Undo
        // stands the beast up again.
        await setMonsterBody(page, -99);
        await expect(bench.locator('#expedition-workbench-dice-why-not')).toBeVisible();
        await expect(bench.locator('#expedition-workbench-responses-why-not')).toHaveCount(0);
        await noneDisabled(page, 'dice held for one who has fallen');
        await untilPainted(page, EXPEDITION_POSTS.startOver, () => bench.locator('#expedition-workbench-start-over').click());
        await noneDisabled(page, 'the dice let go');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await expect(bench.locator(`${TARGET} option:not([value=""])`)).toHaveCount(1);
        await expect(bench.locator(WORKBENCH_ROLL_WAITING)).toHaveCount(0);
        await expect(page.locator('#expedition-end-turn')).toBeVisible();
        await noneDisabled(page, 'the last enemy down');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(UNDO));
        await expect(bench.locator(`${TARGET} option[value="${beastRef}"]`)).toHaveCount(1);
        await noneDisabled(page, 'an undo');

        // A whole turn of misses: the beast's, then the member's.
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await stateOnTheWorkbench(page, face - 1);
        await noneDisabled(page, 'one has acted');
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await stateOnTheWorkbench(page, Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face')) - 1);
        await expect(bench.locator(TURN_OVER)).toBeVisible();
        await expect(page.locator(`${COMBAT} [data-focus-key^="select-"]`)).toHaveCount(0);
        await noneDisabled(page, 'the turn over');

        // The next: who is set against whom is there to choose again, and
        // takes the keyboard to the workbench with it.
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
        await acceptEveryInitiative(page);
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(''));
        const select = page.locator(`${COMBAT} [data-focus-key^="select-"]`).first();
        await chooseAndPaint(page, () => select.press('Enter'));
        await expect(bench.locator('#expedition-workbench-heading')).toBeFocused();
        await expect(bench.locator(TARGET)).not.toHaveValue('');
        await noneDisabled(page, 'a pairing selected');

        // The member taken by a battle: in neither list, the battle named
        // beside them, and the Undo that would write to them gone.
        await setFatigue(page, member, 1);
        const battleName = uniqueName('E2E Weir');
        battleNames.push(battleName);
        onALiveBoard(member, battleName);
        await page.reload();
        await expect(bench.locator(`${ACTOR} option[value="${memberRef}"]`)).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-in-battle')).toContainText(battleName);
        await expect(page.locator(UNDO)).toHaveCount(0);
        await expect(page.locator('#expedition-undo-stopped')).toBeVisible();
        await noneDisabled(page, 'a fighter held by a battle');
        deleteBattlesNamed(battleName);

        // Free again, with a bow: a shot, which there is no Defend against.
        armWith(member, 'longbow');
        await page.reload();
        await chooseOnTheWorkbench(page, { actor: memberRef, target: beastRef, range: '5', letter: null });
        await chooseAndPaint(page, () => bench.locator('[data-option-attack] input').first().check());
        await expect(bench.locator('[data-response="none"]')).toBeVisible();
        await expect(bench.locator('[data-response="defending"]')).toHaveCount(0);
        await noneDisabled(page, 'a shot at range');

        await page.click(END_COMBAT);
        await untilPainted(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await expect(page.locator(END_COMBAT)).toHaveCount(0);
        await noneDisabled(page, 'the combat over');
    });
});
