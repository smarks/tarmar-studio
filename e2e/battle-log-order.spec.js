/**
 * The battle log reads newest first and keeps its reader's place (#364).
 *
 * Spencer asked for the latest turn at the top, so that Advance and what it
 * brought are read without scrolling to the log's foot. The order is the
 * server's on load and battle.js's as turns arrive, and the two must agree; a
 * turn that arrives goes in above whoever is reading further down, and must
 * not push the line they are on. Both are checked where the log is shown: the
 * battle page on a wide screen, where the log scrolls in its own box; the same
 * page on a phone, where it scrolls with the page; and the Game Master page's
 * Battle tab, a short box in a scrolling panel.
 *
 * A turn arrives by the two ways it can: in answer to the Advance button, for
 * whoever runs the battle, and by the page's poll, for anyone watching it.
 */

const {
    test, expect, advanceTurn, loginAs, untilAnswered, POSTS, TEST_ADMIN, TEST_USER,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { asPlayed } = require('./battle-turn');

/** One turn more than the log opens on, and one to spare. */
const PAST_THE_WINDOW = 12;
/** How far a kept line may land from where it was, for part pixels. */
const A_PIXEL = 1;
/** A scroll too small to take the log's first heading off the screen. */
const A_NUDGE = 4;

/**
 * A fight the AI plays throughout, with ``turns`` turns behind it and more to
 * come: the first seed that lasts that long under the loaded canon. It stands
 * in the Battle tab of a new Game Master session.
 * @param {number} turns
 * @returns {{battle: number, session: number}}
 */
function seedLongFight(turns) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle.models import Battle
from battle.services import advance_turn, create_battle
from gm.models import GMSession
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
over = (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE)
for seed in range(1, 60):
    battle = create_battle(owner, name=${JSON.stringify(uniqueName('E2E Log order'))}, count=2, seed=seed)
    # Two turns further than asked, on a copy of the fight, so that the page
    # under test can be brought two more.
    trial = create_battle(owner, name="trial", count=2, seed=seed)
    for _turn in range(${turns} + 2):
        trial, _events = advance_turn(trial.pk)
        if trial.status in over:
            break
    lasts = trial.status not in over
    trial.delete()
    if lasts:
        break
    battle.delete()
assert lasts, "no seed's fight lasts long enough"
for _turn in range(${turns}):
    battle, _events = advance_turn(battle.pk)
session = GMSession.objects.create(user=owner, name="Log order", battle=battle)
print("seeded " + json.dumps({"battle": battle.pk, "session": session.pk}))
`, 'seeded');
}

/**
 * Press Advance, as a key or the button where it stands would: Playwright's
 * own click first scrolls to the button, and would lose the reader's place.
 */
async function pressAdvance(page) {
    const turn = Number(await page.locator('#battle-turn').textContent()) + 1;
    await untilAnswered(page, POSTS.advance, () => (
        page.locator('#advance-turn').evaluate((button) => button.click())
    ));
    await expect(page.locator('#battle-turn')).toHaveText(String(turn));
    return turn;
}

/** Play a battle's next turn on the server, and wait for the page's poll. */
async function watchATurn(page, battleId) {
    const turn = readDjangoJson(`
from battle.services import advance_turn
battle, _events = advance_turn(${battleId})
print("turn", battle.turn_number)
`, 'turn');
    await expect(page.locator('#battle-turn')).toHaveText(String(turn), { timeout: 15000 });
    return turn;
}

/**
 * The log's turns read latest first, and every turn's lines count down to 1
 * and, put back in the order their numbers give, run as they were logged.
 * @param {import('@playwright/test').Page} page
 * @param {number} latest the turn the log should open on
 */
async function expectNewestFirst(page, latest) {
    const groups = page.locator('#battle-log .turn-group');
    const turns = await groups.evaluateAll(
        (sections) => sections.map((section) => Number(section.dataset.turn))
    );
    expect(turns[0]).toBe(latest);
    expect(turns).toEqual([...turns].sort((one, other) => other - one));
    for (const turn of turns) {
        const group = page.locator(`#battle-log .turn-group[data-turn="${turn}"]`);
        const numbers = await group.locator('li.battle-event')
            .evaluateAll((items) => items.map((item) => item.value));
        expect(numbers, `turn ${turn}'s numbers`)
            .toEqual(numbers.map((_number, index) => numbers.length - index));
        const ids = await group.locator('.battle-event').evaluateAll(
            (lines) => lines.map((line) => Number(line.id.slice('event-'.length)))
        );
        const logged = await asPlayed(group, ids);
        expect(logged, `turn ${turn} as played`)
            .toEqual([...ids].sort((one, other) => one - other));
        // A heading comes before the lines it heads.
        await expect(group.locator('.turn-events + .event-phase')).toHaveCount(0);
    }
}

/**
 * Scroll until a line of the turn ``turn`` stands in the middle of the log's
 * part of the screen, and say which line and where it is.
 * @param {import('@playwright/test').Page} page
 * @param {number} turn
 * @returns {Promise<{id: string, top: number}>}
 */
async function readALineOf(page, turn) {
    const id = await page.locator(`.turn-group[data-turn="${turn}"] li.battle-event`)
        .first().getAttribute('id');
    await page.locator(`#${id}`).evaluate((line) => line.scrollIntoView({ block: 'center' }));
    return { id, top: await topOf(page, id) };
}

/** Where a line stands on the screen. */
async function topOf(page, id) {
    return page.locator(`#${id}`).evaluate((line) => line.getBoundingClientRect().top);
}

/** The line is where it was, once the page has settled a frame or two. */
async function expectKept(page, { id, top }) {
    await page.evaluate(() => new Promise((settled) => {
        requestAnimationFrame(() => requestAnimationFrame(settled));
    }));
    expect(Math.abs((await topOf(page, id)) - top)).toBeLessThanOrEqual(A_PIXEL);
}

