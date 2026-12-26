/**
 * A battle played by hand, as the specs drive it: the battle's id, its
 * roster's cards, whose move the turn is waiting on, and the turn menu's
 * options.
 *
 * When a turn reaches a figure a person decides for, the Advance button
 * reads the configured "waiting on" line ([control] waiting_on_move) until
 * that figure's choice is confirmed.
 * A spec that plays several figures in one turn reads the name from there,
 * and must not read it again before the button has moved on from the figure
 * that has just chosen. A label the server drew, after a reload or a
 * redirect, keeps its template's surrounding whitespace, which a pattern is
 * matched against as it stands.
 */

const { expect } = require('@playwright/test');
const {
    createBattleViaSetup, escaped, advanceTurn, confirmTurn, TEST_ADMIN, SETUP_ARCHETYPES,
} = require('./fixtures');
const { readDjangoJson } = require('./django');
const { uniqueName } = require('./unique-name');
const { battleWord, rulingWords } = require('./rulings');
const { sentencePattern } = require('./turn-menu');

/** The waiting line's placeholder for the awaited figure's name. */
const AWAITED_NAME = '{name}';

/**
 * The Advance button's label while the turn waits on ``name``.
 * @param {string} name
 * @returns {string}
 */
function waitingOn(name) {
    return battleWord('control', 'waiting_on_move', { name });
}

/**
 * The Advance button's label while the turn waits on anyone, with the
 * figure's name captured; surrounding whitespace allowed (see above).
 * @returns {RegExp}
 */
function waitingOnAnyone() {
    const [before, after] = rulingWords().control.waiting_on_move.split(AWAITED_NAME);
    return new RegExp(`^\\s*${escaped(before)}(.+)${escaped(after)}\\s*$`);
}

/**
 * The id of the battle a /battles/<id>/ path names.
 *
 * @param {string} path - a URL's path, as a link to the battle carries it
 * @returns {number}
 */
