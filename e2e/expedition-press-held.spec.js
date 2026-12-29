/**
 * A press on the adventure dashboard whose two halves an answer comes between
 * (tarmar-studio #578): the button goes down, the server's answer to something
 * else arrives, the button comes up. The answer waits for the press to be over
 * (static/js/expedition.js), so the control pressed is still there to hear it.
 *
 * Playwright's own click holds the button for no time at all, so here it is
 * pressed and let go by hand.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, createNamedCharacter, TEST_ADMIN,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { pinDice } = require('./dice');
const { untilTheNextPressCounts } = require('./answered');
const {
    EXPEDITION_POSTS, CONFIRM_YES, startExpedition, addMember, addBeastNamed, memberRow, fatigueOf, daysCount,
    daysThatMeetNothing, onTheRecord, deleteExpeditionsNamed, untilPainted, untilNothingPending,
    nextTurnAndItsInitiative, openByHand, BY_HAND, figureCards, fighterRef, partyCards, saveRow, setFatigue, acceptEveryInitiative, COMBAT, FIGHTER_CARD, doOnTheWorkbench,
} = require('./expedition');

const MORE = '#expedition-days-more';
const UNDO = '#expedition-undo';
const NEXT_TURN = '#expedition-next-turn';
const END_COMBAT = '#expedition-end-combat';
const TERRAIN = '#expedition-days-terrain';
const DAYS_ADDRESS = '**/days/';

