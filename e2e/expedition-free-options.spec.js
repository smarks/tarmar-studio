/**
 * How a fighter stands, and a weapon made ready again, on the adventure
 * dashboard: chosen on the combat workbench and in no other place (issue
 * #597). A fighter's card says what is so and has nothing to press. Defend,
 * Dodge and Stand up are the rules' own and take the action. Letting go of a
 * stance takes none, and stands among the fighter's own options; Goes down and
 * Ready to shoot again take none either, and stand apart as the Game Master's
 * call. One who has acted is offered only what takes none.
 *
 * A crossbow made ready again is in expedition-shots.spec.js.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, scrollsSideways, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { PHONE_SCREEN, LAPTOP_SCREEN, inEitherFont, expectTouchTarget } = require('./phone-layout');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed, armWithASword,
    onTheRecord, disabledControls, COMBAT, WORKBENCH, FIGHTER_CARD, LOG_ENTRY, NEXT_TURN, TURN_OVER, TURN_OVER_CHANGE,
    ACTION, ACTION_ACCEPT, partyCards, othersCards, fighterRef, chooseOnTheWorkbench, chooseAndPaint, untilPainted,
    optionOf, doOnTheWorkbench, engageAndBeginTheNextTurn, beginNextTurn, openFold,
} = require('./expedition');

const ACTOR = '#expedition-workbench-actor';
const ACTED = '#expedition-workbench-acted';
const OPTIONS = '#expedition-workbench-options';
const CALLS = '#expedition-workbench-calls';
const HEADING = '#expedition-workbench-heading';

test.describe('How a fighter stands is chosen on the workbench', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /** An armed member and a beast, engaged, in a turn neither has acted in. */
    async function engaged(page, prefix) {
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        await engageAndBeginTheNextTurn(page, dashboard, { actor: beastRef, target: memberRef });
        const { nobody, sends } = onTheRecord(dashboard);
        return {
            dashboard, memberRef, beastRef, nobody, sends,
            bench: page.locator(`${COMBAT} ${WORKBENCH}`),
            chips: page.locator(`${COMBAT} [data-fighter="${memberRef}"] .expedition-chip`),
        };
    }

    /** How a fighter's turn stands, by the list for initiative. */
    const markOf = (page, ref) => page.locator(`${COMBAT} [data-initiative-ref="${ref}"] [data-turn-mark]`);

    /** No card, the party's or a monster's, has anything on it to press. */
    async function expectBareCards(page) {
        await expect(page.locator(`${COMBAT} ${FIGHTER_CARD}`)).toHaveCount(2);
        await expect(page.locator(`${COMBAT} ${FIGHTER_CARD}`).locator('form, button, input, select, summary')).toHaveCount(0);
    }

    for (const [screen, size] of [['a laptop', LAPTOP_SCREEN], ['a phone', PHONE_SCREEN]]) {
        test(`each is chosen on ${screen}, and only what takes no action leaves the turn where it was`, async ({ page }) => {
            test.setTimeout(240000);
            await page.setViewportSize(size);
            const table = await engaged(page, 'E2E Stands');
            const {
                dashboard, memberRef, beastRef, nobody, sends, bench, chips,
            } = table;
            await expectBareCards(page);

            // Defend is theirs, Goes down the Game Master's, and nothing is
            // listed that would do nothing.
            await chooseOnTheWorkbench(page, { actor: memberRef, target: nobody, letter: null });
            await expect(bench.locator(`${OPTIONS} input[value="${sends.defend}"]`)).toHaveCount(1);
            await expect(bench.locator(`${CALLS} input`)).toHaveCount(1);
            await expect(bench.locator(`${CALLS} input[value="${sends.goDown}"]`)).toHaveCount(1);
            for (const not of ['stopDefending', 'stopDodging', 'dodge', 'standUp', 'readyAgain']) {
                await expect(optionOf(page, sends[not]), not).toHaveCount(0);
            }
            await inEitherFont(page, async (font) => {
                expect(await scrollsSideways(page), `scrolls sideways${font}`).toBe(false);
                if (size === PHONE_SCREEN) await expectTouchTarget(bench.locator(`${CALLS} label`), `Goes down${font}`);
            });

            // Defend takes the action, and the turn passes to the beast.
            await doOnTheWorkbench(page, dashboard, memberRef, 'defend');
            await expect(chips).toHaveCount(1);
            await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acted');
            await expect(bench.locator(ACTOR)).toHaveValue(beastRef);
            await expectBareCards(page);

            // Chosen again, they are offered only what takes no action, and
            // the panel has Accept and nothing else.
            await chooseOnTheWorkbench(page, { actor: memberRef, target: nobody, letter: null });
            await expect(bench.locator(ACTED)).toHaveText(/\S/);
            await expect(bench.locator('input[name="letter"]')).toHaveCount(2);
            await expect(bench.locator(ACTION)).toHaveCount(0);
            await chooseAndPaint(page, () => bench.locator(`${OPTIONS} input[value="${sends.stopDefending}"]`).check());
            await expect(bench.locator(`${ACTION} [data-focus-key]`)).toHaveCount(1);
            await expect(bench.locator(ACTION_ACCEPT)).toBeEnabled();
            expect(await disabledControls(page)).toEqual([]);

            // Accepted by the keyboard: the stance is gone, the action stays
            // spent, the same fighter is chosen, and the focus is on the page.
            const lines = await page.locator(LOG_ENTRY).count();
            await untilPainted(page, EXPEDITION_POSTS.actionAccept, () => bench.locator(ACTION_ACCEPT).press('Enter'));
            await expect(chips).toHaveCount(0);
            await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acted');
            await expect(bench.locator(ACTOR)).toHaveValue(memberRef);
            await expect(page.locator(HEADING)).toBeFocused();
            await expect(page.locator(LOG_ENTRY)).toHaveCount(lines + 1);
            await expect(optionOf(page, sends.stopDefending)).toHaveCount(0);

            // Undo gives the stance back.
            await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
            await expect(chips).toHaveCount(1);
            await expect(markOf(page, beastRef)).toHaveCount(0);

            // The Game Master puts the beast down, whose turn it still is;
            // down, it may stand up, which takes its action.
            const beastChips = othersCards(page).first().locator('.expedition-chip');
            await doOnTheWorkbench(page, dashboard, beastRef, 'goDown');
            await expect(beastChips).toHaveCount(1);
            await expect(bench.locator(ACTOR)).toHaveValue(beastRef);
            await expect(markOf(page, beastRef)).toHaveAttribute('data-turn-mark', 'acting');
            await expect(bench.locator(`${CALLS} input`)).toHaveCount(0);
            await doOnTheWorkbench(page, dashboard, beastRef, 'standUp');
            await expect(beastChips).toHaveCount(0);
            await expect(markOf(page, beastRef)).toHaveAttribute('data-turn-mark', 'acted');
            await expectBareCards(page);
        });
    }

    test('Dodge is offered to one who is not engaged, and let go of the same way', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, memberRef, sends, chips } = await engaged(page, 'E2E Dodges');
        await page.click('#expedition-end-combat');
        await untilPainted(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await doOnTheWorkbench(page, dashboard, memberRef, 'dodge');
        await expect(chips).toHaveCount(1);
        await doOnTheWorkbench(page, dashboard, memberRef, 'stopDodging');
        await expect(chips).toHaveCount(0);
        await expect(optionOf(page, sends.stopDodging)).toHaveCount(0);
        await expect(optionOf(page, sends.dodge)).toHaveCount(0);
    });

    test('once the turn is over they are in a fold, which stays open, and the turn stays over', async ({ page }) => {
        test.setTimeout(150000);
        const {
            dashboard, memberRef, beastRef, nobody, sends, bench, chips,
        } = await engaged(page, 'E2E Stands turn over');
        await doOnTheWorkbench(page, dashboard, memberRef, 'defend');
        await doOnTheWorkbench(page, dashboard, beastRef, 'defend');
        await expect(bench.locator(TURN_OVER)).toBeVisible();
        const fold = page.locator(TURN_OVER_CHANGE);
        await expect(fold).not.toHaveAttribute('open');
        await expect(bench.locator(ACTOR)).toBeHidden();

        await openFold(fold);
        await chooseOnTheWorkbench(page, { actor: memberRef, target: nobody, letter: sends.stopDefending });
        await expect(fold).toHaveAttribute('open', '');
        await untilPainted(page, EXPEDITION_POSTS.actionAccept, () => page.click(ACTION_ACCEPT));
        await expect(chips).toHaveCount(0);
        await expect(fold).toHaveAttribute('open', '');
        await expect(bench.locator(TURN_OVER)).toBeVisible();
        await expect(page.locator(NEXT_TURN)).toBeEnabled();
        await expect(bench.locator(ACTOR)).toHaveValue(memberRef);
        await beginNextTurn(page);
        await expect(bench.locator(TURN_OVER)).toHaveCount(0);
    });
});