function battleIdFromPath(path) {
    return Number(path.match(/battles\/(\d+)\//)[1]);
}

/**
 * The id of the battle the page is on, read from its address.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {number}
 */
function battleIdFromUrl(page) {
    return battleIdFromPath(new URL(page.url()).pathname);
}

/**
 * The roster's card for the figure whose card holds ``name``.
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} name
 * @returns {import('@playwright/test').Locator}
 */
function rosterCard(page, name) {
    return page.locator('#battle-roster .combatant-card', { hasText: name });
}

/**
 * The awaited figure's name, once the turn waits on someone other than
 * ``previous``.
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} previous - the figure that has just chosen, or ''
 * @returns {Promise<string>}
 */
async function awaited(page, previous) {
    const button = page.locator('#advance-turn');
    if (previous) {
        await expect(button).not.toHaveText(waitingOn(previous));
    }
    await expect(button).toHaveText(waitingOnAnyone());
    return (await button.textContent()).match(waitingOnAnyone())[1].trim();
}

/**
 * The Advance button waits on ``name``, whom this page's viewer plays: there
 * is no turn to advance, and pressing it leads to the figure's menu (#359).
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} name
 */
async function expectWaitingOnViewer(page, name) {
    const button = page.locator('#advance-turn');
    await expect(button).toHaveText(waitingOn(name));
    await expect(button).toBeEnabled();
    await expect(button).toHaveAttribute('title', battleWord('turn_panel', 'to_menu', { name }));
}

/**
 * Whether there is a turn for the Advance button to run. Its words say so,
 * not whether it can be pressed: a battle that is over leaves it the way to
 * the result (#366).
 *
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<boolean>}
 */
async function canAdvance(page) {
    const label = await page.locator('#advance-turn').textContent();
    return label.trim() === battleWord('control', 'advance_turn');
}

/**
 * The battle is over: there is no turn to advance, and the Advance button
 * says so and leads to the result (#366).
 *
 * @param {import('@playwright/test').Page} page
 */
async function expectOver(page) {
    const button = page.locator('#advance-turn');
    await expect(button).toHaveText(battleWord('control', 'battle_over'));
    await expect(button).toBeEnabled();
    await expect(button).toHaveAttribute('title', battleWord('turn_panel', 'to_result'));
}

/**
 * Start a two-duelist battle played by hand and stop at the first figure.
 *
 * @param {import('@playwright/test').Page} page - a Game Master's page
 * @param {string} label - names the battle
 * @returns {Promise<string>} the awaited figure's name
 */
async function firstManualTurn(page, label) {
    await createBattleViaSetup(page, {
        name: uniqueName(`E2E ${label}`),
        fighters: ['unarmoured duelist', 'unarmoured duelist'],
        seed: 42,
        controlMode: 'manual',
    });
    await advanceTurn(page);
    return awaited(page, '');
}

/**
 * The turn menu's options with this exact name, on the menu shown now: one,
 * or one for each enemy it may be aimed at, whose name follows it (#415).
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} name - the engine's printed option name
 * @returns {import('@playwright/test').Locator}
 */
function optionRow(page, name) {
    const aimed = sentencePattern(rulingWords().turn_panel.option_aimed, {
        option: escaped(name), aimed: '.+',
    });
    const headed = new RegExp(`^(${escaped(name)}|${aimed})$`);
    return page.locator('#turn-panel .turn-option').filter({
        has: page.locator('.turn-option-name', { hasText: headed }),
    });
}

/**
 * Confirm the chosen move, and let be the enemy if the turn then asks whether
 * to push it, until the counter shows `turn` (tarmar-studio #423).
 *
 * A fight whose seed nobody fixed (a `/fight`, a quick start) is down to its
 * dice: a turn stops to ask about a push when the player's figure hurt an
 * enemy and took no blow (#385). It asks once per figure played by hand, and
 * these fights have one, so a second question fails here rather than being
 * answered from a menu that may not have been redrawn yet.
 */
async function confirmThroughAPush(page, turn) {
    const panel = page.locator('#turn-panel');
    const over = page.locator('#battle-turn').filter({ hasText: new RegExp(`^${turn}$`) });
    const letBe = optionRow(page, rulingWords().push.let_be_name);
    await confirmTurn(panel.locator('.turn-confirm'));
    await expect(over.or(letBe)).not.toHaveCount(0);
    if (await over.count()) { return; }
    await letBe.click();
    await confirmTurn(panel.locator('.turn-confirm'));
    await expect(over).toHaveCount(1);
}

/**
 * Take the option with this exact name for the awaited figure.
 *
 * Once confirmed, the panel shows the next figure's menu, so nothing about
 * this option can be read after this returns (issue #140).
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} name - the engine's printed option name
 */
async function chooseOption(page, name) {
    const option = optionRow(page, name);
    await expect(option).toHaveCount(1);
    await option.click();
    await expect(option).toHaveAttribute('aria-pressed', 'true');
    await confirmTurn(page.locator('#turn-panel .turn-confirm'));
}

/**
 * Let the awaited figure hold its ground: DODGE while disengaged (it moves
 * only toward a missile threat, and there is none), DEFEND while engaged.
 *
 * @param {import('@playwright/test').Page} page
 */
async function holdGround(page) {
    const names = page.locator('#turn-panel .turn-option-name');
    await expect(names.first()).toBeVisible();
    const offered = (await names.allTextContents()).map((name) => name.trim());
    await chooseOption(page, offered.includes('DODGE') ? 'DODGE' : 'DEFEND');
}

/**
 * Let the second duelist hold its ground, so the turn commits.
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} mover - the first figure, no longer awaited
 */
async function secondFigureHolds(page, mover) {
    await awaited(page, mover);
    await holdGround(page);
}

/**
 * What ``entries`` (a section's ``.battle-event`` elements, or anything read
 * off them one for one) come to in the order they were played. The log prints
 * them newest first (#364): the phases last to first, each under its heading,
 * and a phase's lines last to first.
 *
 * @template Entry
 * @param {import('@playwright/test').Locator} section - a turn of the log
 * @param {Entry[]} entries - one per ``.battle-event`` of it, as printed
 * @returns {Promise<Entry[]>}
 */
async function asPlayed(section, entries) {
    const order = await section.locator('.battle-event').evaluateAll((elements) => {
        const phases = new Map();
        elements.forEach((element, index) => {
            const phase = element.closest('.turn-phase');
            phases.set(phase, phases.get(phase) || { banner: [], lines: [] });
            phases.get(phase)[element.matches('h4') ? 'banner' : 'lines'].push(index);
        });
        return [...phases.values()].reverse()
            .flatMap(({ banner, lines }) => [...banner, ...lines.reverse()]);
    });
    expect(order).toHaveLength(entries.length);
    return order.map((index) => entries[index]);
}

/**
 * The newest saved line of the log about the running of the battle (who
 * plays a figure, a pause, a resume): the first, since the log reads newest
 * first (#364). The turn so far, above the saved turns, is not searched.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {import('@playwright/test').Locator}
 */
function newestRuling(page) {
    return page.locator('.turn-group .event-status').first();
}

/**
 * Once the page has been laid out again after a change, and has heard of any
 * scroll that came with it: what a change leads to may take a frame more.
 * @param {import('@playwright/test').Page} page
 */
const settled = (page) => page.evaluate(() => new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
}));

