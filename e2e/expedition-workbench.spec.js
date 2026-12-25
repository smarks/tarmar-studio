/**
 * The combat workbench of the adventure dashboard (tarmar-studio #427,
 * Spencer's sketch of 2026-12-24): an actor and a target chosen from two
 * lists, both boxes drawn, one of the actor's options and the target's
 * response chosen, each control sending itself as it changes, and each
 * control that cannot be used yet disabled with its reason beside it.
 *
 * Resolve writes the action, its outcome shown first, or with no die held
 * rolls every die and writes it in one press; it waits while a die is still
 * owed of those being thrown at the table, and once the actor has acted it
 * is off until Next actor. Undo takes back the blow and what was set up for
 * it: the target's stance and the engagement. The damage of a blow resolved
 * is set by hand beside its outcome, and Undo takes the setting back. An
 * option aimed at nobody, the actor's own action, is taken with Nobody the
 * target: no die, no pairing, and Undo hands it back. The Game Master's
 * "act again" waits until the actor has acted, then lifts the refusal for
 * one more action; Undo of that action takes the leave back with it.
 *
 * A group of choices is disabled by its fieldset, which Playwright's
 * toBeDisabled does not read, so the attribute is held to instead.
 *
 * No number is this file's. What the page shows is held to what the server
 * reads for the same choices, asked through a Django shell
 * (expeditions.workbench.reading). No control is found by what it says: the
 * dashboard's words are configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWithASword, expeditionIdOf, COMBAT,
} = require('./expedition');

const BENCH = '#expedition-workbench';
const ACTOR = '#expedition-workbench-actor';
const TARGET = '#expedition-workbench-target';

/** What the server reads for the Game Master's draft now. */
function onTheRecord(dashboard) {
    const id = expeditionIdOf(dashboard);
    return readDjangoJson(`
import json
from tarmar_engine.actions import ENGAGED_OPTIONS
from expeditions import damage_set, workbench
from expeditions.resolve import PAYLOAD_PAIRING, PAYLOAD_SEATS, ROLLS
from expeditions.combat import members_at_the_table
from expeditions.models import Expedition, Pairing, Seat
from expeditions.seating import DEFENDING
from expeditions.wording import words

expedition = Expedition.objects.get(pk=${id})
draft = expedition.workbenches.first()
read = workbench.reading(expedition, draft.game_master) if draft else None
pairing = Pairing.objects.filter(expedition=expedition).first()
member_seat = Seat.objects.filter(expedition=expedition, member__isnull=False).first()
member = next(iter(members_at_the_table(expedition)), None)
action = expedition.events.filter(kind="action", undone_at__isnull=True).order_by("-sequence").first()
setting = damage_set.setting(expedition, action) if action else None
print("WORKBENCH " + json.dumps({
    "nobody": workbench.NOBODY,
    "defendLetter": next(letter for letter, name in ENGAGED_OPTIONS.items() if name == "DEFEND"),
    # The newest action's line: the pairing it was for, its sides and rolls.
    "newestPairing": action.payload.get(PAYLOAD_PAIRING) if action else None,
    "newestSides": len(action.payload.get(PAYLOAD_SEATS, [])) if action else 0,
    "newestRolls": len(action.payload.get(ROLLS, [])) if action else 0,
    "actor": read.actor if read else "",
    "target": read.target if read else "",
    "letter": read.letter if read else "",
    "response": read.response if read else "",
    "line": read.exchange.line if read and read.exchange and read.priced else "",
    "seats": Seat.objects.filter(expedition=expedition).count(),
    "pairings": Pairing.objects.filter(expedition=expedition).count(),
    "held": pairing.stated if pairing else [],
    "faces": pairing.held_faces if pairing else [],
    "setAside": expedition.events.filter(kind="dice_set_aside").count(),
    "actions": expedition.events.filter(kind="action", undone_at__isnull=True).count(),
    "memberDefends": bool(member_seat and member_seat.table_state.get(DEFENDING)),
    "defendingWord": words().combat_panel.defending,
    "resolveWhyNot": read.resolve_why_not if read else "",
    "nextActorWhyNot": read.next_actor_why_not if read else "",
    "settings": expedition.events.filter(kind="damage_set", undone_at__isnull=True).count(),
    "leaves": expedition.events.filter(kind="act_again", undone_at__isnull=True).count(),
    "actAgainWhyNot": read.act_again_why_not if read else "",
    "memberId": member.pk if member else None,
    "memberFatigue": member.current_fatigue if member else None,
    "setting": {
        "fatigue": setting.fatigue,
        "body": setting.body,
        "mostFatigue": setting.most_fatigue,
        "whyNot": setting.why_not,
    } if setting else None,
}))
`, 'WORKBENCH');
}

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
    return { dashboard, bench: page.locator(COMBAT).locator(BENCH) };
}

