/**
 * Shots and throws on the adventure dashboard's combat panel (tarmar-studio
 * #427, slice 10): a shot from a stated range resolved with the server's
 * dice, a player's d20 for a shot stated at the table, and a crossbow that
 * reloads over the turns until the Game Master makes it ready again.
 *
 * Nothing is rolled here and no number is this file's. What a row and a card
 * show is held to what the server reads for them (expeditions.combat
 * .combat_table, asked through a Django shell), which is the engine's own;
 * and the dice pinned for a shot are a seed the engine was asked for, played
 * on the pairing's own table. The member's numbers are fixed, so how long
 * the crossbow takes to load is the same every run. No row of any canon is
 * written here.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { pinDice } = require('./dice');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, addPeople, deleteExpeditionsNamed,
    armWith, armPeopleWith, onTheRecord, seedsFor, LOG_ENTRY, COMBAT, EXCHANGE, LINE, memberButton,
    partyButtons, othersButtons, LOG_UNDER, STATE_FORM, PICK_ATTRIBUTE,
} = require('./expedition');

/** The engine's name for a shot, as its menu names it. */
const MISSILE_ATTACK = 'MISSILE ATTACK';

test.describe('The adventure dashboard: shots and throws', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /**
     * An expedition with one member holding a weapon the spec names, and
     * whoever else the test stands.
     * @returns {Promise<{dashboard: string, member: string}>}
     */
    async function aTable(page, prefix, itemId) {
        const member = uniqueName('Shooter');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWith(member, itemId);
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        return { dashboard, member };
    }

    async function aBeast(page) {
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
    }

    /** Set one fighter against another by two presses. */
    async function pair(page, first, second) {
        await first.click();
        await untilAnswered(page, EXPEDITION_POSTS.pair, () => second.click());
    }

    /** State a row's range through its own form. */
    async function atRange(page, row, hexes) {
        await row.locator('input[name="range"]').fill(String(hexes));
        await untilAnswered(page, EXPEDITION_POSTS.pairingFacts, () => (
            row.locator('form[action$="/facts/"] button').click()
        ));
    }

    test('a person\'s shot from a stated range is priced as the engine prices it and resolved with the server\'s dice', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard } = await aTable(page, 'E2E Shot', 'broadsword');
        await addPeople(page, 'archer');
        // A person's numbers, bow and bow skill are rolled: fixed, as the
        // member's numbers are.
        armPeopleWith(dashboard, 'longbow');
        const combat = page.locator(COMBAT);
        const archer = othersButtons(page).first();
        await pair(page, archer, partyButtons(page).first());
        const row = combat.locator(EXCHANGE).first();
        await atRange(page, row, 4);

        // The row's line is the server's, and the attack it prices is the
        // engine's shot at that range.
        let record = onTheRecord(dashboard);
        expect(record.exchanges[0].range).toBe(4);
        expect(record.exchanges[0].attack).toBe(MISSILE_ATTACK);
        await expect(row.locator(LINE)).toHaveText(record.exchanges[0].line);
        await expect(row.locator('form[action$="/resolve/"]:not(.expedition-option-act)')).toHaveCount(1);

        // Pinned to a seed the engine says lands: the log has the action and
        // the member is hurt on the record.
        const seeds = seedsFor(dashboard);
        expect(seeds.hit).toBeGreaterThan(0);
        await pinDice(page, '**/combat/pairings/*/resolve/', seeds.hit);
        await untilAnswered(page, EXPEDITION_POSTS.resolve, () => (
            row.locator('form[action$="/resolve/"]:not(.expedition-option-act) button').click()
        ));
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'action');
        expect(await page.locator(LOG_ENTRY).first().locator(LOG_UNDER).count()).toBeGreaterThan(0);
        record = onTheRecord(dashboard);
        expect(record.members[0].fatigue_damage + record.members[0].body_damage).toBeGreaterThan(0);
        expect(record.newest_action_rolls.every((roll) => !roll.stated)).toBe(true);
    });

    test('a player\'s d20 for a shot is stated at the table and the box then asks for the damage', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Shot Stated', 'longbow');
        await aBeast(page);
        const combat = page.locator(COMBAT);
        await pair(page, memberButton(page, member), othersButtons(page).first());
        const row = combat.locator(EXCHANGE).first();
        await atRange(page, row, 6);
        const box = row.locator(STATE_FORM);
        const total = box.locator('input[name="total"]');

        let record = onTheRecord(dashboard);
        expect(record.exchanges[0].attack).toBe(MISSILE_ATTACK);
        await expect(row.locator(LINE)).toHaveText(record.exchanges[0].line);
        await expect(box).toHaveAttribute('data-owed-dice', '1d20');
        await expect(box).toHaveAttribute('data-owed-purpose', 'attack');

        // The face the row names hits: the die is held, nothing is written,
        // and the same box asks for the shot's damage.
        // Both figures' numbers are fixed (the beast's are the bestiary's),
        // so the face is the same every run; below 20, it is no critical.
        const { face } = record.exchanges[0];
        expect(face).toBeLessThan(20);
        await total.fill(String(face));
        await untilAnswered(page, EXPEDITION_POSTS.state, () => total.press('Enter'));
        await expect(box).toHaveAttribute('data-owed-purpose', 'damage');
        record = onTheRecord(dashboard);
        expect(record.held).toEqual([[face]]);
        expect(record.kinds).not.toContain('action');

        // The damage: the shot is written, its rolls marked as stated.
        await total.fill(await total.getAttribute('max'));
        await untilAnswered(page, EXPEDITION_POSTS.state, () => box.locator('button').click());
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'action');
        record = onTheRecord(dashboard);
        expect(record.held).toEqual([[]]);
        expect(record.newest_action_rolls.length).toBeGreaterThan(1);
        expect(record.newest_action_rolls.every((roll) => roll.stated)).toBe(true);
    });

    test('a crossbow shot leaves it reloading, a turn counts the reload down, and the Game Master makes it ready again', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard, member } = await aTable(page, 'E2E Crossbow', 'light_crossbow');
        await aBeast(page);
        const combat = page.locator(COMBAT);
        const shooter = memberButton(page, member);
        const ref = await shooter.getAttribute(PICK_ATTRIBUTE);
        const card = combat.locator(`[data-fighter="${ref}"]`);
        const chips = card.locator('.expedition-chip:not(.expedition-chip-dice)');
        const ready = card.locator('form[action$="/combat/ready/"] button');
        await pair(page, shooter, othersButtons(page).first());
        const row = combat.locator(EXCHANGE).first();
        await atRange(page, row, 4);
        const box = row.locator(STATE_FORM);
        await expect(ready).toHaveCount(0);

        // A face below the one that hits, and no natural 1 (the only face
        // that fumbles): a plain miss, and one die ends the shot.
        let record = onTheRecord(dashboard);
        expect(record.exchanges[0].attack).toBe(MISSILE_ATTACK);
        expect(record.exchanges[0].face).toBeGreaterThan(2);
        await box.locator('input[name="total"]').fill('2');
        await untilAnswered(page, EXPEDITION_POSTS.state, () => box.locator('button').click());
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'action');

        // The bolt is spent: the card says how long the reload has to go,
        // in the server's words, and offers "ready to shoot again".
        record = onTheRecord(dashboard);
        const loading = record.cards[ref];
        expect(loading.reload).toBeGreaterThan(1);
        expect(loading.ready).toBe(true);
        await expect(chips).toHaveText(loading.chips);
        await expect(ready).toHaveCount(1);

        // A turn counts it down by one.
        await untilAnswered(page, EXPEDITION_POSTS.nextTurn, () => page.click('#expedition-next-turn'));
        record = onTheRecord(dashboard);
        expect(record.cards[ref].reload).toBe(loading.reload - 1);
        await expect(chips).toHaveText(record.cards[ref].chips);
        expect(record.cards[ref].chips).not.toEqual(loading.chips);

        // The Game Master's word makes it ready at once: one line in the
        // log, the reload gone from the card, and the row asks for a shot.
        await untilAnswered(page, EXPEDITION_POSTS.ready, () => ready.click());
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'readied');
        record = onTheRecord(dashboard);
        expect(record.cards[ref].reload).toBe(0);
        expect(record.cards[ref].ready).toBe(false);
        await expect(chips).toHaveText(record.cards[ref].chips);
        await expect(ready).toHaveCount(0);
        await expect(box).toHaveAttribute('data-owed-purpose', 'attack');
        expect(record.exchanges[0].attack).toBe(MISSILE_ATTACK);
    });
});
