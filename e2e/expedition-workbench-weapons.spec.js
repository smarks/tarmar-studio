/**
 * Weapons on the combat workbench (tarmar-studio #524): a fighter carrying
 * two weapons starts the fight with the sheet's weapon in hand, changes to
 * the other as an option of theirs, chosen with the target they face, and
 * the next blow is struck with it. Undo takes a change back.
 *
 * In melee, the rules give CHANGE WEAPON: drop the weapon in hand and
 * ready the other (tarmar_engine.actions). It is the fighter's own action:
 * no response, no die, and Resolve takes it at once and moves on (#520).
 *
 * No number or word is this file's. What the page shows is held to what the
 * server reads for the same choices, asked through a Django shell
 * (expeditions.workbench.reading). No control is found by what it says: the
 * dashboard's words are configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter, POSTS,
} = require('./fixtures');
const { PHONE_SCREEN, inEitherFont, expectTouchTarget } = require('./phone-layout');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWith, COMBAT, untilPainted, chooseAndPaint, expeditionIdOf, WORKBENCH_LAST_BLOW,
    beginNextTurn,
} = require('./expedition');

const BENCH = '#expedition-workbench';
const ACTOR = '#expedition-workbench-actor';
const TARGET = '#expedition-workbench-target';
const OPTIONS = '#expedition-workbench-options';
const ACTOR_WEAPON = '#expedition-workbench-actor-box .expedition-fighter-weapon';
/** The member's two weapons, the first in hand, by the loaded canon's ids. */
const WEAPONS = ['broadsword', 'mace'];

/**
 * What the server reads of the Game Master's workbench: the actor's weapon
 * in hand and the box's line for it, the options the page lists with their
 * names, the engine's letter for CHANGE WEAPON, the name and details of the
 * option chosen, and the newest action.
 * @param {string} dashboard - the dashboard's path
 */
function onTheBench(dashboard) {
    return readDjangoJson(`
import json
from tarmar_engine.actions import ENGAGED_OPTIONS
from expeditions import workbench
from expeditions.models import KIND_ACTION, Expedition
from expeditions.resolve import PAYLOAD_AIMED, PAYLOAD_LETTER, PAYLOAD_PAIRING
from expeditions.wording import words

expedition = Expedition.objects.get(pk=${expeditionIdOf(dashboard)})
draft = expedition.workbenches.first()
bench = workbench.reading(expedition, draft.game_master)
figure = bench.actor_box.card.figure if bench.actor_box else None
action = expedition.events.filter(kind=KIND_ACTION, undone_at__isnull=True).order_by("-sequence").first()
print("BENCH " + json.dumps({
    "actor": bench.actor,
    "target": bench.target,
    "inHand": figure.weapon.item_id if figure else None,
    "inHandLine": words().party_panel.in_hand.format(weapon=figure.weapon.name) if figure else None,
    "inHandName": figure.weapon.name if figure else None,
    "options": {option.letter: option.name for option in bench.shown_options},
    "change": next(letter for letter, name in ENGAGED_OPTIONS.items() if name == "CHANGE WEAPON"),
    "attack": next((
        {"name": option.name, "details": option.details} for option in bench.options if option.chosen
    ), None),
    "resolveWhyNot": bench.resolve_why_not,
    "actions": expedition.events.filter(kind=KIND_ACTION, undone_at__isnull=True).count(),
    "newest": {
        "letter": action.payload[PAYLOAD_LETTER],
        "pairing": action.payload[PAYLOAD_PAIRING],
        "aimed": action.payload.get(PAYLOAD_AIMED),
    } if action else None,
}))
`, 'BENCH');
}

/**
 * One piece of a choice's words stands on the lines under another, starting
 * where it does and no bolder.
 * @param {import('@playwright/test').Locator} above
 * @param {import('@playwright/test').Locator} beneath
 * @param {{smaller?: boolean}} [how] - smaller: whether its letters are smaller.
 */
