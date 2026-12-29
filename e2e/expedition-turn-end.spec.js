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
    partyCards, othersCards, fighterRef, inTheDatabase, COMBAT, WORKBENCH, WORKBENCH_LINE,
    WORKBENCH_LAST_BLOW, NEXT_ACTOR, END_TURN, NEXT_TURN,
    INITIATIVE_ROW, initiativeWaiting, WORKBENCH_WAITS, LOG_ENTRY, onALiveBoard, deleteBattlesNamed,
    TURN_OVER, TURN_OVER_CHANGE, doOnTheWorkbench, CONFIRM_PANEL, CONFIRM_YES, CONFIRM_NO, acceptEveryInitiative, chooseAndPaint,
    chooseThePricedAttack, untilPainted, untilNothingPending, DOUBLE_PRESS_DAY, standAt,
    ACTION, ACTION_WAITING, ACTION_THROWN, ACTION_WHY_NOT, ACTION_ACCEPT, ATTACK_ROLL, actionBox, typeOnTheAction, acceptAction,
} = require('./expedition');

const TURN = '#expedition-turn';
const ACTOR = '#expedition-workbench-actor';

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
     *  nobody. Accept is left to press. */
    async function aMissTyped(page, { dashboard, bench }, actor, target) {
        await chooseThePricedAttack(page, dashboard, { actor, target });
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a number that misses without a natural 1').toBeGreaterThan(2);
        await typeOnTheAction(page, face - 1);
    }

    /** That miss, accepted. */
    async function strikeAndMiss(page, table, actor, target) {
        await aMissTyped(page, table, actor, target);
        await acceptAction(page);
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
        await expect(bench.locator(ACTION)).toHaveCount(0);
        await untilPainted(page, EXPEDITION_POSTS.workbenchNextActor, () => bench.locator(NEXT_ACTOR).click());
        await expect(bench.locator(ACTOR)).toHaveValue(beastRef);

        // The last to act: the turn is over, and what can still be chosen, for
        // one who has acted, is in a shut fold (issue #597).
        await strikeAndMiss(page, table, beastRef, memberRef);
        const over = bench.locator(TURN_OVER);
        await expect(over).toBeVisible();
        await expect(bench.locator('select:visible, input[type="radio"]:visible, [data-roll]')).toHaveCount(0);
        await expect(bench.locator(TURN_OVER_CHANGE)).not.toHaveAttribute('open');
        for (const gone of [NEXT_ACTOR, END_TURN, ACTION]) await expect(page.locator(gone)).toHaveCount(0);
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
        await expect(question).toContainText('Go back to before turn 1?');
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
        await expect(page.locator(CONFIRM_PANEL)).toContainText('Go back to before turn 1?');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(page.locator(TURN)).toHaveAttribute('data-turn', '0');
    });

    test('Defend pressed by mistake on the last to act: Undo gives the action back, and the workbench', async ({ page }) => {
        test.setTimeout(150000);
        const table = await aTable(page, 'E2E Turn misclick');
        const { dashboard, bench, memberRef, beastRef } = table;
        await strikeAndMiss(page, table, beastRef, memberRef);
        await expect(bench.locator(ACTOR)).toHaveValue(memberRef);
        const lines = await page.locator(LOG_ENTRY).count();
        const chips = partyCards(page).first().locator('.expedition-chip');
        await expect(chips).toHaveCount(0);

        await doOnTheWorkbench(page, dashboard, memberRef, 'defend');
        const over = bench.locator(TURN_OVER);
        await expect(over).toBeVisible();
        await expect(page.locator(NEXT_TURN)).toBeEnabled();
        await expect(chips).toHaveCount(1);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines + 1);
        const pressed = await page.locator(LOG_ENTRY).first().locator('.expedition-log-line').innerText();
        await expect(page.locator('#expedition-undo-would')).toContainText(pressed);

        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(over).toHaveCount(0);
        await expect(page.locator(NEXT_TURN)).toHaveCount(0);
        await expect(bench.locator(ACTOR)).toHaveValue(memberRef);
        await expect(markOf(page, memberRef)).toHaveAttribute('data-turn-mark', 'acting');
        await expect(chips).toHaveCount(0);
        // The blow before it stands.
        await expect(markOf(page, beastRef)).toHaveAttribute('data-turn-mark', 'acted');

        await strikeAndMiss(page, table, memberRef, beastRef);
        await expect(over).toBeVisible();
    });

    test('End turn names whoever has not acted, No leaves the turn as it is, and Yes begins the next', async ({ page }) => {
        test.setTimeout(150000);
        const table = await aTable(page, 'E2E Turn ended');
        const { dashboard, member, memberRef, beastRef } = table;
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

        // No roll is in: both are listed all the same, and one who
        // defends is marked, and is not said not to have acted.
        const list = page.locator(`${COMBAT} .expedition-initiative-order li`);
        await expect(list).toHaveCount(2);
        await expect(page.locator(`${COMBAT} [data-initiative-total]`)).toHaveCount(0);
        const before = await page.locator('#expedition-end-turn-form').getAttribute('data-expedition-confirm');
        await doOnTheWorkbench(page, dashboard, memberRef, 'defend');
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

    test('with no response chosen the action\'s dice keep their place, gray, and say what to choose, and come alive there', async ({ page }) => {
        test.setTimeout(150000);
        const { bench, memberRef, beastRef } = await aTable(page, 'E2E Turn waiting');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-target').selectOption(beastRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        const responses = bench.locator('#expedition-workbench-responses');
        await expect(responses.locator('input:checked')).toHaveCount(0);

        const waiting = bench.locator(ACTION_WAITING);
        await expect(waiting).toBeVisible();
        const why = await bench.locator(ACTION_WHY_NOT).innerText();
        // Each response there is to choose is named.
        for (const label of await responses.locator('label').allInnerTexts()) {
            expect(why).toContain(label.trim().split(/\s/)[0]);
        }
        const panel = bench.locator(ACTION);
        const rows = panel.locator('[data-action-row]');
        await expect(rows).toHaveCount(2);
        const controls = panel.locator('button[type="submit"], input:not([type="hidden"])');
        expect(await controls.count()).toBe(8);
        for (const control of await controls.all()) await expect(control).toBeDisabled();
        const accept = bench.locator(ACTION_ACCEPT);
        await expect(accept).toHaveAccessibleDescription(why);
        const before = await rows.first().locator('button').boundingBox();
        const top = await panel.boundingBox();

        await chooseAndPaint(page, () => responses.locator('input[value="none"]').check());
        await expect(waiting).toHaveCount(0);
        await expect(bench.locator(ACTION_THROWN)).toBeVisible();
        await expect(rows).toHaveCount(2);
        await expect(accept).toBeEnabled();
        await expect(bench.locator(actionBox(ATTACK_ROLL))).not.toHaveValue('');
        // The panel stays where it was, and the attack's Roll in its column:
        // only the line that said what to choose has gone from over it.
        const now = await panel.boundingBox();
        expect(now.y).toBeCloseTo(top.y, 0);
        const after = await rows.first().locator('button').boundingBox();
        expect(after.x).toBeCloseTo(before.x, 0);
        expect(before.y - after.y).toBeLessThan(60);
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
            pressed: ACTION_ACCEPT,
            post: EXPEDITION_POSTS.actionAccept,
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
});