test.describe('The adventure dashboard: the combat workbench', () => {
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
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
        await expect(bench.locator('#expedition-workbench-options')).toHaveAttribute('disabled', '');

        // The actor: the first fighter who can act in the Actions order.
        const actorRef = await bench.locator(`${ACTOR} option:not([disabled])`).nth(1).getAttribute('value');
        await untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, () => bench.locator(ACTOR).selectOption(actorRef));
        await expect(bench.locator(ACTOR)).toHaveValue(actorRef);
        await expect(bench.locator('#expedition-workbench-actor-box .expedition-workbench-stats')).toBeVisible();
        await expect(bench.locator(TARGET)).toBeEnabled();

        // The target: the other fighter.
        const targetRef = await bench.locator(`${TARGET} option:not([disabled])`).nth(1).getAttribute('value');
        await untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, () => bench.locator(TARGET).selectOption(targetRef));
        await expect(bench.locator('#expedition-workbench-target-box .expedition-workbench-stats')).toBeVisible();
        await expect(bench.locator('#expedition-workbench-responses')).toHaveAttribute('disabled', '');

        // An option aimed at the target: the responses open, with the line.
        const aimed = bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first();
        const letter = await aimed.getAttribute('value');
        await untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, () => aimed.check());
        await expect(bench.locator('#expedition-workbench-responses')).not.toHaveAttribute('disabled');
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actor: actorRef, target: targetRef, letter });
        await expect(bench.locator('#expedition-workbench-line')).toHaveText(record.line);

        // A response: the line is the server's for it.
        const none = bench.locator('#expedition-workbench-responses input[value="none"]');
        await untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, () => none.check());
        record = onTheRecord(dashboard);
        expect(record.response).toBe('none');
        await expect(bench.locator('#expedition-workbench-responses input[value="none"]')).toBeChecked();
        await expect(bench.locator('#expedition-workbench-line')).toHaveText(record.line);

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
        const choose = (act) => untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, act);
        const actorRef = await bench.locator(`${ACTOR} option:not([disabled])`).nth(1).getAttribute('value');
        await choose(() => bench.locator(ACTOR).selectOption(actorRef));
        const targetRef = await bench.locator(`${TARGET} option:not([disabled])`).nth(1).getAttribute('value');
        await choose(() => bench.locator(TARGET).selectOption(targetRef));
        await choose(() => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        // Roll dice waits for the response, and says why where it stands.
        await expect(bench.locator('#expedition-workbench-roll')).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-dice-why-not')).toBeVisible();
        await choose(() => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        await expect(bench.locator('#expedition-workbench-roll')).toBeEnabled();

        // A die thrown at the table: the face the line says hits.
        const face = await bench.locator('#expedition-workbench-line').getAttribute('data-face');
        const box = bench.locator('#expedition-workbench-state');
        await box.locator('input[name="total"]').fill(face);
        await untilAnswered(page, EXPEDITION_POSTS.workbenchState, () => box.locator('button[type="submit"]').click());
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
        expect(record).toMatchObject({ pairings: 1, held: [Number(face)] });

        // Start over: the dice go, and so does what was set up for them.
        await untilAnswered(page, EXPEDITION_POSTS.startOver, () => bench.locator('#expedition-workbench-start-over').click());
        await expect(bench.locator('#expedition-workbench-held')).toHaveCount(0);
        await expect(bench.locator('.expedition-workbench-choices')).not.toHaveAttribute('disabled');
        await expect(bench.locator('#expedition-workbench-next-actor')).toBeEnabled();
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ seats: 0, pairings: 0, held: [], setAside: 0 });

        // Roll dice: every die owed, held with its faces.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchRoll, () => bench.locator('#expedition-workbench-roll').click());
        await expect(bench.locator('#expedition-workbench-held-dice')).toBeVisible();
        record = onTheRecord(dashboard);
        expect(record.held.length).toBeGreaterThan(0);
        record.faces.forEach((faces, index) => {
            expect(faces.reduce((sum, die) => sum + die, 0)).toBe(record.held[index]);
        });
        // Let go, the rolled dice are said in the log, not thrown away unseen.
        await untilAnswered(page, EXPEDITION_POSTS.startOver, () => bench.locator('#expedition-workbench-start-over').click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ pairings: 0, setAside: 1 });
    });

    test('dice rolled, the outcome shown, Resolve, and Undo hands back the stance and the engagement', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench resolve');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const choose = (act) => untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, act);
        // The beast against the member, who Defends.
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(TARGET).selectOption(memberRef));
        await choose(() => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        const defend = bench.locator('#expedition-workbench-responses input[value="defending"]');
        await expect(defend).toBeEnabled();
        await choose(() => defend.check());
        // Resolve can be pressed with no die held: the site would roll them.
        await expect(bench.locator('#expedition-workbench-resolve')).toBeEnabled();

        // Every die rolled: what they would do is shown, nothing written.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchRoll, () => bench.locator('#expedition-workbench-roll').click());
        const outcome = bench.locator('#expedition-workbench-outcome');
        await expect(outcome).toHaveAttribute('data-written', 'false');
        const lines = await outcome.locator('li').allInnerTexts();
        expect(lines.length).toBeGreaterThan(0);
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 0, pairings: 1, memberDefends: true });

        // Resolve writes what was shown, and the stance and the engagement stand.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        await expect(outcome).toHaveAttribute('data-written', 'true');
        await expect(outcome.locator('li')).toHaveText(lines);
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, held: [], memberDefends: true });
        await expect(page.locator(COMBAT).locator('.expedition-pairing')).toHaveCount(1);
        await expect(bench.locator('#expedition-workbench-target-box .expedition-chip', { hasText: record.defendingWord })).toHaveCount(1);

        // Undo: the blow, the stance and the engagement are gone, on the
        // page and on the record.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 0, pairings: 0, seats: 0, memberDefends: false });
        await expect(page.locator(COMBAT).locator('.expedition-pairing')).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-target-box .expedition-chip', { hasText: record.defendingWord })).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-outcome')).toHaveCount(0);
    });

    test('Resolve waits for a die still owed, resolves in one press, and is then off until Next actor', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench one press');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const choose = (act) => untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, act);
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(TARGET).selectOption(memberRef));
        await choose(() => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await choose(() => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        const resolve = bench.locator('#expedition-workbench-resolve');

        // A hit thrown at the table: the damage is still owed, and Resolve
        // waits for it, saying so beside itself.
        const face = await bench.locator('#expedition-workbench-line').getAttribute('data-face');
        const box = bench.locator('#expedition-workbench-state');
        await box.locator('input[name="total"]').fill(face);
        await untilAnswered(page, EXPEDITION_POSTS.workbenchState, () => box.locator('button[type="submit"]').click());
        await expect(resolve).toBeDisabled();
        await expect(resolve).toHaveAttribute('aria-describedby', 'expedition-workbench-resolve-why-not');
        let record = onTheRecord(dashboard);
        expect(record.resolveWhyNot).not.toBe('');
        await expect(bench.locator('#expedition-workbench-resolve-why-not')).toHaveText(record.resolveWhyNot);
        await untilAnswered(page, EXPEDITION_POSTS.startOver, () => bench.locator('#expedition-workbench-start-over').click());

        // No die held: one press rolls every die and writes the line.
        await expect(resolve).toBeEnabled();
        await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        await expect(bench.locator('#expedition-workbench-outcome')).toHaveAttribute('data-written', 'true');
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, held: [] });

        // The actor has taken their action: Resolve and the dice are off,
        // the reason beside them as the server reads it (pointing to Next
        // actor, or to Next turn when nobody after can act), and Next actor
        // as the server reads it.
        expect(record.resolveWhyNot).not.toBe('');
        await expect(resolve).toBeDisabled();
        await expect(resolve).toHaveAttribute('aria-describedby', 'expedition-workbench-dice-why-not');
        await expect(bench.locator('#expedition-workbench-dice-why-not')).toHaveText(record.resolveWhyNot);
        await expect(bench.locator('#expedition-workbench-roll')).toBeDisabled();
        const nextActor = bench.locator('#expedition-workbench-next-actor');
        await (record.nextActorWhyNot ? expect(nextActor).toBeDisabled() : expect(nextActor).toBeEnabled());
    });

    test('act again waits until the actor has acted, allows one more action, and Undo takes it back with that action', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench act again');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const choose = (act) => untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, act);
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(TARGET).selectOption(memberRef));
        await choose(() => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await choose(() => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        const resolve = bench.locator('#expedition-workbench-resolve');
        const actAgain = bench.locator('#expedition-workbench-act-again');
        const why = bench.locator('#expedition-workbench-act-again-why-not');

        // Before the actor has acted there is nothing to lift: off, the
        // reason beside it as the server reads it.
        let record = onTheRecord(dashboard);
        expect(record.actAgainWhyNot).not.toBe('');
        await expect(actAgain).toBeDisabled();
        await expect(actAgain).toHaveAttribute('aria-describedby', 'expedition-workbench-act-again-why-not');
        await expect(why).toHaveText(record.actAgainWhyNot);

        // Acted: Resolve is off and act again is on.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        await expect(resolve).toBeDisabled();
        await expect(actAgain).toBeEnabled();
        await expect(why).toHaveCount(0);

        // Pressed: the log says so, Resolve is on for one more action, and
        // act again is off, saying the leave is already given.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchActAgain, () => actAgain.click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, leaves: 1, resolveWhyNot: '' });
        await expect(resolve).toBeEnabled();
        await expect(actAgain).toBeDisabled();
        await expect(why).toHaveText(record.actAgainWhyNot);

        // The second action uses it: Resolve is off again.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 2, leaves: 1 });
        expect(record.resolveWhyNot).not.toBe('');
        await expect(resolve).toBeDisabled();

        // Undo takes back the second action and the leave with it: the
        // actor has acted once, and act again is on to be given anew.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, leaves: 0, actAgainWhyNot: '' });
        expect(record.resolveWhyNot).not.toBe('');
        await expect(resolve).toBeDisabled();
        await expect(actAgain).toBeEnabled();
    });

    test('Defend with Nobody the target is taken with no die and no pairing, and Undo hands the stance back', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench own action');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const choose = (act) => untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, act);
        // The beast's blow at the member, resolved: the two are engaged, so
        // the member is offered Defend.
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(TARGET).selectOption(memberRef));
        await choose(() => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await choose(() => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        let record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, memberDefends: false });

        // The member, Nobody the target, and Defend: no response to choose,
        // no die to roll or type, and Resolve offered.
        await choose(() => bench.locator(ACTOR).selectOption(memberRef));
        await choose(() => bench.locator(TARGET).selectOption(record.nobody));
        const defend = bench.locator(`#expedition-workbench-options input[name="letter"][value="${record.defendLetter}"]`);
        await expect(defend).toBeEnabled();
        await choose(() => defend.check());
        await expect(bench.locator('#expedition-workbench-responses')).toHaveAttribute('disabled', '');
        await expect(bench.locator('#expedition-workbench-roll')).toBeDisabled();
        await expect(bench.locator('#expedition-workbench-state')).toHaveCount(0);
        const resolve = bench.locator('#expedition-workbench-resolve');
        await expect(resolve).toBeEnabled();

        // Resolve: one part, the member's, no rolls and no pairing; the
        // stance stands on the record and on the member's box, and the
        // outcome is the line written.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({
            actions: 2, pairings: 1, memberDefends: true, newestPairing: null, newestSides: 1, newestRolls: 0,
        });
        await expect(bench.locator('#expedition-workbench-outcome')).toHaveAttribute('data-written', 'true');
        await expect(bench.locator('#expedition-workbench-actor-box .expedition-chip', { hasText: record.defendingWord })).toHaveCount(1);
        // Their action taken, Resolve is off with the reason beside it.
        await expect(resolve).toBeDisabled();
        expect(record.resolveWhyNot).not.toBe('');

        // Undo: the stance goes, the beast's blow and its pairing stay.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ actions: 1, pairings: 1, memberDefends: false });
        await expect(bench.locator('#expedition-workbench-actor-box .expedition-chip', { hasText: record.defendingWord })).toHaveCount(0);
        await expect(resolve).toBeEnabled();
    });

    test('the damage of a blow resolved set by hand, the party row repainted, and Undo takes it back', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench damage');
        expeditionNames.push(name);
        const { dashboard, bench } = await aTable(page, name);
        const choose = (act) => untilAnswered(page, EXPEDITION_POSTS.workbenchChoose, act);
        const beastRef = await bench.locator(`${ACTOR} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(ACTOR).selectOption(beastRef));
        const memberRef = await bench.locator(`${TARGET} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await choose(() => bench.locator(TARGET).selectOption(memberRef));
        await choose(() => bench.locator('#expedition-workbench-options input[name="letter"]:not([disabled])').first().check());
        await choose(() => bench.locator('#expedition-workbench-responses input[value="none"]').check());
        let record = onTheRecord(dashboard);
        const unhurt = record.memberFatigue;
        const fatigueBox = page.locator(`[data-expedition-card="member-${record.memberId}"] input[name="fatigue"]`);
        await expect(fatigueBox).toHaveValue(String(unhurt));

        // The site rolls every die; whatever the bite did, the control
        // beside the outcome offers to set it, the loss now in its boxes.
        await untilAnswered(page, EXPEDITION_POSTS.workbenchResolve, () => bench.locator('#expedition-workbench-resolve').click());
        record = onTheRecord(dashboard);
        const rules = record.setting;
        expect(rules.whyNot).toBe('');
        const control = bench.locator('#expedition-workbench-set');
        await expect(control.locator('fieldset')).not.toHaveAttribute('disabled', '');
        await expect(control.locator('input[name="fatigue"]')).toHaveValue(String(rules.fatigue));
        await expect(control.locator('input[name="fatigue"]')).toHaveAttribute('max', String(rules.mostFatigue));

        // Set to a loss the rules did not give: the record and the party
        // row hold it.
        // Set waits, its reason beside it, until a box differs from the
        // loss now, and waits again when the box is put back.
        const setButton = control.locator('button[type="submit"]');
        const unchanged = control.locator('#expedition-workbench-set-unchanged');
        await expect(setButton).toBeDisabled();
        await expect(unchanged).toBeVisible();
        const set = rules.fatigue === 2 ? 3 : 2;
        await control.locator('input[name="fatigue"]').fill(String(set));
        await expect(setButton).toBeEnabled();
        await expect(unchanged).toBeHidden();
        await control.locator('input[name="fatigue"]').fill(String(rules.fatigue));
        await expect(setButton).toBeDisabled();
        await expect(unchanged).toBeVisible();
        await control.locator('input[name="fatigue"]').fill(String(set));
        await control.locator('input[name="body"]').fill('0');
        await untilAnswered(page, EXPEDITION_POSTS.workbenchSetDamage, () => control.locator('button[type="submit"]').click());
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ settings: 1, actions: 1, memberFatigue: unhurt - set });
        expect(record.setting).toMatchObject({ fatigue: set, body: 0, whyNot: '' });
        await expect(fatigueBox).toHaveValue(String(unhurt - set));
        await expect(control.locator('input[name="fatigue"]')).toHaveValue(String(set));

        // Undo takes the setting back, and the bite stands as the rules gave it.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheRecord(dashboard);
        expect(record).toMatchObject({ settings: 0, actions: 1, memberFatigue: unhurt - rules.fatigue });
        await expect(fatigueBox).toHaveValue(String(unhurt - rules.fatigue));
        await expect(control.locator('input[name="fatigue"]')).toHaveValue(String(rules.fatigue));
    });
});
