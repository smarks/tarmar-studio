/**
 * The combat workbench of the adventure dashboard (tarmar-studio #427,
 * Spencer's sketch of 2026-12-24): an actor and a target chosen from two
 * lists, both boxes drawn, one of the actor's options and the target's
 * response chosen, each control sending itself as it changes, and what is
 * still to be chosen said over the action's dice (issue #594).
 *
 * The dice an option rolls are thrown at once and accepted together
 * (expedition-roll-workbench.spec.js); an option that rolls none has Accept
 * alone. The action written then moves the workbench on to the next fighter
 * in the turn's order who can act and has not acted, round to the top of the
 * order, nothing chosen for them, and keeps the action it wrote above the
 * choices until the next Accept or Undo (issue #520); with nobody left, the
 * turn is over (expedition-turn-end.spec.js). Undo takes back the blow and
 * what was set up for it, the target's stance and the engagement, and puts
 * the workbench back on its actor and target. The points a blow takes are set
 * in the panel before it is accepted. An option aimed at nobody, the actor's
 * own action, is taken with Nobody the target: no die, no pairing, and Undo
 * hands it back. A fighter a live battle on the hex board holds is listed and
 * cannot be chosen, the battle linked, and the turn passes over them (issue
 * #522). The stance a target holds already is shown as their response and
 * kept by an Accept that touched none (issue #539). The response shown is the
 * last thing done about it, on the card or on the workbench (issue #546); a
 * target who leaves the table takes it with them, and the workbench goes on.
 *
 * A blow whose result a test depends on is typed, or bounded so that no
 * throw could fell its target: a felled target reads as not chosen, which
 * would change what the rest of such a test sees. With one member and one
 * beast, an Accept moves the workbench to the other only while the other
 * can act and has not acted, which a Defend given as the response takes;
 * the tests hold the page to what the server reads.
 *
 * A control that cannot be used is not on the page, and what is wanting is
 * said in its place (#582).
 *
 * No number is this file's. What the page shows is held to what the server
 * reads for the same choices, asked through a Django shell
 * (expeditions.workbench.reading, through e2e/expedition.js's
 * onTheRecord). No control is found by what it says: the dashboard's words
 * are configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter, searchPicker,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWithASword, onTheRecord, COMBAT, setFatigue,
    untilPainted, chooseAndPaint, typeAHit, WORKBENCH_LAST_BLOW,
    WORKBENCH_LINE, chooseThePricedAttack, chooseOnTheWorkbench, setOnTheWorkbench, memberRow, LOG_ENTRY,
    CONFIRM_YES,
    SAVE_ROW, saveRow, onALiveBoard, deleteBattlesNamed,
    NEXT_ACTOR, NEXT_TURN, TURN_OVER, doOnTheWorkbench, engageAndBeginTheNextTurn,
    acceptEveryInitiative, partyCards, fighterRef,
    ACTION, ACTION_WAITING, ACTION_THROWN, ACTION_WHY_NOT, ACTION_ACCEPT, ATTACK_ROLL, DAMAGE_ROLL,
    actionBox, typeOnTheAction, acceptAction, resolveWithAttack, expectRolls,
} = require('./expedition');

const BENCH = '#expedition-workbench';
const ACTOR = '#expedition-workbench-actor';
const TARGET = '#expedition-workbench-target';
/** The lines under the last blow's summary, one level in (issue #521). */
const LAST_BLOW_DETAILS = ':scope > .expedition-log-under > li';

/** A dashboard with a member armed with a sword and one beast; the bench. */
async function aTable(page, name) {
    const member = uniqueName('Swordhand');
    await loginAs(page, TEST_ADMIN);
    await createNamedCharacter(page, member);
    armWithASword(member);
    const dashboard = await startExpedition(page, name);
    await addMember(page, member);
    const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
    await addBeastNamed(page, beast, 1);
    return { dashboard, member, bench: page.locator(COMBAT).locator(BENCH) };
}

/**
 * Take the party's one member out on the party's own page, in another tab,
 * and draw the dashboard again: it hears of it from nobody.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {import('@playwright/test').BrowserContext} context
 * @param {string} member - the member's name
 * @param {string} dashboard - its address
 * @param {{andBackIn?: boolean}} [options] - andBackIn: added again there
 */
async function outOnThePartyPage(page, context, member, dashboard, { andBackIn = false } = {}) {
    const partyPage = await context.newPage();
    await partyPage.goto(await page.locator('#expedition-party-line a').getAttribute('href'));
    await partyPage.locator('form[action$="/remove-member/"] button').click();
    await Promise.all([
        partyPage.waitForNavigation(),
        partyPage.click(CONFIRM_YES),
    ]);
    const seated = partyPage.locator('.party-member', { hasText: member });
    await expect(seated).toHaveCount(0);
    if (andBackIn) {
        await searchPicker(partyPage, '#party-character-filter', member);
        await partyPage.locator('.party-addable-row', { hasText: member }).locator('button').click();
        await expect(seated).toBeVisible();
    }
    await partyPage.close();
    await page.goto(dashboard);
}

