/**
 * Unit tests for battle.js — the battle detail page's arena/roster/log
 * rendering and the Advance turn wiring.
 */

const { flush } = require('./test-helpers');
const hexGeometry = require('../hex-geometry.js');
// The turn panel's own words (#94), as the page's #battle-turn-panel-words
// carries them, in the shape of the server's fixed test words
// (battle/tests/rulings_words.py): each sentence is its own key followed by
// the {names} it fills, so a test proves which sentence was used and what
// filled it, never the shipped wording. A Python test holds the file to the
// server's FIXED_WORDS.
const PANEL_WORDS = require('./fixtures/turn-panel-words.json');

let battle;

// What {% battle_status_labels %} embeds: Battle.STATUS_CHOICES, as the page
// hands them to battle.js (#338 item 20).
const STATUS_CHOICES = {
    lobby: 'Lobby',
    setup: 'Setup',
    paused: 'Paused',
    awaiting: 'Awaiting players',
    finished: 'Finished',
    stalemate: 'Stalemate',
};

// The stale-pools notice as views.advance_control and _stale_pools.html
// render it: the stale state's key in data-record, and a form whose CSRF
// token Django masks afresh on every render (#134). ``nextPath`` is the path
// of the endpoint that rendered it, which battle.js points back at the page.
function staleNotice(record, csrfToken, nextPath = '/tarmar/battles/1/state/') {
    return `<p id="battle-stale-pools" data-record='${record}'>Aldwin moved.</p>`
        + '<form method="post" action="/tarmar/battles/1/resnapshot/">'
        + `<input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">`
        + `<input type="hidden" name="next" value="${nextPath}">`
        + '<button id="resnapshot-pools">Take the pools from the records</button></form>';
}

const ALDWIN_STALE = '{"moved": ["Aldwin"], "resnapshot_url": "/tarmar/battles/1/resnapshot/"}';

/**
 * One combatant as the server's view model describes it (battle/viewmodel.py):
 * position and footprint in axial cells, facing as the step to the faced hex,
 * pools by name, and the roster line already written.
 */
function sampleCombatant(overrides = {}) {
    const pools = overrides.pools || [
        { key: 'fatigue', label: 'fatigue', current: 20, maximum: 40 },
        { key: 'body', label: 'body', current: 27, maximum: 27 },
    ];
    const base = Object.assign({
        combatant_id: 1,
        name: 'Duel 1 Armoured Fighter',
        q: 0,
        r: 0,
        footprint: [[0, 0]],
        facing_vector: [1, 0],
        alive: true,
        conscious: true,
        is_beast: false,
        fatal_chain: [],
    }, overrides, { pools });
    // The status line is the server's (viewmodel._status); mirrored here so a
    // fixture that downs a combatant cannot forget to say so.
    if (base.status === undefined) {
        base.status = !base.alive ? 'Dead'
            : !base.conscious ? 'Unconscious'
            : 'armoured fighter — Broadsword';
    }
    return base;
}

/** A radius-1 pointy-top field: the origin and its six neighbours. */
const SAMPLE_CELLS = [
    [0, 0], [1, 0], [1, -1], [0, -1], [-1, 0], [-1, 1], [0, 1],
];

function sampleState(combatants) {
    return {
        profile: 'tarmar',
        turn: 1,
        next_sequence: 1,
        arena: { orientation: 'pointy', cells: SAMPLE_CELLS },
        combatants,
    };
}

beforeEach(() => {
    jest.resetModules();
    document.body.innerHTML = '';
    battle = require('../battle.js');
});

// A wired page polls until the page goes; this file's jsdom outlives every
// page, so each test's page stops its polls when the test ends (#25). The
// polls are api.js's, which battle.js requires.
afterEach(() => stopPagePolls());

describe('geometry helpers', () => {
    test('arenaViewBox frames the cells it is given', () => {
        // Four numbers, and a box wide enough to hold the far cell.
        const box = battle.arenaViewBox([[0, 0], [3, 0]], 'pointy')
            .split(' ').map(Number);
        expect(box).toHaveLength(4);
        const far = hexGeometry.axialToPixel(3, 0, 'pointy');
        expect(box[0]).toBeLessThan(0);
        expect(box[0] + box[2]).toBeGreaterThan(far.x);
    });

    test('arenaViewBox falls back rather than dividing by an empty field', () => {
        // A lobby battle has no cells yet; the panel still needs a viewBox.
        expect(battle.arenaViewBox([], 'pointy')).toBe('0 0 100 100');
    });

    test('poolFraction clamps to [0, 1] and handles zero maxima', () => {
        expect(battle.poolFraction(5, 10)).toBe(0.5);
        expect(battle.poolFraction(-3, 10)).toBe(0);
        expect(battle.poolFraction(15, 10)).toBe(1);
        expect(battle.poolFraction(5, 0)).toBe(0);
    });

    test('shortName drops the battle-name prefix', () => {
        expect(battle.shortName('Big Brawl 3 Archer')).toBe('3 Archer');
        expect(battle.shortName('Unprefixed')).toBe('Unprefixed');
    });

    test('optionLetter shows the rules letter the server sent', () => {
        // The server names each entry's row (battle.turn_menu.rules_letter):
        // Sprint is MOVE (a), CHARGE ATTACK into hand-to-hand is CHARGE
        // ATTACK (b), a yielded copy keeps its option's letter; the badge
        // shows that, never the key the choice submits.
        expect(battle.optionLetter({ letter: 'sprint_yield', rules_letter: 'a' })).toBe('a');
        expect(battle.optionLetter({ letter: 'charge_hth', rules_letter: 'b' })).toBe('b');
        expect(battle.optionLetter({ letter: 'x', rules_letter: 'x' })).toBe('x');
    });

    test('optionLetter refuses an entry the server sent no rules letter for', () => {
        // Every menu the server sends carries one, an old stored menu filled
        // on the way out (battle.turn_menu.stored_menu): a missing one is a
        // fault, named, not a badge showing the raw key.
        expect(() => battle.optionLetter({ letter: 'charge_hth' }))
            .toThrow('no rules letter for menu key charge_hth');
    });

    test('a beast name without the prefix pattern passes through whole', () => {
        expect(battle.shortName('Cave Bear')).toBe('Cave Bear');
    });

    test('a footprint is painted as sent, not re-derived', () => {
        // The engine works out which hexes a multi-hex figure covers
        // (battle/engine/hexes.py); this page paints that list. The geometry
        // itself is pinned in battle/tests/test_viewmodel.py.
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        battle.renderArena(svg, sampleState([
            sampleCombatant({ footprint: [[0, 0], [-1, 0], [0, -1]] }),
        ]));
        expect(svg.querySelectorAll('.footprint-hex')).toHaveLength(3);
    });
});

describe('renderArena', () => {
    test('draws a marker with facing wedge and bars per living combatant', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, sampleState([
            sampleCombatant(),
            sampleCombatant({ combatant_id: 2, q: 2, r: -1, alive: false }),
        ]));
        const markers = svg.querySelectorAll('.arena-combatant');
        expect(markers).toHaveLength(1); // the dead one is not drawn
        expect(markers[0].querySelector('.facing-wedge')).not.toBeNull();
        expect(markers[0].querySelector('.pool-fatigue')).not.toBeNull();
        expect(markers[0].querySelector('.pool-body')).not.toBeNull();
        expect(markers[0].querySelector('text').textContent)
            .toBe('1 Armoured Fighter');
    });

    const DOWN = [
        sampleCombatant(),
        sampleCombatant({ combatant_id: 2, q: 1, conscious: false }),
        sampleCombatant({ combatant_id: 3, q: 1, alive: false, conscious: false }),
    ];

    /** Each token drawn, in drawing order, with the state word on it. */
    function tokens(svg) {
        return [...svg.querySelectorAll('.arena-combatant')].map((token) => {
            const state = token.querySelector('.arena-state');
            return [Number(token.dataset.combatant), state && state.textContent];
        });
    }

    test('a figure that is down says so in words on its token (#366)', () => {
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        battle.renderArena(svg, sampleState(DOWN));
        expect(tokens(svg)).toEqual([[1, null], [2, 'Unconscious']]);
    });

    test('the dead are drawn, under the living, once the battle is over (#366)', () => {
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        battle.renderArena(svg, sampleState(DOWN), null, true);
        expect(tokens(svg)).toEqual([[3, 'Dead'], [1, null], [2, 'Unconscious']]);
        expect(svg.querySelectorAll('.arena-combatant.is-down')).toHaveLength(2);
    });

    test('re-render replaces previous content (state-driven)', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, sampleState([sampleCombatant()]));
        battle.renderArena(svg, sampleState([sampleCombatant()]));
        expect(svg.querySelectorAll('.arena-combatant')).toHaveLength(1);
    });

    test('a multi-hex beast paints its whole footprint', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, sampleState([
            sampleCombatant({
                combatant_id: 5, name: 'Cave Bear', status: 'beast — Claws',
                is_beast: true, q: 1, r: 0,
                footprint: [[1, 0], [0, 0], [0, 1]],
            }),
        ]));
        const marker = svg.querySelector('.arena-combatant');
        expect(marker.classList.contains('is-beast')).toBe(true);
        expect(marker.querySelectorAll('.footprint-hex')).toHaveLength(3);
        expect(marker.querySelector('circle').getAttribute('fill'))
            .toBe('#8a5a2b');
        expect(marker.querySelector('text').textContent).toBe('Cave Bear');
    });

    test('a one-hex character paints no footprint hexes', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, sampleState([sampleCombatant()]));
        expect(svg.querySelectorAll('.footprint-hex')).toHaveLength(0);
        expect(svg.querySelector('.arena-combatant circle').getAttribute('fill'))
            .toBe('#4a6da7');
    });
});

/** A pause on the viewer's own figure, with one plain option to choose. */
function ownPause(overrides = {}) {
    return {
        combatant_id: 1, turn: 3, display_name: 'Kestra Duskmere', player: 'playeruser',
        is_you: true,
        candidates: [{ letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.5,
            rationale: 'Close the gap', target_id: 2, spell_key: '' }],
        ...overrides,
    };
}

describe('your own figures on the board (#399)', () => {
    const YOURS = { combatant_id: 1, is_you: true, control_mode: 'manual' };
    const THE_AI = { combatant_id: 2, you_decide: true, control_mode: 'automatic' };

    function drawn(combatants, yours) {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, sampleState(combatants), null, true, null, yours);
        return (id) => svg.querySelector(`[data-combatant="${id}"]`);
    }

    const fillOf = (token) => token.querySelector('circle').getAttribute('fill');
    const two = (first = {}) => [
        sampleCombatant({ combatant_id: 1, ...first }),
        sampleCombatant({ combatant_id: 2, q: 1, r: 0 }),
    ];

    test('yours are the seats you hold and the figures you play by hand', () => {
        const yours = battle.viewersFigures([
            YOURS, THE_AI,
            { combatant_id: 3, you_decide: true, control_mode: 'manual' },
            { combatant_id: 4, is_you: true, control_mode: 'automatic' },
            { combatant_id: 5, player: 'sam', control_mode: 'manual' },
        ], null);
        expect(Array.from(yours.ids)).toEqual(['1', '3', '4']);
        expect(yours.moving).toBeNull();
    });

    test('the one to move is marked only when the move is yours', () => {
        expect(battle.viewersFigures([YOURS], { combatant_id: 1, is_you: true }).moving)
            .toBe('1');
        expect(battle.viewersFigures([YOURS], { combatant_id: 2, is_you: false }).moving)
            .toBeNull();
    });

    test('yours has a colour and a ring nobody else has', () => {
        const token = drawn(two(), battle.viewersFigures([YOURS, THE_AI], null));
        expect(fillOf(token(1))).toBe(battle.OWN_COLOUR);
        expect(token(1).classList).toContain('is-yours');
        expect(token(1).querySelectorAll('.own-ring')).toHaveLength(1);
        expect(token(1).querySelector('.own-turn')).toBeNull();
        expect(fillOf(token(2))).toBe('#4a6da7');
        expect(token(2).classList).not.toContain('is-yours');
        expect(token(2).querySelector('.own-ring')).toBeNull();
    });

    test('with several of yours, the one whose move it is has its centre filled', () => {
        const token = drawn(two(), battle.viewersFigures(
            [YOURS, { ...YOURS, combatant_id: 2 }], { combatant_id: 2, is_you: true }
        ));
        expect(token(1).querySelector('.own-turn')).toBeNull();
        expect(token(2).querySelectorAll('.own-turn')).toHaveLength(1);
    });

    test('in a team yours keeps the team\'s colour and wears the ring', () => {
        const token = drawn(two({ team: 'Red' }), battle.viewersFigures([YOURS], null));
        expect(fillOf(token(1))).toBe(battle.teamTint(['Red'], 'Red'));
        expect(token(1).querySelectorAll('.own-ring')).toHaveLength(1);
    });

    test('fallen, yours is grey and still wears the ring', () => {
        const token = drawn(
            two({ conscious: false }), battle.viewersFigures([YOURS], null)
        );
        expect(fillOf(token(1))).toBe('#777');
        expect(token(1).querySelectorAll('.own-ring')).toHaveLength(1);
    });

    test('fallen, the whole of a figure that fills several hexes is grey', () => {
        const token = drawn(
            two({ alive: false, footprint: [[0, 0], [0, 1]] }),
            battle.viewersFigures([YOURS], null)
        );
        const hexes = Array.from(token(1).querySelectorAll('.footprint-hex'));
        expect(hexes.map((hex) => hex.getAttribute('fill'))).toEqual(['#777', '#777']);
    });

    test('your card wears the mark its token does, and no other card has one', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        const seats = {
            1: { ...YOURS, control_line: 'Manual', own_control_line: 'Manual, by you' },
            2: { ...THE_AI, control_line: 'Automatic' },
        };
        const markOf = (id) => roster.querySelector(`[data-combatant="${id}"] .own-mark`);
        battle.renderRoster(roster, sampleState(two()), undefined, seats);
        // #b3202a, as the style gives it back.
        expect(battle.OWN_COLOUR).toBe('#b3202a');
        expect(markOf(1).style.color).toBe('rgb(179, 32, 42)');
        expect(markOf(1).parentElement.textContent).toBe('Manual, by you');
        expect(markOf(2)).toBeNull();
        battle.renderRoster(roster, sampleState(two({ team: 'Red' })), undefined, seats, undefined, PANEL_WORDS);
        expect(markOf(1).style.color)
            .toBe('rgb(201, 111, 42)');
        expect(battle.teamTint(['Red'], 'Red')).toBe('#c96f2a');
    });

    test('the battle page marks them from its own seats and pause', () => {
        const panel = mountPage(ownPause(), [YOURS]);
        expect(panel).not.toBeNull();
        const token = document.querySelector('#battle-arena [data-combatant="1"]');
        expect(token.classList).toContain('is-yours');
        expect(token.querySelector('.own-turn')).not.toBeNull();
    });
});

describe('an engaged figure\'s menu says who engages it (tarmar-studio #360)', () => {
    function draw(pending) {
        const panel = document.createElement('div');
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS });
        return panel;
    }

    const moves = [{ letter: 'n', rules_letter: 'n', name: 'DISENGAGE', score: 1, rationale: 'away' }];

    test('the server\'s line is said over the options, and describes them', () => {
        const panel = draw({
            is_you: true, display_name: 'Wren', turn: 2, candidates: moves, magic: null,
            engaged: 'ENGAGED_LINE',
        });
        const line = panel.querySelector('.turn-engaged');
        expect(line.textContent).toBe('ENGAGED_LINE');
        // Over the options, under the prompt.
        expect(line.previousElementSibling.className).toBe('turn-prompt');
        const options = panel.querySelector('.turn-options');
        expect(line.compareDocumentPosition(options) & Node.DOCUMENT_POSITION_FOLLOWING)
            .toBeTruthy();
        expect(options.getAttribute('aria-describedby')).toBe(line.id);
    });

    test('a figure nobody engages has no line', () => {
        const panel = draw({
            is_you: true, display_name: 'Wren', turn: 2, candidates: moves, magic: null,
            engaged: '',
        });
        expect(panel.querySelector('.turn-engaged')).toBeNull();
        expect(panel.querySelector('.turn-options').hasAttribute('aria-describedby')).toBe(false);
    });
});

describe('a button greyed while its request is out says so (tarmar-studio #405)', () => {
    let realFetch;
    beforeEach(() => { realFetch = global.fetch; });
    afterEach(() => { global.fetch = realFetch; });

    test('"Have the AI choose for them" says the AI is choosing', () => {
        const panel = document.createElement('div');
        const pending = {
            is_you: false, display_name: 'Wren', turn: 2, candidates: [], magic: null,
        };
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS, isDm: true });
        const button = panel.querySelector('.turn-ai-choose');
        expect(button.textContent).toBe('turn_panel.ai_choose');
        expect(button.disabled).toBe(false);
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS, isDm: true, busy: true });
        const busy = panel.querySelector('.turn-ai-choose');
        expect(busy.textContent).toBe('turn_panel.ai_choose_busy');
        expect(busy.disabled).toBe(true);
    });

    function page() {
        document.body.innerHTML = `
            <strong id="battle-status">Paused</strong>
            <span id="battle-turn">3</span>
            <button id="advance-turn" data-url="/advance/">Advance turn</button>
            <div id="restart-group" data-confirming="false">
                <button id="restart-battle" data-url="/restart/">Restart</button>
                <button id="restart-confirm">Restart and clear the log</button>
                <button id="restart-cancel">Keep the log</button>
            </div>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">${JSON.stringify([{ combatant_id: 1, take_seat_url: '/take/' }])}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        global.uiNotify = jest.fn();
        battle.initBattlePage();
    }

    /** A request held open until ``answer`` settles it. */
    function heldRequest() {
        let answer;
        global.fetch = jest.fn(() => new Promise((resolve) => { answer = resolve; }));
        return (response) => answer(response);
    }

    const refused = {
        ok: false, status: 500, statusText: 'Server Error',
        json: () => Promise.resolve({ error: 'no' }),
        text: () => Promise.resolve('{"error": "no"}'),
        headers: { get: () => 'application/json' },
    };

    test.each([
        ['Advance', 'advance-turn', [], 'turn_panel.advancing'],
        ['Restart\'s confirm', 'restart-confirm', ['restart-battle'], 'turn_panel.restarting'],
    ])('%s says what it is doing, and says what it did again when it fails', async (_, id, first, busy) => {
        page();
        const answer = heldRequest();
        first.forEach((before) => document.getElementById(before).click());
        const button = document.getElementById(id);
        const said = button.textContent;
        button.click();
        expect(button.disabled).toBe(true);
        expect(button.textContent).toBe(busy);
        answer(refused);
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(button.textContent).toBe(said);
        expect(button.disabled).toBe(false);
    });

    test('a seat hand-off says what it is doing, and its own words again when it fails', async () => {
        page();
        const answer = heldRequest();
        const handOff = document.querySelector('[data-seat-hand-off="take"]');
        expect(handOff.textContent).toBe(PANEL_WORDS.take_for_owner);
        handOff.click();
        expect(handOff.disabled).toBe(true);
        expect(handOff.textContent).toBe(PANEL_WORDS.taking_over);
        answer(refused);
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(handOff.textContent).toBe(PANEL_WORDS.take_for_owner);
        expect(handOff.disabled).toBe(false);
    });
});

describe('what "Take this action" waits for (#401)', () => {
    const needs = (panel) => panel.querySelector('.turn-needs');

    /** The line while the button cannot be pressed, read with the button. */
    function expectNeed(panel, text) {
        expect(needs(panel).textContent).toBe(text);
        expect(needs(panel).classList).not.toContain('is-met');
        const confirm = panel.querySelector('.turn-confirm');
        expect(confirm.disabled).toBe(true);
        expect(confirm.getAttribute('aria-describedby').split(' ')).toContain(needs(panel).id);
    }

    function expectMet(panel) {
        const confirm = panel.querySelector('.turn-confirm');
        expect(confirm.disabled).toBe(false);
        expect(needs(panel) === null || needs(panel).classList.contains('is-met')).toBe(true);
        expect(confirm.getAttribute('aria-describedby') || '').not.toContain('turn-needs');
    }

    function drawnPanel(pending, options) {
        document.body.innerHTML = '<div id="turn-panel"></div>';
        const panel = document.getElementById('turn-panel');
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS, ...options });
        return panel;
    }

    const borrowed = (amount, index) => ({
        letter: 'r', rules_letter: 'r', name: 'CAST SPELL Bolt', score: index, rationale: '',
        target_id: 9, spell_key: 'bolt', borrow: true, borrowed: amount, cost: '',
    });
    const boltMagic = {
        pool_label: 'Mana', pool: 1, max_pool: 10,
        casts: castsFrom([{ key: 'bolt', target_id: 9, name: 'Bolt', cost: '', note: '',
            castable: false, reason: 'short', channel: null, borrowable: true, shortfall: 2 }]),
    };
    const boltPending = () => ownPause({
        candidates: [borrowed(4, 0), borrowed(2, 1)], magic: boltMagic,
    });
    const boltOpen = () => ({
        castPick: openAt('recipe-bolt', { target: 'bolt\u00009' }), castOpen: true,
    });

    test('an action, until one is chosen', () => {
        expectNeed(drawnPanel(ownPause(), { selectedIndex: null }), 'turn_panel.needs_action');
        expectMet(drawnPanel(ownPause(), { selectedIndex: 0 }));
    });

    test('a spell, while the spells are open and none is', () => {
        expectNeed(
            drawnPanel(boltPending(), { selectedIndex: null, castOpen: true }),
            'turn_panel.needs_spell'
        );
    });

    test('the mana to borrow, the least that would pay for it', () => {
        expectNeed(
            drawnPanel(boltPending(), { ...boltOpen(), selectedIndex: null }),
            'turn_panel.needs_mana 2'
        );
        expectMet(drawnPanel(boltPending(), { ...boltOpen(), selectedIndex: 1 }));
    });

    test('nothing while the move is on its way, which the button says itself', () => {
        const panel = drawnPanel(ownPause(), { selectedIndex: 0, busy: true });
        const confirm = panel.querySelector('.turn-confirm');
        expect(confirm.disabled).toBe(true);
        expect(confirm.textContent).toBe('turn_panel.confirm_busy');
        expect(needs(panel).classList).toContain('is-met');
        expect(needs(panel).getAttribute('aria-hidden')).toBe('true');
    });

    test('a half-made spell gone from a menu with none leaves an action to choose', () => {
        expectNeed(
            drawnPanel(ownPause(), { selectedIndex: null, castOpen: true, castLost: 'Gone.' }),
            'turn_panel.needs_action'
        );
    });

    test('a spell with a plain cast chosen keeps the line its room', () => {
        const pending = ownPause({
            candidates: [{ letter: 'r', rules_letter: 'r', name: 'CAST SPELL Shield', score: 1,
                rationale: '', target_id: null, spell_key: 'shield', cost: '' }],
            magic: { pool_label: 'Mana', pool: 1, max_pool: 10, casts: castsFrom([
                { key: 'shield', target_id: null, name: 'Shield', cost: '', note: '',
                    castable: true, reason: '', channel: null },
            ]) },
        });
        const panel = drawnPanel(pending, { selectedIndex: 0, castOpen: true });
        expectMet(panel);
        expect(needs(panel)).not.toBeNull();
    });

    test('a spell with no target has the one line that says so, not two', () => {
        const panel = drawnPanel(boltPending(), {
            selectedIndex: null, castOpen: true, castPick: openAt('recipe-bolt'),
        });
        expect(needs(panel)).toBeNull();
        expect(panel.querySelector('.turn-cast-note').textContent).toBe('turn_panel.pick_target');
        expect(panel.querySelector('.turn-confirm').getAttribute('aria-describedby'))
            .toBe('turn-cast-said');
    });

    /** A working at one tier that may go on either of two figures. */
    function craftPending(borrowing) {
        const row = (target) => ({ key: 'ward', effect: 'ward', effect_label: 'Ward', tier: 1,
            target_id: target, cost: '', note: '', castable: !borrowing, reason: 'short' });
        return ownPause({
            candidates: [7, 8].map((target) => ({
                letter: 'r', rules_letter: 'r', name: 'CRAFT', score: 0, rationale: '',
                target_id: target, target_name: `Figure ${target}`, spell_key: 'ward', cost: '',
                ...(borrowing ? { borrow: true, borrowed: 3 } : {}),
            })),
            magic: { pool_label: 'Mana', pool: 1, max_pool: 10, casts: [],
                craft: { skill: 1, tier_cap: null, granted: [], workings: [row(7), row(8)] } },
        });
    }

    test('whom a working is for, and then the mana to borrow for it', () => {
        const open = (craftPick, borrowing) => drawnPanel(
            craftPending(borrowing), { selectedIndex: null, castOpen: true, craftPick }
        );
        expectNeed(open({ working: 'ward', row: null }, false), 'turn_panel.needs_target');
        expectNeed(open({ working: 'ward', row: 'ward\u00007' }, true), 'turn_panel.needs_mana 3');
        expectMet(drawnPanel(craftPending(true), { selectedIndex: 0, castOpen: true }));
    });
});

describe('ground weapons (#878)', () => {
    test('each hex with a weapon lying in it is drawn and named', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, Object.assign(sampleState([sampleCombatant()]), {
            ground_weapons: [
                { q: 1, r: 0, weapons: ['Broadsword', 'Small Bow'] },
                { q: -1, r: 1, weapons: ['Dagger'] },
            ],
        }));
        const lying = svg.querySelectorAll('.arena-ground-weapon');
        expect(lying).toHaveLength(2);
        expect(lying[0].getAttribute('data-q')).toBe('1');
        expect(lying[0].querySelector('title').textContent)
            .toBe('Lying here: Broadsword, Small Bow');
        expect(lying[0].getAttribute('aria-label'))
            .toBe('Lying here: Broadsword, Small Bow');
        expect(lying[0].querySelector('.ground-weapon-count').textContent).toBe('2');
        expect(lying[1].querySelector('title').textContent).toBe('Lying here: Dagger');
        expect(lying[1].querySelector('.ground-weapon-count')).toBeNull();
        // Drawn after the figures, so a figure on the hex never covers it.
        expect(svg.lastElementChild.classList.contains('arena-ground-weapon'))
            .toBe(true);
    });

    test('a view without ground weapons draws none', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, sampleState([sampleCombatant()]));
        expect(svg.querySelectorAll('.arena-ground-weapon')).toHaveLength(0);
    });

    test('groundWeaponLabel lists the weapons in the order they lie', () => {
        expect(battle.groundWeaponLabel({ weapons: ['Mace', 'Dagger'] }))
            .toBe('Lying here: Mace, Dagger');
    });
});

describe('renderRoster', () => {
    test('shows pools and marks the unconscious', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(roster, sampleState([
            sampleCombatant(),
            sampleCombatant({ combatant_id: 2, conscious: false }),
        ]));
        const cards = roster.querySelectorAll('.combatant-card');
        expect(cards).toHaveLength(2);
        expect(cards[0].textContent).toContain('fatigue 20/40');
        expect(cards[0].textContent).toContain('Broadsword');
        expect(cards[1].classList.contains('is-down')).toBe(true);
        expect(cards[1].textContent).toContain('Unconscious');
    });

    // The contrast audit exempts .pool-bar's fill as decorative (issue #732,
    // common/css_contrast.DECORATIVE_COMPONENTS). That exemption is only
    // honest while the bar holds no text, so this holds the markup to it: the
    // fill is an empty span sized by its width, and the numbers are the
    // sibling .pool-label, which the audit measures on the card's own ground.
    test('a pool bar is an empty fill; the reading is the label above it', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(roster, sampleState([sampleCombatant()]));
        const card = roster.querySelector('.combatant-card');

        const fills = card.querySelectorAll('.pool-bar span');
        expect(fills.length).toBe(2);
        fills.forEach((fill) => {
            expect(fill.textContent).toBe('');
            expect(fill.childNodes.length).toBe(0);
            expect(fill.style.width).not.toBe('');
        });
        expect(card.querySelector('.pool-bar').textContent).toBe('');
        expect(card.querySelector('.pool-label').textContent).toBe('fatigue 20/40');
    });

    test('a dead combatant links its fatal roll chain', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(roster, sampleState([
            sampleCombatant({ alive: false, fatal_chain: [41, 42, 57] }),
        ]));
        const links = roster.querySelectorAll('.fatal-chain a');
        expect(links).toHaveLength(3);
        expect(links[0].getAttribute('href')).toBe('#event-41');
        expect(links[2].textContent).toBe('#57');
    });
});

// The event markup itself is rendered by battle/_event.html and
// battle/_turn_group.html and pinned in battle/tests/test_event_partials.py
// (#504). What stays here is the insertion: fragments shaped like that
// partial, each a whole turn with its lines newest first, land in their place
// in a log that reads newest first (tarmar-studio #364), once each.
function turnFragment(turn, events) {
    const items = events.map(({ sequence, type = 'roll', text }) => (
        `<li id="event-${sequence}" class="battle-event event-${type}">${text}</li>`
    )).join('');
    return {
        turn,
        html: `
            <section class="turn-group" data-turn="${turn}">
                <h3>Turn ${turn}</h3>
                <div class="turn-phase"><ol class="turn-events" reversed>${items}</ol></div>
            </section>
        `,
    };
}

/** A log holding ``html``, on the page. */
function logHolding(html = '') {
    document.body.innerHTML = `<div id="log">${html}</div>`;
    return document.getElementById('log');
}

/** The turns a log's groups are of, from its top. */
function turnsShown(log) {
    return Array.from(log.querySelectorAll('.turn-group'), (group) => group.dataset.turn);
}

const LOG_EMPTY = '<p id="battle-log-empty">No turns run yet.</p>';

describe('insertTurns', () => {
    test('puts in a new turn section and drops the empty notice', () => {
        const log = logHolding(LOG_EMPTY);
        battle.insertTurns(log, [
            turnFragment(1, [
                { sequence: 2, text: 'A initiative 1d6: [4] = 4' },
                { sequence: 1, type: 'info', text: 'A readies' },
            ]),
        ]);
        expect(document.getElementById('battle-log-empty')).toBeNull();
        const section = log.querySelector('.turn-group[data-turn="1"]');
        expect(section.querySelector('h3').textContent).toBe('Turn 1');
        expect(section.querySelectorAll('.battle-event')).toHaveLength(2);
        expect(section.querySelector('#event-2').className).toContain('event-roll');
    });

    test('puts a new turn above the turns before it', () => {
        // Was: appended at the foot, the log reading oldest first (#364).
        const log = logHolding();
        battle.insertTurns(log, [turnFragment(0, [{ sequence: 1, text: 'setup' }])]);
        battle.insertTurns(log, [turnFragment(1, [{ sequence: 2, text: 'one' }])]);
        battle.insertTurns(log, [turnFragment(2, [{ sequence: 3, text: 'two' }])]);
        expect(turnsShown(log)).toEqual(['2', '1', '0']);
    });

    test('orders turns by their numbers, whichever way round they are sent', () => {
        // Was: kept in the order sent, oldest first (#364).
        const nine = turnFragment(9, [{ sequence: 1, text: 'nine' }]);
        const ten = turnFragment(10, [{ sequence: 2, text: 'ten' }]);
        const eleven = turnFragment(11, [{ sequence: 3, text: 'eleven' }]);
        [[eleven, ten, nine], [nine, ten, eleven], [ten, eleven, nine]].forEach((sent) => {
            const log = logHolding();
            battle.insertTurns(log, sent);
            expect(turnsShown(log)).toEqual(['11', '10', '9']);
        });
    });

    test('puts a turn the log holds in place of its section, whole', () => {
        // Was: the new lines alone, moved into the section's list. Now the
        // server sends the turn whole, so its lines keep their numbers (#364).
        const log = logHolding();
        battle.insertTurns(log, [
            turnFragment(1, [{ sequence: 1, text: 'one' }]),
            turnFragment(2, [{ sequence: 2, text: 'two' }]),
        ]);
        battle.insertTurns(log, [turnFragment(1, [
            { sequence: 3, type: 'status', text: 'a ruling' }, { sequence: 1, text: 'one' },
        ])]);
        expect(turnsShown(log)).toEqual(['2', '1']);
        expect(Array.from(log.querySelectorAll('.battle-event'), (item) => item.id))
            .toEqual(['event-2', 'event-3', 'event-1']);
    });

    test('the focus stays on its line when its turn is replaced', () => {
        const death = {
            sequence: 2, type: 'death', text: 'B dies <a href="#event-1">#1</a>, <a href="#event-0">#0</a>',
        };
        const log = logHolding();
        battle.insertTurns(log, [turnFragment(1, [death])]);
        log.querySelectorAll('#event-2 a')[1].focus();
        battle.insertTurns(log, [turnFragment(1, [
            { sequence: 3, type: 'status', text: 'a ruling' }, death,
        ])]);
        expect(document.activeElement).toBe(log.querySelectorAll('#event-2 a')[1]);
    });

    test('a working the reader opened stays open when its turn is replaced', () => {
        const decision = (sequence) => ({
            sequence, type: 'decision', text: '<details><summary>Forecast</summary></details>',
        });
        const log = logHolding();
        battle.insertTurns(log, [turnFragment(1, [decision(2), decision(1)])]);
        log.querySelector('#event-1 details').open = true;
        battle.insertTurns(log, [turnFragment(1, [
            { sequence: 3, type: 'status', text: 'a ruling' }, decision(2), decision(1),
        ])]);
        expect(log.querySelector('#event-1 details').open).toBe(true);
        expect(log.querySelector('#event-2 details').open).toBe(false);
    });

    test('inserts the markup as sent, links and details included', () => {
        const log = logHolding();
        battle.insertTurns(log, [turnFragment(2, [{
            sequence: 90,
            type: 'death',
            text: 'B dies <span class="fatal-chain">(fatal rolls: '
                + '<a href="#event-80">#80</a>, <a href="#event-81">#81</a>)</span>',
        }])]);
        const links = log.querySelectorAll('#event-90 .fatal-chain a');
        expect(links).toHaveLength(2);
        expect(links[1].getAttribute('href')).toBe('#event-81');
    });

    test('an empty batch leaves the log and its empty notice alone', () => {
        const log = logHolding(LOG_EMPTY);
        battle.insertTurns(log, []);
        expect(document.getElementById('battle-log-empty')).not.toBeNull();
    });
});

// The turn so far (tarmar-studio #330), shaped like battle/_turn_so_far.html:
// lines with no event ids, under a heading of their own.
function turnSoFarFragment(heading, texts, turn = 1) {
    const items = texts.map((text) => `<li class="battle-event event-movement">${text}</li>`)
        .join('');
    return `
        <section id="battle-turn-so-far" class="turn-so-far" data-turn="${turn}">
            <h3>${heading}</h3>
            <p class="turn-so-far-note">Not settled yet</p>
            <div class="turn-phase"><ol class="turn-events" reversed>${items}</ol></div>
        </section>
    `;
}

describe('renderTurnSoFar', () => {
    test('puts the turn so far at the top of the log', () => {
        // Was: at its foot, the log reading oldest first (#364).
        const log = logHolding();
        battle.insertTurns(log, [turnFragment(0, [{ sequence: 1, text: 'control' }])]);
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 1 so far', ['A runs 7 hexes']));
        expect(log.firstElementChild.id).toBe('battle-turn-so-far');
        expect(log.querySelector('#battle-turn-so-far h3').textContent).toBe('Turn 1 so far');
        expect(log.querySelectorAll('#battle-turn-so-far [id^="event-"]')).toHaveLength(0);
    });

    test('replaces the one the log holds rather than adding a second', () => {
        const log = logHolding();
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 1 so far', ['A runs']));
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 1 so far', ['B decides']));
        expect(log.querySelectorAll('#battle-turn-so-far')).toHaveLength(1);
        expect(log.querySelector('#battle-turn-so-far').textContent).toContain('B decides');
        expect(log.querySelector('#battle-turn-so-far').textContent).not.toContain('A runs');
    });

    test('an empty answer takes it away', () => {
        const log = logHolding();
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 1 so far', ['A runs']));
        battle.renderTurnSoFar(log, '');
        expect(log.querySelector('#battle-turn-so-far')).toBeNull();
    });

    test('an answer without the key leaves it as it is', () => {
        const log = logHolding();
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 1 so far', ['A runs']));
        battle.renderTurnSoFar(log, undefined);
        expect(log.querySelector('#battle-turn-so-far')).not.toBeNull();
    });

    test('a saved turn lands beneath it, never inside it', () => {
        // Was: above it, the log reading oldest first (#364).
        const log = logHolding();
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 2 so far', ['A runs'], 2));
        battle.insertTurns(log, [turnFragment(0, [{ sequence: 1, text: 'setup' }])]);
        battle.insertTurns(log, [turnFragment(1, [{ sequence: 5, text: 'saved' }])]);
        expect(Array.from(log.children, (child) => child.id || child.className))
            .toEqual(['battle-turn-so-far', 'turn-group', 'turn-group']);
        expect(turnsShown(log)).toEqual(['1', '0']);
        expect(log.querySelector('#battle-turn-so-far #event-5')).toBeNull();
    });

    test('hides the no-turns notice while it shows, and shows it again after', () => {
        const log = logHolding(LOG_EMPTY);
        const notice = document.getElementById('battle-log-empty');
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 1 so far', ['A runs']));
        expect(notice.hidden).toBe(true);
        battle.renderTurnSoFar(log, '');
        expect(notice.hidden).toBe(false);
        expect(log.querySelector('#battle-log-empty')).toBe(notice);
    });

    test('a saved turn arriving with it gone takes the notice away', () => {
        const log = logHolding('<p id="battle-log-empty" hidden>No turns run yet.</p>');
        battle.renderTurnSoFar(log, turnSoFarFragment('Turn 1 so far', ['A runs']));
        battle.insertTurns(log, [turnFragment(1, [{ sequence: 1, text: 'saved' }])]);
        battle.renderTurnSoFar(log, '');
        expect(log.querySelector('#battle-log-empty')).toBeNull();
    });
});

describe('holdReadersPlace', () => {
    // jsdom lays nothing out, so the boxes are worked out here: every line of
    // the log, a turn's heading among them, is LINE tall, one under another, in a log that starts LOG_TOP
    // down a page PAGE tall. A log with a ``height`` scrolls in its own box;
    // one without is as tall as its lines and scrolls with the page.
    const LINE = 20;
    const LOG_TOP = 100;
    const PAGE = 400;
    let aboveTheLog;
    let pageScroll;

    const span = (top, height) => ({ top, height, bottom: top + height });

    function laidOut(height) {
        const log = logHolding();
        aboveTheLog = LOG_TOP;
        pageScroll = 0;
        Object.defineProperty(document, 'scrollingElement', {
            configurable: true,
            value: {
                get scrollTop() { return pageScroll; },
                set scrollTop(value) { pageScroll = Math.max(0, value); },
            },
        });
        window.innerHeight = PAGE;
        const lines = () => Array.from(log.querySelectorAll('h3, .battle-event'));
        let logScroll = 0;
        Object.defineProperty(log, 'scrollTop', {
            get: () => logScroll,
            set: (value) => {
                const most = height ? Math.max(0, lines().length * LINE - height) : 0;
                logScroll = Math.min(most, Math.max(0, value));
            },
        });
        log.getBoundingClientRect = () => (
            span(aboveTheLog - pageScroll, height || lines().length * LINE)
        );
        jest.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function box() {
            const within = lines();
            const held = within.filter((line) => line === this || this.contains(line));
            if (!held.length) { return span(0, 0); }
            const top = log.getBoundingClientRect().top - logScroll
                + within.indexOf(held[0]) * LINE;
            return span(top, held.length * LINE);
        });
        return log;
    }

    afterEach(() => {
        jest.restoreAllMocks();
        delete document.scrollingElement;
    });

    /** A turn of ``count`` lines, newest first, its ids from ``first`` up. */
    const turnOfLines = (turn, first, count) => turnFragment(
        turn,
        Array.from({ length: count }, (_, index) => ({
            sequence: first + count - 1 - index, text: 'line',
        }))
    );
    const topOf = (log, id) => log.querySelector(`#${id}`).getBoundingClientRect().top;

    test('a reader at the top is left there, with the newest above all', () => {
        const log = laidOut(100);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 31, 10)]);
        keep();
        expect(log.scrollTop).toBe(0);
        expect(pageScroll).toBe(0);
        expect(topOf(log, 'event-40')).toBe(LOG_TOP + LINE);
    });

    test('a reader down the log\'s own box keeps the line they were at', () => {
        const log = laidOut(100);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        log.scrollTop = 225;
        const reading = topOf(log, 'event-20');
        expect(reading).toBe(LOG_TOP - 5);
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 31, 10)]);
        keep();
        expect(topOf(log, 'event-20')).toBe(reading);
        expect(pageScroll).toBe(0);
    });

    test('a page that is not scrolled is not moved by what grew above the log', () => {
        const log = laidOut(100);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        log.scrollTop = 200;
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 31, 10)]);
        aboveTheLog += 60;
        keep();
        expect(log.scrollTop).toBe(200 + 11 * LINE);
        expect(pageScroll).toBe(0);
    });

    test('a reader down a log that scrolls with the page keeps their line', () => {
        const log = laidOut(null);
        battle.insertTurns(log, [turnOfLines(1, 1, 50)]);
        pageScroll = 320;
        const reading = topOf(log, 'event-40');
        expect(reading).toBe(0);
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 51, 10)]);
        aboveTheLog += 60;
        keep();
        expect(topOf(log, 'event-40')).toBe(reading);
        expect(pageScroll).toBe(320 + 11 * LINE + 60);
    });

    test('a reader at the top of that log, or above it, is not moved', () => {
        const log = laidOut(null);
        battle.insertTurns(log, [turnOfLines(1, 1, 50)]);
        // The last of these has gone a part of a line past the top, and still
        // has the newest turn's heading on screen.
        [0, LOG_TOP, LOG_TOP + LINE / 4].forEach((scrolled) => {
            pageScroll = scrolled;
            const keep = battle.holdReadersPlace(log);
            battle.insertTurns(log, [turnOfLines(2, 51, 10)]);
            keep();
            expect(pageScroll).toBe(scrolled);
            log.querySelector('[data-turn="2"]').remove();
        });
    });

    test('an empty log has nobody to keep', () => {
        const log = laidOut(null);
        log.innerHTML = LOG_EMPTY;
        pageScroll = LOG_TOP + 50;
        battle.holdReadersPlace(log)();
        expect(pageScroll).toBe(LOG_TOP + 50);
    });

    test('a reader of what stands below the log keeps it on screen', () => {
        const log = laidOut(null);
        battle.insertTurns(log, [turnOfLines(1, 1, 10)]);
        pageScroll = LOG_TOP + 11 * LINE + 50;
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 11, 7)]);
        keep();
        expect(log.getBoundingClientRect().bottom).toBe(-50);
    });

    /**
     * The battle page's pinned block, ``height`` tall; it answers its new
     * height. It stands ``at`` down the page until that scrolls past it.
     */
    function pinned(height, position = 'sticky', at = 0) {
        const block = document.createElement('div');
        block.className = battle.PINNED_BLOCK.slice(1);
        block.style.position = position;
        let tall = height;
        block.getBoundingClientRect = () => span(Math.max(0, at - pageScroll), tall);
        document.body.prepend(block);
        return (newHeight) => { tall = newHeight; };
    }

    test('a newest heading hidden behind the pinned block is off the screen', () => {
        const log = laidOut(null);
        pinned(80);
        battle.insertTurns(log, [turnOfLines(1, 1, 50)]);
        // The heading ends 2px above the block's foot.
        pageScroll = LOG_TOP + LINE - 78;
        const reading = topOf(log, 'event-50');
        expect(reading).toBe(78);
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 51, 10)]);
        keep();
        expect(topOf(log, 'event-50')).toBe(reading);
    });

    test('a newest heading that shows below the pinned block is on it', () => {
        const log = laidOut(null);
        pinned(80);
        battle.insertTurns(log, [turnOfLines(1, 1, 50)]);
        pageScroll = LOG_TOP + LINE - 82;
        const scrolled = pageScroll;
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 51, 10)]);
        keep();
        expect(pageScroll).toBe(scrolled);
    });

    test('a block that is not pinned on this screen covers nothing', () => {
        const log = laidOut(null);
        pinned(80, 'static');
        battle.insertTurns(log, [turnOfLines(1, 1, 50)]);
        pageScroll = LOG_TOP + LINE - 78;
        const scrolled = pageScroll;
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 51, 10)]);
        keep();
        expect(pageScroll).toBe(scrolled);
    });

    test('a pinned block that grows does not cover the line being read', () => {
        const log = laidOut(null);
        const grow = pinned(80);
        battle.insertTurns(log, [turnOfLines(1, 1, 50)]);
        pageScroll = 300;
        const reading = topOf(log, 'event-40');
        expect(reading).toBe(20);
        pageScroll = 220;
        expect(topOf(log, 'event-40')).toBe(80 + 20);
        const keep = battle.holdReadersPlace(log);
        grow(200);
        aboveTheLog += 120;
        battle.insertTurns(log, [turnOfLines(2, 51, 10)]);
        keep();
        expect(topOf(log, 'event-40')).toBe(200 + 20);
    });

    test('a pinned block that shrinks leaves the lines where they were', () => {
        const log = laidOut(null);
        const resize = pinned(200);
        battle.insertTurns(log, [turnOfLines(1, 1, 50)]);
        pageScroll = 220;
        const reading = topOf(log, 'event-30');
        expect(reading).toBe(300);
        const keep = battle.holdReadersPlace(log);
        resize(80);
        aboveTheLog -= 120;
        battle.insertTurns(log, [turnOfLines(2, 51, 10)]);
        keep();
        expect(topOf(log, 'event-30')).toBe(reading);
    });

    test('a reader down the log\'s own box is moved once, clear of the block, and then left', () => {
        const log = laidOut(100);
        const resize = pinned(20);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        pageScroll = 50;
        log.scrollTop = 11 * LINE;
        expect(topOf(log, 'event-20')).toBe(50);
        const change = (height, turn, first) => {
            const keep = battle.holdReadersPlace(log);
            aboveTheLog += height - document.querySelector(battle.PINNED_BLOCK)
                .getBoundingClientRect().bottom;
            resize(height);
            battle.insertTurns(log, [turnOfLines(turn, first, 5)]);
            keep();
            return topOf(log, 'event-20');
        };
        // The block comes down over the line, and pushes the log clear of it.
        expect(change(150, 2, 31)).toBe(180);
        // It goes, and comes back, with the reader where they were left.
        expect(change(20, 3, 36)).toBe(180);
        expect(change(150, 4, 41)).toBe(180);
        // Scrolled since, they are on what their screen now begins with: the
        // line they were on before goes behind the block, and this one not.
        log.scrollTop += 2 * LINE;
        pageScroll += 20;
        expect(topOf(log, 'event-18')).toBe(160);
        expect(change(250, 5, 46)).toBeLessThan(250);
        expect(topOf(log, 'event-18')).toBeGreaterThanOrEqual(250);
    });

    test('a block not yet at the window\'s top covers only what it will once it is', () => {
        const log = laidOut(100);
        const resize = pinned(20, 'sticky', 60);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        pageScroll = 30;
        log.scrollTop = 11 * LINE;
        const reading = topOf(log, 'event-20');
        expect(reading).toBe(70);
        const keep = battle.holdReadersPlace(log);
        // Where it stands it ends at 90, over the line; the page then moves
        // to hold the line, which takes the block up to end at 60.
        resize(60);
        aboveTheLog += 40;
        battle.insertTurns(log, [turnOfLines(2, 31, 5)]);
        keep();
        expect(topOf(log, 'event-20')).toBe(reading);
        expect(log.getBoundingClientRect().top).toBeGreaterThanOrEqual(60);
    });

    test('a line the log\'s edge cuts is moved no further than the log, the next time too', () => {
        const log = laidOut(100);
        const resize = pinned(20);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        pageScroll = 50;
        log.scrollTop = 11 * LINE + LINE / 2;
        const cut = () => topOf(log, 'event-20') - log.getBoundingClientRect().top;
        expect(cut()).toBe(-LINE / 2);
        // The second finds them where the first left them, on the same line.
        [[150, 2, 31], [250, 3, 36]].forEach(([height, turn, first]) => {
            const keep = battle.holdReadersPlace(log);
            aboveTheLog += height - document.querySelector(battle.PINNED_BLOCK)
                .getBoundingClientRect().bottom;
            resize(height);
            battle.insertTurns(log, [turnOfLines(turn, first, 5)]);
            keep();
            expect(log.getBoundingClientRect().top).toBeGreaterThanOrEqual(height);
            expect(cut()).toBe(-LINE / 2);
        });
    });

    // Brought out, it is below the block by the clearance (12px; battle.js
    // CLEARANCE). In the last the block stops short of it, and it stays.
    test.each([[50, 150, 150 + 12], [0, 150, 230], [50, 45, 50]])(
        'a reader at the log\'s top, the page scrolled %i, the block grown to %i, has it at %i',
        (scrolled, tall, top) => {
            const log = laidOut(100);
            const resize = pinned(20);
            battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
            pageScroll = scrolled;
            const keep = battle.holdReadersPlace(log);
            resize(tall);
            aboveTheLog += tall - 20;
            battle.insertTurns(log, [turnOfLines(2, 31, 5)]);
            keep();
            expect(log.scrollTop).toBe(0);
            expect(log.getBoundingClientRect().top).toBe(top);
        }
    );

    /**
     * The map's panel in a row with the log (_arena.html), its board 130 tall
     * from top to foot: beside the log, sticking, down to the foot of both; or
     * above it in one column, going off with the page. It answers the board.
     */
    function boardWith(log, { position = 'sticky' } = {}) {
        const row = document.createElement('div');
        row.className = 'battle-layout';
        row.innerHTML = `<div class="battle-arena-panel" style="position: ${position}">`
            + '<svg id="battle-arena"></svg></div><div class="battle-log-panel"></div>';
        document.body.append(row);
        row.lastElementChild.append(log);
        const [panel, board] = [row.firstElementChild, row.querySelector('#battle-arena')];
        const logBox = () => log.getBoundingClientRect();
        const foot = () => (position === 'sticky' ? logBox().bottom : logBox().top);
        row.getBoundingClientRect = () => span(0, logBox().bottom);
        row.lastElementChild.getBoundingClientRect = () => span(logBox().top, logBox().height);
        [panel, board].forEach((part) => {
            part.getBoundingClientRect = () => span(foot() - 130, 130);
        });
        return board;
    }

    // The log is 100 tall, and the board 130 from its top to the foot of the
    // row they share: it can begin no lower than 30 above the log, which is at
    // 90 before the block changes.
    test.each([
        ['is brought out as the block covers it', 20, 70, 50, 70 + 12 + 30],
        ['stays put while the block stops short of it', 20, 55, 35, 90],
        ['is not nudged by a change above it, the block as it was', 55, 55, 15, 90],
        // By as much as the block grew, and no more.
        ['is covered no further, where it was already, as the heading comes out', 70, 100, 30, 120],
    ])('the board beside a reader at the log\'s top %s', (_what, was, now, pushed, top) => {
        const log = laidOut(100);
        const board = boardWith(log);
        const resize = pinned(was);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        pageScroll = 10;
        expect(board.getBoundingClientRect().top).toBe(60);
        const keep = battle.holdReadersPlace(log);
        resize(now);
        aboveTheLog += pushed;
        battle.insertTurns(log, [turnOfLines(2, 31, 5)]);
        keep();
        expect(log.getBoundingClientRect().top).toBe(top);
        expect(board.getBoundingClientRect().top - now)
            .toBeGreaterThanOrEqual(Math.min(0, 60 - was));
    });

    // Neither is brought out: the log is at 90, and a block ending above that
    // leaves its heading in sight. A board at 60 would have to move.
    test.each([
        ['covered already goes further behind the block', 'sticky', 70, 85],
        ['above the log in one column does not count', 'static', 20, 70],
    ])('a board %s, and the log\'s top stays put', (_what, position, was, now) => {
        const log = laidOut(100);
        boardWith(log, { position });
        const resize = pinned(was);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        pageScroll = 10;
        const keep = battle.holdReadersPlace(log);
        resize(now);
        aboveTheLog += now - was;
        battle.insertTurns(log, [turnOfLines(2, 31, 5)]);
        keep();
        expect(log.getBoundingClientRect().top).toBe(90);
    });

    test('a reader down the log is brought out with room for its heading, and no more', () => {
        const log = laidOut(100);
        const headingTall = 20;
        const panel = document.createElement('div');
        document.body.append(panel);
        panel.append(log);
        panel.getBoundingClientRect = () => span(
            log.getBoundingClientRect().top - headingTall, headingTall + 100
        );
        const resize = pinned(20);
        battle.insertTurns(log, [turnOfLines(1, 1, 30)]);
        pageScroll = 50;
        log.scrollTop = 11 * LINE;
        expect(topOf(log, 'event-20')).toBe(50);
        const keep = battle.holdReadersPlace(log);
        resize(150);
        aboveTheLog += 130;
        battle.insertTurns(log, [turnOfLines(2, 31, 5)]);
        keep();
        expect(topOf(log, 'event-20')).toBe(150 + headingTall);
    });

    test('a reader of the turn so far keeps their place in the saved turn', () => {
        const log = laidOut(100);
        const soFar = turnSoFarFragment('Turn 2 so far', Array(20).fill('line'), 2);
        battle.insertTurns(log, [turnOfLines(1, 1, 5)]);
        battle.renderTurnSoFar(log, soFar);
        log.scrollTop = 200;
        const keep = battle.holdReadersPlace(log);
        battle.insertTurns(log, [turnOfLines(2, 6, 32)]);
        battle.renderTurnSoFar(log, '');
        keep();
        // The 12 lines the turn went on to play are above the 20 it had.
        expect(log.scrollTop).toBe(200 + 12 * LINE);
    });

    test('a log emptied under its reader is left where it lands', () => {
        const log = laidOut(null);
        battle.renderTurnSoFar(
            log, turnSoFarFragment('Turn 1 so far', Array(40).fill('line'), 1)
        );
        pageScroll = 300;
        const keep = battle.holdReadersPlace(log);
        battle.renderTurnSoFar(log, '');
        expect(keep).not.toThrow();
        expect(pageScroll).toBe(300);
    });
});

describe('turnSoFarChanged', () => {
    const shown = turnSoFarFragment('Turn 1 so far', ['A runs']);

    test('the same section, whitespace aside, is no change', () => {
        expect(battle.turnSoFarChanged(battle.turnSoFarKey(shown), `\n  ${shown}  \n`))
            .toBe(false);
    });

    test('another section, or one arriving or going, is a change', () => {
        const key = battle.turnSoFarKey(shown);
        expect(battle.turnSoFarChanged(key, turnSoFarFragment('Turn 1 so far', ['B decides'])))
            .toBe(true);
        expect(battle.turnSoFarChanged(key, '')).toBe(true);
        expect(battle.turnSoFarChanged('', shown)).toBe(true);
        expect(battle.turnSoFarChanged('', '')).toBe(false);
    });

    test('an answer without the key is no change', () => {
        expect(battle.turnSoFarChanged(battle.turnSoFarKey(shown), undefined)).toBe(false);
    });
});

describe('initBattlePage', () => {
    function mountDetailPage(status = 'paused') {
        document.body.innerHTML = `
            <strong id="battle-status">Paused</strong>
            <script id="battle-status-labels" type="application/json">${JSON.stringify(STATUS_CHOICES)}</script>
            <span id="battle-turn">0</span>
            <button id="advance-turn" data-url="/tarmar/battles/1/advance/"></button>
            <!-- Advance and Restart say their requests in the panel's words (#405). -->
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
        `;
        return status;
    }

    test('is a no-op on pages without the battle markup', () => {
        document.body.innerHTML = '<main></main>';
        expect(() => battle.initBattlePage()).not.toThrow();
    });

    test('renders arena and roster from the embedded state on load', () => {
        mountDetailPage();
        battle.initBattlePage();
        expect(document.querySelectorAll('.arena-combatant')).toHaveLength(1);
        expect(document.querySelectorAll('.combatant-card')).toHaveLength(1);
    });

    test('wires an arena inside the container it is given, once (#345)', () => {
        document.body.innerHTML = `
            <main></main>
            <section id="gm-panel-battle" hidden>
                <strong id="battle-status">Paused</strong>
                <span id="battle-turn">0</span>
                <div id="battle-roster"></div>
                <svg id="battle-arena"></svg>
                <div id="battle-log"></div>
                <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            </section>
        `;
        const container = document.getElementById('gm-panel-battle');
        battle.initBattlePage(container);
        expect(container.querySelectorAll('.arena-combatant')).toHaveLength(1);
        expect(container.querySelectorAll('.combatant-card')).toHaveLength(1);
        expect(document.getElementById('battle-arena').dataset.wired).toBe('true');
        // The document-wide pass that runs at load finds the same arena and
        // leaves it alone rather than binding its handlers twice.
        battle.initBattlePage();
        expect(container.querySelectorAll('.combatant-card')).toHaveLength(1);
    });

    test('advance click posts, appends events, re-renders, updates status', async () => {
        mountDetailPage();
        battle.initBattlePage();
        const newView = sampleState([
            sampleCombatant({
                pools: [
                    { key: 'fatigue', label: 'fatigue', current: 12, maximum: 40 },
                    { key: 'body', label: 'body', current: 27, maximum: 27 },
                ],
            }),
        ]);
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'finished',
                turn: 1,
                view: newView,
                events: [
                    { turn: 1, phase: 1, sequence: 1, event_type: 'phase', payload: {}, message: 'Phase 1: Initiative' },
                ],
                turns_html: [turnFragment(1, [{ sequence: 1, text: 'Phase 1: Initiative' }])],
            }),
        });
        require('../api.js');
        const applied = [];
        document.addEventListener('battle-applied', (event) => applied.push(event.detail));

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(global.fetch).toHaveBeenCalledWith(
            '/tarmar/battles/1/advance/', expect.objectContaining({ method: 'POST' })
        );
        // Announced, so the GM chat's Characters tab refetches (#750, #751).
        expect(applied).toEqual([{ status: 'finished' }]);
        expect(document.querySelector('.turn-group[data-turn="1"]')).not.toBeNull();
        expect(document.getElementById('battle-status').textContent).toBe('Finished');
        expect(document.getElementById('battle-turn').textContent).toBe('1');
        expect(document.getElementById('advance-turn').disabled).toBe(true);
        expect(document.querySelector('.combatant-card').textContent)
            .toContain('fatigue 12/40');
    });

    test('the result appears as the battle ends and goes with a restart (#366)', async () => {
        mountDetailPage();
        document.body.insertAdjacentHTML('beforeend', `
            <div id="battle-result" hidden></div>
            <p id="battle-players-lede">1 of 2 wait for a person.</p>
            <div id="restart-group" data-confirming="false">
                <button id="restart-battle" data-url="/tarmar/battles/1/restart/"></button>
                <button id="restart-confirm"></button>
                <button id="restart-cancel"></button>
            </div>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `);
        battle.initBattlePage();
        const result = document.getElementById('battle-result');
        const lede = document.getElementById('battle-players-lede');
        const fallen = sampleCombatant({ combatant_id: 2, alive: false });
        const answer = async (status, resultHtml, pressed = 'advance-turn') => {
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    status,
                    turn: 1,
                    view: sampleState([sampleCombatant(), fallen]),
                    events: [],
                    advance: { label: 'Advance turn', enabled: true, waiting_on: '' },
                    result_html: resultHtml,
                }),
            });
            document.getElementById(pressed).click();
            await new Promise((resolve) => { setTimeout(resolve, 0); });
        };
        require('../api.js');

        await answer('paused', '');
        expect([result.hidden, lede.hidden]).toEqual([true, false]);
        expect(document.querySelectorAll('.arena-combatant')).toHaveLength(1);

        await answer('finished', '<p>Doris wins.</p>');
        expect([result.hidden, lede.hidden]).toEqual([false, true]);
        expect(result.textContent).toBe('Doris wins.');
        expect(document.querySelectorAll('.arena-combatant')).toHaveLength(2);

        await answer('setup', '', 'restart-confirm');
        expect([result.hidden, lede.hidden]).toEqual([true, false]);
        expect(result.textContent).toBe('');
    });

    test('a finished battle opens with its dead on the board (#366)', () => {
        mountDetailPage();
        document.getElementById('battle-status').textContent = 'Finished';
        document.getElementById('battle-view').textContent = JSON.stringify(
            sampleState([sampleCombatant({ alive: false })])
        );
        battle.initBattlePage();
        expect(document.querySelector('.arena-state').textContent).toBe('Dead');
    });

    test('an applied answer swaps the turn so far for the saved turn (#330)', async () => {
        mountDetailPage();
        const log = document.getElementById('battle-log');
        log.innerHTML = turnSoFarFragment('Turn 1 so far', ['A runs 7 hexes']);
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused',
                turn: 1,
                view: sampleState([sampleCombatant()]),
                events: [],
                turns_html: [turnFragment(1, [{ sequence: 4, text: 'A runs 7 hexes' }])],
                turn_so_far_html: '',
            }),
        });
        require('../api.js');

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(log.querySelector('#battle-turn-so-far')).toBeNull();
        expect(log.querySelectorAll('.battle-event')).toHaveLength(1);
        expect(log.querySelector('.turn-group[data-turn="1"] #event-4')).not.toBeNull();
    });

    test('advance failure surfaces the server detail and re-enables the button', async () => {
        mountDetailPage();
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: false,
            status: 500,
            json: async () => ({ error: 'RuntimeError: state_json missing footprint' }),
        });
        require('../api.js');
        global.uiNotify = jest.fn();

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(global.uiNotify).toHaveBeenCalledWith(
            'turn_panel.action_failed turn_panel.advancing HTTP 500: RuntimeError: state_json missing footprint'
        );
        expect(document.getElementById('advance-turn').disabled).toBe(false);
    });

    test('a stale-pools refusal shows the notice and the control without a reload (#842)', async () => {
        mountDetailPage();
        document.body.insertAdjacentHTML('beforeend', '<div id="battle-stale-slot"></div>');
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: false,
            status: 409,
            json: async () => ({
                error: "Aldwin: the record's pools have changed",
                advance: { label: 'Pools changed on the records', enabled: false },
                stale_html: staleNotice(ALDWIN_STALE, 'a-token', '/tarmar/battles/1/advance/'),
            }),
        });
        require('../api.js');
        global.uiNotify = jest.fn();

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(document.getElementById('battle-stale-pools').textContent).toContain('Aldwin');
        expect(document.getElementById('resnapshot-pools')).not.toBeNull();
        // Back to the page it was pressed on, never the advance endpoint.
        expect(document.querySelector('#battle-stale-slot input[name="next"]').value)
            .toBe(`${window.location.pathname}${window.location.search}`);
        expect(document.getElementById('advance-turn').disabled).toBe(true);
        expect(document.getElementById('advance-turn').textContent).toBe('Pools changed on the records');
        expect(global.uiNotify).not.toHaveBeenCalled();
    });

    test('a response carrying the stale notice shows it, and one without clears it (#842)', async () => {
        mountDetailPage();
        document.body.insertAdjacentHTML('beforeend', '<div id="battle-stale-slot"></div>');
        battle.initBattlePage();
        const respond = (staleHtml) => ({
            ok: true,
            status: 200,
            json: async () => ({
                status: 'awaiting',
                turn: 1,
                view: sampleState([sampleCombatant()]),
                events: [],
                advance: { label: 'Pools changed on the records', enabled: false },
                stale_html: staleHtml,
            }),
        });
        require('../api.js');
        global.fetch = jest.fn().mockResolvedValue(
            respond(staleNotice(ALDWIN_STALE, 'a-token', '/tarmar/battles/1/advance/'))
        );

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(document.getElementById('battle-stale-pools')).not.toBeNull();

        global.fetch = jest.fn().mockResolvedValue(respond(''));
        document.getElementById('advance-turn').disabled = false;
        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(document.getElementById('battle-stale-pools')).toBeNull();
    });

    // A Game Master's ruling panels (#867, #37), as the server renders them:
    // the record in data-record, and a form whose next is the endpoint's path.
    function rulingPanel(panelId, record, line) {
        return `<div id="${panelId}" data-record='${record}'>`
            + `<p class="ruling-line">${line}</p>`
            + '<form><input type="hidden" name="next" value="/tarmar/battles/1/advance/"></form>'
            + '</div>';
    }

    function respondWithRulings(rulingsHtml) {
        return {
            ok: true,
            status: 200,
            json: async () => ({
                status: 'paused',
                turn: 1,
                view: sampleState([sampleCombatant()]),
                events: [],
                rulings: {},
                rulings_html: rulingsHtml,
            }),
        };
    }

    test('an advance repaints the hand-to-hand-by-agreement panel from its record (#867)', async () => {
        mountDetailPage();
        document.body.insertAdjacentHTML(
            'beforeend', rulingPanel('battle-hth-agreement', '{}', 'No pair is marked.')
        );
        battle.initBattlePage();
        require('../api.js');
        global.fetch = jest.fn().mockResolvedValue(respondWithRulings({
            'battle-hth-agreement': rulingPanel(
                'battle-hth-agreement', '{"whole_battle": true}', 'Every pair may agree.'
            ),
        }));

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        const panel = document.getElementById('battle-hth-agreement');
        expect(panel.querySelector('.ruling-line').textContent).toBe('Every pair may agree.');
        // Back to the page the panel is on, never the endpoint that answered.
        expect(panel.querySelector('input[name="next"]').value)
            .toBe(`${window.location.pathname}${window.location.search}`);
    });

    test('a repainted rulings panel is written in the viewer\'s zone (#62)', async () => {
        mountDetailPage();
        document.body.insertAdjacentHTML(
            'beforeend', rulingPanel('battle-magic-bounds', '[]', 'No bound is lifted.')
        );
        battle.initBattlePage();
        require('../api.js');
        global.applyLocalTimes = jest.fn();
        const lifted = '[{"bound": "channel", "combatant_id": 1}]';
        global.fetch = jest.fn().mockResolvedValue(respondWithRulings({
            'battle-magic-bounds': rulingPanel(
                'battle-magic-bounds', lifted, 'Channel lifted for Aldwin.'
            ),
        }));

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        const repainted = document.getElementById('battle-magic-bounds');
        expect(global.applyLocalTimes).toHaveBeenCalledWith(repainted);
        delete global.applyLocalTimes;
    });

    test('an advance repaints the magic-bounds panel, and leaves an unchanged one alone (#37)', async () => {
        mountDetailPage();
        document.body.insertAdjacentHTML(
            'beforeend', rulingPanel('battle-magic-bounds', '[]', 'No bound is lifted.')
        );
        battle.initBattlePage();
        require('../api.js');
        const lifted = '[{"bound": "channel", "combatant_id": 1}]';
        global.fetch = jest.fn().mockResolvedValue(respondWithRulings({
            'battle-magic-bounds': rulingPanel(
                'battle-magic-bounds', lifted, 'Channel lifted for Aldwin.'
            ),
        }));

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        const repainted = document.getElementById('battle-magic-bounds');
        expect(repainted.querySelector('.ruling-line').textContent)
            .toBe('Channel lifted for Aldwin.');

        // The same record again (a fresh render differs only in its CSRF
        // token) is no change: the element on the page stays.
        expect(battle.rulingPanelChanges({
            'battle-magic-bounds': rulingPanel('battle-magic-bounds', lifted, 'Other.'),
        })).toHaveLength(0);
        // Looked up within the scope the page was wired with, as the arena is.
        const elsewhere = document.createElement('section');
        expect(battle.repaintRulings({ 'battle-magic-bounds': '' }, '/here', elsewhere))
            .toBe(0);
        expect(document.getElementById('battle-magic-bounds')).not.toBeNull();
        expect(battle.repaintRulings({ 'battle-magic-bounds': '' }, '/here')).toBe(1);
        expect(document.getElementById('battle-magic-bounds')).toBeNull();
    });

    test('an open (?) on a repainted panel stays open, and keeps the focus (tarmar-studio #335)', async () => {
        const withHelp = (record, line) => rulingPanel('battle-hth-agreement', record, line)
            .replace('</div>', '<details class="help" data-help="hth_agreement">'
                + '<summary aria-label="Help for Hand-to-hand">?</summary>'
                + '<div class="help-body">A Game Master\'s tool.</div></details></div>');
        mountDetailPage();
        document.body.insertAdjacentHTML('beforeend', withHelp('[]', 'No pair is marked.'));
        battle.initBattlePage();
        require('../api.js');
        const opened = document.querySelector('#battle-hth-agreement details.help');
        opened.open = true;
        opened.querySelector('summary').focus();
        // A Game Master marks a pair: the record changes and the panel is
        // drawn again from the server's rendering, its help shut.
        global.fetch = jest.fn().mockResolvedValue(respondWithRulings({
            'battle-hth-agreement': withHelp('[[1, 2]]', 'Aldwin and Mira may close.'),
        }));

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        const repainted = document.getElementById('battle-hth-agreement');
        expect(repainted.querySelector('.ruling-line').textContent)
            .toBe('Aldwin and Mira may close.');
        const help = repainted.querySelector('details.help');
        expect(help).not.toBe(opened);
        expect(help.open).toBe(true);
        expect(document.activeElement).toBe(help.querySelector('summary'));
    });

    test('an advance repaints the working-grants panel when what it draws changes (tarmar-studio #208)', async () => {
        mountDetailPage();
        // The record the server keys the panel by: the grants, and each
        // one's line and whether it waits on Channel.
        const waiting = '{"lines": [["Figment granted to Mage", "waits on Channel"]]}';
        const lifted = '{"lines": [["Figment granted to Mage", ""]]}';
        document.body.insertAdjacentHTML(
            'beforeend', rulingPanel('battle-working-grants', waiting, 'It waits on Channel.')
        );
        battle.initBattlePage();
        require('../api.js');
        // The same grant, Channel since lifted for the figure: no grant
        // changed, and the panel is drawn again all the same.
        global.fetch = jest.fn().mockResolvedValue(respondWithRulings({
            'battle-working-grants': rulingPanel(
                'battle-working-grants', lifted, 'Figment granted to Mage.'
            ),
        }));

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        const repainted = document.getElementById('battle-working-grants');
        expect(repainted.querySelector('.ruling-line').textContent)
            .toBe('Figment granted to Mage.');
        // The grant and withdraw forms come back to this page.
        expect(repainted.querySelector('input[name="next"]').value)
            .toBe(`${window.location.pathname}${window.location.search}`);
        // Drawn the same again, the element on the page stays.
        expect(battle.rulingPanelChanges({
            'battle-working-grants': rulingPanel('battle-working-grants', lifted, 'Other.'),
        })).toHaveLength(0);
        // A battle that no longer shows the panel loses it.
        expect(battle.repaintRulings({ 'battle-working-grants': '' }, '/here')).toBe(1);
        expect(document.getElementById('battle-working-grants')).toBeNull();
    });

    // The answer to a refused form is drawn at the endpoint's address, which
    // takes only a post: what is repainted on it comes back to the battle's
    // own page, which the turn panel carries (tarmar-studio #573).
    test('on a page answering a refused form, what is repainted comes back to its own address', async () => {
        const own = '/tarmar/battles/1/?expedition=4';
        mountDetailPage();
        document.body.insertAdjacentHTML('beforeend', `
            <div id="turn-panel" data-page-url="${own}"></div>
            <div id="battle-stale-slot"></div><div id="battle-surrender"></div>
            ${rulingPanel('battle-hth-agreement', '[]', 'No pair is marked.')}`);
        battle.initBattlePage();
        require('../api.js');
        const answer = respondWithRulings({
            'battle-hth-agreement': rulingPanel('battle-hth-agreement', '[[1, 2]]', 'They may close.'),
        });
        const data = await answer.json();
        global.fetch = jest.fn().mockResolvedValue({
            ...answer,
            json: async () => ({
                ...data,
                stale_html: staleNotice(ALDWIN_STALE, 'a-token', '/tarmar/battles/1/advance/'),
                surrender_html: `<form data-combatant="1" data-confirm="Give up?">
                    <input type="hidden" name="next" value="/tarmar/battles/1/advance/"></form>`,
            }),
        });

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        for (const part of ['battle-hth-agreement', 'battle-stale-slot', 'battle-surrender']) {
            const next = document.querySelector(`#${part} input[name="next"]`);
            expect([part, next.value]).toEqual([part, own]);
        }
    });

    describe('the Surrender buttons (tarmar-studio #411)', () => {
        const button = (combatant, question) => `<form class="battle-surrender-form"
            action="/surrender/${combatant}/" data-combatant="${combatant}"
            data-confirm="${question}"><input type="hidden" name="next" value="/state/">
            <button type="submit">Surrender</button></form>`;
        const seat = (combatant, question) => ({
            combatant_id: combatant, surrender: question ? { question } : null,
        });
        const inTheBar = () => document.querySelector('#battle-surrender form');
        const onTheRow = () => document.querySelector('.control-combatant form');

        beforeEach(() => {
            document.body.innerHTML = `<main><div id="battle-surrender"></div>
                <div class="control-combatant">${button(7, 'Give up?')}</div></main>`;
        });

        const repaint = (html, seats) => {
            battle.repaintSurrender(html, seats, '/battles/3/', document);
        };

        test('the command bar\'s comes, stays while it is the same, changes and goes', () => {
            repaint(button(7, 'Give up?'), [seat(7, 'Give up?')]);
            const first = inTheBar();
            // It returns to this page, not to the address the state came from.
            expect(first.elements.next.value).toBe('/battles/3/');

            // The same figure and question: the nodes under the pointer stay.
            repaint(button(7, 'Give up?'), [seat(7, 'Give up?')]);
            expect(inTheBar()).toBe(first);

            repaint(button(7, 'That ends it?'), [seat(7, 'That ends it?')]);
            expect(inTheBar()).not.toBe(first);
            expect(inTheBar().dataset.confirm).toBe('That ends it?');

            repaint('', [seat(7, null)]);
            expect(inTheBar()).toBeNull();
        });

        test('a row\'s hides once its figure may not, and asks the question of now', () => {
            repaint('', [seat(7, 'That ends it?')]);
            expect(onTheRow().hidden).toBe(false);
            expect(onTheRow().dataset.confirm).toBe('That ends it?');
            repaint('', [seat(7, null)]);
            expect(onTheRow().hidden).toBe(true);
            repaint('', []);
            expect(onTheRow().hidden).toBe(true);
        });

        test('a response that says nothing of it leaves the bar\'s button', () => {
            repaint(button(7, 'Give up?'), [seat(7, 'Give up?')]);
            repaint(undefined, [seat(7, 'Give up?')]);
            expect(inTheBar()).not.toBeNull();
        });

        test('a page with no place for it is left alone', () => {
            document.body.innerHTML = '<main></main>';
            expect(() => repaint(button(7, 'Give up?'), [seat(7, 'Give up?')])).not.toThrow();
        });
    });

    test('the chip takes its label from the page, not from battle.js', async () => {
        // #338 item 20: battle.js used to restate Battle.STATUS_CHOICES.
        mountDetailPage();
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            status: 200,
            json: async () => ({
                status: 'awaiting', turn: 1, view: sampleState([sampleCombatant()]), events: [],
            }),
        });
        require('../api.js');

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(document.getElementById('battle-status').textContent).toBe('Awaiting players');
    });

    test('an HTML error page leaves just the status in the notice', async () => {
        mountDetailPage();
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: false,
            status: 502,
            json: async () => { throw new SyntaxError('Unexpected token <'); },
        });
        require('../api.js');
        global.uiNotify = jest.fn();

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(global.uiNotify).toHaveBeenCalledWith('turn_panel.action_failed turn_panel.advancing HTTP 502');
    });

    test('an accepted advance with an unreadable body is still reported as a failure', async () => {
        // #338 item 1: the poster now goes through postJson, which forgives an
        // unreadable body; the page must not treat that as a turn to render.
        mountDetailPage();
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            status: 200,
            json: async () => { throw new SyntaxError('Unexpected end of JSON input'); },
        });
        require('../api.js');
        global.uiNotify = jest.fn();

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(global.uiNotify).toHaveBeenCalledWith(
            'turn_panel.action_failed turn_panel.advancing Unexpected end of JSON input'
        );
        expect(document.getElementById('advance-turn').disabled).toBe(false);
    });
});

describe('inline rename', () => {
    function rosterWithOptions(onRenamed) {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        const state = sampleState([
            sampleCombatant({ name: 'Kestra Duskmere' }),
        ]);
        const options = {
            url: '/tarmar/battles/1/rename/',
            csrf: 'tok',
            onRenamed: onRenamed || jest.fn(),
        };
        battle.renderRoster(roster, state, options);
        return { roster, state, options };
    }

    test('names are plain text without rename options', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(roster, sampleState([sampleCombatant()]));
        expect(roster.querySelector('.combatant-name')).toBeNull();
    });

    test('a figure the server says this viewer may not rename is plain text (#762)', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        const state = sampleState([sampleCombatant({ combatant_id: 1 })]);
        const options = { url: '/tarmar/battles/1/rename/', csrf: 'tok', onRenamed: jest.fn() };
        battle.renderRoster(roster, state, options, { 1: { can_rename: false } });
        expect(roster.querySelector('.combatant-name')).toBeNull();
        battle.renderRoster(roster, state, options, { 1: { can_rename: true } });
        expect(roster.querySelector('.combatant-name')).not.toBeNull();
    });

    test('clicking the name swaps in an input holding the full name', () => {
        const { roster } = rosterWithOptions();
        roster.querySelector('.combatant-name').click();
        const input = roster.querySelector('.combatant-rename-input');
        expect(input).not.toBeNull();
        expect(input.value).toBe('Kestra Duskmere');
    });

    test('Enter saves through the endpoint and hands the payload to onRenamed', async () => {
        const onRenamed = jest.fn();
        const { roster } = rosterWithOptions(onRenamed);
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({ success: true, name: 'Renamed Hero', view: sampleState([]) }),
        });
        require('../api.js');

        roster.querySelector('.combatant-name').click();
        const input = roster.querySelector('.combatant-rename-input');
        input.value = 'Renamed Hero';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        await flush();

        expect(global.fetch).toHaveBeenCalledWith(
            '/tarmar/battles/1/rename/',
            expect.objectContaining({
                method: 'POST',
                body: JSON.stringify({ combatant_id: 1, name: 'Renamed Hero' }),
            })
        );
        expect(onRenamed).toHaveBeenCalledWith(
            expect.objectContaining({ success: true, name: 'Renamed Hero' })
        );
    });

    test('Escape cancels the edit without saving', () => {
        const { roster, options } = rosterWithOptions();
        global.fetch = jest.fn();

        roster.querySelector('.combatant-name').click();
        const input = roster.querySelector('.combatant-rename-input');
        input.value = 'Discarded Draft';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));

        expect(global.fetch).not.toHaveBeenCalled();
        expect(options.onRenamed).not.toHaveBeenCalled();
        expect(roster.querySelector('.combatant-rename-input')).toBeNull();
        expect(roster.querySelector('.combatant-name').textContent)
            .toBe('Kestra Duskmere');
    });

    test('an unchanged or blank name never posts', () => {
        const { roster } = rosterWithOptions();
        global.fetch = jest.fn();

        roster.querySelector('.combatant-name').click();
        const input = roster.querySelector('.combatant-rename-input');
        input.value = '   ';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));

        expect(global.fetch).not.toHaveBeenCalled();
        expect(roster.querySelector('.combatant-name').textContent)
            .toBe('Kestra Duskmere');
    });

    test('a server rejection shows a persistent inline error and reverts', async () => {
        const { roster, options } = rosterWithOptions();
        global.fetch = jest.fn().mockResolvedValue({
            ok: false,
            json: async () => ({
                success: false,
                error: 'Another combatant already has that name',
            }),
        });
        require('../api.js');

        roster.querySelector('.combatant-name').click();
        const input = roster.querySelector('.combatant-rename-input');
        input.value = 'Taken Name';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        await flush();

        const error = roster.querySelector('.autosave-error');
        expect(error).not.toBeNull();
        expect(error.textContent).toContain('already has that name');
        expect(options.onRenamed).not.toHaveBeenCalled();
        expect(roster.querySelector('.combatant-name').textContent)
            .toBe('Kestra Duskmere');
    });

    describe('a rename being typed when the roster is drawn again (issue #16)', () => {
        function startTyping(roster, typed) {
            roster.querySelector('.combatant-name').click();
            const input = roster.querySelector('.combatant-rename-input');
            input.value = typed;
            input.setSelectionRange(2, 4);
            return input;
        }

        test('goes on in the redrawn card with the text, focus and caret', () => {
            const { roster, state, options } = rosterWithOptions();
            global.fetch = jest.fn();
            const typed = startTyping(roster, 'Kestra the Grey');

            // A poll brings another seat's move: the roster is drawn again.
            battle.renderRoster(roster, state, options);
            // The browser blurs a focused field it removes; that blur saved
            // the half-typed name.
            typed.dispatchEvent(new FocusEvent('blur'));

            const input = roster.querySelector('.combatant-rename-input');
            expect(input).not.toBe(typed);
            expect(input.value).toBe('Kestra the Grey');
            expect(document.activeElement).toBe(input);
            expect([input.selectionStart, input.selectionEnd]).toEqual([2, 4]);
            expect(global.fetch).not.toHaveBeenCalled();
            expect(options.onRenamed).not.toHaveBeenCalled();
        });

        test('a rename already saving is not opened again', () => {
            const { roster, state, options } = rosterWithOptions();
            global.fetch = jest.fn(() => new Promise(() => {}));
            require('../api.js');
            const typed = startTyping(roster, 'Kestra the Grey');
            typed.blur();
            expect(global.fetch).toHaveBeenCalledTimes(1);

            battle.renderRoster(roster, state, options);

            expect(roster.querySelector('.combatant-rename-input')).toBeNull();
            expect(roster.querySelector('.combatant-name').textContent).toBe('Kestra Duskmere');
        });

        test('a figure no longer this viewer\'s to rename shows what was typed', () => {
            const { roster, state, options } = rosterWithOptions();
            global.fetch = jest.fn();
            startTyping(roster, 'Kestra the Grey');

            battle.renderRoster(roster, state, options, { 1: { can_rename: false } });

            expect(roster.querySelector('.combatant-rename-input')).toBeNull();
            expect(roster.querySelector('.autosave-error').textContent).toContain('Kestra the Grey');
            expect(global.fetch).not.toHaveBeenCalled();
            // The next poll's redraw keeps it, now that it is roster state.
            battle.renderRoster(roster, state, options, { 1: { can_rename: false } });
            const kept = roster.querySelector('[data-combatant="1"] .roster-rename-note');
            expect(kept.textContent).toContain('can no longer be renamed');
            expect(kept.textContent).toContain('Kestra the Grey');
            expect(kept.hasAttribute('role')).toBe(false);
        });

        test('a figure renamed meanwhile says so by the field; the draft stays', () => {
            const { roster, state, options } = rosterWithOptions();
            global.fetch = jest.fn();
            startTyping(roster, 'Kestra the Grey');
            const renamed = sampleState([sampleCombatant({ name: 'Kestra of the Pass' })]);

            battle.renderRoster(roster, renamed, options);

            expect(roster.querySelector('.combatant-rename-input').value).toBe('Kestra the Grey');
            const note = roster.querySelector('.rename-changed-note');
            expect(note.textContent).toBe('Renamed meanwhile to "Kestra of the Pass".');
            expect(note.getAttribute('role')).toBe('status');

            battle.renderRoster(roster, renamed, options);
            expect(roster.querySelector('.rename-changed-note').hasAttribute('role')).toBe(false);
            expect(roster.querySelector('.combatant-rename-input').value).toBe('Kestra the Grey');

            // Escape ends the edit, and the note with it.
            roster.querySelector('.combatant-rename-input')
                .dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
            expect(roster.querySelector('.rename-changed-note')).toBeNull();
            expect(global.fetch).not.toHaveBeenCalled();
        });

        test('a figure gone from the fight leaves the typed name above the roster', () => {
            const { roster, options } = rosterWithOptions();
            global.fetch = jest.fn();
            startTyping(roster, 'Kestra the Grey');
            const without = sampleState([sampleCombatant({ combatant_id: 2, name: 'Bran' })]);

            battle.renderRoster(roster, without, options);
            battle.renderRoster(roster, without, options);

            const block = roster.querySelector(':scope > .roster-notes');
            expect(block.textContent).toContain('Kestra Duskmere is no longer in this fight');
            expect(block.textContent).toContain('Kestra the Grey');
            expect(global.fetch).not.toHaveBeenCalled();
        });

        test('a refusal that answers after a redraw is shown on the card now drawn, and stays', async () => {
            const { roster, state, options } = rosterWithOptions();
            let answer;
            global.fetch = jest.fn(() => new Promise((resolve) => { answer = resolve; }));
            require('../api.js');
            const typed = startTyping(roster, 'Taken Name');
            typed.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
            battle.renderRoster(roster, state, options);

            answer({ ok: false, json: async () => ({ success: false, error: 'Another combatant already has that name' }) });
            await flush();

            const note = () => roster.querySelector('[data-combatant="1"] .roster-rename-note');
            expect(note().textContent).toContain('already has that name');
            expect(note().textContent).toContain('Taken Name');
            battle.renderRoster(roster, state, options);
            expect(note().textContent).toContain('already has that name');
        });

        test('Dismiss takes a note away and leaves the focus on the roster', () => {
            const { roster, state, options } = rosterWithOptions();
            global.fetch = jest.fn();
            startTyping(roster, 'Kestra the Grey');
            battle.renderRoster(roster, state, options, { 1: { can_rename: false } });

            roster.querySelector('.roster-note-dismiss').click();

            expect(roster.querySelector('.roster-rename-note')).toBeNull();
            expect(document.activeElement).toBe(roster);
            battle.renderRoster(roster, state, options, { 1: { can_rename: false } });
            expect(roster.querySelector('.roster-rename-note')).toBeNull();
        });

        test('Dismiss moves the focus to the next note\'s Dismiss', () => {
            document.body.innerHTML = '<div id="roster"></div>';
            const roster = document.getElementById('roster');
            const state = sampleState([
                sampleCombatant({ combatant_id: 1, name: 'Kestra' }),
                sampleCombatant({ combatant_id: 2, name: 'Bran' }),
            ]);
            const options = { url: '/tarmar/battles/1/rename/', csrf: 'tok', onRenamed: jest.fn() };
            const locked = { 1: { can_rename: false }, 2: { can_rename: false } };
            battle.renderRoster(roster, state, options);
            [1, 2].forEach((id) => {
                roster.querySelector(`[data-combatant="${id}"] .combatant-name`).click();
                roster.querySelector('.combatant-rename-input').value = `typed ${id}`;
                battle.renderRoster(roster, state, options, locked);
                battle.renderRoster(roster, state, options);
            });
            expect(roster.querySelectorAll('.roster-note-dismiss')).toHaveLength(2);

            roster.querySelectorAll('.roster-note-dismiss')[0].click();

            expect(document.activeElement).toBe(roster.querySelector('.roster-note-dismiss'));
        });

        test('renaming the figure again clears its note', () => {
            const { roster, state, options } = rosterWithOptions();
            global.fetch = jest.fn();
            startTyping(roster, 'Kestra the Grey');
            battle.renderRoster(roster, state, options, { 1: { can_rename: false } });
            battle.renderRoster(roster, state, options);

            roster.querySelector('.combatant-name').click();

            expect(roster.querySelector('.roster-rename-note')).toBeNull();
        });
    });

    describe('the keyboard focus through a redraw (issue #16 review)', () => {
        const DETAIL = { groups: [{ label: 'Attributes', rows: [{ label: 'STR', value: '13', note: '' }] }] };

        function roster2() {
            document.body.innerHTML = '<input id="elsewhere"><div id="roster"></div>';
            const roster = document.getElementById('roster');
            const state = sampleState([
                sampleCombatant({ combatant_id: 1, name: 'Kestra', detail: DETAIL }),
                sampleCombatant({ combatant_id: 2, name: 'Bran' }),
            ]);
            const options = { url: '/tarmar/battles/1/rename/', csrf: 'tok', onRenamed: jest.fn() };
            battle.renderRoster(roster, state, options);
            return { roster, state, options };
        }

        function redrawKeeps(selector, seatMap) {
            const { roster, state, options } = roster2();
            battle.renderRoster(roster, state, options, seatMap, undefined, PANEL_WORDS);
            const before = roster.querySelector(selector);
            before.focus();
            expect(document.activeElement).toBe(before);

            battle.renderRoster(roster, state, options, seatMap, undefined, PANEL_WORDS);

            const after = roster.querySelector(selector);
            expect(after).not.toBe(before);
            expect(document.activeElement).toBe(after);
        }

        test('a figure\'s name keeps it', () => {
            redrawKeeps('[data-combatant="2"] .combatant-name');
        });

        test('the attributes summary keeps it', () => {
            redrawKeeps('[data-combatant="1"] .combatant-detail summary');
        });

        test('a seat hand-off keeps it', () => {
            redrawKeeps('[data-combatant="1"] .seat-hand-off', { 1: { take_seat_url: '/tarmar/battles/1/seat/take/' } });
        });

        test('a fatal-roll link keeps it', () => {
            document.body.innerHTML = '<div id="roster"></div>';
            const roster = document.getElementById('roster');
            const state = sampleState([
                sampleCombatant({ combatant_id: 1, alive: false, conscious: false, fatal_chain: [7, 9] }),
            ]);
            battle.renderRoster(roster, state);
            roster.querySelectorAll('.fatal-chain a')[1].focus();

            battle.renderRoster(roster, state);

            expect(document.activeElement).toBe(roster.querySelectorAll('.fatal-chain a')[1]);
        });

        test('a note\'s Dismiss keeps it', () => {
            const { roster, state, options } = roster2();
            roster.querySelector('[data-combatant="1"] .combatant-name').click();
            roster.querySelector('.combatant-rename-input').value = 'typed';
            battle.renderRoster(roster, state, options, { 1: { can_rename: false } });
            const dismiss = roster.querySelector('.roster-note-dismiss');
            dismiss.focus();

            battle.renderRoster(roster, state, options);

            expect(roster.querySelector('.roster-note-dismiss')).not.toBe(dismiss);
            expect(document.activeElement).toBe(roster.querySelector('.roster-note-dismiss'));
        });

        test('a note painted for a refusal leaves the focus on the Dismiss it had', async () => {
            const { roster, state, options } = roster2();
            roster.querySelector('[data-combatant="1"] .combatant-name').click();
            roster.querySelector('.combatant-rename-input').value = 'typed';
            battle.renderRoster(roster, state, options, { 1: { can_rename: false } });
            global.fetch = jest.fn().mockResolvedValue({
                ok: false, json: async () => ({ success: false, error: 'Another combatant already has that name' }),
            });
            require('../api.js');
            roster.querySelector('[data-combatant="2"] .combatant-name').click();
            const input = roster.querySelector('.combatant-rename-input');
            input.value = 'Kestra';
            input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
            roster.querySelector('[data-focus-key="note-dismiss-1"]').focus();

            await flush();

            expect(roster.querySelectorAll('.roster-note-dismiss')).toHaveLength(2);
            expect(document.activeElement.dataset.focusKey).toBe('note-dismiss-1');
        });

        test('a control whose figure has gone hands it to the roster', () => {
            const { roster, options } = roster2();
            roster.querySelector('[data-combatant="2"] .combatant-name').focus();

            battle.renderRoster(roster, sampleState([sampleCombatant({ combatant_id: 1, name: 'Kestra' })]), options);

            expect(document.activeElement).toBe(roster);
        });

        test('focus elsewhere on the page is left there', () => {
            const { roster, state, options } = roster2();
            const elsewhere = document.getElementById('elsewhere');
            elsewhere.focus();

            battle.renderRoster(roster, state, options);

            expect(document.activeElement).toBe(elsewhere);
        });
    });

    test('a network failure shows a persistent inline error and reverts', async () => {
        const { roster } = rosterWithOptions();
        global.fetch = jest.fn().mockRejectedValue(new Error('offline'));
        require('../api.js');

        roster.querySelector('.combatant-name').click();
        const input = roster.querySelector('.combatant-rename-input');
        input.value = 'Unreachable';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        await flush();

        expect(roster.querySelector('.autosave-error')).not.toBeNull();
        expect(roster.querySelector('.combatant-name').textContent)
            .toBe('Kestra Duskmere');
    });

    test('initBattlePage wires renames into the arena and roster from server state', async () => {
        document.body.innerHTML = `
            <strong id="battle-status">Paused</strong>
            <span id="battle-turn">0</span>
            <button id="advance-turn" data-url="/tarmar/battles/1/advance/"></button>
            <!-- Advance and Restart say their requests in the panel's words (#405). -->
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
            <div id="battle-roster" data-rename-url="/tarmar/battles/1/rename/"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant({ name: 'Kestra Duskmere' })]))}</script>
        `;
        battle.initBattlePage();
        const renamedView = sampleState([
            sampleCombatant({ name: 'Torin Blackbriar' }),
        ]);
        // The rename answers with the whole battle payload (#340).
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                success: true, name: 'Torin Blackbriar',
                status: 'paused', turn: 0, view: renamedView,
                events: [], turns_html: [], seats: [], pending: null,
            }),
        });
        require('../api.js');

        document.querySelector('.combatant-name').click();
        const input = document.querySelector('.combatant-rename-input');
        input.value = 'Torin Blackbriar';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        await flush();

        expect(document.querySelector('.combatant-name').textContent)
            .toBe('Torin Blackbriar');
        expect(document.querySelector('#battle-arena text').textContent)
            .toBe('Torin Blackbriar');
    });

    test('a rename while the page waits repaints the menu from its answer, and a choice names the new menu (#340)', async () => {
        // A menu that names a figure: its rationale is the server's words.
        const menuNaming = (name, menu) => ({
            combatant_id: 1, turn: 1, menu, display_name: 'Duel 1 Armoured Fighter',
            player: 'playeruser', is_you: true,
            candidates: [{ letter: 'c', rules_letter: 'c', name: 'DODGE', score: 0.9,
                           rationale: `Stay clear of ${name}`, target_id: null,
                           spell_key: '' }],
        });
        const figure = (name) => sampleState([
            sampleCombatant({ combatant_id: 2, name }),
        ]);
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster" data-rename-url="/tarmar/battles/1/rename/"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(figure('Kestra Duskmere'))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-status-labels" type="application/json">${JSON.stringify(STATUS_CHOICES)}</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(menuNaming('Kestra Duskmere', 'old-menu'))}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage();
        const panel = document.getElementById('turn-panel');
        expect(panel.textContent).toContain('Stay clear of Kestra Duskmere');
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                success: true, name: 'Torin Blackbriar',
                status: 'awaiting', turn: 0, view: figure('Torin Blackbriar'),
                events: [], turns_html: [], seats: [],
                pending: menuNaming('Torin Blackbriar', 'new-menu'),
            }),
        });
        require('../api.js');

        document.querySelector('.combatant-name').click();
        const input = document.querySelector('.combatant-rename-input');
        input.value = 'Torin Blackbriar';
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        await flush();

        // Repainted from the answer, before any poll.
        expect(panel.textContent).toContain('Stay clear of Torin Blackbriar');
        expect(panel.textContent).not.toContain('Kestra Duskmere');

        panel.querySelector('.turn-option').click();
        panel.querySelector('.turn-confirm').click();
        await flush();

        const acted = global.fetch.mock.calls.find(
            ([url]) => url === '/tarmar/battles/1/act/'
        );
        expect(JSON.parse(acted[1].body).menu).toBe('new-menu');
    });
});

describe('restart', () => {
    function battlePage() {
        document.body.innerHTML = `
            <strong id="battle-status">Paused</strong>
            <span id="battle-turn">3</span>
            <button id="advance-turn" data-url="/tarmar/battles/1/advance/"></button>
            <!-- Advance and Restart say their requests in the panel's words (#405). -->
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
            <div class="battle-restart-group" id="restart-group" data-confirming="false">
                <button id="restart-battle" data-url="/tarmar/battles/1/restart/"></button>
                <button id="restart-confirm"></button>
                <button id="restart-cancel"></button>
            </div>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log">
                <section class="turn-group" data-turn="1"><h3>Turn 1</h3><ol class="turn-events"><li>hit</li></ol></section>
            </div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
        `;
        battle.initBattlePage();
    }

    test('resetLog empties the log and inserts the notice the server sent', () => {
        document.body.innerHTML = '<div id="log"><section class="turn-group"></section></div>';
        const log = document.getElementById('log');
        battle.resetLog(log, '\n<p id="battle-log-empty">Server notice <em>as sent</em></p>\n');
        expect(log.querySelector('.turn-group')).toBeNull();
        expect(log.innerHTML)
            .toBe('<p id="battle-log-empty">Server notice <em>as sent</em></p>');
    });

    test('Restart asks in place before it fires', () => {
        battlePage();
        global.fetch = jest.fn();
        expect(document.getElementById('restart-group').dataset.confirming)
            .toBe('false');

        document.getElementById('restart-battle').click();

        expect(document.getElementById('restart-group').dataset.confirming)
            .toBe('true');
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('cancelling leaves the battle and the log alone', () => {
        battlePage();
        global.fetch = jest.fn();
        document.getElementById('restart-battle').click();
        document.getElementById('restart-cancel').click();

        expect(document.getElementById('restart-group').dataset.confirming)
            .toBe('false');
        expect(global.fetch).not.toHaveBeenCalled();
        expect(document.querySelector('.turn-group')).not.toBeNull();
    });

    test('confirming clears the log and rewinds the readouts', async () => {
        battlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'setup',
                turn: 0,
                view: sampleState([sampleCombatant()]),
                events: [],
                turns_html: [],
                empty_log_html: '<p id="battle-log-empty">Notice from the server.</p>\n',
            }),
        });
        require('../api.js');

        document.getElementById('restart-battle').click();
        document.getElementById('restart-confirm').click();
        await flush();

        expect(global.fetch.mock.calls[0][0]).toBe('/tarmar/battles/1/restart/');
        expect(document.querySelector('.turn-group')).toBeNull();
        expect(document.getElementById('battle-log').innerHTML)
            .toBe('<p id="battle-log-empty">Notice from the server.</p>');
        expect(document.getElementById('battle-turn').textContent).toBe('0');
        expect(document.getElementById('battle-status').textContent).toBe('Setup');
        expect(document.getElementById('restart-group').dataset.confirming)
            .toBe('false');
    });

    test('a rejected restart keeps the log and says why', async () => {
        battlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: false,
            status: 400,
            json: async () => ({ error: 'no starting snapshot' }),
        });
        require('../api.js');
        window.showNotice = jest.fn();

        document.getElementById('restart-battle').click();
        document.getElementById('restart-confirm').click();
        await flush();

        expect(document.querySelector('.turn-group')).not.toBeNull();
        expect(document.getElementById('battle-turn').textContent).toBe('3');
        expect(window.showNotice).toHaveBeenCalledWith(
            'turn_panel.action_failed turn_panel.restarting HTTP 400: no starting snapshot', 'error'
        );
    });

    test('a finished battle disables Advance after a response says so', async () => {
        battlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'finished',
                turn: 4,
                view: sampleState([sampleCombatant()]),
                events: [],
            }),
        });
        require('../api.js');

        document.getElementById('advance-turn').click();
        await flush();

        expect(document.getElementById('advance-turn').disabled).toBe(true);
    });

    test('a stalemate disables Advance and labels the chip (#289)', async () => {
        battlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'stalemate',
                turn: 30,
                view: sampleState([sampleCombatant()]),
                events: [],
            }),
        });
        require('../api.js');

        document.getElementById('advance-turn').click();
        await flush();

        expect(document.getElementById('advance-turn').disabled).toBe(true);
        expect(document.getElementById('battle-status').textContent).toBe('Stalemate');
    });
});

describe('status and seat helpers (#250)', () => {
    test('statusLabel maps server codes to the labels the page embeds', () => {
        // The labels are Battle.STATUS_CHOICES from {% battle_status_labels %}
        // (#338 item 20); battle.js no longer keeps its own table.
        expect(battle.statusLabel('awaiting', STATUS_CHOICES)).toBe('Awaiting players');
        expect(battle.statusLabel('lobby', STATUS_CHOICES)).toBe('Lobby');
        expect(battle.statusLabel('stalemate', STATUS_CHOICES)).toBe('Stalemate');
        // A code the page did not label still reads, capitalised.
        expect(battle.statusLabel('mystery', STATUS_CHOICES)).toBe('Mystery');
        expect(battle.statusLabel('paused')).toBe('Paused');
    });

    test('seatsById keys seat summaries by combatant id', () => {
        const map = battle.seatsById([
            { combatant_id: 3, player: 'sam' },
            { combatant_id: 5, player: '' },
        ]);
        expect(map[3].player).toBe('sam');
        expect(map[5].player).toBe('');
    });

    test('topCandidateIndex picks the highest score, first on ties', () => {
        expect(battle.topCandidateIndex([
            { score: 0.4 }, { score: 1.9 }, { score: 1.9 },
        ])).toBe(1);
        expect(battle.topCandidateIndex([{ score: 0 }])).toBe(0);
    });

    test('lobbyEditing spots open claim forms and focused controls', () => {
        document.body.innerHTML = `
            <div id="battle-lobby">
              <details><summary>Claim</summary></details>
              <select id="inside"></select>
            </div>
            <input id="outside">
        `;
        const lobby = document.getElementById('battle-lobby');
        expect(battle.lobbyEditing(lobby, null)).toBe(false);
        expect(battle.lobbyEditing(lobby, document.getElementById('outside')))
            .toBe(false);
        expect(battle.lobbyEditing(lobby, document.getElementById('inside')))
            .toBe(true);
        lobby.querySelector('details').setAttribute('open', '');
        expect(battle.lobbyEditing(lobby, null)).toBe(true);
    });
});

describe('roster controller badges (#250)', () => {
    test('a player-controlled combatant names its player', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const container = document.getElementById('roster');
        battle.renderRoster(
            container,
            sampleState([
                sampleCombatant({ combatant_id: 1 }),
                sampleCombatant({ combatant_id: 2, name: 'Duel 2 Archer' }),
            ]),
            undefined,
            {
                1: { combatant_id: 1, player: 'sam', is_you: false },
                2: { combatant_id: 2, player: '', is_you: false },
            }
        );
        const cards = container.querySelectorAll('.combatant-card');
        expect(cards[0].textContent).toContain('Played by sam');
        expect(cards[1].textContent).not.toContain('Played by');
    });

    test('your own combatant reads "Played by you"', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const container = document.getElementById('roster');
        battle.renderRoster(
            container,
            sampleState([sampleCombatant({ combatant_id: 1 })]),
            undefined,
            { 1: { combatant_id: 1, player: 'sam', is_you: true } }
        );
        expect(container.textContent).toContain('Played by you');
    });
});

describe('renderTurnPanel (#250)', () => {
    function samplePending(overrides = {}) {
        return Object.assign({
            combatant_id: 2,
            turn: 3,
            display_name: 'Kestra Duskmere',
            player: 'playeruser',
            is_you: true,
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.5,
                  rationale: 'Close the gap', target_id: 1, spell_key: '' },
                { letter: 'j', rules_letter: 'j', name: 'ATTACK', score: 1.9,
                  rationale: 'P(hit) 60%', target_id: 1, spell_key: '' },
            ],
        }, overrides);
    }

    function panelNode() {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        return document.getElementById('turn-panel');
    }

    test('no pending decision hides the panel', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, null, { words: PANEL_WORDS });
        expect(panel.hidden).toBe(true);
        expect(panel.textContent).toBe('');
    });

    test('your turn renders every option with advice and the AI pick tag', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, samplePending(), { words: PANEL_WORDS,  selectedIndex: null });
        expect(panel.hidden).toBe(false);
        expect(panel.textContent).toContain('turn_panel.your_move Kestra Duskmere 3');
        const options = panel.querySelectorAll('.turn-option');
        expect(options).toHaveLength(2);
        expect(options[0].textContent).toContain('MOVE');
        expect(options[0].textContent).toContain('turn_panel.advice Close the gap 0.5');
        // The higher-scored ATTACK carries the AI pick tag; MOVE does not.
        expect(options[1].querySelector('.turn-option-ai-pick').textContent)
            .toBe('turn_panel.ai_pick');
        expect(options[0].querySelector('.turn-option-ai-pick')).toBeNull();
    });

    /** A Tarmar menu as the server describes it (#788), two targets (#775). */
    function describedPending() {
        return samplePending({
            candidates: [
                { letter: 'j', rules_letter: 'j', name: 'ATTACK', score: 0.178, score_text: '0.178',
                  rationale: 'Strike Gray Wolf: bare hands ...', target_id: 1,
                  spell_key: '', ai_choice: false,
                  plain: 'Attack Gray Wolf with bare hands: 2 in 20 to hit, '
                      + '1d6-1 less 1 armour (about 2 a hit)',
                  cost: '', target_name: 'Gray Wolf' },
                { letter: 'j', rules_letter: 'j', name: 'ATTACK', score: 0.2, score_text: '0.200',
                  rationale: 'Strike Dire Wolf: bare hands ...', target_id: 4,
                  spell_key: '', ai_choice: false,
                  plain: 'Attack Dire Wolf with bare hands: 3 in 20 to hit, '
                      + '1d6-1 less 1 armour (about 1 a hit)',
                  cost: '', target_name: 'Dire Wolf' },
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.5, score_text: '0.500',
                  rationale: 'Close the gap', target_id: 1, spell_key: '',
                  ai_choice: true, plain: 'Run up to 6 hexes toward Gray Wolf',
                  cost: '1 Fatigue', target_name: 'Gray Wolf' },
            ],
        });
    }

    test('a described option leads with its plain line and cost, not the score', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, describedPending(), { words: PANEL_WORDS,  selectedIndex: null });
        const options = panel.querySelectorAll('.turn-option');
        expect(options).toHaveLength(3);
        expect(options[0].querySelector('.turn-option-plain').textContent)
            .toBe('Attack Gray Wolf with bare hands: 2 in 20 to hit, '
                + '1d6-1 less 1 armour (about 2 a hit)');
        expect(options[0].querySelector('.turn-option-cost').textContent)
            .toBe('turn_panel.costs_nothing');
        expect(options[2].querySelector('.turn-option-cost').textContent)
            .toBe('turn_panel.costs 1 Fatigue');
        // The scoring is not on the rows until the reader asks for it.
        expect(panel.querySelector('.turn-option-advice')).toBeNull();
        const toggle = panel.querySelector('.turn-scoring-toggle');
        expect(toggle.textContent).toBe('turn_panel.show_scoring');
        expect(toggle.getAttribute('aria-pressed')).toBe('false');
    });

    test('two attacks of one name are headed by whom each is aimed at (#415)', () => {
        const pending = describedPending();
        pending.candidates[0].strikes = 'Gray Wolf';
        pending.candidates[1].strikes = 'Dire Wolf';
        pending.candidates[2].strikes = '';
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,  selectedIndex: null });
        const names = Array.from(
            panel.querySelectorAll('.turn-option-name'), (name) => name.textContent
        );
        expect(names).toEqual([
            'turn_panel.option_aimed Gray Wolf ATTACK',
            'turn_panel.option_aimed Dire Wolf ATTACK',
            'MOVE',
        ]);
        // The figure's name may break over two lines, and only that.
        expect(Array.from(
            panel.querySelectorAll('.turn-option-struck'), (name) => name.textContent
        )).toEqual(['Gray Wolf', 'Dire Wolf']);
    });

    test('the option that opens the spells names nobody (#415)', () => {
        const pending = describedPending();
        pending.candidates.push({
            letter: 'h', rules_letter: 'h', name: 'CAST SPELL missile', score: 0,
            rationale: 'cast', target_id: 2, strikes: 'Gray Wolf', spell_key: 'missile',
            plain: '', cost: '1 mana',
        });
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS, selectedIndex: null });
        expect(panel.querySelector('.turn-option-cast .turn-option-name').textContent)
            .toBe('turn_panel.cast_option');
    });

    test('an option the rules give no letter has no badge (#385)', () => {
        const pending = describedPending();
        pending.candidates[0].rules_letter = '';
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,  selectedIndex: null });
        const options = panel.querySelectorAll('.turn-option');
        expect(options[0].querySelector('.turn-option-letter')).toBeNull();
        expect(options[1].querySelector('.turn-option-letter').textContent).toBe('j');
    });

    test('every row the engine offers is drawn with its line and can be picked', () => {
        // tarmar-engine 0.9.25 offers only options that play (#68, #69, #73),
        // so no row is drawn unselectable: the classic switch with nothing
        // else to ready reads as slinging the weapon, and is picked as any.
        const pending = describedPending();
        pending.candidates[2] = Object.assign({}, pending.candidates[2], {
            letter: 'change_weapons', rules_letter: 'change_weapons', name: 'CHANGE WEAPONS', ai_choice: false,
            plain: 'classic_menu.sling_weapon Small bow',
        });
        const panel = panelNode();
        const onSelect = jest.fn();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,
            selectedIndex: null, onSelect,
        });
        const options = panel.querySelectorAll('.turn-option');
        expect(options[2].querySelector('.turn-option-plain').textContent)
            .toBe('classic_menu.sling_weapon Small bow');
        options.forEach((option, index) => {
            expect(option.disabled).toBe(false);
            option.click();
            expect(onSelect).toHaveBeenLastCalledWith(index);
        });
    });

    test('the scoring switch shows every row its score and working', () => {
        const panel = panelNode();
        const onToggleScoring = jest.fn();
        battle.renderTurnPanel(panel, describedPending(), { words: PANEL_WORDS,
            selectedIndex: null, showScoring: true, onToggleScoring,
        });
        const advice = panel.querySelectorAll('.turn-option-advice');
        expect(advice).toHaveLength(3);
        expect(advice[0].textContent)
            .toBe('turn_panel.advice Strike Gray Wolf: bare hands ... 0.178');
        const toggle = panel.querySelector('.turn-scoring-toggle');
        expect(toggle.getAttribute('aria-pressed')).toBe('true');
        expect(toggle.textContent).toBe('turn_panel.hide_scoring');
        toggle.click();
        expect(onToggleScoring).toHaveBeenCalled();
    });

    test('the AI pick is the option the server marked, not the best score', () => {
        // The Dire Wolf strike outscores the AI's own choice; the server's
        // mark is what the AI chose (#775).
        const panel = panelNode();
        battle.renderTurnPanel(panel, describedPending(), { words: PANEL_WORDS,  selectedIndex: null });
        const options = panel.querySelectorAll('.turn-option');
        expect(options[2].querySelector('.turn-option-ai-pick')).not.toBeNull();
        expect(options[1].querySelector('.turn-option-ai-pick')).toBeNull();
        expect(battle.topCandidateIndex(describedPending().candidates)).toBe(2);
    });

    test('each target of an attack is its own row with its own target', () => {
        const panel = panelNode();
        const onConfirm = jest.fn();
        battle.renderTurnPanel(panel, describedPending(), { words: PANEL_WORDS,
            selectedIndex: 1, onConfirm,
        });
        panel.querySelector('.turn-confirm').click();
        expect(onConfirm).toHaveBeenCalledWith(
            expect.objectContaining({ letter: 'j', target_id: 4 })
        );
    });

    test('selection state and confirm gating are data-driven', () => {
        const panel = panelNode();
        const onSelect = jest.fn();
        battle.renderTurnPanel(panel, samplePending(), { words: PANEL_WORDS,
            selectedIndex: null, onSelect,
        });
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        panel.querySelectorAll('.turn-option')[1].click();
        expect(onSelect).toHaveBeenCalledWith(1);

        battle.renderTurnPanel(panel, samplePending(), { words: PANEL_WORDS,  selectedIndex: 1 });
        const options = panel.querySelectorAll('.turn-option');
        expect(options[1].getAttribute('aria-pressed')).toBe('true');
        expect(options[0].getAttribute('aria-pressed')).toBe('false');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
    });

    test('confirm hands the selected candidate to onConfirm', () => {
        const panel = panelNode();
        const onConfirm = jest.fn();
        battle.renderTurnPanel(panel, samplePending(), { words: PANEL_WORDS,
            selectedIndex: 1, onConfirm,
        });
        panel.querySelector('.turn-confirm').click();
        expect(onConfirm).toHaveBeenCalledWith(
            expect.objectContaining({ letter: 'j', target_id: 1 })
        );
    });

    test('someone else\'s turn shows a waiting notice, not the menu', () => {
        const panel = panelNode();
        battle.renderTurnPanel(
            panel, samplePending({ is_you: false }), { words: PANEL_WORDS, isDm: false }
        );
        expect(panel.querySelector('.turn-waiting').innerHTML)
            .toBe('turn_panel.waiting_played <strong>Kestra Duskmere</strong> playeruser');
        expect(panel.querySelector('.turn-option')).toBeNull();
        expect(panel.querySelector('.turn-ai-choose')).toBeNull();
    });

    test('the DM gets the let-the-AI-choose escape hatch', () => {
        const panel = panelNode();
        const onAiChoose = jest.fn();
        battle.renderTurnPanel(
            panel, samplePending({ is_you: false }), { words: PANEL_WORDS, isDm: true, onAiChoose }
        );
        const aiButton = panel.querySelector('.turn-ai-choose');
        expect(aiButton).not.toBeNull();
        aiButton.click();
        expect(onAiChoose).toHaveBeenCalled();
    });
});

describe('turn panel wiring on the battle page (#250)', () => {
    function mountAwaitingPage(pending) {
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"
                ></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
    }

    test('a spectator page renders the waiting notice and no controls', () => {
        // The spectator flow (#250): pending is_you false, no isDm flag, no
        // rename url — the page mounts read-only, options and escape hatch
        // absent.
        mountAwaitingPage({
            combatant_id: 1, turn: 1, display_name: 'Duel 1 Armoured Fighter',
            player: 'playeruser', is_you: false, candidates: [],
        });
        battle.initBattlePage();
        const panel = document.getElementById('turn-panel');
        expect(panel.hidden).toBe(false);
        expect(panel.textContent).toContain('turn_panel.waiting_played');
        expect(panel.querySelector('.turn-option')).toBeNull();
        expect(panel.querySelector('.turn-ai-choose')).toBeNull();
        expect(document.querySelector('.combatant-name')).toBeNull();
    });

    test('a pending decision for you renders the menu on load', () => {
        mountAwaitingPage({
            combatant_id: 1, turn: 1, display_name: 'Duel 1 Armoured Fighter',
            player: 'playeruser', is_you: true,
            candidates: [{ letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.5,
                           rationale: 'advice', target_id: null, spell_key: '' }],
        });
        battle.initBattlePage();
        const panel = document.getElementById('turn-panel');
        expect(panel.hidden).toBe(false);
        expect(panel.textContent).toContain('turn_panel.your_move');
    });

    test('confirming posts the choice and applies the completed turn', async () => {
        mountAwaitingPage({
            combatant_id: 1, turn: 1, display_name: 'Duel 1 Armoured Fighter',
            player: 'playeruser', is_you: true,
            candidates: [{ letter: 'j', rules_letter: 'j', name: 'ATTACK', score: 1.9,
                           rationale: 'advice', target_id: 2, spell_key: '' }],
        });
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused',
                turn: 1,
                view: sampleState([sampleCombatant({
                    pools: [
                        { key: 'fatigue', label: 'fatigue', current: 9, maximum: 40 },
                        { key: 'body', label: 'body', current: 27, maximum: 27 },
                    ],
                })]),
                events: [{ turn: 1, phase: 1, sequence: 1, event_type: 'phase',
                           payload: {}, message: 'Phase 1: Initiative' }],
                turns_html: [turnFragment(1, [{ sequence: 1, text: 'Phase 1: Initiative' }])],
                seats: [],
                pending: null,
            }),
        });
        require('../api.js');

        const panel = document.getElementById('turn-panel');
        panel.querySelector('.turn-option').click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(global.fetch).toHaveBeenCalledWith(
            '/tarmar/battles/1/act/', expect.objectContaining({ method: 'POST' })
        );
        const sent = JSON.parse(global.fetch.mock.calls[0][1].body);
        // The body names the pause it answered (#644). Without that the
        // server applies the choice to whoever is awaited when it lands —
        // and this assertion used to pass while it did.
        expect(sent).toEqual({
            combatant_id: 1, turn: 1, letter: 'j', target_id: 2, spell_key: '',
        });
        expect(panel.hidden).toBe(true);
        expect(document.getElementById('battle-status').textContent).toBe('Paused');
        expect(document.querySelector('.turn-group[data-turn="1"]')).not.toBeNull();
    });

    // A choice resumes the turn, which a record-writing fight whose records
    // moved refuses as the advance does (#842): the 409 carries the notice,
    // the Game Master's control and the readout, rendered as the advance's
    // refusal is (#112).
    const stalePending = {
        combatant_id: 1, turn: 1, display_name: 'Aldwin',
        player: 'warden', is_you: true,
        candidates: [{ letter: 'j', rules_letter: 'j', name: 'ATTACK', score: 1.9,
                       rationale: 'advice', target_id: 2, spell_key: '' }],
    };

    function refuseStale(staleHtml, advance) {
        global.fetch = jest.fn().mockResolvedValue({
            ok: false,
            status: 409,
            json: async () => ({
                error: "Aldwin: the record's pools have changed",
                advance,
                stale_html: staleHtml,
            }),
        });
        require('../api.js');
        global.uiNotify = jest.fn();
    }

    async function confirmChoice() {
        const panel = document.getElementById('turn-panel');
        panel.querySelector('.turn-option').click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        return panel;
    }

    test('a stale-pools refusal of a choice shows the notice and the control (#112)', async () => {
        mountAwaitingPage(stalePending);
        document.body.insertAdjacentHTML(
            'beforeend',
            '<button id="advance-turn" data-url="/tarmar/battles/1/advance/">'
            + "Waiting on Aldwin's move</button>"
            + '<div id="battle-stale-slot"></div>'
        );
        battle.initBattlePage();
        refuseStale(
            staleNotice(ALDWIN_STALE, 'a-token', '/tarmar/battles/1/act/'),
            { label: 'Pools changed on the records', enabled: false }
        );

        const panel = await confirmChoice();

        expect(document.getElementById('battle-stale-pools').textContent).toContain('Aldwin');
        expect(document.getElementById('resnapshot-pools')).not.toBeNull();
        // Back to the page the choice was made on, never the act endpoint.
        expect(document.querySelector('#battle-stale-slot input[name="next"]').value)
            .toBe(`${window.location.pathname}${window.location.search}`);
        expect(document.getElementById('advance-turn').textContent)
            .toBe('Pools changed on the records');
        expect(document.getElementById('advance-turn').disabled).toBe(true);
        expect(global.uiNotify).not.toHaveBeenCalled();
        // The menu stays, so the choice can be made again once the pools
        // are taken from the records.
        expect(panel.querySelector('.turn-option')).not.toBeNull();
    });

    test('a stale-pools refusal with no notice for this viewer says why (#112)', async () => {
        // A player who does not run the battle gets no readout and no
        // control (views.advance_control), so the refusal's words are all
        // there is to show.
        mountAwaitingPage(stalePending);
        document.body.insertAdjacentHTML('beforeend', '<div id="battle-stale-slot"></div>');
        battle.initBattlePage();
        refuseStale('', null);

        await confirmChoice();

        expect(document.getElementById('battle-stale-pools')).toBeNull();
        expect(global.uiNotify).toHaveBeenCalledWith(
            "turn_panel.action_failed turn_panel.sending_action HTTP 409: Aldwin: the record's pools have changed"
        );
    });
});

describe('the turn panel keeps keyboard focus (#646)', () => {
    // The action menu is the one form a seated player must use to take a
    // turn, and every selection empties the panel and rebuilds every
    // button. The button the person just activated left the document, so
    // focus fell back to <body> and a keyboard user had to tab through the
    // whole regenerated menu to reach "Take this action" — on every
    // keystroke that changed anything. The restart pair in the same file
    // restores focus deliberately; this was the omission beside it.
    function mountAwaitingPage(pending, extraAttributes = '') {
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden ${extraAttributes}
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"
                ></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage();
        return document.getElementById('turn-panel');
    }

    function twoOptionPending() {
        return {
            combatant_id: 1, turn: 1, display_name: 'Kestra Duskmere',
            player: 'playeruser', is_you: true,
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.5,
                  rationale: 'Close the gap', target_id: 1, spell_key: '' },
                { letter: 'c', rules_letter: 'c', name: 'DODGE', score: 0.9,
                  rationale: 'Nothing in reach', target_id: null, spell_key: '' },
            ],
        };
    }

    test('selecting an option leaves focus on that option', () => {
        const panel = mountAwaitingPage(twoOptionPending());
        const second = panel.querySelectorAll('.turn-option')[1];
        second.focus();
        second.click();
        // The button that was clicked is gone; its replacement holds focus.
        expect(document.activeElement).not.toBe(document.body);
        expect(document.activeElement.dataset.focusKey).toBe('option-1');
        expect(document.activeElement.getAttribute('aria-pressed')).toBe('true');
    });

    test('deselecting the same option keeps focus on it too', () => {
        const panel = mountAwaitingPage(twoOptionPending());
        const first = panel.querySelectorAll('.turn-option')[0];
        first.focus();
        first.click();
        document.activeElement.click();
        expect(document.activeElement.dataset.focusKey).toBe('option-0');
        expect(document.activeElement.getAttribute('aria-pressed')).toBe('false');
    });

    test('focus outside the panel is never stolen by a repaint', () => {
        const panel = mountAwaitingPage(twoOptionPending());
        const first = panel.querySelectorAll('.turn-option')[0];
        first.focus();
        first.click();
        const outside = document.createElement('button');
        document.body.appendChild(outside);
        outside.focus();
        battle.renderTurnPanel(panel, twoOptionPending(), { words: PANEL_WORDS,  selectedIndex: 0 });
        expect(document.activeElement).toBe(outside);
    });

    test('a panel with nothing pending forgets where focus was', () => {
        const panel = mountAwaitingPage(twoOptionPending());
        panel.querySelectorAll('.turn-option')[0].focus();
        battle.renderTurnPanel(panel, null, { words: PANEL_WORDS });
        expect(panel.dataset.lastFocusKey).toBeUndefined();
    });

    // The cast stage doubles the problem: opening it, picking a spell and
    // standing down each rebuild the whole panel, and two of those three
    // remove the very control that was focused.
    function castPending() {
        return {
            combatant_id: 1, turn: 1, display_name: 'Ilmar the Grey',
            player: 'playeruser', is_you: true,
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.4,
                  rationale: 'Close the gap', target_id: null, spell_key: '' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Fire Missile', score: 2.0,
                  rationale: 'chosen', target_id: 9, spell_key: 'fire_missile' },
            ],
            magic: {
                pool_label: 'Mana', pool: 8, max_pool: 10,
                casts: castsFrom([
                    { key: 'fire_missile', target_id: 9, name: 'Fire Missile',
                      cost: 'Missile — 2 mana', note: '50% on 3d6',
                      castable: true, reason: '' },
                ]),
            },
        };
    }

    test('opening the cast stage leaves focus on the CAST SPELL option', () => {
        const panel = mountAwaitingPage(castPending());
        const castOption = panel.querySelector('.turn-option-cast');
        castOption.focus();
        castOption.click();
        expect(panel.querySelector('.turn-cast-stage')).not.toBeNull();
        expect(document.activeElement.dataset.focusKey).toBe('cast');
    });

    test('picking a spell leaves focus on that spell row', () => {
        const panel = mountAwaitingPage(castPending());
        panel.querySelector('.turn-option-cast').click();
        const spell = panel.querySelector('.turn-spell');
        spell.focus();
        spell.click();
        expect(document.activeElement.dataset.focusKey)
            .toBe(spell.dataset.focusKey);
        expect(document.activeElement.getAttribute('aria-pressed')).toBe('true');
    });

    test('standing down lands on the option that opened the stage', () => {
        const panel = mountAwaitingPage(castPending());
        panel.querySelector('.turn-option-cast').click();
        const standDown = panel.querySelector('.turn-cast-standdown');
        standDown.focus();
        standDown.click();
        // The stand-down button and the whole stage are gone; the reader
        // belongs on the option that opened it, not back at the top.
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
        expect(document.activeElement.dataset.focusKey).toBe('cast');
    });
});

describe('a submitted choice names its pause (#644)', () => {
    function mountAwaitingPage(pending, extraAttributes = '') {
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden ${extraAttributes}
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"
                ></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
    }

    test("a poll that brings the stale-pools notice repaints the Game Master's page (#892)", async () => {
        jest.useFakeTimers();
        try {
            mountAwaitingPage({
                combatant_id: 4, turn: 3, display_name: 'Duel 2 Archer',
                player: 'playeruser', is_you: false, candidates: [],
            }, 'data-is-dm="true"');
            document.body.insertAdjacentHTML(
                'beforeend',
                '<div id="battle-stale-slot"></div>'
                + '<script id="battle-status-labels" type="application/json">'
                + `${JSON.stringify(STATUS_CHOICES)}</script>`
            );
            battle.initBattlePage();
            const poll = (staleHtml) => ({
                ok: true,
                json: async () => ({
                    status: 'awaiting', turn: 0,
                    view: sampleState([sampleCombatant()]),
                    events: [], turns_html: [], seats: [],
                    pending: {
                        combatant_id: 4, turn: 3, display_name: 'Duel 2 Archer',
                        player: 'playeruser', is_you: false, candidates: [],
                    },
                    advance: { label: 'Pools changed on the records', enabled: false },
                    stale_html: staleHtml,
                }),
            });
            // Nothing else about the battle changed: status, turn and events
            // are as the page has them.
            global.fetch = jest.fn().mockResolvedValue(
                poll(staleNotice(ALDWIN_STALE, 'a-token'))
            );

            await jest.advanceTimersByTimeAsync(2100);

            expect(global.fetch).toHaveBeenCalled();
            expect(document.getElementById('battle-stale-pools')).not.toBeNull();

            global.fetch = jest.fn().mockResolvedValue(poll(''));
            await jest.advanceTimersByTimeAsync(2100);
            expect(document.getElementById('battle-stale-pools')).toBeNull();
        } finally {
            jest.useRealTimers();
        }
    });

    test('a poll whose only news is the turn so far repaints it (#330)', async () => {
        jest.useFakeTimers();
        try {
            const pending = {
                combatant_id: 4, turn: 1, display_name: 'Duel 2 Archer',
                player: 'playeruser', is_you: false, candidates: [],
            };
            mountAwaitingPage(pending);
            document.getElementById('battle-log').innerHTML = turnSoFarFragment(
                'Turn 1 so far', ['A runs']
            );
            document.body.insertAdjacentHTML(
                'beforeend',
                '<script id="battle-status-labels" type="application/json">'
                + `${JSON.stringify(STATUS_CHOICES)}</script>`
            );
            battle.initBattlePage();
            const shown = document.getElementById('battle-turn-so-far');
            const poll = (turnSoFarHtml) => ({
                ok: true,
                json: async () => ({
                    status: 'awaiting', turn: 0,
                    view: sampleState([sampleCombatant()]),
                    events: [], turns_html: [], seats: [], pending,
                    turn_so_far_html: turnSoFarHtml,
                }),
            });
            // The section the page already shows: nothing to repaint.
            global.fetch = jest.fn().mockResolvedValue(
                poll(turnSoFarFragment('Turn 1 so far', ['A runs']))
            );
            await jest.advanceTimersByTimeAsync(2100);
            expect(global.fetch).toHaveBeenCalled();
            expect(document.getElementById('battle-turn-so-far')).toBe(shown);

            global.fetch = jest.fn().mockResolvedValue(
                poll(turnSoFarFragment('Turn 1 so far', ['B decides']))
            );
            await jest.advanceTimersByTimeAsync(2100);
            expect(global.fetch).toHaveBeenCalled();
            expect(document.getElementById('battle-turn-so-far').textContent)
                .toContain('B decides');
        } finally {
            jest.useRealTimers();
        }
    });

    test('a poll with the same turn so far leaves a line the reader opened open (#330)', async () => {
        jest.useFakeTimers();
        try {
            const pending = {
                combatant_id: 4, turn: 1, display_name: 'Duel 2 Archer',
                player: 'playeruser', is_you: false, candidates: [],
            };
            const withWorking = `
                <section id="battle-turn-so-far" class="turn-so-far">
                    <h3>Turn 1 so far</h3>
                    <ol class="turn-events"><li class="battle-event event-decision">A decides
                        <details class="event-working"><summary>Working</summary>scores</details>
                    </li></ol>
                </section>
            `;
            mountAwaitingPage(pending);
            document.getElementById('battle-log').innerHTML = withWorking;
            document.body.insertAdjacentHTML(
                'beforeend',
                '<script id="battle-status-labels" type="application/json">'
                + `${JSON.stringify(STATUS_CHOICES)}</script>`
            );
            battle.initBattlePage();
            const section = document.getElementById('battle-turn-so-far');
            section.querySelector('details.event-working').open = true;
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    status: 'awaiting', turn: 0,
                    view: sampleState([sampleCombatant()]),
                    events: [], turns_html: [], seats: [], pending,
                    turn_so_far_html: withWorking,
                }),
            });

            await jest.advanceTimersByTimeAsync(2100);
            await jest.advanceTimersByTimeAsync(2100);

            expect(global.fetch).toHaveBeenCalledTimes(2);
            expect(document.getElementById('battle-turn-so-far')).toBe(section);
            expect(section.querySelector('details.event-working').open).toBe(true);
        } finally {
            jest.useRealTimers();
        }
    });

    function mountStaleGameMasterPage(record) {
        const pending = {
            combatant_id: 4, turn: 3, display_name: 'Duel 2 Archer',
            player: 'playeruser', is_you: false, candidates: [],
        };
        mountAwaitingPage(pending, 'data-is-dm="true"');
        document.body.insertAdjacentHTML(
            'beforeend',
            `<div id="battle-stale-slot">${staleNotice(record, 'first-token')}</div>`
            + '<script id="battle-status-labels" type="application/json">'
            + `${JSON.stringify(STATUS_CHOICES)}</script>`
        );
        battle.initBattlePage();
        return (staleHtml, turn = 0) => ({
            ok: true,
            json: async () => ({
                status: 'awaiting', turn,
                view: sampleState([sampleCombatant()]),
                events: [], turns_html: [], seats: [], pending,
                advance: { label: 'Pools changed on the records', enabled: false },
                stale_html: staleHtml,
            }),
        });
    }

    test('polls with the same stale state leave the Game Master\'s control in place (#134)', async () => {
        jest.useFakeTimers();
        try {
            const poll = mountStaleGameMasterPage(ALDWIN_STALE);
            const control = document.getElementById('resnapshot-pools');
            const token = () => document.querySelector(
                '#battle-stale-slot input[name="csrfmiddlewaretoken"]'
            ).value;

            // Only the token differs, as it does between any two renders.
            global.fetch = jest.fn().mockResolvedValue(
                poll(staleNotice(ALDWIN_STALE, 'second-token'))
            );
            await jest.advanceTimersByTimeAsync(2100);
            expect(global.fetch).toHaveBeenCalled();
            expect(document.getElementById('resnapshot-pools')).toBe(control);
            // The kept form takes the newest token, which a sign-in elsewhere
            // may have turned over, and still returns to this page.
            expect(token()).toBe('second-token');
            expect(document.querySelector('#battle-stale-slot input[name="next"]').value)
                .toBe(`${window.location.pathname}${window.location.search}`);

            // A poll that changed something else is applied, and the notice
            // is still left alone.
            global.fetch = jest.fn().mockResolvedValue(
                poll(staleNotice(ALDWIN_STALE, 'third-token'), 1)
            );
            await jest.advanceTimersByTimeAsync(2100);
            expect(document.getElementById('battle-turn').textContent).toBe('1');
            expect(document.getElementById('resnapshot-pools')).toBe(control);
            expect(token()).toBe('third-token');
        } finally {
            jest.useRealTimers();
        }
    });

    test('a poll whose stale state changed replaces the notice and its control (#134)', async () => {
        jest.useFakeTimers();
        try {
            const poll = mountStaleGameMasterPage(ALDWIN_STALE);
            const control = document.getElementById('resnapshot-pools');
            const bothStale = '{"moved": ["Aldwin", "Brynn"], '
                + '"resnapshot_url": "/tarmar/battles/1/resnapshot/"}';

            global.fetch = jest.fn().mockResolvedValue(
                poll(staleNotice(bothStale, 'second-token'))
            );
            await jest.advanceTimersByTimeAsync(2100);

            expect(document.getElementById('battle-stale-pools').dataset.record)
                .toBe(bothStale);
            expect(document.getElementById('resnapshot-pools')).not.toBe(control);
            // Back to the page it is on, never the poll endpoint.
            expect(document.querySelector('#battle-stale-slot input[name="next"]').value)
                .toBe(`${window.location.pathname}${window.location.search}`);
        } finally {
            jest.useRealTimers();
        }
    });

    test('a poll that brings a changed ruling repaints its panel (#37)', async () => {
        jest.useFakeTimers();
        try {
            const pending = {
                combatant_id: 4, turn: 3, display_name: 'Duel 2 Archer',
                player: 'playeruser', is_you: false, candidates: [],
            };
            mountAwaitingPage(pending, 'data-is-dm="true"');
            document.body.insertAdjacentHTML(
                'beforeend',
                '<div id="battle-magic-bounds" data-record="[]"><p>No bound is lifted.</p></div>'
                + '<script id="battle-status-labels" type="application/json">'
                + `${JSON.stringify(STATUS_CHOICES)}</script>`
            );
            battle.initBattlePage();
            // Nothing else about the battle changed: only the ruling did.
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    status: 'awaiting', turn: 0,
                    view: sampleState([sampleCombatant()]),
                    events: [], turns_html: [], seats: [], pending,
                    rulings_html: {
                        'battle-magic-bounds': '<div id="battle-magic-bounds" '
                            + `data-record='[{"bound": "channel"}]'>`
                            + '<p>Channel lifted for Aldwin.</p></div>',
                    },
                }),
            });

            await jest.advanceTimersByTimeAsync(2100);

            expect(document.getElementById('battle-magic-bounds').textContent)
                .toContain('Channel lifted for Aldwin.');
        } finally {
            jest.useRealTimers();
        }
    });

    test('handing the choice to the AI names the figure and the menu it is for', async () => {
        mountAwaitingPage({
            combatant_id: 4, turn: 3, menu: 'menu-on-show', display_name: 'Duel 2 Archer',
            player: 'playeruser', is_you: false, candidates: [],
        }, 'data-is-dm="true"');
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused', turn: 3,
                view: sampleState([sampleCombatant()]),
                events: [], turns_html: [], seats: [], pending: null,
            }),
        });
        require('../api.js');

        document.querySelector('.turn-ai-choose').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        const sent = JSON.parse(global.fetch.mock.calls[0][1].body);
        expect(sent).toEqual({ combatant_id: 4, turn: 3, menu: 'menu-on-show', ai: true });
    });

    test('a refused submission leaves the arena holding the reason', async () => {
        mountAwaitingPage({
            combatant_id: 1, turn: 1, display_name: 'Duel 1 Armoured Fighter',
            player: 'playeruser', is_you: true,
            candidates: [{ letter: 'c', rules_letter: 'c', name: 'DODGE', score: 0.9,
                           rationale: 'advice', target_id: null, spell_key: '' }],
        });
        battle.initBattlePage();
        require('../api.js');
        require('../notify.js');
        global.fetch = jest.fn().mockResolvedValue({
            ok: false,
            status: 400,
            json: async () => ({
                error: 'That choice was made for Duel 2 Archer on turn 1, but '
                    + "the battle is waiting on Duel 1 Armoured Fighter's turn 2.",
            }),
        });

        const panel = document.getElementById('turn-panel');
        panel.querySelector('.turn-option').click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        // Persistent, dismissible, from state — not a toast (house rule).
        const notice = document.querySelector('#notice-region .notice-error');
        expect(notice).not.toBeNull();
        expect(notice.textContent).toContain('the battle is waiting on');
        expect(notice.querySelector('.notice-dismiss')).not.toBeNull();
        // The menu is still there to choose from again.
        expect(panel.querySelector('.turn-option')).not.toBeNull();
    });
});

/**
 * The stage's casts as the server groups them (spell_groups, #365): a spell
 * at a time, its targets under it, a True cast apart from the recipe cast.
 * @param {object[]} rows - a row to a spell and target
 * @param {Object<string, number>} [areas] - by spell key, the area of each
 *     spell that takes a hex
 */
function castsFrom(rows, areas = {}) {
    const groups = new Map();
    rows.forEach(({ key, name, true_cast: trueCast = false, ...target }) => {
        const row = `${key} ${trueCast}`;
        if (!groups.has(row)) {
            groups.set(row, {
                key, name, true_cast: trueCast, area: areas[key] ?? null, targets: [],
            });
        }
        groups.get(row).targets.push({ target_name: '', ...target });
    });
    return Array.from(groups.values());
}

/** Press the row of the spell called ``name``, and give the panel back. */
function openSpell(panel, name, kind = '') {
    Array.from(panel.querySelectorAll(`.turn-spell${kind}`))
        .find((row) => row.querySelector('.turn-spell-name').textContent === name).click();
    return panel;
}

/** A pick of a spell whose target is still to be named, or its hex. */
const openAt = (row, pick = {}) => ({
    row, target: null, hex: null, at: null, byHex: false, ...pick,
});

describe('the wizard cast flow (#250)', () => {
    // A caster's pending menu: two plain options and two cast candidates,
    // plus the `magic` block the server publishes for the cast stage — the
    // known spells including the ones that cannot be cast right now.
    function castingPending(overrides = {}) {
        return Object.assign({
            combatant_id: 4,
            turn: 2,
            display_name: 'Ysolde Fenner',
            player: 'playeruser',
            is_you: true,
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.4,
                  rationale: 'Close the gap', target_id: null, spell_key: '' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Fire Missile', score: 2.4,
                  rationale: 'P(land) 61% x 3.5 damage', target_id: 9,
                  spell_key: 'fire_missile' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Shield', score: 0.9,
                  rationale: 'P(cast) 84%, defensive buff', target_id: null,
                  spell_key: 'shield' },
                { letter: 'c', rules_letter: 'c', name: 'DODGE', score: 0.2,
                  rationale: '1 missile threat(s)', target_id: null, spell_key: '' },
            ],
            magic: {
                pool_label: 'Mana',
                pool: 4,
                max_pool: 10,
                casts: castsFrom([
                    { key: 'fire_missile', target_id: 9, name: 'Fire Missile',
                      cost: 'Elemental — 1 mana',
                      note: '61% on 3d6 \u2264 INT, then a DEX roll to land it',
                      castable: true, reason: '' },
                    { key: 'shield', target_id: null, name: 'Shield',
                      cost: 'Protection — 1 mana',
                      note: '84% on 3d6 \u2264 INT',
                      castable: true, reason: '' },
                    { key: 'lightning_bolt', target_id: 9,
                      name: 'Lightning Bolt', cost: 'Elemental — 5 mana',
                      note: '61% on 3d6 \u2264 INT, then a DEX roll to land it',
                      castable: false, reason: 'needs 5 mana, 4 left' },
                ]),
            },
        }, overrides);
    }

    function panelNode() {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        return document.getElementById('turn-panel');
    }

    test('every cast candidate collapses into one CAST SPELL option', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, castingPending(), { words: PANEL_WORDS,  selectedIndex: null });
        const options = panel.querySelectorAll('.turn-option');
        // MOVE, DODGE and one cast group — not one row per spell.
        expect(options).toHaveLength(3);
        const cast = panel.querySelector('.turn-option-cast');
        expect(cast).not.toBeNull();
        expect(cast.textContent).toContain('turn_panel.cast_option');
        expect(cast.textContent).toContain('turn_panel.pool 10 4 Mana');
        // The AI's favourite is a cast, so the group wears the tag.
        expect(cast.querySelector('.turn-option-ai-pick')).not.toBeNull();
        // Closed by default: no spell list until the player declares a cast.
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
    });

    test('declaring a cast opens the stage without choosing a spell', () => {
        const panel = panelNode();
        const onCastOpen = jest.fn();
        battle.renderTurnPanel(panel, castingPending(), { words: PANEL_WORDS,
            selectedIndex: null, onCastOpen,
        });
        panel.querySelector('.turn-option-cast').click();
        expect(onCastOpen).toHaveBeenCalled();

        battle.renderTurnPanel(panel, castingPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true,
        });
        const stage = panel.querySelector('.turn-cast-stage');
        expect(stage).not.toBeNull();
        expect(panel.querySelector('.turn-option-cast')
            .getAttribute('aria-expanded')).toBe('true');
        // The gate: a declared cast with no spell picked cannot be taken.
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        // Nothing is pre-selected — the pick is the player's, always.
        stage.querySelectorAll('.turn-spell').forEach((spell) => {
            expect(spell.getAttribute('aria-pressed')).toBe('false');
        });
    });

    test('the stage lists known spells, the unavailable ones with the reason', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, castingPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true,
        });
        const spells = panel.querySelectorAll('.turn-spell');
        expect(spells).toHaveLength(3);
        expect(spells[0].textContent).toContain('Fire Missile');
        expect(spells[0].textContent).toContain('1 mana');
        expect(spells[0].textContent).toContain('61%');
        expect(spells[0].disabled).toBe(false);
        const bolt = spells[2];
        expect(bolt.textContent).toContain('Lightning Bolt');
        expect(bolt.textContent).toContain('needs 5 mana, 4 left');
        expect(bolt.disabled).toBe(true);
        // The AI's advice reaches the spell it favours, as advice only.
        expect(spells[0].querySelector('.turn-option-ai-pick').textContent)
            .toBe('turn_panel.ai_pick');
    });

    test('picking a spell selects its candidate and ungates the confirm', () => {
        const panel = panelNode();
        const onCastPick = jest.fn();
        battle.renderTurnPanel(panel, castingPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true, onCastPick,
        });
        panel.querySelectorAll('.turn-spell')[1].click();
        // Shield is candidate index 2 in the pending menu, and has one target.
        expect(onCastPick).toHaveBeenCalledWith(
            expect.objectContaining({ row: 'recipe-shield', hex: null }), 2
        );

        const onConfirm = jest.fn();
        battle.renderTurnPanel(panel, castingPending(), { words: PANEL_WORDS,
            selectedIndex: 2, castOpen: true, onConfirm,
        });
        expect(panel.querySelectorAll('.turn-spell')[1]
            .getAttribute('aria-pressed')).toBe('true');
        const confirm = panel.querySelector('.turn-confirm');
        expect(confirm.disabled).toBe(false);
        confirm.click();
        expect(onConfirm).toHaveBeenCalledWith(
            expect.objectContaining({ letter: 'h', spell_key: 'shield' })
        );
    });

    test('standing down closes the stage and clears the cast', () => {
        const panel = panelNode();
        const onCastClose = jest.fn();
        battle.renderTurnPanel(panel, castingPending(), { words: PANEL_WORDS,
            selectedIndex: 2, castOpen: true, onCastClose,
        });
        const standDown = panel.querySelector('.turn-cast-standdown');
        expect(standDown).not.toBeNull();
        standDown.click();
        expect(onCastClose).toHaveBeenCalled();
    });

    test('the page drives the whole cast flow through to the post', async () => {
        // End to end through initBattlePage: declare, pick, confirm — and
        // the posted body carries the spell the player chose.
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">1</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"
                ></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(castingPending())}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused', turn: 2,
                view: sampleState([sampleCombatant()]),
                events: [], seats: [], pending: null,
            }),
        });
        require('../api.js');

        const panel = document.getElementById('turn-panel');
        panel.querySelector('.turn-option-cast').click();
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        panel.querySelectorAll('.turn-spell')[0].click();
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 2,
            letter: 'h', target_id: 9, spell_key: 'fire_missile',
        });
    });

    test('closing the stage drops the spell the player had picked', () => {
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">1</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"
                ></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(castingPending())}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage();
        const panel = document.getElementById('turn-panel');
        panel.querySelector('.turn-option-cast').click();
        panel.querySelectorAll('.turn-spell')[0].click();
        panel.querySelector('.turn-cast-standdown').click();
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
        // No hidden selection survives the stand-down.
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
    });

    // A classic wizard's pending menu (#263): one pool named ST, and the
    // SAME spell offered at each figure it can be aimed at — the shape that
    // used to collapse to one button and cast at the wrong foe.
    function classicCastingPending(overrides = {}) {
        return Object.assign(castingPending(), {
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.4,
                  rationale: 'Close the gap', target_id: null, spell_key: '' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Magic Fist', score: 2.0,
                  rationale: 'chosen', target_id: '2', spell_key: 'magic_fist' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Magic Fist', score: 0,
                  rationale: 'not chosen', target_id: '3',
                  spell_key: 'magic_fist' },
            ],
            magic: {
                pool_label: 'ST',
                pool: 12,
                max_pool: 12,
                casts: castsFrom([
                    { key: 'magic_fist', target_id: '2',
                      name: 'Magic Fist', target_name: 'Bram', cost: 'Missile — 3 ST',
                      note: '50% on 3d6 \u2264 adjDX 10, before the range to aim',
                      castable: true, reason: '' },
                    { key: 'magic_fist', target_id: '3',
                      name: 'Magic Fist', target_name: 'Cyn', cost: 'Missile — 3 ST',
                      note: '50% on 3d6 \u2264 adjDX 10, before the range to aim',
                      castable: true, reason: '' },
                    { key: 'staff', target_id: null, name: 'Staff',
                      cost: 'Special — 5 ST', note: '', castable: false,
                      reason: 'nothing this spell can be cast at' },
                ]),
            },
        }, overrides);
    }

    test('the pool is printed under the name the server gave it', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, classicCastingPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true,
        });
        const cast = panel.querySelector('.turn-option-cast');
        expect(cast.textContent).toContain('turn_panel.pool 12 12 ST');
        expect(cast.textContent).not.toContain('Mana');
        expect(panel.querySelector('.turn-cast-pool').textContent)
            .toContain('turn_panel.pool 12 12 ST');
        expect(panel.querySelector('.turn-cast-pool').textContent)
            .not.toContain('Mana');
    });

    const targets = (panel) => Array.from(panel.querySelectorAll('.turn-craft-target-figure'));

    test('one spell aimed at two foes is one row that asks which (#263, #365)', () => {
        const panel = panelNode();
        const onCastPick = jest.fn();
        const drawn = (options) => battle.renderTurnPanel(panel, classicCastingPending(), {
            words: PANEL_WORDS, selectedIndex: null, castOpen: true, onCastPick, ...options,
        });
        drawn();
        const spells = panel.querySelectorAll('.turn-spell');
        expect(spells).toHaveLength(2);
        expect(spells[0].querySelector('.turn-spell-name').textContent).toBe('Magic Fist');
        expect(spells[0].disabled).toBe(false);
        expect(spells[1].disabled).toBe(true);
        expect(spells[1].textContent).toContain('nothing this spell can be cast at');
        expect(targets(panel)).toEqual([]);
        // Opening it chooses nobody.
        spells[0].click();
        expect(onCastPick).toHaveBeenLastCalledWith(openAt('recipe-magic_fist'), null);

        drawn({ castPick: openAt('recipe-magic_fist') });
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        expect(panel.querySelector('.turn-cast-note').textContent)
            .toBe('turn_panel.pick_target');
        expect(panel.querySelector('.turn-craft-target').getAttribute('aria-label'))
            .toBe('turn_panel.cast_target_group Magic Fist');
        expect(targets(panel).map((button) => button.textContent)).toEqual([
            `Bram ${PANEL_WORDS.ai_pick}`, 'Cyn',
        ]);
        // Each is its own candidate, 1 at Bram and 2 at Cyn: the collapse
        // this fixed cast at whichever came last.
        targets(panel).forEach((button) => button.click());
        expect(onCastPick.mock.calls.slice(1).map((call) => call[1])).toEqual([1, 2]);

        drawn({ selectedIndex: 2 });
        expect(targets(panel).map((button) => button.getAttribute('aria-pressed')))
            .toEqual(['false', 'true']);
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
        // A classic spell takes no hex, and the target says all there is.
        expect(panel.querySelector('.turn-cast-hex')).toBeNull();
        expect(panel.querySelector('.turn-cast-note')).toBeNull();
        // The open spell pressed again closes.
        panel.querySelector('.turn-spell').click();
        expect(onCastPick).toHaveBeenLastCalledWith(null, null);
    });

    test('a target says what sets it apart: its cost, its odds, why it is out (#372)', () => {
        const pending = classicCastingPending();
        const row = (id, fields) => ({
            key: 'magic_fist', target_id: id, name: 'Magic Fist', cost: '3 ST', note: '50%',
            castable: true, reason: '', ...fields,
        });
        pending.magic.casts = castsFrom([
            row('2', { target_name: 'Bram' }),
            row('3', { target_name: 'Cyn', cost: '4 ST', note: '38%' }),
            row('4', { target_name: 'Dorn', castable: false, reason: 'already on them' }),
        ]);
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,
            selectedIndex: 1, castOpen: true,
        });
        expect(targets(panel).map((button) => [
            button.firstChild.textContent, button.disabled,
            Array.from(button.querySelectorAll('.turn-target-detail'))
                .map((detail) => detail.textContent),
        ])).toEqual([
            ['Bram', false, []],
            ['Cyn', false, ['4 ST', '38%']],
            ['Dorn', true, ['already on them']],
        ]);
    });

    test('the cast option counts the stage\'s rows: a spell once (#365)', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, classicCastingPending(), { words: PANEL_WORDS,
            selectedIndex: null,
        });
        expect(panel.querySelector('.turn-option-cast').textContent)
            .toContain('turn_panel.casts_ready_one');
    });

    test('a non-caster keeps the plain menu, no cast group', () => {
        const panel = panelNode();
        const pending = castingPending({
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.4, rationale: 'advice',
                  target_id: null, spell_key: '' },
            ],
            magic: null,
        });
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,  selectedIndex: null });
        expect(panel.querySelector('.turn-option-cast')).toBeNull();
        expect(panel.querySelectorAll('.turn-option')).toHaveLength(1);
    });

    test('a cast with no caster payload names the pool as the server does', () => {
        // Review of #145: the fallback named its pool 'Mana' in code, wrong
        // for a classic wizard; it reads the pending payload's configured
        // ``pool_label`` now.
        const panel = panelNode();
        const pending = castingPending({ magic: null, pool_label: 'cast_stage.strength_pool' });
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true,
        });
        expect(panel.querySelector('.turn-option-cast').textContent)
            .toContain('turn_panel.pool 0 0 cast_stage.strength_pool');
        expect(panel.querySelector('.turn-cast-pool').textContent)
            .toContain('cast_stage.strength_pool');
        expect(panel.textContent).not.toContain('Mana');
    });

    test('a caster with no castable spell this turn gets no cast group', () => {
        // Engaged in hand-to-hand, say: the letter is not on the menu even
        // though the wizard still knows spells.
        const panel = panelNode();
        const pending = castingPending({
            candidates: [
                { letter: 't', rules_letter: 't', name: 'HTH ATTACK', score: 1.1, rationale: 'advice',
                  target_id: 9, spell_key: '' },
            ],
        });
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,  selectedIndex: null });
        expect(panel.querySelector('.turn-option-cast')).toBeNull();
    });
});

/** The battle page around a pending menu, its act endpoint answering. */
function mountPage(pending, seats = []) {
    document.body.innerHTML = `
        <strong id="battle-status">Awaiting players</strong>
        <span id="battle-turn">1</span>
        <div id="battle-roster"></div>
        <svg id="battle-arena"></svg>
        <div id="battle-log"></div>
        <div id="turn-panel" hidden
             data-act-url="/tarmar/battles/1/act/"
             data-state-url="/tarmar/battles/1/state/"
            ></div>
        <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
        <script id="battle-seats" type="application/json">${JSON.stringify(seats)}</script>
        <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
        <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
    `;
    battle.initBattlePage();
    global.fetch = jest.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
            status: 'paused', turn: 2,
            view: sampleState([sampleCombatant()]),
            events: [], seats: [], pending: null,
        }),
    });
    require('../api.js');
    return document.getElementById('turn-panel');
}

/**
 * The battle page while it waits on `pending`, with the block battle.css
 * pins and the way back to the menu (tarmar-studio #359). jsdom lays nothing
 * out and has no ResizeObserver, so each test says where things stand.
 *
 * @param {Object|null} pending
 * @param {{label: string, enabled: boolean, waiting_on: string}} [readout] -
 *     what the server wrote on the Advance button
 * @param {{isDm: boolean, status: string, result: string, runs: boolean}} [page] -
 *     whether the viewer is a Game Master, the battle's status, how it came
 *     out, and whether the viewer runs it, and so has the Advance button
 * @returns {Object} the page's parts, `stand(top, bottom)` for where the
 *     panel is in the window, and `standAt(top, bottom)` for where the button
 *     that takes the choice is, the page having been scrolled there
 */
function mountWaitingPage(pending, readout = {
    label: 'Waiting', enabled: false, waiting_on: pending ? pending.display_name : '',
}, { isDm = false, status = 'Awaiting players', result = '', runs = true } = {}) {
    const resized = [];
    global.ResizeObserver = class {
        constructor(callback) { this.callback = callback; }

        observe(element) { resized.push({ element, callback: this.callback }); }
    };
    document.body.innerHTML = `
        <div id="battle-pinned" class="battle-pinned may-pin">
            ${runs ? `<button type="button" id="advance-turn" data-url="/tarmar/battles/1/advance/"
                data-waiting-on="${readout.waiting_on}" ${readout.enabled ? '' : 'disabled'}>${readout.label}</button>` : ''}
            <div id="turn-panel" hidden ${isDm ? 'data-is-dm="true"' : ''}
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"></div>
        </div>
        <div id="battle-result" tabindex="-1" ${result ? '' : 'hidden'}>${result}</div>
        <strong id="battle-status">${status}</strong>
        <span id="battle-turn">0</span>
        <div id="battle-roster"></div>
        <svg id="battle-arena"></svg>
        <div id="battle-log"></div>
        <button type="button" id="menu-return" data-finished="Battle over" data-stalemate="Nobody won" hidden></button>
        <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
        <script id="battle-seats" type="application/json">[]</script>
        <script id="battle-status-labels" type="application/json">${JSON.stringify(STATUS_CHOICES)}</script>
        <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
        <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
    `;
    const panel = document.getElementById('turn-panel');
    panel.scrollIntoView = jest.fn();
    document.getElementById('battle-result').scrollIntoView = jest.fn();
    const stand = (top, bottom) => {
        panel.getBoundingClientRect = () => ({ top, bottom });
    };
    global.fetch = jest.fn();
    battle.initBattlePage();
    return {
        panel,
        stand,
        resized,
        advance: document.getElementById('advance-turn'),
        menuReturn: document.getElementById('menu-return'),
        standAt: (top, bottom) => {
            panel.querySelector('.turn-confirm, .turn-ai-choose')
                .getBoundingClientRect = () => ({ top, bottom });
            window.dispatchEvent(new Event('scroll'));
        },
    };
}

describe('the menu is never out of reach (#359)', () => {
    const TO_MENU = 'turn_panel.to_menu Kestra';
    const pendingFor = (isYou, overrides = {}) => ({
        combatant_id: 1, turn: 1, display_name: 'Kestra', player: 'sam', is_you: isYou,
        candidates: isYou ? [
            { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.5, rationale: '', target_id: null, spell_key: '' },
            { letter: 'c', rules_letter: 'c', name: 'DODGE', score: 0.9, rationale: '', target_id: null, spell_key: '' },
        ] : [],
        ...overrides,
    });

    afterEach(() => {
        delete global.ResizeObserver;
        document.documentElement.removeAttribute('style');
    });

    test('the waiting button leads the awaited player to the menu and posts nothing', () => {
        const { advance, panel } = mountWaitingPage(pendingFor(true));
        expect(advance.disabled).toBe(false);
        expect(advance.title).toBe(TO_MENU);
        expect(advance.classList.contains('is-way-to-menu')).toBe(true);

        advance.click();

        const first = panel.querySelector('.turn-option');
        expect(document.activeElement).toBe(first);
        expect(first.classList.contains('is-led-to')).toBe(true);
        expect(global.fetch).not.toHaveBeenCalled();
        expect(advance.disabled).toBe(false);
    });

    test('it leads to the option already chosen', () => {
        const { advance, panel } = mountWaitingPage(pendingFor(true));
        panel.querySelectorAll('.turn-option')[1].click();
        advance.click();
        expect(document.activeElement.dataset.focusKey).toBe('option-1');
    });

    test('the page scrolls to a menu off the screen, and not to one on it', () => {
        const { advance, panel, stand } = mountWaitingPage(pendingFor(true));
        stand(0, 300);
        advance.click();
        expect(panel.scrollIntoView).not.toHaveBeenCalled();
        stand(-400, -100);
        advance.click();
        expect(panel.scrollIntoView).toHaveBeenCalledTimes(1);
        stand(window.innerHeight - 20, window.innerHeight + 300);
        advance.click();
        expect(panel.scrollIntoView).toHaveBeenCalledTimes(2);
    });

    test('once the battle is over it leads to the result and posts nothing (#366)', () => {
        const { advance } = mountWaitingPage(null, {
            label: 'Battle over', enabled: false, waiting_on: '',
        }, { status: 'Finished', result: 'Doris wins.' });
        const result = document.getElementById('battle-result');
        expect(advance.disabled).toBe(false);
        expect(advance.title).toBe('turn_panel.to_result');
        expect(advance.classList.contains('is-way-to-result')).toBe(true);
        expect(advance.classList.contains('is-way-to-menu')).toBe(false);
        advance.click();
        expect(result.scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
        expect(document.activeElement).toBe(result);
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('a viewer with no Advance button is told the battle is over, and led to the result (#366)', () => {
        const { menuReturn } = mountWaitingPage(null, undefined, {
            status: 'Stalemate', result: '<p>Nobody wins.</p>', runs: false,
        });
        const result = document.getElementById('battle-result');
        const stand = (top) => {
            result.firstElementChild.getBoundingClientRect = () => ({ top, bottom: top + 20 });
            result.getBoundingClientRect = () => ({ top, bottom: top + 40 });
            window.dispatchEvent(new Event('scroll'));
        };
        stand(100);
        expect(menuReturn.hidden).toBe(true);
        stand(-60);
        expect(menuReturn.hidden).toBe(false);
        expect(menuReturn.textContent).toBe('Nobody won');
        expect(menuReturn.title).toBe('turn_panel.to_result');
        menuReturn.click();
        expect(document.activeElement).toBe(result);
    });

    test('a battle over with no result to lead to leaves the button a statement', () => {
        const { advance } = mountWaitingPage(null, {
            label: 'Battle over', enabled: false, waiting_on: '',
        }, { status: 'Finished' });
        expect(advance.disabled).toBe(true);
        expect(advance.hasAttribute('title')).toBe(false);
    });

    test('a viewer who is not awaited keeps the disabled statement and no way back', () => {
        const { advance, menuReturn } = mountWaitingPage(pendingFor(false));
        expect(advance.disabled).toBe(true);
        expect(advance.hasAttribute('title')).toBe(false);
        expect(advance.classList.contains('is-way-to-menu')).toBe(false);
        window.dispatchEvent(new Event('scroll'));
        expect(menuReturn.hidden).toBe(true);
    });

    test('whoever runs the battle is led back to having the AI choose', () => {
        const { advance, menuReturn, panel, standAt } = mountWaitingPage(
            pendingFor(false), undefined, { isDm: true }
        );
        standAt(10, 40);
        expect(menuReturn.hidden).toBe(true);
        standAt(-60, -30);
        expect(menuReturn.hidden).toBe(false);
        expect(menuReturn.textContent).toBe('turn_panel.to_ai_choice Kestra');
        menuReturn.click();
        const aiChoose = panel.querySelector('.turn-ai-choose');
        expect(document.activeElement).toBe(aiChoose);
        expect(aiChoose.classList.contains('is-led-to')).toBe(true);
        // The wait is not theirs to answer from the Advance button.
        expect(advance.disabled).toBe(true);
    });

    test('a button that waits on nobody still advances the turn', async () => {
        const { advance, menuReturn } = mountWaitingPage(
            null, { label: 'Advance turn', enabled: true, waiting_on: '' }
        );
        expect(menuReturn.hidden).toBe(true);
        global.fetch = jest.fn().mockResolvedValue({ ok: false, json: async () => ({ error: 'no' }) });
        advance.click();
        await flush();
        expect(global.fetch.mock.calls[0][0]).toBe('/tarmar/battles/1/advance/');
    });

    test.each([
        ['wholly in the window', () => [100, 140], true],
        ['cut off by its bottom', (foot) => [foot - 20, foot + 20], false],
        ['below it', (foot) => [foot + 200, foot + 240], false],
        ['above it', () => [-140, -100], false],
        ['at its edge, but for rounding', (foot) => [foot - 40, foot + 0.4], true],
    ])('the way back answers to the button that takes the action, %s', (_where, at, hidden) => {
        // Where the panel is does not come into it: the panel was on the
        // screen, and its button under the window's bottom edge (#359).
        const { menuReturn, panel, stand, standAt } = mountWaitingPage(pendingFor(true));
        stand(0, 2 * window.innerHeight);
        standAt(...at(window.innerHeight));
        expect(menuReturn.hidden).toBe(hidden);
        expect(menuReturn.textContent).toBe(TO_MENU);
        menuReturn.click();
        expect(document.activeElement).toBe(panel.querySelector('.turn-option'));
    });

    /** Answer the next poll with ``pending`` awaited, and wait for it. */
    async function pollBrings(pending) {
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'awaiting', turn: 0, view: sampleState([sampleCombatant()]),
                events: [], turns_html: [], seats: [], pending,
                advance: {
                    label: `Waiting on ${pending.display_name}`, enabled: false,
                    waiting_on: pending.display_name,
                },
            }),
        });
        await jest.advanceTimersByTimeAsync(2100);
    }

    test('the button follows the pause from this viewer to another', async () => {
        jest.useFakeTimers();
        try {
            const { advance, menuReturn, standAt } = mountWaitingPage(pendingFor(true));
            standAt(-140, -100);
            await pollBrings(pendingFor(false, { combatant_id: 2, display_name: 'Bram' }));
            expect(advance.textContent).toBe('Waiting on Bram');
            expect(advance.dataset.waitingOn).toBe('Bram');
            expect(advance.disabled).toBe(true);
            expect(advance.hasAttribute('title')).toBe(false);
            expect(menuReturn.hidden).toBe(true);
        } finally {
            jest.useRealTimers();
        }
    });

    test.each([
        ['on the screen', { top: 100, bottom: 140 }, true],
        ['off the screen', { top: -140, bottom: -100 }, false],
    ])('a menu that arrives %s is judged as it is drawn', async (_where, at, hidden) => {
        // Waiting a frame for an observer flashed the way back over a menu
        // in plain sight.
        jest.useFakeTimers();
        const measure = jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect')
            .mockReturnValue(at);
        try {
            const { menuReturn } = mountWaitingPage(pendingFor(false));
            expect(menuReturn.hidden).toBe(true);
            await pollBrings(pendingFor(true, { combatant_id: 2 }));
            expect(menuReturn.hidden).toBe(hidden);
        } finally {
            measure.mockRestore();
            jest.useRealTimers();
        }
    });

    test('a repaint keeps the ring on what the page led to, and on nothing else', () => {
        const { advance, panel } = mountWaitingPage(pendingFor(true));
        const draw = (selectedIndex) => battle.renderTurnPanel(
            panel, pendingFor(true), { words: PANEL_WORDS, selectedIndex }
        );
        const ringed = () => Array.from(panel.querySelectorAll('.is-led-to'),
            (control) => control.dataset.focusKey);
        advance.click();
        draw(null);
        expect(ringed()).toEqual(['option-0']);
        // Gone on to another by the reader's own hand.
        panel.querySelectorAll('.turn-option')[1].focus();
        draw(1);
        expect(document.activeElement.dataset.focusKey).toBe('option-1');
        expect(ringed()).toEqual([]);
    });

    describe('pinned only where it fits', () => {
        /** What each part of the block takes, in pixels; the choices' share scrolls. */
        const BAR_AND_FOOTER = 200;
        const CHOICES = 500;
        const LEAST = 64;
        let windowHeight;
        let sticky;
        let chrome;

        beforeEach(() => {
            windowHeight = window.innerHeight;
            sticky = true;
            chrome = BAR_AND_FOOTER;
            const ownStyle = window.getComputedStyle;
            jest.spyOn(window, 'getComputedStyle').mockImplementation((element, ...rest) => {
                if (element.id === 'battle-pinned') {
                    return { position: sticky && element.classList.contains('may-pin') ? 'sticky' : 'static' };
                }
                if (element.classList.contains('turn-choices')) { return { minHeight: `${LEAST}px` }; }
                return ownStyle.call(window, element, ...rest);
            });
            jest.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function height() {
                if (this.classList.contains('turn-choices')) { return CHOICES; }
                if (this.id !== 'battle-pinned') { return 0; }
                const whole = chrome + (this.querySelector('.turn-choices') ? CHOICES : 0);
                const capped = this.style.maxHeight !== 'none' && this.classList.contains('may-pin');
                return capped ? Math.min(whole, window.innerHeight / 2) : whole;
            });
        });

        afterEach(() => {
            jest.restoreAllMocks();
            window.innerHeight = windowHeight;
        });

        const block = () => document.getElementById('battle-pinned');
        const published = () => document.documentElement.style
            .getPropertyValue('--battle-pinned-height');
        const resizeTo = (height) => {
            window.innerHeight = height;
            window.dispatchEvent(new Event('resize'));
        };
        /** The window's height that just holds the block with this much to choose from. */
        const holding = (choices) => 2 * (chrome + choices);

        test('it is pinned with room for a row of options, and says how tall it is', () => {
            window.innerHeight = holding(LEAST * 1.75);
            mountWaitingPage(pendingFor(true));
            expect(block().classList.contains('may-pin')).toBe(true);
            expect(published()).toBe(`${window.innerHeight / 2}px`);
            expect(block().style.maxHeight).toBe('');
        });

        test('it is not with less, and takes none of the window', () => {
            window.innerHeight = holding(LEAST * 1.75) - 2;
            mountWaitingPage(pendingFor(true));
            expect(block().classList.contains('may-pin')).toBe(false);
            expect(published()).toBe('0px');
        });

        test('once pinned it stays while the least of the choices fits, and one height has one answer', () => {
            window.innerHeight = holding(CHOICES);
            const { resized } = mountWaitingPage(pendingFor(true));
            const pinnedAt = (height) => {
                resizeTo(height);
                const first = block().classList.contains('may-pin');
                resized.forEach(({ callback }) => callback());
                expect(block().classList.contains('may-pin')).toBe(first);
                return first;
            };
            expect(pinnedAt(holding(LEAST))).toBe(true);
            expect(pinnedAt(holding(LEAST) - 2)).toBe(false);
            // Not back for the pixels it was let go for.
            expect(pinnedAt(holding(LEAST))).toBe(false);
            expect(pinnedAt(holding(LEAST * 1.75))).toBe(true);
        });

        test('a notice that fills the bar lets it go, and its going pins it again', () => {
            window.innerHeight = holding(LEAST * 1.75);
            const { resized } = mountWaitingPage(pendingFor(true));
            expect(resized.map(({ element }) => element.id)).toEqual(
                ['battle-pinned', 'advance-turn', 'turn-panel']
            );
            chrome += 150;
            resized[1].callback();
            expect(block().classList.contains('may-pin')).toBe(false);
            chrome -= 150;
            resized[1].callback();
            expect(block().classList.contains('may-pin')).toBe(true);
        });

        test('a window the stylesheet does not pin it in is left to the stylesheet', () => {
            sticky = false;
            window.innerHeight = 4000;
            mountWaitingPage(pendingFor(true));
            expect(block().classList.contains('may-pin')).toBe(false);
            expect(published()).toBe('0px');
        });

        test('measuring it moves neither the page nor the choices', () => {
            window.innerHeight = holding(LEAST * 1.75);
            const { panel, resized } = mountWaitingPage(pendingFor(true));
            const choices = panel.querySelector('.turn-choices');
            const scrollTo = jest.spyOn(window, 'scrollTo').mockImplementation(() => {});
            const measured = jest.spyOn(HTMLElement.prototype, 'offsetHeight', 'get');
            const height = measured.getMockImplementation();
            // Grown to its full height it scrolls nothing, and a page that
            // is shorter for a moment is scrolled back by the browser.
            window.scrollY = 900;
            choices.scrollTop = 40;
            measured.mockImplementation(function shorter() {
                window.scrollY = 300;
                if (this.style.maxHeight === 'none') { choices.scrollTop = 0; }
                return height.call(this);
            });
            try {
                resized[0].callback();
                expect(choices.scrollTop).toBe(40);
                expect(scrollTo.mock.calls).toEqual([[0, 900]]);
            } finally {
                window.scrollY = 0;
            }
        });

        test('an answer that fills the bar is fitted at once, not when the observer speaks', async () => {
            const longName = 'Kestra of the Long Name';
            jest.useFakeTimers();
            try {
                window.innerHeight = holding(LEAST * 1.75);
                const { advance } = mountWaitingPage(pendingFor(true));
                expect(block().classList.contains('may-pin')).toBe(true);
                // The button that names who is awaited is drawn last of all.
                const measured = jest.spyOn(HTMLElement.prototype, 'offsetHeight', 'get');
                const height = measured.getMockImplementation();
                measured.mockImplementation(function named() {
                    chrome = BAR_AND_FOOTER + (advance.textContent.includes(longName) ? 150 : 0);
                    return height.call(this);
                });
                await pollBrings(pendingFor(true, { display_name: longName }));
                expect(block().classList.contains('may-pin')).toBe(false);
            } finally {
                jest.useRealTimers();
            }
        });

        test('the lobby, with a bar and no menu, is measured alike', () => {
            mountWaitingPage(null);
            const lobby = () => {
                document.body.innerHTML = '<div id="battle-pinned" class="battle-pinned may-pin"><div></div></div>';
                battle.initBattlePage();
                return block().classList.contains('may-pin');
            };
            window.innerHeight = 2 * BAR_AND_FOOTER;
            expect(lobby()).toBe(true);
            window.innerHeight = 2 * BAR_AND_FOOTER - 2;
            expect(lobby()).toBe(false);
        });
    });

    describe('a log line reached by its number', () => {
        const nextFrame = () => new Promise((resolve) => { requestAnimationFrame(resolve); });
        let moved;

        /** A page whose block is stuck over the line the address names. */
        function coveredLine() {
            const page = mountWaitingPage(pendingFor(true));
            const log = document.getElementById('battle-log');
            log.innerHTML = '<a href="#event-3">3</a><a href="#event-4">4</a>'
                + '<div class="battle-event" id="event-3"></div>';
            log.querySelector('.battle-event').getBoundingClientRect = () => ({ top: 5, bottom: 25 });
            const block = document.getElementById('battle-pinned');
            block.style.position = 'sticky';
            block.getBoundingClientRect = () => ({ top: 0, bottom: 300 });
            return page;
        }

        beforeEach(() => {
            moved = jest.spyOn(window, 'scrollBy').mockImplementation(() => {});
        });

        afterEach(() => {
            moved.mockRestore();
            // This page still hears the next one's keyboard: its block covers
            // nothing there.
            document.getElementById('battle-pinned').style.position = '';
            window.history.replaceState(null, '', window.location.pathname);
        });

        test('is brought out when its link is followed, and followed again', async () => {
            coveredLine();
            const link = document.querySelector('a[href="#event-3"]');
            window.location.hash = '#event-3';
            window.dispatchEvent(new HashChangeEvent('hashchange'));
            await nextFrame();
            expect(moved).toHaveBeenCalledWith(0, 5 - 300 - 12);
            // The address does not change the second time, so no hashchange.
            await nextFrame();
            moved.mockClear();
            link.click();
            await nextFrame();
            expect(moved).toHaveBeenCalledTimes(1);
        });

        test('is brought out when the page opens at it', async () => {
            window.history.replaceState(null, '', '#event-3');
            coveredLine();
            window.dispatchEvent(new Event('load'));
            await nextFrame();
            expect(moved).toHaveBeenCalledWith(0, 5 - 300 - 12);
        });
    });

    test('a footer with no box of its own lies over nothing', () => {
        // As battle.css has it in a small window with a spell open: still
        // "sticky", and at 0 to 0 as it is drawn through its parts.
        const { panel } = mountWaitingPage(pendingFor(true));
        const moved = jest.spyOn(window, 'scrollBy').mockImplementation(() => {});
        const footer = panel.querySelector('.turn-footer');
        footer.style.position = 'sticky';
        const option = panel.querySelector('.turn-option');
        option.getBoundingClientRect = () => ({ top: -0.4, bottom: 89.6 });
        try {
            footer.getBoundingClientRect = () => ({ top: 0, bottom: 0 });
            option.focus();
            expect(moved).not.toHaveBeenCalled();
            option.blur();
            // With a box over the option, it is brought out from behind it.
            footer.getBoundingClientRect = () => ({ top: 60, bottom: 100 });
            option.focus();
            expect(moved).toHaveBeenCalledWith(0, 89.6 - 60 + 12);
        } finally {
            moved.mockRestore();
            // As above: this page still hears the next one's keyboard.
            footer.style.position = '';
        }
    });

    test('what an option does with a hex is read before the button that takes it', () => {
        const { panel } = mountWaitingPage(null);
        const pending = pendingFor(true);
        pending.candidates[0].destinations = [{ q: 0, r: 1 }];
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS, selectedIndex: 0 });
        const footer = Array.from(panel.querySelector('.turn-footer').children, (part) => part.className);
        expect(footer[0]).toBe('turn-destination');
        expect(footer[1]).toContain('turn-confirm');
    });

    test('the action is taken from the footer, outside what scrolls', () => {
        const { panel } = mountWaitingPage(pendingFor(true));
        const parts = Array.from(panel.children).map((part) => part.classList[0]);
        expect(parts).toEqual(['turn-prompt', 'turn-choices', 'turn-footer']);
        expect(panel.querySelector('.turn-footer .turn-confirm')).not.toBeNull();
        expect(panel.querySelector('.turn-choices .turn-options')).not.toBeNull();
    });

    test('a repaint keeps the spells where they stood when the options above them grow', () => {
        const { panel } = mountWaitingPage(null);
        const pending = pendingFor(true, {
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.5, rationale: '', target_id: null, spell_key: '' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Bolt', score: 1, rationale: '', target_id: 2, spell_key: 'bolt' },
            ],
            magic: {
                pool_label: 'Mana', pool: 8, max_pool: 10,
                casts: castsFrom([{ key: 'bolt', target_id: 2, name: 'Bolt', cost: '1 mana', note: '', castable: true, reason: '' }]),
            },
        });
        // MOVE's card is half off the top of the choices, and the spell is in
        // view below it; the scoring makes MOVE's card 50 pixels taller.
        let spellTop = 40;
        const measure = jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect')
            .mockImplementation(function rect() {
                if (this.classList.contains('turn-choices')) { return { top: 0, bottom: 100 }; }
                if (this.classList.contains('turn-spell')) { return { top: spellTop, bottom: spellTop + 30 }; }
                return { top: -20, bottom: 30 };
            });
        const draw = (showScoring) => battle.renderTurnPanel(
            panel, pending, { words: PANEL_WORDS, castOpen: true, showScoring }
        );
        try {
            draw(false);
            const choices = panel.querySelector('.turn-choices');
            choices.scrollTop = 120;
            // The spell as it stands keeps its place; the one drawn next is
            // 50 lower in a box that starts at its top.
            choices.querySelector('.turn-spell').getBoundingClientRect = () => ({ top: 40, bottom: 70 });
            spellTop = 90;
            draw(true);
            expect(panel.querySelector('.turn-choices').scrollTop).toBe(50);
        } finally {
            measure.mockRestore();
        }
    });

    test('a repaint of the same menu takes focus back without scrolling the page', () => {
        const { panel } = mountWaitingPage(pendingFor(true));
        const focus = jest.spyOn(HTMLElement.prototype, 'focus');
        const draw = (pending) => battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS });
        try {
            panel.querySelector('.turn-option').focus();
            draw(pendingFor(true));
            expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
            // Another turn's menu is news, and is brought to the reader.
            draw(pendingFor(true, { turn: 2 }));
            expect(focus).toHaveBeenLastCalledWith({ preventScroll: false });
        } finally {
            focus.mockRestore();
        }
    });
});

describe('pushing mana into a cast (#960)', () => {
    // A caster's menu as the engine builds it with Push rules: the plain
    // Fire Missile (the AI's pick), then one pushed copy per amount the
    // rules allow, last on the menu and never the AI's.
    function pushPending() {
        return {
            combatant_id: 4,
            turn: 2,
            display_name: 'Ysolde Fenner',
            player: 'playeruser',
            is_you: true,
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.4,
                  rationale: 'Close the gap', target_id: null, spell_key: '' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Fire Missile', score: 2.4,
                  rationale: 'P(land) 61%', target_id: 9,
                  spell_key: 'fire_missile', ai_choice: true },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Shield', score: 0.9,
                  rationale: 'buff', target_id: null, spell_key: 'shield' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Fire Missile (PUSH 1 MANA)',
                  score: 0, rationale: 'Control Roll', target_id: 9,
                  spell_key: 'fire_missile', push_mana: 1,
                  cost: '2 mana (1 and 1 pushed)' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Fire Missile (PUSH 2 MANA)',
                  score: 0, rationale: 'Control Roll', target_id: 9,
                  spell_key: 'fire_missile', push_mana: 2,
                  cost: '3 mana (1 and 2 pushed)' },
            ],
            magic: {
                pool_label: 'Mana', pool: 4, max_pool: 10,
                casts: castsFrom([
                    { key: 'fire_missile', target_id: 9, name: 'Fire Missile',
                      cost: 'Elemental — 1 mana', note: '61% on 3d6',
                      castable: true, reason: '', channel: 3 },
                    { key: 'shield', target_id: null, name: 'Shield',
                      cost: 'Protection — 1 mana', note: '84% on 3d6',
                      castable: true, reason: '', channel: 2 },
                ]),
            },
        };
    }

    function panelNode() {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        return document.getElementById('turn-panel');
    }

    function amounts(panel) {
        return Array.from(panel.querySelectorAll('.turn-push-amount'))
            .map((button) => button.textContent.replace(PANEL_WORDS.ai_pick, ''));
    }

    test('a pushed copy is no spell of its own: one row, one count', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, pushPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true,
        });
        expect(panel.querySelectorAll('.turn-spell')).toHaveLength(2);
        expect(panel.querySelector('.turn-option-cast').textContent)
            .toContain('turn_panel.casts_ready 2');
    });

    test('the push control offers exactly the amounts on the menu', () => {
        const panel = panelNode();
        const drawn = (selectedIndex) => battle.renderTurnPanel(panel, pushPending(), {
            words: PANEL_WORDS, selectedIndex, castOpen: true,
        });
        // With no spell open there is none, and Shield has no pushed copies.
        [null, 2].forEach((index) => {
            drawn(index);
            expect(panel.querySelector('.turn-push')).toBeNull();
        });
        drawn(1);
        expect(panel.querySelectorAll('.turn-push')).toHaveLength(1);
        expect(amounts(panel)).toEqual([
            'turn_panel.push_none', 'turn_panel.push_amount +1', 'turn_panel.push_amount +2',
        ]);
        expect(panel.querySelector('.turn-push-label').textContent)
            .toBe('turn_panel.push_label_channel 3');
        expect(panel.querySelector('.turn-push').getAttribute('aria-label'))
            .toBe('turn_panel.push_group Fire Missile');
    });

    test('the AI pick stays on the plain cast the AI chose', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, pushPending(), { words: PANEL_WORDS,
            selectedIndex: 1, castOpen: true,
        });
        const missile = panel.querySelectorAll('.turn-spell')[0];
        expect(missile.querySelector('.turn-option-ai-pick')).not.toBeNull();
        const tagged = Array.from(panel.querySelectorAll('.turn-push-amount'))
            .filter((button) => button.querySelector('.turn-option-ai-pick'))
            .map((button) => button.dataset.pushMana);
        expect(tagged).toEqual(['0']);
    });

    test('an AI that picked a pushed copy is tagged on that amount', () => {
        const pending = pushPending();
        pending.candidates[1].ai_choice = false;
        pending.candidates[4].ai_choice = true;
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,
            selectedIndex: 1, castOpen: true,
        });
        // The spell is the AI's too, so that its row says so while closed.
        const missile = panel.querySelectorAll('.turn-spell')[0];
        expect(missile.querySelector('.turn-option-ai-pick')).not.toBeNull();
        const tagged = Array.from(panel.querySelectorAll('.turn-push-amount'))
            .filter((button) => button.querySelector('.turn-option-ai-pick'))
            .map((button) => button.dataset.pushMana);
        expect(tagged).toEqual(['2']);
        // The CAST SPELL option still says the AI would cast.
        expect(panel.querySelector('.turn-option-cast .turn-option-ai-pick'))
            .not.toBeNull();
    });

    test('picking the spell selects the plain cast: no push by default', () => {
        const panel = panelNode();
        const onCastPick = jest.fn();
        battle.renderTurnPanel(panel, pushPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true, onCastPick,
        });
        panel.querySelectorAll('.turn-spell')[0].click();
        expect(onCastPick).toHaveBeenCalledWith(expect.anything(), 1);
        battle.renderTurnPanel(panel, pushPending(), { words: PANEL_WORDS,
            selectedIndex: 1, castOpen: true,
        });
        const pressed = Array.from(panel.querySelectorAll('.turn-push-amount'))
            .filter((button) => button.getAttribute('aria-pressed') === 'true')
            .map((button) => button.dataset.pushMana);
        expect(pressed).toEqual(['0']);
        expect(panel.querySelector('.turn-push-cost')).toBeNull();
    });

    test('an amount selects its copy and shows what it costs', () => {
        const panel = panelNode();
        const onSelect = jest.fn();
        battle.renderTurnPanel(panel, pushPending(), { words: PANEL_WORDS,
            selectedIndex: 1, castOpen: true, onSelect,
        });
        panel.querySelectorAll('.turn-push-amount')[2].click();
        expect(onSelect).toHaveBeenCalledWith(4);

        battle.renderTurnPanel(panel, pushPending(), { words: PANEL_WORDS,
            selectedIndex: 4, castOpen: true,
        });
        expect(panel.querySelectorAll('.turn-spell')[0]
            .getAttribute('aria-expanded')).toBe('true');
        expect(panel.querySelectorAll('.turn-push-amount')[2]
            .getAttribute('aria-pressed')).toBe('true');
        expect(panel.querySelector('.turn-push-cost').textContent)
            .toBe('turn_panel.costs 3 mana (1 and 2 pushed)');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
    });

    test('confirming a pushed cast sends the amount picked', async () => {
        const panel = mountPage(pushPending());
        panel.querySelector('.turn-option-cast').click();
        panel.querySelectorAll('.turn-spell')[0].click();
        panel.querySelectorAll('.turn-push-amount')[1].click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 2, letter: 'h', target_id: 9,
            spell_key: 'fire_missile', push_mana: 1,
        });
    });

    test('a cast with no push picked sends no push_mana', async () => {
        const panel = mountPage(pushPending());
        panel.querySelector('.turn-option-cast').click();
        panel.querySelectorAll('.turn-spell')[0].click();
        panel.querySelectorAll('.turn-push-amount')[2].click();
        panel.querySelectorAll('.turn-push-amount')[0].click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 2, letter: 'h', target_id: 9,
            spell_key: 'fire_missile',
        });
    });
});

describe('borrowing mana for a cast (tarmar-engine #28)', () => {
    // A caster with 1 mana, as the engine builds the menu with Borrowing:
    // Shield (1 mana) is castable and pushable into borrowing; Lightning
    // Bolt (3 mana) has no plain cast, only borrowing copies. Every number
    // the control prints is the server's: ``borrowed`` and ``cost``.
    function borrowPending() {
        return {
            combatant_id: 4,
            turn: 2,
            display_name: 'Ysolde Fenner',
            player: 'playeruser',
            is_you: true,
            candidates: [
                { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.4, ai_choice: true,
                  rationale: 'Close the gap', target_id: null, spell_key: '' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Shield', score: 0.9,
                  rationale: 'buff', target_id: null, spell_key: 'shield' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Shield (PUSH 1 MANA, BORROW 1 MANA)',
                  score: 0, rationale: 'debt roll', target_id: null,
                  spell_key: 'shield', push_mana: 1, borrow: true, borrowed: 1,
                  cost: '2 mana (1 and 1 pushed); borrows the 1 you lack' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Lightning Bolt (PUSH 1 MANA, BORROW 3 MANA)',
                  score: 0, rationale: 'debt roll', target_id: 9,
                  spell_key: 'lightning_bolt', push_mana: 1, borrow: true, borrowed: 3,
                  cost: '4 mana (3 and 1 pushed); borrows the 3 you lack' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Lightning Bolt (BORROW 2 MANA)',
                  score: 0, rationale: 'debt roll', target_id: 9,
                  spell_key: 'lightning_bolt', borrow: true, borrowed: 2,
                  cost: '3 mana; borrows the 2 you lack' },
            ],
            magic: {
                pool_label: 'Mana', pool: 1, max_pool: 10, owed: 2,
                casts: castsFrom([
                    { key: 'shield', target_id: null, name: 'Shield',
                      cost: 'Protection — 1 mana', note: '84% on 3d6',
                      castable: true, reason: '', channel: null,
                      borrowable: false, shortfall: 0 },
                    { key: 'lightning_bolt', target_id: 9, name: 'Lightning Bolt',
                      cost: 'Elemental — 3 mana', note: '50% on 3d6',
                      castable: false, reason: 'needs 3 mana, 1 left: borrow the 2 it lacks',
                      channel: null, borrowable: true, shortfall: 2 },
                ]),
            },
        };
    }

    function panelNode() {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        return document.getElementById('turn-panel');
    }

    /** Lightning Bolt open at its one target, its mana still to be borrowed. */
    const BOLT_OPEN = openAt('recipe-lightning_bolt', { target: 'lightning_bolt\u00009' });

    function boltGroup(panel) {
        return Array.from(panel.querySelectorAll('.turn-spell-group')).find(
            (group) => group.textContent.includes('Lightning Bolt')
        );
    }

    test('a cast only borrowing pays for still opens the stage', () => {
        const pending = borrowPending();
        // No affordable cast at all: Shield gone, only borrowing copies left.
        pending.candidates = pending.candidates.filter(
            (candidate) => candidate.spell_key !== 'shield'
        );
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true, castPick: BOLT_OPEN,
        });
        expect(panel.querySelector('.turn-option-cast').textContent)
            .toContain('turn_panel.ready_borrowing 1 turn_panel.casts_ready 0');
        expect(panel.querySelectorAll('.turn-borrow')).toHaveLength(1);
    });

    test('the borrowing control lists the menu\'s copies, in the server\'s numbers', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, borrowPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true, castPick: BOLT_OPEN,
        });
        // Shield is affordable (its pushed copy borrows); only Lightning
        // Bolt is paid for by borrowing alone.
        expect(panel.querySelector('.turn-option-cast').textContent)
            .toContain('turn_panel.ready_borrowing 1 turn_panel.casts_ready_one');
        expect(panel.querySelector('.turn-cast-pool').textContent)
            .toBe('turn_panel.stage_pool turn_panel.pool_owing 10 2 1 Mana');
        const group = boltGroup(panel);
        const bolt = group.querySelector('.turn-spell');
        // Not castable on its own: the row says so, and opens to the
        // borrowing that pays for it.
        expect(bolt.disabled).toBe(false);
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        expect(bolt.querySelector('.turn-spell-note').classList).toContain('is-blocked');
        expect(bolt.querySelector('.turn-spell-note').textContent)
            .toBe('needs 3 mana, 1 left: borrow the 2 it lacks');
        expect(group.querySelector('.turn-push')).toBeNull();
        const choices = Array.from(group.querySelectorAll('.turn-borrow-amount'));
        expect(choices.map((button) => button.textContent))
            .toEqual(['turn_panel.borrow_amount 2', 'turn_panel.borrow_pushed 3 +1']);
        expect(group.querySelector('.turn-borrow-label').textContent)
            .toBe('turn_panel.borrow_label');
        expect(choices.map((button) => button.dataset.borrowed)).toEqual(['2', '3']);
        // Nothing is borrowed until the player picks.
        expect(choices.every((button) => button.getAttribute('aria-pressed') === 'false'))
            .toBe(true);
        // Shield sits beside a borrowing copy of its push, with no plain push.
        battle.renderTurnPanel(panel, borrowPending(), { words: PANEL_WORDS,
            selectedIndex: 1, castOpen: true,
        });
        const shieldGroup = Array.from(panel.querySelectorAll('.turn-spell-group'))
            .find((node) => node.textContent.includes('Shield'));
        expect(shieldGroup.querySelector('.turn-push')).toBeNull();
        expect(Array.from(shieldGroup.querySelectorAll('.turn-borrow-amount'))
            .map((button) => button.textContent)).toEqual(['turn_panel.borrow_pushed 1 +1']);
    });

    test('a borrowing copy selects its cast and shows what it costs', () => {
        const panel = panelNode();
        const onSelect = jest.fn();
        battle.renderTurnPanel(panel, borrowPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true, castPick: BOLT_OPEN, onSelect,
        });
        boltGroup(panel).querySelector('.turn-borrow-amount').click();
        expect(onSelect).toHaveBeenCalledWith(4);
        battle.renderTurnPanel(panel, borrowPending(), { words: PANEL_WORDS,
            selectedIndex: 4, castOpen: true,
        });
        const group = boltGroup(panel);
        expect(group.querySelector('.turn-spell').getAttribute('aria-expanded')).toBe('true');
        expect(group.querySelector('.turn-borrow-amount').getAttribute('aria-pressed'))
            .toBe('true');
        expect(group.querySelector('.turn-borrow-cost').textContent)
            .toBe('turn_panel.costs 3 mana; borrows the 2 you lack');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
    });

    test('confirming a borrowing copy sends borrow and its push', async () => {
        const panel = mountPage(borrowPending());
        panel.querySelector('.turn-option-cast').click();
        openSpell(panel, 'Lightning Bolt');
        boltGroup(panel).querySelectorAll('.turn-borrow-amount')[1].click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 2, letter: 'h', target_id: 9,
            spell_key: 'lightning_bolt', push_mana: 1, borrow: true,
        });
    });

    test('confirming a plain cast sends no borrow', async () => {
        const panel = mountPage(borrowPending());
        panel.querySelector('.turn-option-cast').click();
        Array.from(panel.querySelectorAll('.turn-spell'))
            .find((button) => button.textContent.includes('Shield')).click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 2, letter: 'h', target_id: null, spell_key: 'shield',
        });
    });
});

describe('a Runaway on the board (tarmar-engine #30)', () => {
    // A caster whose spell has run away, as the server describes it: the
    // card's line is battle.viewmodel._tarmar_runaway's, and the anchors are
    // the engine's menu rows with the server's plain line and cost.
    const runawayLine = 'Runaway Fire Missile: has fed for 2 turns; it takes 3 a turn from mana';

    function anchorPending() {
        return {
            combatant_id: 4,
            turn: 3,
            display_name: 'Ysolde Fenner',
            player: 'playeruser',
            is_you: true,
            candidates: [
                { letter: 'k', rules_letter: 'k', name: 'DEFEND', score: 0.3, rationale: 'Hold',
                  target_id: null, spell_key: '', ai_choice: false,
                  plain: 'Defend', cost: '' },
                { letter: 'anchor', rules_letter: 'anchor', name: 'Anchor Fire Missile', score: 10,
                  rationale: 'anchor roll 2d8 vs WIS', target_id: 4, anchor_target: 4,
                  spell_key: '', ai_choice: true,
                  plain: 'Take back control of your runaway Fire Missile: 2d8 at or under your WIS',
                  cost: '' },
                { letter: 'anchor', rules_letter: 'anchor', name: "Anchor Bram's Shield", score: 0,
                  rationale: 'Pay 2 mana', target_id: 7, anchor_target: 7,
                  spell_key: '', ai_choice: false,
                  plain: 'Help Bram take back their runaway Shield: 2d10 at or under your INT',
                  cost: '2 mana, paid whether it holds or not' },
            ],
        };
    }

    test('the card shows the server\'s Runaway line, and no line without one', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(roster, sampleState([
            sampleCombatant({
                runaway: { spell_key: 'fire_missile', line: runawayLine },
            }),
            sampleCombatant({ combatant_id: 2, runaway: null }),
        ]));
        const cards = roster.querySelectorAll('.combatant-card');
        const line = cards[0].querySelector('.combatant-runaway');
        expect(line.textContent).toBe(runawayLine);
        expect(line.dataset.spell).toBe('fire_missile');
        expect(cards[1].querySelector('.combatant-runaway')).toBeNull();
    });

    test('each anchor is a row with the server\'s line and cost', () => {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        const panel = document.getElementById('turn-panel');
        battle.renderTurnPanel(panel, anchorPending(), { words: PANEL_WORDS,  selectedIndex: null });
        const rows = panel.querySelectorAll('.turn-option-anchor');
        expect(rows).toHaveLength(2);
        expect(rows[0].querySelector('.turn-option-plain').textContent)
            .toBe('Take back control of your runaway Fire Missile: 2d8 at or under your WIS');
        expect(rows[0].querySelector('.turn-option-cost').textContent)
            .toBe('turn_panel.costs_nothing');
        expect(rows[0].querySelector('.turn-option-ai-pick')).not.toBeNull();
        expect(rows[1].querySelector('.turn-option-cost').textContent)
            .toBe('turn_panel.costs 2 mana, paid whether it holds or not');
        // Not an anchor: DEFEND carries no anchor class.
        expect(panel.querySelectorAll('.turn-option')).toHaveLength(3);
    });

    test('confirming an anchor sends whose Runaway it takes back', async () => {
        const panel = mountPage(anchorPending());
        panel.querySelectorAll('.turn-option-anchor')[1].click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 3, letter: 'anchor', target_id: 7,
            spell_key: '', anchor_target: 7,
        });
    });

    test('confirming any other option sends no anchor', async () => {
        const panel = mountPage(anchorPending());
        panel.querySelector('.turn-option').click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 3, letter: 'k', target_id: null, spell_key: '',
        });
    });
});

describe('counterspell on the board (tarmar-engine #31)', () => {
    // A wizard facing an enemy caster, as the server describes it: the
    // counters are the engine's menu rows (one per commitment the canon
    // allows), each with the server's plain line and cost, and an escalating
    // cast carries ``escalate`` with the server's line. Every word and
    // number here is invented.
    const contestLine = 'Fire Missile countered once by Ysolde; cast it again at Ysolde to press it';

    function counterPending() {
        return {
            combatant_id: 4,
            turn: 2,
            display_name: 'Ysolde Fenner',
            player: 'playeruser',
            is_you: true,
            candidates: [
                { letter: 'k', rules_letter: 'k', name: 'DEFEND', score: 0.3, rationale: 'Hold',
                  target_id: null, spell_key: '', ai_choice: true,
                  plain: 'Defend', cost: '' },
                { letter: 'counter', rules_letter: 'counter', name: 'COUNTER SPELL Bram (2 MANA)', score: 0,
                  rationale: '+1 on the opposed roll', target_id: 7, target_name: 'Bram',
                  counter_mana: 2, spell_key: '', ai_choice: false,
                  plain: "Counter Bram's spell this turn, committing 2 mana",
                  cost: '2 mana, spent whether Bram casts or not' },
                { letter: 'counter', rules_letter: 'counter', name: 'COUNTER SPELL Bram (1 MANA)', score: 0,
                  rationale: '+0 on the opposed roll', target_id: 7, target_name: 'Bram',
                  counter_mana: 1, spell_key: '', ai_choice: false,
                  plain: "Counter Bram's spell this turn, committing 1 mana",
                  cost: '1 mana, spent whether Bram casts or not' },
                { letter: 'counter', rules_letter: 'counter', name: 'COUNTER SPELL Odo (1 MANA)', score: 0,
                  rationale: '+0 on the opposed roll', target_id: 8, target_name: 'Odo',
                  counter_mana: 1, spell_key: '', ai_choice: false,
                  plain: "Counter Odo's spell this turn, committing 1 mana",
                  cost: '1 mana, spent whether Odo casts or not' },
            ],
        };
    }

    function escalationPending() {
        return {
            combatant_id: 7,
            turn: 3,
            display_name: 'Bram',
            player: 'playeruser',
            is_you: true,
            candidates: [
                { letter: 'k', rules_letter: 'k', name: 'DEFEND', score: 0.3, rationale: 'Hold',
                  target_id: null, spell_key: '', ai_choice: true,
                  plain: 'Defend', cost: '' },
                { letter: 'h', rules_letter: 'h', name: 'CAST SPELL Fire Missile', score: 0,
                  rationale: 'Press the countered Fire Missile again', target_id: 4,
                  spell_key: 'fire_missile', escalate: true, ai_choice: false,
                  plain: 'Press your countered Fire Missile again at Ysolde',
                  cost: '2 mana; a counter against it means another opposed roll' },
            ],
            magic: {
                pool_label: 'Mana', pool: 6, max_pool: 10,
                casts: castsFrom([
                    { key: 'fire_missile', target_id: 4, name: 'Fire Missile',
                      cost: 'Elemental — 2 mana', note: '74% on 3d6',
                      castable: true, reason: '', channel: null,
                      borrowable: false, shortfall: 0 },
                ]),
            },
        };
    }

    function panelNode() {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        return document.getElementById('turn-panel');
    }

    test('the card shows the server\'s contest line, and none without', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(roster, sampleState([
            sampleCombatant({
                contest: { spell_key: 'fire_missile', turns: 1, line: contestLine },
            }),
            sampleCombatant({ combatant_id: 2, contest: null }),
        ]));
        const cards = roster.querySelectorAll('.combatant-card');
        expect(cards[0].querySelector('.combatant-contest').textContent).toBe(contestLine);
        expect(cards[0].querySelector('.combatant-contest').dataset.spell)
            .toBe('fire_missile');
        expect(cards[1].querySelector('.combatant-contest')).toBeNull();
    });

    test('each enemy caster gets one counter control with the menu\'s amounts', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, counterPending(), { words: PANEL_WORDS,  selectedIndex: null });
        const controls = panel.querySelectorAll('.turn-counter');
        expect(controls).toHaveLength(2);
        expect(controls[0].getAttribute('aria-label')).toBe('turn_panel.counter_group Bram');
        expect(controls[0].querySelector('.turn-counter-label').textContent)
            .toBe('turn_panel.counter_label Bram');
        // Least commitment first, whatever order the menu listed them in.
        const amounts = Array.from(controls[0].querySelectorAll('.turn-counter-amount'));
        expect(amounts.map((button) => button.textContent))
            .toEqual(['turn_panel.counter_amount 1', 'turn_panel.counter_amount 2']);
        expect(amounts.map((button) => button.dataset.counterMana)).toEqual(['1', '2']);
        expect(amounts.every((button) => button.getAttribute('aria-pressed') === 'false'))
            .toBe(true);
        expect(controls[1].dataset.caster).toBe('8');
        // A counter is not a plain row: DEFEND is the only one.
        expect(panel.querySelectorAll('.turn-option')).toHaveLength(1);
        expect(panel.querySelector('.turn-counter-cost')).toBeNull();
    });

    test('a picked commitment is pressed and shows the server\'s cost', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, counterPending(), { words: PANEL_WORDS,  selectedIndex: 1 });
        const bram = panel.querySelector('.turn-counter');
        const pressed = bram.querySelector('[aria-pressed="true"]');
        expect(pressed.textContent).toBe('turn_panel.counter_amount 2');
        expect(bram.querySelector('.turn-counter-cost').textContent)
            .toBe('turn_panel.costs 2 mana, spent whether Bram casts or not');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
    });

    test('confirming a counter sends its caster and its commitment', async () => {
        const panel = mountPage(counterPending());
        panel.querySelectorAll('.turn-counter')[0]
            .querySelectorAll('.turn-counter-amount')[1].click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 2, letter: 'counter', target_id: 7,
            spell_key: '', counter_mana: 2,
        });
    });

    test('confirming any other option sends no counter', async () => {
        const panel = mountPage(counterPending());
        panel.querySelector('.turn-option').click();
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({
            combatant_id: 4, turn: 2, letter: 'k', target_id: null, spell_key: '',
        });
    });

    test('an escalating cast reads as pressing the countered spell again', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, escalationPending(), { words: PANEL_WORDS,
            selectedIndex: null, castOpen: true,
        });
        const spell = panel.querySelector('.turn-spell');
        expect(spell.classList.contains('is-escalation')).toBe(true);
        expect(spell.querySelector('.turn-spell-escalate').textContent)
            .toBe('Press your countered Fire Missile again at Ysolde');
    });

    test('a countered spell only borrowing pays for is marked as pressed again', () => {
        const pending = escalationPending();
        pending.candidates[1] = Object.assign(pending.candidates[1], {
            name: 'CAST SPELL Fire Missile (BORROW 1 MANA)', borrow: true, borrowed: 1,
            plain: 'Press your countered Fire Missile again at Ysolde, borrowing the 1 mana you lack',
        });
        Object.assign(pending.magic.casts[0].targets[0], {
            castable: false, reason: 'needs 2 mana, 1 left: borrow the 1 it lacks',
            borrowable: true, shortfall: 1,
        });
        pending.magic.pool = 1;
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,
            selectedIndex: 1, castOpen: true,
        });
        const spell = panel.querySelector('.turn-spell');
        expect(spell.disabled).toBe(false);
        expect(spell.classList.contains('is-escalation')).toBe(true);
        expect(spell.querySelector('.turn-spell-escalate').textContent)
            .toBe('Press your countered Fire Missile again at Ysolde, borrowing the 1 mana you lack');
        expect(panel.querySelectorAll('.turn-borrow-amount')).toHaveLength(1);
    });

    test('counter buttons carry their commitment and no push', () => {
        const panel = panelNode();
        battle.renderTurnPanel(panel, counterPending(), { words: PANEL_WORDS,  selectedIndex: null });
        const amounts = Array.from(panel.querySelectorAll('.turn-counter-amount'));
        expect(amounts.every((button) => button.dataset.pushMana === undefined)).toBe(true);
    });

    test('a cast that does not escalate carries no escalation line', () => {
        const pending = escalationPending();
        delete pending.candidates[1].escalate;
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS,  selectedIndex: null, castOpen: true });
        expect(panel.querySelector('.turn-spell-escalate')).toBeNull();
        expect(panel.querySelector('.turn-spell').classList.contains('is-escalation'))
            .toBe(false);
    });
});

describe('True Magic on the board (tarmar-engine #77, tarmar-studio #208)', () => {
    // A True mage's menu and stage, in the shapes the server sends
    // (battle.services.caster_magic): Fire Missile by its recipe and as a
    // True cast, Water Missile as a True cast alone (the mage does not know
    // it), and the workings the menu offers to begin, each with the pushed
    // and borrowing copies the engine lists last. Every word a row carries
    // is the server's; the panel's own are the fixed test words.
    const SEAR_ONE = 'working:sear:1';
    const SEAR_TWO = 'working:sear:2';
    const KNIT_ONE = 'working:knit:1';
    const FIGMENT_ONE = 'working:figment:1';
    const FIGMENT_FIVE = 'working:figment:5';
    const WAITS = 'Figment (tier 5) is granted, and waits on Channel for Mage';
    const FOE = [2, 'Foe'];
    const MAGE = [1, 'Mage'];
    const FRIEND = [3, 'Friend'];

    const option = (fields) => ({ score: 0, rationale: 'weighed', ai_choice: false, ...fields });
    const cast = (spell, extra = {}) => option({
        letter: 'h', rules_letter: 'h', name: `CAST SPELL ${spell}`, target_id: 2, target_name: 'Foe',
        spell_key: spell, plain: `Cast ${spell} at Foe`, cost: `cost of ${spell}`, ...extra,
    });
    const craft = (working, figure, extra = {}) => option({
        letter: 'craft', rules_letter: 'craft', name: `CRAFT WORKING ${working}`,
        target_id: figure ? figure[0] : null, target_name: figure ? figure[1] : '',
        spell_key: working, plain: `Begin crafting ${working}`,
        cost: `cost of ${working}`, ...extra,
    });
    const spellRow = (spell, extra = {}) => ({
        key: spell, target_id: 2, name: spell, cost: `price of ${spell}`,
        note: `chance of ${spell}`, castable: true, reason: '', borrowable: false,
        shortfall: 0, channel: 6, ...extra,
    });
    const craftRow = (working, effect, tier, figure, extra = {}) => ({
        key: working, target_id: figure ? figure[0] : null, name: `${effect} (tier ${tier})`,
        cost: `price of ${working}`, note: `turns and drain of ${working}`,
        castable: true, reason: '', borrowable: false, shortfall: 0, channel: 6,
        effect: effect.toLowerCase(), effect_label: effect, tier, turns: 3 * tier,
        mana: tier, drain: 8 * tier, drain_pool: 'fatigue', ...extra,
    });

    function magePending(overrides = {}) {
        return {
            combatant_id: 1, turn: 2, display_name: 'Mage', player: 'sam', is_you: true,
            candidates: [
                option({ letter: 'c', rules_letter: 'c', name: 'DODGE', target_id: null, spell_key: '',
                         plain: 'Dodge', cost: '' }),
                cast('fire_missile', { ai_choice: true }),               // 1
                cast('fire_missile', { true_cast: true }),               // 2
                cast('water_missile', { true_cast: true }),              // 3
                craft(SEAR_ONE, FOE),                                    // 4
                craft(SEAR_TWO, FOE),                                    // 5
                craft(KNIT_ONE, MAGE),                                   // 6
                craft(KNIT_ONE, FRIEND),                                 // 7
                craft(FIGMENT_ONE, null),                                // 8
                cast('fire_missile', { push_mana: 1, cost: 'recipe pushed' }),               // 9
                cast('fire_missile', { push_mana: 1, true_cast: true,
                                       cost: 'true pushed, with its drain' }),               // 10
                craft(SEAR_ONE, FOE, { push_mana: 1, cost: 'sear pushed' }),                 // 11
                craft(SEAR_ONE, FOE, { push_mana: 2, borrow: true, borrowed: 1,
                                       cost: 'sear pushed and borrowing' }),                 // 12
            ],
            magic: {
                pool_label: 'Mana', pool: 4, max_pool: 10, owed: 0,
                casts: castsFrom([spellRow('fire_missile'), spellRow('fire_missile', { true_cast: true }),
                    spellRow('water_missile', { true_cast: true })]),
                craft: {
                    skill: 'Arcane', tier_cap: 2, standing: null,
                    workings: [
                        craftRow(SEAR_ONE, 'Sear', 1, FOE),
                        craftRow(SEAR_TWO, 'Sear', 2, FOE),
                        craftRow(KNIT_ONE, 'Knit', 1, MAGE, { target_name: 'Mage' }),
                        craftRow(KNIT_ONE, 'Knit', 1, FRIEND, { target_name: 'Friend' }),
                        craftRow(FIGMENT_ONE, 'Figment', 1, null),
                    ],
                    granted: [
                        { key: FIGMENT_ONE, name: 'Figment (tier 1)',
                          waits_on_channel: false, note: '' },
                        { key: FIGMENT_FIVE, name: 'Figment (tier 5)',
                          waits_on_channel: true, note: WAITS },
                    ],
                },
            },
            ...overrides,
        };
    }

    // The same mage a turn into Sear with two mana pushed, its latest craft
    // action having named the Orc: the menu holds the continuation once per
    // figure it may name, and no working to begin.
    const SEAR_GOES_ON = 'Go on crafting Sear (tier 1): turn 2 of 3';
    function craftingPending({ figures = [FOE, [5, 'Orc']], named = 5, offered = true } = {}) {
        return {
            combatant_id: 1, turn: 3, display_name: 'Mage', player: 'sam', is_you: true,
            candidates: [
                option({ letter: 'c', rules_letter: 'c', name: 'DODGE', target_id: null, spell_key: '',
                         plain: 'Dodge', cost: '' }),
                cast('shield', { target_id: null, target_name: '' }),
                ...figures.map((figure) => craft(SEAR_ONE, figure, {
                    name: 'CRAFT WORKING Sear (tier 1) (PUSH 2 MANA)', push_mana: 2,
                    plain: `${SEAR_GOES_ON}, aimed at ${figure[1]}`,
                    cost: '1 mana this turn, 1 of 3 gathered so far',
                })),
            ],
            magic: {
                pool_label: 'Mana', pool: 9, max_pool: 10, owed: 0,
                casts: castsFrom([spellRow('shield', { target_id: null })]),
                craft: {
                    skill: 'Arcane', tier_cap: 2, workings: [], granted: [],
                    standing: {
                        key: SEAR_ONE, name: 'Sear (tier 1)', turn: 2, turns: 3,
                        gathered: 1, mana: 3, push_mana: 2, borrow: false,
                        target_id: named, line: SEAR_GOES_ON, offered,
                    },
                },
            },
        };
    }

    function panelNode() {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        return document.getElementById('turn-panel');
    }

    function drawn(pending, options = {}) {
        const panel = panelNode();
        battle.renderTurnPanel(panel, pending, {
            words: PANEL_WORDS, selectedIndex: null, castOpen: true, ...options,
        });
        return panel;
    }

    /** The same panel drawn again, as the page redraws it over a new answer. */
    function redrawn(panel, pending, options = {}) {
        battle.renderTurnPanel(panel, pending, {
            words: PANEL_WORDS, selectedIndex: null, castOpen: true, ...options,
        });
        return panel;
    }

    // A True cast only borrowing pays for: no cast of it from the pool is on
    // the menu, and its row says what it lacks.
    const BORROWED_TRUE_CAST = cast('water_missile', {
        true_cast: true, borrow: true, borrowed: 1, cost: 'true cast, borrowing',
    });
    const BORROWED_TRUE_ROW = spellRow('water_missile', {
        true_cast: true, castable: false, borrowable: true, shortfall: 1,
        reason: 'needs 2 mana, 1 left',
    });

    /** What the cast option says of the pool and of what is ready. */
    const castAdvice = (panel) => panel
        .querySelector('.turn-option-cast .turn-option-advice').textContent;
    const POOL = 'turn_panel.cast_advice turn_panel.pool 10 4 Mana ';

    const tierOf = (panel, working) => panel.querySelector(
        `.turn-craft-tier[data-working="${working}"]`
    );
    const figures = (panel) => Array.from(panel.querySelectorAll('.turn-craft-target-figure'));
    const pressed = (nodes) => nodes
        .filter((node) => node.getAttribute('aria-pressed') === 'true')
        .map((node) => node.textContent);
    const focusKeys = (scope, selector) => Array.from(scope.querySelectorAll(selector))
        .map((node) => node.dataset.focusKey);

    async function sentBody() {
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        return JSON.parse(global.fetch.mock.calls[0][1].body);
    }

    describe('a True cast', () => {
        test('has a row of its own beside the same spell\'s recipe cast', () => {
            const panel = drawn(magePending());
            const rows = Array.from(panel.querySelectorAll('.turn-spell'));
            expect(rows.map((row) => row.querySelector('.turn-spell-name').textContent))
                .toEqual(['fire_missile', 'fire_missile', 'water_missile']);
            expect(rows.map((row) => row.classList.contains('turn-true-cast')))
                .toEqual([false, true, true]);
            expect(rows[0].querySelector('.turn-spell-true')).toBeNull();
            expect(rows[1].querySelector('.turn-spell-true').textContent)
                .toBe('turn_panel.true_cast_tag');
            // Each row stands for its own option of the menu, and the AI's
            // pick, the recipe cast, is tagged on that row alone.
            expect(rows.map((row) => row.dataset.focusKey))
                .toEqual([
                    'spell-recipe-fire_missile', 'spell-true-fire_missile',
                    'spell-true-water_missile',
                ]);
            expect(rows.map((row) => Boolean(row.querySelector('.turn-option-ai-pick'))))
                .toEqual([true, false, false]);
        });

        test('keeps its own pushed copies, and the recipe cast its own', () => {
            const amounts = (index) => focusKeys(
                drawn(magePending(), { selectedIndex: index }), '.turn-push-amount'
            );
            expect(amounts(1)).toEqual(['push-1', 'push-9']);
            expect(amounts(2)).toEqual(['push-2', 'push-10']);
            const panel = drawn(magePending(), { selectedIndex: 10 });
            const groups = Array.from(panel.querySelectorAll('.turn-spell-group'));
            expect(groups).toHaveLength(1);
            // The pushed True cast selected is the True row selected, with
            // the server's cost for it, drain and all; the recipe row is not.
            expect(panel.querySelectorAll('.turn-spell[aria-expanded="true"]')).toHaveLength(1);
            expect(groups[0].querySelector('.turn-true-cast').getAttribute('aria-expanded'))
                .toBe('true');
            expect(groups[0].querySelector('.turn-push-cost').textContent)
                .toBe('turn_panel.costs true pushed, with its drain');
        });

        test('of a known spell is sent as a True cast', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            panel.querySelectorAll('.turn-spell')[1].click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'h', target_id: 2,
                spell_key: 'fire_missile', true_cast: true,
            });
        });

        test('of a spell the mage does not know is sent as a True cast', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            panel.querySelectorAll('.turn-spell')[2].click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'h', target_id: 2,
                spell_key: 'water_missile', true_cast: true,
            });
        });

        test('pushed is sent with its push and its mark', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            panel.querySelectorAll('.turn-spell')[1].click();
            panel.querySelectorAll('.turn-push-amount')[1].click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'h', target_id: 2,
                spell_key: 'fire_missile', push_mana: 1, true_cast: true,
            });
        });

        test('is not sent for the recipe cast of the same spell', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            panel.querySelectorAll('.turn-spell')[0].click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'h', target_id: 2,
                spell_key: 'fire_missile',
            });
        });

        test('counts as a cast ready, and workings to craft are named apart', () => {
            const panel = drawn(magePending(), { castOpen: false });
            // casts_ready 3: the recipe cast and the two True casts.
            expect(castAdvice(panel))
                .toBe(`${POOL}turn_panel.ready_crafting turn_panel.casts_ready 3`);
            expect(panel.querySelector('.turn-option-cast .turn-option-letter').textContent)
                .toBe('h');
        });

        test('only borrowing pays for is counted with the casts by borrowing', () => {
            const pending = magePending();
            pending.candidates[3] = BORROWED_TRUE_CAST;
            pending.magic.casts[2] = castsFrom([BORROWED_TRUE_ROW])[0];
            // count, ready: one by borrowing, beside the recipe cast and the
            // True cast of the same spell.
            expect(castAdvice(drawn(pending, { castOpen: false }))).toBe(
                `${POOL}turn_panel.ready_crafting `
                + 'turn_panel.ready_borrowing 1 turn_panel.casts_ready 2'
            );
        });

        test('only borrowing pays for opens the stage with nothing else to cast', async () => {
            const pending = magePending({
                candidates: [magePending().candidates[0], BORROWED_TRUE_CAST],
            });
            pending.magic.casts = castsFrom([BORROWED_TRUE_ROW]);
            pending.magic.craft.workings = [];
            pending.magic.craft.granted = [];
            const panel = mountPage(pending);
            expect(castAdvice(panel))
                .toBe(`${POOL}turn_panel.ready_borrowing 1 turn_panel.casts_ready 0`);
            panel.querySelector('.turn-option-cast').click();
            const row = panel.querySelector('.turn-spell');
            expect(row.classList.contains('turn-true-cast')).toBe(true);
            expect(row.querySelector('.turn-spell-note').textContent)
                .toBe('needs 2 mana, 1 left');
            row.click();
            expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
            expect(focusKeys(panel, '.turn-borrow-amount')).toEqual(['borrow-1']);
            panel.querySelector('.turn-borrow-amount').click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'h', target_id: 2,
                spell_key: 'water_missile', borrow: true, true_cast: true,
            });
        });

        test('pushed and picked by the AI tags the option that opens the stage', () => {
            const pending = magePending();
            pending.candidates[1].ai_choice = false;
            pending.candidates[10].ai_choice = true;
            const panel = drawn(pending, { castOpen: false });
            expect(Boolean(panel.querySelector('.turn-option-cast .turn-option-ai-pick')))
                .toBe(true);
        });
    });

    describe('the craft control', () => {
        test('lists each effect with a card per tier, in the server\'s words', () => {
            const panel = drawn(magePending());
            const control = panel.querySelector('.turn-craft');
            expect(control.getAttribute('aria-label')).toBe('turn_panel.craft_group');
            expect(control.querySelector('.turn-craft-label').textContent)
                .toBe('turn_panel.craft_label Arcane 2');
            const effects = Array.from(control.querySelectorAll('.turn-craft-effect'));
            expect(effects.map((effect) => [
                effect.querySelector('.turn-craft-effect-name').textContent,
                effect.getAttribute('aria-label'),
                Array.from(effect.querySelectorAll('.turn-craft-tier'))
                    .map((tier) => tier.dataset.working),
            ])).toEqual([
                ['Sear', 'Sear', [SEAR_ONE, SEAR_TWO]],
                // One card for Knit's tier, though the menu offers it at two figures.
                ['Knit', 'Knit', [KNIT_ONE]],
                ['Figment', 'Figment', [FIGMENT_ONE]],
            ]);
            const tier = tierOf(panel, SEAR_TWO);
            expect(tier.querySelector('.turn-spell-name').textContent)
                .toBe('turn_panel.craft_tier 2');
            expect(tier.querySelector('.turn-spell-cost').textContent)
                .toBe(`price of ${SEAR_TWO}`);
            expect(tier.querySelector('.turn-spell-note').textContent)
                .toBe(`turns and drain of ${SEAR_TWO}`);
            // Nothing is open, and nothing chosen, until the reader picks.
            expect(pressed(Array.from(control.querySelectorAll('.turn-craft-tier')))).toEqual([]);
            expect(control.querySelector('.turn-craft-target')).toBeNull();
            expect(control.querySelector('.turn-push')).toBeNull();
            expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
            // A working is no spell row.
            expect(panel.querySelectorAll('.turn-spell')).toHaveLength(3);
        });

        test('alone on the menu is what the cast option says is there', () => {
            // No cast is ready and none is to be had by borrowing: the mage
            // may only begin a working, and the option says so in a sentence
            // of its own, not "0 casts ready, and workings to craft".
            const pending = magePending();
            pending.candidates = pending.candidates
                .filter((candidate) => candidate.letter !== 'h');
            pending.magic.casts = [];
            const panel = drawn(pending, { castOpen: false });
            expect(castAdvice(panel)).toBe(`${POOL}turn_panel.ready_crafting_only`);
            expect(panel.querySelector('.turn-option-cast .turn-option-letter').textContent)
                .toBe('craft');
            // A cast to be had by borrowing is a cast to make: it is counted,
            // and the workings are named beside it.
            pending.candidates.push(BORROWED_TRUE_CAST);
            pending.magic.casts = castsFrom([BORROWED_TRUE_ROW]);
            expect(castAdvice(drawn(pending, { castOpen: false }))).toBe(
                `${POOL}turn_panel.ready_crafting `
                + 'turn_panel.ready_borrowing 1 turn_panel.casts_ready 0'
            );
        });

        test('says a lifted tier cap is lifted', () => {
            const pending = magePending();
            pending.magic.craft.tier_cap = null;
            expect(drawn(pending).querySelector('.turn-craft-label').textContent)
                .toBe('turn_panel.craft_label_uncapped Arcane');
        });

        test('marks a granted working, and says which grant waits on Channel', () => {
            const panel = drawn(magePending());
            expect(tierOf(panel, FIGMENT_ONE).querySelector('.turn-craft-granted').textContent)
                .toBe('turn_panel.craft_granted');
            expect(tierOf(panel, SEAR_ONE).querySelector('.turn-craft-granted')).toBeNull();
            // The grant past the cap has no card: the menu offers no craft
            // of it. The server's sentence says what it waits on.
            expect(tierOf(panel, FIGMENT_FIVE)).toBeNull();
            const waits = panel.querySelectorAll('.turn-craft-waits');
            expect(waits).toHaveLength(1);
            expect(waits[0].textContent).toBe(WAITS);
            expect(waits[0].dataset.working).toBe(FIGMENT_FIVE);
        });

        test('with no working to begin is the waiting grant\'s note, under no label', () => {
            // A craft stands, so the menu offers no working to begin; Shield
            // is ready, so the stage opens, and a grant waits on Channel.
            const pending = craftingPending();
            pending.magic.craft.granted = [
                { key: FIGMENT_FIVE, name: 'Figment (tier 5)',
                  waits_on_channel: true, note: WAITS },
            ];
            const control = drawn(pending).querySelector('.turn-craft');
            expect(control.getAttribute('aria-label')).toBe('turn_panel.craft_group');
            expect(Array.from(control.children).map((child) => child.className))
                .toEqual(['turn-craft-waits']);
            expect(control.textContent).toBe(WAITS);
            // With no grant waiting either, there is no control to draw.
            expect(drawn(craftingPending()).querySelector('.turn-craft')).toBeNull();
        });

        test('shows a figure nothing it was not granted', () => {
            const pending = magePending();
            pending.magic.craft.granted = [];
            const panel = drawn(pending);
            expect(panel.querySelector('.turn-craft-granted')).toBeNull();
            expect(panel.querySelector('.turn-craft-waits')).toBeNull();
        });

        test('is not drawn for a caster who is no True mage', () => {
            const pending = magePending();
            pending.magic.craft = null;
            pending.magic.casts = pending.magic.casts.slice(0, 1);
            pending.candidates = pending.candidates.slice(0, 2);
            const panel = drawn(pending);
            expect(panel.querySelector('.turn-craft')).toBeNull();
            expect(panel.querySelectorAll('.turn-spell')).toHaveLength(1);
        });

        test('a tier naming one figure selects its craft and opens its controls', () => {
            const onCraftPick = jest.fn();
            tierOf(drawn(magePending(), { onCraftPick }), SEAR_ONE).click();
            expect(onCraftPick).toHaveBeenCalledWith(
                { working: SEAR_ONE, row: `${SEAR_ONE}\u00002` }, 4
            );

            const panel = drawn(magePending(), { selectedIndex: 4 });
            expect(tierOf(panel, SEAR_ONE).getAttribute('aria-pressed')).toBe('true');
            expect(tierOf(panel, SEAR_TWO).getAttribute('aria-pressed')).toBe('false');
            expect(pressed(figures(panel))).toEqual(['Foe']);
            // What the tier opens sits with its own effect's tiers.
            expect(Array.from(panel.querySelectorAll('.turn-craft-picked'))
                .map((opened) => opened.parentElement.dataset.effect)).toEqual(['sear']);
            expect(panel.querySelector('.turn-craft-target').getAttribute('aria-label'))
                .toBe('turn_panel.craft_target_group');
            expect(panel.querySelector('.turn-craft-target-label').textContent)
                .toBe('turn_panel.craft_target_label');
            // What the craft costs, as the server wrote it for the option.
            expect(panel.querySelector('.turn-craft-cost').textContent)
                .toBe(`turn_panel.costs cost of ${SEAR_ONE}`);
            const control = panel.querySelector('.turn-craft');
            // The push control: the plain craft, and the copy the menu holds.
            expect(focusKeys(control, '.turn-push-amount')).toEqual(['push-4', 'push-11']);
            expect(control.querySelector('.turn-push-label').textContent)
                .toBe('turn_panel.push_label_channel 6');
            // The borrowing control: the menu's one borrowing copy.
            expect(Array.from(control.querySelectorAll('.turn-borrow-amount'))
                .map((button) => [button.dataset.focusKey, button.textContent]))
                .toEqual([['borrow-12', 'turn_panel.borrow_pushed 1 +2']]);
            expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
        });

        test('a pushed or borrowing craft keeps its tier open and prints its own cost', () => {
            const panel = drawn(magePending(), { selectedIndex: 12 });
            expect(tierOf(panel, SEAR_ONE).getAttribute('aria-pressed')).toBe('true');
            expect(pressed(figures(panel))).toEqual(['Foe']);
            expect(panel.querySelector('.turn-borrow-cost').textContent)
                .toBe('turn_panel.costs sear pushed and borrowing');
            // The plain craft's cost is printed only while it is the one selected.
            expect(panel.querySelector('.turn-craft-cost')).toBeNull();
        });

        test('shows no tier open while an option that is no craft is selected', () => {
            // The reader's pick of a tier is for a menu with nothing selected.
            const panel = drawn(magePending(), {
                selectedIndex: 1, craftPick: { working: KNIT_ONE, row: null },
            });
            expect(pressed(Array.from(panel.querySelectorAll('.turn-craft-tier')))).toEqual([]);
            expect(figures(panel)).toHaveLength(0);
        });

        test('picking the open tier again closes it', () => {
            const onCraftPick = jest.fn();
            tierOf(drawn(magePending(), { selectedIndex: 4, onCraftPick }), SEAR_ONE).click();
            expect(onCraftPick).toHaveBeenCalledWith(null, null);
        });

        test('a tier that may name several figures waits for one to be named', () => {
            const onCraftPick = jest.fn();
            tierOf(drawn(magePending(), { onCraftPick }), KNIT_ONE).click();
            expect(onCraftPick).toHaveBeenCalledWith({ working: KNIT_ONE, row: null }, null);

            const picked = { working: KNIT_ONE, row: null };
            const panel = drawn(magePending(), { craftPick: picked, onCraftPick });
            expect(tierOf(panel, KNIT_ONE).getAttribute('aria-pressed')).toBe('true');
            expect(figures(panel).map((figure) => [figure.textContent, figure.dataset.target]))
                .toEqual([['Mage', '1'], ['Friend', '3']]);
            expect(pressed(figures(panel))).toEqual([]);
            expect(panel.querySelector('.turn-confirm').disabled).toBe(true);

            figures(panel)[1].click();
            expect(onCraftPick).toHaveBeenLastCalledWith(
                { working: KNIT_ONE, row: `${KNIT_ONE}\u00003` }, 7
            );
            expect(pressed(figures(drawn(magePending(), { selectedIndex: 7 }))))
                .toEqual(['Friend']);
        });

        test('a working that names nobody offers no figure', () => {
            const onCraftPick = jest.fn();
            tierOf(drawn(magePending(), { onCraftPick }), FIGMENT_ONE).click();
            expect(onCraftPick).toHaveBeenCalledWith(
                { working: FIGMENT_ONE, row: `${FIGMENT_ONE}\u0000` }, 8
            );
            const panel = drawn(magePending(), { selectedIndex: 8 });
            expect(panel.querySelector('.turn-craft-target')).toBeNull();
            expect(panel.querySelector('.turn-craft-cost').textContent)
                .toBe(`turn_panel.costs cost of ${FIGMENT_ONE}`);
        });

        test('a working named for a figure or for none says which', () => {
            const pending = magePending();
            pending.candidates.push(craft(FIGMENT_ONE, FOE));
            pending.magic.craft.workings.push(craftRow(FIGMENT_ONE, 'Figment', 1, FOE));
            const panel = drawn(pending, { craftPick: { working: FIGMENT_ONE, row: null } });
            expect(figures(panel).map((figure) => [figure.textContent, figure.dataset.target]))
                .toEqual([['turn_panel.craft_no_figure', ''], ['Foe', '2']]);
        });

        test('a working only borrowing pays for says what it lacks and offers the borrowing', () => {
            const pending = magePending();
            pending.candidates[5] = craft(SEAR_TWO, FOE, {
                borrow: true, borrowed: 1, cost: 'sear two, borrowing',
            });
            pending.magic.craft.workings[1] = craftRow(SEAR_TWO, 'Sear', 2, FOE, {
                castable: false, borrowable: true, shortfall: 1, reason: 'needs 2 mana, 1 left',
            });
            const onCraftPick = jest.fn();
            const note = tierOf(drawn(pending, { onCraftPick }), SEAR_TWO)
                .querySelector('.turn-spell-note');
            expect(note.textContent).toBe('needs 2 mana, 1 left');
            expect(note.classList.contains('is-blocked')).toBe(true);
            // No craft of it is paid from the pool: the tier opens, and
            // selects nothing until the borrowing is picked.
            tierOf(document, SEAR_TWO).click();
            expect(onCraftPick).toHaveBeenCalledWith(
                { working: SEAR_TWO, row: `${SEAR_TWO}\u00002` }, null
            );
            const panel = drawn(pending, {
                craftPick: { working: SEAR_TWO, row: `${SEAR_TWO}\u00002` },
            });
            expect(panel.querySelector('.turn-craft .turn-push')).toBeNull();
            expect(focusKeys(panel, '.turn-craft .turn-borrow-amount')).toEqual(['borrow-5']);
            expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        });

        test('the AI\'s pick of a working is tagged on its tier and its figure', () => {
            const pending = magePending();
            pending.candidates[1].ai_choice = false;
            pending.candidates[7].ai_choice = true;
            const panel = drawn(pending, { craftPick: { working: KNIT_ONE, row: null } });
            expect(Boolean(tierOf(panel, KNIT_ONE).querySelector('.turn-option-ai-pick')))
                .toBe(true);
            expect(Boolean(tierOf(panel, SEAR_ONE).querySelector('.turn-option-ai-pick')))
                .toBe(false);
            expect(figures(panel).map((figure) => Boolean(
                figure.querySelector('.turn-option-ai-pick')
            ))).toEqual([false, true]);
            expect(Boolean(panel.querySelector('.turn-option-cast .turn-option-ai-pick')))
                .toBe(true);
        });

        test('the page sends a craft of the tier picked, at the figure it names', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            tierOf(panel, SEAR_TWO).click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'craft', target_id: 2, spell_key: SEAR_TWO,
            });
        });

        test('the page sends the push picked, and the borrowing', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            tierOf(panel, SEAR_ONE).click();
            panel.querySelectorAll('.turn-craft .turn-push-amount')[1].click();
            expect(tierOf(panel, SEAR_ONE).getAttribute('aria-pressed')).toBe('true');
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'craft', target_id: 2,
                spell_key: SEAR_ONE, push_mana: 1,
            });

            const again = mountPage(magePending());
            again.querySelector('.turn-option-cast').click();
            tierOf(again, SEAR_ONE).click();
            again.querySelector('.turn-craft .turn-borrow-amount').click();
            again.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'craft', target_id: 2,
                spell_key: SEAR_ONE, push_mana: 2, borrow: true,
            });
        });

        test('the page holds the confirm until a working of several figures names one', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            tierOf(panel, KNIT_ONE).click();
            expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
            expect(pressed(figures(panel))).toEqual([]);
            figures(panel)[1].click();
            expect(pressed(figures(panel))).toEqual(['Friend']);
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'craft', target_id: 3, spell_key: KNIT_ONE,
            });
        });

        test('the page sends a working that names nobody with no figure', async () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            tierOf(panel, FIGMENT_ONE).click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 2, letter: 'craft', target_id: null,
                spell_key: FIGMENT_ONE,
            });
        });

        test('picking a spell closes the tier, and standing down forgets it', () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            tierOf(panel, KNIT_ONE).click();
            expect(figures(panel)).toHaveLength(2);
            // A spell picked instead: the craft control shows nothing open,
            // and does not open again when the spell is let go.
            panel.querySelectorAll('.turn-spell')[0].click();
            expect(figures(panel)).toHaveLength(0);
            panel.querySelectorAll('.turn-spell')[0].click();
            expect(figures(panel)).toHaveLength(0);

            tierOf(panel, SEAR_ONE).click();
            expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
            panel.querySelector('.turn-cast-standdown').click();
            expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
            panel.querySelector('.turn-option-cast').click();
            expect(pressed(Array.from(panel.querySelectorAll('.turn-craft-tier')))).toEqual([]);
        });

        test('a tier keeps the keyboard focus through the repaint (#646)', () => {
            const panel = mountPage(magePending());
            panel.querySelector('.turn-option-cast').click();
            tierOf(panel, KNIT_ONE).focus();
            tierOf(panel, KNIT_ONE).click();
            expect(document.activeElement).toBe(tierOf(panel, KNIT_ONE));
            figures(panel)[0].focus();
            figures(panel)[0].click();
            expect(document.activeElement).toBe(figures(panel)[0]);
            // The stage closed under it: the option that opened it takes it.
            panel.querySelector('.turn-cast-standdown').focus();
            panel.querySelector('.turn-cast-standdown').click();
            expect(document.activeElement).toBe(panel.querySelector('.turn-option-cast'));
        });

        test('a tier or a figure gone from under the focus hands it to the cast option (#646)', () => {
            const picked = { craftPick: { working: KNIT_ONE, row: null } };
            const panel = drawn(magePending(), picked);
            // The stage closed while a tier held the focus.
            tierOf(panel, KNIT_ONE).focus();
            redrawn(panel, magePending(), { castOpen: false });
            expect(document.activeElement).toBe(panel.querySelector('.turn-option-cast'));
            // The tier closed while one of its figures held the focus.
            redrawn(panel, magePending(), picked);
            figures(panel)[1].focus();
            redrawn(panel, magePending());
            expect(figures(panel)).toHaveLength(0);
            expect(document.activeElement).toBe(panel.querySelector('.turn-option-cast'));
        });

        test('a tier picked for one figure is not carried to the next figure\'s menu', async () => {
            jest.useFakeTimers();
            try {
                const panel = mountPage(magePending());
                panel.querySelector('.turn-option-cast').click();
                tierOf(panel, KNIT_ONE).click();
                expect(pressed(Array.from(panel.querySelectorAll('.turn-craft-tier'))))
                    .toHaveLength(1);
                // The pause moves to another True mage of this player's, whose
                // menu offers the same workings.
                global.fetch = jest.fn().mockResolvedValue({
                    ok: true,
                    json: async () => ({
                        status: 'awaiting', turn: 2, view: sampleState([sampleCombatant()]),
                        events: [], turns_html: [], seats: [],
                        pending: magePending({ combatant_id: 7, display_name: 'Second Mage' }),
                    }),
                });
                await jest.advanceTimersByTimeAsync(2100);
                expect(panel.querySelector('.turn-prompt').textContent).toContain('Second Mage');
                panel.querySelector('.turn-option-cast').click();
                expect(pressed(Array.from(panel.querySelectorAll('.turn-craft-tier'))))
                    .toEqual([]);
                expect(figures(panel)).toHaveLength(0);
            } finally {
                jest.useRealTimers();
            }
        });
    });

    describe('the craft that stands', () => {
        test('is one option, naming the working and its turn', () => {
            const panel = drawn(craftingPending(), { castOpen: false });
            const options = panel.querySelectorAll('.turn-option-craft');
            expect(options).toHaveLength(1);
            expect(options[0].dataset.working).toBe(SEAR_ONE);
            expect(options[0].querySelector('.turn-option-letter').textContent).toBe('craft');
            expect(options[0].querySelector('.turn-option-name').textContent)
                .toBe('CRAFT WORKING Sear (tier 1) (PUSH 2 MANA)');
            // Two figures to name: the craft's own line, and the figures beneath.
            expect(options[0].querySelector('.turn-option-plain').textContent)
                .toBe(SEAR_GOES_ON);
            expect(options[0].querySelector('.turn-option-cost').textContent)
                .toBe('turn_panel.costs 1 mana this turn, 1 of 3 gathered so far');
            expect(options[0].getAttribute('aria-pressed')).toBe('false');
            expect(figures(panel).map((figure) => figure.textContent)).toEqual(['Foe', 'Orc']);
            expect(pressed(figures(panel))).toEqual([]);
            // The continuation is no cast: Shield is the one cast ready, and
            // there is no working to begin.
            expect(panel.querySelector('.turn-option-cast .turn-option-advice').textContent)
                .toContain('turn_panel.casts_ready_one');
            expect(panel.querySelector('.turn-option-cast').textContent)
                .not.toContain('turn_panel.ready_crafting');
        });

        test('with one figure to name reads the menu\'s own line, and offers no other', () => {
            const panel = drawn(craftingPending({ figures: [FOE], named: 2 }));
            expect(panel.querySelector('.turn-option-craft .turn-option-plain').textContent)
                .toBe(`${SEAR_GOES_ON}, aimed at Foe`);
            expect(figures(panel)).toHaveLength(0);
            expect(panel.querySelector('.turn-craft-continuation')).toBeNull();
        });

        test('goes on at the figure it last named, or the menu\'s first when that is gone', () => {
            const onSelect = jest.fn();
            drawn(craftingPending(), { onSelect }).querySelector('.turn-option-craft').click();
            expect(onSelect).toHaveBeenLastCalledWith(3);
            drawn(craftingPending({ named: 9 }), { onSelect })
                .querySelector('.turn-option-craft').click();
            expect(onSelect).toHaveBeenLastCalledWith(2);
            drawn(craftingPending({ named: null }), { onSelect })
                .querySelector('.turn-option-craft').click();
            expect(onSelect).toHaveBeenLastCalledWith(2);
        });

        test('shows which figure is named, and lets another be named', () => {
            const onSelect = jest.fn();
            const panel = drawn(craftingPending(), { selectedIndex: 3, onSelect });
            expect(panel.querySelector('.turn-option-craft').getAttribute('aria-pressed'))
                .toBe('true');
            expect(pressed(figures(panel))).toEqual(['Orc']);
            figures(panel)[0].click();
            expect(onSelect).toHaveBeenLastCalledWith(2);
            // Pressing the option again lets the continuation go.
            panel.querySelector('.turn-option-craft').click();
            expect(onSelect).toHaveBeenLastCalledWith(3);
        });

        test('the AI\'s pick is tagged on the option and on its figure', () => {
            const pending = craftingPending();
            pending.candidates[2].ai_choice = true;
            const panel = drawn(pending);
            expect(Boolean(panel.querySelector('.turn-option-craft .turn-option-ai-pick')))
                .toBe(true);
            expect(figures(panel).map((figure) => Boolean(
                figure.querySelector('.turn-option-ai-pick')
            ))).toEqual([true, false]);
            expect(panel.querySelector('.turn-option-cast .turn-option-ai-pick')).toBeNull();
        });

        test('the page sends the continuation with the craft\'s push', async () => {
            const panel = mountPage(craftingPending());
            panel.querySelector('.turn-option-craft').click();
            panel.querySelector('.turn-confirm').click();
            expect(await sentBody()).toEqual({
                combatant_id: 1, turn: 3, letter: 'craft', target_id: 5,
                spell_key: SEAR_ONE, push_mana: 2,
            });
        });

        test('the page sends the figure named instead', async () => {
            const panel = mountPage(craftingPending());
            panel.querySelector('.turn-option-craft').click();
            figures(panel)[0].click();
            expect(pressed(figures(panel))).toEqual(['Foe']);
            panel.querySelector('.turn-confirm').click();
            expect((await sentBody()).target_id).toBe(2);
        });

        test('stays selected when the cast stage is opened and closed over it', () => {
            const panel = mountPage(craftingPending());
            panel.querySelector('.turn-option-craft').click();
            panel.querySelector('.turn-option-cast').click();
            panel.querySelector('.turn-cast-standdown').click();
            expect(panel.querySelector('.turn-option-craft').getAttribute('aria-pressed'))
                .toBe('true');
            expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
        });

        test('its figures keep the keyboard focus through the repaint (#646)', () => {
            const panel = mountPage(craftingPending());
            panel.querySelector('.turn-option-craft').focus();
            panel.querySelector('.turn-option-craft').click();
            expect(document.activeElement).toBe(panel.querySelector('.turn-option-craft'));
            figures(panel)[0].focus();
            figures(panel)[0].click();
            expect(document.activeElement).toBe(figures(panel)[0]);
        });

        test('withheld by the menu says why, and offers no option for it', () => {
            const panel = drawn(craftingPending({ figures: [], offered: false }));
            expect(panel.querySelector('.turn-option-craft')).toBeNull();
            const withheld = panel.querySelector('.turn-craft-withheld');
            expect(withheld.textContent).toBe(`turn_panel.craft_withheld ${SEAR_GOES_ON}`);
            expect(withheld.dataset.working).toBe(SEAR_ONE);
            // It stands in the menu itself, where no cast need be declared to read it.
            expect(withheld.parentElement.classList.contains('turn-options')).toBe(true);
            expect(drawn(craftingPending()).querySelector('.turn-craft-withheld')).toBeNull();
        });
    });

    test('the roster card shows the server\'s line for a craft, and none without', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        const line = 'Crafting Sear (tier 1), naming Foe: 1 of 3 turns done';
        battle.renderRoster(roster, sampleState([
            sampleCombatant({ crafting: { spell_key: SEAR_ONE, line } }),
            sampleCombatant({ combatant_id: 2, crafting: null }),
        ]));
        const cards = roster.querySelectorAll('.combatant-card');
        expect(cards[0].querySelector('.combatant-crafting').textContent).toBe(line);
        expect(cards[0].querySelector('.combatant-crafting').dataset.spell).toBe(SEAR_ONE);
        expect(cards[1].querySelector('.combatant-crafting')).toBeNull();
    });
});

describe('teams (#275)', () => {
    test('teamOrderOf lists teams by first appearance, skipping the free pool', () => {
        const view = sampleState([
            sampleCombatant({ combatant_id: 1, team: 'Red' }),
            sampleCombatant({ combatant_id: 2, team: '' }),
            sampleCombatant({ combatant_id: 3, team: 'Blue' }),
            sampleCombatant({ combatant_id: 4, team: 'Red' }),
        ]);
        expect(battle.teamOrderOf(view)).toEqual(['Red', 'Blue']);
    });

    test('teamTint is stable per team and null for the free pool', () => {
        const order = ['Red', 'Blue'];
        expect(battle.teamTint(order, 'Red')).toBe(battle.teamTint(order, 'Red'));
        expect(battle.teamTint(order, 'Red')).not.toBe(battle.teamTint(order, 'Blue'));
        expect(battle.teamTint(order, '')).toBeNull();
        expect(battle.teamTint(order, 'Nobody')).toBeNull();
    });

    test('arena markers wear the team tint and carry data-team', () => {
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        document.body.appendChild(svg);
        const view = sampleState([
            sampleCombatant({ combatant_id: 1, team: 'Red' }),
            sampleCombatant({ combatant_id: 2, q: 1, r: 0, team: '' }),
        ]);
        battle.renderArena(svg, view);
        const tint = battle.teamTint(['Red'], 'Red');
        const teamed = svg.querySelector('[data-combatant="1"] circle');
        const free = svg.querySelector('[data-combatant="2"] circle');
        expect(teamed.getAttribute('fill')).toBe(tint);
        // The free pool keeps the historic character blue.
        expect(free.getAttribute('fill')).toBe('#4a6da7');
        expect(svg.querySelector('[data-combatant="1"]').dataset.team).toBe('Red');
    });

    test('a teamless roster renders flat, exactly as before teams', () => {
        const roster = document.createElement('div');
        document.body.appendChild(roster);
        battle.renderRoster(roster, sampleState([
            sampleCombatant({ combatant_id: 1 }),
            sampleCombatant({ combatant_id: 2 }),
        ]));
        expect(roster.querySelectorAll('.roster-team-head')).toHaveLength(0);
        expect(roster.querySelectorAll('.combatant-card')).toHaveLength(2);
    });

    test('a teamed roster groups under headers, free pool last', () => {
        const roster = document.createElement('div');
        document.body.appendChild(roster);
        battle.renderRoster(roster, sampleState([
            sampleCombatant({ combatant_id: 1, team: 'Red' }),
            sampleCombatant({ combatant_id: 2, team: '' }),
            sampleCombatant({ combatant_id: 3, team: 'Red' }),
        ]), undefined, undefined, undefined, PANEL_WORDS);
        const heads = [...roster.querySelectorAll('.roster-team-head')];
        // The free pool's name is the page's word (tarmar-studio #334).
        expect(heads.map((head) => head.textContent)).toEqual(
            ['Red', PANEL_WORDS.free_for_all]
        );
        // The Red header wears the team's swatch; the free pool none.
        expect(heads[0].querySelector('.roster-team-swatch')).not.toBeNull();
        expect(heads[1].querySelector('.roster-team-swatch')).toBeNull();
        // Cards follow their headers: Red's two, then the free one.
        const order = [...roster.children].map((node) =>
            node.classList.contains('roster-team-head')
                ? node.textContent
                : node.dataset.combatant
        );
        expect(order).toEqual(['Red', '1', '3', PANEL_WORDS.free_for_all, '2']);
    });

    test('a free pool drawn without the panel words fails loudly', () => {
        const roster = document.createElement('div');
        expect(() => battle.renderRoster(roster, sampleState([
            sampleCombatant({ combatant_id: 1, team: 'Red' }),
            sampleCombatant({ combatant_id: 2, team: '' }),
        ]))).toThrow('no turn panel words');
    });
});

/**
 * The attribute panel on a roster card (#302).
 *
 * Everything it shows was grouped and formatted server-side; these pin the
 * two things the browser is responsible for — drawing what it was handed,
 * and keeping an opened panel open across the poll's re-render, which is
 * what stops it being a transient popup.
 */
describe('the combatant attribute panel (#302)', () => {
    const SAMPLE_DETAIL = {
        groups: [
            {
                label: 'Attributes',
                rows: [
                    { label: 'STR', value: '13', note: '' },
                    {
                        label: 'DEX',
                        value: '11',
                        note: 'armour penalty included',
                    },
                ],
            },
            {
                label: 'Attack',
                rows: [{ label: 'Weapon', value: 'Broadsword', note: '' }],
            },
        ],
    };

    function rosterWith(combatants, openDetail) {
        const roster = document.createElement('div');
        document.body.appendChild(roster);
        battle.renderRoster(
            roster, sampleState(combatants), undefined, {}, openDetail
        );
        return roster;
    }

    test('a combatant with no panel gets no disclosure at all', () => {
        const roster = rosterWith([sampleCombatant()]);
        expect(roster.querySelector('.combatant-detail')).toBeNull();
    });

    test('the panel draws every group and row the server sent', () => {
        const roster = rosterWith([
            sampleCombatant({ detail: SAMPLE_DETAIL }),
        ]);
        const panel = roster.querySelector('.combatant-detail');
        expect(panel).not.toBeNull();
        expect(panel.querySelector('summary').textContent)
            .toBe('Full attributes');
        expect([...panel.querySelectorAll('.detail-group h4')]
            .map((head) => head.textContent)).toEqual(['Attributes', 'Attack']);
        const terms = [...panel.querySelectorAll('dt')].map((t) => t.textContent);
        expect(terms).toEqual(['STR', 'DEX', 'Weapon']);
        const values = [...panel.querySelectorAll('.detail-value')]
            .map((node) => node.textContent);
        expect(values).toEqual(['13', '11', 'Broadsword']);
    });

    test("a row's note rides under its value, not in place of it", () => {
        const roster = rosterWith([
            sampleCombatant({ detail: SAMPLE_DETAIL }),
        ]);
        const notes = [...roster.querySelectorAll('.detail-note')];
        expect(notes).toHaveLength(1);
        expect(notes[0].textContent)
            .toBe('armour penalty included');
    });

    test('a panel starts closed, and starts open if it was left open', () => {
        expect(rosterWith([sampleCombatant({ detail: SAMPLE_DETAIL })])
            .querySelector('.combatant-detail').open).toBe(false);
        expect(rosterWith(
            [sampleCombatant({ detail: SAMPLE_DETAIL })], new Set([1])
        ).querySelector('.combatant-detail').open).toBe(true);
    });

    test('opening one records it so a re-render leaves it open', () => {
        const openDetail = new Set();
        const roster = rosterWith(
            [sampleCombatant({ detail: SAMPLE_DETAIL })], openDetail
        );
        const panel = roster.querySelector('.combatant-detail');
        panel.open = true;
        panel.dispatchEvent(new Event('toggle'));
        expect([...openDetail]).toEqual([1]);

        // What the two-second poll does: repaint the whole roster.
        battle.renderRoster(
            roster,
            sampleState([sampleCombatant({ detail: SAMPLE_DETAIL })]),
            undefined,
            {},
            openDetail
        );
        expect(roster.querySelector('.combatant-detail').open).toBe(true);
    });

    test('closing one forgets it, so it stays closed', () => {
        const openDetail = new Set([1]);
        const roster = rosterWith(
            [sampleCombatant({ detail: SAMPLE_DETAIL })], openDetail
        );
        const panel = roster.querySelector('.combatant-detail');
        panel.open = false;
        panel.dispatchEvent(new Event('toggle'));
        expect(openDetail.size).toBe(0);
    });

    test('only a readable figure is marked selectable on the map', () => {
        const svg = document.createElement('svg');
        document.body.appendChild(svg);
        battle.renderArena(svg, sampleState([
            sampleCombatant({ combatant_id: 1, detail: SAMPLE_DETAIL }),
            sampleCombatant({ combatant_id: 2, q: 1, r: 0 }),
        ]));
        const markers = [...svg.querySelectorAll('.arena-combatant')];
        expect(markers[0].classList.contains('is-selectable')).toBe(true);
        expect(markers[1].classList.contains('is-selectable')).toBe(false);
    });

    test('clicking a figure on the map opens its roster panel', () => {
        // jsdom implements no layout, so it has no scrollIntoView. The
        // panel opening is the behaviour under test; the scroll is comfort.
        Element.prototype.scrollIntoView = jest.fn();
        document.body.innerHTML = `
            <strong id="battle-status">Paused</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(
                sampleState([sampleCombatant({ detail: SAMPLE_DETAIL })])
            )}</script>
        `;
        battle.initBattlePage();
        const panel = document.querySelector('.combatant-detail');
        expect(panel.open).toBe(false);
        const marker = document.querySelector('.arena-combatant circle');
        marker.dispatchEvent(new MouseEvent('click', { bubbles: true }));
        expect(panel.open).toBe(true);
    });
});


describe('initDiceToggle', () => {
    /**
     * #301: dice are always written and always in the DOM. The checkbox
     * only decides whether they are on screen, and it remembers the choice
     * rather than resetting on every load.
     */
    function mount() {
        document.body.innerHTML = `
            <input type="checkbox" id="battle-log-dice" checked>
            <div id="battle-log">
                <li class="battle-event event-roll">A attack 1d20: [14]</li>
            </div>`;
        return document.getElementById('battle-log');
    }

    beforeEach(() => { window.localStorage.clear(); });

    test('dice are shown by default', () => {
        const log = mount();
        battle.initDiceToggle(log);
        expect(log.classList.contains('dice-hidden')).toBe(false);
        expect(document.getElementById('battle-log-dice').checked).toBe(true);
    });

    test('unchecking hides the roll lines without removing them', () => {
        const log = mount();
        battle.initDiceToggle(log);
        const toggle = document.getElementById('battle-log-dice');
        toggle.checked = false;
        toggle.dispatchEvent(new Event('change'));
        expect(log.classList.contains('dice-hidden')).toBe(true);
        expect(log.querySelectorAll('.event-roll')).toHaveLength(1);
        expect(window.localStorage.getItem('battle.showDiceRolls')).toBe('hidden');
    });

    test('the stored choice is restored on the next load', () => {
        window.localStorage.setItem('battle.showDiceRolls', 'hidden');
        const log = mount();
        battle.initDiceToggle(log);
        expect(log.classList.contains('dice-hidden')).toBe(true);
        expect(document.getElementById('battle-log-dice').checked).toBe(false);
    });

    test('a page without the checkbox is left alone', () => {
        document.body.innerHTML = '<div id="battle-log"></div>';
        const log = document.getElementById('battle-log');
        expect(() => battle.initDiceToggle(log)).not.toThrow();
        expect(log.classList.contains('dice-hidden')).toBe(false);
    });
});

describe('initScoringToggle (#205)', () => {
    /**
     * The AI's working under each decision is always in the DOM. The log's
     * scoring switch decides whether it is on screen: off until a reader
     * asks, remembered under the turn menu's own key, and one switch with the
     * turn menu's.
     */
    function mount() {
        document.body.innerHTML = `
            <input type="checkbox" id="battle-log-scoring">
            <div id="battle-log" class="scoring-hidden">
                <li class="battle-event event-decision">
                    <span class="event-play">A chooses ATTACK against B</span>
                    <details class="event-working"><summary>Forecast</summary></details>
                </li>
            </div>`;
        return document.getElementById('battle-log');
    }

    beforeEach(() => { window.localStorage.clear(); });

    test('the working is hidden by default', () => {
        const log = mount();
        battle.initScoringToggle(log);
        expect(log.classList.contains('scoring-hidden')).toBe(true);
        expect(document.getElementById('battle-log-scoring').checked).toBe(false);
    });

    test('checking shows the working, remembers it, and tells the turn menu', () => {
        const log = mount();
        const onChange = jest.fn();
        battle.initScoringToggle(log, document, onChange);
        const toggle = document.getElementById('battle-log-scoring');
        toggle.checked = true;
        toggle.dispatchEvent(new Event('change'));
        expect(log.classList.contains('scoring-hidden')).toBe(false);
        expect(log.querySelectorAll('.event-working')).toHaveLength(1);
        expect(window.localStorage.getItem('battle.showScoring')).toBe('shown');
        expect(onChange).toHaveBeenCalledWith(true);
    });

    test('the turn menu\'s stored choice is the log\'s on the next load', () => {
        window.localStorage.setItem('battle.showScoring', 'shown');
        const log = mount();
        battle.initScoringToggle(log);
        expect(log.classList.contains('scoring-hidden')).toBe(false);
        expect(document.getElementById('battle-log-scoring').checked).toBe(true);
    });

    test('the returned setter keeps the log in step without remembering', () => {
        const log = mount();
        const show = battle.initScoringToggle(log);
        show(true);
        expect(log.classList.contains('scoring-hidden')).toBe(false);
        expect(document.getElementById('battle-log-scoring').checked).toBe(true);
        expect(window.localStorage.getItem('battle.showScoring')).toBeNull();
    });

    test('a phase banner\'s detail is behind the same switch, its name is not', () => {
        // The banner as battle/_event.html draws it, under battle.css.
        const css = require('fs').readFileSync(
            require('path').join(__dirname, '..', '..', 'css', 'battle.css'), 'utf8'
        );
        document.body.innerHTML = `
            <style>${css}</style>
            <input type="checkbox" id="battle-log-scoring">
            <div id="battle-log" class="scoring-hidden">
                <li class="battle-event event-phase">Phase 5: Stage<span
                    class="event-working"> — in some order</span></li>
            </div>`;
        const log = document.getElementById('battle-log');
        const detail = log.querySelector('.event-phase .event-working');
        battle.initScoringToggle(log);
        expect(window.getComputedStyle(detail).display).toBe('none');
        expect(window.getComputedStyle(log.querySelector('.event-phase')).display)
            .not.toBe('none');

        const toggle = document.getElementById('battle-log-scoring');
        toggle.checked = true;
        toggle.dispatchEvent(new Event('change'));
        expect(window.getComputedStyle(detail).display).not.toBe('none');
        expect(log.textContent).toContain('— in some order');
    });

    test('a page without the checkbox is left alone', () => {
        document.body.innerHTML = '<div id="battle-log" class="scoring-hidden"></div>';
        const log = document.getElementById('battle-log');
        expect(() => battle.initScoringToggle(log)).not.toThrow();
        expect(log.classList.contains('scoring-hidden')).toBe(true);
    });

    test('on the page, the log\'s switch and the turn menu\'s move together', () => {
        const figure = sampleCombatant({ combatant_id: 1, name: 'Duel 1 Archer' });
        const pending = {
            combatant_id: 1, turn: 1, display_name: 'Duel 1 Archer', player: '',
            is_you: true,
            candidates: [{ letter: 'D', rules_letter: 'D', name: 'DODGE', target_id: null,
                           plain: 'Dodge where you stand', score: 0.5,
                           score_text: '0.500', rationale: 'working' }],
        };
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <input type="checkbox" id="battle-log-scoring">
            <div id="battle-log" class="scoring-hidden"></div>
            <div id="turn-panel" hidden
                 data-act-url="/tarmar/battles/1/act/"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([figure]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-status-labels" type="application/json">${JSON.stringify(STATUS_CHOICES)}</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage();
        const log = document.getElementById('battle-log');
        const logSwitch = document.getElementById('battle-log-scoring');
        const panel = document.getElementById('turn-panel');
        expect(panel.querySelector('.turn-option-advice')).toBeNull();

        // The turn menu's switch shows the log's working too.
        panel.querySelector('.turn-scoring-toggle').click();
        expect(panel.querySelector('.turn-option-advice')).not.toBeNull();
        expect(logSwitch.checked).toBe(true);
        expect(log.classList.contains('scoring-hidden')).toBe(false);

        // And the log's switch hides the menu's scoring again.
        logSwitch.checked = false;
        logSwitch.dispatchEvent(new Event('change'));
        expect(log.classList.contains('scoring-hidden')).toBe(true);
        expect(panel.querySelector('.turn-option-advice')).toBeNull();
        expect(panel.querySelector('.turn-scoring-toggle').getAttribute('aria-pressed'))
            .toBe('false');
        expect(window.localStorage.getItem('battle.showScoring')).toBe('hidden');
    });
});

/**
 * Control modes on the page (#308).
 *
 * The browser's whole job here is to *show* the server's answer. It does
 * not re-derive the battle-default-versus-override precedence, and it does
 * not work out the Advance button's label from a status string — both of
 * those live in Python, beside the rules that produce them. What is tested
 * is that the page says what the server said, and that a payload from
 * before the readout existed still leaves a usable button.
 */
describe('control modes', () => {
    function seat(overrides = {}) {
        return Object.assign({
            combatant_id: 1,
            display_name: 'Redcap',
            is_open_seat: false,
            kind: 'character',
            is_saved_character: false,
            player: '',
            is_you: false,
            is_ready: false,
            team: '',
            control_mode: 'automatic',
            controller: 'the AI',
            control_line: 'Automatic — the AI plays it',
            you_decide: false,
            can_set_control: true,
        }, overrides);
    }

    function mountPage() {
        document.body.innerHTML = `
            <strong id="battle-status">Paused</strong>
            <span id="battle-turn">0</span>
            <button id="advance-turn" data-url="/tarmar/battles/1/advance/">Advance turn</button>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" data-act-url="/act/" data-state-url="/state/" data-is-dm="true" hidden></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
    }

    test('a roster card carries the server sentence about who decides', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(
            roster,
            sampleState([sampleCombatant()]),
            undefined,
            { 1: seat({
                control_mode: 'manual',
                control_line: 'Manual — played by spencer',
            }) }
        );
        const line = roster.querySelector('.combatant-controller');
        expect(line.textContent).toBe('Manual — played by spencer');
        expect(line.dataset.mode).toBe('manual');
    });

    test('your own manual figure is named as yours', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(
            roster,
            sampleState([sampleCombatant()]),
            undefined,
            { 1: seat({
                control_mode: 'manual',
                control_line: 'Manual — played by spencer',
                own_control_line: 'the server says you play it',
                you_decide: true,
            }) }
        );
        expect(roster.querySelector('.combatant-controller').textContent)
            .toBe('the server says you play it');
    });

    test('your own seat the AI plays is named as yours (#252)', () => {
        // A seat no longer means play by hand: a maker sits in their own
        // character under an automatic battle, and their card says the AI
        // plays it for them, in the server's words.
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(
            roster,
            sampleState([sampleCombatant()]),
            undefined,
            { 1: seat({
                player: 'spencer',
                is_you: true,
                you_decide: true,
                control_line: 'the server names spencer',
                own_control_line: 'the server says it plays for you',
            }) }
        );
        const line = roster.querySelector('.combatant-controller');
        expect(line.textContent).toBe('the server says it plays for you');
        expect(line.dataset.mode).toBe('automatic');
    });

    test('a Game Master reads the holder on a seat the AI plays (#252)', () => {
        // He may act for the seat, but he does not sit in it, so the card
        // carries the server's line naming its holder, not his own.
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(
            roster,
            sampleState([sampleCombatant()]),
            undefined,
            { 1: seat({
                player: 'spencer',
                control_line: 'the server names spencer',
                own_control_line: 'the server says it plays for you',
            }) }
        );
        expect(roster.querySelector('.combatant-controller').textContent)
            .toBe('the server names spencer');
    });

    test('an automatic combatant says the AI plays it', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(
            roster, sampleState([sampleCombatant()]), undefined, { 1: seat() }
        );
        expect(roster.querySelector('.combatant-controller').textContent)
            .toBe('Automatic — the AI plays it');
    });

    test('the advance button takes its label and state from the server', async () => {
        mountPage();
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'awaiting',
                turn: 0,
                view: sampleState([sampleCombatant()]),
                events: [],
                seats: [seat()],
                pending: null,
                advance: {
                    label: "Waiting on Redcap's move",
                    enabled: false,
                    waiting_on: 'Redcap',
                },
            }),
        });
        require('../api.js');

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        const button = document.getElementById('advance-turn');
        expect(button.textContent).toBe("Waiting on Redcap's move");
        expect(button.disabled).toBe(true);
    });

    test('a payload with no readout falls back to the status rule', async () => {
        mountPage();
        battle.initBattlePage();
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused',
                turn: 1,
                view: sampleState([sampleCombatant()]),
                events: [],
                seats: [seat()],
                pending: null,
            }),
        });
        require('../api.js');

        document.getElementById('advance-turn').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });

        const button = document.getElementById('advance-turn');
        expect(button.disabled).toBe(false);
        expect(button.textContent).toBe('Advance turn');
    });
});

describe('seat hand-offs on the roster (issue #853)', () => {
    test('a card offers exactly the hand-off the server names for this viewer', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        const state = sampleState([
            sampleCombatant({ combatant_id: 1, name: 'Aldwin' }),
            sampleCombatant({ combatant_id: 2, name: 'Mira' }),
            sampleCombatant({ combatant_id: 3, name: 'Wolf' }),
            sampleCombatant({ combatant_id: 4, name: 'Wren' }),
            sampleCombatant({ combatant_id: 5, name: 'Sable' }),
        ]);
        // The buttons' words are the turn panel's, carried once by the page
        // (tarmar-studio #334), not by each seat.
        battle.renderRoster(roster, state, undefined, {
            1: {
                control_line: 'Manual — played by alice',
                take_seat_url: '/tarmar/battles/1/seats/1/take/',
                return_seat_url: '',
            },
            2: {
                control_line: 'Manual — played by warden',
                take_seat_url: '',
                return_seat_url: '/tarmar/battles/1/seats/2/return/',
            },
            3: { control_line: 'Automatic — played by the AI' },
            // The viewer's own character, which nobody plays (#316).
            4: {
                control_line: 'Automatic — played by the AI',
                take_up_url: '/tarmar/battles/1/seats/4/take-up/',
            },
            // The fight's Game Master hands one to its owner (#316).
            5: {
                control_line: 'Manual — played by tablemaster',
                hand_over_url: '/tarmar/battles/1/seats/5/take-up/',
            },
        }, undefined, PANEL_WORDS);
        const button = (id) => roster.querySelector(
            `[data-combatant="${id}"] .seat-hand-off`
        );
        expect(button(1).textContent).toBe(PANEL_WORDS.take_for_owner);
        expect(button(1).dataset.seatUrl).toBe('/tarmar/battles/1/seats/1/take/');
        expect(button(1).dataset.seatHandOff).toBe('take');
        expect(button(1).dataset.seatAction).toBe(PANEL_WORDS.taking_over);
        expect(button(2).textContent).toBe(PANEL_WORDS.give_back);
        expect(button(2).dataset.seatHandOff).toBe('return');
        expect(button(2).dataset.seatAction).toBe(PANEL_WORDS.giving_back);
        expect(button(3)).toBeNull();
        expect(button(4).textContent).toBe(PANEL_WORDS.take_up);
        expect(button(4).dataset.seatUrl).toBe('/tarmar/battles/1/seats/4/take-up/');
        expect(button(4).dataset.seatHandOff).toBe('take-up');
        expect(button(4).dataset.seatAction).toBe(PANEL_WORDS.taking_up);
        expect(roster.querySelectorAll('[data-combatant="4"] .seat-hand-off')).toHaveLength(1);
        expect(button(5).textContent).toBe(PANEL_WORDS.hand_over);
        expect(button(5).dataset.seatUrl).toBe('/tarmar/battles/1/seats/5/take-up/');
        expect(button(5).dataset.seatHandOff).toBe('hand-over');
        expect(button(5).dataset.seatAction).toBe(PANEL_WORDS.handing_over);
    });

    test('a hand-off offered without the panel words fails loudly', () => {
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        const state = sampleState([sampleCombatant({ combatant_id: 1 })]);
        expect(() => battle.renderRoster(roster, state, undefined, {
            1: { control_line: 'Manual', take_seat_url: '/take/', return_seat_url: '' },
        })).toThrow('no turn panel words');
    });
});

describe('the hex picker (#819, #866)', () => {
    const MOVE_WITH_HEXES = {
        letter: 'd', rules_letter: 'd', name: 'DROP', score: 0, rationale: 'advice',
        target_id: null, spell_key: '', plain: 'Drop prone', cost: '',
        destinations: [[1, 0], [0, 1], [-1, 0]],
        // Each as the engine names a far hex (tarmar-engine #97), in order.
        destination_bearings: ['1 hex east', '1 hex south-east', '1 hex west'],
    };

    function mountAwaitingPage(pending, seats = []) {
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"
                ></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">${JSON.stringify(seats)}</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
    }

    function pendingWith(candidates) {
        return {
            combatant_id: 1, turn: 1, display_name: 'Duel 1 Armoured Fighter',
            player: 'playeruser', is_you: true, candidates,
        };
    }

    test('the hex helpers', () => {
        expect(battle.sameHex([1, 2], [1, 2])).toBe(true);
        expect(battle.sameHex([1, 2], [2, 1])).toBe(false);
        expect(battle.sameHex([1, 2], null)).toBe(false);
        // A hex is named by the bearing the server sent beside it (#97).
        expect(battle.hexBearing(MOVE_WITH_HEXES, [0, 1])).toBe('1 hex south-east');
        expect(() => battle.hexBearing(MOVE_WITH_HEXES, [2, 2]))
            .toThrow('no bearing for hex 2,2');
        expect(() => battle.hexBearing({ destinations: [[0, 1]] }, [0, 1]))
            .toThrow('no bearing for hex 0,1');
    });

    describe('an option that Shifts first, read from the hex picked (#382)', () => {
        const ATTACK_WITH_SHIFTS = {
            letter: 'j', rules_letter: 'j', name: 'ATTACK', score: 5.36, score_text: '5.360',
            rationale: 'odds from here', target_id: 4, strikes: 'Fenn', spell_key: '',
            plain: '12 in 20 to hit', cost: '',
            destinations: [[0, 1], [1, -1]],
            destination_bearings: ['1 hex south-east', '1 hex north-east'],
            // Only the first hex has a reading: from the other the engine
            // would offer no such attack.
            shift_readings: {
                '0,1': {
                    plain: '10 in 20 to hit', cost: 'a free attack',
                    score_text: '4.525', rationale: 'odds from there',
                },
            },
        };

        function shown(options) {
            document.body.innerHTML = '<div id="turn-panel"></div>';
            const panel = document.getElementById('turn-panel');
            battle.renderTurnPanel(panel, pendingWith([ATTACK_WITH_SHIFTS]), {
                words: PANEL_WORDS, selectedIndex: 0, showScoring: true, ...options,
            });
            const option = panel.querySelector('.turn-option');
            return {
                plain: option.querySelector('.turn-option-plain').textContent,
                cost: option.querySelector('.turn-option-cost').textContent,
                advice: option.querySelector('.turn-option-advice').textContent,
            };
        }

        test('the option reads as the server read it from the hex picked', () => {
            const there = shown({ destination: [0, 1] });
            expect(there.plain).toBe('10 in 20 to hit');
            expect(there.cost).toContain('a free attack');
            expect(there.advice).toBe('turn_panel.advice odds from there 4.525');
        });

        test('with no hex picked it reads from where it stands', () => {
            const here = shown({ destination: null });
            expect(here.plain).toBe('12 in 20 to hit');
            expect(here.advice).toBe('turn_panel.advice odds from here 5.360');
        });

        test('at a hex it has no reading of, it reads as offered, as the log then prices it', () => {
            // The log's line for the choice is the option's own where the
            // engine has no such option after the Shift (#382 review).
            const there = shown({ destination: [1, -1] });
            expect(there.plain).toBe('12 in 20 to hit');
            expect(there.advice).toBe('turn_panel.advice odds from here 5.360');
        });

        test('one with no hex read at all is still a Shift, not a move', () => {
            document.body.innerHTML = '<div id="turn-panel"></div>';
            const panel = document.getElementById('turn-panel');
            battle.renderTurnPanel(
                panel, pendingWith([{ ...ATTACK_WITH_SHIFTS, shift_readings: {} }]),
                { words: PANEL_WORDS, selectedIndex: 0, showScoring: true, destination: [0, 1] }
            );
            expect(panel.querySelector('.turn-option-advice').textContent)
                .toBe('turn_panel.advice odds from here 5.360');
        });

        test('a move to a hex picked says the same of its score (#367)', () => {
            document.body.innerHTML = '<div id="turn-panel"></div>';
            const panel = document.getElementById('turn-panel');
            battle.renderTurnPanel(panel, pendingWith([MOVE_WITH_HEXES]), {
                words: PANEL_WORDS, selectedIndex: 0, showScoring: true, destination: [0, 1],
            });
            expect(panel.querySelector('.turn-option-advice').textContent)
                .toBe('turn_panel.advice_own_move 0');
        });

        test('only the option the hex was picked for reads from it', () => {
            expect(battle.readFrom(ATTACK_WITH_SHIFTS, [0, 1]).plain).toBe('10 in 20 to hit');
            expect(battle.readFrom(ATTACK_WITH_SHIFTS, null)).toBe(ATTACK_WITH_SHIFTS);
            expect(battle.readFrom(MOVE_WITH_HEXES, [0, 1])).toBe(MOVE_WITH_HEXES);
            const unselected = shown({ selectedIndex: null, destination: [0, 1] });
            expect(unselected.plain).toBe('12 in 20 to hit');
        });
    });

    test('renderArena draws a button per hex, the chosen one marked', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        const onPick = jest.fn();
        battle.renderArena(svg, sampleState([sampleCombatant()]), {
            hexes: [[1, 0], [0, 1]], chosen: [0, 1], onPick,
            label: (hex) => `label for ${hex}`,
        });
        const cells = svg.querySelectorAll('.arena-destination');
        expect(cells).toHaveLength(2);
        expect(cells[0].getAttribute('aria-label')).toBe('label for 1,0');
        expect(cells[1].classList.contains('is-chosen')).toBe(true);
        expect(cells[1].getAttribute('aria-pressed')).toBe('true');
        expect(svg.querySelectorAll('.arena-destination-mark')).toHaveLength(1);
        cells[0].dispatchEvent(new Event('click'));
        cells[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        cells[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'a' }));
        expect(onPick.mock.calls).toEqual([[[1, 0]], [[0, 1]]]);
    });

    test('no picker, no hexes', () => {
        document.body.innerHTML = '<svg id="arena"></svg>';
        const svg = document.getElementById('arena');
        battle.renderArena(svg, sampleState([sampleCombatant()]));
        expect(svg.querySelector('.arena-destinations')).toBeNull();
        expect(battle.destinationPicker(null, null, PANEL_WORDS, () => {})).toBeNull();
        expect(battle.destinationPicker({ letter: 'k' }, null, PANEL_WORDS, () => {}))
            .toBeNull();
    });

    test('selecting a placing option offers its hexes; picking one sends it', async () => {
        mountAwaitingPage(pendingWith([MOVE_WITH_HEXES]));
        battle.initBattlePage();
        const arena = document.getElementById('battle-arena');
        const panel = document.getElementById('turn-panel');
        expect(arena.querySelector('.arena-destination')).toBeNull();
        panel.querySelector('.turn-option').click();
        expect(arena.querySelectorAll('.arena-destination')).toHaveLength(3);
        // Each hex is named to a screen reader by its bearing (#97).
        expect(arena.querySelector('[data-hex="1,0"]').getAttribute('aria-label'))
            .toBe('turn_panel.move_hex 1 hex east');
        expect(panel.querySelector('.turn-destination-line').textContent)
            .toContain('turn_panel.pick_hex 3');
        arena.querySelector('[data-hex="0,1"]').dispatchEvent(new Event('click'));
        expect(panel.querySelector('.turn-destination-line').textContent)
            .toBe('turn_panel.moving_to 1 hex south-east');
        expect(arena.querySelector('.is-chosen').getAttribute('data-hex')).toBe('0,1');
        // Clearing leaves the option making its own move.
        panel.querySelector('.turn-destination-clear').click();
        expect(arena.querySelector('.is-chosen')).toBeNull();
        arena.querySelector('[data-hex="-1,0"]').dispatchEvent(new Event('click'));
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused', turn: 1, view: sampleState([sampleCombatant()]),
                events: [], turns_html: [], seats: [], pending: null,
            }),
        });
        require('../api.js');
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        const sent = JSON.parse(global.fetch.mock.calls[0][1].body);
        expect(sent.destination).toEqual([-1, 0]);
        expect(arena.querySelector('.arena-destination')).toBeNull();
    });

    test('a picked hex keeps keyboard focus through the repaint (#646)', () => {
        mountAwaitingPage(pendingWith([MOVE_WITH_HEXES]));
        battle.initBattlePage();
        document.querySelector('#turn-panel .turn-option').click();
        const cell = document.querySelector('[data-hex="0,1"]');
        cell.focus();
        cell.dispatchEvent(new KeyboardEvent('keydown', { key: ' ' }));
        const picked = document.querySelector('[data-hex="0,1"]');
        expect(picked).not.toBe(cell); // the board was repainted
        expect(picked.classList.contains('is-chosen')).toBe(true);
        expect(document.activeElement).toBe(picked);
        // Picking it again unpicks it, and focus still stays on the board.
        picked.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        expect(document.activeElement.getAttribute('data-hex')).toBe('0,1');
        expect(document.querySelector('.is-chosen')).toBeNull();
    });

    test('changing the option drops the picked hex', () => {
        mountAwaitingPage(pendingWith([
            MOVE_WITH_HEXES,
            { letter: 'k', rules_letter: 'k', name: 'DEFEND', score: 0.3, rationale: 'advice',
              target_id: null, spell_key: '' },
        ]));
        battle.initBattlePage();
        const panel = document.getElementById('turn-panel');
        const arena = document.getElementById('battle-arena');
        panel.querySelectorAll('.turn-option')[0].click();
        arena.querySelector('[data-hex="1,0"]').dispatchEvent(new Event('click'));
        panel.querySelectorAll('.turn-option')[1].click();
        expect(arena.querySelector('.arena-destination')).toBeNull();
        expect(panel.querySelector('.turn-destination')).toBeNull();
        panel.querySelectorAll('.turn-option')[0].click();
        expect(arena.querySelector('.is-chosen')).toBeNull();
    });

    test('a hex the engine refused is a notice for whoever chose it', () => {
        const events = [
            { actor: 'Mine', payload: { destination_refused: [1, 0] },
              message: 'Mine cannot move 1 hex east: that hex is not clear' },
            { actor: 'Theirs', payload: { destination_refused: [2, 0] }, message: 'no' },
            { actor: 'Mine', payload: {}, message: 'Mine attacks' },
        ];
        const seats = [
            { display_name: 'Mine', you_decide: true },
            { display_name: 'Theirs', you_decide: false },
        ];
        expect(battle.refusedMoveNotices(events, seats))
            .toEqual(['Mine cannot move 1 hex east: that hex is not clear']);
        expect(battle.refusedMoveNotices(undefined, undefined)).toEqual([]);
    });

    test('the page posts the refusal as a notice that stays', async () => {
        mountAwaitingPage(pendingWith([MOVE_WITH_HEXES]), [
            { combatant_id: 1, display_name: 'Duel 1 Armoured Fighter', you_decide: true },
        ]);
        require('../notify.js');
        battle.initBattlePage();
        const panel = document.getElementById('turn-panel');
        panel.querySelector('.turn-option').click();
        document.querySelector('[data-hex="1,0"]').dispatchEvent(new Event('click'));
        const refusal = 'Duel 1 Armoured Fighter cannot move 1 hex east: that hex is not clear';
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused', turn: 1, view: sampleState([sampleCombatant()]),
                events: [{ turn: 1, phase: 3, sequence: 4, event_type: 'info',
                           actor: 'Duel 1 Armoured Fighter',
                           payload: { destination_refused: [1, 0] }, message: refusal }],
                turns_html: [],
                seats: [{ combatant_id: 1, display_name: 'Duel 1 Armoured Fighter',
                          you_decide: true }],
                pending: null,
            }),
        });
        require('../api.js');
        panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        expect(document.querySelector('.notice-text').textContent).toBe(refusal);
    });
});

describe('the poll follows the pause, and only forwards (#9)', () => {
    const figureA = sampleCombatant({ combatant_id: 1, name: 'Duel 1 Archer' });
    const figureB = sampleCombatant({ combatant_id: 2, name: 'Duel 2 Mage' });
    const pauseFor = (combatantId, displayName, isYou) => ({
        combatant_id: combatantId, turn: 1, display_name: displayName,
        player: isYou ? '' : 'playeruser', is_you: isYou,
        candidates: isYou ? [{ letter: 'D', rules_letter: 'D', name: 'DODGE', target_id: null }] : [],
    });

    /** A page awaiting `pending` on turn 0, its panel polling the state URL. */
    function mountAwaitingPage(pending, extraAttributes = '') {
        document.body.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">0</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden ${extraAttributes}
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([figureA, figureB]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-status-labels" type="application/json">${JSON.stringify(STATUS_CHOICES)}</script>
            <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage();
        return document.getElementById('turn-panel');
    }

    /** The state endpoint's answer while the turn is still paused. */
    const stillAwaiting = (pending) => ({
        status: 'awaiting', turn: 0, view: sampleState([figureA, figureB]),
        events: [], turns_html: [], seats: [], pending,
    });

    test('a poll that only moves the pause to the next figure repaints the panel', async () => {
        // One player's choice resumed the turn, and it paused again on
        // another player's figure. The partial turn rolled back, so no
        // event was written and the turn and status are as they were: who
        // is awaited is the only thing that changed.
        jest.useFakeTimers();
        try {
            const panel = mountAwaitingPage(pauseFor(1, 'Duel 1 Archer', false));
            expect(panel.querySelector('.turn-waiting').textContent)
                .toContain('Duel 1 Archer');
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => stillAwaiting(pauseFor(2, 'Duel 2 Mage', true)),
            });

            await jest.advanceTimersByTimeAsync(2100);

            expect(global.fetch).toHaveBeenCalled();
            expect(panel.querySelector('.turn-prompt').textContent)
                .toContain('Duel 2 Mage');
            expect(panel.querySelector('.turn-waiting')).toBeNull();
        } finally {
            jest.useRealTimers();
        }
    });

    test('a menu rebuilt in place for the same figure is redrawn, unselected, and answered by its token (#215)', async () => {
        // A Game Master's ruling asks the awaited figure again at once: the
        // same figure and turn, another menu. The option selected on the old
        // menu must not carry over to whatever sits at its place now.
        jest.useFakeTimers();
        try {
            const before = Object.assign(pauseFor(1, 'Duel 1 Archer', true), {
                menu: 'menu-before',
                candidates: [
                    { letter: 'D', rules_letter: 'D', name: 'DODGE', target_id: null },
                    { letter: 'K', rules_letter: 'K', name: 'DEFEND', target_id: null },
                ],
            });
            const panel = mountAwaitingPage(before);
            panel.querySelectorAll('.turn-option')[1].click();
            expect(panel.querySelectorAll('.turn-option')[1]
                .getAttribute('aria-pressed')).toBe('true');
            const rebuilt = Object.assign(pauseFor(1, 'Duel 1 Archer', true), {
                menu: 'menu-after',
                candidates: [
                    { letter: 'A', rules_letter: 'A', name: 'ATTACK', target_id: 2 },
                    { letter: 'D', rules_letter: 'D', name: 'DODGE', target_id: null },
                ],
            });
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => Object.assign(stillAwaiting(rebuilt), {
                    view: Object.assign(sampleState([figureA, figureB]), { next_sequence: 5 }),
                }),
            });

            await jest.advanceTimersByTimeAsync(2100);

            const options = Array.from(panel.querySelectorAll('.turn-option'));
            expect(options.map((option) => option.getAttribute('aria-pressed')))
                .toEqual(['false', 'false']);
            // The new options, not the old ones relabelled.
            expect(options.map((option) => option.querySelector('.turn-option-name').textContent))
                .toEqual(['ATTACK', 'DODGE']);
            expect(panel.querySelector('.turn-confirm').disabled).toBe(true);

            // A choice from the redrawn menu names that menu, not the old one.
            global.fetch = jest.fn().mockResolvedValue({
                ok: true, status: 200,
                json: async () => stillAwaiting(rebuilt),
            });
            options[1].click();
            panel.querySelector('.turn-confirm').click();
            await jest.advanceTimersByTimeAsync(0);
            const acted = global.fetch.mock.calls.find(([url]) => String(url).includes('/act/'));
            expect(JSON.parse(acted[1].body)).toEqual({
                combatant_id: 1, turn: 1, menu: 'menu-after',
                letter: 'D', target_id: null, spell_key: '',
            });
        } finally {
            jest.useRealTimers();
        }
    });

    test('a poll answer the act overtook is dropped, not drawn or read as a restart', async () => {
        // The Game Master's page polls while a move is awaited. A poll asked
        // before the choice was sent answers with the battle before it; the
        // act's own answer, which committed the turn, is applied first.
        jest.useFakeTimers();
        try {
            pageNavigation.reload.mockClear();
            const awaited = pauseFor(1, 'Duel 1 Archer', true);
            const panel = mountAwaitingPage(awaited, 'data-is-dm="true"');
            require('../api.js');
            let answerThePoll;
            const committed = {
                status: 'paused', turn: 1,
                view: Object.assign(sampleState([figureA, figureB]), { next_sequence: 9 }),
                events: [], seats: [], pending: null,
                turns_html: [{
                    turn: 1,
                    html: '<section class="turn-group" data-turn="1"><ul class="turn-events"></ul></section>',
                }],
            };
            global.fetch = jest.fn((url) => {
                if (String(url).includes('/state/')) {
                    return new Promise((resolve) => {
                        answerThePoll = () => resolve({
                            ok: true, json: async () => stillAwaiting(awaited),
                        });
                    });
                }
                return Promise.resolve({
                    ok: true, status: 200, json: async () => committed,
                });
            });

            await jest.advanceTimersByTimeAsync(2100);
            expect(answerThePoll).toBeDefined();
            panel.querySelector('.turn-option').click();
            panel.querySelector('.turn-confirm').click();
            await jest.advanceTimersByTimeAsync(0);
            expect(document.querySelector('.turn-group[data-turn="1"]')).not.toBeNull();
            expect(panel.hidden).toBe(true);

            answerThePoll();
            await jest.advanceTimersByTimeAsync(0);

            expect(pageNavigation.reload).not.toHaveBeenCalled();
            expect(panel.hidden).toBe(true);
            expect(panel.querySelector('.turn-prompt')).toBeNull();
            expect(document.getElementById('battle-turn').textContent).toBe('1');
        } finally {
            jest.useRealTimers();
        }
    });

    test('a poll answer the act overtook does not bring back the earlier pause', async () => {
        // The Game Master answers for A and the turn pauses again on B, in
        // the same turn: nothing but who is awaited changed. A poll asked
        // before the choice was sent still shows A, and would redraw A's
        // menu over B's if it were applied after the act.
        jest.useFakeTimers();
        try {
            pageNavigation.reload.mockClear();
            const awaitingA = pauseFor(1, 'Duel 1 Archer', true);
            const awaitingB = pauseFor(2, 'Duel 2 Mage', true);
            const panel = mountAwaitingPage(awaitingA, 'data-is-dm="true"');
            require('../api.js');
            let answerThePoll;
            global.fetch = jest.fn((url) => {
                if (String(url).includes('/state/')) {
                    return new Promise((resolve) => {
                        answerThePoll = () => resolve({
                            ok: true, json: async () => stillAwaiting(awaitingA),
                        });
                    });
                }
                return Promise.resolve({
                    ok: true, status: 200, json: async () => stillAwaiting(awaitingB),
                });
            });

            await jest.advanceTimersByTimeAsync(2100);
            expect(answerThePoll).toBeDefined();
            panel.querySelector('.turn-option').click();
            panel.querySelector('.turn-confirm').click();
            await jest.advanceTimersByTimeAsync(0);
            expect(panel.querySelector('.turn-prompt').textContent)
                .toContain('Duel 2 Mage');

            answerThePoll();
            await jest.advanceTimersByTimeAsync(0);

            expect(panel.querySelector('.turn-prompt').textContent)
                .toContain('Duel 2 Mage');
            expect(panel.textContent).not.toContain('Duel 1 Archer');
            expect(pageNavigation.reload).not.toHaveBeenCalled();
        } finally {
            jest.useRealTimers();
        }
    });
});

describe('stopping the page polls (#25)', () => {
    test('ends the battle page poll', async () => {
        jest.useFakeTimers();
        try {
            mountPage(null);
            await jest.advanceTimersByTimeAsync(2100);
            expect(global.fetch).toHaveBeenCalledTimes(1);

            stopPagePolls();
            await jest.advanceTimersByTimeAsync(6100);
            expect(global.fetch).toHaveBeenCalledTimes(1);
        } finally {
            jest.useRealTimers();
        }
    });

    test('ends the lobby poll', async () => {
        jest.useFakeTimers();
        try {
            document.body.innerHTML = `
                <div id="battle-lobby" data-state-url="/tarmar/battles/1/state/"></div>
                <script id="battle-seats" type="application/json">[]</script>
            `;
            global.fetch = jest.fn().mockResolvedValue({
                ok: true, json: async () => ({ status: 'lobby', seats: [] }),
            });
            battle.initLobbyPage();
            await jest.advanceTimersByTimeAsync(2100);
            expect(global.fetch).toHaveBeenCalledTimes(1);

            stopPagePolls();
            await jest.advanceTimersByTimeAsync(6100);
            expect(global.fetch).toHaveBeenCalledTimes(1);
            expect(pageNavigation.reload).not.toHaveBeenCalled();
        } finally {
            jest.useRealTimers();
        }
    });
});

/*
 * A reload takes as long as the server needs to answer, and the page being
 * left runs until the new one's response arrives, its poll included. A
 * second reload aborts the first, so a poll that asked again on every tick
 * kept a page slower to answer than one poll from ever arriving: the player
 * stayed in the lobby of a battle that had started (#210). A poll that
 * reloads asks once.
 */
describe('a poll that reloads asks once (#210)', () => {
    /** Just past `count` of the lobby's polls. */
    function polls(count) {
        return count * battle.POLL_INTERVAL_MS + 100;
    }

    function mountLobby() {
        document.body.innerHTML = `
            <div id="battle-lobby" data-state-url="/tarmar/battles/1/state/"></div>
            <script id="battle-seats" type="application/json">[]</script>
        `;
    }

    const started = { ok: true, json: async () => ({ status: 'setup', seats: [] }) };

    test('the lobby stops polling once the start has sent it to the battle', async () => {
        jest.useFakeTimers();
        try {
            mountLobby();
            global.fetch = jest.fn().mockResolvedValue(started);
            battle.initLobbyPage();

            await jest.advanceTimersByTimeAsync(polls(1));
            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);

            // The started page is slow to arrive: the lobby asks nothing more.
            await jest.advanceTimersByTimeAsync(polls(3));
            expect(global.fetch).toHaveBeenCalledTimes(1);
            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
        } finally {
            jest.useRealTimers();
        }
    });

    // The page may be the answer to a refused start, which a reload would
    // send again (#398).
    test('a lobby shown at another address goes to the battle\'s own', async () => {
        jest.useFakeTimers();
        try {
            mountLobby();
            document.getElementById('battle-lobby').dataset.pageUrl = '/tarmar/battles/1/';
            global.fetch = jest.fn().mockResolvedValue(started);
            battle.initLobbyPage();

            await jest.advanceTimersByTimeAsync(polls(3));
            expect(pageNavigation.go.mock.calls).toEqual([['/tarmar/battles/1/']]);
            expect(pageNavigation.reload).not.toHaveBeenCalled();
            expect(global.fetch).toHaveBeenCalledTimes(1);
        } finally {
            jest.useRealTimers();
        }
    });

    test('a lobby at its own address reloads, which keeps the reader\'s place', async () => {
        jest.useFakeTimers();
        try {
            mountLobby();
            document.getElementById('battle-lobby').dataset.pageUrl = window.location.pathname;
            global.fetch = jest.fn().mockResolvedValue(started);
            battle.initLobbyPage();

            await jest.advanceTimersByTimeAsync(polls(1));
            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
            expect(pageNavigation.go).not.toHaveBeenCalled();
        } finally {
            jest.useRealTimers();
        }
    });

    // The address names the expedition it was reached from, or the whole log
    // (tarmar-studio #573): the same page, so reloaded; another, so gone to.
    test.each([
        ['its own', () => `${window.location.pathname}?expedition=4`, 0, 1],
        ['another', () => '/tarmar/battles/1/?expedition=4', 1, 0],
    ])('an address with a query is compared by its page: %s', (_name, address, gone, reloaded) => {
        const { reloadFromPoll } = require('../api.js');
        reloadFromPoll(0, address());
        expect(pageNavigation.go.mock.calls).toEqual(gone ? [[address()]] : []);
        expect(pageNavigation.reload).toHaveBeenCalledTimes(reloaded);
    });

    test('an answer that lands after the lobby reloaded asks for nothing', async () => {
        jest.useFakeTimers();
        try {
            mountLobby();
            const answers = [];
            global.fetch = jest.fn(() => new Promise((resolve) => { answers.push(resolve); }));
            battle.initLobbyPage();

            // Two ticks' requests are out at once, as under a slow server.
            await jest.advanceTimersByTimeAsync(polls(2));
            expect(answers).toHaveLength(2);
            answers[0](started);
            await jest.advanceTimersByTimeAsync(0);
            answers[1](started);
            await jest.advanceTimersByTimeAsync(0);

            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
        } finally {
            jest.useRealTimers();
        }
    });

    test('the lobby keeps polling while nothing has changed', async () => {
        jest.useFakeTimers();
        try {
            mountLobby();
            global.fetch = jest.fn().mockResolvedValue({
                ok: true, json: async () => ({ status: 'lobby', seats: [] }),
            });
            battle.initLobbyPage();

            await jest.advanceTimersByTimeAsync(polls(3));
            expect(global.fetch).toHaveBeenCalledTimes(3);
            expect(pageNavigation.reload).not.toHaveBeenCalled();
        } finally {
            jest.useRealTimers();
        }
    });
});

describe('the turn panel writes only the server\'s words (#94)', () => {
    test('a page whose panel lost its words block says so as it starts', () => {
        document.body.innerHTML = `
            <svg id="battle-arena"></svg>
            <div id="turn-panel" hidden></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
        `;
        expect(() => battle.initBattlePage()).toThrow('#battle-turn-panel-words');
    });

    // Every word the panel draws around the menu's lines is the server's
    // [turn_panel]. Under the fixed words a word written back into
    // battle.js shows as itself instead of its key, so each panel below is
    // drawn and every key must turn up in what a reader sees or hears.
    function seen(panel) {
        // Each piece of text on its own line, so one word's key never runs
        // into the next.
        const texts = [];
        const walker = document.createTreeWalker(panel, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) { texts.push(walker.currentNode.nodeValue); }
        const labels = Array.from(panel.querySelectorAll('[aria-label]'))
            .map((node) => node.getAttribute('aria-label'));
        return [...texts, ...labels].join('\n');
    }

    function draw(pending, options) {
        document.body.innerHTML = '<div id="turn-panel" hidden></div>';
        const panel = document.getElementById('turn-panel');
        battle.renderTurnPanel(panel, pending, { words: PANEL_WORDS, ...options });
        return seen(panel);
    }

    const waitingFor = (player) => ({
        combatant_id: 1, turn: 2, display_name: 'Bram', player, is_you: false,
        candidates: [],
    });

    function choosing(candidates, magic) {
        return {
            combatant_id: 1, turn: 2, display_name: 'Bram', player: 'sam', is_you: true,
            candidates, magic,
        };
    }

    const moves = [
        { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.2, rationale: 'Close', target_id: null,
          spell_key: '', plain: 'Move', cost: '', destinations: [[0, 1], [1, 0]],
          destination_bearings: ['1 hex south-east', '1 hex east'] },
        { letter: 'j', rules_letter: 'j', name: 'ATTACK', score: 0.9, rationale: 'Strike', target_id: 2,
          strikes: 'Wren', spell_key: '', plain: 'Attack', cost: '1 Fatigue', ai_choice: true },
    ];

    const cast = (spell, extra) => ({
        letter: 'h', rules_letter: 'h', name: `CAST SPELL ${spell}`, score: 0, rationale: 'cast',
        target_id: 2, spell_key: spell, plain: '', cost: '1 mana', ...extra,
    });
    const row = (spell, extra) => ({
        key: spell, target_id: 2, name: spell, cost: 'Elemental — 1 mana', note: '',
        castable: true, reason: '', channel: null, ...extra,
    });

    const working = (key, extra) => ({
        letter: 'craft', rules_letter: 'craft', name: `CRAFT WORKING ${key}`, score: 0, rationale: 'craft',
        target_id: 2, target_name: '', spell_key: key, plain: '', cost: '1 mana', ...extra,
    });
    const workingRow = (key, extra) => ({
        ...row(key), effect: 'figment', effect_label: 'Figment', tier: 1, ...extra,
    });
    const crafting = (extra) => ({
        skill: 'Arcane', tier_cap: 2, standing: null, workings: [], granted: [], ...extra,
    });

    test('every panel word turns up, and only as the server wrote it', async () => {
        const drawn = [
            draw(waitingFor(''), { isDm: true }),
            draw(waitingFor('sam'), {}),
            draw(choosing(moves), { selectedIndex: 0, showScoring: true, destination: [0, 1] }),
            draw(choosing(moves), { selectedIndex: 0, showScoring: false }),
            // Two casts: one with a push and no Channel, one pressed again
            // with no line of its own; a third only borrowing pays for, with
            // no reason given for it on its own; the caster owes mana.
            draw(choosing([
                cast('missile'),
                cast('missile', { push_mana: 1 }),
                cast('bolt', { escalate: true }),
                cast('shield', { borrow: true, borrowed: 2 }),
                cast('shield', { borrow: true, borrowed: 3, push_mana: 1 }),
            ], {
                pool_label: 'Mana', pool: 1, max_pool: 10, owed: 2,
                casts: castsFrom([row('missile'), row('bolt'), row('shield', { castable: false })]),
            }), { castOpen: true, selectedIndex: 1 }),
            // The same caster with the spell only borrowing pays for open.
            draw(choosing([
                cast('shield', { borrow: true, borrowed: 2 }),
                cast('shield', { borrow: true, borrowed: 3, push_mana: 1 }),
            ], {
                pool_label: 'Mana', pool: 1, max_pool: 10, owed: 2,
                casts: castsFrom([row('shield', { castable: false })]),
            }), { castOpen: true, selectedIndex: 0 }),
            // One cast, pushed under a Channel.
            draw(choosing([cast('missile'), cast('missile', { push_mana: 1 })], {
                pool_label: 'Mana', pool: 4, max_pool: 10,
                casts: castsFrom([row('missile', { channel: 3 })]),
            }), { castOpen: true, selectedIndex: 0 }),
            // A spell for either of two friends, and a spell to aim (#365):
            // open, aimed at the foe with and without a burst, and at a hex.
            draw(choosing([cast('heal'), cast('heal', { target_id: 3 })], {
                pool_label: 'Mana', pool: 4, max_pool: 10,
                casts: castsFrom([row('heal'), row('heal', { target_id: 3 })]),
            }), { castOpen: true, castPick: openAt('recipe-heal') }),
            draw(aimPending(), { castOpen: true, castPick: openAt('recipe-ball') }),
            draw(aimPending(), { castOpen: true, selectedIndex: 1 }),
            draw(aimPending(), { castOpen: true, selectedIndex: 2 }),
            // The same spell with a Shift to choose as well.
            draw(aimPending({ shifts: true }), {
                castOpen: true, castPick: openAt('recipe-ball'),
            }),
            draw(leftBehindByAShift(), {
                castOpen: true, castPick: openAt('recipe-ball'), destination: [0, 1],
            }),
            draw(aimPending(), {
                castOpen: true, selectedIndex: 2,
                castPick: openAt('recipe-ball', { hex: [0, 1], byHex: true }),
            }),
            // A counter whose caster the menu does not name.
            draw(choosing([
                { letter: 'counter', rules_letter: 'counter', name: 'COUNTER', score: 0, rationale: 'counter',
                  target_id: 7, counter_mana: 1, spell_key: '', cost: '1 mana' },
            ]), { selectedIndex: 0 }),
            // A True mage (tarmar-studio #208): a True cast, and a granted
            // working picked that may be named for a figure or for none.
            draw(choosing([
                cast('missile', { true_cast: true }),
                working('working:figment:1', { target_id: null }),
                working('working:figment:1', { target_name: 'Foe' }),
            ], {
                pool_label: 'Mana', pool: 4, max_pool: 10,
                casts: castsFrom([row('missile', { true_cast: true })]),
                craft: crafting({
                    tier_cap: 2,
                    workings: [
                        workingRow('working:figment:1', { target_id: null }),
                        workingRow('working:figment:1'),
                    ],
                    granted: [{ key: 'working:figment:1', waits_on_channel: false, note: '' }],
                }),
            }), { castOpen: true, craftPick: { working: 'working:figment:1', row: null } }),
            // The same mage with the tier cap lifted, and nothing to cast.
            draw(choosing([working('working:figment:1')], {
                pool_label: 'Mana', pool: 4, max_pool: 10, casts: castsFrom([]),
                craft: crafting({ tier_cap: null, workings: [workingRow('working:figment:1')] }),
            }), { castOpen: true }),
            // A craft standing where the menu offers no craft action.
            draw(choosing(moves, {
                pool_label: 'Mana', pool: 4, max_pool: 10, casts: castsFrom([]),
                craft: crafting({
                    standing: { key: 'working:figment:1', line: 'Go on', offered: false },
                }),
            }), {}),
        ].join('\n');
        // The hex picker's own word is the arena's, not the panel's: each
        // hex it marks is named by it (tarmar-engine #97).
        document.body.innerHTML = '<svg id="arena"></svg>';
        const arena = document.getElementById('arena');
        battle.renderArena(arena, sampleState([sampleCombatant()]),
            battle.destinationPicker(moves[0], null, PANEL_WORDS, () => {}));
        // The roster's seat hand-offs take their buttons' words, and what a
        // failed press was doing, from the same block (tarmar-studio #334).
        document.body.innerHTML = '<div id="roster"></div>';
        const roster = document.getElementById('roster');
        battle.renderRoster(roster, sampleState([
            sampleCombatant({ combatant_id: 1, team: 'Red' }),
            sampleCombatant({ combatant_id: 2 }),
            sampleCombatant({ combatant_id: 3 }),
            sampleCombatant({ combatant_id: 4 }),
        ]), undefined, {
            1: { take_seat_url: '/take/' }, 2: { return_seat_url: '/return/' },
            // The owner's own character nobody plays (tarmar-studio #316).
            3: { take_up_url: '/take-up/' },
            4: { hand_over_url: '/take-up/' },
        }, undefined, PANEL_WORDS);
        const pressing = Array.from(roster.querySelectorAll('[data-seat-action]'))
            .map((button) => button.dataset.seatAction);
        // The way back to the menu, or to having the AI choose, is the battle
        // page's own, outside the panel (tarmar-studio #359).
        const waysBack = [
            mountWaitingPage(choosing(moves)),
            mountWaitingPage({ ...choosing(moves), is_you: false }, undefined, { isDm: true }),
        ].map(({ menuReturn }) => menuReturn.textContent);
        // So is the way to the result of a battle that is over (#366).
        waysBack.push(mountWaitingPage(
            null, undefined, { status: 'Finished', result: 'Over.' }
        ).advance.title);
        // The board while a spell is aimed, and the bar beneath it (#365).
        const aimed = mountAiming();
        openSpell(aimed.panel, 'Ball');
        // Where it starts, a step off the board is dimmed and says why (#405).
        const aimBarAtFirst = seen(aimed.bar);
        aimed.clickHex(0, 1);
        const backToCast = aimed.menuReturn.textContent;
        // What of a half-made cast a changed menu no longer has (#365).
        const half = { spell: 'Ball', name: 'Cora', cast: null };
        const lost = [
            openAt('recipe-gone'), openAt('recipe-ball', { hex: [9, 9] }),
            openAt('recipe-ball', { target: 'ball\u00009' }),
            openAt('recipe-ball', { hex: [0, 1] }),
        ].map((pick, index) => battle.castStillHeld(PANEL_WORDS, aimPending(), {
            ...half, pick, cast: index === 3 ? { push_mana: 9 } : null,
        }).castLost);
        // And what the hex of a Shift before it loses.
        const engaged = aimPending({ shifts: true });
        engaged.magic.shifts['-1,0'].aim.hexes = [];
        lost.push(...[
            [openAt('recipe-ball'), [2, 2]],
            [openAt('recipe-ball', { hex: [0, 1] }), [-1, 0]],
            [openAt('recipe-heal', { target: 'heal\u00005' }), [-1, 0]],
        ].map(([pick, destination]) => battle.castStillHeld(PANEL_WORDS, engaged, {
            ...half, pick, destination,
        }).castLost));
        // While a move is on its way the button says so (#401).
        const sending = document.createElement('div');
        battle.renderTurnPanel(sending, choosing(moves), {
            words: PANEL_WORDS, selectedIndex: 0, busy: true,
        });
        // So does "Have the AI choose for them" (#405).
        const aiChoosing = document.createElement('div');
        battle.renderTurnPanel(aiChoosing, { ...choosing(moves), is_you: false }, {
            words: PANEL_WORDS, isDm: true, busy: true,
        });
        // And Advance and Restart's confirm, while theirs are (#405).
        const realFetch = global.fetch;
        global.fetch = jest.fn(() => new Promise(() => {}));
        document.body.innerHTML = `
            <strong id="battle-status">Paused</strong>
            <span id="battle-turn">3</span>
            <button id="advance-turn" data-url="/advance/">Advance turn</button>
            <div id="restart-group" data-confirming="false">
                <button id="restart-battle" data-url="/restart/">Restart</button>
                <button id="restart-confirm">Restart and clear the log</button>
                <button id="restart-cancel">Keep the log</button>
            </div>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage();
        document.getElementById('advance-turn').click();
        document.getElementById('restart-battle').click();
        document.getElementById('restart-confirm').click();
        const requestsOut = ['advance-turn', 'restart-confirm']
            .map((id) => document.getElementById(id).textContent);
        // A move whose sending fails says so, and what it was doing (the
        // #405 review).
        global.uiNotify = jest.fn();
        const failing = mountWaitingPage(choosing(moves));
        global.fetch = jest.fn(() => Promise.reject(new Error('offline')));
        failing.panel.querySelector('.turn-option').click();
        failing.panel.querySelector('.turn-confirm').click();
        await new Promise((resolve) => { setTimeout(resolve, 0); });
        const failedSend = global.uiNotify.mock.calls.map(([notice]) => notice);
        global.fetch = realFetch;
        const words = [
            drawn, seen(sending), seen(aiChoosing), seen(arena), seen(roster), ...pressing,
            ...waysBack, seen(aimed.arena), seen(aimed.bar), aimBarAtFirst, backToCast,
            ...lost, ...requestsOut, ...failedSend,
        ].join('\n');
        Object.keys(PANEL_WORDS).forEach((key) => {
            // Whole keys: "costs" is not found inside "costs_nothing".
            const drawnKey = new RegExp(`turn_panel\\.${key}(?!\\w)`);
            expect([key, drawnKey.test(words)]).toEqual([key, true]);
        });
    });
});

/** A board of every hex within two of the middle, as the server lists one. */
const AIM_CELLS = [2, 1, 0].flatMap((radius) => {
    const cells = [];
    for (let q = -radius; q <= radius; q += 1) {
        for (let r = -radius; r <= radius; r += 1) {
            if (Math.max(Math.abs(q), Math.abs(r), Math.abs(q + r)) === radius) {
                cells.push([q, r]);
            }
        }
    }
    return cells;
});
const AIM_STEPS = [[1, 0], [1, -1], [0, -1], [-1, 0], [-1, 1], [0, 1]];
const aimDistance = ([q, r], [s, t]) => Math.max(
    Math.abs(q - s), Math.abs(r - t), Math.abs(q + r - s - t)
);

/**
 * A wizard's menu with spells to aim (#365, #368), in the shape of
 * battle.spell_aim.aim_payload: Ivo (4) in the middle, his friend Bram (5)
 * beside him to the east, and the foes Cora (6) and Dorn (7), west and
 * north-east. Dorn covers three hexes, and a Ball aimed at him lands in
 * 1,-1. The Bolt strikes one figure; the Ball bursts. Every hex's name and
 * line is invented.
 */
const AIM_FIGURES = [
    { combatant_id: 4, name: 'Ivo', q: 0, r: 0 },
    { combatant_id: 5, name: 'Bram', q: 1, r: 0 },
    { combatant_id: 6, name: 'Cora', q: -2, r: 0 },
    { combatant_id: 7, name: 'Dorn', q: 2, r: -2, footprint: [[2, -2], [1, -1], [2, -1]] },
].map((fields) => sampleCombatant({
    facing_vector: [1, 0], footprint: [[fields.q, fields.r]], ...fields,
}));

/**
 * The hexes Ivo may Shift to before a cast, with `shifts`: the first beside
 * Bram still, the second not.
 */
const SHIFTS = { destinations: [[0, 1], [-1, 0]], destination_bearings: ['0,1 off', '-1,0 off'] };

function aimPending({ pressed = null, extra = [], shifts = false, moves = false } = {}) {
    const letter = shifts ? 'r' : 'h';
    const cast = (spell, target, more = {}) => ({
        letter, rules_letter: letter, ...(shifts ? SHIFTS : {}), name: `CAST SPELL ${spell}`, score: 1,
        rationale: 'cast', target_id: target, spell_key: spell, ...more,
    });
    const row = (key, name, target, targetName) => ({
        key, name, target_id: target, target_name: targetName, cost: `cost of ${key}`,
        note: '61%', castable: true, reason: '', channel: 5,
    });
    const away = (hex, { footprint }) => Math.min(
        ...footprint.map((cell) => aimDistance(hex, cell))
    );
    const foeAt = (hex) => AIM_FIGURES
        .find((one) => one.combatant_id > 5 && away(hex, one) === 0);
    /** What the server says of every aim, with Ivo casting from a hex. */
    const aimFrom = (stands, from = '') => {
        const figures = AIM_FIGURES.map((figure) => (
            figure.combatant_id === 4 ? { ...figure, footprint: [stands] } : figure
        ));
        const within = (hex, reach) => figures
            .filter((figure) => away(hex, figure) === reach)
            .map(({ combatant_id: id }) => id);
        const area = (bursts) => {
            const landingIn = (hex) => {
                const full = within(hex, 0);
                const edge = bursts ? within(hex, 1) : [];
                return {
                    full, edge, line: `strikes ${[...full, ...edge].join(' ')}`,
                    own: [...full, ...edge].some((id) => id < 6),
                };
            };
            return {
                bursts,
                edge: bursts ? AIM_STEPS : [],
                nobody: 'strikes nobody',
                struck: Object.fromEntries(AIM_CELLS
                    .map((hex) => [`${hex[0]},${hex[1]}`, landingIn(hex)])
                    .filter(([, { full, edge }]) => full.length + edge.length)),
                followed: Object.fromEntries([[6, [-2, 0]], [7, [1, -1]]].map(([id, hex]) => [
                    id, bursts ? { hex, ...landingIn(hex) }
                        : { hex, full: [id], edge: [], line: '', own: false },
                ])),
            };
        };
        return {
            hexes: AIM_CELLS.map((hex) => ({
                hex, name: `hex ${hex}${from}`, at: `at ${hex}${from}`,
                target_id: foeAt(hex) ? foeAt(hex).combatant_id : null,
            })),
            steps: AIM_STEPS.map((step) => ({ step, name: `way ${step}` })),
            areas: [area(false), area(true)],
            pressed,
        };
    };
    const heals = shifts ? [4, 5] : [];
    return {
        combatant_id: 4, turn: 2, display_name: 'Ivo', player: 'sam', is_you: true,
        candidates: [
            { letter: 'a', rules_letter: 'a', name: 'MOVE', score: 0.1, rationale: 'Close',
              target_id: null, spell_key: '', ...(moves ? SHIFTS : {}) },
            cast('bolt', 6, { ai_choice: true }),                          // 1
            cast('ball', 6),                                               // 2
            cast('ball', 7),                                               // 3
            cast('ball', 6, { push_mana: 1, cost: 'pushed' }),             // 4
            cast('ball', 7, { push_mana: 1, cost: 'pushed' }),             // 5
            ...heals.map((id) => cast('heal', id)),                        // 6, 7
            ...extra,
        ],
        magic: {
            pool_label: 'Mana', pool: 9, max_pool: 9, owed: 0, craft: null,
            casts: castsFrom([
                row('bolt', 'Bolt', 6, 'Cora'), row('ball', 'Ball', 6, 'Cora'),
                row('ball', 'Ball', 7, 'Dorn'),
                ...heals.map((id) => row('heal', 'Heal', id, id === 4 ? 'Ivo' : 'Bram')),
            ], { bolt: 0, ball: 1 }),
            aim: aimFrom([0, 0]),
            shifts: shifts ? {
                '0,1': { aim: aimFrom([0, 1], ' from 0,1'), left_behind: {} },
                '-1,0': {
                    aim: aimFrom([-1, 0], ' from -1,0'), left_behind: { 5: 'left behind' },
                },
            } : {},
        },
    };
}

/** That menu read from a Shift which leaves everyone a Heal may go on behind. */
function leftBehindByAShift() {
    const pending = aimPending({ shifts: true });
    const heal = pending.magic.casts.find(({ key }) => key === 'heal');
    heal.targets.forEach((target) => { target.left_behind = 'left behind'; });
    return pending;
}

/**
 * The battle page with that menu open at the spells, and its parts.
 * @returns {{panel: Element, arena: Element, bar: Element,
 *     menuReturn: Element, hexAt: function, clickHex: function, line: function, press: function, sent: function}}
 *     `hexAt` finds a hex of the board, `clickHex` clicks it, `line` reads the one before the confirm, `press` sends a
 *     key to what has focus, and `sent` takes the action and gives its body
 */
function mountAiming({ change = () => {}, ...options } = {}) {
    const pending = aimPending(options);
    change(pending);
    global.ResizeObserver = class { observe() {} };
    const view = {
        ...sampleState(AIM_FIGURES),
        arena: { orientation: 'pointy', cells: AIM_CELLS },
    };
    document.body.innerHTML = `
        <strong id="battle-status">Awaiting players</strong>
        <span id="battle-turn">1</span>
        <div class="battle-pinned">
            <div id="turn-panel" hidden data-act-url="/act/" data-state-url="/state/"></div>
        </div>
        <svg id="battle-arena"></svg>
        <div id="arena-aim-bar" hidden></div>
        <p id="cast-status" role="status"></p>
        <div id="battle-roster"></div>
        <div id="battle-log"></div>
        <button type="button" id="menu-return" hidden></button>
        <script id="battle-view" type="application/json">${JSON.stringify(view)}</script>
        <script id="battle-seats" type="application/json">[]</script>
        <script id="battle-pending" type="application/json">${JSON.stringify(pending)}</script>
        <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
    `;
    battle.initBattlePage();
    const panel = document.getElementById('turn-panel');
    const arena = document.getElementById('battle-arena');
    arena.scrollIntoView = jest.fn();
    panel.querySelector('.turn-option-cast').click();
    const hexAt = (q, r) => arena.querySelector(`.arena-aim-hex[data-hex="${q},${r}"]`);
    return {
        panel,
        arena,
        bar: document.getElementById('arena-aim-bar'),
        menuReturn: document.getElementById('menu-return'),
        hexAt,
        clickHex: (q, r) => hexAt(q, r)
            .dispatchEvent(new MouseEvent('click', { bubbles: true })),
        line: () => {
            const note = panel.querySelector('.turn-footer .turn-cast-note');
            return note && note.textContent;
        },
        press: (key, held = {}) => {
            const event = new KeyboardEvent('keydown', {
                key, bubbles: true, cancelable: true, ...held,
            });
            document.activeElement.dispatchEvent(event);
            return event;
        },
        sent: async () => {
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    status: 'paused', turn: 2, view, events: [], seats: [], pending: null,
                }),
            });
            require('../api.js');
            panel.querySelector('.turn-confirm').click();
            await new Promise((resolve) => { setTimeout(resolve, 0); });
            return JSON.parse(global.fetch.mock.calls[0][1].body);
        },
    };
}

describe('aiming a spell (#365, #368)', () => {
    afterEach(() => { delete global.ResizeObserver; });

    const targets = (panel) => Array.from(panel.querySelectorAll('.turn-craft-target-figure'));
    const pressedTargets = (panel) => targets(panel)
        .filter((button) => button.getAttribute('aria-pressed') === 'true')
        .map((button) => button.firstChild.textContent);
    const struck = (arena) => ({
        full: Array.from(arena.querySelectorAll('.arena-struck-figure:not(.is-share)'))
            .map((ring) => Number(ring.dataset.struck)),
        share: Array.from(arena.querySelectorAll('.arena-struck-figure.is-share'))
            .map((ring) => Number(ring.dataset.struck)),
        solid: arena.querySelectorAll('.arena-struck-full').length,
        hatched: arena.querySelectorAll('.arena-struck-edge').length,
    });
    const NOTHING = { full: [], share: [], solid: 0, hatched: 0 };
    const CAST = { combatant_id: 4, turn: 2, letter: 'h' };

    test('the board takes no aim until a spell that can be aimed is open', () => {
        const { panel, arena, bar } = mountAiming();
        expect(arena.querySelector('.arena-aim')).toBeNull();
        expect(arena.getAttribute('role')).toBe('img');
        expect(bar.hidden).toBe(true);
        openSpell(panel, 'Ball');
        expect(arena.querySelectorAll('.arena-aim-hex')).toHaveLength(AIM_CELLS.length);
        // A picture's parts are not read out, so the board is a group now.
        expect(arena.getAttribute('role')).toBe('group');
        expect(bar.hidden).toBe(false);
        // Closed, it is a picture again.
        openSpell(panel, 'Ball');
        expect(arena.querySelector('.arena-aim')).toBeNull();
        expect(bar.hidden).toBe(true);
    });

    test('the way back to the menu leads to the button once a spell is ready', () => {
        const { panel, menuReturn, clickHex } = mountAiming();
        panel.scrollIntoView = jest.fn();
        const toMenu = 'turn_panel.to_menu Ivo';
        expect(menuReturn.textContent).toBe(toMenu);
        openSpell(panel, 'Ball');
        expect(menuReturn.textContent).toBe(toMenu);
        menuReturn.click();
        expect(document.activeElement).not.toBe(panel.querySelector('.turn-confirm'));
        clickHex(0, -2);
        expect(menuReturn.textContent).toBe('turn_panel.to_cast Ball');
        menuReturn.click();
        expect(document.activeElement).toBe(panel.querySelector('.turn-confirm'));
        panel.querySelector('.turn-cast-standdown').click();
        expect(menuReturn.textContent).toBe(toMenu);
        // Another action chosen is no spell.
        panel.querySelector('.turn-option:not(.turn-option-cast)').click();
        expect(menuReturn.textContent).toBe(toMenu);
    });

    describe('on a phone, where the page scrolls and the footer keeps to its foot', () => {
        const WINDOW = 844;
        const FOOTER = 200;
        const ROW = 60;
        /** The room left between a control and what would cover it. */
        const CLEARANCE = 12;
        const windowHeight = window.innerHeight;
        let scrolled;
        let targetsAt;
        let keeps;
        /** Where CAST SPELL stands down the page, and how tall its spells are. */
        let castAt;
        let spellsTall;

        /**
         * The stage laid out with the open spell's row ``at`` pixels down the
         * page, and ``tall`` with what it opened.
         */
        function laidOut(at, tall) {
            const mounted = mountAiming();
            mounted.panel.scrollIntoView = jest.fn();
            const box = (top, height) => ({ top, height, bottom: top + height });
            jest.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function rect() {
                if (this.matches('.turn-footer')) { return box(WINDOW - FOOTER, FOOTER); }
                if (targetsAt && this.matches('.turn-craft-target-figure')) {
                    return box(targetsAt - scrolled, ROW);
                }
                if (castAt != null && this.matches('.turn-option-cast')) {
                    return box(castAt - scrolled, ROW);
                }
                if (castAt != null && this.matches('.turn-cast-stage')) {
                    return box(castAt + ROW - scrolled, spellsTall);
                }
                if (this.matches('.turn-spell-group')) { return box(at - scrolled, tall); }
                if (this.matches('.turn-spell, .turn-spell-group *')) { return box(at - scrolled, ROW); }
                return box(0, 0);
            });
            return mounted;
        }

        beforeEach(() => {
            scrolled = 0;
            targetsAt = null;
            castAt = null;
            spellsTall = 0;
            window.innerHeight = WINDOW;
            keeps = document.head.appendChild(document.createElement('style'));
            keeps.textContent = '.turn-footer { position: sticky; bottom: 0px; }';
            Object.defineProperty(document, 'scrollingElement', {
                configurable: true,
                value: {
                    get scrollTop() { return scrolled; },
                    set scrollTop(value) { scrolled = value; },
                },
            });
        });

        afterEach(() => {
            jest.restoreAllMocks();
            delete document.scrollingElement;
            window.innerHeight = windowHeight;
            keeps.remove();
        });

        test('a pressed spell comes clear of the footer with what it opened', () => {
            const { panel } = laidOut(560, 180);
            openSpell(panel, 'Ball');
            expect(scrolled).toBe(560 + 180 + CLEARANCE - (WINDOW - FOOTER));
        });

        /**
         * The menu with its spells shut and CAST SPELL ``at`` pixels down the
         * page, the spells it opens ``tall`` (tarmar-studio #391).
         */
        function castLaidOut(at, tall) {
            const mounted = laidOut(0, 0);
            const cast = mounted.panel.querySelector('.turn-option-cast');
            cast.click();
            expect(mounted.panel.querySelector('.turn-cast-stage')).toBeNull();
            castAt = at;
            spellsTall = tall;
            return { ...mounted, cast: () => mounted.panel.querySelector('.turn-option-cast') };
        }

        test('CAST SPELL pressed low comes clear of the footer with its spells (#391)', () => {
            const { panel, cast } = castLaidOut(560, 300);
            cast().click();
            expect(panel.querySelector('.turn-cast-stage')).not.toBeNull();
            expect(scrolled).toBe(560 + ROW + 300 + CLEARANCE - (WINDOW - FOOTER));
        });

        test('with more spells than there is room for, CAST SPELL comes to the top (#391)', () => {
            const { cast } = castLaidOut(560, 900);
            cast().click();
            expect(scrolled).toBe(560);
        });

        test('CAST SPELL and its spells in sight already move nothing (#391)', () => {
            const { cast } = castLaidOut(200, 300);
            cast().click();
            expect(scrolled).toBe(0);
        });

        test('CAST SPELL pressed to shut its spells leaves the page where it is (#391)', () => {
            const { panel, cast } = castLaidOut(600, 300);
            cast().click();
            // The reader scrolls back up, leaving CAST SPELL half under the
            // footer: a press that read the shut spells as open would bring
            // it clear, 28 pixels on.
            scrolled = 0;
            cast().click();
            expect(panel.querySelector('.turn-cast-stage')).toBeNull();
            expect(scrolled).toBe(0);
        });

        test('one in sight already moves nothing', () => {
            const { panel } = laidOut(300, 180);
            openSpell(panel, 'Ball');
            expect(scrolled).toBe(0);
        });

        test('its own row comes first where there is not the room for all of it', () => {
            const { panel } = laidOut(560, 900);
            openSpell(panel, 'Ball');
            expect(scrolled).toBe(560);
        });

        test.each([
            ['which then has the focus', (control) => control.focus()],
            // Safari gives a pressed button no focus, and nor does click().
            ['which Safari leaves without it', () => {}],
        ])('a target pressed in one too tall to show whole, %s, stays put', (_, press) => {
            const { panel } = laidOut(560, 900);
            openSpell(panel, 'Ball');
            document.activeElement.blur();
            scrolled = 900;
            targetsAt = 1260;
            const [target] = targets(panel);
            press(target);
            target.click();
            expect(pressedTargets(panel)).toHaveLength(1);
            expect(scrolled).toBe(900);
        });

        test('closed again, it leaves the page where it is', () => {
            const { panel } = laidOut(300, 180);
            openSpell(panel, 'Ball');
            scrolled = 250;
            openSpell(panel, 'Ball');
            expect(panel.querySelector('.turn-spell-group')).toBeNull();
            expect(scrolled).toBe(250);
        });

        test('the way back leads to the spell, with the keyboard on what casts it', () => {
            const { panel, menuReturn, clickHex } = laidOut(1500, 180);
            openSpell(panel, 'Ball');
            clickHex(0, 1);
            scrolled = 4000;
            menuReturn.click();
            expect(document.activeElement).toBe(panel.querySelector('.turn-confirm'));
            expect(scrolled).toBe(1500 - CLEARANCE);
        });

        test('it leads to a spell not aimed yet as well, and to its row', () => {
            const { panel, menuReturn } = laidOut(1500, 180);
            openSpell(panel, 'Ball');
            scrolled = 4000;
            menuReturn.click();
            expect(document.activeElement).toBe(panel.querySelector('.turn-spell-group .turn-spell'));
            expect(scrolled).toBe(1500 - CLEARANCE);
        });
    });

    test('the way back says when the spell would strike its caster or a friend', () => {
        const listens = jest.spyOn(window, 'addEventListener');
        const { panel, menuReturn, clickHex } = mountAiming();
        // This page's own: those of the tests before it listen still.
        const [, scrolls] = listens.mock.calls.find(([name]) => name === 'scroll');
        listens.mockRestore();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        expect(menuReturn.textContent)
            .toBe('turn_panel.to_cast Ball turn_panel.to_cast_own_side');
        // It is painted again at every scroll, and what is pressed on it must
        // still be there when the finger lifts.
        const [...painted] = menuReturn.childNodes;
        scrolls();
        expect([...menuReturn.childNodes].map((node, index) => node === painted[index]))
            .toEqual(painted.map(() => true));
        clickHex(0, -2);
        expect(menuReturn.textContent).toBe('turn_panel.to_cast Ball');
    });

    test('standing down takes the aim off the board', () => {
        const { panel, arena } = mountAiming();
        openSpell(panel, 'Ball');
        panel.querySelector('.turn-cast-standdown').click();
        expect(arena.querySelector('.arena-aim')).toBeNull();
    });

    test('a spell with one figure to go at has it named, a hex still to be had', () => {
        const { panel, line } = mountAiming();
        openSpell(panel, 'Bolt');
        expect(targets(panel).map((button) => button.textContent))
            .toEqual([`Cora ${PANEL_WORDS.ai_pick}`, 'turn_panel.cast_hex']);
        expect(pressedTargets(panel)).toEqual(['Cora']);
        expect(line()).toBe('turn_panel.aimed_figure Cora');
    });

    test('a spell with two says what is left to choose, and cannot be taken', () => {
        const { panel, arena, line } = mountAiming();
        openSpell(panel, 'Ball');
        expect(line()).toBe('turn_panel.pick_aim');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        expect(struck(arena)).toEqual(NOTHING);
    });

    test('a hex is aimed at from the board, and named on the button and the line', async () => {
        const { panel, arena, bar, hexAt, clickHex, line, sent } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        expect(hexAt(0, 1).getAttribute('aria-pressed')).toBe('true');
        expect(pressedTargets(panel)).toEqual(['hex 0,1']);
        // Both the caster and his friend stand beside it.
        expect(line()).toBe('turn_panel.aimed_hex at 0,1 strikes 4 5');
        expect(bar.querySelector('.turn-cast-note').textContent).toBe(line());
        // The hex solid, the six around it hatched, and the two struck ringed
        // as taking a share.
        expect(struck(arena)).toEqual({ full: [], share: [4, 5], solid: 1, hatched: 6 });
        expect(await sent()).toEqual({ ...CAST, spell_key: 'ball', target_hex: [0, 1] });
    });

    test('the line warns when the caster or a friend would be hurt', () => {
        const { panel, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        const warned = () => panel.querySelector('.turn-cast-note')
            .classList.contains('is-own-side');
        clickHex(0, 1);
        expect(warned()).toBe(true);
        clickHex(0, -2);
        expect(warned()).toBe(false);
    });

    test('the board does not move by part of a pixel while the menu above it changes', () => {
        const { panel, arena, clickHex, line } = mountAiming();
        // jsdom lays nothing out: the menu is as tall as its line is long,
        // and the page scrolls by whole pixels, as a browser's does.
        const LETTER = 0.3;
        let scrolled = 0;
        Object.defineProperty(document, 'scrollingElement', {
            configurable: true,
            value: {
                get scrollTop() { return scrolled; },
                set scrollTop(value) { scrolled = Math.round(value); },
            },
        });
        arena.getBoundingClientRect = () => {
            const top = 500 + (line() || '').length * LETTER - scrolled
                + (parseFloat(arena.style.marginTop) || 0);
            return { top, bottom: top + 300, height: 300 };
        };
        try {
            openSpell(panel, 'Ball');
            clickHex(0, -2);
            const { top } = arena.getBoundingClientRect();
            const menus = new Set([line().length]);
            [[2, -2], [0, -1], [0, -2], [2, -2]].forEach(([q, r]) => {
                clickHex(q, r);
                menus.add(line().length);
                expect(arena.getBoundingClientRect().top).toBeCloseTo(top, 6);
            });
            expect(menus.size).toBeGreaterThan(1);
        } finally {
            delete document.scrollingElement;
        }
    });

    test('nothing is drawn off the board\'s edge', () => {
        const { panel, arena, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, -2);
        expect(struck(arena)).toEqual({ full: [], share: [], solid: 1, hatched: 3 });
    });

    test('an enemy on the board is named, so that the spell follows them', async () => {
        const { panel, arena, clickHex, line, sent } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(2, -2);
        expect(pressedTargets(panel)).toEqual(['Dorn']);
        // It lands where the server says, not in the hex that was clicked.
        expect(line()).toBe('turn_panel.aimed_figure_burst Dorn strikes 7 4 5');
        expect(struck(arena)).toEqual({ full: [7], share: [4, 5], solid: 1, hatched: 6 });
        // Every hex of his body is the aim.
        expect(Array.from(arena.querySelectorAll('.arena-aim-hex[aria-pressed="true"]'))
            .map((hex) => hex.dataset.hex).sort()).toEqual(['1,-1', '2,-1', '2,-2']);
        expect(await sent()).toEqual({ ...CAST, spell_key: 'ball', target_id: 7 });
    });

    test('once "A hex…" is pressed a click on an enemy aims at the hex under it', async () => {
        const { panel, arena, hexAt, clickHex, line, sent } = mountAiming();
        openSpell(panel, 'Ball');
        const said = () => panel.querySelector('.turn-cast-hex-only');
        expect(said()).toBeNull();
        targets(panel).at(-1).click();
        // Nothing is aimed at yet, and the choice shows as made.
        expect(pressedTargets(panel)).toEqual(['turn_panel.cast_hex']);
        expect(said().textContent).toBe('turn_panel.cast_hex_only');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        expect(hexAt(2, -2).getAttribute('aria-label'))
            .toBe('turn_panel.aim_hex at 2,-2 strikes 7');
        // The far side of Dorn, clear of the caster and his friend.
        clickHex(2, -2);
        expect(line()).toBe('turn_panel.aimed_hex at 2,-2 strikes 7');
        expect(struck(arena).share).toEqual([]);
        // And it stays so for the next click, until a figure is named.
        clickHex(-2, 0);
        expect(pressedTargets(panel)).toEqual(['hex -2,0']);
        targets(panel)[0].click();
        expect(said()).toBeNull();
        clickHex(2, -2);
        expect(pressedTargets(panel)).toEqual(['Dorn']);
        targets(panel).at(-1).click();
        clickHex(2, -2);
        expect(await sent()).toEqual({ ...CAST, spell_key: 'ball', target_hex: [2, -2] });
    });

    test('a spell that followed an enemy goes at their hex once a hex is chosen', async () => {
        const { panel, clickHex, line, sent } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(2, -2);
        panel.querySelectorAll('.turn-push-amount')[1].click();
        targets(panel).at(-1).click();
        expect(line()).toBe('turn_panel.aimed_hex at 1,-1 strikes 7 4 5');
        expect(pressedTargets(panel)).toEqual(['hex 1,-1']);
        expect(await sent()).toEqual({
            ...CAST, spell_key: 'ball', push_mana: 1, target_hex: [1, -1],
        });
    });

    test('a friend\'s hex is aimed at as a hex', async () => {
        const { panel, clickHex, sent } = mountAiming();
        openSpell(panel, 'Bolt');
        clickHex(1, 0);
        expect(pressedTargets(panel)).toEqual(['hex 1,0']);
        expect(await sent()).toEqual({ ...CAST, spell_key: 'bolt', target_hex: [1, 0] });
    });

    test('naming a figure again takes the spell off the hex', async () => {
        const { panel, clickHex, sent } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        targets(panel)[0].click();
        expect(pressedTargets(panel)).toEqual(['Cora']);
        expect(await sent()).toEqual({ ...CAST, spell_key: 'ball', target_id: 6 });
    });

    test('moving the aim keeps the mana pushed', async () => {
        const { panel, clickHex, sent } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        panel.querySelectorAll('.turn-push-amount')[1].click();
        clickHex(2, -2);
        expect(panel.querySelectorAll('.turn-push-amount')[1].getAttribute('aria-pressed'))
            .toBe('true');
        clickHex(0, 2);
        expect(await sent()).toEqual({
            ...CAST, spell_key: 'ball', push_mana: 1, target_hex: [0, 2],
        });
    });

    test('another spell opened is not aimed where the last one was', () => {
        const { panel, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        openSpell(panel, 'Bolt');
        expect(pressedTargets(panel)).toEqual(['Cora']);
    });

    test('the AI\'s pick is of a figure: no amount is tagged for a hex', () => {
        const { panel, clickHex } = mountAiming({ extra: [
            { letter: 'h', rules_letter: 'h', name: 'CAST SPELL bolt', score: 0, rationale: '',
              target_id: 6, spell_key: 'bolt', push_mana: 1, cost: 'pushed' },
        ] });
        const tagged = () => panel.querySelectorAll('.turn-push .turn-option-ai-pick').length;
        openSpell(panel, 'Bolt');
        expect(tagged()).toBe(1);
        clickHex(0, 1);
        expect(tagged()).toBe(0);
        expect(targets(panel)[0].querySelector('.turn-option-ai-pick')).not.toBeNull();
    });

    test('a spell countered at a hex can be pressed there again', async () => {
        const { panel, line, sent } = mountAiming({ pressed: { key: 'ball', hex: [0, 1] } });
        const row = panel.querySelectorAll('.turn-spell')[1];
        expect(row.querySelector('.turn-spell-escalate').textContent)
            .toBe('turn_panel.presses_again');
        row.click();
        const [, , again, elsewhere] = targets(panel);
        expect(again.textContent)
            .toBe('hex 0,1 turn_panel.presses_again');
        expect(elsewhere.textContent).toBe('turn_panel.cast_hex');
        again.click();
        expect(pressedTargets(panel)).toEqual(['hex 0,1']);
        expect(line()).toContain('turn_panel.aimed_hex at 0,1');
        expect(await sent()).toEqual({ ...CAST, spell_key: 'ball', target_hex: [0, 1] });
    });

    test('pointing at a hex shows what it would strike; a finger only aims', () => {
        const { panel, arena, hexAt } = mountAiming();
        openSpell(panel, 'Ball');
        const point = (pointerType) => {
            const event = new Event('pointerenter');
            event.pointerType = pointerType;
            hexAt(0, 0).dispatchEvent(event);
        };
        point('touch');
        expect(struck(arena)).toEqual(NOTHING);
        point('mouse');
        expect(struck(arena)).toEqual({ full: [4], share: [5, 7], solid: 1, hatched: 6 });
        // Nothing is chosen by pointing, and leaving the board shows nothing.
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        arena.querySelector('.arena-aim').dispatchEvent(new Event('pointerleave'));
        expect(struck(arena)).toEqual(NOTHING);
    });

    test('the keyboard stops at the board once, and the arrows move the aim', async () => {
        const { panel, arena, hexAt, press, sent } = mountAiming();
        openSpell(panel, 'Ball');
        const stops = () => Array.from(arena.querySelectorAll('[tabindex="0"]'))
            .map((hex) => hex.dataset.hex);
        // It starts from a foe.
        expect(stops()).toEqual(['-2,0']);
        targets(panel).at(-1).click();
        expect(document.activeElement).toBe(hexAt(-2, 0));
        const at = (key) => {
            expect(press(key).defaultPrevented).toBe(true);
            return document.activeElement.dataset.hex;
        };
        expect(at('ArrowRight')).toBe('-1,0');
        expect(stops()).toEqual(['-1,0']);
        // Up and up again is straight up the board, and down again back.
        expect(['ArrowUp', 'ArrowUp', 'ArrowDown', 'ArrowDown'].map(at))
            .toEqual(['0,-1', '0,-2', '0,-1', '-1,0']);
        // The edge stops it, where the way on is off the board.
        expect(['ArrowLeft', 'ArrowLeft'].map(at)).toEqual(['-2,0', '-2,0']);
        at('ArrowRight');
        expect(struck(arena).share).toEqual([4, 6]);
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        // Enter aims, and the keyboard stays on the hex.
        expect(at('Enter')).toBe('-1,0');
        expect(hexAt(-1, 0).getAttribute('aria-pressed')).toBe('true');
        // Escape goes back to the choice in the menu.
        expect(press('Escape').defaultPrevented).toBe(true);
        expect(document.activeElement.textContent)
            .toBe('hex -1,0');
        expect(await sent()).toEqual({ ...CAST, spell_key: 'ball', target_hex: [-1, 0] });
    });

    test('any other key on the board is left alone', () => {
        const { panel, press } = mountAiming();
        openSpell(panel, 'Ball');
        targets(panel).at(-1).click();
        expect(press('Tab').defaultPrevented).toBe(false);
    });

    test('each hex says who is there, where, and whom the spell would strike', () => {
        const { panel, hexAt } = mountAiming();
        openSpell(panel, 'Ball');
        expect(hexAt(0, 1).getAttribute('aria-label'))
            .toBe('turn_panel.aim_hex at 0,1 strikes 4 5');
        expect(hexAt(-2, 0).getAttribute('aria-label'))
            .toBe('turn_panel.aim_figure hex -2,0 Cora strikes 6');
        openSpell(panel, 'Bolt');
        // Dorn is not on the Bolt's menu here, so a hex of his is a hex to it.
        expect(hexAt(2, -2).getAttribute('aria-label'))
            .toBe('turn_panel.aim_hex at 2,-2 strikes 7');
    });

    test('what the spell would do is said aloud and describes the confirm button', () => {
        const { panel, clickHex, line } = mountAiming();
        const status = document.getElementById('cast-status');
        const described = () => {
            const confirm = panel.querySelector('.turn-confirm');
            const by = confirm.getAttribute('aria-describedby');
            return by && document.getElementById(by).textContent;
        };
        expect(status.textContent).toBe('');
        expect(described()).toBe('turn_panel.needs_spell');
        openSpell(panel, 'Ball');
        expect(status.textContent).toBe('turn_panel.pick_aim');
        targets(panel)[0].click();
        expect(line()).toContain('turn_panel.aimed_figure_burst Cora');
        expect(status.textContent).toBe(line());
        expect(described()).toBe(line());
        clickHex(0, 1);
        expect(line()).toContain('at 0,1');
        expect(status.textContent).toBe(line());
        expect(described()).toBe(line());
        // The element that is listened to is the one that was there.
        expect(document.getElementById('cast-status')).toBe(status);
        panel.querySelector('.turn-cast-standdown').click();
        expect(status.textContent).toBe('');
    });

    test('the line has the room of its longest from the moment a spell opens', () => {
        const { panel, bar, clickHex, line } = mountAiming();
        const room = (place) => Array.from(
            place.querySelectorAll('.turn-cast-unseen'), (unseen) => unseen.dataset.line
        );
        openSpell(panel, 'Ball');
        const kept = room(panel);
        expect(kept.length).toBeGreaterThan(0);
        expect(room(bar)).toEqual(kept);
        const longest = Math.max(...kept.map((text) => text.length));
        AIM_CELLS.forEach(([q, r]) => {
            clickHex(q, r);
            expect(line().length).toBeLessThanOrEqual(longest);
            expect(room(panel)).toEqual(kept);
        });
        panel.querySelectorAll('.turn-cast-unseen').forEach((unseen) => {
            expect(unseen.getAttribute('aria-hidden')).toBe('true');
            expect(unseen.textContent).toBe('');
        });
    });

    test('a key held down aims at nothing, and the browser keeps its own keys', () => {
        const { panel, press } = mountAiming();
        openSpell(panel, 'Ball');
        targets(panel).at(-1).click();
        const on = document.activeElement;
        expect(press('Enter', { repeat: true }).defaultPrevented).toBe(true);
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        ['altKey', 'ctrlKey', 'metaKey'].forEach((modifier) => {
            expect(press('ArrowRight', { [modifier]: true }).defaultPrevented).toBe(false);
            expect(document.activeElement).toBe(on);
        });
        expect(press('Enter').defaultPrevented).toBe(true);
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
    });

    test('a share is hatched by the pattern in the same drawing', () => {
        const { panel, arena, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        const edge = arena.querySelector('.arena-struck-edge').getAttribute('fill');
        expect(edge).toBe(`url(#${arena.querySelector('pattern').id})`);
    });

    test('an aim does not move the board where the menu above it changes height', () => {
        const { panel, arena, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        // The line above grows by 18 pixels with the aim.
        let top = 400;
        arena.getBoundingClientRect = () => ({ top, bottom: top + 300 });
        const page = document.scrollingElement || document.documentElement;
        page.scrollTop = 100;
        Object.defineProperty(panel, 'hidden', {
            configurable: true, get: () => false, set: () => { top = 418; },
        });
        clickHex(0, 1);
        expect(page.scrollTop).toBe(118);
    });

    test('the choice of a hex brings the board on the screen where it is off it', () => {
        const { panel, arena } = mountAiming();
        openSpell(panel, 'Ball');
        arena.getBoundingClientRect = () => ({ top: 0, bottom: 300 });
        targets(panel).at(-1).click();
        expect(arena.scrollIntoView).not.toHaveBeenCalled();
        arena.getBoundingClientRect = () => ({ top: 600, bottom: 5000 });
        targets(panel).at(-1).click();
        expect(arena.scrollIntoView).toHaveBeenCalledWith({ block: 'start' });
    });

    test('the buttons beneath the board move the aim a hex at a time', async () => {
        const { panel, bar, sent } = mountAiming();
        openSpell(panel, 'Ball');
        const step = (name) => Array.from(bar.querySelectorAll('.arena-aim-step'))
            .find((button) => button.getAttribute('aria-label') === `turn_panel.aim_step way ${name}`);
        // From the foe the aim starts at, with nothing beyond the edge: the
        // dimmed step is described by the line beneath that says why (#405),
        // and a step that moves the aim is not.
        expect(step('-1,0').getAttribute('aria-disabled')).toBe('true');
        const closed = bar.querySelector('.arena-aim-closed');
        expect(closed.textContent).toBe('turn_panel.aim_step_closed');
        expect(step('-1,0').getAttribute('aria-describedby')).toBe(closed.id);
        expect(step('1,0').hasAttribute('aria-describedby')).toBe(false);
        step('-1,0').focus();
        step('-1,0').click();
        expect(pressedTargets(panel)).toEqual([]);
        expect(document.activeElement).toBe(step('-1,0'));
        step('1,0').focus();
        step('1,0').click();
        expect(pressedTargets(panel)).toEqual(['hex -1,0']);
        // The same button is there to press again.
        expect(document.activeElement).toBe(step('1,0'));
        // A step to the edge keeps the keyboard on the button that made it.
        step('-1,0').focus();
        step('-1,0').click();
        expect(step('-1,0').getAttribute('aria-disabled')).toBe('true');
        expect(document.activeElement).toBe(step('-1,0'));
        step('1,0').click();
        step('0,1').click();
        expect(await sent()).toEqual({ ...CAST, spell_key: 'ball', target_hex: [-1, 1] });
    });

    test('a step onto an enemy aims at the hex, so that the next one goes on', () => {
        const { panel, bar, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(2, -2);
        const step = (name) => Array.from(bar.querySelectorAll('.arena-aim-step'))
            .find((button) => button.getAttribute('aria-label') === `turn_panel.aim_step way ${name}`);
        // From where the Ball lands, through another of Dorn's hexes.
        for (const [way, hex] of [['1,0', '2,-1'], ['0,1', '2,0']]) {
            step(way).click();
            expect(pressedTargets(panel)).toEqual([`hex ${hex}`]);
        }
    });
});

/**
 * The battle changing under a spell being aimed (#365): a Game Master's ruling
 * rebuilds the menu, or the turn moves on. The page hears of it from its poll.
 */
/**
 * An engaged caster may aim and may Shift a hex first (#365). One control says
 * which of the two a press on the board is for, and everything said of the
 * aim is read from the hex the spell would be cast from.
 */
describe('aiming a spell with a Shift to choose (#365)', () => {
    afterEach(() => { delete global.ResizeObserver; });

    const control = (panel) => panel.querySelector('.turn-board-press');
    const choice = (panel, key) => panel.querySelector(`[data-focus-key="board-${key}"]`);
    const pressedChoice = (panel) => Array.from(
        control(panel).querySelectorAll('[aria-pressed="true"]')
    ).map((button) => button.textContent);
    const shiftHex = (arena, hex) => arena.querySelector(`.arena-destination[data-hex="${hex}"]`);
    const click = (part) => part.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const focusable = (arena, kind) => arena.querySelectorAll(
        `${kind}[role="button"], ${kind}[tabindex]`
    ).length;
    const moving = (panel) => {
        const line = panel.querySelector('.turn-destination-line');
        return line && line.textContent;
    };
    const lost = (panel) => Array.from(
        panel.querySelectorAll('.turn-cast-lost'), (one) => one.textContent
    );
    const named = (panel, name) => Array.from(
        panel.querySelectorAll('.turn-craft-target-figure')
    ).find((button) => button.firstChild.textContent === name);

    /** The page with the Ball open and Shifts to choose. */
    function open(spell = 'Ball') {
        const page = mountAiming({ shifts: true });
        openSpell(page.panel, spell);
        return {
            ...page,
            /** Choose a Shift with the mouse, as the control has it. */
            shiftTo: (hex) => {
                const toShifts = choice(page.panel, 'shifts');
                if (toShifts) { toShifts.click(); }
                click(shiftHex(page.arena, hex));
            },
        };
    }

    test('there is no control for a spell with no Shift, or with no aim', () => {
        const { panel, arena } = mountAiming();
        openSpell(panel, 'Ball');
        expect(control(panel)).toBeNull();
        expect(arena.querySelector('.arena-destination')).toBeNull();
        const heal = open('Heal');
        expect(control(heal.panel)).toBeNull();
        expect(focusable(heal.arena, '.arena-destination')).toBe(2);
    });

    test('it opens aiming: the Shift hexes are marked, and take no press', () => {
        const { panel, arena, hexAt, clickHex } = open();
        expect(pressedChoice(panel)).toEqual(['turn_panel.board_aims Ball']);
        expect(control(panel).getAttribute('aria-label')).toBe('turn_panel.board_press');
        expect(arena.querySelectorAll('.arena-destination')).toHaveLength(2);
        expect(focusable(arena, '.arena-destination')).toBe(0);
        expect(arena.querySelector('.arena-destinations.is-marks-only')).not.toBeNull();
        expect(arena.lastChild.classList.contains('arena-aim')).toBe(true);
        // Nothing in the menu speaks of marked hexes.
        expect(moving(panel)).toBeNull();
        click(shiftHex(arena, '0,1'));
        expect(moving(panel)).toBeNull();
        // The same hex is one to aim at.
        clickHex(0, 1);
        expect(hexAt(0, 1).getAttribute('aria-pressed')).toBe('true');
        expect(moving(panel)).toBeNull();
    });

    test('turned to the Shift, the board takes that alone', () => {
        const { panel, arena, clickHex, line } = open();
        clickHex(0, 1);
        choice(panel, 'shifts').click();
        expect(pressedChoice(panel)).toEqual(['turn_panel.board_shifts']);
        expect(focusable(arena, '.arena-destination')).toBe(2);
        expect(focusable(arena, '.arena-aim-hex')).toBe(0);
        expect(arena.lastChild.classList.contains('arena-destinations')).toBe(true);
        expect(moving(panel)).toBe('turn_panel.pick_hex 2');
        // The aim still shows: the hex, and whom it would strike.
        expect(arena.querySelector('.arena-aim-hex.is-aimed').dataset.hex).toBe('0,1');
        expect(arena.querySelectorAll('.arena-struck-full')).toHaveLength(1);
        click(arena.querySelector('.arena-aim-hex.is-aimed'));
        expect(line()).toBe('turn_panel.aimed_hex at 0,1 strikes 4 5');
        // And back.
        choice(panel, 'aims').click();
        expect(focusable(arena, '.arena-aim-hex')).toBe(AIM_CELLS.length);
        expect(focusable(arena, '.arena-destination')).toBe(0);
        expect(moving(panel)).toBeNull();
    });

    test('with nothing aimed at, the menu asks for no hex to aim at meanwhile', () => {
        const { panel, line } = open();
        expect(line()).toBe('turn_panel.pick_aim');
        choice(panel, 'shifts').click();
        expect(line()).toBe('turn_panel.pick_target');
        named(panel, 'turn_panel.cast_hex').click();
        expect(pressedChoice(panel)).toEqual(['turn_panel.board_aims Ball']);
        expect(panel.querySelector('.turn-cast-hex-only')).not.toBeNull();
        choice(panel, 'shifts').click();
        expect(panel.querySelector('.turn-cast-hex-only')).toBeNull();
    });

    test('from the keyboard: Enter picks the Shift, and a second Enter not again', () => {
        const { panel, arena, press } = open();
        choice(panel, 'shifts').focus();
        choice(panel, 'shifts').click();
        expect(document.activeElement).toBe(shiftHex(arena, '0,1'));
        press('Enter');
        expect(moving(panel)).toBe('turn_panel.moving_to 0,1 off');
        expect(pressedChoice(panel)).toEqual(['turn_panel.board_aims Ball']);
        // The keyboard is on the aim now, and on the hex it moves on from,
        // not on the caster's own.
        const on = document.activeElement;
        expect(on.classList.contains('arena-aim-hex')).toBe(true);
        expect(on.getAttribute('tabindex')).toBe('0');
        expect(on.dataset.hex).not.toBe('0,1');
        press('Enter', { repeat: true });
        press('Enter');
        expect(moving(panel)).toBe('turn_panel.moving_to 0,1 off');
    });

    test('Enter held down on the way picks no Shift', () => {
        const { panel, press } = open();
        choice(panel, 'shifts').click();
        press('Enter', { repeat: true });
        expect(pressedChoice(panel)).toEqual(['turn_panel.board_shifts']);
    });

    test('Escape leaves the Shift as it was, and goes back to the control', () => {
        const { panel, press } = open();
        choice(panel, 'shifts').click();
        press('Escape');
        expect(pressedChoice(panel)).toEqual(['turn_panel.board_aims Ball']);
        expect(document.activeElement).toBe(choice(panel, 'shifts'));
        expect(moving(panel)).toBeNull();
    });

    test('a repaint keeps the keyboard on the Shift hex it was on', () => {
        const { panel, arena, press } = open();
        choice(panel, 'shifts').click();
        shiftHex(arena, '-1,0').focus();
        // The scoring switch repaints the menu; the board repaints with a poll.
        press('a');
        expect(document.activeElement).toBe(shiftHex(arena, '-1,0'));
    });

    test('whom it would strike is told from the hex shifted to, and told again', () => {
        const { panel, arena, clickHex, line, shiftTo } = open();
        clickHex(0, 2);
        expect(line()).toBe('turn_panel.aimed_hex at 0,2 strikes nobody');
        const note = () => panel.querySelector('.turn-cast-note');
        expect(note().classList.contains('is-own-side')).toBe(false);
        shiftTo('0,1');
        expect(line()).toBe('turn_panel.aimed_hex at 0,2 from 0,1 strikes 4');
        expect(note().classList.contains('is-own-side')).toBe(true);
        expect(document.getElementById('cast-status').textContent).toBe(line());
        // The caster is ringed where he would stand.
        const mark = arena.querySelector('.arena-destination-mark');
        const ring = arena.querySelector('[data-struck="4"]');
        expect([ring.getAttribute('cx'), ring.getAttribute('cy')])
            .toEqual([mark.getAttribute('cx'), mark.getAttribute('cy')]);
        shiftTo('-1,0');
        expect(line()).toBe('turn_panel.aimed_hex at 0,2 from -1,0 strikes nobody');
        panel.querySelector('.turn-destination-clear').click();
        expect(line()).toBe('turn_panel.aimed_hex at 0,2 strikes nobody');
        expect(moving(panel)).toBeNull();
    });

    test('the Shift may be picked first, and goes with the cast', async () => {
        const { panel, hexAt, clickHex, shiftTo, sent } = open();
        shiftTo('0,1');
        expect(hexAt(0, 2).getAttribute('aria-label'))
            .toBe('turn_panel.aim_hex at 0,2 from 0,1 strikes 4');
        clickHex(0, 2);
        panel.querySelectorAll('.turn-push-amount')[1].click();
        expect(moving(panel)).toBe('turn_panel.moving_to 0,1 off');
        expect(await sent()).toEqual({
            combatant_id: 4, turn: 2, letter: 'r', spell_key: 'ball', push_mana: 1,
            target_hex: [0, 2], destination: [0, 1],
        });
    });

    test('it stays while another target or spell is chosen, and goes with the stage', () => {
        const { panel, arena, shiftTo } = open();
        shiftTo('0,1');
        named(panel, 'Cora').click();
        expect(moving(panel)).toBe('turn_panel.moving_to 0,1 off');
        openSpell(panel, 'Heal');
        expect(moving(panel)).toBe('turn_panel.moving_to 0,1 off');
        panel.querySelector('.turn-cast-standdown').click();
        expect(arena.querySelector('.arena-destination')).toBeNull();
        panel.querySelector('.turn-option-cast').click();
        openSpell(panel, 'Ball');
        expect(moving(panel)).toBeNull();
        expect(arena.querySelector('.arena-destination.is-chosen')).toBeNull();
    });

    test('a hex picked for another action is not the cast\'s', () => {
        const { panel, arena } = mountAiming({ shifts: true, moves: true });
        panel.querySelector('.turn-option:not(.turn-option-cast)').click();
        click(shiftHex(arena, '0,1'));
        expect(moving(panel)).toBe('turn_panel.moving_to 0,1 off');
        if (!panel.querySelector('.turn-spell')) {
            panel.querySelector('.turn-option-cast').click();
        }
        openSpell(panel, 'Ball');
        expect(moving(panel)).toBeNull();
        expect(arena.querySelector('.arena-destination.is-chosen')).toBeNull();
    });

    test('a friend it leaves behind is let go, and is back when it is cleared', () => {
        const { panel, shiftTo } = open('Heal');
        named(panel, 'Bram').click();
        shiftTo('0,1');
        expect(lost(panel)).toEqual([]);
        expect(named(panel, 'Bram').getAttribute('aria-pressed')).toBe('true');
        shiftTo('-1,0');
        expect(lost(panel)).toEqual(['turn_panel.shift_target_lost Bram Heal']);
        expect(named(panel, 'Bram').disabled).toBe(true);
        expect(named(panel, 'Bram').textContent).toContain('left behind');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        expect(moving(panel)).toBe('turn_panel.moving_to -1,0 off');
        panel.querySelector('.turn-destination-clear').click();
        expect(lost(panel)).toEqual([]);
        expect(named(panel, 'Bram').getAttribute('aria-pressed')).toBe('true');
        expect(panel.querySelector('.turn-confirm').disabled).toBe(false);
    });

    describe('where a friend may be cast on only from a hex beside them', () => {
        const SHIELDS_FOR = { 5: ['Bram', [0, 1]], 9: ['Cato', [-1, 0]] };
        /**
         * A menu with a Shield for Bram (5), from 0,1 alone, and Cato (9),
         * from -1,0 alone, or the one of them in `open`; whoever is not has
         * one up, as Ivo has: the first target is closed. With `borrowing`,
         * it is paid for by borrowing alone.
         */
        function mountShields(open = [5, 9], borrowing = false) {
            return mountAiming({
                shifts: true,
                change: ({ candidates, magic }) => {
                    candidates.push(...open.map((id) => ({
                        ...candidates.find(({ spell_key: spell }) => spell === 'heal'),
                        name: 'CAST SPELL shield', spell_key: 'shield', target_id: id,
                        ...(borrowing ? { borrow: true, borrowed: 1 } : {}),
                        destinations: [SHIELDS_FOR[id][1]],
                        destination_bearings: [`${SHIELDS_FOR[id][1]} off`],
                    })));
                    const target = (id, name) => ({
                        key: 'shield', name: 'Shield', target_id: id, target_name: name,
                        cost: '1', note: '61%', castable: open.includes(id) && !borrowing,
                        reason: open.includes(id) ? 'borrow 1' : 'already up',
                    });
                    magic.casts.push(...castsFrom([
                        target(4, 'Ivo'), target(5, 'Bram'), target(9, 'Cato'),
                    ]));
                    magic.shifts['0,1'].left_behind = { 9: 'left behind' };
                    magic.shifts['-1,0'].left_behind = { 5: 'left behind' };
                },
            });
        }
        function openShield() {
            const page = mountShields();
            openSpell(page.panel, 'Shield');
            return page;
        }
        const shieldRow = (panel) => Array.from(panel.querySelectorAll('.turn-spell'))
            .find((row) => row.querySelector('.turn-spell-name').textContent === 'Shield');
        const shieldNote = (panel) => shieldRow(panel)
            .querySelector('.turn-spell-note').textContent;
        /** Open the Ball and choose the Shift to `hex` for it. */
        function shiftForBall({ panel, arena }, hex) {
            openSpell(panel, 'Ball');
            choice(panel, 'shifts').click();
            click(shiftHex(arena, hex));
        }
        const offered = (arena) => Array.from(
            arena.querySelectorAll('.arena-destination'), (hex) => hex.dataset.hex
        ).sort();

        test('the one named has the hexes beside them, and no other\'s', () => {
            const { panel, arena } = openShield();
            named(panel, 'Cato').click();
            expect(offered(arena)).toEqual(['-1,0']);
            expect(moving(panel)).toBe('turn_panel.pick_hex 1');
            click(shiftHex(arena, '-1,0'));
            expect(moving(panel)).toBe('turn_panel.moving_to -1,0 off');
            expect(named(panel, 'Cato').getAttribute('aria-pressed')).toBe('true');
            expect(lost(panel)).toEqual([]);
            panel.querySelector('.turn-destination-clear').click();
            named(panel, 'Bram').click();
            expect(offered(arena)).toEqual(['0,1']);
        });

        test('with nobody named yet, every target\'s hexes may be picked', () => {
            const { panel, arena } = openShield();
            expect(offered(arena)).toEqual(['-1,0', '0,1']);
            expect(moving(panel)).toBe('turn_panel.pick_hex 2');
            click(shiftHex(arena, '0,1'));
            expect(named(panel, 'Cato').disabled).toBe(true);
            // Still both: the other is a change of mind away.
            expect(offered(arena)).toEqual(['-1,0', '0,1']);
            click(shiftHex(arena, '-1,0'));
            expect(moving(panel)).toBe('turn_panel.moving_to -1,0 off');
            expect(named(panel, 'Bram').disabled).toBe(true);
            named(panel, 'Cato').click();
            expect(moving(panel)).toBe('turn_panel.moving_to -1,0 off');
            expect(offered(arena)).toEqual(['-1,0']);
        });

        test('a Shift that closes the whole spell is the reason its row gives', () => {
            const page = mountShields([5]);
            const { panel } = page;
            expect(shieldRow(panel).disabled).toBe(false);
            shiftForBall(page, '-1,0');
            expect(shieldRow(panel).disabled).toBe(true);
            expect(shieldNote(panel)).toBe('turn_panel.shift_closes');
            // As it says: leaving the hex unpicked opens it again.
            panel.querySelector('.turn-destination-clear').click();
            expect(shieldRow(panel).disabled).toBe(false);
            expect(shieldNote(panel)).toBe('61%');
        });

        test('a spell still open to somebody says nothing of the Shift', () => {
            const page = mountShields([5, 9], true);
            shiftForBall(page, '-1,0');
            expect(shieldRow(page.panel).disabled).toBe(false);
            expect(shieldNote(page.panel)).toBe('borrow 1');
        });

        test('a Shift is no reason where the spell was closed without it', () => {
            const page = mountShields([]);
            expect(shieldNote(page.panel)).toBe('already up');
            shiftForBall(page, '-1,0');
            expect(shieldRow(page.panel).disabled).toBe(true);
            expect(shieldNote(page.panel)).toBe('already up');
        });

        test('nor for a friend who could not be named without it', () => {
            const page = mountShields([9]);
            const { panel, arena } = page;
            openSpell(panel, 'Shield');
            click(shiftHex(arena, '-1,0'));
            expect(named(panel, 'Bram').disabled).toBe(true);
            expect(named(panel, 'Bram').textContent).toContain('already up');
            expect(named(panel, 'Bram').textContent).not.toContain('left behind');
        });
    });

    test('a friend it leaves behind may not be named by borrowing either', () => {
        const { panel, arena } = mountAiming({
            shifts: true,
            change: ({ candidates, magic }) => {
                const toBram = candidates.find(({ spell_key: spell, target_id: target }) => (
                    spell === 'heal' && target === 5
                ));
                Object.assign(toBram, { borrow: true, borrowed: 2 });
                magic.casts.find(({ key }) => key === 'heal').targets[1].castable = false;
            },
        });
        openSpell(panel, 'Heal');
        expect(named(panel, 'Bram').disabled).toBe(false);
        click(shiftHex(arena, '-1,0'));
        expect(named(panel, 'Bram').disabled).toBe(true);
    });

    test('a hex that may not be aimed at from there is let go, and said to be', () => {
        const page = mountAiming({
            shifts: true,
            change: ({ magic }) => {
                const { aim } = magic.shifts['0,1'];
                aim.hexes = aim.hexes.filter(({ hex }) => String(hex) !== '0,2');
            },
        });
        const { panel, arena, clickHex } = page;
        openSpell(panel, 'Ball');
        clickHex(0, 2);
        choice(panel, 'shifts').click();
        click(shiftHex(arena, '0,1'));
        expect(lost(panel)).toEqual(['turn_panel.shift_hex_lost Ball']);
        expect(panel.querySelector('.turn-confirm').disabled).toBe(true);
        expect(arena.querySelector('.arena-aim-hex.is-aimed')).toBeNull();
    });

    describe('when the battle changes', () => {
        beforeEach(() => jest.useFakeTimers());
        afterEach(() => jest.useRealTimers());

        async function moveOn(pending, turn = 1) {
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    status: 'paused', turn, events: [], seats: [], pending,
                    view: {
                        ...sampleState(AIM_FIGURES),
                        arena: { orientation: 'pointy', cells: AIM_CELLS },
                    },
                }),
            });
            await jest.advanceTimersByTimeAsync(2100);
            expect(global.fetch).toHaveBeenCalled();
        }
        const later = (change = () => {}) => {
            const pending = { ...aimPending({ shifts: true }), menu: 'the new menu' };
            change(pending);
            return pending;
        };

        test('the Shift is kept, and what the board was turned to', async () => {
            const { panel, arena, clickHex, line, shiftTo } = open();
            clickHex(0, 2);
            shiftTo('0,1');
            choice(panel, 'shifts').click();
            await moveOn(later());
            expect(moving(panel)).toBe('turn_panel.moving_to 0,1 off');
            expect(line()).toBe('turn_panel.aimed_hex at 0,2 from 0,1 strikes 4');
            expect(pressedChoice(panel)).toEqual(['turn_panel.board_shifts']);
            expect(document.activeElement).toBe(shiftHex(arena, '0,1'));
        });

        test('one that can no longer be made is said to be, the aim kept', async () => {
            const { panel, clickHex, line, shiftTo } = open();
            clickHex(0, 2);
            shiftTo('0,1');
            await moveOn(later((pending) => {
                pending.candidates.filter(({ letter }) => letter === 'r').forEach((option) => {
                    option.destinations = [[-1, 0]];
                    option.destination_bearings = ['-1,0 off'];
                });
                delete pending.magic.shifts['0,1'];
            }));
            expect(lost(panel)).toEqual(['turn_panel.shift_gone']);
            expect(moving(panel)).toBeNull();
            expect(line()).toBe('turn_panel.aimed_hex at 0,2 strikes nobody');
        });

        test('one lost with every other Shift leaves the board to the aim', async () => {
            const { panel, arena, clickHex, shiftTo } = open();
            clickHex(0, 2);
            shiftTo('0,1');
            choice(panel, 'shifts').click();
            await moveOn({ ...aimPending(), menu: 'the new menu' });
            expect(lost(panel)).toEqual(['turn_panel.shift_gone']);
            expect(control(panel)).toBeNull();
            expect(focusable(arena, '.arena-aim-hex')).toBe(AIM_CELLS.length);
            // The keyboard is on the aim, not on what was the Shift's hex.
            expect(document.activeElement.dataset.hex).toBe('0,2');
        });
    });
});

describe('a half-made cast when the battle changes (#365)', () => {
    beforeEach(() => jest.useFakeTimers());
    afterEach(() => {
        jest.useRealTimers();
        delete global.ResizeObserver;
    });

    const pressed = (panel) => Array.from(
        panel.querySelectorAll('.turn-spell-controls [aria-pressed="true"]')
    ).map((button) => button.firstChild.textContent);
    const lost = (panel) => Array.from(panel.querySelectorAll('.turn-cast-lost'))
        .map((line) => line.textContent);
    const confirm = (panel) => panel.querySelector('.turn-confirm');

    /** The battle's answer while it waits on `pending`, a pause of `turn`. */
    const waitingOn = (pending, turn) => ({
        ok: true,
        json: async () => ({
            status: 'awaiting', turn, events: [], seats: [], pending,
            view: {
                ...sampleState(AIM_FIGURES),
                arena: { orientation: 'pointy', cells: AIM_CELLS },
            },
        }),
    });

    /** The page's next poll answered with that. */
    async function moveOn(pending, turn = 1) {
        global.fetch = jest.fn().mockResolvedValue(waitingOn(pending, turn));
        await jest.advanceTimersByTimeAsync(2100);
        expect(global.fetch).toHaveBeenCalled();
    }

    /** The pause with the ball's casts changed: those `keep` refuses go. */
    function without(keep, change = () => {}) {
        const pending = aimPending();
        pending.candidates = pending.candidates.filter(keep);
        pending.magic.casts.forEach((spell) => spell.targets.forEach((target) => {
            target.castable = pending.candidates.some((option) => (
                option.spell_key === spell.key && option.target_id === target.target_id
            ));
        }));
        change(pending);
        return pending;
    }
    const noCora = () => without((option) => option.target_id !== 6);
    const CORAS_MOVE = {
        combatant_id: 6, turn: 2, display_name: 'Cora', player: 'alex',
        is_you: false, candidates: [],
    };
    const noBall = () => without((option) => option.spell_key !== 'ball');

    test('an aim at a hex is kept, and told for the board as it now is', async () => {
        const { panel, hexAt, clickHex, line, bar } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        hexAt(0, 1).focus();
        const pending = aimPending();
        pending.turn = 3;
        pending.menu = 'the new menu';
        pending.magic.aim.areas[1].struck['0,1'].line = 'strikes only 4';
        await moveOn(pending, 2);
        expect(pressed(panel)).toEqual(['hex 0,1', 'turn_panel.push_none']);
        expect(line()).toBe('turn_panel.aimed_hex at 0,1 strikes only 4');
        expect(lost(panel)).toEqual([]);
        expect(lost(bar)).toEqual([]);
        expect(document.activeElement).toBe(hexAt(0, 1));
        global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 400, json: async () => ({}) });
        require('../api.js');
        confirm(panel).click();
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toMatchObject({
            turn: 3, menu: 'the new menu', spell_key: 'ball', target_hex: [0, 1],
        });
    });

    test('a figure named, and the mana pushed, are kept', async () => {
        const { panel, clickHex, line } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(-2, 0);
        panel.querySelectorAll('.turn-push-amount')[1].click();
        const before = pressed(panel);
        expect(before[0]).toBe('Cora');
        // Another option ahead of them: the choice is the cast, not its place.
        const pending = aimPending();
        pending.candidates.unshift({ ...pending.candidates[0], name: 'DODGE' });
        await moveOn(pending);
        expect(pressed(panel)).toEqual(before);
        expect(line()).toContain('turn_panel.aimed_figure_burst Cora');
        expect(confirm(panel).disabled).toBe(false);
    });

    test('a figure no longer to be had is said to be, and nobody put in their place', async () => {
        const { panel, arena, bar, clickHex, line } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(-2, 0);
        await moveOn(noCora());
        const words = 'turn_panel.target_lost Cora Ball';
        expect(lost(panel)).toEqual([words]);
        expect(lost(bar)).toEqual([words]);
        expect(document.getElementById('cast-status').textContent)
            .toBe(`${words} turn_panel.pick_aim`);
        // Dorn is the one left, and is still the reader's to choose.
        expect(pressed(panel)).toEqual([]);
        expect(line()).toBe('turn_panel.pick_aim');
        expect(confirm(panel).disabled).toBe(true);
        // It stays said while the battle goes on, until something is chosen.
        const later = noCora();
        later.turn = 3;
        await moveOn(later, 2);
        expect(lost(panel)).toEqual([words]);
        clickHex(0, 1);
        expect(lost(panel)).toEqual([]);
        expect(lost(bar)).toEqual([]);
        // And what was chosen since is what the next change finds.
        await moveOn(aimPending(), 3);
        expect(pressed(panel)).toEqual(['hex 0,1', 'turn_panel.push_none']);
        expect(arena.querySelectorAll('.arena-struck-full')).toHaveLength(1);
    });

    test('what was lost is taken up again if the menu has it again', async () => {
        const { panel, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(-2, 0);
        await moveOn(noCora());
        await moveOn(aimPending(), 2);
        expect(pressed(panel)[0]).toBe('Cora');
        expect(lost(panel)).toEqual([]);
    });

    test('a spell no longer on the menu is said to be', async () => {
        const { panel, hexAt, bar, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        hexAt(0, 1).focus();
        await moveOn(noBall());
        expect(lost(panel)).toEqual(['turn_panel.cast_lost Ball']);
        // Beneath the board too, where it was being aimed, and nothing else.
        expect(bar.hidden).toBe(false);
        expect(bar.children).toHaveLength(1);
        expect(confirm(panel).disabled).toBe(true);
        // The hex the keyboard was on is no control now.
        expect(panel.contains(document.activeElement)).toBe(true);
        panel.querySelector('.turn-option').click();
        expect(lost(panel)).toEqual([]);
        expect(bar.hidden).toBe(true);
        await moveOn(aimPending(), 2);
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
    });

    test('a hex the spell no longer takes is said to be', async () => {
        const { panel, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        await moveOn(without(() => true, (pending) => {
            pending.magic.aim.hexes = pending.magic.aim.hexes
                .filter(({ hex }) => hex.join() !== '0,1');
        }));
        expect(lost(panel)).toEqual(['turn_panel.hex_lost Ball']);
        expect(pressed(panel)).toEqual([]);
        expect(confirm(panel).disabled).toBe(true);
    });

    test('mana no longer to be pushed is said to be, the aim kept', async () => {
        const { panel, clickHex, line } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        panel.querySelectorAll('.turn-push-amount')[1].click();
        await moveOn(without((option) => !option.push_mana));
        expect(lost(panel)).toEqual(['turn_panel.mana_lost Ball']);
        expect(pressed(panel)).toEqual(['hex 0,1']);
        expect(line()).toContain('turn_panel.aimed_hex at 0,1');
        expect(confirm(panel).disabled).toBe(true);
        // What to press is said, and there to be pressed (#401).
        expect(panel.querySelector('.turn-needs').textContent).toBe('turn_panel.needs_push');
        expect(document.getElementById('cast-status').textContent)
            .toContain('turn_panel.needs_push');
        const amounts = panel.querySelectorAll('.turn-push-amount');
        expect(Array.from(amounts, (button) => button.textContent))
            .toEqual(['turn_panel.push_none']);
        amounts[0].click();
        expect(confirm(panel).disabled).toBe(false);
        expect(lost(panel)).toEqual([]);
    });

    test('a spell waiting for its mana is chosen once the pool pays for it', async () => {
        const { panel, clickHex } = mountAiming({ change: (pending) => {
            pending.candidates.filter(({ spell_key: key }) => key === 'ball').forEach((option) => {
                option.borrow = true;
                option.borrowed = 2;
            });
        } });
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        expect(confirm(panel).disabled).toBe(true);
        expect(panel.querySelector('.turn-needs').textContent).toBe('turn_panel.needs_mana 2');
        await moveOn(aimPending());
        expect(pressed(panel)).toContain('hex 0,1');
        expect(confirm(panel).disabled).toBe(false);
    });

    test('it waits while somebody else is awaited', async () => {
        const { panel, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        await moveOn(CORAS_MOVE);
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
        // Another caster of the same player's has an aim of their own to make.
        await moveOn({ ...aimPending(), combatant_id: 5, display_name: 'Bram' }, 2);
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
        await moveOn(aimPending(), 3);
        expect(pressed(panel)[0]).toBe('hex 0,1');
    });

    test('the aim moves on from where the figure now is', async () => {
        const { panel, arena, clickHex } = mountAiming();
        const cursor = () => arena.querySelector('.arena-aim-hex[tabindex="0"]').dataset.hex;
        openSpell(panel, 'Ball');
        clickHex(2, -2);
        await moveOn(without(() => true, (pending) => { pending.turn = 3; }), 2);
        expect(cursor()).toBe('2,-2');
        // Dorn has stepped back: the hex he was pressed in is empty.
        await moveOn(without(() => true, (pending) => {
            pending.magic.aim.hexes.find(({ hex }) => hex.join() === '2,-2').target_id = null;
        }), 3);
        expect(pressed(panel)[0]).toBe('Dorn');
        expect(cursor()).toBe('1,-1');
    });

    test('a cast that was taken is not taken up again', async () => {
        const { panel, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        require('../api.js');
        const next = aimPending();
        next.turn = 3;
        global.fetch = jest.fn().mockResolvedValue(waitingOn(next, 2));
        confirm(panel).click();
        await jest.advanceTimersByTimeAsync(0);
        expect(panel.querySelector('.turn-prompt').textContent).toContain('3');
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
        next.turn = 4;
        await moveOn(next, 3);
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
    });

    test('nor when the page hears the turn move on before its answer', async () => {
        const { panel, clickHex } = mountAiming();
        openSpell(panel, 'Ball');
        clickHex(0, 1);
        require('../api.js');
        let answer = null;
        global.fetch = jest.fn((url) => (url === '/act/'
            ? new Promise((resolve) => { answer = resolve; })
            : Promise.resolve(waitingOn(CORAS_MOVE, 2))));
        confirm(panel).click();
        await jest.advanceTimersByTimeAsync(2100);
        expect(panel.textContent).toContain('Cora');
        answer(waitingOn(CORAS_MOVE, 2));
        await jest.advanceTimersByTimeAsync(0);
        await moveOn(aimPending(), 3);
        expect(panel.querySelector('.turn-cast-stage')).toBeNull();
    });
});

/**
 * A battle that went back under the page (#9, #89): a restart made elsewhere.
 * The arena's poll announces it on the arena; a page that can draw the arena
 * again in place (the GM chat's Battle tab) cancels the announcement and does,
 * and only a page where nothing cancels it reloads.
 */
describe('a battle that went back under the page (#89)', () => {
    /** An arena in `holder`, on turn 3, polling as a player's page does. */
    function mountArenaOnTurnThree(holder) {
        holder.innerHTML = `
            <strong id="battle-status">Awaiting players</strong>
            <span id="battle-turn">3</span>
            <div id="battle-roster"></div>
            <svg id="battle-arena"></svg>
            <div id="battle-log"></div>
            <div id="turn-panel" hidden
                 data-act-url="/tarmar/battles/1/act/"
                 data-state-url="/tarmar/battles/1/state/"></div>
            <script id="battle-view" type="application/json">${JSON.stringify(sampleState([sampleCombatant()]))}</script>
            <script id="battle-seats" type="application/json">[]</script>
            <script id="battle-pending" type="application/json">null</script>
            <script id="battle-turn-panel-words" type="application/json">${JSON.stringify(PANEL_WORDS)}</script>
        `;
        battle.initBattlePage(holder);
        require('../api.js');
    }

    /** The state endpoint answering with the battle back at its start. */
    function answerRestarted() {
        global.fetch = jest.fn().mockResolvedValue({
            ok: true,
            json: async () => ({
                status: 'paused', turn: 0, view: sampleState([sampleCombatant()]),
                events: [], seats: [], pending: null,
            }),
        });
    }

    test('a page where nothing draws the arena again reloads', async () => {
        jest.useFakeTimers();
        try {
            document.body.innerHTML = '<main id="page"></main>';
            mountArenaOnTurnThree(document.getElementById('page'));
            answerRestarted();
            const heard = jest.fn();
            document.addEventListener(battle.REWOUND_EVENT, heard);

            await jest.advanceTimersByTimeAsync(2100);

            expect(heard).toHaveBeenCalledTimes(1);
            expect(heard.mock.calls[0][0].target.id).toBe('battle-arena');
            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
            document.removeEventListener(battle.REWOUND_EVENT, heard);
        } finally {
            jest.useRealTimers();
        }
    });

    test('a page reloading for the rewind polls no more while it waits (#210)', async () => {
        jest.useFakeTimers();
        try {
            document.body.innerHTML = '<main id="page"></main>';
            mountArenaOnTurnThree(document.getElementById('page'));
            answerRestarted();
            const tick = battle.POLL_INTERVAL_MS;

            await jest.advanceTimersByTimeAsync(tick + 100);
            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);

            // The fresh page is slow to arrive: a second reload would abort it.
            await jest.advanceTimersByTimeAsync(3 * tick + 100);
            expect(global.fetch).toHaveBeenCalledTimes(1);
            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
        } finally {
            jest.useRealTimers();
        }
    });

    test('a second rewound answer that lands after the reload asks for nothing (#210)', async () => {
        jest.useFakeTimers();
        try {
            document.body.innerHTML = '<main id="page"></main>';
            mountArenaOnTurnThree(document.getElementById('page'));
            const answers = [];
            global.fetch = jest.fn(() => new Promise((resolve) => { answers.push(resolve); }));
            const heard = jest.fn();
            document.addEventListener(battle.REWOUND_EVENT, heard);
            const restarted = {
                ok: true,
                json: async () => ({
                    status: 'paused', turn: 0, view: sampleState([sampleCombatant()]),
                    events: [], seats: [], pending: null,
                }),
            };

            // Two ticks' requests are out at once, as under a slow server.
            await jest.advanceTimersByTimeAsync(2 * battle.POLL_INTERVAL_MS + 100);
            expect(answers).toHaveLength(2);
            answers[0](restarted);
            await jest.advanceTimersByTimeAsync(0);
            answers[1](restarted);
            await jest.advanceTimersByTimeAsync(0);

            expect(heard).toHaveBeenCalledTimes(1);
            expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
            document.removeEventListener(battle.REWOUND_EVENT, heard);
        } finally {
            jest.useRealTimers();
        }
    });

    test('a page that draws it again in place cancels the reload', async () => {
        jest.useFakeTimers();
        try {
            document.body.innerHTML = '<section id="gm-panel-battle"></section>';
            const tab = document.getElementById('gm-panel-battle');
            mountArenaOnTurnThree(tab);
            answerRestarted();
            const drawAgain = jest.fn((event) => event.preventDefault());
            tab.addEventListener(battle.REWOUND_EVENT, drawAgain);

            await jest.advanceTimersByTimeAsync(2100);

            expect(drawAgain).toHaveBeenCalledTimes(1);
            expect(pageNavigation.reload).not.toHaveBeenCalled();
            expect(pageNavigation.go).not.toHaveBeenCalled();
        } finally {
            jest.useRealTimers();
        }
    });

    test('an answer that lands after the arena was drawn again reloads nothing', async () => {
        jest.useFakeTimers();
        try {
            document.body.innerHTML = '<section id="gm-panel-battle"></section>';
            const tab = document.getElementById('gm-panel-battle');
            mountArenaOnTurnThree(tab);
            let answer;
            global.fetch = jest.fn(() => new Promise((resolve) => { answer = resolve; }));
            const heard = jest.fn();
            document.addEventListener(battle.REWOUND_EVENT, heard);

            // The tick's request goes out; the tab is drawn again meanwhile.
            await jest.advanceTimersByTimeAsync(2100);
            tab.replaceChildren();
            answer({
                ok: true,
                json: async () => ({
                    status: 'paused', turn: 0, view: sampleState([sampleCombatant()]),
                    events: [], seats: [], pending: null,
                }),
            });
            await jest.advanceTimersByTimeAsync(6100);

            expect(heard).not.toHaveBeenCalled();
            expect(pageNavigation.reload).not.toHaveBeenCalled();
            expect(global.fetch).toHaveBeenCalledTimes(1);
            document.removeEventListener(battle.REWOUND_EVENT, heard);
        } finally {
            jest.useRealTimers();
        }
    });

    test('an arena drawn again in its place stops its poll', async () => {
        jest.useFakeTimers();
        try {
            document.body.innerHTML = '<section id="gm-panel-battle"></section>';
            const tab = document.getElementById('gm-panel-battle');
            mountArenaOnTurnThree(tab);
            global.fetch = jest.fn().mockResolvedValue({
                ok: true,
                json: async () => ({
                    status: 'awaiting', turn: 3, view: sampleState([sampleCombatant()]),
                    events: [], seats: [], pending: null,
                }),
            });
            await jest.advanceTimersByTimeAsync(2100);
            expect(global.fetch).toHaveBeenCalledTimes(1);

            // The tab's contents drawn again: this arena is off the page.
            tab.replaceChildren();
            await jest.advanceTimersByTimeAsync(6100);

            expect(global.fetch).toHaveBeenCalledTimes(1);
        } finally {
            jest.useRealTimers();
        }
    });
});