/**
 * Where each element ``locator`` matches is drawn, once the page has settled:
 * whether it lies wholly within the window's height, and whether its middle,
 * where a press lands, is its own with nothing over it. One settle and one
 * read of the page for them all, however many there are (#462). What is
 * hidden has no box and is neither.
 * @param {import('@playwright/test').Locator} locator
 * @returns {Promise<Array<{inWindow: boolean, middleClear: boolean}>>} in page order
 */
async function screenPlaces(locator) {
    await settled(locator.page());
    return locator.evaluateAll((nodes) => nodes.map((node) => {
        const { top, bottom, left, right } = node.getBoundingClientRect();
        const there = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
        return {
            inWindow: bottom > top && top >= 0 && bottom <= window.innerHeight,
            middleClear: Boolean(there) && (node.contains(there) || there.contains(node)),
        };
    }));
}

/**
 * Whether each element ``locator`` matches is wholly drawn in the window
 * with nothing over its middle (screenPlaces).
 * @param {import('@playwright/test').Locator} locator
 * @returns {Promise<boolean[]>} one verdict per element, in page order
 */
async function eachWhollyOnScreen(locator) {
    return (await screenPlaces(locator)).map((place) => place.inWindow && place.middleClear);
}

/**
 * The one place of ``locator``, one element, once it is on the page; or none
 * when it is gone again by the time it is read.
 * @param {import('@playwright/test').Locator} locator
 */
async function placeOfOne(locator) {
    await locator.waitFor({ state: 'attached' });
    const [place = { inWindow: false, middleClear: false }] = await screenPlaces(locator);
    return place;
}

/**
 * Whether the whole of ``locator``, one element, is drawn in the window, once
 * the page has settled, with nothing over its middle. It waits for the
 * element to be on the page; what is hidden, or is gone again by the time it
 * is read, has no box and is not.
 * @param {import('@playwright/test').Locator} locator
 * @returns {Promise<boolean>}
 */
async function whollyOnScreen(locator) {
    const { inWindow, middleClear } = await placeOfOne(locator);
    return inWindow && middleClear;
}

/**
 * Whether a press on the middle of ``locator``, one element, lands on it,
 * once the page has settled: its middle is in the window with nothing over
 * it, however much of the rest is off the screen or covered.
 * @param {import('@playwright/test').Locator} locator
 * @returns {Promise<boolean>}
 */
async function middleIsPressable(locator) {
    return (await placeOfOne(locator)).middleClear;
}

/**
 * A fight the AI plays throughout, with ``turns`` turns behind it and more to
 * come: the first seed that lasts that long under the loaded canon. It stands
 * in the Battle tab of a new Game Master session, owned by the worker's Game
 * Master account.
 * @param {number} turns
 * @param {string} name the battle's name
 * @returns {{battle: number, session: number}}
 */
