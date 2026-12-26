/**
 * The combat workbench of the adventure dashboard (tarmar-studio #427,
 * Spencer's sketch of 2026-12-24): an actor and a target chosen from two
 * lists, both boxes drawn, one of the actor's options and the target's
 * response chosen, each control sending itself as it changes, and each
 * control that cannot be used yet disabled with its reason beside it.
 *
 * Resolve writes the action, its outcome shown first, or with no die held
 * rolls every die and writes it in one press; it waits while a die is still
 * owed of those being thrown at the table. A Resolve then moves the
 * workbench on to the next fighter in the turn's order who can act and has
 * not acted, round to the top of the order, nothing chosen for them, and
 * keeps the action it wrote above the choices until the next Resolve or
 * Undo (issue #520); with nobody left, it stays on the actor, off for them
 * until the next turn. Undo takes back the blow and what was set up for it,
 * the target's stance and the engagement, and puts the workbench back on
 * its actor and target. The damage of a blow resolved is set by hand beside
 * its outcome, and Undo takes the setting back. An option aimed at nobody,
 * the actor's own action, is taken with Nobody the target: no die, no
 * pairing, and Undo hands it back. A blow that fells its target keeps its
 * outcome and the control that sets its damage, and the target set back on
 * their feet is chosen again. A fighter a live battle on the hex board holds
 * is listed and cannot be chosen, the battle linked, and the turn passes
 * over them (issue #522). The stance a target holds already is shown as
 * their response and kept by a Resolve that touched none (issue #539).
 * The response shown is the last thing done about it, on the card or on the
 * workbench (issue #546); a target who leaves the table takes it with them,
 * and the workbench goes on.
 *
 * A blow whose result a test depends on is typed, or bounded so that no
 * throw could fell its target: a felled target reads as not chosen, which
 * would change what the rest of such a test sees. With one member and one
 * beast, a Resolve moves the workbench to the other only while the other
 * can act and has not acted, which a Defend given as the response takes;
 * the tests hold the page to what the server reads.
 *
 * A group of choices is disabled by its fieldset, and an entry of a list
 * by its option, neither of which Playwright's toBeDisabled reads, so the
 * attribute is held to instead.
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
const { readDjangoJson } = require('./django');
const { uniqueName } = require('./unique-name');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWithASword, onTheRecord, COMBAT, WORKBENCH_STATE, stateOnTheWorkbench, setFatigue,
    untilPainted, chooseAndPaint, typeAHit, WORKBENCH_OUTCOME, WORKBENCH_LAST_BLOW,
    WORKBENCH_LINE, chooseThePricedAttack, setOnTheWorkbench, inTheDatabase, memberRow, LOG_ENTRY,
    CONFIRM_YES, DAMAGE_SET, openDamageSet,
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

/**
 * Put a character on the board of a live battle of the Game Master's.
 * @param {string} characterName - the exact name the spec gave them
 * @param {string} battleName
 * @returns {string} the path of the battle's own page
 */
function onALiveBoard(characterName, battleName) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from django.urls import reverse
from battle.services import create_battle
from characters.models import Character
battle = create_battle(
    get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)}),
    name=${JSON.stringify(battleName)}, count=1, seed=3,
    character_ids=(Character.objects.get(name=${JSON.stringify(characterName)}).pk,),
)
print("BATTLE " + json.dumps(reverse("battle:detail", args=[battle.pk])))
`, 'BATTLE');
}

/** Delete the battles of a name, which lets go whoever they hold. */
function deleteBattlesNamed(name) {
    inTheDatabase(`
