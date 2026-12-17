/**
 * A live battle, played in the browser, agrees with the engine (#339).
 *
 * Each case makes a two-figure battle on the setup page the way a player
 * does: one line played by the maker ("You"), the other by the AI, from the
 * lines' "Played by" menus (#338). It begins the battle, advances to the
 * pause for the maker's figure, and checks everything the page shows of
 * that moment against the engine's own record of it, read from the database
 * through the Django shell (./django.js), never from the page or a view:
 *
 * - the arena: one marker per standing figure, each on the centre of the hex
 *   the paused board (pending_input_json's board, #330) puts it on;
 * - the roster: one card per figure, down or not and its pools as the board
 *   has them;
 * - the log: the "Turn N so far" section holds the turn's unsaved events
 *   (pending_input_json's events_so_far), or is absent when there are none;
 *   the paused turn has no saved group, so that section's is the one heading
 *   naming it; and what was filed before the first turn (a classic battle's
 *   re-arming note) sits in the setup's own group above it (#351);
 * - the menu: the options the engine offered, in its order, with their
 *   letters; and the advance button names the awaited figure.
 *
 * It then takes the engine's first offer, as the menu shows it, and checks
 * the same things against the saved state and the saved log once the turn
 * has run.
 *
 * The cases cover both rules profiles, each with the AI's figure acting
 * before the maker's and after it, and one played from a player's own page
 * rather than a Game Master's. The Tarmar case where the AI acts first is
 * production battle 22's shape: the AI's figure closes to the next hex, so
 * the maker's figure is engaged on the paused board and its menu holds only
 * what an engaged figure may do. Two checks guard the two halves of #330:
 *
 * - drawn from the saved state instead of the paused board (the bug as it
 *   happened), that case's arena check fails: its marker is hexes away;
 * - its premise that the engine's menu holds no disengaged option while the
 *   paused board has the figure engaged is the check for the reverse, a
 *   menu built from the saved state while the board shows the paused one:
 *   that menu would offer a move to a figure the board has engaged.
 *
 * Its attack lands, so the turn moves a pool, and the roster's numbers are
 * checked before and after it. Seeds are fixed and each case asserts its own
 * premise from the engine, so a change to the dice that broke the shape
 * fails here naming it rather than passing on a different battle. The
 * engine's choices are the same under the Tarmar canon and the default one,
 * so the spec runs under both.
 */

const {
    test, expect, createBattleViaSetup, linePlayers, advanceTurn,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson, readDjangoJsonOnce } = require('./django');
const { rulingWords } = require('./rulings');
const { asPlayed, battleIdFromUrl, awaited, chooseOption } = require('./battle-turn');
const { axialToPixel } = require('../static/js/hex-geometry.js');

/** Roster lines, in setup order: the maker's figure first, the AI's second. */
const MAKER_LINE = 0;
const AI_LINE = 1;

/** How near a drawn centre must be to the expected one, in arena units. */
const CENTRE_TOLERANCE = 0.01;

/**
 * Children of a log entry that are the page's additions to the engine's
 * message: links to fatal rolls, a Game Master ruling's note, a withheld
 * cast's reason (battle/_event.html).
 */
const ENTRY_ADDITIONS = '.fatal-chain, .event-past-by-ruling, .event-withheld';

/**
 * The page's mark on the roll that won initiative, which the engine's message
 * does not say (battle/roll_outcomes.py, #363): it ends the line, after a
 * dash. battle-log-outcomes.spec.js holds it to the engine's movement order.
 * @returns {string}
 */
function initiativeMark() {
    return ` — ${rulingWords().battle_log.initiative_won}`;
}

/** Who plays the maker's side: a Game Master, or a player of their own. */
const GAME_MASTER = 'gameMaster';
const PLAYER = 'player';

/**
 * The battles, each two fighters on the setup page: ``fighters[MAKER_LINE]``
 * played by the maker, ``fighters[AI_LINE]`` by the AI. ``aiActsFirst``: the
 * AI's figure decides and moves before the maker's is asked; ``engaged``:
 * the maker's figure is then engaged, its menu without a disengaged option;
 * ``landsHit``: the turn damages a figure and moves its pools;
 * ``reArmed``: the battle's setup holds a classic re-arming note (#351).
 */
