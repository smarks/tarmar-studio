/**
 * The adventure dashboard's combat panel (tarmar-studio #427), as a Game
 * Master uses it at the table: choose who acts against whom on the workbench
 * and read what the actor needs on the d20; state the arc, the range and his
 * own modifier; have a figure defend; type the dice thrown at the table,
 * resolve the blow and undo it; and close the fight.
 *
 * Nothing is rolled here and no number is this file's. What the page shows
 * is held to what the server reads from the records for the same choices
 * (expeditions.workbench.reading and expeditions.combat.read_exchange, asked
 * through a Django shell), which is the engine's own arithmetic; and a
 * change of the facts is held to the engine's own difference for it. No row
 * of any canon is written here. The workbench's own spec
 * (expedition-workbench.spec.js) holds its choices, its dice and its
 * outcome; this one holds the panel around it.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, scrollsSideways, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { pinDice } = require('./dice');
const {
    PHONE_SCREEN, TABLET_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, endExpedition, reopenExpedition, addMember, addBeastNamed,
    deleteExpeditionsNamed, armWithASword, faceNeeded, onTheRecord, LOG_ENTRY, COMBAT,
    PAIRING, WORKBENCH_LINE, WORKBENCH_ROLL,
    WORKBENCH_LAST_BLOW, PARTY_SIDE, OTHERS_SIDE,
    partyCards, othersCards, fighterRef, chooseThePricedAttack, setOnTheWorkbench,
    stateOnTheWorkbench, acceptAll, asksFor, MONSTERS_PANEL, PARTY_PANEL, OTHERS_CARD, LOG_UNDER,
    daysThatMeetNothing, untilPainted, chooseAndPaint, openDamageSet,
    acceptEveryInitiative,
    beginNextTurn, WORKBENCH_ROLL_THROWN,
} = require('./expedition');

/** The numbers the workbench's line carries on the page. */
async function shown(page) {
    const line = page.locator(`${COMBAT} ${WORKBENCH_LINE}`);
    return {
        face: Number(await line.getAttribute('data-face')),
        target_number: Number(await line.getAttribute('data-target-number')),
        bonus: Number(await line.getAttribute('data-bonus')),
        line: (await line.textContent()).trim(),
    };
}

/** The numbers the server reads for the same choices. */
function read(bench) {
    return {
        face: bench.face, target_number: bench.target_number, bonus: bench.bonus, line: bench.line,
    };
}

