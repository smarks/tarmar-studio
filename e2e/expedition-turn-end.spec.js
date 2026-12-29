/**
 * The end of a turn on the adventure dashboard (#583, #581): what to press next
 * is at the foot of the workbench, Next actor until everybody who can act has
 * acted and then Next turn; End turn asks before it leaves anybody out; the
 * list for initiative says how each fighter's turn stands; the first roll of a
 * blow keeps its place, off, until everything is chosen for it; and no quick
 * second press begins a turn; Undo at the start of one asks before it goes back
 * into the turn before, which stands as it was left. The first to move is
 * chosen from the fight's first turn (#579); one a live battle holds is asked
 * for no roll (#580); and Undo gives back the action a stance pressed by
 * mistake took.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed, armWithASword,
    partyCards, othersCards, fighterRef, inTheDatabase, COMBAT, WORKBENCH, WORKBENCH_LINE, WORKBENCH_ROLL,
    WORKBENCH_ROLL_WAITING, WORKBENCH_ROLL_THROWN, WORKBENCH_LAST_BLOW, DAMAGE_SET, NEXT_ACTOR, END_TURN, NEXT_TURN,
    INITIATIVE_ROW, initiativeWaiting, WORKBENCH_WAITS, LOG_ENTRY, onALiveBoard, deleteBattlesNamed,
    TURN_OVER, CONFIRM_PANEL, CONFIRM_YES, CONFIRM_NO, acceptEveryInitiative, chooseAndPaint,
    chooseThePricedAttack, stateOnTheWorkbench, untilPainted, untilNothingPending, DOUBLE_PRESS_DAY, standAt,
} = require('./expedition');

const TURN = '#expedition-turn';
const ACTOR = '#expedition-workbench-actor';
const RESOLVE = '#expedition-workbench-resolve';

test.describe('The end of a turn on the adventure dashboard', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];
    /** The live battles each test puts somebody in. */
    let battleNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
        battleNames.forEach(deleteBattlesNamed);
        battleNames = [];
    });

    /** An armed member and a beast, their rolls for initiative accepted. */
    async function aTable(page, prefix) {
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
        await acceptEveryInitiative(page);
        return {
            dashboard, member,
            bench: page.locator(`${COMBAT} ${WORKBENCH}`),
            memberRef: await fighterRef(partyCards(page).first()),
            beastRef: await fighterRef(othersCards(page).first()),
        };
    }

    /** A blow chosen, and the number typed that misses by one: it fells
     *  nobody, and is one die. Accept is left to press. */
    async function aMissTyped(page, { dashboard, bench }, actor, target) {
        await chooseThePricedAttack(page, dashboard, { actor, target });
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a number that misses without a natural 1').toBeGreaterThan(2);
        await bench.locator(`${WORKBENCH_ROLL}-total`).fill(String(face - 1));
    }

    /** That miss, accepted. */
    async function strikeAndMiss(page, table, actor, target) {
        await aMissTyped(page, table, actor, target);
        await untilPainted(page, EXPEDITION_POSTS.workbenchState, () => table.bench.locator(`${WORKBENCH_ROLL}-accept`).click());
    }

    /** How a fighter's turn stands, by the list for initiative. */
    const markOf = (page, ref) => page.locator(`${COMBAT} [data-initiative-ref="${ref}"] [data-turn-mark]`);

    test('a whole turn goes to Next turn, Undo opens it again, and Next turn begins the next', async ({ page }) => {
        test.setTimeout(180000);
        const table = await aTable(page, 'E2E Turn whole');
        const { bench, memberRef, beastRef } = table;
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acting');
        await expect(markOf(page, beastRef)).toHaveCount(0);
        await expect(bench.locator(NEXT_ACTOR)).toBeEnabled();
        await expect(bench.locator(END_TURN)).toBeEnabled();
        await expect(page.locator(NEXT_TURN)).toHaveCount(0);

        await strikeAndMiss(page, table, memberRef, beastRef);
        await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acted');
        await expect(markOf(page, beastRef)).toHaveAttribute('data-turn-mark', 'acting');

        // One who has acted, chosen again: said, and Next actor to press.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await expect(bench.locator('#expedition-workbench-acted')).toBeVisible();
        await expect(bench.locator('#expedition-workbench-dice')).toHaveCount(0);
        await untilPainted(page, EXPEDITION_POSTS.workbenchNextActor, () => bench.locator(NEXT_ACTOR).click());
        await expect(bench.locator(ACTOR)).toHaveValue(beastRef);

        // The last to act: the turn is over, and nothing is left to choose.
        await strikeAndMiss(page, table, beastRef, memberRef);
        const over = bench.locator(TURN_OVER);
        await expect(over).toBeVisible();
        await expect(bench.locator('select, input[type="radio"], [data-roll]')).toHaveCount(0);
        for (const gone of [NEXT_ACTOR, END_TURN, RESOLVE]) await expect(page.locator(gone)).toHaveCount(0);
        await expect(over.locator(WORKBENCH_LAST_BLOW)).toBeVisible();
        await expect(page.locator(NEXT_TURN)).toBeEnabled();
        await expect(page.locator('#expedition-workbench-heading')).toBeFocused();

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(over).toHaveCount(0);
        await expect(bench.locator(ACTOR)).toHaveValue(beastRef);
        await expect(page.locator(NEXT_TURN)).toHaveCount(0);
        await expect(markOf(page, beastRef)).toHaveAttribute('data-turn-mark', 'acting');

        await strikeAndMiss(page, table, beastRef, memberRef);
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '1');
        await expect(page.locator(TURN)).toBeFocused();
        await expect(over).toHaveCount(0);
    });

    test('the first to move is chosen from the first turn on, until the Game Master chooses another (#579)', async ({ page }) => {
        test.setTimeout(150000);
        const { bench, memberRef, beastRef } = await aTable(page, 'E2E Turn first');
        const actor = bench.locator(ACTOR);
        const first = page.locator(`${COMBAT} [data-initiative-total]`).first();
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '0');
        const chosen = await first.getAttribute('data-initiative-ref');
        const other = chosen === memberRef ? beastRef : memberRef;
        await expect(actor).toHaveValue(chosen);
        await expect(markOf(page, chosen)).toHaveAttribute('data-turn-mark', 'acting');
        await expect(bench.locator('#expedition-workbench-target')).toBeEnabled();

        // The rolls taken back, nobody is; accepted again, the first is.
        const undo = () => untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await undo();
        await expect(actor).toHaveValue('');
        await expect(bench.locator(WORKBENCH_WAITS)).toBeVisible();
        await acceptEveryInitiative(page);
        await expect(actor).toHaveValue(await first.getAttribute('data-initiative-ref'));

        // One he chose himself stays, whatever becomes of the rolls.
        await chooseAndPaint(page, () => actor.selectOption(other));
        await undo();
        await expect(actor).toHaveValue(other);
        await acceptEveryInitiative(page);
        await expect(actor).toHaveValue(other);
    });

    test('one a live battle holds is asked for no roll and keeps nobody waiting, and is asked once freed (#580)', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, bench, memberRef, beastRef } = await aTable(page, 'E2E Turn held');
        const held = uniqueName('Boardbound');
        const battle = uniqueName('E2E Ford');
        await createNamedCharacter(page, held);
        battleNames.push(battle);
        onALiveBoard(held, battle);
        await page.goto(dashboard);
        await addMember(page, held);
        const actor = bench.locator(ACTOR);
        await expect(partyCards(page)).toHaveCount(2);
        await expect(page.locator(INITIATIVE_ROW)).toHaveCount(0);
        await expect(actor).not.toHaveValue('');
        expect([memberRef, beastRef]).toContain(await actor.inputValue());

        // Freed, their roll is the one asked for, and it is waited for.
        deleteBattlesNamed(battle);
        await page.reload();
        await expect(page.locator(INITIATIVE_ROW)).toHaveCount(1);
        const [asked] = Object.keys(await initiativeWaiting(page));
        expect([memberRef, beastRef]).not.toContain(asked);
        await expect(actor).toHaveValue('');
        await expect(bench.locator(WORKBENCH_WAITS)).toBeVisible();
        await acceptEveryInitiative(page);
        await expect(actor).not.toHaveValue('');
    });

    test('Undo at the start of a turn asks, No leaves it, and Yes puts the turn before back, whose last blow goes next', async ({ page }) => {
        test.setTimeout(180000);
        const table = await aTable(page, 'E2E Turn undone');
        const { bench, memberRef, beastRef } = table;
        await strikeAndMiss(page, table, memberRef, beastRef);
        await strikeAndMiss(page, table, beastRef, memberRef);
        const over = bench.locator(TURN_OVER);
        await expect(over).toBeVisible();
        const totals = () => page.locator(`${COMBAT} [data-initiative-total]`)
            .evaluateAll((rows) => rows.map((row) => [row.dataset.initiativeRef, row.dataset.initiativeTotal]));
        const order = await totals();
        expect(order).toHaveLength(2);
        const blow = await over.locator(WORKBENCH_LAST_BLOW).innerText();
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '1');
        await expect(page.locator(`${COMBAT} [data-initiative-total]`)).toHaveCount(0);

        const undos = [];
        page.on('request', (request) => {
            if (request.method() === 'POST' && /\/undo\/$/.test(new URL(request.url()).pathname)) undos.push(request.url());
        });
        const question = page.locator(CONFIRM_PANEL);
        await page.click('#expedition-undo');
        await expect(question).toContainText('Go back into turn 0?');
        await page.click(CONFIRM_NO);
        await expect(question).toHaveCount(0);
        expect(undos).toEqual([]);
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '1');

        await page.click('#expedition-undo');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '0');
        await expect(over).toBeVisible();
        expect(await over.locator(WORKBENCH_LAST_BLOW).innerText()).toBe(blow);
        expect(await totals()).toEqual(order);
        for (const ref of [memberRef, beastRef]) {
            await expect(markOf(page, ref)).toHaveAttribute('data-turn-mark', 'acted');
        }
        await expect(page.locator(NEXT_TURN)).toBeEnabled();

        // The last thing done in that turn is next, and is one press.
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(over).toHaveCount(0);
        await expect(bench.locator(ACTOR)).toHaveValue(beastRef);
        await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acted');
    });

    test('a page whose Undo never asked about the turn takes none back, and is drawn again with the question', async ({ page }) => {
        test.setTimeout(150000);
        await aTable(page, 'E2E Turn unasked');
        await untilPainted(page, EXPEDITION_POSTS.endTurn, async () => {
            await page.click(END_TURN);
            await page.click(CONFIRM_YES);
        });
        // As a page from before Undo reached turns has its form.
        const form = page.locator('form:has(#expedition-undo)');
        await form.evaluate((undo) => {
            undo.removeAttribute('data-expedition-confirm');
            undo.querySelector('[name="into"]').remove();
        });
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'), { expectStatus: 409 });
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '1');
        await expect(form.locator('[name="into"]')).toHaveValue('0');
        await page.click('#expedition-undo');
        await expect(page.locator(CONFIRM_PANEL)).toContainText('Go back into turn 0?');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '0');
    });

    test('Defend pressed by mistake on the last to act: Undo gives the action back, and the workbench', async ({ page }) => {
        test.setTimeout(150000);
        const table = await aTable(page, 'E2E Turn misclick');
        const { bench, memberRef, beastRef } = table;
        await strikeAndMiss(page, table, beastRef, memberRef);
        await expect(bench.locator(ACTOR)).toHaveValue(memberRef);
        const lines = await page.locator(LOG_ENTRY).count();
        const defend = partyCards(page).first().locator(`[data-focus-key="defending-${memberRef}"]`);
        const label = await defend.innerText();

        await untilPainted(page, EXPEDITION_POSTS.stance, () => defend.click());
        const over = bench.locator(TURN_OVER);
        await expect(over).toBeVisible();
        await expect(page.locator(NEXT_TURN)).toBeEnabled();
        await expect(defend).not.toHaveText(label);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines + 1);
        const pressed = await page.locator(`${LOG_ENTRY}[data-event-kind="stance"] .expedition-log-line`).innerText();
        await expect(page.locator('#expedition-undo-would')).toContainText(pressed);

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(over).toHaveCount(0);
        await expect(page.locator(NEXT_TURN)).toHaveCount(0);
        await expect(bench.locator(ACTOR)).toHaveValue(memberRef);
        await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acting');
        await expect(defend).toHaveText(label);
        // The blow before it stands.
        await expect(markOf(page, beastRef)).toHaveAttribute('data-turn-mark', 'acted');

        await strikeAndMiss(page, table, memberRef, beastRef);
        await expect(over).toBeVisible();
    });

    test('End turn names whoever has not acted, No leaves the turn as it is, and Yes begins the next', async ({ page }) => {
        test.setTimeout(150000);
        const table = await aTable(page, 'E2E Turn ended');
        const { member, memberRef, beastRef } = table;
        await strikeAndMiss(page, table, beastRef, memberRef);
        const posts = [];
        page.on('request', (request) => { if (request.method() === 'POST') posts.push(new URL(request.url()).pathname); });

        // By the keyboard throughout.
        const question = page.locator(CONFIRM_PANEL);
        await page.locator(END_TURN).press('Enter');
        await expect(question).toContainText(member);
        await expect(page.locator(CONFIRM_YES)).toBeFocused();
        await page.locator(CONFIRM_NO).press('Enter');
        await expect(question).toHaveCount(0);
        await expect(page.locator(END_TURN)).toBeFocused();
        expect(posts).toEqual([]);
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '0');

        await untilPainted(page, EXPEDITION_POSTS.endTurn, async () => {
            await page.locator(END_TURN).press('Enter');
            await page.locator(CONFIRM_YES).press('Enter');
        });
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '1');
        await expect(page.locator(TURN)).toBeFocused();

        // No roll is in: both are listed all the same, and one who dodges
        // from the card is marked, and is not said not to have acted.
        const list = page.locator(`${COMBAT} .expedition-initiative-order li`);
        await expect(list).toHaveCount(2);
        await expect(page.locator(`${COMBAT} [data-initiative-total]`)).toHaveCount(0);
        const before = await page.locator('#expedition-end-turn-form').getAttribute('data-expedition-confirm');
        await untilPainted(page, EXPEDITION_POSTS.stance, () => partyCards(page).first().locator(`[data-focus-key="dodging-${memberRef}"]`).click());
        await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acted');
        await page.locator(END_TURN).click();
        await expect(question).toContainText(member);
        await expect(question).not.toContainText(before);
        await page.locator(CONFIRM_NO).click();
    });

    test('Next turn from a page drawn before an action was undone is refused, and the page shows who can act', async ({ page }) => {
        test.setTimeout(150000);
        const table = await aTable(page, 'E2E Turn changed');
        const { bench, member, memberRef, beastRef } = table;
        await strikeAndMiss(page, table, beastRef, memberRef);
        await strikeAndMiss(page, table, memberRef, beastRef);
        // The page says the turn is over. Undone meanwhile in another tab.
        const other = await page.context().newPage();
        await other.goto(table.dashboard);
        await untilPainted(other, EXPEDITION_POSTS.undo, () => other.click('#expedition-undo'));
        await other.close();
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN), { expectStatus: 409 });
        await expect(page.locator(`${COMBAT} [data-expedition-error]`).first()).toContainText(member);
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '0');
        await expect(page.locator(NEXT_TURN)).toHaveCount(0);
        await expect(bench.locator(END_TURN)).toBeEnabled();
    });

    test('with no response chosen the roll keeps its place, off, and says what to choose, and comes alive there', async ({ page }) => {
        test.setTimeout(150000);
        const { bench, memberRef, beastRef } = await aTable(page, 'E2E Turn waiting');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-target').selectOption(beastRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        const responses = bench.locator('#expedition-workbench-responses');
        await expect(responses.locator('input:checked')).toHaveCount(0);

        const controls = ['again', 'total', 'accept', 'accept-all'].map((name) => bench.locator(`${WORKBENCH_ROLL}-${name}`));
        const waiting = bench.locator(WORKBENCH_ROLL_WAITING);
        await expect(waiting).toBeVisible();
        const why = await bench.locator(`${WORKBENCH_ROLL}-verdict`).innerText();
        // Each response there is to choose is named.
        for (const label of await responses.locator('label').allInnerTexts()) {
            expect(why).toContain(label.trim().split(/\s/)[0]);
        }
        const diceBox = bench.locator('#expedition-workbench-dice');
        const before = await diceBox.boundingBox();
        const places = [];
        for (const control of controls) {
            await expect(control).toBeDisabled();
            await expect(control).toHaveAccessibleDescription(why);
            places.push(await control.boundingBox());
        }
        await expect(bench.locator(RESOLVE)).toHaveCount(0);

        await chooseAndPaint(page, () => responses.locator('input[value="none"]').check());
        await expect(waiting).toHaveCount(0);
        await expect(bench.locator(WORKBENCH_ROLL_THROWN)).toBeVisible();
        const after = await diceBox.boundingBox();
        for (const [index, control] of controls.entries()) {
            await expect(control).toBeEnabled();
            const now = await control.boundingBox();
            expect(now.x, `control ${index}, across`).toBeCloseTo(places[index].x, 0);
            expect(now.y - after.y, `control ${index}, down the dice box`).toBeCloseTo(places[index].y - before.y, 0);
        }
        await expect(bench.locator(`${WORKBENCH_ROLL}-total`)).not.toHaveValue('');
    });

    /** Bring a control to where a press was made, as a shorter page can. */
    async function bringUnder(page, control, [x, y]) {
        const at = await page.locator(control).evaluate((one, [across, down]) => {
            const box = one.getBoundingClientRect();
            window.scrollBy(0, box.top + box.height / 2 - down);
            one.style.position = 'relative';
            one.style.left = `${across - (box.left + box.width / 2)}px`;
            return document.elementFromPoint(across, down)?.closest('button')?.id;
        }, [x, y]);
        expect(`#${at}`).toBe(control);
    }

    /** Where a control stands. */
    const middleOf = async (locator) => {
        const box = await locator.boundingBox();
        return [box.x + box.width / 2, box.y + box.height / 2];
    };

    for (const { name, pressed, post, ready, expectStatus } of [
        {
            name: 'the last Accept',
            pressed: `${WORKBENCH_ROLL}-accept`,
            post: EXPEDITION_POSTS.workbenchState,
            ready: async (page, table) => {
                await strikeAndMiss(page, table, table.memberRef, table.beastRef);
                await aMissTyped(page, table, table.beastRef, table.memberRef);
            },
        },
        {
            // The beast fell while the page stood: nobody is left to go to.
            name: 'Next actor',
            pressed: NEXT_ACTOR,
            post: EXPEDITION_POSTS.workbenchNextActor,
            expectStatus: 409,
            ready: async (page, table) => {
                await strikeAndMiss(page, table, table.memberRef, table.beastRef);
                await chooseAndPaint(page, () => table.bench.locator(ACTOR).selectOption(table.memberRef));
                inTheDatabase(`
from expeditions.models import ExpeditionFigure
beast = ExpeditionFigure.objects.get(pk=${Number(table.beastRef.match(/\d+$/)[0])})
beast.fatigue_damage = beast.fatigue_maximum
beast.save(update_fields=['fatigue_damage'])
`);
            },
        },
    ]) {
        test(`a quick second press of ${name} never begins a turn, however late the answer`, async ({ page }) => {
            test.setTimeout(180000);
            await page.clock.install({ time: DOUBLE_PRESS_DAY });
            const table = await aTable(page, 'E2E Turn pressed twice');
            await ready(page, table);
            const button = page.locator(pressed);
            await standAt(page, button);
            const at = await middleOf(button);
            let letGo;
            const held = new Promise((resolve) => { letGo = resolve; });
            await page.route(`**${post}`, async (route) => { await held; await route.fallback(); });
            const posts = [];
            page.on('request', (request) => { if (request.method() === 'POST') posts.push(new URL(request.url()).pathname); });
            const start = Date.parse(DOUBLE_PRESS_DAY) + 3600000;
            await page.clock.pauseAt(new Date(start));
            const answered = page.waitForResponse((response) => response.url().endsWith(post));
            await page.mouse.click(...at);
            // The answer three seconds coming, and Next turn drawn by it.
            await page.clock.pauseAt(new Date(start + 3000));
            letGo();
            const answer = await answered;
            await answer.finished();
            if (expectStatus) expect(answer.status()).toBe(expectStatus);
            await expect(page.locator(NEXT_TURN)).toBeVisible();
            await bringUnder(page, NEXT_TURN, at);
            await page.mouse.click(...at);
            expect(posts.map((path) => path.endsWith(post)), `${posts}`).toEqual([true]);

            // A press once it can be read is a press of its own.
            await page.clock.resume();
            await untilNothingPending(page);
            await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
            await expect(page.locator(TURN)).toHaveAttribute('data-turn', '1');
        });
    }

    test('the damage of the last blow can still be set once the turn is over', async ({ page }) => {
        test.setTimeout(150000);
        const table = await aTable(page, 'E2E Turn damage');
        const { bench, dashboard, memberRef, beastRef } = table;
        await strikeAndMiss(page, table, memberRef, beastRef);
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await stateOnTheWorkbench(page, await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        const owed = bench.locator(WORKBENCH_ROLL_THROWN);
        while (await owed.count()) {
            await stateOnTheWorkbench(page, await owed.locator('input[name="total"]').getAttribute('min'));
        }
        await expect(bench.locator(TURN_OVER).locator(DAMAGE_SET)).toBeVisible();
    });
});
