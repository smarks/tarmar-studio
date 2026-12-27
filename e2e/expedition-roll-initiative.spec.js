/**
 * The rolls a turn's initiative asks for (issue #561): one waiting for each
 * fighter who can act, thrown as the turn begins and shown before it counts.
 * Accept takes one, Roll throws one again, a number typed over it is what a
 * player's dice showed, and one Accept all takes every one as it stands. Who
 * moves first is not known, and the workbench chooses nobody, until all are
 * in.
 *
 * No order and no total is worked out here: the page is held to what the
 * server keeps, and its words to those the server sent with each roll
 * (config/expeditions.toml). Dice whose faces a test depends on are pinned.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter, scrollsSideways,
} = require('./fixtures');
const { readDjangoJson } = require('./django');
const { uniqueName } = require('./unique-name');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, TABLET_SCREEN, LAPTOP_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, startExpedition, throwOtherNumbers, throwTheFirstNumbers, thrownFor, addMember, addBeastNamed, deleteExpeditionsNamed, expeditionIdOf,
    armWithASword, partyCards, othersCards, fighterRef, untilPainted, setFatigue, LOG_ENTRY, COMBAT,
    INITIATIVE_ROLLS, INITIATIVE_ROW, WORKBENCH_WAITS, DOUBLE_PRESS_DAY, acceptWithADoublePress, initiativeRow, initiativeWaiting,
    acceptEveryInitiative, chooseThePricedAttack, onTheRecord, setOnTheWorkbench, WORKBENCH_ROLL,
} = require('./expedition');

const ORDER = '#expedition-initiative .expedition-initiative-order li';
const ACCEPT_ALL = `${INITIATIVE_ROLLS}-accept-all`;
const WHY_NOT = `${INITIATIVE_ROLLS}-why-not`;
const ACTOR = '#expedition-workbench-actor';
const NEXT_TURN = '#expedition-next-turn';
const COMBAT_REFUSAL = `${COMBAT} > [data-expedition-error]`;

/** The turn's initiative as the server keeps it: each fighter's die, by ref. */
function kept(dashboard) {
    return readDjangoJson(`
import json
from expeditions import initiative
from expeditions.models import Expedition

order = initiative.of_turn(Expedition.objects.get(pk=${expeditionIdOf(dashboard)})) or []
print("KEPT " + json.dumps({entry["ref"]: entry["face"] for entry in order}))
`, 'KEPT');
}