test.describe('The adventure dashboard: a press an answer comes in the middle of', () => {
    let expeditionName = null;

    test.afterEach(() => {
        if (expeditionName) deleteExpeditionsNamed(expeditionName);
        expeditionName = null;
    });

    async function start(page) {
        await loginAs(page, TEST_ADMIN);
        expeditionName = uniqueName('E2E Press Held');
        return startExpedition(page, expeditionName);
    }

    /** An expedition with one member, whose name is given back. */
    async function startWithMember(page) {
        const member = uniqueName('Held Press');
        const dashboard = await start(page);
        await page.goto('/tarmar/');
        await createNamedCharacter(page, member);
        await page.goto(dashboard);
        await addMember(page, member);
        return member;
    }

    /** Everybody dodges, which is their action for the turn: Next turn is there
     *  once nobody is left to act. */
    async function everybodyActs(page) {
        const dashboard = new URL(page.url()).pathname;
        for (const card of await page.locator(`${COMBAT} ${FIGHTER_CARD}`).all()) {
            await doOnTheWorkbench(page, dashboard, await fighterRef(card), 'dodge');
        }
        await expect(page.locator(NEXT_TURN)).toBeVisible();
    }

    /** Whether an answer is to a post at one of EXPEDITION_POSTS. */
    const answers = (post) => (response) => {
        const { pathname } = new URL(response.url());
        return response.request().method() === 'POST'
            && (post instanceof RegExp ? post.test(pathname) : pathname.endsWith(post));
    };

    /**
     * Put the mouse down on a control, do something that brings an answer to
     * the page meanwhile, and let it up.
     * @param {string} control
     * @param {string|RegExp} post - what is answered, one of EXPEDITION_POSTS
     * @param {() => Promise<unknown>} [meanwhile]
     */
    async function pressAcross(page, control, post, meanwhile = async () => {}) {
        const button = page.locator(control);
        await button.scrollIntoViewIfNeeded();
        const box = await button.boundingBox();
        await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
        const answered = page.waitForResponse(answers(post));
        await page.mouse.down();
        await meanwhile();
        await (await answered).finished();
        // The page has had the whole answer, and two frames to draw it in.
        await page.evaluate(() => new Promise((resolve) => {
            requestAnimationFrame(() => requestAnimationFrame(resolve));
        }));
        await page.mouse.up();
    }

    /** Hold the next post to an address until the function given back is called. */
    async function holdNext(page, address) {
        let letGo;
        const held = new Promise((resolve) => { letGo = resolve; });
        let holding = true;
        await page.route(address, async (route) => {
            if (holding) {
                holding = false;
                await held;
            }
            await route.fallback();
        });
        return async () => letGo();
    }

    /**
     * Press a control, and again, at a person's pace, across the answer to
     * the first press.
     * @param {() => Promise<unknown>} [meanwhile] - done between the two
     * @returns {Promise<object[]>} the body of each post to that address
     */
    async function pressAgainAcross(page, control, post, meanwhile = async () => {}) {
        await untilNothingPending(page);
        const posts = [];
        const posted = (request) => {
            const { pathname } = new URL(request.url());
            if (request.method() === 'POST' && (post instanceof RegExp ? post.test(pathname) : pathname.endsWith(post))) posts.push(request.postDataJSON());
        };
        page.on('request', posted);
        const letGo = await holdNext(page, post instanceof RegExp ? post : `**${post}`);
        await page.click(control);
        await meanwhile();
        await untilTheNextPressCounts(page);
        await pressAcross(page, control, post, letGo);
        await untilNothingPending(page);
        // A post begun by the press is marked by now, and answered below.
        await page.evaluate(() => new Promise((resolve) => { requestAnimationFrame(() => requestAnimationFrame(resolve)); }));
        await untilNothingPending(page);
        page.off('request', posted);
        return posts;
    }

    /** Step to another terrain in the shut list, which holds it unsent. */
    async function stepToTheDesert(page) {
        await page.locator(TERRAIN).focus();
        await page.keyboard.press('d');
        await expect(page.locator(TERRAIN)).toHaveValue('desert');
        await expect(page.locator('#expedition-days-terrain-held')).not.toBeEmpty();
    }

    test('+1 day pressed with a stepped terrain still held passes one day, in the new terrain', async ({ page }) => {
        const dashboard = await start(page);
        await pinDice(page, DAYS_ADDRESS, daysThatMeetNothing({ terrain: 'desert' }).seed);
        await stepToTheDesert(page);
        const days = page.waitForResponse((response) => (
            response.url().endsWith(EXPEDITION_POSTS.days) && 'step' in response.request().postDataJSON()
        ));

        await pressAcross(page, MORE, EXPEDITION_POSTS.days);

        expect((await days).request().postDataJSON()).toMatchObject({ seen_terrain: 'desert', seen_days: '0' });
        await expect(daysCount(page)).toHaveText('1');
        await expect(page.locator(TERRAIN)).toHaveValue('desert');
        await expect(page.locator('[data-expedition-error]:visible')).toHaveCount(0);
        expect(onTheRecord(dashboard).kinds).toEqual(['started', 'terrain_set', 'days']);
    });

    test('Undo pressed with a stepped terrain still held takes nothing back, and offers the terrain', async ({ page }) => {
        await start(page);
        await pinDice(page, DAYS_ADDRESS, daysThatMeetNothing().seed);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.click(MORE));
        const offered = await page.locator('#expedition-undo-would').textContent();
        await stepToTheDesert(page);

        await pressAcross(page, UNDO, EXPEDITION_POSTS.days);

        await expect(page.locator('#expedition-undo-would')).not.toHaveText(offered);
        await expect(page.locator('[data-expedition-error]:visible')).toHaveCount(0);
        await expect(daysCount(page)).toHaveText('1');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(UNDO));
        await expect(page.locator(TERRAIN)).not.toHaveValue('desert');
        await expect(daysCount(page)).toHaveText('1');
    });

    test('Next turn pressed as another change draws the combat panel begins the turn, and End combat asks', async ({ page }) => {
        test.setTimeout(90000);
        const member = await startWithMember(page);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        await acceptEveryInitiative(page);
        await everybodyActs(page);

        const row = memberRow(page, member);
        const { maximum } = await fatigueOf(row);
        await row.locator('details.expedition-control').first().locator('summary').click();

        /** Send the member's Fatigue, unanswered until the function given back is called. */
        async function sendFatigue(fatigue) {
            const letGo = await holdNext(page, `**${EXPEDITION_POSTS.pools}`);
            await row.locator('input[name="fatigue"]').fill(String(fatigue));
            await row.locator('form[action$="/pools/"] button[type="submit"]').click();
            return letGo;
        }

        const turned = page.waitForResponse(answers(EXPEDITION_POSTS.nextTurn));
        await pressAcross(page, NEXT_TURN, EXPEDITION_POSTS.pools, await sendFatigue(maximum - 3));
        expect((await turned).status()).toBe(200);
        await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '1');
        expect(await fatigueOf(row)).toEqual({ current: maximum - 3, maximum });

        // One that asks first asks beside the panel as it is drawn anew.
        await pressAcross(page, END_COMBAT, EXPEDITION_POSTS.pools, await sendFatigue(maximum - 5));
        await expect(page.locator(CONFIRM_YES)).toBeFocused();
        expect(await fatigueOf(row)).toEqual({ current: maximum - 5, maximum });
        await untilPainted(page, EXPEDITION_POSTS.endCombat, () => page.click(CONFIRM_YES));
        await expect(page.locator(END_COMBAT)).toHaveCount(0);
    });

    test('an Add pressed as another answer draws its panel is sent once, pending until answered, its box then empty', async ({ page }) => {
        const dashboard = await start(page);
        await openByHand(page, BY_HAND.beastAtRandom, BY_HAND.beastByName);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        const name = page.locator('#expedition-beast-name');
        const add = '#expedition-beast-add';
        const drawRandom = await holdNext(page, `**${EXPEDITION_POSTS.beastsAddRandom}`);
        const answerAdd = await holdNext(page, `**${EXPEDITION_POSTS.beastsAdd}`);
        let adds = 0;
        page.on('request', (request) => {
            if (request.method() === 'POST' && request.url().endsWith(EXPEDITION_POSTS.beastsAdd)) adds += 1;
        });
        await page.click('#expedition-random-add');
        await name.fill(beast);

        await pressAcross(page, add, EXPEDITION_POSTS.beastsAddRandom, drawRandom);
        await expect(figureCards(page)).not.toHaveCount(0);
        const stood = await figureCards(page).count();
        await expect(page.locator(`form[data-expedition-pending] ${add}`)).toHaveCount(1);
        await untilTheNextPressCounts(page);
        await page.click(add);
        await answerAdd();
        await untilNothingPending(page);

        expect(adds).toBe(1);
        await expect(name).toHaveValue('');
        await expect(figureCards(page)).toHaveCount(stood + 1);
        expect(onTheRecord(dashboard).kinds.length).toBe(3);
    });

    /** The first two names a box's list offers. */
    const twoNames = (page, list) => page.locator(`${list} option`)
        .evaluateAll((options) => options.slice(0, 2).map((option) => option.value));

    test('an Add pressed again across its own answer adds once, what was chosen', async ({ page }) => {
        test.setTimeout(90000);
        await start(page);
        await openByHand(page, BY_HAND.beastAtRandom, BY_HAND.beastByName, BY_HAND.people);
        const count = (form) => page.locator(`${form} input[name="count"]`);

        const kind = page.locator(`${BY_HAND.beastAtRandom} select[name="category"]`);
        const chosen = await kind.locator('option').nth(1).getAttribute('value');
        await kind.selectOption(chosen);
        await count(BY_HAND.beastAtRandom).fill('3');
        const random = await pressAgainAcross(page, '#expedition-random-add', EXPEDITION_POSTS.beastsAddRandom);
        expect(random).toEqual([expect.objectContaining({ category: chosen, count: '3' })]);
        await expect(figureCards(page)).toHaveCount(3);

        // What is typed after the press was not sent, and stays.
        const [beast, another] = await twoNames(page, '#expedition-beast-names');
        const name = page.locator('#expedition-beast-name');
        await name.fill(beast);
        await count(BY_HAND.beastByName).fill('2');
        const byName = await pressAgainAcross(page, '#expedition-beast-add', EXPEDITION_POSTS.beastsAdd, () => name.fill(another));
        expect(byName).toEqual([expect.objectContaining({ beast, count: '2' })]);
        await expect(figureCards(page)).toHaveCount(5);
        await expect(name).toHaveValue(another);

        const [person] = await twoNames(page, '#expedition-person-callings');
        await page.locator('#expedition-person-calling').fill(person);
        await count(BY_HAND.people).fill('2');
        await expect(page.locator('#expedition-person-add')).toBeEnabled();
        const people = await pressAgainAcross(page, '#expedition-person-add', EXPEDITION_POSTS.peopleAdd);
        expect(people).toEqual([expect.objectContaining({ person, count: '2' })]);
        await expect(figureCards(page)).toHaveCount(7);
        await expect(page.locator('#expedition-person-calling')).toHaveValue('');
    });

    test('Generate encounter pressed again across its own answer rolls once, in the terrain chosen', async ({ page }) => {
        const dashboard = await start(page);
        const terrain = page.locator('#expedition-terrain');
        const shown = await terrain.inputValue();
        const other = (await terrain.locator('option').evaluateAll((options) => options.map((option) => option.value)))
            .find((value) => value !== shown);
        await terrain.selectOption(other);
        const rolls = await pressAgainAcross(page, '#expedition-encounter-roll', EXPEDITION_POSTS.encounterRoll);
        expect(rolls).toEqual([expect.objectContaining({ terrain: other })]);
        // The list is drawn on the expedition's own terrain after each roll.
        await expect(terrain).toHaveValue(shown);
        expect(onTheRecord(dashboard).kinds).toHaveLength(2);
    });

    test('Set initiative pressed again across its own answer sets the fighter chosen, and no other', async ({ page }) => {
        test.setTimeout(90000);
        await startWithMember(page);
        const [beast] = await twoNames(page, '#expedition-beast-names');
        await addBeastNamed(page, beast, 1);
        await nextTurnAndItsInitiative(page);
        await openByHand(page, BY_HAND.initiative);
        const order = async () => Object.fromEntries(await page.locator('[data-initiative-ref]')
            .evaluateAll((lines) => lines.map((line) => [line.dataset.initiativeRef, line.dataset.initiativeTotal])));
        const fighter = page.locator('#expedition-initiative-fighter');
        const total = page.locator('#expedition-initiative-total');
        const before = await order();
        // Not the one the list is drawn on.
        const last = await fighter.locator('option').last().getAttribute('value');
        expect(await fighter.inputValue()).not.toBe(last);
        await fighter.selectOption(last);
        const [set, typed] = [Number(before[last]) - 1, Number(before[last]) - 2].map(String);
        await total.fill(set);

        const sets = await pressAgainAcross(page, '#expedition-set-initiative', EXPEDITION_POSTS.setInitiative, () => total.fill(typed));

        expect(sets).toEqual([expect.objectContaining({ fighter: last, total: set })]);
        expect(await order()).toEqual({ ...before, [last]: set });
        // The total typed since, still for the fighter it was typed for.
        await expect(fighter).toHaveValue(last);
        await expect(total).toHaveValue(typed);
    });

    test('+1 day and Roll pressed again across their own answers count twice, and Next turn once', async ({ page }) => {
        test.setTimeout(90000);
        const member = await startWithMember(page);
        await pinDice(page, DAYS_ADDRESS, daysThatMeetNothing().seed);

        expect(await pressAgainAcross(page, MORE, EXPEDITION_POSTS.days)).toHaveLength(2);
        await expect(daysCount(page)).toHaveText('2');

        await everybodyActs(page);
        expect(await pressAgainAcross(page, NEXT_TURN, EXPEDITION_POSTS.nextTurn)).toHaveLength(1);
        await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '1');

        const { maximum } = await fatigueOf(memberRow(page, member));
        await setFatigue(page, member, -maximum);
        const roll = `${saveRow(await fighterRef(partyCards(page).first()))}-again`;
        expect(await pressAgainAcross(page, roll, EXPEDITION_POSTS.reroll)).toHaveLength(2);
        await expect(page.locator('[data-expedition-error]:visible')).toHaveCount(0);
    });
});