async function expectBeneath(above, beneath, { smaller = true } = {}) {
    await expect(beneath).toBeVisible();
    const look = (node) => {
        const box = node.getBoundingClientRect();
        const style = getComputedStyle(node);
        return {
            top: box.top, bottom: box.bottom, left: box.left, size: parseFloat(style.fontSize), weight: Number(style.fontWeight),
        };
    };
    const [first, second] = [await above.evaluate(look), await beneath.evaluate(look)];
    expect(second.top).toBeGreaterThanOrEqual(first.bottom - 1);
    expect(Math.abs(second.left - first.left)).toBeLessThanOrEqual(1);
    expect(second.weight).toBe(400);
    if (smaller) expect(second.size).toBeLessThan(first.size);
}

test.describe('The adventure dashboard: weapons on the combat workbench', () => {
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    test('the sheet\'s weapon is in hand, a change to the other is taken and undone, and the next blow uses it', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Workbench weapons');
        expeditionNames.push(name);
        const member = uniqueName('Twohander');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWith(member, WEAPONS);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const bench = page.locator(COMBAT).locator(BENCH);

        // The member chosen: the first weapon in hand, as the sheet has it.
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        let record = onTheBench(dashboard);
        expect(record.inHand).toBe(WEAPONS[0]);
        await expect(bench.locator(ACTOR_WEAPON)).toHaveText(record.inHandLine);

        // Facing the beast in melee, the change is among the options,
        // in the server's words, beside the attack.
        const beastRef = await bench.locator(`${TARGET} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(beastRef));
        record = onTheBench(dashboard);
        const change = bench.locator(`${OPTIONS} input[name="letter"][value="${record.change}"]`);
        await expect(change).toBeEnabled();
        await expect(bench.locator(`${OPTIONS} label[data-option="${record.change}"]`)).toContainText(record.options[record.change]);

        // Chosen: nothing to respond to, no die, and Resolve offered.
        await chooseAndPaint(page, () => change.check());
        await expect(bench.locator('#expedition-workbench-responses input')).toHaveCount(0);
        await expect(bench.locator('#expedition-workbench-roll')).toHaveCount(0);
        const resolve = bench.locator('#expedition-workbench-resolve');
        await expect(resolve).toBeEnabled();

        // Resolved: the other weapon in hand, the member's own action
        // written on the pair, and the workbench moved on (#520).
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        record = onTheBench(dashboard);
        expect(record.actions).toBe(1);
        expect(record.newest).toMatchObject({ letter: record.change, aimed: false });
        expect(record.newest.pairing).not.toBeNull();
        expect(record.actor).not.toBe(memberRef);
        await expect(bench.locator(WORKBENCH_LAST_BLOW)).toHaveAttribute('data-written', 'true');

        // Undo: the first weapon back in hand, the workbench back on the
        // member facing the beast.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        record = onTheBench(dashboard);
        expect(record).toMatchObject({ actions: 0, actor: memberRef, target: beastRef, inHand: WEAPONS[0] });
        await expect(bench.locator(ACTOR_WEAPON)).toHaveText(record.inHandLine);

        // Taken again, then the next turn: the member's blow at the beast
        // is struck with the weapon drawn, in hand on the box and named in
        // the attack's name and details.
        await chooseAndPaint(page, () => change.check());
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => resolve.click());
        await beginNextTurn(page);
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(beastRef));
        await chooseAndPaint(page, () => bench.locator('[data-option-attack] input[name="letter"]').check());
        record = onTheBench(dashboard);
        expect(record.inHand).toBe(WEAPONS[1]);
        await expect(bench.locator(ACTOR_WEAPON)).toHaveText(record.inHandLine);
        expect(record.attack.name).toContain(record.inHandName);
        await expect(bench.locator('[data-option-attack]')).toContainText(record.attack.name);
        await expect(bench.locator('#expedition-workbench-line')).toHaveText(record.attack.details);
    });

    test('each option and response has a short name with its details beneath it, chosen or not, on a phone too (#595)', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Option names');
        expeditionNames.push(name);
        const member = uniqueName('Shortnamed');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWith(member, WEAPONS);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        await page.setViewportSize(PHONE_SCREEN);
        const bench = page.locator(COMBAT).locator(BENCH);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        const beastRef = await bench.locator(`${TARGET} option[value^="figure-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(TARGET).selectOption(beastRef));

        const attack = bench.locator('[data-option-attack]');
        const letter = await attack.getAttribute('data-option');
        const attackName = attack.locator(`[id="expedition-option-${letter}-name"]`);
        const attackDetails = attack.locator(`[id="expedition-option-${letter}-details"]`);
        const breakdown = bench.locator('#expedition-workbench-breakdown');

        // Each option: its name alone is what its radio is called, and the
        // details stand beneath it, smaller and no bolder, inside the option.
        const { options } = onTheBench(dashboard);
        expect(Object.keys(options).length).toBeGreaterThan(2);
        for (const [key, called] of Object.entries(options)) {
            const option = bench.locator(`[data-option="${key}"]`);
            await expect(option.getByRole('radio', { name: called, exact: true })).toHaveCount(1);
            await expectBeneath(
                option.locator(`[id="expedition-option-${key}-name"]`),
                option.locator(`[id="expedition-option-${key}-details"]`),
            );
        }
        await expect(breakdown).toHaveCount(0);
        const before = { name: await attackName.innerText(), details: await attackDetails.innerText() };

        // Chosen, the attack says what it said, and where its bonus comes
        // from beneath that; neither is said again anywhere on the bench.
        await chooseAndPaint(page, () => attack.locator('input').check());
        await expect(attackName).toHaveText(before.name);
        await expect(bench.locator('#expedition-workbench-line')).toHaveText(before.details);
        await expect(bench.getByText(before.details, { exact: true })).toHaveCount(1);
        await expect(attack.locator('#expedition-workbench-breakdown')).toBeVisible();
        await expectBeneath(bench.locator('#expedition-workbench-line'), breakdown, { smaller: false });
        await expect(attack.locator('strong, b')).toHaveCount(0);

        // The responses the same way.
        const responses = bench.locator('[data-response]');
        await expect(responses).toHaveCount(2);
        for (const response of await responses.all()) {
            const value = await response.getAttribute('data-response');
            await expectBeneath(
                response.locator(`#expedition-response-${value}-name`),
                response.locator(`#expedition-response-${value}-details`),
            );
        }
        // "TN" means nothing to whoever has not read the rules (#594).
        expect(await bench.innerText()).not.toMatch(/\bTN\b/);

        // Nothing runs out of its box, and each is tall enough for a thumb.
        await inEitherFont(page, async (font) => {
            for (const choice of await bench.locator('[data-option], [data-response]').all()) {
                await expectTouchTarget(choice, `a choice${font}`);
                expect(await choice.evaluate((node) => node.scrollWidth - node.clientWidth), `a choice runs over${font}`)
                    .toBeLessThanOrEqual(0);
            }
            expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `the page scrolls sideways${font}`)
                .toBeLessThanOrEqual(0);
        });
    });

    test('the default weapon ticked on the sheet is the one the fight starts with (#525)', async ({ page }) => {
        test.setTimeout(180000);
        const name = uniqueName('E2E Default weapon');
        expeditionNames.push(name);
        const member = uniqueName('Chooser');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWith(member, WEAPONS);

        // The second weapon carried, which no rule but the tick would choose.
        await page.reload();
        const box = page.locator('.equipment-row[data-index="1"] .item-held input[type="checkbox"]');
        await untilAnswered(page, POSTS.equipmentUpdate, () => box.check());
        await expect(box).toBeChecked();

        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const bench = page.locator(COMBAT).locator(BENCH);
        const memberRef = await bench.locator(`${ACTOR} option[value^="member-"]:not([disabled])`).first().getAttribute('value');
        await chooseAndPaint(page, () => bench.locator(ACTOR).selectOption(memberRef));
        const record = onTheBench(dashboard);
        expect(record.inHand).toBe(WEAPONS[1]);
        await expect(bench.locator(ACTOR_WEAPON)).toHaveText(record.inHandLine);
    });
});
