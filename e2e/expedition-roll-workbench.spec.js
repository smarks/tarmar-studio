/**
 * A roll the combat workbench asks for (issue #561): thrown as it falls due
 * and shown before it counts. Roll throws it again; the number may be typed
 * over; what the number in the box comes to is said beneath as it changes;
 * Accept takes it, the last die writing the action, and "Accept, roll the
 * rest" takes it and rolls the rest of the blow.
 *
 * The number that hits is the server's, on the workbench's own line, and the
 * words are the ones the server sent with the roll: none is written here
 * (config/expeditions.toml). Dice whose faces a test depends on are pinned.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter,
} = require('./fixtures');
const { pinDice } = require('./dice');
const { uniqueName } = require('./unique-name');
const {
    PHONE_SCREEN, TABLET_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, startExpedition, throwOtherNumbers, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWithASword, onTheRecord, COMBAT, WORKBENCH_ROLL, WORKBENCH_LINE, WORKBENCH_LAST_BLOW,
    SEED_OF_A_NATURAL_20, SEED_OF_A_NATURAL_1, partyCards, othersCards, fighterRef,
    chooseThePricedAttack, stateOnTheWorkbench, acceptAll, asksFor, untilPainted,
    DOUBLE_PRESS_DAY, acceptWithADoublePress, tabWhileAnAcceptIsAwaited,
    WORKBENCH_ROLL_THROWN,
} = require('./expedition');

const TOTAL = `${WORKBENCH_ROLL}-total`;
const AGAIN = `${WORKBENCH_ROLL}-again`;
const ACCEPT = `${WORKBENCH_ROLL}-accept`;
const ACCEPT_ALL = `${WORKBENCH_ROLL}-accept-all`;
const VERDICT = `${WORKBENCH_ROLL}-verdict`;
const HEADING = '#expedition-workbench-heading';
const START_OVER = '#expedition-workbench-start-over';

test.describe('A roll the combat workbench asks for', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /**
     * An armed member's blow at a beast chosen, its d20 waiting.
     * @returns {Promise<{dashboard: string, bench: import('@playwright/test').Locator, face: number}>}
     *     face: the lowest number that hits.
     */
    async function aBlowChosen(page, prefix) {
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
        const bench = await chooseThePricedAttack(page, dashboard, {
            actor: await fighterRef(partyCards(page).first()),
            target: await fighterRef(othersCards(page).first()),
        });
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a number that misses without a natural 1').toBeGreaterThan(2);
        expect(face, 'a number that hits short of a natural 20').toBeLessThan(20);
        return { dashboard, bench, face };
    }

    /** What the server says a number comes to: its words, sent with the roll. */
    async function wordsFor(page, total) {
        const bands = JSON.parse(await page.locator(`${COMBAT} ${WORKBENCH_ROLL}`).getAttribute('data-bands'));
        return bands.find(([lowest, highest]) => total >= lowest && total <= highest)[2];
    }

    /** Press Roll with the site's dice pinned to a seed. */
    async function rollAgain(page, seed) {
        const again = `**${EXPEDITION_POSTS.workbenchRoll}`;
        await page.unroute(again);
        await pinDice(page, again, seed);
        await untilPainted(page, EXPEDITION_POSTS.workbenchRoll, () => page.locator(AGAIN).click());
    }

    test('the number stays through a reload, Roll changes it, and what is typed is said to hit or to miss', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Roll element');
        const total = bench.locator(TOTAL);
        const verdict = bench.locator(VERDICT);

        // Thrown already, and the same number after a reload: nothing is
        // held or written for it.
        const thrown = await total.inputValue();
        expect(Number(thrown)).toBeGreaterThanOrEqual(1);
        await expect(verdict).toHaveText(await wordsFor(page, Number(thrown)));
        await throwOtherNumbers(page);
        await page.reload();
        await expect(total).toHaveValue(thrown);
        await expect(verdict).toHaveText(await wordsFor(page, Number(thrown)));
        expect(onTheRecord(dashboard)).toMatchObject({ pairings: 0, actions: 0 });

        // Roll: another throw in its place, still nothing written.
        await rollAgain(page, SEED_OF_A_NATURAL_20);
        await expect(total).toHaveValue('20');
        await rollAgain(page, SEED_OF_A_NATURAL_1);
        await expect(total).toHaveValue('1');
        await expect(verdict).toHaveText(await wordsFor(page, 1));
        expect(onTheRecord(dashboard)).toMatchObject({ pairings: 0, actions: 0 });

        // Typed over: the number that hits, and the one below it.
        const [hits, misses] = [await wordsFor(page, face), await wordsFor(page, face - 1)];
        expect(hits).not.toBe(misses);
        await total.fill(String(face));
        await expect(verdict).toHaveText(hits);
        await total.fill(String(face - 1));
        await expect(verdict).toHaveText(misses);
        await expect(bench.locator(ACCEPT)).toBeEnabled();
        await expect(bench.locator(ACCEPT_ALL)).toBeEnabled();
    });

    test('a box emptied goes to 0, which cannot be accepted, and says why', async ({ page }) => {
        test.setTimeout(120000);
        const { bench } = await aBlowChosen(page, 'E2E Roll emptied');
        const total = bench.locator(TOTAL);
        const why = await bench.locator(WORKBENCH_ROLL).getAttribute('data-cannot-show');
        expect(why).not.toBe('');
        await total.fill('');
        // no answer awaited: a number typed is sent by Accept alone
        await total.blur();
        await expect(total).toHaveValue('0');
        for (const wrong of ['0', '21', '-1']) {
            await total.fill(wrong);
            await expect(bench.locator(VERDICT)).toHaveText(why);
            await expect(bench.locator(ACCEPT)).toBeDisabled();
            await expect(bench.locator(ACCEPT_ALL)).toBeDisabled();
        }
        // Rolling is still there, and so is typing a number it can show.
        await expect(bench.locator(AGAIN)).toBeEnabled();
        await total.fill('20');
        await expect(bench.locator(VERDICT)).toHaveText(await wordsFor(page, 20));
        await expect(bench.locator(ACCEPT)).toBeEnabled();
    });

    test('a tab the roll has left behind is refused, and drawn as it now stands', async ({ page, context }) => {
        test.setTimeout(120000);
        const { dashboard } = await aBlowChosen(page, 'E2E Roll two tabs');
        const other = await context.newPage();
        await throwOtherNumbers(other);
        await other.goto(dashboard);
        await expect(other.locator(TOTAL)).toHaveValue(await page.locator(TOTAL).inputValue());

        await rollAgain(page, SEED_OF_A_NATURAL_20);
        await untilPainted(other, EXPEDITION_POSTS.workbenchState, () => other.locator(ACCEPT).click(), { expectStatus: 409 });
        await expect(other.locator(TOTAL)).toHaveValue('20');
        await expect(other.locator(`${COMBAT} [data-expedition-error]:visible`)).toHaveCount(1);
        expect(onTheRecord(dashboard)).toMatchObject({ pairings: 0, actions: 0 });
        await other.close();
    });

    test('a natural 20 asks for its confirm and then the damage, each die held as it is accepted', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench } = await aBlowChosen(page, 'E2E Roll natural 20');
        await rollAgain(page, SEED_OF_A_NATURAL_20);
        await untilPainted(page, EXPEDITION_POSTS.workbenchState, () => bench.locator(ACCEPT).click());
        await asksFor(page, 'confirm', '1d20');
        expect(onTheRecord(dashboard)).toMatchObject({ held: [[20]], actions: 0 });

        // The confirm passes or fails too; the damage does neither, and says
        // what the number comes to instead.
        await expect(bench.locator(VERDICT)).toHaveText(
            await wordsFor(page, Number(await bench.locator(TOTAL).inputValue())),
        );
        await stateOnTheWorkbench(page, 2);
        await asksFor(page, 'damage');
        const least = Number(await bench.locator(TOTAL).getAttribute('min'));
        await bench.locator(TOTAL).fill(String(least));
        await expect(bench.locator(VERDICT)).toHaveText(await wordsFor(page, least));
        expect(await wordsFor(page, least)).not.toBe(await wordsFor(page, least + 1));
    });

    test('a natural 1 asks for its fumble, and the last die accepted writes the action with how it was rolled', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench } = await aBlowChosen(page, 'E2E Roll natural 1');
        await rollAgain(page, SEED_OF_A_NATURAL_20);
        await rollAgain(page, SEED_OF_A_NATURAL_1);
        await untilPainted(page, EXPEDITION_POSTS.workbenchState, () => bench.locator(ACCEPT).click());
        await asksFor(page, 'fumble', '1d6');
        await expect(bench.locator('#expedition-workbench-resolve')).toHaveCount(0);
        await untilPainted(page, EXPEDITION_POSTS.workbenchState, () => bench.locator(ACCEPT).click());
        await expect(bench.locator(WORKBENCH_LAST_BLOW)).toHaveAttribute('data-written', 'true');
        await expect(bench.locator(WORKBENCH_ROLL_THROWN)).toHaveCount(0);
        const record = onTheRecord(dashboard);
        expect(record.actions).toBe(1);
        expect(record.newest_action_rolls).toMatchObject([
            { purpose: 'attack', faces: [1], stated: false, rolled_again: 2 },
            { stated: false, rolled_again: 0 },
        ]);
    });

    test('Accept all takes the number in the box and rolls the rest of the blow', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Roll accept all');
        await rollAgain(page, SEED_OF_A_NATURAL_1);
        await bench.locator(TOTAL).fill(String(face));
        await acceptAll(page);
        const record = onTheRecord(dashboard);
        expect(record.actions).toBe(1);
        const [attack, ...rest] = record.newest_action_rolls;
        expect(attack).toMatchObject({ faces: [face], stated: true, rolled_again: 1 });
        expect(rest.length).toBeGreaterThan(0);
        expect(rest.every((roll) => !roll.stated)).toBe(true);
    });

    test('a double press of Accept takes the one die, never the damage nor the action after it', async ({ page }) => {
        test.setTimeout(240000);
        await page.clock.install({ time: DOUBLE_PRESS_DAY });
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Roll double press');
        const presses = ['click', 'Enter'].flatMap((by) => [false, true].map((late) => ({ by, late })));
        for (const [index, { by, late }] of presses.entries()) {
            const accepted = { row: WORKBENCH_ROLL, post: EXPEDITION_POSTS.workbenchState, by, late };
            // The number that hits: the damage takes the d20's place, thrown
            // already, and is held for nobody.
            await bench.locator(TOTAL).fill(String(face));
            await acceptWithADoublePress(page, { ...accepted, next: WORKBENCH_ROLL, hour: index + 1 });
            await asksFor(page, 'damage');
            expect(onTheRecord(dashboard)).toMatchObject({ held: [[face]], actions: 0 });
            await untilPainted(page, EXPEDITION_POSTS.startOver, () => page.click(START_OVER));
            await asksFor(page, 'attack');
        }
    });

    test('a double press of the last Accept, or of Accept all, writes the one action', async ({ page }) => {
        test.setTimeout(240000);
        await page.clock.install({ time: DOUBLE_PRESS_DAY });
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Roll double press last');
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        const presses = ['click', 'Enter'].flatMap((by) => [false, true].map((late) => ({ by, late })));
        let hour = 0;
        for (const { by, late } of presses) {
            for (const button of ['accept', 'accept-all']) {
                hour += 1;
                if (button === 'accept') {
                    await stateOnTheWorkbench(page, face);
                    await asksFor(page, 'damage');
                    await bench.locator(TOTAL).fill(await bench.locator(TOTAL).getAttribute('min'));
                } else {
                    await bench.locator(TOTAL).fill(String(face));
                }
                await acceptWithADoublePress(page, {
                    row: WORKBENCH_ROLL,
                    button,
                    after: HEADING,
                    post: button === 'accept' ? EXPEDITION_POSTS.workbenchState : EXPEDITION_POSTS.workbenchResolve,
                    by,
                    late,
                    hour,
                });
                expect(onTheRecord(dashboard).actions, `${button} by ${by}`).toBe(1);
                await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
                expect(onTheRecord(dashboard).actions).toBe(0);
                await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
            }
        }
    });

    test('while an Accept is awaited nothing is heard, and Tab keeps its place', async ({ page }) => {
        test.setTimeout(120000);
        const { bench, face } = await aBlowChosen(page, 'E2E Roll awaited');
        // From Accept to Accept all, whose die gives way to another: the
        // keyboard is on that one, not on what would accept it.
        await bench.locator(TOTAL).fill(String(face));
        await tabWhileAnAcceptIsAwaited(page, {
            row: WORKBENCH_ROLL, post: EXPEDITION_POSTS.workbenchState, tabbedTo: ACCEPT_ALL, then: WORKBENCH_ROLL,
        });
        await asksFor(page, 'damage');
    });

    test('its controls stand on one row on a tablet and wrap on a phone, each wide enough for a thumb', async ({ page }) => {
        test.setTimeout(120000);
        const { bench } = await aBlowChosen(page, 'E2E Roll layout');
        const controls = [AGAIN, TOTAL, ACCEPT, ACCEPT_ALL].map((control) => bench.locator(control));
        for (const screen of [TABLET_SCREEN, PHONE_SCREEN]) {
            await page.setViewportSize(screen);
            await inEitherFont(page, async (font) => {
                const boxes = [];
                for (const control of controls) {
                    const name = `${await control.getAttribute('id')} at ${screen.width}px${font}`;
                    await expectTouchTarget(control, name);
                    const box = await control.boundingBox();
                    expect(box.x + box.width, `${name} ends on the screen`).toBeLessThanOrEqual(screen.width);
                    boxes.push(box);
                }
                if (screen === TABLET_SCREEN) {
                    const middles = boxes.map((box) => Math.round(box.y + box.height / 2));
                    expect(Math.max(...middles) - Math.min(...middles), 'one row').toBeLessThanOrEqual(1);
                }
            });
        }
    });
});