const CASES = [
    {
        title: 'Tarmar, the AI acts first and closes in',
        maker: GAME_MASTER,
        profile: 'tarmar',
        seed: 3,
        fighters: ['armoured fighter', 'unarmoured duelist'],
        aiActsFirst: true,
        engaged: true,
        landsHit: true,
        reArmed: false,
    },
    {
        title: 'Tarmar, the maker acts first',
        maker: GAME_MASTER,
        profile: 'tarmar',
        seed: 2,
        fighters: ['armoured fighter', 'unarmoured duelist'],
        aiActsFirst: false,
        engaged: false,
        landsHit: false,
        reArmed: false,
    },
    {
        title: 'Classic Melee, the AI acts first',
        maker: GAME_MASTER,
        profile: 'classic',
        seed: 1,
        fighters: ['armoured fighter', 'unarmoured duelist'],
        aiActsFirst: true,
        engaged: false,
        landsHit: false,
        reArmed: true,
    },
    {
        title: 'Classic Melee, the maker acts first',
        maker: GAME_MASTER,
        profile: 'classic',
        seed: 1,
        fighters: ['unarmoured duelist', 'armoured fighter'],
        aiActsFirst: false,
        engaged: false,
        landsHit: false,
        reArmed: true,
    },
    {
        title: 'Tarmar, from a player\'s own page, the AI acts first and closes in',
        maker: PLAYER,
        profile: 'tarmar',
        seed: 3,
        fighters: ['armoured fighter', 'unarmoured duelist'],
        aiActsFirst: true,
        engaged: true,
        landsHit: true,
        reArmed: false,
    },
];

/**
 * The names the server gives what the spec compares: the rules profiles'
 * stored names (battle.persistence), keyed by the cases' short names, and
 * the log's event types (BattleEvent). Read once per worker.
 * @returns {{profiles: {tarmar: string, classic: string},
 *     events: {decision: string, phase: string, info: string, damage: string}}}
 */
function serverNames() {
    return readDjangoJsonOnce(`
import json
from battle.models import BattleEvent
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
print("names " + json.dumps({
    "profiles": {"tarmar": TARMAR_PROFILE, "classic": CLASSIC_PROFILE},
    "events": {
        "decision": BattleEvent.DECISION,
        "phase": BattleEvent.PHASE,
        "info": BattleEvent.INFO,
        "damage": BattleEvent.DAMAGE,
    },
}))
`, 'names');
}

/**
 * Log entries matched loosely: the phase banners and info lines, which the
 * log leaves out when nothing followed them (battle.log_lines.readable_log).
 * Every other kind is matched one for one with the engine's events.
 * @returns {Set<string>}
 */
function looseEventTypes() {
    const { events } = serverNames();
    return new Set([events.phase, events.info]);
}

/**
 * The engine's record of the battle as it stands, read from the database:
 * the board the page should draw (the paused board while a person is
 * awaited, else the saved state) and the saved state's own positions, the
 * turn's unsaved events, the offered menu, whether the awaited figure is
 * engaged on that board and whether the menu holds only what an engaged
 * figure may do (by the engine's own option tables), and the saved log of
 * the turn being played (``logTurn``: the paused turn while a person is
 * awaited, else the battle's latest) and of the setup, filed before the
 * first turn (BattleEvent.SETUP_TURN, #351), with the log's headings for
 * both. Pools are keyed as the roster keys them (battle.viewmodel's pool
 * keys).
 * @param {number} battleId
 * @returns {{
 *   status: string, turn: number, logTurn: number, orientation: string,
 *   awaited: ({id: number, name: string, engaged: boolean,
 *       menuEngagedOnly: boolean}|null),
 *   soFarHeading: string, logHeading: string, setupTurn: number,
 *   setupHeading: string,
 *   setup: Array<{type: string, message: string, crossing: boolean}>,
 *   figures: Array<{id: number, name: string, byHand: boolean, q: number,
 *       r: number, alive: boolean, conscious: boolean,
 *       pools: Object<string, number[]>}>,
 *   saved: Object<string, number[]>,
 *   soFar: Array<{type: string, message: string, actor: string}>,
 *   menu: Array<{name: string, letter: string}>,
 *   log: Array<{type: string, message: string, actor: string}>,
 * }}
 */