/**
 * The log as one reader after another has it: newest first on load and as
 * turns arrive, a reader at the top shown the turn that arrives, one further
 * down left on their line, and the offer of earlier turns beneath it all.
 * @param {import('@playwright/test').Page} page the page the log is on
 * @param {() => Promise<number>} aTurnArrives plays a turn and says which,
 *     once the page shows it
 */
async function expectTheLogServes(page, aTurnArrives) {
    const log = page.locator('#battle-log');
    await expect(log.locator('.turn-group')).toHaveCount(10);
    await expectNewestFirst(page, PAST_THE_WINDOW);
    await expect(page.locator('#battle-log + .battle-log-window a')).toBeVisible();

    // At the log's top, or a nudge down from it with the newest heading still
    // on screen: the turn that arrives is there. A browser anchors a
    // scrolled box by itself, so the nudge also proves it does not here.
    await log.evaluate((box, nudge) => {
        box.scrollIntoView({ block: 'start' });
        box.scrollTop = nudge;
        scrollerOf(box).scrollTop += nudge;
    }, A_NUDGE);
    const { top } = await log.evaluate((box) => box.getBoundingClientRect());
    const next = await aTurnArrives();
    await expectNewestFirst(page, next);
    expect(await log.evaluate((box) => box.scrollTop)).toBeLessThanOrEqual(A_NUDGE);
    const heading = log.locator(`.turn-group[data-turn="${next}"] h3`);
    await expect(heading).toBeInViewport();
    expect(Math.abs((await log.evaluate((box) => box.getBoundingClientRect().top)) - top))
        .toBeLessThanOrEqual(A_PIXEL);

    // Further down: the line being read stays put, the turn going in above.
    const reading = await readALineOf(page, next - 4);
    const after = await aTurnArrives();
    await expect(log.locator('.turn-group').first()).toHaveAttribute('data-turn', String(after));
    await expectKept(page, reading);
    await expectNewestFirst(page, after);
}

test.describe('The battle log, newest first', () => {
    const READERS = [
        { who: 'whoever runs the battle', plays: pressAdvance, signIn: TEST_ADMIN },
        { who: 'a watcher', plays: watchATurn, signIn: TEST_USER },
    ];
    const SCREENS = [
        { where: 'on a wide screen', size: { width: 1280, height: 800 } },
        { where: 'on a phone', size: { width: 375, height: 812 } },
    ];
    for (const { where, size } of SCREENS) {
        for (const { who, plays, signIn } of READERS) {
            test(`${where}, for ${who}: in order on load and live, the reader left in place`,
                async ({ page }) => {
                    test.setTimeout(90000);
                    const { battle } = seedLongFight(PAST_THE_WINDOW);
                    await loginAs(page, signIn);
                    await page.setViewportSize(size);
                    await page.goto(`/tarmar/battles/${battle}/`);
                    await expectTheLogServes(page, () => plays(page, battle));

                    // A reload draws the order the live page reached.
                    await page.reload();
                    await expectNewestFirst(page, PAST_THE_WINDOW + 2);
                });
        }
    }

    test('in the Game Master page\'s Battle tab, at its own height', async ({ adminPage }) => {
        test.setTimeout(90000);
        const { battle, session } = seedLongFight(PAST_THE_WINDOW);
        await adminPage.goto(`/tarmar/gm/?session=${session}`);
        await adminPage.click('#gm-panel-tab-battle');
        const log = adminPage.locator('#gm-battle #battle-log');
        await expect(log).toBeVisible();
        // The premise: the tab's log is a box much shorter than its lines.
        const { box, lines } = await log.evaluate(
            (element) => ({ box: element.clientHeight, lines: element.scrollHeight })
        );
        expect(lines).toBeGreaterThan(box * 3);
        await expectTheLogServes(adminPage, () => pressAdvance(adminPage));

        // The offer is the battle page's, where the whole log is.
        await adminPage.locator('#battle-log + .battle-log-window a').click();
        await adminPage.waitForURL(new RegExp(`/tarmar/battles/${battle}/\\?log=all$`));
        await expectNewestFirst(adminPage, PAST_THE_WINDOW + 2);
    });

    test('opens on the turn so far while a player is awaited', async ({ adminPage }) => {
        // Seed 1: of two figures the AI's acts first and moves
        // (battle-turn-so-far.spec.js), so the pause has lines to show.
        const { battle } = readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle import control
from battle.services import advance_turn, create_battle, set_combatant_control_mode
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
battle = create_battle(owner, name=${JSON.stringify(uniqueName('E2E Log pause'))}, count=2, seed=1)
set_combatant_control_mode(battle.pk, battle.combatants.earliest("pk").pk, control.MANUAL)
print("seeded " + json.dumps({"battle": battle.pk}))
`, 'seeded');
        await adminPage.goto(`/tarmar/battles/${battle}/`);
        await advanceTurn(adminPage);
        const soFar = adminPage.locator('#battle-log > #battle-turn-so-far:first-child');
        const expectTheSoFarLeads = async () => {
            await expect(soFar).toHaveCount(1);
            const numbers = await soFar.locator('li.battle-event')
                .evaluateAll((items) => items.map((item) => item.value));
            expect(numbers.length).toBeGreaterThan(1);
            expect(numbers).toEqual(numbers.map((_number, index) => numbers.length - index));
            // What was filed before the first turn is the log's oldest.
            await expect(adminPage.locator('#battle-log > :last-child'))
                .toHaveAttribute('data-turn', '0');
        };
        await expectTheSoFarLeads();
        await adminPage.reload();
        await expectTheSoFarLeads();
    });
});