from battle.models import Battle
Battle.objects.filter(name=${JSON.stringify(name)}).delete()
`);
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

        // Before an actor: Select target, the options and the responses
        // wait, each saying why.
        await expect(bench.locator(TARGET)).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-target-why-not')).toBeVisible();
        const first = await bench.locator('#expedition-workbench-target-why-not').innerText();
        for (const box of ['#expedition-workbench-options', '#expedition-workbench-responses']) {
            await expect(bench.locator(box)).toHaveAttribute('disabled', '');
            await expect(bench.locator(`${box}-why-not`)).toHaveText(first);
        }

        // The actor: the first fighter who can act in the turn's order.
        const actorRef = await bench.locator(`${ACTOR} option:not([disabled])`).nth(1).getAttribute('value');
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
        await expect(bench.locator('#expedition-workbench-responses')).toHaveAttribute('disabled', '');
        // Only what can be chosen is listed (issue #518): no option drawn
        // disabled, and the attack the line prices marked as the attack.
        await expect(bench.locator('#expedition-workbench-options input[name="letter"][disabled]')).toHaveCount(0);
        const pricedLetter = onTheRecord(dashboard).pricedLetter;
        await expect(bench.locator(`[data-option-attack] input[value="${pricedLetter}"]`)).toHaveCount(1);

        // An option aimed at the target: the responses open, with the line.
        const aimed = bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first();
        const letter = await aimed.getAttribute('value');
        await chooseAndPaint(page, () => aimed.check());
        await expect(bench.locator('#expedition-workbench-responses')).not.toHaveAttribute('disabled');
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

    test('dice typed and rolled are held, the choices locked, and Start over lets them go', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench dice');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const actorRef = await bench.locator(`${ACTOR} option:not([disabled])`).nth(1).getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(actorRef));
        const targetRef = await bench.locator(`${TARGET} option:not([disabled])`).nth(1).getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(targetRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        // Roll for me waits for the response, and says why where it stands.
        await expect(bench.locator('#expedition-workbench-roll')).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-dice-why-not')).toBeVisible();
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        await expect(bench.locator('#expedition-workbench-roll')).toBeEnabled();

        // A die thrown at the table: the face the line says hits.
        const face = await bench.locator('#expedition-workbench-line').getAttribute('data-face');
        const box = bench.locator('#expedition-workbench-state');
        await box.locator('input[name="total"]').fill(face);
        await untilPainted(page, EXPEDITION_POSTS.workbenchState, () => box.locator('button[type="submit"]').click());
        await expect(bench.locator('#expedition-workbench-held')).toBeVisible();
        await expect(bench.locator('.expedition-workbench-choices')).toHaveAttribute('disabled', '');
        // Next actor would be refused while the dice are held: disabled,
        // with the reason beside it, the same words as above the choices.
        await expect(bench.locator('#expedition-workbench-next-actor')).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-next-actor')).toHaveAttribute('aria-describedby', 'expedition-workbench-next-why-not');
        await expect(bench.locator('#expedition-workbench-next-why-not')).toHaveText(
            await bench.locator('#expedition-workbench-held').innerText(),
        );
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ pairings: 1, held: [[Number(face)]] });

        // Start over: the dice go, and so does what was set up for them.
        await untilPainted(page, EXPEDITION_POSTS.startOver, () => bench.locator('#expedition-workbench-start-over').click());
        await expect(bench.locator('#expedition-workbench-held')).toHaveCount(0);
        await expect(bench.locator('.expedition-workbench-choices')).not.toHaveAttribute('disabled');
        await expect(bench.locator('#expedition-workbench-next-actor')).toBeEnabled();
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ seats: 0, pairings: 0, held: [], setAside: 0 });

        // Roll for me: every die owed, held with its faces.
        await untilPainted(page, EXPEDITION_POSTS.workbenchRoll, () => bench.locator('#expedition-workbench-roll').click());
        await expect(bench.locator('#expedition-workbench-held-dice')).toBeVisible();
        record = onTheRecord(dashboard);
        // The one pairing's dice, and the faces of each.
        const [held] = record.held;
        expect(held.length).toBeGreaterThan(0);
        record.faces[0].forEach((faces, index) => {
            expect(faces.reduce((sum, die) => sum + die, 0)).toBe(held[index]);
        });
        // Let go, the rolled dice are said in the log, not thrown away unseen.
        await untilPainted(page, EXPEDITION_POSTS.startOver, () => bench.locator('#expedition-workbench-start-over').click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ pairings: 0, setAside: 1 });
    });

    test('the hit typed and its damage rolled, the outcome shown, Resolve, and Undo hands back the stance and the engagement', async ({ page }) => {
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
        // Resolve can be pressed with no die held: the site would roll them.
        await expect(bench.locator('#expedition-workbench-resolve')).toBeEnabled();

        // The hit typed, short of a natural 20, and the damage rolled: the
        // most it can come to is less than the member's Fatigue, so no
        // throw fells them and they stay the target, Defending.
        const face = await bench.locator('#expedition-workbench-line').getAttribute('data-face');
        expect(Number(face)).toBeLessThan(20);
        await stateOnTheWorkbench(page, face);
        let record = onTheRecord(dashboard);
        expect(record.bench.owedMost).toBeLessThan(record.memberFatigue);

        // Every die held: what they would do is shown, nothing written.
        await untilPainted(page, EXPEDITION_POSTS.workbenchRoll, () => bench.locator('#expedition-workbench-roll').click());
        const outcome = bench.locator(WORKBENCH_OUTCOME);
        await expect(outcome).toHaveAttribute('data-written', 'false');
        const lines = await outcome.locator('li').allInnerTexts();
        expect(lines.length).toBeGreaterThan(0);
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 0, pairings: 1, memberDefends: true });

        // Resolve writes what was shown, kept above the choices, and the
        // stance and the engagement stand: the member's card says Defending.
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        const last = bench.locator(WORKBENCH_LAST_BLOW);
        await expect(last).toHaveAttribute('data-written', 'true');
        await expect(last.locator('li')).toHaveText(lines);
        await expect(outcome).toHaveCount(0);
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, held: [[]], memberDefends: true });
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
        await expect(outcome).toHaveCount(0);
    });

    test('Resolve waits for a die still owed, resolves in one press, and is then off for the actor the workbench is on', async ({ page }) => {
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
        const resolve = bench.locator('#expedition-workbench-resolve');

        // A hit thrown at the table: the damage is still owed, and Resolve
        // waits for it, saying so beside itself.
        const face = await bench.locator('#expedition-workbench-line').getAttribute('data-face');
        const box = bench.locator('#expedition-workbench-state');
        await box.locator('input[name="total"]').fill(face);
        await untilPainted(page, EXPEDITION_POSTS.workbenchState, () => box.locator('button[type="submit"]').click());
        await expect(resolve).toBeDisabled();
        await expect(resolve).toHaveAttribute('aria-describedby', 'expedition-workbench-resolve-why-not');
        let record = onTheRecord(dashboard);
        expect(record.resolveWhyNot).not.toBe('');
        await expect(bench.locator('#expedition-workbench-resolve-why-not')).toHaveText(record.resolveWhyNot);
        await untilPainted(page, EXPEDITION_POSTS.startOver, () => bench.locator('#expedition-workbench-start-over').click());

        // No die held: one press rolls every die and writes the line.
        await expect(resolve).toBeEnabled();
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        await expect(bench.locator(WORKBENCH_LAST_BLOW)).toHaveAttribute('data-written', 'true');
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, held: [[]] });

        // The workbench is on the member, who has not acted this turn,
        // with nothing chosen for them; or, when the roll left the member
        // unable to act, still on the beast, its action taken. Either way
        // Resolve and the dice are off, the reason beside them as the
        // server reads it (a target to choose, or the action taken, which
        // points to Next turn), and Next actor as the server reads it.
        await expect(bench.locator(ACTOR)).toHaveValue(record.actor);
        expect(record.resolveWhyNot).not.toBe('');
        await expect(resolve).toBeDisabled();
        await expect(resolve).toHaveAttribute('aria-describedby', 'expedition-workbench-dice-why-not');
        await expect(bench.locator('#expedition-workbench-dice-why-not')).toHaveText(record.resolveWhyNot);
        await expect(bench.locator('#expedition-workbench-roll')).toBeDisabled();
        const nextActor = bench.locator('#expedition-workbench-next-actor');
        await (record.nextActorWhyNot ? expect(nextActor).toBeDisabled() : expect(nextActor).toBeEnabled());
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
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, memberDefends: false });

        // The member, Nobody the target, and Defend: no response to choose,
        // no die to roll or type, and Resolve offered.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(record.nobody));
        const defend = bench.locator(`#expedition-workbench-options input[name="letter"][value="${record.defendLetter}"]`);
        await expect(defend).toBeEnabled();
        await chooseAndPaint(page, () => defend.check());
        await expect(bench.locator('#expedition-workbench-responses')).toHaveAttribute('disabled', '');
        await expect(bench.locator('#expedition-workbench-roll')).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-state')).toHaveCount(0);
        const resolve = bench.locator('#expedition-workbench-resolve');
        await expect(resolve).toBeEnabled();

        // Resolve: one part, the member's, no rolls and no pairing; the
        // stance stands on the record and on the member's box, and the
        // outcome is the line written.
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({
            actions: 2, pairings: 1, memberDefends: true, newestPairing: null, newestSides: 1, newestRolls: 0,
        });
        await expect(bench.locator(WORKBENCH_LAST_BLOW)).toHaveAttribute('data-written', 'true');
        const memberCard = page.locator(COMBAT).locator(`li.expedition-fighter[data-fighter="${memberRef}"]`);
        await expect(memberCard.locator('.expedition-chip', { hasText: record.defendingWord })).toHaveCount(1);
        // The workbench moved on, or stayed on the member with their action
        // taken: Resolve is off with the reason beside it.
        await expect(resolve).toBeDisabled();
        expect(record.resolveWhyNot).not.toBe('');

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

    test('a Resolve moves the workbench to the next actor, the blow kept above the choices, and Undo returns it to its actor and target', async ({ page }) => {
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
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());

        // On the other now, nothing chosen for them; the blow above the
        // choices as the server reads it, with the control that sets its
        // damage, and Next actor still there to press by hand.
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, actor: otherRef, target: '', letter: '', response: '' });
        await expect(bench.locator(ACTOR)).toHaveValue(otherRef);
        await expect(bench.locator(TARGET)).toHaveValue('');
        await expect(bench.locator('#expedition-workbench-options input[name="letter"]')).toHaveCount(0);
        const last = bench.locator(WORKBENCH_LAST_BLOW);
        await expect(last).toHaveAttribute('data-written', 'true');
        await expect(last.locator('.expedition-workbench-outcome-heading')).toHaveText(record.lastBlow.heading);
        await expect(last.locator('.expedition-workbench-outcome-summary')).toHaveText(record.lastBlow.summary);
        await expect(last.locator(LAST_BLOW_DETAILS)).toHaveText(record.lastBlow.details);
        await expect(last.locator(DAMAGE_SET)).toBeVisible();
        await expect(bench.locator(WORKBENCH_OUTCOME)).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-next-actor')).toHaveCount(1);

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

    test('the damage of a blow resolved set by hand, the party row repainted, and Undo takes it back', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench damage');
        expeditionNames.push(name);
        const { dashboard, member, bench } = await aTable(page, name);
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        let record = onTheRecord(dashboard);
        const unhurt = record.memberFatigue;
        const fatigueBox = page.locator(`[data-expedition-card="member-${record.memberId}"] input[name="fatigue"]`);
        await expect(fatigueBox).toHaveValue(String(unhurt));

        // A hit typed, each die the least it can show, so the bite is the
        // same on every run and leaves the member standing: rolled, a
        // natural 1 or 20 would change what the control offers (#527). The
        // control beside the outcome offers to set it, the loss now in its
        // boxes.
        await typeAHit(page);
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        record = onTheRecord(dashboard);
        const rules = record.setting;
        expect(rules.whyNot).toBe('');
        const control = bench.locator(DAMAGE_SET);
        const fatigue = control.locator('input[name="fatigue"]');
        const body = control.locator('input[name="body"]');
        const setButton = control.locator('button[type="submit"]');

        // Folded under one line that names it until it is opened (issue
        // #553); then the boxes and Set on one row, on.
        await expect(control.locator('summary')).toHaveText(`Set the damage to ${member} by hand`);
        await expect(fatigue).toBeHidden();
        await openDamageSet(page);
        await expect(control.locator('fieldset')).not.toHaveAttribute('disabled', '');
        await expect(fatigue).toHaveValue(String(rules.fatigue));
        await expect(body).toHaveValue(String(rules.body));
        await expect(setButton).toBeEnabled();
        // A phone's width too, each as tall as a thumb needs there and the
        // boxes still showing five digits.
        const window = page.viewportSize();
        for (const width of [window.width, 390]) {
            await page.setViewportSize({ width, height: window.height });
            const boxes = [];
            for (const part of [fatigue, body, setButton]) boxes.push(await part.boundingBox());
            const middles = boxes.map((box) => box.y + box.height / 2);
            expect(Math.max(...middles) - Math.min(...middles), `one row at ${width}`).toBeLessThan(3);
            if (width !== 390) continue;
            for (const box of boxes) expect(box.height).toBeGreaterThanOrEqual(44);
            for (const typed of [fatigue, body]) {
                const room = await typed.evaluate((box) => {
                    const drawn = getComputedStyle(box);
                    const ruler = document.createElement('canvas').getContext('2d');
                    ruler.font = drawn.font;
                    return box.clientWidth - parseFloat(drawn.paddingLeft) - parseFloat(drawn.paddingRight)
                        - ruler.measureText('32767').width;
                });
                expect(room, 'room for five digits').toBeGreaterThanOrEqual(0);
            }
        }
        await page.setViewportSize(window);

        // Set with what the blow already takes: said beside Set as an
        // answer, and nothing written.
        const settle = () => untilPainted(page, EXPEDITION_POSTS.workbenchSetDamage, () => setButton.click());
        await settle();
        const note = control.locator('[data-expedition-unchanged]');
        await expect(note).toBeVisible();
        await expect(note).toContainText(member);
        await expect(page.locator(`${COMBAT} [data-expedition-error]:visible`)).toHaveCount(0);
        expect(onTheRecord(dashboard)).toMatchObject({ settings: 0, actions: 1, memberFatigue: unhurt - rules.fatigue });

        // Set to a loss the rules did not give: the record and the party
        // row hold it, and the control stays open.
        const set = rules.fatigue === 2 ? 3 : 2;
        await fatigue.fill(String(set));
        await body.fill('0');
        await settle();
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ settings: 1, actions: 1, memberFatigue: unhurt - set });
        expect(record.setting).toMatchObject({ fatigue: set, body: 0, whyNot: '' });
        await expect(fatigueBox).toHaveValue(String(unhurt - set));
        await expect(fatigue).toHaveValue(String(set));
        await expect(note).toBeHidden();

        // A box is never left empty: emptied, it goes to 0 when it is left;
        // and one still empty when Enter is pressed in it is sent as 0.
        await body.fill('');
        await fatigue.focus();
        await expect(body).toHaveValue('0');
        await fatigue.fill('');
        await untilPainted(page, EXPEDITION_POSTS.workbenchSetDamage, () => fatigue.press('Enter'));
        record = onTheRecord(dashboard);
        expect(record.memberFatigue).toBe(unhurt);
        expect(record.setting).toMatchObject({ fatigue: 0, body: 0 });
        await expect(fatigue).toHaveValue('0');
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(fatigue).toHaveValue(String(set));

        // Undo takes the setting back, and the bite stands as the rules gave it.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ settings: 0, actions: 1, memberFatigue: unhurt - rules.fatigue });
        await expect(fatigueBox).toHaveValue(String(unhurt - rules.fatigue));
        await expect(control.locator('input[name="fatigue"]')).toHaveValue(String(rules.fatigue));
        await expect(control).toHaveAttribute('open', '');

        // The next blow resolved is another: its control starts folded.
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await typeAHit(page);
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        expect(onTheRecord(dashboard)).toMatchObject({ actions: 2 });
        await expect(control).toBeVisible();
        await expect(control).not.toHaveAttribute('open', '');
        await expect(fatigue).toBeHidden();
    });

    test('damage typed for one blow and not set is not in the next blow\'s boxes', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench typed for a blow');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const refOf = (list, kind) => bench.locator(`${list} option[value^="${kind}-"]:not([disabled])`).first().getAttribute('value');
        const resolve = async (choices) => {
            await chooseThePricedAttack(page, dashboard, choices);
            await typeAHit(page);
            await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        };
        const beastRef = await refOf(ACTOR, 'figure');
        const memberRef = await refOf(ACTOR, 'member');
        await resolve({ actor: beastRef, target: memberRef });
        const control = await openDamageSet(page);
        const fatigue = control.locator('input[name="fatigue"]');
        const body = control.locator('input[name="body"]');
        await fatigue.fill('50');
        await body.fill('60');

        // Kept while that blow is the last one, through each choice's redraw.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await expect(fatigue).toHaveValue('50');
        await resolve({ actor: memberRef, target: beastRef });
        const { setting } = onTheRecord(dashboard);
        await expect(fatigue).toHaveValue(String(setting.fatigue));
        await expect(body).toHaveValue(String(setting.body));
        await expect(control).not.toHaveAttribute('open', '');
    });

    test('a loss past the target\'s whole Body is set, shown on the card and in the log, and Undo takes it back', async ({ page }) => {
        // Issue #552: the box stopped at the target's maximum Body.
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench past the pool');
        expeditionNames.push(name);
        const { dashboard, member, bench } = await aTable(page, name);
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        // Unhurt, the row's Body reads its maximum on both sides.
        const body = memberRow(page, member).locator('.expedition-pool-body .expedition-pool-figure');
        const most = Number((await body.textContent()).split('/')[1]);
        await expect(body).toHaveText(`${most}/${most}`);
        await typeAHit(page);
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        let record = onTheRecord(dashboard);
        const rules = record.setting;
        expect(rules.whyNot).toBe('');
        const afterTheBlow = await body.textContent();

        // Three times the whole Body: the box takes it, Set is on, and the
        // card and the log say the true numbers.
        const loss = most * 3;
        const control = await openDamageSet(page);
        const bodyBox = control.locator('input[name="body"]');
        await expect(control.locator('input[max]')).toHaveCount(0);
        await bodyBox.fill(String(loss));
        expect(await bodyBox.evaluate((box) => box.validity.valid)).toBe(true);
        await untilPainted(page, EXPEDITION_POSTS.workbenchSetDamage, () => control.locator('button[type="submit"]').click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ settings: 1, actions: 1 });
        expect(record.setting).toMatchObject({ fatigue: rules.fatigue, body: loss, whyNot: '' });
        expect(record.members[0].body_damage).toBe(loss);
        await expect(body).toHaveText(`${most - loss}/${most}`);
        await expect(bodyBox).toHaveValue(String(loss));
        const line = page.locator(`${LOG_ENTRY}[data-event-kind="${record.kindDamageSet}"]`);
        await expect(line).toHaveCount(1);
        await expect(line.locator('.expedition-log-line')).toHaveText(record.lastBlow.summary);
        await expect(line.locator('.expedition-log-line')).toContainText(String(loss));

        // Undo puts back what the blow had left.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ settings: 0, actions: 1 });
        expect(record.members[0]).toMatchObject({ fatigue_damage: rules.fatigue, body_damage: rules.body });
        await expect(body).toHaveText(afterTheBlow);
        await expect(bodyBox).toHaveValue(String(rules.body));
    });

    test('the damage of a blow is not set by hand once its target has left the party and come back on its own page (#558)', async ({ page, context }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench damage gone');
        expeditionNames.push(name);
        const { dashboard, member, bench } = await aTable(page, name);
        await chooseThePricedAttack(page, dashboard, {
            actor: await bench.locator(`${ACTOR} option[value^="figure-"]`).getAttribute('value'),
            target: await bench.locator(`${ACTOR} option[value^="member-"]`).getAttribute('value'),
        });
        await typeAHit(page);
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        const control = await openDamageSet(page);
        const fields = control.locator('fieldset');
        await expect(fields).not.toHaveAttribute('disabled', '');

        // The blow is still shown, with its target named, and the control is
        // off with the reason a press would be refused in.
        await outOnThePartyPage(page, context, member, dashboard, { andBackIn: true });
        await expect(fields).toHaveAttribute('disabled', '');
        await expect(control.locator('summary')).toContainText(member);
        const { whyNot } = onTheRecord(dashboard).setting;
        expect(whyNot).not.toBe('');
        // Read with the fold shut, as the page drawn anew has it, and open.
        const reason = bench.locator('#expedition-workbench-set-why-not');
        await expect(control).not.toHaveAttribute('open', '');
        await expect(reason).toBeVisible();
        await expect(reason).toHaveText(whyNot);
        await openDamageSet(page);
        await expect(reason).toBeVisible();
    });

    test('a blow that fells its target keeps its outcome and the control, and the damage set lower stands the target up chosen', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench felled');
        expeditionNames.push(name);
        const { dashboard, member, bench } = await aTable(page, name);
        // The member on their last Fatigue.
        await setFatigue(page, member, 1);
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-responses input[value="none"]').check());

        // A hit with the most its damage dice show, typed, fells them.
        await typeAHit(page, 'max');
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        let record = onTheRecord(dashboard);
        expect(record.memberFatigue).toBeLessThan(1);
        expect(record).toMatchObject({ actions: 1, actor: beastRef, target: '' });
        expect(record.unchosenWhyNot).not.toBe('');

        // The member reads as not chosen, is no longer offered as a target
        // (issue #518), and the options say why; the outcome written and
        // the control that sets its damage stay, on, the loss in its boxes.
        await expect(bench.locator(TARGET)).toHaveValue('');
        await expect(bench.locator(`${TARGET} option[value="${memberRef}"]`)).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-options-why-not')).toHaveText(record.unchosenWhyNot);
        const outcome = bench.locator(WORKBENCH_LAST_BLOW);
        await expect(outcome).toHaveAttribute('data-written', 'true');
        const rules = record.setting;
        expect(rules.whyNot).toBe('');
        expect(rules.fatigue).toBeGreaterThan(0);
        const control = await openDamageSet(page);
        await expect(control.locator('fieldset')).not.toHaveAttribute('disabled', '');
        await expect(control.locator('input[name="fatigue"]')).toHaveValue(String(rules.fatigue));

        // Set to nothing: the member keeps their last Fatigue, stands, and
        // is the target again, as the draft still names them.
        await control.locator('input[name="fatigue"]').fill('0');
        await control.locator('input[name="body"]').fill('0');
        await untilPainted(page, EXPEDITION_POSTS.workbenchSetDamage, () => control.locator('button[type="submit"]').click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({
            settings: 1, actions: 1, memberFatigue: 1, actor: beastRef, target: memberRef, unchosenWhyNot: '',
        });
        expect(record.setting).toMatchObject({ fatigue: 0, body: 0, whyNot: '' });
        await expect(bench.locator(TARGET)).toHaveValue(memberRef);
        await expect(outcome).toHaveAttribute('data-written', 'true');
        await expect(control.locator('input[name="fatigue"]')).toHaveValue('0');
    });

    test('a member on the board of a live battle is listed and cannot be chosen, the battle linked, and a whole turn ends at Next turn without them', async ({ page }) => {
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
        const toTheBattle = `a[href="${battlePath}"]`;

        // On their row in Add a character, which adds them all the same.
        await page.goto(dashboard);
        await expect(page.locator('.party-addable-row', { hasText: held }).locator(toTheBattle)).toHaveText(battleName);
        await addMember(page, held);

        // On both their cards, and disabled in both lists with the battle
        // linked beside them.
        await expect(memberRow(page, held).locator(toTheBattle)).toHaveText(battleName);
        await expect(page.locator(COMBAT).locator('li.expedition-fighter', { hasText: held }).locator(toTheBattle)).toHaveText(battleName);
        await expect(memberRow(page, member).locator(toTheBattle)).toHaveCount(0);
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(beastRef));
        for (const list of [ACTOR, TARGET]) {
            const entry = bench.locator(`${list} option`, { hasText: held });
            await expect(entry).toHaveCount(1);
            await expect(entry).toHaveAttribute('disabled', '');
            await expect(bench.locator(list)).toHaveAttribute('aria-describedby', 'expedition-workbench-in-battle');
        }
        const heldRef = await bench.locator(`${ACTOR} option`, { hasText: held }).getAttribute('value');
        await expect(bench.locator('#expedition-workbench-in-battle').locator(toTheBattle)).toHaveText(battleName);

        // A whole turn, each blow typed one short of what hits, so nobody
        // falls: the workbench goes from the one to the other, and then
        // stays, pointing to Next turn, though the held member never acted.
        for (const [actor, target] of [[beastRef, memberRef], [memberRef, beastRef]]) {
            await chooseThePricedAttack(page, dashboard, { actor, target });
            const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
            expect(face, 'a total that misses without a natural 1').toBeGreaterThan(2);
            await stateOnTheWorkbench(page, face - 1);
            await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
            await expect(bench.locator(ACTOR)).toHaveValue(memberRef);
        }
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 2, actor: memberRef });
        expect(record.actor).not.toBe(heldRef);
        await expect(bench.locator('#expedition-workbench-next-actor')).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-resolve')).toBeDisabled();
        const why = bench.locator('#expedition-workbench-dice-why-not');
        await expect(why).toHaveText(record.resolveWhyNot);
        await expect(why).toContainText(await page.locator('#expedition-next-turn').innerText());

        // Brought down far enough to owe a survival save, which is the
        // battle's to roll: the save is off on both their cards, and so is
        // the Undo that would write to their record, each saying why.
        const heldRow = memberRow(page, held);
        const most = await heldRow.locator('input[name="fatigue"]').getAttribute('max');
        await setFatigue(page, held, -Number(most));
        const undo = page.locator('#expedition-undo');
        const saves = [
            heldRow.locator('form[action$="/survival-save/"] button'),
            page.locator(`${COMBAT} [data-save-due="${heldRef}"] button`),
        ];
        for (const button of [...saves, undo]) {
            await expect(button).toBeDisabled();
            await expect(page.locator(`#${await button.getAttribute('aria-describedby')}`)).toBeVisible();
        }

        // The link opens the battle's own page. With the battle gone, the
        // member can be chosen again, their save rolled and the line undone,
        // and nothing names it.
        await heldRow.locator(toTheBattle).click();
        await expect(page).toHaveURL(new RegExp(`${battlePath}$`));
        deleteBattlesNamed(battleName);
        await page.goto(dashboard);
        for (const button of [...saves, undo]) await expect(button).toBeEnabled();
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => undo.click());
        await expect(page.locator(`${BENCH} ${ACTOR} option[value="${heldRef}"]`)).not.toHaveAttribute('disabled');
        await expect(page.locator(toTheBattle)).toHaveCount(0);
    });

    test('a target already defending is shown defending, and a Resolve with no response touched leaves them so', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench defending');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]`).getAttribute('value');
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]`).getAttribute('value');
        const defend = page.locator(`${COMBAT} li.expedition-fighter[data-fighter="${beastRef}"] form:has(input[name="stance"][value="defending"])`);
        await untilPainted(page, EXPEDITION_POSTS.stance, () => defend.locator('button').click());

        // The member's attack on the beast: Defend is offered and chosen
        // before any response is, and Resolve waits for nothing.
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(beastRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        await expect(bench.locator('#expedition-workbench-responses input[value="defending"]')).toBeChecked();
        await expect(bench.locator('#expedition-workbench-resolve')).toBeEnabled();

        // Typed one short of what hits, and resolved: still defending.
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a total that misses without a natural 1').toBeGreaterThan(2);
        await stateOnTheWorkbench(page, face - 1);
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1 });
        expect(record.cards[beastRef].chips).toContain(record.defendingWord);
    });

    test('the response follows the target\'s card and the workbench, whichever was last, and Resolve keeps what is shown (#546)', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench last act');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]`).getAttribute('value');
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]`).getAttribute('value');
        /** Press the beast's own button for a stance: takes it, or lets it go. */
        const onTheCard = (stance) => untilPainted(page, EXPEDITION_POSTS.stance, () => page.locator(
            `${COMBAT} li.expedition-fighter[data-fighter="${beastRef}"] form:has(input[name="stance"][value="${stance}"]) button`,
        ).click());
        const responses = bench.locator('#expedition-workbench-responses');
        const response = (value) => responses.locator(`input[value="${value}"]`);
        const resolve = bench.locator('#expedition-workbench-resolve');

        // Defending on its card, the beast is shown defending. The modifier
        // changed sends the form whole, and chooses no response by it.
        await onTheCard('defending');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(beastRef));
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-options [data-option-attack] input[name="letter"]').check());
        await setOnTheWorkbench(page, 'modifier', '1');
        await expect(response('defending')).toBeChecked();

        // Stop defending, on the card: no response is shown chosen, and
        // Resolve waits for one, saying so.
        await onTheCard('defending');
        await expect(responses.locator('input:checked')).toHaveCount(0);
        await expect(resolve).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-dice-why-not')).toHaveText(onTheRecord(dashboard).benchWhyNot);

        // None chosen on the workbench, and then a Dodge taken on the card:
        // the Dodge is the later.
        await chooseAndPaint(page, () => response('none').check());
        await onTheCard('dodging');
        await expect(response('dodging')).toBeChecked();

        // None chosen again is the later now, and the modifier changed
        // after it leaves it chosen.
        await chooseAndPaint(page, () => response('none').check());
        await setOnTheWorkbench(page, 'modifier', '0');
        await expect(response('none')).toBeChecked();

        // Defending once more, on the card. Typed one short of what hits
        // and resolved, the beast defends still: what was shown is kept.
        await onTheCard('defending');
        await expect(response('defending')).toBeChecked();
        await expect(resolve).toBeEnabled();
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a total that misses without a natural 1').toBeGreaterThan(2);
        await stateOnTheWorkbench(page, face - 1);
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        const record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1 });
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

        const defend = () => untilPainted(page, EXPEDITION_POSTS.stance, () => page.locator(
            `${COMBAT} li.expedition-fighter[data-fighter="${memberRef}"] form:has(input[name="stance"][value="defending"]) button`,
        ).click());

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
        await expect(bench.locator('#expedition-workbench-resolve')).toBeDisabled();

        // The same with the stance held, None chosen against it, and nothing
        // pressed at the table between going and coming back.
        await defend();
        await chooseAndPaint(page, () => responses.locator('input[value="none"]').check());
        await outOnThePartyPage(page, context, member, dashboard);
        await addMember(page, member);
        await expect(bench.locator(TARGET)).toHaveValue(memberRef);
        await expect(responses.locator('input:checked')).toHaveCount(0);
        expect(onTheRecord(dashboard).cards[memberRef].chips).toEqual([]);
        await chooseAndPaint(page, () => responses.locator('input[value="none"]').check());
    });
});