function engineTruth(battleId) {
    return readDjangoJson(`
import json
from tarmar_engine.actions import DISENGAGED_OPTIONS, ENGAGED_OPTIONS
from tarmar_engine.classic.options import options_for
from tarmar_engine.combat_math import is_engaged
from battle import control, profiles, viewmodel
from battle.models import Battle, BattleEvent
from battle.persistence import TARMAR_PROFILE
from battle.profiles import EVENTS_SO_FAR_KEY, PAUSED_BOARD_KEY
from battle.log_lines import spell_name
from battle.roll_lines import tell_in_full
from battle.turn_menu import rules_letter, struck_by
from battle.views import turn_heading
from battle.wording import words
battle = Battle.objects.get(pk=${battleId})
profile = profiles.for_battle(battle)
tarmar = battle.rules_profile == TARMAR_PROFILE
rows = {row.pk: row for row in battle.combatants.all()}
pending = battle.pending_input_json or {}
def told(events):
    tell_in_full(events, {pk: row.display_name for pk, row in rows.items()}, spell_name)
    return [
        {"type": event.event_type, "message": event.log_line, "actor": event.actor}
        for event in events
    ]
def figures(state):
    if tarmar:
        return [
            {
                "id": combatant.combatant_id,
                "q": combatant.q,
                "r": combatant.r,
                "alive": combatant.alive,
                "conscious": combatant.conscious,
                "pools": {
                    viewmodel.FATIGUE_POOL: [combatant.fatigue, combatant.max_fatigue],
                    viewmodel.BODY_POOL: [combatant.body, combatant.max_body],
                },
            }
            for combatant in state.combatants
        ]
    layout = state.arena.layout
    return [
        {
            "id": int(figure.uid),
            "q": layout.to_cube(figure.position)[0],
            "r": layout.to_cube(figure.position)[2],
            "alive": not figure.is_dead,
            "conscious": not figure.is_dead and not figure.collapsed,
            "pools": {viewmodel.ST_POOL: [figure.current_st, figure.strength]},
        }
        for figure in state.figures
    ]
def engaged_on(state, combatant_id):
    if tarmar:
        actor = next(one for one in state.combatants if one.combatant_id == combatant_id)
        return is_engaged(state, actor)
    actor = next(one for one in state.figures if int(one.uid) == combatant_id)
    return state.engaged(actor)
if tarmar:
    disengaged_only = set(DISENGAGED_OPTIONS) - set(ENGAGED_OPTIONS)
else:
    disengaged_only = {str(option) for option in options_for(engaged=False)} - {
        str(option) for option in options_for(engaged=True)
    }
board = profile.load(pending.get(PAUSED_BOARD_KEY) or battle.state_json)
shown = figures(board)
for figure in shown:
    figure["name"] = rows[figure["id"]].display_name
    figure["byHand"] = control.is_manual(battle, rows[figure["id"]])
awaited_id = pending.get("combatant_id")
candidates = pending.get("candidates", [])
log_turn = pending.get("turn", battle.turn_number)
print("truth " + json.dumps({
    "status": battle.status,
    "turn": battle.turn_number,
    "logTurn": log_turn,
    "orientation": viewmodel.ORIENTATIONS[battle.rules_profile],
    "awaited": (
        {
            "id": awaited_id,
            "name": rows[awaited_id].display_name,
            "engaged": engaged_on(board, awaited_id),
            "menuEngagedOnly": not any(
                rules_letter(option["letter"]) in disengaged_only for option in candidates
            ),
        }
        if awaited_id
        else None
    ),
    "soFarHeading": words().battle_log.so_far_heading.format(turn=log_turn),
    "logHeading": turn_heading(log_turn),
    "setupTurn": BattleEvent.SETUP_TURN,
    "setupHeading": turn_heading(BattleEvent.SETUP_TURN),
    "setup": [
        {
            "type": event.event_type,
            "message": event.message,
            "crossing": bool(event.payload.get("crossing")),
        }
        for event in battle.events.filter(turn=BattleEvent.SETUP_TURN).order_by("sequence")
    ],
    "figures": shown,
    "saved": {
        figure["id"]: [figure["q"], figure["r"]]
        for figure in figures(profile.load(battle.state_json))
    },
    "soFar": told([
        BattleEvent(battle=battle, **event)
        for event in pending.get(EVENTS_SO_FAR_KEY, [])
    ]),
    "menu": [
        {
            "name": (
                words().turn_panel.option_aimed.format(
                    option=option["name"], aimed=struck_by(option)
                )
                if struck_by(option)
                else option["name"]
            ),
            "letter": rules_letter(option["letter"]),
        }
        for option in candidates
    ],
    "log": told(list(battle.events.filter(turn=log_turn).order_by("sequence"))),
}))
`, 'truth');
}

/** One line of text, its runs of white space single spaces. */
function squeezed(text) {
    return text.replace(/\s+/g, ' ').trim();
}

