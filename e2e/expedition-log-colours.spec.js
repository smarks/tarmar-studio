/**
 * The adventure dashboard's log colours how each line came out by what it
 * means for the party (tarmar-studio #551): an enemy's hit is bad, a
 * member's good, a miss and an encounter check that met nothing neither, a
 * member's collapse bad. A check that met something is in
 * expedition-days-notes.spec.js, which has the dice for one.
 *
 * What is measured is the colour the browser paints, against the custom
 * property the sheet names for it, so the spec holds whichever shades they
 * are. Which outcome gets which is the unit tests' (test_log_colours.py).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { pinDice } = require('./dice');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, armWithASword, deleteExpeditionsNamed,
    LOG_ENTRY, COMBAT, WORKBENCH_LAST_BLOW, OUTCOME, expectOutcome, partyCards, othersCards, fighterRef,
    chooseThePricedAttack, stateOnTheWorkbench, typeAHit, setFatigue, daysThatMeetNothing,
} = require('./expedition');

/** A d20 that hits nothing and fumbles nothing. */
const A_MISS = 2;

test.describe('The adventure dashboard: how a line came out, in its colour', () => {
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    test('a hit on either side, a miss and an encounter check each have their colour, in the log alone', async ({ page }) => {
        test.setTimeout(180000);
        const member = uniqueName('Coloured');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const name = uniqueName('E2E Log Colours');
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        const newest = page.locator(LOG_ENTRY).first();
        const heading = newest.locator('.expedition-log-line');
        const dice = newest.locator('.expedition-log-under > li').first();

        /** Resolve what the workbench holds, and wait for its line. */
        async function resolve() {
            await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => (
                page.locator(`${COMBAT} #expedition-workbench-resolve`).click()
            ));
            await expect(newest).toHaveAttribute('data-event-kind', 'action');
        }

        // The beast hits the member: bad, in the heading and on its dice,
        // and the workbench's own outcome of the same blow is plain.
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await typeAHit(page);
        await resolve();
        const enemysHit = await expectOutcome(heading, 'bad');
        expect(await expectOutcome(dice, 'bad')).toBe(enemysHit);
        const outcome = page.locator(`${COMBAT} ${WORKBENCH_LAST_BLOW}`);
        await expect(outcome).toHaveAttribute('data-written', 'true');
        await expect(outcome).toContainText(await heading.textContent());
        await expect(outcome.locator(OUTCOME)).toHaveCount(0);
        // Only the outcome's words: the line itself is in the text's ink.
        const ink = await heading.evaluate((line) => getComputedStyle(line).color);
        expect(ink).not.toBe(enemysHit);

        // The member hits it back: good.
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await typeAHit(page);
        await resolve();
        const membersHit = await expectOutcome(heading, 'good');
        expect(await expectOutcome(dice, 'good')).toBe(membersHit);

        // A turn on, the beast misses: neither.
        await untilAnswered(page, EXPEDITION_POSTS.nextTurn, () => (
            page.locator(`${COMBAT} form[action$="/combat/next-turn/"] button`).click()
        ));
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await stateOnTheWorkbench(page, A_MISS);
        await resolve();
        const miss = await expectOutcome(heading, 'neutral');
        expect(await expectOutcome(dice, 'neutral')).toBe(miss);
        expect(new Set([enemysHit, membersHit, miss, ink]).size).toBe(4);

        // Undone, the line keeps its words and loses its colour.
        const said = await heading.textContent();
        const missed = await newest.getAttribute('data-event-sequence');
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        const undone = page.locator(`${LOG_ENTRY}[data-event-sequence="${missed}"]`);
        await expect(undone).toHaveClass(/expedition-log-undone/);
        await expect(undone.locator('.expedition-log-line')).toHaveText(said);
        await expect(undone.locator(OUTCOME)).toHaveCount(0);

        // A hit that fells the member: the collapse has its own line under
        // the blow, and is bad.
        await setFatigue(page, member, 1);
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await typeAHit(page, 'max');
        await resolve();
        const collapse = newest.locator('.expedition-log-under > li').last();
        expect(await expectOutcome(collapse, 'bad')).toBe(enemysHit);
        await expect(collapse).toHaveText(`${member} ${await collapse.locator(OUTCOME).textContent()}`);

        // A day whose checks meet nothing: neither, once on each check.
        const quiet = daysThatMeetNothing();
        await pinDice(page, '**/days/', quiet.seed);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));
        await expect(newest).toHaveAttribute('data-event-kind', 'days');
        const checks = newest.locator('.expedition-log-under > li');
        await expect(checks).toHaveText(quiet.lines);
        for (const check of await checks.all()) expect(await expectOutcome(check, 'neutral')).toBe(miss);
        await expect(heading.locator(OUTCOME)).toHaveCount(0);

        // The same drawn by the server on a page opened afresh.
        const coloured = await page.locator(`${LOG_ENTRY} ${OUTCOME}`).count();
        await page.reload();
        await expect(page.locator(`${LOG_ENTRY} ${OUTCOME}`)).toHaveCount(coloured);
    });
});