test.describe('The adventure dashboard: combat, set and read', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    function named(prefix) {
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        return name;
    }

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /**
     * An expedition with one armed member and two of a catalog beast.
     * @returns {Promise<{dashboard: string, member: string, memberRef: string, beastRef: string}>}
     */
    async function aTable(page, prefix) {
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const dashboard = await startExpedition(page, named(prefix));
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 2);
        return {
            dashboard,
            member,
            memberRef: await fighterRef(partyCards(page).first()),
            beastRef: await fighterRef(othersCards(page).first()),
        };
    }

    test('the workbench prices the attack as the engine does: the arc, the modifier and a range each move it', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, memberRef, beastRef } = await aTable(page, 'E2E Combat');
        const combat = page.locator(COMBAT);
        await expect(partyCards(page)).toHaveCount(1);
        await expect(othersCards(page)).toHaveCount(2);
        await expect(combat.locator('#expedition-no-exchanges')).toBeVisible();

        // The member against a beast: the line is what the server reads.
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        let record = onTheRecord(dashboard);
        const before = record.bench;
        expect(before.face).toBeGreaterThanOrEqual(2);
        expect(await shown(page)).toEqual(read(before));
        // Choosing writes nothing: no pairing, and no line in the log.
        expect(record.pairings).toBe(0);
        expect(record.kinds).toEqual(['started', 'member_added', 'beasts_added']);

        // From the side: the bonus is the engine's side bonus better, shown
        // in the choice's own label and broken out under the line.
        const arc = combat.locator('select[name="arc"]');
        // The attack priced from there is the engine's own for it, so it is
        // chosen again after each change of the facts.
        const atTheBeast = { actor: memberRef, target: beastRef };
        await chooseAndPaint(page, () => arc.selectOption('side'));
        await chooseThePricedAttack(page, dashboard, atTheBeast);
        record = onTheRecord(dashboard);
        expect(record.bench.arc).toBe('side');
        expect(record.bench.bonus - before.bonus).toBe(record.side_bonus);
        expect(await shown(page)).toEqual(read(record.bench));
        const signed = (number) => `${number >= 0 ? '+' : ''}${number}`;
        const breakdown = combat.locator('#expedition-workbench-breakdown');
        expect(record.side_bonus).toBeGreaterThan(0);
        expect(record.rear_bonus).toBeGreaterThan(record.side_bonus);
        await expect(breakdown).toHaveAttribute('data-position-bonus', String(record.side_bonus));
        await expect(breakdown).toHaveAttribute('data-priced-arc', 'side');
        await expect(breakdown).toContainText(signed(record.side_bonus));
        await expect(arc.locator('option[value="side"]')).toContainText(`(${signed(record.side_bonus)})`);
        await expect(arc.locator('option[value="rear"]')).toContainText(`(${signed(record.rear_bonus)})`);
        await expect(arc.locator('option[value="front"]')).toContainText(`(${signed(0)})`);
        // From the rear, the rear's; then back to the side for what follows.
        await chooseAndPaint(page, () => arc.selectOption('rear'));
        await chooseThePricedAttack(page, dashboard, atTheBeast);
        await expect(breakdown).toHaveAttribute('data-position-bonus', String(record.rear_bonus));
        expect(onTheRecord(dashboard).bench.bonus - before.bonus).toBe(record.rear_bonus);
        await chooseAndPaint(page, () => arc.selectOption('side'));
        await chooseThePricedAttack(page, dashboard, atTheBeast);
        await expect(breakdown).toHaveAttribute('data-priced-arc', 'side');

        // His own modifier is added to the roll, and the face needed moves.
        await setOnTheWorkbench(page, 'modifier', '-3');
        await chooseThePricedAttack(page, dashboard, atTheBeast);
        const modified = onTheRecord(dashboard).bench;
        expect(modified.bonus - record.bench.bonus).toBe(-3);
        expect(modified.target_number).toBe(record.bench.target_number);
        // Three higher, unless only a natural 20 hits by then.
        expect(record.bench.face).toBe(faceNeeded(record.bench));
        expect(modified.face).toBe(faceNeeded(modified));
        expect(modified.face).toBeGreaterThan(record.bench.face);
        expect(await shown(page)).toEqual(read(modified));

        // A sword set at a range has no shot, and its charge is moved at
        // the table: no attack is listed here (issue #518) and no line is
        // priced. What is listed is the actor's own, aimed at nobody (a
        // Dodge from a range, issue #524), as the server lists it.
        await setOnTheWorkbench(page, 'range', '6');
        await expect(combat.locator('#expedition-workbench-options [data-option-attack]')).toHaveCount(0);
        await expect(combat.locator(WORKBENCH_LINE)).toHaveCount(0);
        const atRange = onTheRecord(dashboard).shownOptions;
        expect(atRange.every((option) => !option.aimed)).toBe(true);
        await expect(combat.locator('#expedition-workbench-options input[name="letter"]'))
            .toHaveCount(atRange.length);
        for (const { letter } of atRange) {
            await expect(combat.locator(`#expedition-workbench-options input[name="letter"][value="${letter}"]`)).toHaveCount(1);
        }
        await setOnTheWorkbench(page, 'range', '');
        await chooseThePricedAttack(page, dashboard, atTheBeast);
        expect(await shown(page)).toEqual(read(onTheRecord(dashboard).bench));

        // After a reload the workbench is as it was left.
        await page.reload();
        expect(await shown(page)).toEqual(read(modified));
    });

    test('a target that defends is harder to hit until the next turn begins', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, memberRef, beastRef } = await aTable(page, 'E2E Stance');
        const combat = page.locator(COMBAT);
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        const plain = onTheRecord(dashboard).bench;
        const beast = combat.locator(OTHERS_CARD).first();

        await untilAnswered(page, EXPEDITION_POSTS.stance, () => (
            beast.locator('[data-focus-key^="defending-"]').click()
        ));
        await expect(beast.locator('.expedition-chip')).toHaveCount(1);
        let record = onTheRecord(dashboard);
        expect(Object.values(record.stances)).toContainEqual({ defending: true });
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'stance');
        // The button pressed still has the focus, and now lets the stance go.
        await expect(beast.locator('[data-focus-key^="defending-"]')).toBeFocused();
        // Against a target who stands defending, the workbench prices the
        // blow with the engine's defend bonus: the stance taken on the card
        // since None was chosen is the response shown (issue #546).
        await expect(combat.locator('#expedition-workbench-responses input[value="defending"]')).toBeChecked();
        record = onTheRecord(dashboard);
        expect(record.bench.target_number - plain.target_number).toBe(record.defend_bonus);
        expect(await shown(page)).toEqual(read(record.bench));

        // The next turn lets go of it, the engine's way, and counts the turn.
        await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '0');
        await beginNextTurn(page);
        await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '1');
        await expect(beast.locator('.expedition-chip')).toHaveCount(0);
        record = onTheRecord(dashboard);
        expect(record.turn).toBe(1);
        expect(Object.values(record.stances)).not.toContainEqual({ defending: true });
        // The turn's line, and, its rolls accepted, the initiative's after it.
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'turn');
        await acceptEveryInitiative(page);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'initiative_rolled');
        await expect(page.locator(LOG_ENTRY).nth(1)).toHaveAttribute('data-event-kind', 'turn');

        // Down stays down across a turn.
        await untilAnswered(page, EXPEDITION_POSTS.stance, () => (
            beast.locator('[data-focus-key^="prone-"]').click()
        ));
        await beginNextTurn(page);
        await expect(beast.locator('.expedition-chip')).toHaveCount(1);
        expect(Object.values(onTheRecord(dashboard).stances)).toContainEqual({ prone: true });
    });

    test('a wound set on a card moves the workbench with it', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, memberRef, beastRef } = await aTable(page, 'E2E Combat Wound');
        const combat = page.locator(COMBAT);
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await expect(combat.locator(WORKBENCH_LINE)).toHaveCount(1);

        // The beast is brought to nothing on its own card in the monsters
        // panel: the combat panel is drawn again with it, its card says it
        // is out of the fight, and the workbench no longer prices a blow.
        const card = page.locator(`${MONSTERS_PANEL} .expedition-figure`).first();
        await card.locator('details.expedition-control').first().locator('summary').click();
        await card.locator('input[name="body"]').fill('0');
        await untilAnswered(page, EXPEDITION_POSTS.figurePools, () => (
            card.locator('form[action$="/pools/"] button[type="submit"]').click()
        ));
        await expect(combat.locator(`${OTHERS_CARD} .expedition-fighter-state`).first()).toBeVisible();
        await expect(combat.locator(WORKBENCH_ROLL_THROWN)).toHaveCount(0);
        await expect(combat.locator('#expedition-workbench-resolve')).toHaveCount(0);
        await expect(combat.locator(`${WORKBENCH_ROLL}-verdict`)).toHaveText(onTheRecord(dashboard).benchWhyNot);
    });

    test('a monster\'s blow thrown at the table is resolved, undone, and the fight closed with one line in the member\'s history', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member, memberRef, beastRef } = await aTable(page, 'E2E Resolve');
        const combat = page.locator(COMBAT);
        const party = page.locator(`${PARTY_PANEL} .expedition-member`, { hasText: member });
        const pool = party.locator('.expedition-pool-fatigue .expedition-pool-figure');
        let record = onTheRecord(dashboard);
        const whole = record.members[0].fatigue_maximum;
        await expect(pool).toHaveText(`${whole}/${whole}`);

        /** The beast's blow at the member: the face it needs, then the most damage. */
        const hit = async () => {
            await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
            await stateOnTheWorkbench(page, onTheRecord(dashboard).bench.face);
            const total = combat.locator(`${WORKBENCH_ROLL} input[name="total"]`);
            while (await combat.locator(WORKBENCH_ROLL_THROWN).count()) {
                await stateOnTheWorkbench(page, await total.getAttribute('max'));
            }
        };

        // A hit: the wound is on the member's record at once, the party
        // panel shows it, and the log has the engine's lines, marked stated.
        await hit();
        let line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', record.kindAction);
        expect(await line.locator(LOG_UNDER).count()).toBeGreaterThan(0);
        record = onTheRecord(dashboard);
        const hurt = record.members[0];
        expect(hurt.fatigue_damage + hurt.body_damage).toBeGreaterThan(0);
        expect(record.newest_action_rolls.every((roll) => roll.stated)).toBe(true);
        await expect(pool).toHaveText(`${hurt.fatigue}/${whole}`);
        expect(hurt.fight_lines).toBe(0);
        await expect(combat.locator(PAIRING)).toHaveCount(1);
        await expect(page.locator('#expedition-undo-would')).toBeVisible();

        // Undo hands it back, and the line stays in the log, marked.
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(pool).toHaveText(`${whole}/${whole}`);
        expect(onTheRecord(dashboard).members[0].fatigue_damage).toBe(0);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');
        await expect(page.locator(`${LOG_ENTRY}.expedition-log-undone`)).toHaveCount(1);

        // Struck again, and the fight ended, asked first: one line in the
        // member's history, the table cleared, the wound kept.
        await hit();
        await page.click('#expedition-end-combat');
        await untilAnswered(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await expect(combat.locator(PAIRING)).toHaveCount(0);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'combat_ended');
        record = onTheRecord(dashboard);
        expect(record.pairings).toBe(0);
        expect(record.turn).toBe(0);
        expect(record.members[0].fight_lines).toBe(1);
        expect(record.members[0].fatigue_damage + record.members[0].body_damage).toBeGreaterThan(0);
        await page.reload();
        await expect(page.locator(`${PARTY_PANEL} .expedition-member`, { hasText: member })
            .locator('.expedition-pool-fatigue .expedition-pool-figure')).toHaveText(`${record.members[0].fatigue}/${whole}`);

        // Undo puts the fight back: the attack is at the table again, and the
        // blow in it can be handed back in its turn.
        const undo = () => untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await undo();
        await expect(combat.locator(PAIRING)).toHaveCount(1);
        await expect(page.locator('#expedition-end-combat')).toBeEnabled();
        record = onTheRecord(dashboard);
        expect(record.pairings).toBe(1);
        expect(record.members[0].fight_lines).toBe(2);
        await undo();
        await expect(pool).toHaveText(`${whole}/${whole}`);
        expect(onTheRecord(dashboard).members[0].fatigue_damage).toBe(0);
    });

    test('an expedition reopened has its fight open again, and the blow before its end can be undone', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, member, memberRef, beastRef } = await aTable(page, 'E2E Reopened Fight');
        const combat = page.locator(COMBAT);
        const pool = page.locator(`${PARTY_PANEL} .expedition-member`, { hasText: member })
            .locator('.expedition-pool-fatigue .expedition-pool-figure');
        const whole = onTheRecord(dashboard).members[0].fatigue_maximum;
        await chooseThePricedAttack(page, dashboard, { actor: beastRef, target: memberRef });
        await stateOnTheWorkbench(page, onTheRecord(dashboard).bench.face);
        const total = combat.locator(`${WORKBENCH_ROLL} input[name="total"]`);
        while (await combat.locator(WORKBENCH_ROLL_THROWN).count()) {
            await stateOnTheWorkbench(page, await total.getAttribute('max'));
        }
        await expect(pool).not.toHaveText(`${whole}/${whole}`);

        await endExpedition(page);
        expect(onTheRecord(dashboard).members[0].fight_lines).toBe(1);
        await reopenExpedition(page);
        expect(onTheRecord(dashboard).members[0].fight_lines).toBe(2);
        // The end is marked as taken back, and the blow is what Undo offers.
        await expect(page.locator(`${LOG_ENTRY}[data-event-kind="ended"]`)).toHaveClass(/expedition-log-undone/);
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(pool).toHaveText(`${whole}/${whole}`);
        expect(onTheRecord(dashboard).members[0].fatigue_damage).toBe(0);
    });

    test('End combat is not there until there is a fight to end, and is gone once it is ended, moving nothing', async ({ page }) => {
        await aTable(page, 'E2E Nothing To End');
        const end = page.locator('#expedition-end-combat');
        const row = page.locator('.expedition-combat-turn');
        // Figures stand and nobody is seated yet: nothing to end.
        await expect(row).toBeVisible();
        await expect(end).toHaveCount(0);
        const { height } = await row.boundingBox();

        // A stance taken seats its fighter, and the same answer brings it.
        await untilPainted(page, EXPEDITION_POSTS.stance, () => partyCards(page).first().locator('.expedition-stances button').first().click());
        await expect(end).toBeEnabled();
        expect((await row.boundingBox()).height).toBeCloseTo(height, 0);

        // Ended, it is gone again, and the keyboard's focus, which it can no
        // longer hold, is still in the combat panel.
        await end.click();
        await untilPainted(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await expect(end).toHaveCount(0);
        await expect(page.locator(`${COMBAT} :focus`)).toHaveCount(1);
    });

    test('Undo asks first before it takes back figures it stood, and is one press for any other line', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard } = await aTable(page, 'E2E Undo Asks');
        await expect(othersCards(page)).toHaveCount(2);

        // A day counted, whose checks meet nothing, is one press.
        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));
        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'undone');

        // The beasts' arrival is next: the page asks, naming the line, and
        // sends nothing until it is answered.
        const arrival = page.locator(`${LOG_ENTRY}[data-event-kind="beasts_added"] .expedition-log-line`);
        const line = (await arrival.textContent()).trim();
        let posted = 0;
        page.on('request', (request) => {
            if (request.method() === 'POST' && /\/undo\/$/.test(new URL(request.url()).pathname)) posted += 1;
        });
        await page.click('#expedition-undo');
        const question = page.locator('.notice-confirm');
        await expect(question).toBeVisible();
        await expect(question).toContainText(line);
        expect(posted).toBe(0);
        expect(onTheRecord(dashboard).kinds.filter((kind) => kind === 'undone')).toHaveLength(1);

        await untilAnswered(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(othersCards(page)).toHaveCount(0);
        expect(onTheRecord(dashboard).kinds.filter((kind) => kind === 'undone')).toHaveLength(2);
    });

    test('a natural 20 thrown at the table asks for the confirm and each damage roll, a reload keeps what is held, and Start over lets the dice go', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, memberRef, beastRef } = await aTable(page, 'E2E Natural');
        const combat = page.locator(COMBAT);
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        const box = combat.locator(WORKBENCH_ROLL_THROWN);
        const total = box.locator('input[name="total"]');
        await asksFor(page, 'attack', '1d20');

        // A total the die cannot show cannot be accepted; sent all the same,
        // it is refused where it was typed, and nothing is held.
        await total.fill('21');
        await expect(box.locator(`${WORKBENCH_ROLL}-accept`)).toBeDisabled();
        await total.evaluate((input) => input.form.setAttribute('novalidate', ''));
        await untilAnswered(page, EXPEDITION_POSTS.workbenchState, () => total.evaluate((input) => input.form.requestSubmit()), { expectStatus: 400 });
        await expect(combat.locator('#expedition-workbench [data-expedition-error]').first()).toBeVisible();
        expect(onTheRecord(dashboard).pairings).toBe(0);

        // Stated, then let go: the box asks for the attack again.
        await stateOnTheWorkbench(page, 20);
        await asksFor(page, 'confirm');
        // A reload in mid-entry keeps the die held.
        await page.reload();
        await asksFor(page, 'confirm');
        await expect(combat.locator('#expedition-workbench-held-dice')).toBeVisible();
        expect(onTheRecord(dashboard).held).toEqual([[20]]);
        await untilPainted(page, EXPEDITION_POSTS.startOver, () => combat.locator('#expedition-workbench-start-over').click());
        await asksFor(page, 'attack');
        await expect(combat.locator('#expedition-workbench-start-over')).toHaveCount(0);
        expect(onTheRecord(dashboard).pairings).toBe(0);

        // A natural 20, a confirm that fails, and the damage rolled twice.
        await stateOnTheWorkbench(page, 20);
        await stateOnTheWorkbench(page, 2);
        let damageRolls = 0;
        while (await box.count()) {
            await asksFor(page, 'damage');
            damageRolls += 1;
            expect(damageRolls).toBeLessThan(4);
            await stateOnTheWorkbench(page, await total.getAttribute('min'));
        }
        expect(damageRolls).toBe(2);
        await expect(combat.locator(WORKBENCH_LAST_BLOW)).toHaveAttribute('data-written', 'true');
        const record = onTheRecord(dashboard);
        expect(record.newest_action_rolls.map((roll) => roll.purpose)).toEqual(['attack', 'confirm', 'damage', 'damage']);
        expect(record.newest_action_rolls.every((roll) => roll.stated)).toBe(true);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', record.kindAction);
    });

    test('an ended expedition shows the table as it was left and offers no way to change it', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, memberRef, beastRef } = await aTable(page, 'E2E Combat Ended');
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await acceptAll(page);
        await endExpedition(page);

        const combat = page.locator(COMBAT);
        await expect(combat.locator(PAIRING)).toHaveCount(1);
        for (const gone of ['form', 'select', '#expedition-workbench', '#expedition-next-turn']) {
            await expect(combat.locator(gone), gone).toHaveCount(0);
        }
    });

    test('on a phone and a tablet the pairings are a list and a thumb can hit the panel\'s controls', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, memberRef, beastRef } = await aTable(page, 'E2E Combat Phone');
        // A die held for the pair (a natural 20 always owes its confirm), so
        // the pairing is listed and the workbench draws the box, what is
        // held and Start over.
        await chooseThePricedAttack(page, dashboard, { actor: memberRef, target: beastRef });
        await stateOnTheWorkbench(page, 20);

        const combat = page.locator(COMBAT);
        // Every control of the panel, the workbench's included: its lists,
        // its options and responses (their radios as well as their lines),
        // its numbers, the box for a die, Start over and Next actor; and
        // once the blow is written, the boxes that set its damage by hand.
        // The 44px rule holds across the tablet band, the phone's included,
        // so both are measured.
        const controls = combat.locator(':is(button, select, input, summary):visible');
        const thumbSized = async (state) => {
            for (const screen of [PHONE_SCREEN, TABLET_SCREEN]) {
                await page.setViewportSize(screen);
                await page.reload();
                await expect(combat.locator(PAIRING)).toHaveCount(1);
                await expect(combat.locator(`${PARTY_SIDE} [data-fighter]`)).toHaveCount(1);
                await expect(combat.locator(`${OTHERS_SIDE} [data-fighter]`)).toHaveCount(2);
                await inEitherFont(page, async (font) => {
                    const where = `${state} at ${screen.width}px${font}`;
                    expect(await scrollsSideways(page), `the page scrolls sideways, ${where}`).toBe(false);
                    const count = await controls.count();
                    expect(count, `the panel draws its controls, ${where}`).toBeGreaterThan(8);
                    for (let index = 0; index < count; index += 1) {
                        const control = controls.nth(index);
                        const name = `control ${index} (${await control.evaluate((element) => element.id || element.name || element.tagName)}), ${where}`;
                        await expectTouchTarget(control, name);
                        const box = await control.boundingBox();
                        expect(box.x + box.width, `${name} ends on the screen`)
                            .toBeLessThanOrEqual(screen.width);
                    }
                });
            }
        };
        await thumbSized('a die held');

        // The rest of the dice typed, each the least it can show, and the
        // blow written: its outcome, and the damage set by hand beside it.
        // Rolled, a confirmed natural 20 could fell the beast
        // on some throws and not others; the least each die shows cannot.
        const owed = combat.locator(WORKBENCH_ROLL_THROWN);
        while (await owed.count()) {
            await stateOnTheWorkbench(page, await owed.locator('input[name="total"]').getAttribute('min'));
        }
        await expect((await openDamageSet(page)).locator('#expedition-workbench-set-fatigue')).toBeVisible();
        await thumbSized('the blow written');
    });
});