/**
 * Each figure's marker on the arena: its combatant id and centre, one entry
 * per marker drawn.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<Array<{id: number, x: number, y: number}>>}
 */
async function drawnMarkers(page) {
    return page.locator('#battle-arena .arena-combatant').evaluateAll((groups) =>
        groups.map((group) => {
            const circle = group.querySelector('circle');
            return {
                id: Number(group.dataset.combatant),
                x: Number(circle.getAttribute('cx')),
                y: Number(circle.getAttribute('cy')),
            };
        }));
}

/**
 * The arena draws every standing figure once, and nothing else, each on its
 * hex.
 * @param {import('@playwright/test').Page} page
 * @param {ReturnType<typeof engineTruth>} truth
 */
async function expectArenaAgrees(page, truth) {
    const standing = truth.figures.filter((figure) => figure.alive);
    await expect(page.locator('#battle-arena .arena-combatant'))
        .toHaveCount(standing.length);
    const markers = await drawnMarkers(page);
    expect(markers.map((marker) => marker.id).sort()).toEqual(
        standing.map((figure) => figure.id).sort()
    );
    standing.forEach((figure) => {
        const expected = axialToPixel(figure.q, figure.r, truth.orientation);
        const centre = markers.find((marker) => marker.id === figure.id);
        expect(
            Math.hypot(centre.x - expected.x, centre.y - expected.y),
            `${figure.name}'s marker sits on hex ${figure.q},${figure.r}`
        ).toBeLessThan(CENTRE_TOLERANCE);
    });
}

/**
 * The roster has one card per figure, each down or not as the engine has
 * it, its pools at the engine's numbers.
 * @param {import('@playwright/test').Page} page
 * @param {ReturnType<typeof engineTruth>} truth
 */
async function expectRosterAgrees(page, truth) {
    const cards = await page.locator('#battle-roster .combatant-card').evaluateAll(
        (found) => found.map((card) => ({
            id: Number(card.dataset.combatant),
            down: card.classList.contains('is-down'),
            pools: Array.from(card.querySelectorAll('.pool-bar')).map((bar, index) => ({
                key: Array.from(bar.classList).find((name) => name !== 'pool-bar'),
                label: card.querySelectorAll('.pool-label')[index].textContent,
            })),
        }))
    );
    expect(cards.map((card) => card.id).sort()).toEqual(
        truth.figures.map((figure) => figure.id).sort()
    );
    truth.figures.forEach((figure) => {
        const card = cards.find((one) => one.id === figure.id);
        expect(card.down, `${figure.name}'s card is down`).toBe(
            !(figure.alive && figure.conscious)
        );
        const shown = Object.fromEntries(card.pools.map((pool) => [
            pool.key,
            pool.label.match(/(\d+)\/(\d+)\s*$/).slice(1).map(Number),
        ]));
        expect(shown, `${figure.name}'s pools`).toEqual(figure.pools);
    });
}

/**
 * The log entries of ``section``, as the engine's event type and message, in
 * the order they were played: the log prints them newest first (#364).
 * A decision reads its message from its working (the line it leads with is
 * the page's reading of the choice); a roll is its sentence, which the truth
 * has the server build from the engine's dice (battle.roll_lines, #410);
 * every other entry is its message, the page's additions to it aside.
 * @param {import('@playwright/test').Locator} section - a turn of the log
 * @returns {Promise<Array<{type: string, message: string}>>}
 */
async function logEntries(section) {
    return asPlayed(section, await section.locator('.battle-event').evaluateAll(
        (entries, { additions, decision, won }) => entries.map((entry) => {
            const type = Array.from(entry.classList)
                .find((name) => name.startsWith('event-'))
                .slice('event-'.length);
            if (type === decision) {
                return { type, message: entry.querySelector('.event-working summary').textContent };
            }
            const copy = entry.cloneNode(true);
            copy.querySelectorAll(additions).forEach((addition) => addition.remove());
            const message = copy.textContent.trim();
            return { type, message: message.endsWith(won) ? message.slice(0, -won.length) : message };
        }),
        {
            additions: ENTRY_ADDITIONS,
            decision: serverNames().events.decision,
            won: initiativeMark(),
        }
    ));
}

/**
 * The page's log entries say what the engine's events say: every event of
 * a strictly matched kind, in order, and the phase banners and info lines
 * the page keeps are the engine's, in its order.
 * @param {Array<{type: string, message: string}>} shown - from logEntries
 * @param {Array<{type: string, message: string}>} events - the engine's
 */
