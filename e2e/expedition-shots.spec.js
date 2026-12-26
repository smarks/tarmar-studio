/**
 * Shots and throws on the adventure dashboard's combat panel (tarmar-studio
 * #427, slice 10): a shot from a stated range resolved with the server's
 * dice, a player's d20 for a shot stated at the table, and a crossbow that
 * reloads over the turns until the Game Master makes it ready again. Each
 * shot is chosen and resolved on the workbench.
 *
 * No number is this file's. What the workbench and a card show is held to
 * what the server reads for them (expeditions.workbench.reading and
 * expeditions.combat.combat_table, asked through a Django shell), which is
 * the engine's own. The member's numbers are fixed, so how long the
 * crossbow takes to load is the same every run. No row of any canon is
 * written here.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, addPeople, deleteExpeditionsNamed,
    armWith, armPeopleWith, onTheRecord, LOG_ENTRY, COMBAT, WORKBENCH_LINE, WORKBENCH_STATE,
    WORKBENCH_LAST_BLOW, partyCards, othersCards, fighterRef, chooseThePricedAttack,
    stateOnTheWorkbench, LOG_UNDER, untilPainted,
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

    /** Press the workbench's Resolve and wait for the line it writes. */
    async function resolve(page) {
        await untilPainted(page, EXPEDITION_POSTS.workbenchResolve, () => (
            page.locator(`${COMBAT} #expedition-workbench-resolve`).click()
        ));
        await expect(page.locator(`${COMBAT} ${WORKBENCH_LAST_BLOW}`)).toHaveAttribute('data-written', 'true');
    }

    test('a person\'s shot from a stated range is priced as the engine prices it and resolved with the server\'s dice', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard } = await aTable(page, 'E2E Shot', 'broadsword');
        await addPeople(page, 'archer');
        // A person's numbers, bow and bow skill are rolled: fixed, as the
        // member's numbers are.
        armPeopleWith(dashboard, 'longbow');
        const combat = page.locator(COMBAT);
        await chooseThePricedAttack(page, dashboard, {
            actor: await fighterRef(othersCards(page).first()),
            target: await fighterRef(partyCards(page).first()),
            range: '4',
        });

        // The workbench's line is the server's for the shot at that range,
        // and the attack it prices is the engine's shot.
        let record = onTheRecord(dashboard);
        expect(record.bench.range).toBe(4);
        expect(record.bench.attack).toBe(MISSILE_ATTACK);
        await expect(combat.locator(WORKBENCH_LINE)).toHaveText(record.bench.line);
        await expect(combat.locator('#expedition-workbench-resolve')).toBeEnabled();

        // Resolve with no die held: the site rolls every die. The log has
        // the action, with the engine's lines under it, the rolls the site's,
        // and the pairing it set stands at that range. Only what holds for
        // every throw is asserted: a natural 1 can fumble the bow out of the
        // archer's hands, and then the pairing prices no shot (#527).
        await resolve(page);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', record.kindAction);
        expect(await page.locator(LOG_ENTRY).first().locator(LOG_UNDER).count()).toBeGreaterThan(0);
        record = onTheRecord(dashboard);
        expect(record.exchanges[0].range).toBe(4);
        expect(record.newest_action_rolls.length).toBeGreaterThan(0);
        expect(record.newest_action_rolls.every((roll) => !roll.stated)).toBe(true);
    });

    test('a player\'s d20 for a shot is stated at the table and the box then asks for the damage', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard } = await aTable(page, 'E2E Shot Stated', 'longbow');
        await aBeast(page);
        const combat = page.locator(COMBAT);
        await chooseThePricedAttack(page, dashboard, {
            actor: await fighterRef(partyCards(page).first()),
            target: await fighterRef(othersCards(page).first()),
            range: '6',
        });
        const box = combat.locator(WORKBENCH_STATE);
        const total = box.locator('input[name="total"]');

        let record = onTheRecord(dashboard);
        await expect(combat.locator(WORKBENCH_LINE)).toHaveText(record.bench.line);
        await expect(box).toHaveAttribute('data-owed-dice', '1d20');
        await expect(box).toHaveAttribute('data-owed-purpose', 'attack');

        // The face the line names hits: the die is held, nothing is
        // written, and the same box asks for the shot's damage.
        // Both figures' numbers are fixed (the beast's are the bestiary's),
        // so the face is the same every run; below 20, it is no critical.
        const { face } = record.bench;
        expect(face).toBeLessThan(20);
        await total.fill(String(face));
        await untilPainted(page, EXPEDITION_POSTS.workbenchState, () => total.press('Enter'));
        await expect(box).toHaveAttribute('data-owed-purpose', 'damage');
        record = onTheRecord(dashboard);
        expect(record.held).toEqual([[face]]);
        expect(record.exchanges[0].attack).toBe(MISSILE_ATTACK);
        expect(record.kinds).not.toContain(record.kindAction);

        // The damage, then Resolve: the shot is written, its rolls marked
        // as stated.
        await stateOnTheWorkbench(page, await total.getAttribute('max'));
        await resolve(page);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', record.kindAction);
        record = onTheRecord(dashboard);
        expect(record.held).toEqual([[]]);
        expect(record.newest_action_rolls.length).toBeGreaterThan(1);
        expect(record.newest_action_rolls.every((roll) => roll.stated)).toBe(true);
    });

    test('a crossbow shot leaves it reloading, a turn counts the reload down, and the Game Master makes it ready again', async ({ page }) => {
        test.setTimeout(180000);
        const { dashboard } = await aTable(page, 'E2E Crossbow', 'light_crossbow');
        await aBeast(page);
        const combat = page.locator(COMBAT);
        const ref = await fighterRef(partyCards(page).first());
        const target = await fighterRef(othersCards(page).first());
        const card = combat.locator(`[data-fighter="${ref}"]`);
        const chips = card.locator('.expedition-chip');
        const ready = card.locator('form[action$="/combat/ready/"] button');
        await chooseThePricedAttack(page, dashboard, { actor: ref, target, range: '4' });
        const box = combat.locator(WORKBENCH_STATE);
        await expect(ready).toHaveCount(0);

        // A face below the one that hits, and no natural 1 (the only face
        // that fumbles): a plain miss, and one die ends the shot.
        let record = onTheRecord(dashboard);
        expect(record.bench.face).toBeGreaterThan(2);
        await stateOnTheWorkbench(page, 2);
        await resolve(page);
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', record.kindAction);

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
        // log, the reload gone from the card, and the workbench, the next
        // turn under way, asks for a shot.
        await untilAnswered(page, EXPEDITION_POSTS.ready, () => ready.click());
        await expect(page.locator(LOG_ENTRY).first()).toHaveAttribute('data-event-kind', 'readied');
        record = onTheRecord(dashboard);
        expect(record.cards[ref].reload).toBe(0);
        expect(record.cards[ref].ready).toBe(false);
        await expect(chips).toHaveText(record.cards[ref].chips);
        await expect(ready).toHaveCount(0);
        await chooseThePricedAttack(page, dashboard, { actor: ref, target, range: '4' });
        await expect(box).toHaveAttribute('data-owed-purpose', 'attack');
        expect(onTheRecord(dashboard).exchanges[0].attack).toBe(MISSILE_ATTACK);
    });
});
