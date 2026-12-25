/**
 * The combat workbench of the adventure dashboard (tarmar-studio #427,
 * Spencer's sketch of 2026-12-24): an actor and a target chosen from two
 * lists, both boxes drawn, one of the actor's options and the target's
 * response chosen, each control sending itself as it changes, and each
 * control that cannot be used yet disabled with its reason beside it.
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
from expeditions import workbench
from expeditions.models import Expedition, Pairing, Seat

expedition = Expedition.objects.get(pk=${id})
draft = expedition.workbenches.first()
read = workbench.reading(expedition, draft.game_master) if draft else None
print("WORKBENCH " + json.dumps({
    "actor": read.actor if read else "",
    "target": read.target if read else "",
    "letter": read.letter if read else "",
    "response": read.response if read else "",
    "line": read.exchange.line if read and read.exchange and read.priced else "",
    "seats": Seat.objects.filter(expedition=expedition).count(),
    "pairings": Pairing.objects.filter(expedition=expedition).count(),
}))
`, 'WORKBENCH');
}

test.describe('The adventure dashboard: the combat workbench', () => {
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    test('an actor, a target, an option and a response chosen, and nothing at the table changed', async ({ page }) => {
        test.setTimeout(180000);
        const member = uniqueName('Swordhand');
        const name = uniqueName('E2E Workbench');
        expeditionNames.push(name);
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const bench = page.locator(COMBAT).locator(BENCH);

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
});