function expectLogAgrees(shown, events) {
    const loose = looseEventTypes();
    const line = (entry) => ({ type: entry.type, message: squeezed(entry.message) });
    const strict = (entries) => entries
        .filter((entry) => !loose.has(entry.type)).map(line);
    expect(strict(shown)).toEqual(strict(events));
    const remaining = events.filter((entry) => loose.has(entry.type)).map(line);
    shown.filter((entry) => loose.has(entry.type)).map(line).forEach((entry) => {
        const at = remaining.findIndex((event) =>
            event.type === entry.type && event.message === entry.message);
        expect(at, `the log's "${entry.message}" is the engine's, in order`)
            .toBeGreaterThanOrEqual(0);
        remaining.splice(0, at + 1);
    });
}

/**
 * The log's group for ``turn`` holds ``saved``, what the engine saved under
 * that turn, under ``heading``; there is no group when it saved nothing.
 * @param {import('@playwright/test').Page} page
 * @param {number} turn
 * @param {string} heading
 * @param {Array<{type: string, message: string}>} saved
 */
async function expectGroupAgrees(page, turn, heading, saved) {
    const group = page.locator(`#battle-log .turn-group[data-turn="${turn}"]`);
    if (!saved.length) {
        await expect(group).toHaveCount(0);
        return;
    }
    await expect(group).toHaveCount(1);
    await expect(group.locator('h3')).toHaveText(heading);
    expectLogAgrees(await logEntries(group), saved);
}

/**
 * The log's group for the turn being played holds what the engine saved of
 * it: paused, nothing, since the turn's own events are not saved until it
 * ends, so there is no group, and nothing saved before the turn began is
 * filed under it (#351). The setup's group, beneath it, holds what was filed
 * before the first turn.
 * @param {import('@playwright/test').Page} page
 * @param {ReturnType<typeof engineTruth>} truth
 */
async function expectTurnGroupAgrees(page, truth) {
    await expectGroupAgrees(page, truth.logTurn, truth.logHeading, truth.log);
    await expectGroupAgrees(page, truth.setupTurn, truth.setupHeading, truth.setup);
}

/**
 * At the pause: the arena, roster, turn so far, menu and advance button all
 * describe the engine's paused moment.
 * @param {import('@playwright/test').Page} page
 * @param {ReturnType<typeof engineTruth>} truth
 */
async function expectPauseAgrees(page, truth) {
    await expectArenaAgrees(page, truth);
    await expectRosterAgrees(page, truth);

    // The turn's unsaved events under their own heading; none at all when
    // the awaited figure is the turn's first to act and nothing has
    // happened yet (battle.views.turn_so_far_group).
    const soFar = page.locator('#battle-log #battle-turn-so-far');
    if (truth.soFar.length) {
        await expect(soFar.locator('h3')).toHaveText(truth.soFarHeading);
        await expect(soFar.locator('[id^="event-"]')).toHaveCount(0);
        expectLogAgrees(await logEntries(soFar), truth.soFar);
    } else {
        await expect(soFar).toHaveCount(0);
    }
    await expectTurnGroupAgrees(page, truth);
    // One heading names the paused turn: its "so far" section's, when the
    // turn has done anything yet, and none when it has not (#351).
    const headings = await page.locator('#battle-log h3').allTextContents();
    expect(headings.map((heading) => heading.trim()).filter((heading) =>
        heading === truth.logHeading || heading === truth.soFarHeading))
        .toEqual(truth.soFar.length ? [truth.soFarHeading] : []);

    const options = page.locator('#turn-panel .turn-option');
    await expect(options).toHaveCount(truth.menu.length);
    expect(await options.evaluateAll((buttons) => buttons.map((button) => ({
        name: button.querySelector('.turn-option-name').textContent.trim(),
        letter: button.querySelector('.turn-option-letter').textContent.trim(),
    })))).toEqual(truth.menu);
}

/**
 * Once the turn has run: the arena and roster are the saved state's, the
 * "so far" section is gone, and the turn's saved group is the saved log.
 * @param {import('@playwright/test').Page} page
 * @param {ReturnType<typeof engineTruth>} truth
 */
async function expectSavedTurnAgrees(page, truth) {
    await expectArenaAgrees(page, truth);
    await expectRosterAgrees(page, truth);
    await expect(page.locator('#battle-log #battle-turn-so-far')).toHaveCount(0);
    expect(truth.log.length, 'the turn saved its events').toBeGreaterThan(0);
    await expectTurnGroupAgrees(page, truth);
}

