/**
 * The Action Resolution panel of the combat workbench (issue #594, after
 * #561): every die of the action chosen, thrown as the panel appears, with
 * what it needs, what came of it and the points lost, and one Accept for the
 * whole action. Roll throws one again and Reroll all of them; a number is
 * typed over and sent as its box is left or Enter is pressed.
 *
 * The number that hits is the server's, on the workbench's own line. No word
 * is written here (config/expeditions.toml): a result is told by its colour's
 * class, and by being another than the last. Dice whose faces a test depends
 * on are pinned, or typed.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter,
} = require('./fixtures');
const { pinDice } = require('./dice');
const { uniqueName } = require('./unique-name');
const {
    TABLET_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, startExpedition, throwOtherNumbers, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWith, armWithASword, inTheDatabase, onTheRecord, COMBAT, WORKBENCH_LINE, WORKBENCH_LAST_BLOW,
    SEED_OF_A_NATURAL_20, SEED_OF_A_NATURAL_1, partyCards, othersCards, fighterRef,
    chooseThePricedAttack, chooseOnTheWorkbench, doOnTheWorkbench, engageAndBeginTheNextTurn, chooseAndPaint, untilPainted, untilNothingPending, disabledControls,
    NEXT_ACTOR, DOUBLE_PRESS_DAY, acceptWithADoublePress, tabWhileAnAcceptIsAwaited,
    ACTION, ACTION_WAITING, ACTION_THROWN, ACTION_ACCEPT, ACTION_REROLL, ATTACK_ROLL, DAMAGE_ROLL,
    actionRow, actionBox, actionRoll, actionVerdict, typeOnTheAction, acceptAction, expectRolls,
} = require('./expedition');

const HEADING = '#expedition-workbench-heading';
const ERROR = `${ACTION} [data-expedition-error]`;
const FATIGUE = `${ACTION} input[name="fatigue"]`;
const BODY = `${ACTION} input[name="body"]`;
const STATUS = '[data-expedition-status]';
/** The narrowest phone the panel is held to (issue #594). */
const NARROW_PHONE = { width: 375, height: 667 };
/** The further rolls of a critical, and what a fumble brings. */
const CONFIRM_ROLL = '1-confirm-1';
const SECOND_DAMAGE_ROLL = '1-damage-2';
const FUMBLE_ROLL = '1-fumble-1';
/** A dexterity that looses a longbow twice in a turn. */
const QUICK_ENOUGH = 22;
/** How the page marks a good result and a bad one. */
const GOOD = /is-good/;
const BAD = /is-bad/;