function seedLongFight(turns, name) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle.models import Battle
from battle.services import advance_turn, create_battle
from gm.models import GMSession
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
over = (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE)
for seed in range(1, 60):
    battle = create_battle(owner, name=${JSON.stringify(name)}, count=2, seed=seed)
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
 * A battle of the worker's Game Master awaiting their move, so their page
 * polls the state, with one figure the turn is not waiting on down on the
 * record. It is mustered and begun through the setup page's own services
 * (three fighters, each played by whoever runs the battle, as the page's
 * "Played by" menus would leave them), and its first turn is advanced as the
 * page's Advance button does. The figure goes down on the saved state and,
 * through the one way the stored board is rewritten, on the board stored at
 * the pause too (#330), which the page draws.
 * @param {string} name the battle's name
 * @returns {{battleId: number, downedId: number, otherName: string}} the
 *     battle, the downed figure, and the name of another figure on it
 */
function seedDownedFight(name) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from django.db import transaction
from battle import control, profiles
from battle.models import Battle, BattleDraft
from battle.services import (
    FIGHTER_ENTRY, _rewrite_paused_board, add_draft_entry, advance_turn, dump_state, start_draft,
)
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
draft = BattleDraft.objects.create(created_by=owner, name=${JSON.stringify(name)}, seed=7)
for archetype in ${JSON.stringify(SETUP_ARCHETYPES.slice(0, 3))}:
    add_draft_entry(draft, owner, kind=FIGHTER_ENTRY, archetype=archetype, plays=control.PLAYS_RUNNER)
started, _events = advance_turn(start_draft(draft).pk)
with transaction.atomic():
    battle = Battle.objects.select_for_update().get(pk=started.pk)
    assert battle.status == Battle.STATUS_AWAITING, battle.status
    awaited = battle.pending_input_json["combatant_id"]
    profile = profiles.for_battle(battle)
    state = profile.load(battle.state_json)
    downed_id = next(each.combatant_id for each in state.combatants if each.combatant_id != awaited)
    other = next(each.name for each in state.combatants if each.combatant_id != downed_id)
    def down(board):
        next(each for each in board.combatants if each.combatant_id == downed_id).conscious = False
    down(state)
    battle.state_json = dump_state(state)
    _rewrite_paused_board(battle, profile, down)
    battle.save()
print("DOWNED " + json.dumps({"battleId": battle.pk, "downedId": downed_id, "otherName": other}))
`, 'DOWNED');
}

/**
 * Rename figure ``combatantId`` from another of this account's tabs, and hand
 * it back to the person (``manual``), as a reader elsewhere would: posts sent
 * from ``page``'s session but not through its roster, so an edit open there
 * stays open. Then wait for the page's next poll asked after the rename,
 * which carries it, to be answered; the redraw is the page's own work after
 * that, and an expectation on it times the page alone, as untilAnswered's do.
 *
 * Issue #462: a Django shell did the rename, and its boot spent most of the
 * test's time budget under load, and the wait for the redraw was a guess at
 * the poll's interval, which the same load stretched past it.
 * @param {import('@playwright/test').Page} page - a DM's battle page that
 *     polls (the turn awaits them)
 * @param {number} battleId
 * @param {number|string} combatantId
 * @param {string} name
 */
async function renameElsewhereAndAwaitPoll(page, battleId, combatantId, name) {
    const statePath = new URL(
        await page.locator('[data-state-url]').first().getAttribute('data-state-url'),
        page.url(),
    ).pathname;
    const statuses = await page.evaluate(async ({ battle, combatant, newName }) => {
        // The CSRF cookie is HttpOnly; base.html's meta tag carries it.
        const token = document.querySelector('meta[name="csrf-token"]').content;
        const post = async (url, body) => (await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
            body: JSON.stringify(body),
        })).status;
        return [
            await post(`/tarmar/battles/${battle}/rename/`, {
                combatant_id: combatant, name: newName,
            }),
            await post(`/tarmar/battles/${battle}/combatants/${combatant}/control/`, {
                control_mode: 'manual',
            }),
        ];
    }, { battle: battleId, combatant: Number(combatantId), newName: name });
    expect(statuses).toEqual([200, 200]);
    // Only a poll asked from here on can carry the rename.
    const poll = await page.waitForRequest((request) => request.method() === 'GET'
        && new URL(request.url()).pathname === statePath);
    await poll.response();
}

module.exports = {
    renameElsewhereAndAwaitPoll,
    seedDownedFight,
    seedLongFight,
    confirmThroughAPush,
    settled,
    eachWhollyOnScreen,
    whollyOnScreen,
    middleIsPressable,
    asPlayed,
    newestRuling,
    battleIdFromPath,
    battleIdFromUrl,
    rosterCard,
    awaited,
    waitingOn,
    waitingOnAnyone,
    expectWaitingOnViewer,
    canAdvance,
    expectOver,
    firstManualTurn,
    optionRow,
    chooseOption,
    holdGround,
    secondFigureHolds,
};