/**
 * Play one case on ``page``, signed in as its maker, checking the page
 * against the engine at the pause and after the turn.
 * @param {import('@playwright/test').Page} page
 * @param {typeof CASES[number]} battleCase
 */
async function playCase(page, battleCase) {
    const names = serverNames();
    const players = linePlayers();
    const linePlays = [];
    linePlays[MAKER_LINE] = players.runner;
    linePlays[AI_LINE] = players.ai;
    await createBattleViaSetup(page, {
        name: uniqueName(`E2E Live ${battleCase.profile} ${battleCase.seed}`),
        seed: battleCase.seed,
        fighters: battleCase.fighters,
        rulesProfile: names.profiles[battleCase.profile],
        linePlays,
    });
    const battleId = battleIdFromUrl(page);

    await advanceTurn(page);
    const awaitedName = await awaited(page, '');
    const truth = engineTruth(battleId);
    const makerFigure = truth.figures.find((figure) => figure.byHand);
    const aiFigure = truth.figures.find((figure) => !figure.byHand);

    // The case's premise, from the engine: the line given to "You" is
    // played by hand and the other by the AI; the maker's figure is the one
    // awaited; the AI's acted, and moved, first or did not; and the maker's
    // figure is engaged on the paused board exactly when its menu holds no
    // disengaged option (the reverse of #330 breaks this).
    expect(truth.figures.filter((figure) => figure.byHand)).toHaveLength(1);
    expect(truth.awaited.id).toBe(makerFigure.id);
    expect(awaitedName).toBe(truth.awaited.name);
    expect(truth.soFar.some((event) =>
        event.type === names.events.decision && event.actor === aiFigure.name))
        .toBe(battleCase.aiActsFirst);
    const aiMoved = truth.saved[aiFigure.id][0] !== aiFigure.q
        || truth.saved[aiFigure.id][1] !== aiFigure.r;
    expect(aiMoved, 'the AI figure moved before the pause').toBe(battleCase.aiActsFirst);
    expect(truth.awaited.engaged, 'the maker\'s figure is engaged').toBe(battleCase.engaged);
    expect(truth.awaited.menuEngagedOnly, 'the menu holds only engaged options')
        .toBe(battleCase.engaged);
    // A classic battle re-arms a figure the classic table lacks a weapon for,
    // and files the note as its setup, not as turn 1 (#351).
    expect(truth.setup.some((event) => event.crossing), 'the setup holds the crossing note')
        .toBe(battleCase.reArmed);
    expect(truth.log, 'nothing is saved under the paused turn').toEqual([]);

    await expectPauseAgrees(page, truth);
    await page.reload();
    await expectPauseAgrees(page, truth);

    // Take the engine's first offer, as a player would from the menu, with
    // no hex picked: a destination is sent only when one is picked
    // (battle.services.record_player_action's destination defaults to None),
    // and each case's first offer is taken without one.
    await chooseOption(page, truth.menu[0].name);
    await expect(page.locator('#battle-turn')).toHaveText(String(truth.turn + 1));
    const after = engineTruth(battleId);
    expect(after.awaited).toBeNull();
    expect(after.turn).toBe(truth.turn + 1);
    // The premise of a case whose attack lands: the saved turn holds damage
    // and some figure's pools moved, so the roster check below sees numbers
    // it did not show at the pause.
    const poolsMoved = after.figures.some((figure) => JSON.stringify(figure.pools)
        !== JSON.stringify(truth.figures.find((one) => one.id === figure.id).pools));
    const damaged = after.log.some((event) => event.type === names.events.damage);
    expect(damaged, 'the turn did damage').toBe(battleCase.landsHit);
    if (battleCase.landsHit) {
        expect(poolsMoved, 'the turn moved a pool').toBe(true);
    }
    await expectSavedTurnAgrees(page, after);
    await page.reload();
    await expectSavedTurnAgrees(page, after);
}

test.describe('A live battle agrees with the engine at a pause and after it', () => {
    CASES.filter((battleCase) => battleCase.maker === GAME_MASTER).forEach((battleCase) => {
        test(battleCase.title, async ({ adminPage }) => {
            await playCase(adminPage, battleCase);
        });
    });
    CASES.filter((battleCase) => battleCase.maker === PLAYER).forEach((battleCase) => {
        test(battleCase.title, async ({ authenticatedPage }) => {
            await playCase(authenticatedPage, battleCase);
        });
    });
});