test.describe('The Action Resolution panel', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /**
     * An armed member's action at a beast chosen, its dice thrown.
     * @param {(member: string) => void} [arm] - arms the member
     * @param {string} [range] - how far off, for a shot
     * @returns {Promise<{dashboard: string, bench: import('@playwright/test').Locator, face: number, memberRef: string, beastRef: string}>}
     *     face: the lowest number that hits.
     */
    async function aBlowChosen(page, prefix, arm = armWithASword, range = undefined) {
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        arm(member);
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        const bench = await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef, range });
        await expect(bench.locator(ACTION_THROWN)).toBeVisible();
        const face = Number(await bench.locator(WORKBENCH_LINE).getAttribute('data-face'));
        expect(face, 'a number that misses without a natural 1').toBeGreaterThan(2);
        expect(face, 'a number that hits short of a natural 20').toBeLessThan(20);
        return {
            dashboard, bench, face, memberRef, beastRef,
        };
    }

    /** Press the attack's Roll with the site's dice pinned to a seed. */
    async function rollAgain(page, seed) {
        const again = `**${EXPEDITION_POSTS.actionRoll}`;
        await page.unroute(again);
        await pinDice(page, again, seed);
        await untilPainted(page, EXPEDITION_POSTS.actionRoll, () => page.click(actionRoll(ATTACK_ROLL)));
    }

    /** Every number the panel shows, by its box. */
    const numbersOf = (page) => page.locator(`${ACTION} [data-action-box]`).evaluateAll(
        (boxes) => Object.fromEntries(boxes.map((box) => [box.name, box.value])),
    );

    /** The posts the page makes from here on, by what they were for. */
    function postsOf(page) {
        const posts = [];
        page.on('request', (request) => {
            if (request.method() !== 'POST') return;
            const path = new URL(request.url()).pathname;
            posts.push(Object.keys(EXPEDITION_POSTS).find((name) => EXPEDITION_POSTS[name] === path.replace(/^.*\/expeditions\/\d+/, '')) || path);
        });
        return posts;
    }

    /** Hold back the answers to one post until the function given is called. */
    async function holdBack(page, post) {
        let letGo;
        const held = new Promise((resolve) => { letGo = resolve; });
        await page.route(`**${post}`, async (route) => { await held; await route.fallback(); });
        return letGo;
    }

    test('the dice are thrown as the panel appears and stay through a reload; Roll throws one and Reroll all', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench } = await aBlowChosen(page, 'E2E Panel thrown');
        const thrown = await numbersOf(page);
        expect(Number(thrown[`total:${ATTACK_ROLL}`])).toBeGreaterThanOrEqual(1);
        await throwOtherNumbers(page);
        await page.reload();
        expect(await numbersOf(page)).toEqual(thrown);

        await rollAgain(page, SEED_OF_A_NATURAL_20);
        const attack = bench.locator(actionBox(ATTACK_ROLL));
        await expect(attack).toHaveValue('20');
        const damage = await bench.locator(actionBox(DAMAGE_ROLL)).inputValue();
        // The attack alone: the damage thrown for it stays.
        await rollAgain(page, SEED_OF_A_NATURAL_1);
        await expect(attack).toHaveValue('1');
        await expect(bench.locator(actionBox(DAMAGE_ROLL))).toHaveValue(damage);

        // All of them, the keyboard kept on the button.
        const before = await numbersOf(page);
        await bench.locator(ACTION_REROLL).focus();
        await untilPainted(page, EXPEDITION_POSTS.actionRoll, () => page.keyboard.press('Enter'));
        await expect(bench.locator(ACTION_REROLL)).toBeFocused();
        expect(await numbersOf(page)).not.toEqual(before);
        expect(onTheRecord(dashboard)).toMatchObject({ pairings: 0, actions: 0 });
    });

    test('a number typed is a hit or a miss once its box is left or Enter is pressed, and the damage of a miss stays in its place, gray', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Panel typed');
        const attack = bench.locator(actionBox(ATTACK_ROLL));
        const verdict = bench.locator(actionVerdict(ATTACK_ROLL));
        const damageRow = bench.locator(actionRow(DAMAGE_ROLL));

        await typeOnTheAction(page, face);
        await expect(verdict).toHaveClass(GOOD);
        await expect(verdict).toHaveText(/\S/);
        const hit = await verdict.innerText();
        await expectRolls(page, [ATTACK_ROLL, DAMAGE_ROLL]);
        await expect(damageRow).not.toHaveClass(/is-off/);
        const says = await damageRow.locator('.expedition-action-legend').innerText();
        // Both rows whole in the window first: a box cut off by its foot is
        // scrolled to when the keyboard is put back in it.
        await damageRow.scrollIntoViewIfNeeded();
        await expect(attack).toBeInViewport({ ratio: 1 });
        const place = await damageRow.boundingBox();

        // Typed and not sent, the number has no result yet; Enter sends it,
        // the keyboard staying in the box, and what it comes to is said once.
        await untilNothingPending(page);
        await page.evaluate((status) => {
            window.said = [];
            const line = document.querySelector(status);
            new MutationObserver(() => { if (line.textContent) window.said.push(line.textContent); })
                .observe(line, { childList: true });
        }, STATUS);
        const posts = postsOf(page);
        await attack.fill(String(face - 1));
        await expect(verdict).toBeHidden();
        await untilPainted(page, EXPEDITION_POSTS.actionChange, () => attack.press('Enter'));
        await expect(attack).toBeFocused();
        await expect(verdict).toHaveClass(BAD);
        const miss = await verdict.innerText();
        expect(miss).not.toBe(hit);
        const said = await page.evaluate(() => window.said);
        expect(said).toHaveLength(1);
        expect(said[0]).toContain(miss);

        // The row is where it was, every control of it off, saying why.
        await expect(damageRow).toHaveClass(/is-off/);
        await expect(damageRow.locator('.expedition-action-legend')).not.toHaveText(says);
        await expect(damageRow.locator('button, input')).toHaveCount(4);
        await expect(damageRow.locator(':disabled')).toHaveCount(4);
        const now = await damageRow.boundingBox();
        expect(now.y).toBeCloseTo(place.y, 0);
        expect(Math.abs(now.height - place.height)).toBeLessThanOrEqual(2);

        // Leaving the box sends nothing more, the number being there already;
        // Tab goes on to the next control, and stays there through a redraw.
        await attack.press('Tab');
        await expect(bench.locator(ACTION_REROLL)).toBeFocused();
        await attack.focus();
        await attack.fill(String(face));
        await untilPainted(page, EXPEDITION_POSTS.actionChange, () => page.keyboard.press('Tab'));
        await expect(bench.locator(ACTION_REROLL)).toBeFocused();
        await expect(verdict).toHaveText(hit);
        expect(posts).toEqual(['actionChange', 'actionChange']);
        expect(onTheRecord(dashboard)).toMatchObject({ pairings: 0, actions: 0 });
    });

    test('a number that cannot be used is never sent, says why, and keeps Accept off until it is put right', async ({ page }) => {
        test.setTimeout(120000);
        const { bench } = await aBlowChosen(page, 'E2E Panel refused');
        await typeOnTheAction(page, 20);
        const accept = bench.locator(ACTION_ACCEPT);
        const attack = bench.locator(actionBox(ATTACK_ROLL));
        await untilNothingPending(page);
        const posts = postsOf(page);
        const wrong = [[attack, ['', '0', '21', '-1']], [bench.locator(FATIGUE), ['', '-1']], [bench.locator(BODY), ['', '-1']]];
        for (const [box, numbers] of wrong) {
            const right = await box.inputValue();
            const reason = page.locator(`#${(await box.getAttribute('aria-describedby')).split(' ').at(-1)}`);
            for (const number of numbers) {
                await box.fill(number);
                await expect(reason).toHaveText(/\S/);
                await expect(box).toHaveAttribute('aria-invalid', 'true');
                await expect(accept).toBeDisabled();
                await expect(accept).toHaveAccessibleDescription(/\S/);
            }
            // Read out as the box is left, by keyboard, Enter having sent
            // nothing either; and the dice can still be thrown.
            await box.press('Enter');
            await box.press('Tab');
            await expect(page.locator(STATUS)).toHaveText(await reason.innerText());
            await expect(bench.locator(actionRoll(ATTACK_ROLL))).toBeEnabled();
            await box.fill(right);
            await expect(reason).toBeHidden();
            await expect(box).toHaveAttribute('aria-invalid', 'false');
            await expect(accept).toBeEnabled();
            await box.blur(); // no answer awaited: the number it had is not sent
        }
        await expect(bench.locator(actionVerdict(ATTACK_ROLL))).toBeVisible();
        expect(await disabledControls(page)).toEqual([]);
        expect(posts).toEqual([]);
    });

    test('points the target\'s record cannot hold are refused in words, and said not to be saved until they are put right', async ({ page }) => {
        test.setTimeout(120000);
        const { bench, face } = await aBlowChosen(page, 'E2E Panel points');
        await typeOnTheAction(page, face);
        const fatigue = bench.locator(FATIGUE);
        const note = page.locator(`#${await fatigue.getAttribute('aria-describedby')}`);
        const right = await fatigue.inputValue();
        // One more than a monster's record can hold (MAX_INT_FIELD_VALUE).
        const tooMany = '2147483648';
        await fatigue.fill(tooMany);
        await expect(note).toBeHidden();
        const refused = page.waitForResponse((response) => response.url().endsWith(EXPEDITION_POSTS.actionChange));
        await fatigue.press('Enter');
        expect((await refused).status()).toBe(400);
        await expect(page.locator(ERROR)).toHaveText(/\S/);
        await expect(note).toHaveText(/\S/);
        await expect(fatigue).toHaveValue(tooMany);
        await fatigue.fill(right);
        await expect(note).toBeHidden();
    });

    test('a page the dice have left behind is refused in words, and drawn as they now stand', async ({ page, context }) => {
        test.setTimeout(120000);
        const { dashboard } = await aBlowChosen(page, 'E2E Panel two tabs');
        const other = await context.newPage();
        await other.goto(dashboard);
        expect(await numbersOf(other)).toEqual(await numbersOf(page));

        await rollAgain(page, SEED_OF_A_NATURAL_20);
        await untilPainted(other, EXPEDITION_POSTS.actionAccept, () => other.click(ACTION_ACCEPT), { expectStatus: 409 });
        await expect(other.locator(actionBox(ATTACK_ROLL))).toHaveValue('20');
        await expect(other.locator(ERROR)).toBeVisible();
        await expect(other.locator(ERROR)).toHaveText(/\S/);
        expect(onTheRecord(dashboard)).toMatchObject({ pairings: 0, actions: 0 });
        // Pressed again, now that it shows what will be written, it is taken.
        await acceptAction(other);
        expect(onTheRecord(dashboard)).toMatchObject({ actions: 1 });
        await other.close();
    });

    test('an Accept is refused in words when the target took a stance on another page meanwhile', async ({ page, context }) => {
        test.setTimeout(120000);
        const { dashboard, bench, memberRef, beastRef } = await aBlowChosen(page, 'E2E Panel stance');
        const blow = { actor: memberRef, target: beastRef };
        await engageAndBeginTheNextTurn(page, dashboard, blow);
        await chooseThePricedAttack(page, dashboard, blow);
        const { actions } = onTheRecord(dashboard);
        const other = await context.newPage();
        await other.goto(dashboard);
        await doOnTheWorkbench(other, dashboard, beastRef, 'defend');

        await untilPainted(page, EXPEDITION_POSTS.actionAccept, () => page.click(ACTION_ACCEPT), { expectStatus: 409 });
        const refused = page.locator(`${COMBAT} [data-expedition-error]:visible`);
        await expect(refused).toHaveCount(1);
        await expect(refused).toHaveText(/\S/);
        // The Defend was written, and not the blow.
        expect(onTheRecord(dashboard)).toMatchObject({ actions: actions + 1 });
        // Chosen again, the stance is the response, and it can be accepted.
        await chooseOnTheWorkbench(page, { ...blow, letter: null });
        await chooseAndPaint(page, () => bench.locator('[data-option-attack] input[name="letter"]').check());
        await expect(bench.locator('#expedition-workbench-responses input[value="defending"]')).toBeChecked();
        await acceptAction(page);
        expect(onTheRecord(dashboard)).toMatchObject({ actions: actions + 2 });
        await other.close();
    });

    test('a natural 20 brings its second roll and the damage rolls, thrown, and the second roll another', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench } = await aBlowChosen(page, 'E2E Panel critical');
        await rollAgain(page, SEED_OF_A_NATURAL_20);
        const slots = await page.locator(`${ACTION} [data-action-row]`).evaluateAll((rows) => rows.map((row) => row.dataset.actionRow));
        expect(slots.slice(0, 4)).toEqual([ATTACK_ROLL, CONFIRM_ROLL, DAMAGE_ROLL, SECOND_DAMAGE_ROLL]);
        await expect(bench.locator(actionVerdict(ATTACK_ROLL))).toHaveClass(GOOD);
        for (const slot of slots) await expect(bench.locator(actionBox(slot))).toHaveValue(/^\d+$/);
        await expect(bench.locator(`${ACTION} .is-off`)).toHaveCount(0);

        // The second roll at its least and at its most: another result, and
        // one damage roll more.
        const verdict = bench.locator(actionVerdict(CONFIRM_ROLL));
        await typeOnTheAction(page, 1, actionBox(CONFIRM_ROLL));
        await expectRolls(page, [ATTACK_ROLL, CONFIRM_ROLL, DAMAGE_ROLL, SECOND_DAMAGE_ROLL]);
        const ordinary = await verdict.innerText();
        await typeOnTheAction(page, 20, actionBox(CONFIRM_ROLL));
        await expectRolls(page, [ATTACK_ROLL, CONFIRM_ROLL, DAMAGE_ROLL, SECOND_DAMAGE_ROLL, '1-damage-3']);
        await expect(verdict).toHaveClass(GOOD);
        await expect(verdict).not.toHaveText(ordinary);
        // One pair of points, beside the last damage roll.
        await expect(bench.locator(FATIGUE)).toHaveCount(1);
        await expect(bench.locator(`${actionRow('1-damage-3')} input[name="fatigue"]`)).toBeEnabled();
        expect(onTheRecord(dashboard)).toMatchObject({ pairings: 0, actions: 0 });
    });

    test('a natural 1 brings its fumble, and Accept writes the action with how it was rolled', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench } = await aBlowChosen(page, 'E2E Panel fumble');
        await rollAgain(page, SEED_OF_A_NATURAL_20);
        await rollAgain(page, SEED_OF_A_NATURAL_1);
        await expect(bench.locator(actionVerdict(ATTACK_ROLL))).toHaveClass(BAD);
        await expectRolls(page, [ATTACK_ROLL, FUMBLE_ROLL, DAMAGE_ROLL]);
        await expect(bench.locator(`${actionRow(DAMAGE_ROLL)}.is-off`)).toHaveCount(1);
        await acceptAction(page);
        await expect(bench.locator(ACTION_THROWN)).toHaveCount(0);
        const record = onTheRecord(dashboard);
        expect(record.actions).toBe(1);
        expect(record.newest_action_rolls).toMatchObject([
            { purpose: 'attack', faces: [1], stated: false, rolled_again: 2 },
            { purpose: 'fumble', stated: false, rolled_again: 0 },
        ]);
    });

    test('Accept takes the number typed, and the rest as the site threw them', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Panel accept');
        await rollAgain(page, SEED_OF_A_NATURAL_1);
        await typeOnTheAction(page, face);
        const damage = await bench.locator(actionBox(DAMAGE_ROLL)).inputValue();
        const loss = [await bench.locator(FATIGUE).inputValue(), await bench.locator(BODY).inputValue()].map(Number);
        await acceptAction(page);
        const record = onTheRecord(dashboard);
        expect(record.actions).toBe(1);
        const [attack, ...rest] = record.newest_action_rolls;
        expect(attack).toMatchObject({ faces: [face], stated: true, rolled_again: 1 });
        expect(rest).toHaveLength(1);
        expect(rest[0].stated).toBe(false);
        expect(rest[0].faces.reduce((sum, one) => sum + one, 0)).toBeLessThanOrEqual(Number(damage));
        // What the panel said would be lost is what was.
        expect([record.figures[0].fatigue_damage, record.figures[0].body_damage]).toEqual(loss);
    });

    test('Accept pressed straight from a box sends what is typed: taken when the result stands, refused in words when it does not', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Panel straight');
        await typeOnTheAction(page, face);
        const attack = bench.locator(actionBox(ATTACK_ROLL));
        // A hit made a miss: the answers slow, so Accept is pressed while the
        // number is on its way, and waits its turn.
        let posts = postsOf(page);
        let letGo = await holdBack(page, EXPEDITION_POSTS.actionChange);
        await attack.fill('2');
        await page.click(ACTION_ACCEPT);
        const refused = page.waitForResponse((response) => response.url().endsWith(EXPEDITION_POSTS.actionAccept));
        letGo();
        expect((await refused).status()).toBe(409);
        await untilNothingPending(page);
        expect(posts).toEqual(['actionChange', 'actionAccept']);
        await expect(attack).toHaveValue('2');
        await expect(bench.locator(actionVerdict(ATTACK_ROLL))).toHaveClass(BAD);
        await expect(page.locator(ERROR)).toBeVisible();
        expect(onTheRecord(dashboard)).toMatchObject({ actions: 0 });
        await page.unroute(`**${EXPEDITION_POSTS.actionChange}`);

        // A miss made another miss: the same result, so both are taken.
        posts = postsOf(page);
        letGo = await holdBack(page, EXPEDITION_POSTS.actionChange);
        await attack.fill('3');
        expect(face, 'a 3 misses too').toBeGreaterThan(3);
        await page.click(ACTION_ACCEPT);
        const taken = page.waitForResponse((response) => response.url().endsWith(EXPEDITION_POSTS.actionAccept));
        letGo();
        expect((await taken).status()).toBe(200);
        await untilNothingPending(page);
        const record = onTheRecord(dashboard);
        expect(record.actions).toBe(1);
        expect(record.newest_action_rolls).toMatchObject([{ purpose: 'attack', faces: [3], stated: true }]);
    });

    test('a press made while another is on its way is done after it, by its own button', async ({ page }) => {
        test.setTimeout(120000);
        const { bench, face } = await aBlowChosen(page, 'E2E Panel slow');
        await typeOnTheAction(page, face);
        const before = await numbersOf(page);
        await untilNothingPending(page);
        const posts = [];
        page.on('request', (request) => {
            if (request.method() === 'POST') posts.push(JSON.parse(request.postData()).slot);
        });
        // The damage's Roll, and the option's modifier, each pressed while
        // the first is held: every one is sent, in order.
        const letGo = await holdBack(page, EXPEDITION_POSTS.actionRoll);
        const modifier = bench.locator('input[name="modifier"]');
        await page.click(actionRoll(DAMAGE_ROLL));
        await modifier.fill('1');
        await modifier.press('Tab');
        await page.click(ACTION_REROLL);
        const last = page.waitForResponse((response) => response.request().postData()?.includes('"slot":""') ?? false);
        letGo();
        await last;
        await untilNothingPending(page);
        expect(posts).toEqual([DAMAGE_ROLL, undefined, '']);
        await expect(modifier).toHaveValue('1');
        expect(await numbersOf(page)).not.toEqual(before);
    });

    test('a number typed for one action is not in the boxes of another, and is there on coming back only if it was sent', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, memberRef, beastRef, face } = await aBlowChosen(page, 'E2E Panel another');
        const attack = bench.locator(actionBox(ATTACK_ROLL));
        // No number a die shows, so it stays in the box, unsent, and is for that
        // throw alone.
        await attack.fill('99');
        await untilPainted(page, EXPEDITION_POSTS.actionRoll, () => bench.locator(ACTION_REROLL).click());
        await expect(attack).not.toHaveValue('99');
        await expect(attack).toHaveAttribute('aria-invalid', 'false');
        await typeOnTheAction(page, face);
        await attack.fill('99');
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await expect(attack).not.toHaveValue('99');
        await expect(attack).toHaveAttribute('aria-invalid', 'false');
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await expect(attack).toHaveValue(String(face));
    });

    test('an option and its response stay chosen as the side and the modifier change, and the dice with them', async ({ page }) => {
        test.setTimeout(120000);
        const { bench } = await aBlowChosen(page, 'E2E Panel kept');
        const thrown = await bench.locator(actionBox(ATTACK_ROLL)).inputValue();
        const chosen = bench.locator('#expedition-workbench-options input[name="letter"]:checked');
        const words = async () => page.locator(`#${await chosen.getAttribute('aria-labelledby')}`).innerText();
        const option = await words();
        const arc = bench.locator('select[name="arc"]');
        const sides = await arc.locator('option').evaluateAll((options) => options.map((one) => one.value));
        for (const side of sides.filter((one) => one !== 'front')) {
            await chooseAndPaint(page, () => arc.selectOption(side));
            // The same action, the side said with it.
            expect(await words(), side).toContain(option);
            await expect(bench.locator('#expedition-workbench-responses input:checked')).toHaveValue('none');
            await expect(bench.locator(ACTION_THROWN)).toBeVisible();
            await expect(bench.locator(actionBox(ATTACK_ROLL))).toHaveValue(thrown);
        }
        await expect(bench.locator(ACTION_WAITING)).toHaveCount(0);
    });

    test('two shots of a quick archer have a row for each roll and one pair of points under them', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Panel two shots', (member) => {
            armWith(member, 'longbow');
            inTheDatabase(`
from characters.models import Character
assert Character.objects.filter(name=${JSON.stringify(member)}).update(dexterity=${QUICK_ENOUGH}) == 1
`);
        }, '6');
        const second = ['2-attack-1', '2-damage-1'];
        await typeOnTheAction(page, face);
        const damage = actionBox(DAMAGE_ROLL);
        await typeOnTheAction(page, await page.locator(damage).getAttribute('min'), damage);
        await typeOnTheAction(page, 2, actionBox(second[0]));
        await expectRolls(page, [ATTACK_ROLL, DAMAGE_ROLL, ...second]);
        await expect(bench.locator(`${actionRow(second[1])}.is-off`)).toHaveCount(1);
        await expect(bench.locator(FATIGUE)).toHaveCount(1);
        await expect(bench.locator(`${ACTION} [data-action-row] input[name="fatigue"]`)).toHaveCount(0);
        await expect(bench.locator(FATIGUE)).toBeEnabled();
        const titles = await bench.locator(`${ACTION} [data-action-row] strong[id$="-title"]`).allInnerTexts();
        expect(new Set(titles).size, 'each row is named apart').toBe(4);
        await acceptAction(page);
        expect(onTheRecord(dashboard).newest_action_rolls).toMatchObject([
            { purpose: 'attack', stated: true }, { purpose: 'damage' }, { stated: true },
        ]);
    });

    test('a double press of Accept writes the one action', async ({ page }) => {
        test.setTimeout(240000);
        await page.clock.install({ time: DOUBLE_PRESS_DAY });
        const { dashboard, face, memberRef, beastRef } = await aBlowChosen(page, 'E2E Panel double press');
        const presses = ['click', 'Enter'].flatMap((by) => [false, true].map((late) => ({ by, late })));
        for (const [index, { by, late }] of presses.entries()) {
            await typeOnTheAction(page, face - 1);
            await acceptWithADoublePress(page, {
                row: ACTION, gone: ACTION_THROWN, after: HEADING, post: EXPEDITION_POSTS.actionAccept, by, late, hour: index + 1,
            });
            expect(onTheRecord(dashboard).actions, `by ${by}`).toBe(1);
            await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
            expect(onTheRecord(dashboard).actions).toBe(0);
            await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        }
    });

    test('while an Accept is awaited nothing is heard, Tab keeps its place, and the action is said once', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, bench, face } = await aBlowChosen(page, 'E2E Panel awaited');
        await typeOnTheAction(page, face - 1);
        await tabWhileAnAcceptIsAwaited(page, {
            row: ACTION, post: EXPEDITION_POSTS.actionAccept, tabbedTo: NEXT_ACTOR, then: HEADING,
        });
        await expect(bench.locator(WORKBENCH_LAST_BLOW)).toBeVisible();
        expect(onTheRecord(dashboard).actions).toBe(1);
    });

    test('on a narrow phone every control is tall enough for a thumb and nothing goes off the side; on a tablet a row is one line', async ({ page }) => {
        test.setTimeout(120000);
        const { bench } = await aBlowChosen(page, 'E2E Panel layout');
        // The most rows a blow has.
        await typeOnTheAction(page, 20);
        await typeOnTheAction(page, 20, actionBox(CONFIRM_ROLL));
        const controls = bench.locator(`${ACTION} [data-focus-key]`);
        for (const screen of [TABLET_SCREEN, NARROW_PHONE]) {
            await page.setViewportSize(screen);
            await inEitherFont(page, async (font) => {
                for (const control of await controls.all()) {
                    const name = `${await control.getAttribute('data-focus-key')} at ${screen.width}px${font}`;
                    await expectTouchTarget(control, name);
                    const box = await control.boundingBox();
                    expect(box.x, `${name} begins on the screen`).toBeGreaterThanOrEqual(0);
                    expect(box.x + box.width, `${name} ends on the screen`).toBeLessThanOrEqual(screen.width);
                }
                expect(await page.evaluate(() => document.documentElement.scrollWidth), `no scroll sideways${font}`)
                    .toBeLessThanOrEqual(screen.width);
                if (screen !== TABLET_SCREEN) return;
                const middles = await bench.locator(`${actionRow(ATTACK_ROLL)} :is(button, input)`).evaluateAll((parts) => (
                    parts.map((part) => part.getBoundingClientRect()).map((box) => box.y + box.height / 2)
                ));
                expect(Math.max(...middles) - Math.min(...middles), 'one line').toBeLessThanOrEqual(2);
            });
        }
    });
});