test.describe('The rolls a turn\'s initiative asks for', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /**
     * A member and two beasts, the first turn begun, a roll waiting for each.
     * @returns {Promise<{dashboard: string, member: string, beast: string, refs: string[]}>}
     *     refs: the member's and the beasts', in the order the rows stand.
     */
    async function aTurnBegun(page, prefix) {
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 2);
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
        const refs = [
            await fighterRef(partyCards(page).first()),
            await fighterRef(othersCards(page).nth(0)),
            await fighterRef(othersCards(page).nth(1)),
        ];
        await expect(page.locator(INITIATIVE_ROW)).toHaveCount(3);
        expect(Object.keys(await initiativeWaiting(page))).toEqual(refs);
        return {
            dashboard, member, beast, refs,
        };
    }

    const box = (page, ref) => page.locator(`${initiativeRow(ref)}-total`);
    const accept = (page, ref) => untilPainted(page, EXPEDITION_POSTS.rollInitiative, () => (
        page.click(`${initiativeRow(ref)}-accept`)
    ));
    /** The refs of those in the order so far, as the strip lists them. */
    const inOrder = (page) => page.locator(ORDER).evaluateAll((rows) => rows.map((row) => row.dataset.initiativeRef));

    /** What the server says a number in a fighter's box comes to. */
    async function wordsFor(page, ref, total) {
        const bands = JSON.parse(await page.locator(initiativeRow(ref)).getAttribute('data-bands'));
        return bands.find(([lowest, highest]) => total >= lowest && total <= highest)[2];
    }

    test('one accepted, one typed, one rolled again and the rest taken together', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, refs } = await aTurnBegun(page, 'E2E Initiative rolls');
        const [memberRef, first, second] = refs;
        const actor = page.locator(ACTOR);

        // Nothing counts yet, nobody is chosen, and why is written once.
        expect(kept(dashboard)).toEqual({});
        await expect(page.locator(ORDER)).toHaveCount(0);
        await expect(actor).toHaveValue('');
        const waits = await page.locator(WORKBENCH_WAITS).textContent();
        await expect(page.locator(COMBAT).getByText(waits, { exact: true })).toHaveCount(1);
        const thrown = await initiativeWaiting(page);
        for (const ref of refs) {
            await expect(page.locator(`${initiativeRow(ref)}-verdict`)).toHaveText(await wordsFor(page, ref, thrown[ref]));
        }

        // Typed over for the first beast; the member's accepted beside it.
        await box(page, first).fill('6');
        await throwOtherNumbers(page);
        await expect(page.locator(`${initiativeRow(first)}-verdict`)).toHaveText(await wordsFor(page, first, 6));
        await accept(page, memberRef);
        expect(kept(dashboard)).toEqual({ [memberRef]: thrown[memberRef] });
        expect(await inOrder(page)).toEqual([memberRef]);
        await expect(page.locator(INITIATIVE_ROW)).toHaveCount(2);
        await expect(box(page, first)).toHaveValue('6');
        for (const ref of [first, second]) {
            expect(await thrownFor(page, initiativeRow(ref))).toBe(thrown[ref]);
        }
        await expect(page.locator(WORKBENCH_WAITS)).toHaveText(waits);

        // Roll throws the second's again, with no line written, and leaves
        // what is typed beside it; the first's own Roll puts its throw there.
        const lines = await page.locator(LOG_ENTRY).count();
        const roll = (ref) => untilPainted(page, EXPEDITION_POSTS.reroll, () => page.click(`${initiativeRow(ref)}-again`));
        await roll(second);
        const again = Number(await box(page, second).inputValue());
        expect(again).not.toBe(thrown[second]);
        await expect(box(page, first)).toHaveValue('6');
        expect(await thrownFor(page, initiativeRow(first))).toBe(thrown[first]);
        await box(page, first).fill(again === 1 ? '2' : '1');
        await roll(first);
        await expect(box(page, first)).toHaveValue(String(again));
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines);

        // The rest together, each at the number in its box.
        await box(page, first).fill('5');
        await acceptEveryInitiative(page);
        expect(kept(dashboard)).toEqual({ [memberRef]: thrown[memberRef], [first]: 5, [second]: again });
        const order = await inOrder(page);
        expect([...order].sort()).toEqual([...refs].sort());
        await expect(actor).toHaveValue(order[0]);
        await expect(page.locator(WORKBENCH_WAITS)).toHaveCount(0);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines + 1);
    });

    test('a number the die cannot show holds back its own row and Accept all, and says why', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, refs } = await aTurnBegun(page, 'E2E Initiative impossible');
        const [memberRef, first] = refs;
        const why = await page.locator(initiativeRow(first)).getAttribute('data-cannot-show');
        const thrown = await initiativeWaiting(page);
        await throwOtherNumbers(page);
        // The row shows whose it is and the dice; its box is named for all of
        // it, what the roll is for included.
        const label = page.locator(`${initiativeRow(first)}-label`);
        const whole = await label.locator('.sr-only').textContent();
        const shown = await label.locator('[aria-hidden="true"]').textContent();
        expect(whole.startsWith(shown)).toBe(true);
        expect(whole.length).toBeGreaterThan(shown.length);
        await expect(box(page, first)).toHaveAccessibleName(whole);
        await expect(page.locator(WHY_NOT)).toBeHidden();
        const title = await page.locator(`${INITIATIVE_ROLLS}-title`).textContent();
        await expect(page.locator(ACCEPT_ALL)).toHaveAccessibleDescription(title);
        for (const wrong of ['7', '0', '-1']) {
            await box(page, first).fill(wrong);
            await expect(page.locator(`${initiativeRow(first)}-verdict`)).toHaveText(why);
            await expect(page.locator(`${initiativeRow(first)}-accept`)).toBeDisabled();
            await expect(page.locator(ACCEPT_ALL)).toBeDisabled();
            await expect(page.locator(WHY_NOT)).toBeVisible();
            await expect(page.locator(ACCEPT_ALL)).toHaveAccessibleDescription(
                `${title} ${await page.locator(WHY_NOT).textContent()}`,
            );
        }
        // Another row goes on, and the number and its reason stand.
        await accept(page, memberRef);
        await expect(box(page, first)).toHaveValue('-1');
        expect(await thrownFor(page, initiativeRow(first))).toBe(thrown[first]);
        await expect(page.locator(ACCEPT_ALL)).toBeDisabled();
        await expect(page.locator(WHY_NOT)).toBeVisible();
        expect(Object.keys(kept(dashboard))).toEqual([memberRef]);
        // Put right, both are on again and the reason is gone.
        await box(page, first).fill('3');
        await expect(page.locator(WHY_NOT)).toBeHidden();
        await expect(page.locator(ACCEPT_ALL)).toHaveAccessibleDescription(title);
        await acceptEveryInitiative(page);
        expect(kept(dashboard)[first]).toBe(3);
    });

    test('a refresh shows the same rolls, and Undo takes back one press at a time', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, refs } = await aTurnBegun(page, 'E2E Initiative refresh');
        const [memberRef, first, second] = refs;
        const thrown = await initiativeWaiting(page);
        await throwOtherNumbers(page);
        await page.reload();
        expect(await initiativeWaiting(page)).toEqual(thrown);

        await accept(page, memberRef);
        await acceptEveryInitiative(page);
        expect(kept(dashboard)).toEqual(thrown);
        const undo = () => untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await undo();
        expect(await inOrder(page)).toEqual([memberRef]);
        expect(Object.keys(await initiativeWaiting(page))).toEqual([first, second]);
        await expect(page.locator(ACTOR)).toHaveValue('');
        await undo();
        await expect(page.locator(ORDER)).toHaveCount(0);
        expect(Object.keys(await initiativeWaiting(page))).toEqual(refs);
    });

    test('a second tab out of step is refused and drawn again, what was typed kept', async ({ page, context }) => {
        test.setTimeout(150000);
        const { dashboard, refs } = await aTurnBegun(page, 'E2E Initiative two tabs');
        const [memberRef, first, second] = refs;
        const thrown = await initiativeWaiting(page);
        const other = await context.newPage();
        await throwOtherNumbers(other);
        await other.goto(dashboard);
        expect(await initiativeWaiting(other)).toEqual(thrown);

        await accept(page, memberRef);
        const typed = thrown[first] === 2 ? 3 : 2;
        await box(other, first).fill(String(typed));
        const refusal = other.locator(COMBAT_REFUSAL);
        await untilPainted(other, EXPEDITION_POSTS.rollInitiative, () => other.click(ACCEPT_ALL), { expectStatus: 409 });
        await expect(refusal).toBeVisible();
        // None was taken, and the page now shows what the other tab did.
        expect(Object.keys(kept(dashboard))).toEqual([memberRef]);
        expect(await inOrder(other)).toEqual([memberRef]);
        await expect(box(other, first)).toHaveValue(String(typed));
        expect(await thrownFor(other, initiativeRow(first))).toBe(thrown[first]);
        await acceptEveryInitiative(other);
        expect(kept(dashboard)).toEqual({ ...thrown, [first]: typed });

        // And the first tab's row, spent by the second, is refused the same.
        await untilPainted(page, EXPEDITION_POSTS.rollInitiative, () => (
            page.click(`${initiativeRow(second)}-accept`)
        ), { expectStatus: 409 });
        await expect(page.locator(COMBAT_REFUSAL)).toBeVisible();
        await expect(page.locator(INITIATIVE_ROLLS)).toHaveCount(0);
        await other.close();
    });

    test('Accept refused after a change in another tab keeps the number typed, on a set and on the workbench', async ({ page, context }) => {
        test.setTimeout(150000);
        const { dashboard, member, refs } = await aTurnBegun(page, 'E2E Initiative wounded');
        const [memberRef, first] = refs;
        const other = await context.newPage();
        for (const tab of [page, other]) await throwOtherNumbers(tab);
        const thrown = await initiativeWaiting(page);
        const typed = thrown[memberRef] === 1 ? 2 : 1;
        await box(page, memberRef).fill(String(typed));
        // A wound changes what is added to the member's die, not the die.
        await other.goto(dashboard);
        await setFatigue(other, member, 1);
        expect(await initiativeWaiting(other)).toEqual(thrown);
        await untilPainted(page, EXPEDITION_POSTS.rollInitiative, () => (
            page.click(`${initiativeRow(memberRef)}-accept`)
        ), { expectStatus: 409 });
        await expect(page.locator(COMBAT_REFUSAL)).toBeVisible();
        expect(kept(dashboard)).toEqual({});
        await expect(box(page, memberRef)).toHaveValue(String(typed));
        expect(await thrownFor(page, initiativeRow(memberRef))).toBe(thrown[memberRef]);
        await accept(page, memberRef);
        expect(kept(dashboard)).toEqual({ [memberRef]: typed });
        await acceptEveryInitiative(page);

        // The blow's die is thrown on the first numbers, and all that draws it
        // again is on the others.
        await throwTheFirstNumbers(page);
        const bench = await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: first });
        await throwOtherNumbers(page);
        const total = bench.locator(`${WORKBENCH_ROLL}-total`);
        const die = await thrownFor(page, WORKBENCH_ROLL);
        const blow = die === 20 ? 19 : 20;
        await total.fill(String(blow));
        // The blow's modifier changes the number needed, and keeps its die.
        await other.goto(dashboard);
        await setOnTheWorkbench(other, 'modifier', '1');
        expect(await thrownFor(other, WORKBENCH_ROLL)).toBe(die);
        const acceptTheBlow = (options) => untilPainted(page, EXPEDITION_POSTS.workbenchState, () => (
            bench.locator(`${WORKBENCH_ROLL}-accept`).click()
        ), options);
        await acceptTheBlow({ expectStatus: 409 });
        expect(onTheRecord(dashboard).held).toEqual([]);
        await expect(total).toHaveValue(String(blow));
        expect(await thrownFor(page, WORKBENCH_ROLL)).toBe(die);
        await acceptTheBlow();
        expect(onTheRecord(dashboard).held).toEqual([[blow]]);
        await other.close();
    });

    test('one who joins has a roll of their own, and one who falls owes none', async ({ page }) => {
        test.setTimeout(150000);
        const {
            dashboard, member, beast, refs,
        } = await aTurnBegun(page, 'E2E Initiative joiner');
        await accept(page, refs[0]);
        const thrown = await initiativeWaiting(page);
        await box(page, refs[1]).fill('4');
        await throwOtherNumbers(page);
        await addBeastNamed(page, beast, 1);
        const joined = await fighterRef(othersCards(page).nth(2));
        expect(Object.keys(await initiativeWaiting(page))).toEqual([refs[1], refs[2], joined]);
        await expect(box(page, refs[1])).toHaveValue('4');
        for (const ref of [refs[1], refs[2]]) {
            expect(await thrownFor(page, initiativeRow(ref))).toBe(thrown[ref]);
        }
        await acceptEveryInitiative(page);
        expect(Object.keys(kept(dashboard)).sort()).toEqual([...refs, joined].sort());

        // The next turn: the member down, nobody is left to fight the beasts.
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
        await expect(page.locator(INITIATIVE_ROW)).toHaveCount(4);
        await setFatigue(page, member, 0);
        await expect(page.locator(INITIATIVE_ROLLS)).toHaveCount(0);
        await expect(page.locator('#expedition-initiative-why-not')).toBeVisible();
    });

    test('a double press of Accept takes the one roll, and never the next that moves up', async ({ page }) => {
        test.setTimeout(240000);
        await page.clock.install({ time: DOUBLE_PRESS_DAY });
        const { dashboard, refs } = await aTurnBegun(page, 'E2E Initiative double press');
        const [memberRef, first, second] = refs;
        let hour = 0;
        for (const by of ['click', 'Enter']) {
            for (const late of [false, true]) {
                hour += 1;
                const thrown = await initiativeWaiting(page);
                await throwOtherNumbers(page);
                await acceptWithADoublePress(page, {
                    row: initiativeRow(memberRef), next: initiativeRow(first), post: EXPEDITION_POSTS.rollInitiative, by, late, hour,
                });
                expect(kept(dashboard)).toEqual({ [memberRef]: thrown[memberRef] });
                for (const ref of [first, second]) {
                    expect(await thrownFor(page, initiativeRow(ref))).toBe(thrown[ref]);
                }
                await throwTheFirstNumbers(page);
                await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
                expect(Object.keys(await initiativeWaiting(page))).toEqual(refs);
            }
        }
    });

    test('the keyboard alone: from one Accept to the next, and on to the workbench', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, refs } = await aTurnBegun(page, 'E2E Initiative keyboard');
        const [memberRef, first, second] = refs;
        const part = (ref, name) => page.locator(`${initiativeRow(ref)}-${name}`);
        const press = (key, post) => untilPainted(page, post, () => page.keyboard.press(key));

        // Through the first row: Roll, which keeps the focus, the box, Accept.
        await part(memberRef, 'again').focus();
        await press('Enter', EXPEDITION_POSTS.reroll);
        await expect(part(memberRef, 'again')).toBeFocused();
        await page.keyboard.press('Tab');
        await expect(part(memberRef, 'total')).toBeFocused();
        await page.keyboard.press('ControlOrMeta+a');
        await page.keyboard.type('4');
        // Enter in the box accepts it, and the keyboard is on the next row
        // itself, where Tab goes through its Roll and its box to its Accept.
        const tabThrough = async (ref) => {
            await expect(page.locator(initiativeRow(ref))).toBeFocused();
            for (const name of ['again', 'total', 'accept']) {
                await page.keyboard.press('Tab');
                await expect(part(ref, name)).toBeFocused();
            }
        };
        await press('Enter', EXPEDITION_POSTS.rollInitiative);
        await tabThrough(first);
        await press('Space', EXPEDITION_POSTS.rollInitiative);
        await tabThrough(second);
        await page.keyboard.press('Tab');
        await expect(page.locator(ACCEPT_ALL)).toBeFocused();
        await press('Enter', EXPEDITION_POSTS.rollInitiative);
        // The rolls are gone; the keyboard is on the workbench, not on Next
        // turn, which a second Enter would press.
        await expect(page.locator(INITIATIVE_ROLLS)).toHaveCount(0);
        await expect(page.locator(ACTOR)).toBeFocused();
        expect(kept(dashboard)[memberRef]).toBe(4);
    });

    test('a row to a fighter, tall enough to touch, and nothing past the edge of any screen', async ({ page }) => {
        test.setTimeout(150000);
        const { refs } = await aTurnBegun(page, 'E2E Initiative widths');
        await box(page, refs[1]).fill('9');
        for (const screen of [LAPTOP_SCREEN, TABLET_SCREEN, PHONE_SCREEN, SMALL_PHONE_SCREEN]) {
            await page.setViewportSize(screen);
            await inEitherFont(page, async (font) => {
                const at = `at ${screen.width}px${font}`;
                expect(await scrollsSideways(page), `the page scrolls sideways ${at}`).toBe(false);
                for (const ref of refs) {
                    const boxes = {};
                    for (const part of ['label', 'again', 'total', 'accept']) {
                        const drawn = await page.locator(`${initiativeRow(ref)}-${part}`).boundingBox();
                        expect(drawn.x, `${part} starts on the screen ${at}`).toBeGreaterThanOrEqual(0);
                        expect(drawn.x + drawn.width, `${part} ends on the screen ${at}`).toBeLessThanOrEqual(screen.width);
                        boxes[part] = drawn;
                    }
                    const middle = ({ y, height }) => y + height / 2;
                    const level = screen.width > PHONE_SCREEN.width
                        ? ['label', 'total', 'accept'] : ['total', 'accept'];
                    for (const part of level) {
                        expect(Math.abs(middle(boxes[part]) - middle(boxes.again)), `${part} is on Roll's line ${at}`).toBeLessThan(6);
                    }
                    if (screen.width <= TABLET_SCREEN.width) {
                        for (const part of ['again', 'total', 'accept']) {
                            await expectTouchTarget(page.locator(`${initiativeRow(ref)}-${part}`), `${part} ${at}`);
                        }
                    }
                }
                if (screen.width <= TABLET_SCREEN.width) {
                    await expectTouchTarget(page.locator(ACCEPT_ALL), `Accept all ${at}`);
                }
            });
        }
    });
});