test.describe('The adventure dashboard: the combat workbench', () => {
    let battleNames = [];
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
        battleNames.forEach(deleteBattlesNamed);
        battleNames = [];
    });

    test('an actor, a target, an option and a response chosen, and nothing at the table changed', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);

        // The rolls for initiative wait, and nobody is chosen until they are
        // in (#579), but by the Game Master, who can let the choice go too.
        const actorRef = await bench.locator(`${ACTOR} option:not([disabled])`).nth(1).getAttribute('value');
        await expect(bench.locator(ACTOR)).toHaveValue('');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(actorRef));
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(''));

        // Before an actor there is no target, option or response to choose,
        // and what to do first is said in the place of each.
        await expect(bench.locator(TARGET)).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-target-why-not')).toBeVisible();
        const first = await bench.locator('#expedition-workbench-target-why-not').innerText();
        for (const box of ['#expedition-workbench-options', '#expedition-workbench-responses']) {
            await expect(bench.locator(`${box} input`)).toHaveCount(0);
            await expect(bench.locator(`${box}-why-not`)).toHaveText(first);
        }

        // The actor: the first fighter who can act in the turn's order.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(actorRef));
        await expect(bench.locator(ACTOR)).toHaveValue(actorRef);
        await expect(bench.locator('#expedition-workbench-actor-box .expedition-workbench-stats')).toBeVisible();
        await expect(bench.locator(TARGET)).toBeEnabled();
        // Both boxes wait for a target now, in the same words (issue #542).
        const second = await bench.locator('#expedition-workbench-options-why-not').innerText();
        expect(second).not.toBe(first);
        await expect(bench.locator('#expedition-workbench-responses-why-not')).toHaveText(second);

        // The target: the other fighter.
        const targetRef = await bench.locator(`${TARGET} option:not([disabled])`).nth(1).getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(targetRef));
        await expect(bench.locator('#expedition-workbench-target-box .expedition-workbench-stats')).toBeVisible();
        await expect(bench.locator('#expedition-workbench-responses input')).toHaveCount(0);
        // Only what can be chosen is listed (issue #518): no option drawn
        // disabled, and the attack the line prices marked as the attack.
        await expect(bench.locator('#expedition-workbench-options input[name="letter"][disabled]')).toHaveCount(0);
        const pricedLetter = onTheRecord(dashboard).pricedLetter;
        await expect(bench.locator(`[data-option-attack] input[value="${pricedLetter}"]`)).toHaveCount(1);

        // An option aimed at the target: the responses open, with the line.
        const aimed = bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first();
        const letter = await aimed.getAttribute('value');
        await chooseAndPaint(page, () => aimed.check());
        await expect(bench.locator('#expedition-workbench-responses input').first()).toBeVisible();
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actor: actorRef, target: targetRef, letter });
        await expect(bench.locator('#expedition-workbench-line')).toHaveText(record.bench.line);

        // A response: the line is the server's for it.
        const none = bench.locator('#expedition-workbench-responses input[value="none"]');
        await chooseAndPaint(page, () => none.check());
        record = onTheRecord(dashboard);
        expect(record.response).toBe('none');
        await expect(bench.locator('#expedition-workbench-responses input[value="none"]')).toBeChecked();
        await expect(bench.locator('#expedition-workbench-line')).toHaveText(record.bench.line);

        // Nothing was set at the table: no seat, no pairing.
        expect(record).toMatchObject({ seats: 0, pairings: 0 });

        // The draft outlives a reload.
        await page.reload();
        await expect(page.locator(COMBAT).locator(ACTOR)).toHaveValue(actorRef);
        await expect(page.locator(COMBAT).locator(TARGET)).toHaveValue(targetRef);
    });

    test('the dice wait for the response, are thrown for it, and lock no choice', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench dice');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const actorRef = await bench.locator(`${ACTOR} option:not([disabled])`).nth(1).getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(actorRef));
        const targetRef = await bench.locator(`${TARGET} option:not([disabled])`).nth(1).getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(targetRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        // Nothing is thrown before the response: the panel keeps its place,
        // gray, and says why (expedition-turn-end.spec.js).
        await expect(bench.locator(ACTION_WAITING)).toBeVisible();
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        await expect(bench.locator(ACTION_THROWN)).toBeVisible();

        // A die thrown at the table: the face the line says hits. The choices
        // stay open, the panel under them where it was, and Next actor there.
        const face = await bench.locator('#expedition-workbench-line').getAttribute('data-face');
        const choices = bench.locator('#expedition-workbench-form :is(select, input:not([type="hidden"]))');
        const [howMany, top] = [await choices.count(), (await bench.locator(ACTION).boundingBox()).y];
        await typeOnTheAction(page, face);
        await expect(choices).toHaveCount(howMany);
        for (const choice of await choices.all()) await expect(choice).toBeEnabled();
        expect((await bench.locator(ACTION).boundingBox()).y).toBeCloseTo(top, 0);
        await expect(bench.locator(NEXT_ACTOR)).toBeEnabled();
        // Nothing is set up at the table for dice shown and not accepted.
        expect(onTheRecord(dashboard)).toMatchObject({ seats: 0, pairings: 0, actions: 0 });

        // Another response, and back: the numbers are there still.
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="defending"]').check());
        await expect(bench.locator(actionBox(ATTACK_ROLL))).toHaveValue(face);
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        await expect(bench.locator(actionBox(ATTACK_ROLL))).toHaveValue(face);
        expect(onTheRecord(dashboard)).toMatchObject({ seats: 0, pairings: 0, actions: 0 });
    });

    test('the hit typed and its damage rolled, the blow written by Accept, and Undo hands back the stance and the engagement', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench resolve');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        // The beast against the member, who Defends.
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        const defend = bench.locator('#expedition-workbench-responses input[value="defending"]');
        await expect(defend).toBeEnabled();
        await chooseAndPaint(page, () => defend.check());

        // The hit typed, short of a natural 20, and the damage rolled: the
        // most it can come to is less than the member's Fatigue, so no
        // throw fells them and they stay the target, Defending.
        const face = await bench.locator('#expedition-workbench-line').getAttribute('data-face');
        expect(Number(face)).toBeLessThan(20);
        await typeOnTheAction(page, face);
        let record = onTheRecord(dashboard);
        expect(Number(await bench.locator(actionBox(DAMAGE_ROLL)).getAttribute('max'))).toBeLessThan(record.memberFatigue);

        // Nothing is written, nor the member's stance taken, before Accept.
        expect(record).toMatchObject({ actions: 0, pairings: 0, memberDefends: false });
        await expectRolls(page, [ATTACK_ROLL, DAMAGE_ROLL]);

        // Accepted, the damage as the site rolled it: the blow is written, kept above the choices, and the stance and the
        // engagement stand: the member's card says Defending.
        await acceptAction(page);
        const last = bench.locator(WORKBENCH_LAST_BLOW);
        await expect(last).toBeVisible();
        expect(await last.locator('li').count()).toBeGreaterThan(0);
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, memberDefends: true });
        await expect(page.locator(COMBAT).locator('.expedition-pairing')).toHaveCount(1);
        const memberCard = page.locator(COMBAT).locator(`li.expedition-fighter[data-fighter="${memberRef}"]`);
        await expect(memberCard.locator('.expedition-chip', { hasText: record.defendingWord })).toHaveCount(1);

        // Undo: the blow, the stance and the engagement are gone, on the
        // page and on the record, and the workbench is back on the beast and
        // the member, the option to choose anew.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({
            actions: 0, pairings: 0, seats: 0, memberDefends: false, actor: beastRef, target: memberRef, letter: '',
        });
        await expect(page.locator(COMBAT).locator('.expedition-pairing')).toHaveCount(0);
        await expect(bench.locator(ACTOR)).toHaveValue(beastRef);
        await expect(bench.locator(TARGET)).toHaveValue(memberRef);
        await expect(bench.locator('#expedition-workbench-target-box .expedition-chip', { hasText: record.defendingWord })).toHaveCount(0);
        await expect(last).toHaveCount(0);
    });

    test('one press takes the whole blow as the site threw it, and there is nothing to accept for the actor the workbench moves on to', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench one press');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());

        await expect(bench.locator(ACTION_ACCEPT)).toBeEnabled();
        await acceptAction(page);
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1 });

        // The workbench is on the member, who has not acted this turn,
        // with nothing chosen for them; or, when the roll left the member
        // unable to act, still on the beast, its action taken. Either way
        // no die is thrown and nothing can be accepted, what to do next is said as
        // the server reads it (a target to choose, or that the beast has
        // acted), and Next actor is there when the server would take it.
        await expect(bench.locator(ACTOR)).toHaveValue(record.actor);
        expect(record.actionWhyNot).not.toBe('');
        await expect(bench.locator(`${ACTION_WHY_NOT}, #expedition-workbench-acted`)).toHaveText(record.actionWhyNot);
        await expect(bench.locator(ACTION_THROWN)).toHaveCount(0);
        await expect(bench.locator(`${ACTION_ACCEPT}:enabled`)).toHaveCount(0);
        await expect(bench.locator(NEXT_ACTOR)).toHaveCount(record.nextActorWhyNot ? 0 : 1);
    });

    test('Defend with Nobody the target is taken with no die and no pairing, and Undo hands the stance back', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench own action');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        // The beast's blow at the member, typed so that it leaves the member
        // standing to act, and resolved: the two are engaged, so the member
        // is offered Defend.
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        await typeAHit(page);
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, memberDefends: false });

        // The member, Nobody the target, and Defend: no response to choose,
        // no die to roll or type, and Accept alone.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(record.nobody));
        const defend = bench.locator(`#expedition-workbench-options input[name="letter"][value="${record.sends.defend}"]`);
        await expect(defend).toBeEnabled();
        await chooseAndPaint(page, () => defend.check());
        await expect(bench.locator('#expedition-workbench-responses input')).toHaveCount(0);
        await expectRolls(page, []);
        await expect(bench.locator(`${ACTION} [data-focus-key]`)).toHaveCount(1);
        await expect(bench.locator(ACTION_ACCEPT)).toBeEnabled();

        // Accepted: one part, the member's, no rolls and no pairing; the
        // stance stands on the record and on the member's box, and the
        // outcome is the line written.
        await acceptAction(page);
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({
            actions: 2, pairings: 1, memberDefends: true, newestPairing: null, newestSides: 1, newestRolls: 0,
        });
        await expect(bench.locator(WORKBENCH_LAST_BLOW)).toBeVisible();
        const memberCard = page.locator(COMBAT).locator(`li.expedition-fighter[data-fighter="${memberRef}"]`);
        await expect(memberCard.locator('.expedition-chip', { hasText: record.defendingWord })).toHaveCount(1);
        // The workbench moved on, or stayed on the member with their action
        // taken: there is nothing to accept.
        await expect(bench.locator(`${ACTION_ACCEPT}:enabled`)).toHaveCount(0);
        expect(record.actionWhyNot).not.toBe('');

        // Undo: the stance goes, the beast's blow and its pairing stay, and
        // the workbench is back on the member, Nobody the target, Defend to
        // choose again.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({
            actions: 1, pairings: 1, memberDefends: false, actor: memberRef, target: record.nobody, letter: '',
        });
        await expect(memberCard.locator('.expedition-chip', { hasText: record.defendingWord })).toHaveCount(0);
        await expect(defend).toBeEnabled();
        await expect(defend).not.toBeChecked();
    });

    test('an Accept moves the workbench to the next actor, the blow kept above the choices, and Undo returns it to its actor and target', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench moves on');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        // The first in the turn's order strikes the other, who has not
        // acted; every die typed, the damage the least it shows.
        const firstRef = await bench.locator(`${ACTOR} option[value]:not([value=""]):not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(firstRef));
        const otherRef = await bench.locator(`${TARGET} option:is([value^="member-"], [value^="figure-"])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(otherRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        await typeAHit(page);

        // On the other now, nothing chosen for them; the blow above the
        // choices as the server reads it, and Next actor where the server would
        // take it.
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, actor: otherRef, target: '', letter: '', response: '' });
        await expect(bench.locator(ACTOR)).toHaveValue(otherRef);
        await expect(bench.locator(TARGET)).toHaveValue('');
        await expect(bench.locator('#expedition-workbench-options input[name="letter"]')).toHaveCount(0);
        const last = bench.locator(WORKBENCH_LAST_BLOW);
        await expect(last).toBeVisible();
        await expect(last.locator('.expedition-workbench-outcome-heading')).toHaveText(record.lastBlow.heading);
        await expect(last.locator('.expedition-workbench-outcome-summary')).toHaveText(record.lastBlow.summary);
        await expect(last.locator(LAST_BLOW_DETAILS)).toHaveText(record.lastBlow.details);
        await expect(bench.locator(NEXT_ACTOR)).toHaveCount(record.nextActorWhyNot ? 0 : 1);

        // A choice for the new actor leaves the blow shown.
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(firstRef));
        await expect(last.locator(LAST_BLOW_DETAILS)).toHaveText(record.lastBlow.details);

        // Undo takes the blow back: nothing above the choices, and the
        // workbench is on the first and the other again, the option to
        // choose anew.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 0, actor: firstRef, target: otherRef, letter: '', lastBlow: null });
        await expect(bench.locator(ACTOR)).toHaveValue(firstRef);
        await expect(bench.locator(TARGET)).toHaveValue(otherRef);
        await expect(last).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-options input[name="letter"]').first()).not.toBeChecked();
    });

    /** The beast's blow at the member, its dice thrown; and what it is to. */
    async function theBeastStrikes(page, prefix) {
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        const { dashboard, member, bench } = await aTable(page, name);
        const refOf = (kind) => bench.locator(`${ACTOR} option[value^="${kind}-"]`).first().getAttribute('value');
        const [beastRef, memberRef] = [await refOf('figure'), await refOf('member')];
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        return {
            dashboard, member, bench, beastRef, memberRef,
            fatigue: bench.locator(`${ACTION} input[name="fatigue"]`),
            body: bench.locator(`${ACTION} input[name="body"]`),
        };
    }

    /** Type the number that hits, and the least its damage can show. */
    async function throwTheLeastHit(page, bench) {
        await typeOnTheAction(page, await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        const damage = actionBox(DAMAGE_ROLL);
        await typeOnTheAction(page, await page.locator(damage).getAttribute('min'), damage);
    }

    test('the points a blow takes set before it is accepted, the party row repainted, and Undo takes it all back', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, bench, fatigue, body } = await theBeastStrikes(page, 'E2E Workbench damage');
        let record = onTheRecord(dashboard);
        const unhurt = record.memberFatigue;
        const fatigueBox = page.locator(`[data-expedition-card="member-${record.memberId}"] input[name="fatigue"]`);
        await expect(fatigueBox).toHaveValue(String(unhurt));
        await throwTheLeastHit(page, bench);
        const given = await fatigue.inputValue();

        // A phone's width too, each as tall as a thumb needs there and the
        // boxes still showing five digits.
        const window = page.viewportSize();
        await page.setViewportSize({ width: 390, height: window.height });
        for (const typed of [fatigue, body]) {
            expect((await typed.boundingBox()).height).toBeGreaterThanOrEqual(44);
            const room = await typed.evaluate((box) => {
                const drawn = getComputedStyle(box);
                const ruler = document.createElement('canvas').getContext('2d');
                ruler.font = drawn.font;
                return box.clientWidth - parseFloat(drawn.paddingLeft) - parseFloat(drawn.paddingRight)
                    - ruler.measureText('32767').width;
            });
            expect(room, 'room for five digits').toBeGreaterThanOrEqual(0);
        }
        await page.setViewportSize(window);

        // Set to a loss the dice did not give: what they give is said beside
        // it, and nothing is written yet.
        const byDice = bench.locator('#expedition-action-by-dice');
        await expect(byDice).toHaveCount(0);
        const set = given === '2' ? '3' : '2';
        await fatigue.fill(set);
        await untilPainted(page, EXPEDITION_POSTS.actionChange, () => fatigue.press('Enter'));
        await expect(fatigue).toHaveValue(set);
        await expect(fatigue).toBeFocused();
        await expect(byDice).toContainText(given);
        expect(onTheRecord(dashboard)).toMatchObject({ actions: 0, memberFatigue: unhurt });

        // Accepted: the record and the party row hold it, in the one line.
        await acceptAction(page);
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, memberFatigue: unhurt - Number(set) });
        await expect(fatigueBox).toHaveValue(String(unhurt - Number(set)));
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        expect(onTheRecord(dashboard)).toMatchObject({ actions: 0, memberFatigue: unhurt });
        await expect(fatigueBox).toHaveValue(String(unhurt));
    });

    test('points set for one blow are not in the next one\'s boxes, nor kept once its dice change', async ({ page }) => {
        test.setTimeout(180000);
        const {
            dashboard, bench, fatigue, body, beastRef, memberRef,
        } = await theBeastStrikes(page, 'E2E Workbench typed for a blow');
        await throwTheLeastHit(page, bench);
        const byDice = bench.locator('#expedition-action-by-dice');
        await typeOnTheAction(page, 50, `${ACTION} input[name="fatigue"]`);
        await typeOnTheAction(page, 60, `${ACTION} input[name="body"]`);

        // Another's attack has its own, and this one's are there on coming
        // back: they are kept with its dice.
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await expect(byDice).toHaveCount(0);
        await expect(fatigue).not.toHaveValue('50');
        await expect(body).not.toHaveValue('60');
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await expect(fatigue).toHaveValue('50');
        await expect(body).toHaveValue('60');

        // Another number on its damage: the points are the dice's again.
        const damage = page.locator(actionBox(DAMAGE_ROLL));
        await typeOnTheAction(page, await damage.getAttribute('max'), actionBox(DAMAGE_ROLL));
        await expect(byDice).toHaveCount(0);
        await expect(fatigue).not.toHaveValue('50');
        await expect(body).not.toHaveValue('60');
    });

    test('a loss past the target\'s whole Body is taken, shown on the card and in the log, and Undo takes it back', async ({ page }) => {
        // Issue #552: the box stopped at the target's maximum Body.
        test.setTimeout(180000);
        const {
            dashboard, member, bench, body: bodyBox,
        } = await theBeastStrikes(page, 'E2E Workbench past the pool');
        // Unhurt, the row's Body reads its maximum on both sides.
        const body = memberRow(page, member).locator('.expedition-pool-body .expedition-pool-figure');
        const most = Number((await body.textContent()).split('/')[1]);
        await expect(body).toHaveText(`${most}/${most}`);
        await throwTheLeastHit(page, bench);

        // Three times the whole Body: the box takes it, and the card and the
        // log say the true numbers.
        const loss = most * 3;
        await expect(bodyBox).not.toHaveAttribute('max');
        await typeOnTheAction(page, loss, `${ACTION} input[name="body"]`);
        await expect(bodyBox).toHaveAttribute('aria-invalid', 'false');
        await acceptAction(page);
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1 });
        expect(record.members[0].body_damage).toBe(loss);
        await expect(body).toHaveText(`${most - loss}/${most}`);
        const line = page.locator(`${LOG_ENTRY}[data-event-kind="${record.kindAction}"]`);
        await expect(line).toHaveCount(1);
        await expect(line).toContainText(String(loss));

        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        expect(onTheRecord(dashboard).members[0]).toMatchObject({ fatigue_damage: 0, body_damage: 0 });
        await expect(body).toHaveText(`${most}/${most}`);
    });

    test('a blow that would fell its target leaves them standing with the points set to nothing, and fells them as the dice give it', async ({ page }) => {
        test.setTimeout(180000);
        const {
            dashboard, member, bench, fatigue, beastRef, memberRef,
        } = await theBeastStrikes(page, 'E2E Workbench felled');
        // The member on their last Fatigue.
        await setFatigue(page, member, 1);
        await throwTheLeastHit(page, bench);
        const damage = page.locator(actionBox(DAMAGE_ROLL));
        await typeOnTheAction(page, await damage.getAttribute('max'), actionBox(DAMAGE_ROLL));
        await expect(fatigue).not.toHaveValue('0');

        // Set to nothing: they keep their last Fatigue, stand, and it is
        // their turn to act.
        await typeOnTheAction(page, 0, `${ACTION} input[name="fatigue"]`);
        await typeOnTheAction(page, 0, `${ACTION} input[name="body"]`);
        await acceptAction(page);
        expect(onTheRecord(dashboard)).toMatchObject({ actions: 1, memberFatigue: 1, actor: memberRef });
        await expect(bench.locator(TURN_OVER)).toHaveCount(0);

        // Undone and struck again, as the dice give it: felled. Nobody else
        // can act, so the turn is over (#583), the outcome kept.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await typeAHit(page, 'max');
        const record = onTheRecord(dashboard);
        expect(record.memberFatigue).toBeLessThan(1);
        expect(record).toMatchObject({ actions: 1, actor: beastRef, target: '' });
        expect(record.unchosenWhyNot).not.toBe('');
        await expect(bench.locator(TURN_OVER)).toContainText(member);
        // What the beast, who has acted, may still change is in a shut fold.
        await expect(bench.locator(TARGET)).toBeHidden();
        await expect(bench.locator(WORKBENCH_LAST_BLOW)).toBeVisible();
    });

    test('a member on the board of a live battle is in neither list, the battle linked beside them, and a whole turn ends at Next turn without them', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench in battle');
        expeditionNames.push(name);
        const battleName = uniqueName('E2E Ford');
        battleNames.push(battleName);
        const { dashboard, member, bench } = await aTable(page, name);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]`).getAttribute('value');
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]`).getAttribute('value');
        const held = uniqueName('Boardbound');
        await createNamedCharacter(page, held);
        armWithASword(held);
        const battlePath = onALiveBoard(held, battleName);
        const toTheBattle = `a[href^="${battlePath}?"]`;

        // On their row in Add a character, which adds them all the same.
        await page.goto(dashboard);
        await searchPicker(page, '#expedition-character-filter', held);
        await expect(page.locator('.party-addable-row', { hasText: held }).locator(toTheBattle)).toHaveText(battleName);
        await addMember(page, held);

        // On both their cards, and in neither list, the battle linked beside
        // the lists.
        await expect(memberRow(page, held).locator(toTheBattle)).toHaveText(battleName);
        await expect(page.locator(COMBAT).locator('li.expedition-fighter', { hasText: held }).locator(toTheBattle)).toHaveText(battleName);
        await expect(memberRow(page, member).locator(toTheBattle)).toHaveCount(0);
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        for (const list of [ACTOR, TARGET]) {
            await expect(bench.locator(`${list} option`, { hasText: held })).toHaveCount(0);
            await expect(bench.locator(list)).toHaveAttribute('aria-describedby', 'expedition-workbench-in-battle');
        }
        const heldRef = await fighterRef(partyCards(page).filter({ hasText: held }));
        await expect(bench.locator('#expedition-workbench-in-battle').locator(toTheBattle)).toHaveText(battleName);

        // A whole turn, each blow typed one short of what hits, so nobody
        // falls: the workbench goes from the one to the other, and then the
        // turn is over, though the held member never acted (#583).
        await acceptEveryInitiative(page);
        for (const [actor, target] of [[beastRef, memberRef], [memberRef, beastRef]]) {
            await chooseThePricedAttack(page, dashboard, { actor, target });
            const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
            expect(face, 'a total that misses without a natural 1').toBeGreaterThan(2);
            await resolveWithAttack(page, face - 1);
        }
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 2, actor: memberRef });
        expect(record.actor).not.toBe(heldRef);
        await expect(bench.locator(ACTOR)).toBeHidden();
        await expect(bench.locator(`${ACTOR} option[value="${heldRef}"]`)).toHaveCount(0);
        await expect(bench.locator(NEXT_ACTOR)).toHaveCount(0);
        await expect(bench.locator(NEXT_TURN)).toBeEnabled();
        // Why the held member did not act, with the link that frees them.
        await expect(bench.locator(TURN_OVER)).toContainText(held);
        await expect(bench.locator(TURN_OVER).locator(toTheBattle)).toHaveText(battleName);

        // Brought down far enough to owe a survival save, which is the
        // battle's to roll: none is shown here, and the Undo that would
        // write to their record is gone, saying why.
        const heldRow = memberRow(page, held);
        const most = await heldRow.locator('input[name="fatigue"]').getAttribute('max');
        await setFatigue(page, held, -Number(most));
        const undo = page.locator('#expedition-undo');
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        await expect(undo).toHaveCount(0);
        // It names the entry it is stopped at, and who the battle holds.
        const newest = (await page.locator(`${LOG_ENTRY} .expedition-log-line`).first().textContent()).trim();
        const stopped = page.locator('#expedition-undo-stopped');
        await expect(stopped).toContainText(newest);
        await expect(stopped).toContainText(held);

        // The link opens the battle's own page. With the battle gone, the
        // member can be chosen again, their save is shown and the line undone,
        // and nothing names it.
        await heldRow.locator(toTheBattle).click();
        await expect(page).toHaveURL(new RegExp(`${battlePath}\\?expedition=\\d+$`));
        deleteBattlesNamed(battleName);
        await page.goto(dashboard);
        await expect(page.locator(`${saveRow(heldRef)}-accept`)).toBeEnabled();
        await expect(undo).toBeEnabled();
        await untilPainted(page, EXPEDITION_POSTS.undo, () => undo.click());
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);
        await expect(page.locator(`${BENCH} ${ACTOR} option[value="${heldRef}"]`)).toHaveCount(1);
        await expect(page.locator(toTheBattle)).toHaveCount(0);
    });

    test('a target already defending is shown defending, and an Accept with no response touched leaves them so', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench defending');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]`).getAttribute('value');
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]`).getAttribute('value');
        await engageAndBeginTheNextTurn(page, dashboard, { actor: memberRef, target: beastRef });
        await doOnTheWorkbench(page, dashboard, beastRef, 'defend');
        const { actions } = onTheRecord(dashboard);

        // The member's attack on the beast: Defend is offered and chosen
        // before any response is, and the roll is there to accept.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(beastRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        await expect(bench.locator('#expedition-workbench-responses input[value="defending"]')).toBeChecked();
        await expect(bench.locator(ACTION_THROWN)).toBeVisible();

        // Typed one short of what hits, and resolved: still defending.
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a total that misses without a natural 1').toBeGreaterThan(2);
        await resolveWithAttack(page, face - 1);
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: actions + 1 });
        expect(record.cards[beastRef].chips).toContain(record.defendingWord);
    });

    test('the response follows the target\'s stance and the choice of one, whichever was last, and Accept keeps what is shown (#546)', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench last act');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]`).getAttribute('value');
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]`).getAttribute('value');
        const blow = { actor: memberRef, target: beastRef };
        /** The member's attack on the beast, and no response chosen for it. */
        const aimAtTheBeast = async () => {
            await chooseOnTheWorkbench(page, { ...blow, letter: null });
            await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        };
        const undo = () => untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        const responses = bench.locator('#expedition-workbench-responses');
        const response = (value) => responses.locator(`input[value="${value}"]`);

        // The beast defends, and is shown defending. The modifier changed
        // sends the form whole, and chooses no response by it.
        await engageAndBeginTheNextTurn(page, dashboard, blow);
        await doOnTheWorkbench(page, dashboard, beastRef, 'defend');
        await aimAtTheBeast();
        await setOnTheWorkbench(page, 'modifier', '1');
        await expect(response('defending')).toBeChecked();

        // It stops defending: no response is shown chosen, and the roll
        // waits for one, saying so.
        await doOnTheWorkbench(page, dashboard, beastRef, 'stopDefending');
        await aimAtTheBeast();
        await expect(responses.locator('input:checked')).toHaveCount(0);
        await expect(bench.locator(ACTION_WAITING)).toBeVisible();
        await expect(bench.locator(ACTION_WHY_NOT)).toHaveText(onTheRecord(dashboard).actionWhyNot);

        // None chosen, and then the stop undone: the stance is the later.
        await chooseAndPaint(page, () => response('none').check());
        await undo();
        await expect(response('defending')).toBeChecked();

        // None chosen again is the later now, and the modifier changed
        // after it leaves it chosen.
        await chooseAndPaint(page, () => response('none').check());
        await setOnTheWorkbench(page, 'modifier', '1');
        await expect(response('none')).toBeChecked();

        // Stopped, and defending once more by an undo. Typed one short of
        // what hits and resolved, the beast defends still: what was shown is
        // kept.
        await doOnTheWorkbench(page, dashboard, beastRef, 'stopDefending');
        await undo();
        const { actions } = onTheRecord(dashboard);
        await aimAtTheBeast();
        await expect(response('defending')).toBeChecked();
        await expect(bench.locator(ACTION_THROWN)).toBeVisible();
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a total that misses without a natural 1').toBeGreaterThan(2);
        await resolveWithAttack(page, face - 1);
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: actions + 1 });
        expect(record.cards[beastRef].chips).toContain(record.defendingWord);
    });

    test('a target who leaves the party on its own page, defending, does not stop the workbench, and comes back with no response chosen (#546)', async ({ page, context }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench target gone');
        expeditionNames.push(name);
        const { dashboard, member, bench } = await aTable(page, name);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]`).getAttribute('value');
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]`).getAttribute('value');
        const responses = bench.locator('#expedition-workbench-responses');
        const aimAtTheMember = async () => {
            await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
            await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(memberRef));
            await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        };

        /** The member defends: engaged by a miss first, in the turn before. */
        const defend = async () => {
            await engageAndBeginTheNextTurn(page, dashboard, { actor: beastRef, target: memberRef });
            await doOnTheWorkbench(page, dashboard, memberRef, 'defend');
        };

        await defend();
        await aimAtTheMember();
        await expect(responses.locator('input[value="defending"]')).toBeChecked();

        // The dashboard, drawn again, shows no target. The actor let go of
        // and chosen again are each taken.
        await outOnThePartyPage(page, context, member, dashboard);
        await expect(bench.locator(`${TARGET} option[value="${memberRef}"]`)).toHaveCount(0);
        await expect(bench.locator(ACTOR)).toHaveValue(beastRef);
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(''));
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        await expect(bench.locator(ACTOR)).toHaveValue(beastRef);

        // Back, with a response chosen this time, and taken out here: added
        // again, they are asked for it anew.
        await addMember(page, member);
        await aimAtTheMember();
        await expect(responses.locator('input:checked')).toHaveCount(0);
        await chooseAndPaint(page, () => responses.locator('input[value="none"]').check());
        await memberRow(page, member).locator('form[action$="/remove/"] button').click();
        await untilPainted(page, EXPEDITION_POSTS.remove, () => page.click(CONFIRM_YES));
        await addMember(page, member);
        await expect(bench.locator(TARGET)).toHaveValue(memberRef);
        await expect(responses.locator('input:checked')).toHaveCount(0);
        await expect(bench.locator(ACTION_WAITING)).toBeVisible();

        // The same with the stance held, None chosen against it, and nothing
        // pressed at the table between going and coming back.
        await defend();
        await aimAtTheMember();
        await chooseAndPaint(page, () => responses.locator('input[value="none"]').check());
        await outOnThePartyPage(page, context, member, dashboard);
        await addMember(page, member);
        await expect(bench.locator(TARGET)).toHaveValue(memberRef);
        await expect(responses.locator('input:checked')).toHaveCount(0);
        expect(onTheRecord(dashboard).cards[memberRef].chips).toEqual([]);
        await chooseAndPaint(page, () => responses.locator('input[value="none"]').check());
    });
});
