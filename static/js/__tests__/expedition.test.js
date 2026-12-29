/**
 * Unit tests for expedition.js — the adventure dashboard's controls
 * (tarmar-studio #427).
 *
 * The page keeps nothing: a control posts, and the panels the server drew in
 * its answer are put in place. These tests assert the request each control
 * makes; that the answer's markup is what ends up on the page, with what was
 * open still open, the focus given back and the change said aloud; that a
 * refusal lands on the card whose control was refused and stays until it is
 * put away; that a terrain chosen is set, the last chosen last; and that the boxes that save themselves (the name,
 * the notes) are handed to autosave.js, whose saved name is written wherever
 * the page shows it.
 */

const { resolvedJsonResponse: jsonResponse, flush, NextTaskChannel } = require('./test-helpers');

window.MessageChannel = NextTaskChannel;

const REQUEST_FAILED = 'configured: the request did not get through';
const SAID_WITH_SAVES = 'configured: {said} + {saves}';
const OFF_WITHOUT_REASON = 'configured: off, and the page could not say why';
const ADD_URL = '/tarmar/gm/expeditions/4/party/add/';

const poolsUrl = (id) => `/tarmar/gm/expeditions/4/party/${id}/pools/`;
const removeUrl = (id) => `/tarmar/gm/expeditions/4/party/${id}/remove/`;
const markDeadUrl = (id) => `/tarmar/gm/expeditions/4/party/${id}/mark-dead/`;
const repaintUrl = (id) => `/tarmar/gm/expeditions/4/sheet/${id}/changed/`;
const DAYS_URL = '/tarmar/gm/expeditions/4/days/';
const UPDATE_URL = '/tarmar/gm/expeditions/4/update-field/';

/** The most days the count holds, at which "+1 day" is switched off. */
const MOST_DAYS = 9999;

/** The terrain the days panel shows, which each of its changes carries. */
const SHOWN_TERRAIN = 'forest';

/** The days panel as the server draws it for a count: a day more, and the
 * count set outright. There is no day fewer: Undo takes one back. */
function daysPanel(count) {
    return `${refusal()}
        <p id="expedition-days-count">${count}</p>
        ${count >= MOST_DAYS ? '<p>That is the most days there are</p>' : `<form action="${DAYS_URL}" data-expedition-action>
            <input type="hidden" name="step" value="1">
            <input type="hidden" name="seen_days" value="${count}">
            <input type="hidden" name="seen_terrain" value="${SHOWN_TERRAIN}">
            <button type="submit" data-focus-key="days-more">+1 day</button>
        </form>`}
        <form action="${DAYS_URL}" data-expedition-action id="days-set-form">
            <input type="hidden" name="seen_days" value="${count}">
            <input type="hidden" name="seen_terrain" value="${SHOWN_TERRAIN}">
            <input type="number" name="days" value="${count}" data-focus-key="days-count">
            <button type="submit" data-focus-key="days-set">Set</button>
        </form>`;
}

function refusal() {
    return `
        <div data-expedition-error hidden>
            <p role="alert" data-expedition-error-text></p>
            <button type="button" data-expedition-error-dismiss>x</button>
        </div>`;
}

function card(id, { fatigue = '44/44', dead = false } = {}) {
    return `
        <li data-character-id="${id}" data-expedition-card="member-${id}" data-expedition-repaint="${repaintUrl(id)}" data-expedition-error-scope>
            <a href="/tarmar/characters/${id}/" data-focus-key="member-${id}">Member ${id}</a>
            <span class="expedition-pool-figure">${fatigue}</span>
            ${refusal()}
            ${dead ? '' : `
            <details data-expedition-details="pools-${id}">
                <summary data-focus-key="pools-${id}">Set Fatigue / Body</summary>
                <form action="${poolsUrl(id)}" data-expedition-action>
                    <input type="number" name="fatigue" value="40" data-focus-key="fatigue-${id}">
                    <input type="number" name="body" value="" data-focus-key="body-${id}">
                    <button type="submit" data-focus-key="set-${id}">Set</button>
                </form>
            </details>
            <details data-expedition-details="dead-${id}">
                <summary data-focus-key="dead-${id}">Mark dead</summary>
                <form action="${markDeadUrl(id)}" data-expedition-action>
                    <input type="text" name="cause" value="a fall" data-focus-key="cause-${id}">
                    <button type="submit" data-focus-key="mark-dead-${id}">Mark dead</button>
                </form>
            </details>`}
            <form action="${removeUrl(id)}" data-expedition-action
                  data-expedition-confirm="Remove Member ${id} from The Grey Company?"
                  data-expedition-confirm-label="Remove from party">
                <button type="submit" data-focus-key="remove-${id}">Remove from party</button>
            </form>
        </li>`;
}

function search(found = '') {
    return `
        <div data-expedition-error-scope>
            ${refusal()}
            <div data-picker>
                <input type="search" data-picker-search>
                <div data-picker-body>${found}</div>
            </div>
        </div>`;
}

function foundRow(id) {
    return `
        <form action="${ADD_URL}" data-expedition-action>
            <input type="hidden" name="character_id" value="${id}">
            <button type="submit" data-focus-key="add-${id}">Add</button>
        </form>`;
}

const INITIATIVE_URL = '/tarmar/gm/expeditions/4/combat/set-initiative/';

/** The initiative total set by hand, folded, as the server draws it for a
 *  turn: each fighter's total on their option, the first's in the box. */
function initiativeFold(totals, turn = 1) {
    const [[, first]] = totals;
    return `
        <details data-expedition-details="initiative-set">
            <summary data-focus-key="initiative-set-summary">Set a total by hand</summary>
            <form action="${INITIATIVE_URL}" data-expedition-action data-expedition-typed-for="${turn}">
                <select name="fighter" data-focus-key="initiative-fighter" data-expedition-initiative-fighter>
                    ${totals.map(([ref, total]) => `<option value="${ref}" data-total="${total}">${ref}</option>`).join('')}
                </select>
                <input type="number" name="total" value="${first}" data-focus-key="initiative-total">
                <button type="submit" data-focus-key="set-initiative">Set total</button>
            </form>
        </details>`;
}

const ROLL_URL = '/tarmar/gm/expeditions/4/encounters/roll/';
const clearUrl = (id) => `/tarmar/gm/expeditions/4/encounters/${id}/clear/`;
const figureRemoveUrl = (id) => `/tarmar/gm/expeditions/4/figures/${id}/remove/`;
const figurePoolsUrl = (id) => `/tarmar/gm/expeditions/4/figures/${id}/pools/`;

/** A monster's card as the server draws it. */
function figureCard(id) {
    return `
        <li data-figure-id="${id}" data-expedition-card="figure-${id}" data-expedition-error-scope>
            <strong>Figure ${id}</strong>
            ${refusal()}
            <details data-expedition-details="figure-pools-${id}">
                <summary data-focus-key="figure-pools-${id}">Set Fatigue / Body</summary>
                <form action="${figurePoolsUrl(id)}" data-expedition-action>
                    <input type="number" name="fatigue" value="9" data-focus-key="figure-fatigue-${id}">
                    <button type="submit" data-focus-key="figure-set-${id}">Set</button>
                </form>
            </details>
            <form action="${figureRemoveUrl(id)}" data-expedition-action>
                <button type="submit" data-focus-key="figure-remove-${id}">Remove</button>
            </form>
        </li>`;
}

/** A standing encounter as the server draws it: open, its figures inside. */
function encounterGroup(id, figures) {
    return `
        <details open data-expedition-details="encounter-${id}" data-expedition-error-scope>
            <summary data-focus-key="encounter-${id}">Encounter ${id}</summary>
            ${refusal()}
            <ul>${figures.map(figureCard).join('')}</ul>
            <form action="${clearUrl(id)}" data-expedition-action>
                <button type="submit" data-focus-key="clear-${id}">Clear this encounter</button>
            </form>
        </details>`;
}

/** The monsters panel as the server draws it for its encounters. */
function monstersPanel(groups) {
    return `${refusal()}${groups.length ? groups.join('') : '<p id="expedition-no-monsters">No monsters standing.</p>'}`;
}

/** The encounters panel: the roll. */
function encountersPanel(terrain = 'forest') {
    return `${refusal()}
        <form action="${ROLL_URL}" data-expedition-action id="roll-form">
            <select name="terrain" data-focus-key="encounter-terrain">
                <option value="plains"${terrain === 'plains' ? ' selected' : ''}>Plains</option>
                <option value="forest"${terrain === 'forest' ? ' selected' : ''}>Forest</option>
            </select>
            <button type="submit" data-focus-key="encounter-roll">Roll encounter</button>
        </form>`;
}

function partyPanel(cards, { found = '', withSearch = true } = {}) {
    return `${refusal()}<ul>${cards.join('')}</ul>${withSearch ? search(found) : ''}`;
}

/** A fighter's card on the combat panel as the server draws it. */
function fighterCard(ref, name) {
    return `<li data-fighter="${ref}"><strong>${name}</strong></li>`;
}

/**
 * The combat panel as the server draws it: Kael and Mira on one side, two
 * wolves on the other, and an entry on the list of who is set against whom
 * for each pairing given.
 * @param {Array<[string, string]>} pairings - attacker and target references
 */
function combatPanel(pairings = []) {
    return `${refusal()}
        <div data-expedition-combat>
            <ul>${fighterCard('member-7', 'Kael')}${fighterCard('member-8', 'Mira')}</ul>
            <ul>${fighterCard('figure-21', 'Wolf')}${fighterCard('figure-22', 'Wolf (2)')}
                <li data-fighter="figure-23"><strong>Nobody's</strong></li></ul>
        </div>
        <ul>${pairings.map(([attacker, target], index) => `
            <li class="expedition-pairing" data-pairing-id="${index + 1}">${attacker} → ${target}</li>`).join('')}</ul>`;
}

function setUpDom(panel = partyPanel([card(7), card(8), card(9)]), { days = 1, ended = false, monsters = [], combat = null } = {}) {
    document.title = 'Into the Hills';
    document.body.innerHTML = `
        <header id="site-header"><a href="/">Tarmar Studio</a></header>
        <main>
            <nav id="trail" class="breadcrumb"><a href="/tarmar/">Tarmar</a><span aria-current="page">Into the Hills</span></nav>
            <div id="expedition-dashboard" data-request-failed="${REQUEST_FAILED}" data-off-without-reason="${OFF_WITHOUT_REASON}" data-said-with-saves="${SAID_WITH_SAVES}"${ended ? '' : ` data-update-url="${UPDATE_URL}"`}>
                <h1 data-expedition-name>Into the Hills</h1>
                <p role="status" data-expedition-status></p>
                <div id="grid">
                    <div data-expedition-panel="party" data-expedition-error-scope tabindex="-1">${panel}</div>
                    <div data-expedition-panel="encounters" data-expedition-error-scope tabindex="-1">${encountersPanel()}</div>
                    <div data-expedition-panel="monsters" data-expedition-error-scope tabindex="-1">${monstersPanel(monsters)}</div>
                    ${combat === null ? '' : `<div data-expedition-panel="combat" data-expedition-error-scope tabindex="-1">${combat}</div>`}
                    <div data-expedition-panel="log" data-expedition-error-scope><p id="expedition-log-none">Nothing recorded yet.</p></div>
                    <div data-expedition-panel="days" data-expedition-error-scope tabindex="-1">${daysPanel(days)}</div>
                    <div data-field="notes"><textarea id="expedition-notes" class="autosave" data-keeps-refused-text>as the page drew them</textarea></div>
                    <div data-field="name"><input type="text" id="expedition-name" class="autosave" data-keeps-refused-text value="Into the Hills"></div>
                </div>
            </div>
        </main>
        <footer id="site-footer"><a href="/source/">Source code</a></footer>`;
}

let expedition;
// init() listens on the document, and nothing removes a listener, so each is recorded as it is added and removed after the test:
// one test's page must not answer the next test's keys.
let documentListeners = [];

/** Load expedition.js afresh, each listener it adds to the document recorded
 *  so the test's end removes it. */
function requireExpedition() {
    jest.resetModules();
    const addListener = document.addEventListener.bind(document);
    const spy = jest.spyOn(document, 'addEventListener').mockImplementation((type, listener, options) => {
        documentListeners.push([type, listener, options]);
        addListener(type, listener, options);
    });
    expedition = require('../expedition.js');
    spy.mockRestore();
    return expedition;
}

function loadPage(panel, page) {
    setUpDom(panel, page);
    return requireExpedition();
}

afterEach(() => {
    documentListeners.forEach(([type, listener, options]) => {
        document.removeEventListener(type, listener, options);
    });
    documentListeners = [];
});

const form = (action) => document.querySelector(`form[action="${action}"]`);
const byKey = (key) => document.querySelector(`[data-focus-key="${key}"]`);
const memberCard = (id) => document.querySelector(`[data-character-id="${id}"]`);
const panelElement = () => document.querySelector('[data-expedition-panel="party"]');
const statusText = () => document.querySelector('[data-expedition-status]').textContent;

function submit(action) {
    form(action).dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    return flush();
}

/** The refusal showing in a scope's own element, or null when it shows none. */
function refusalIn(scope) {
    const own = Array.from(scope.querySelectorAll('[data-expedition-error]'))
        .find((element) => element.closest('[data-expedition-error-scope]') === scope);
    return own.hidden ? null : own.querySelector('[data-expedition-error-text]').textContent;
}

function recorded(panels, said = 'Member 7: set by the Game Master') {
    return jsonResponse({ success: true, said, panels });
}

beforeEach(() => {
    global.fetch.mockReset();
    global.confirm.mockClear();
    global.confirm.mockReturnValue(true);
    delete window.confirmDialog;
    delete window.picker;
    delete window.applyLocalTimes;
    delete window.initAutosave;
    Element.prototype.scrollIntoView = jest.fn();
});

describe('the initiative total set by hand', () => {
    const KAEL = 'member-7';
    const WOLF = 'figure-21';
    const fighter = () => byKey('initiative-fighter');
    const total = () => byKey('initiative-total');

    function choose(ref) {
        fighter().value = ref;
        fighter().dispatchEvent(new Event('change', { bubbles: true }));
    }

    function redraw(totals, turn) {
        expedition.paint({ panels: { combat: initiativeFold(totals, turn) } });
    }

    beforeEach(() => {
        loadPage(undefined, { combat: initiativeFold([[KAEL, 12], [WOLF, 7]]) });
    });

    test('the box holds the total of the fighter chosen, over what was typed for another', () => {
        expect(total().value).toBe('12');
        choose(WOLF);
        expect(total().value).toBe('7');
        total().value = '30';
        choose(KAEL);
        expect(total().value).toBe('12');
    });

    test('a redraw keeps the fighter chosen, with the total they have now', () => {
        choose(WOLF);
        redraw([[KAEL, 12], [WOLF, 9]]);
        expect(fighter().value).toBe(WOLF);
        expect(total().value).toBe('9');
    });

    test('a redraw keeps a total typed, for the fighter it was typed for, even one the first fighter has', () => {
        choose(WOLF);
        total().value = '12';
        redraw([[KAEL, 12], [WOLF, 7]]);
        expect(fighter().value).toBe(WOLF);
        expect(total().value).toBe('12');
    });

    test('a total typed for a fighter no longer listed is not left for another', () => {
        choose(WOLF);
        total().value = '30';
        redraw([[KAEL, 12]]);
        expect(fighter().value).toBe(KAEL);
        expect(total().value).toBe('12');
    });

    // The list is on the fighter it was drawn on, never touched: Kael.
    test('a total typed for the first fighter, fallen or gone since, is not left for the next', () => {
        total().value = '30';
        redraw([[WOLF, 7]]);
        expect(fighter().value).toBe(WOLF);
        expect(total().value).toBe('7');
    });

    test('a total typed for the first fighter stays theirs when another comes first', () => {
        total().value = '30';
        redraw([[WOLF, 15], [KAEL, 12]]);
        expect(fighter().value).toBe(KAEL);
        expect(total().value).toBe('30');
    });

    test('nothing typed, the list begins with whoever comes first now', () => {
        redraw([[WOLF, 15], [KAEL, 12]]);
        expect(fighter().value).toBe(WOLF);
        expect(total().value).toBe('15');
    });

    test('a total typed for one turn is not left for the next turn\'s roll', () => {
        choose(WOLF);
        total().value = '30';
        redraw([[KAEL, 12], [WOLF, 9]], 2);
        expect(fighter().value).toBe(KAEL);
        expect(total().value).toBe('12');
    });

    test('any other list or box changed leaves it alone', () => {
        total().value = '30';
        byKey('encounter-terrain').dispatchEvent(new Event('change', { bubbles: true }));
        total().dispatchEvent(new Event('change', { bubbles: true }));
        expect(total().value).toBe('30');
    });
});

describe('what is typed for one pair, roll or attack is never left in another\'s box', () => {
    /** The workbench's facts, and the box of a roll. */
    const bench = (pair, roll) => `
        <form action="/choose/" data-expedition-action data-expedition-typed-for="${pair}">
            <select name="arc" data-focus-key="workbench-arc"><option>front</option><option>rear</option></select>
            <input type="number" name="range" value="1" data-focus-key="workbench-range">
            <input type="number" name="modifier" value="0" data-focus-key="workbench-modifier">
        </form>
        <form action="/roll/" data-expedition-action data-expedition-typed-for="${pair},${roll}">
            <input type="number" name="total" data-focus-key="expedition-roll-total">
        </form>`;
    const draw = (combat) => expedition.paint({ panels: { combat } });
    const values = (...keys) => keys.map((key) => byKey(key).value);
    const FACTS = ['workbench-arc', 'workbench-range', 'workbench-modifier'];
    const type = (typed) => Object.entries(typed).forEach(([key, value]) => { byKey(key).value = value; });

    test('the arc, the range and the modifier stay with their pair', () => {
        const typed = { 'workbench-arc': 'rear', 'workbench-range': '12', 'workbench-modifier': '99' };
        loadPage(undefined, { combat: bench('1,member-7,figure-21', '1d20') });
        type(typed);
        byKey('workbench-modifier').focus();
        draw(bench('1,member-7,figure-21', '1d20'));
        expect(values(...FACTS)).toEqual(['rear', '12', '99']);
        draw(bench('1,figure-21,member-7', '1d20'));
        expect(values(...FACTS)).toEqual(['front', '1', '0']);
        // The focus passes on where what was typed does not.
        expect(document.activeElement).toBe(byKey('workbench-modifier'));
    });

    test('a die typed stays with its roll, and the focus passes to the next', () => {
        loadPage(undefined, { combat: bench('1,member-7,figure-21', ',1d20') });
        type({ 'expedition-roll-total': '14' });
        byKey('expedition-roll-total').focus();
        draw(bench('1,member-7,figure-21', ',1d20'));
        expect(values('expedition-roll-total')).toEqual(['14']);
        draw(bench('1,member-7,figure-21', '9,2d6'));
        expect(values('expedition-roll-total')).toEqual(['']);
        expect(document.activeElement).toBe(byKey('expedition-roll-total'));
        type({ 'expedition-roll-total': '5' });
        draw(bench('1,figure-21,member-7', '9,2d6'));
        expect(values('expedition-roll-total')).toEqual(['']);
    });

    test('what is typed over one attack is not left for the one that moved into its place', () => {
        const refine = (attacks) => attacks.map((attack, place) => `
            <fieldset data-expedition-typed-for="${attack}">
                <input type="text" value="${attack.split(',')[1]}" data-focus-key="refine-attack-${place + 1}-damage-21">
            </fieldset>`).join('');
        loadPage(undefined, { combat: `<form>${refine(['Claw,1d6,Piercing', 'Claw,2d6,Piercing'])}</form>` });
        type({ 'refine-attack-1-damage-21': '9d6' });
        draw(`<form>${refine(['Claw,1d6,Piercing', 'Claw,2d6,Piercing', 'Tail,1d4,Piercing'])}</form>`);
        expect(values('refine-attack-1-damage-21')).toEqual(['9d6']);
        draw(`<form>${refine(['Claw,2d6,Piercing', 'Tail,1d4,Piercing'])}</form>`);
        expect(values('refine-attack-1-damage-21')).toEqual(['2d6']);
    });
});

describe('a refusal in a fold that was shut', () => {
    test('opens every fold it is in, and no other', async () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21])] });
        const encounter = document.querySelector('[data-expedition-details="encounter-3"]');
        const pools = document.querySelector('[data-expedition-details="figure-pools-21"]');
        global.fetch.mockReturnValue(jsonResponse({ success: false, error: 'No.' }, { ok: false, status: 400 }));
        const pressed = submit(figurePoolsUrl(21));
        encounter.open = false;
        await pressed;
        await flush();
        expect(encounter.open).toBe(true);
        expect(pools.open).toBe(false);
    });
});

describe('an action form', () => {
    test('posts its fields as JSON to its own action, the token in the header', async () => {
        loadPage();
        global.fetch.mockReturnValue(recorded({}));

        await submit(poolsUrl(7));

        expect(global.fetch).toHaveBeenCalledTimes(1);
        const [url, options] = global.fetch.mock.calls[0];
        expect(url).toContain(poolsUrl(7));
        expect(options.method).toBe('POST');
        expect(options.headers['X-CSRFToken']).toBe(csrfToken());
        expect(JSON.parse(options.body)).toEqual({ fatigue: '40', body: '' });
    });

    test('puts each panel the server drew in place, and nothing it worked out itself', async () => {
        loadPage();
        const log = '<ol id="expedition-log"><li value="2">Member 7: set by the Game Master</li></ol>';
        global.fetch.mockReturnValue(recorded({
            party: partyPanel([card(7, { fatigue: '40/44' }), card(8), card(9)]),
            log,
        }));

        await submit(poolsUrl(7));

        expect(memberCard(7).querySelector('.expedition-pool-figure').textContent).toBe('40/44');
        expect(document.querySelector('[data-expedition-panel="log"]').innerHTML).toBe(log);
        expect(refusalIn(memberCard(7))).toBeNull();
    });

    test('a list that scrolls itself stays where it was when it is drawn again, and at its top when it was there', async () => {
        loadPage();
        const log = (line) => `<ol id="expedition-log"><li>${line}</li></ol>`;
        const addable = '<ul id="expedition-addable-list"><li>Tarn</li></ul>';
        const panels = (line) => ({ party: partyPanel([card(7)]) + addable, log: log(line) });
        const list = (id) => document.getElementById(id);
        global.fetch.mockReturnValue(recorded(panels('one')));
        await submit(poolsUrl(7));
        expect(list('expedition-log').scrollTop).toBe(0);
        const drawnFirst = list('expedition-log');
        list('expedition-log').scrollTop = 240;
        list('expedition-addable-list').scrollTop = 60;

        global.fetch.mockReturnValue(recorded(panels('two')));
        await submit(poolsUrl(7));

        expect(list('expedition-log')).not.toBe(drawnFirst);
        expect(list('expedition-log').textContent).toBe('two');
        expect(list('expedition-log').scrollTop).toBe(240);
        expect(list('expedition-addable-list').scrollTop).toBe(60);
    });

    test('says what the change did in the live status, in the log line the server wrote', async () => {
        loadPage();
        expect(statusText()).toBe('');
        global.fetch.mockReturnValue(recorded({}, 'Member 7: set by the Game Master to Fatigue 40/44'));

        await submit(poolsUrl(7));
        await flush();

        expect(statusText()).toBe('Member 7: set by the Game Master to Fatigue 40/44');
    });

    test('an answer that changed nothing is said beside the form too, and stays', async () => {
        const set = `${refusal()}
            <form id="set-form" action="${INITIATIVE_URL}" data-expedition-action>
                <input type="number" name="fatigue" value="4" data-focus-key="set-fatigue">
                <button type="submit" data-focus-key="set">Set</button>
                <p data-expedition-unchanged hidden></p>
            </form>`;
        loadPage(undefined, { combat: set });
        const note = () => document.querySelector('[data-expedition-unchanged]');
        global.fetch.mockReturnValue(jsonResponse({
            success: true, said: 'It takes 4 already', unchanged: true, panels: { combat: set },
        }));

        await submit(INITIATIVE_URL);
        await flush();

        expect(note().hidden).toBe(false);
        expect(note().textContent).toBe('It takes 4 already');
        expect(statusText()).toBe('It takes 4 already');

        // A change is said by the log and the figures it moved: the place
        // beside the form is drawn empty again.
        global.fetch.mockReturnValue(recorded({ combat: set }, 'It takes 5'));
        await submit(INITIATIVE_URL);
        await flush();
        expect(note().hidden).toBe(true);
        expect(statusText()).toBe('It takes 5');
    });

    test('says the same words again when the next change writes the same line', async () => {
        loadPage();
        const said = [];
        const status = document.querySelector('[data-expedition-status]');
        new MutationObserver(() => said.push(status.textContent))
            .observe(status, { childList: true, characterData: true, subtree: true });
        global.fetch.mockReturnValue(recorded({}, 'Member 7: set by the Game Master to Fatigue 40/44'));

        await submit(poolsUrl(7));
        await flush();
        await submit(poolsUrl(7));
        await flush();
        await flush();

        // Emptied and written each time: a live region is silent about text
        // that is set to what it already says.
        expect(said).toEqual([
            'Member 7: set by the Game Master to Fatigue 40/44',
            '',
            'Member 7: set by the Game Master to Fatigue 40/44',
        ]);
    });

    test('wires what a drawn panel holds: its pickers and its times', async () => {
        loadPage();
        window.picker = { initPickers: jest.fn() };
        window.applyLocalTimes = jest.fn();
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(7)]) }));

        await submit(poolsUrl(7));

        expect(window.picker.initPickers).toHaveBeenCalledWith(panelElement());
        expect(window.applyLocalTimes).toHaveBeenCalledWith(panelElement());
    });

    test('a panel the answer names that the page lacks is left out without a fault', async () => {
        loadPage();
        global.fetch.mockReturnValue(recorded({ combat: '<p>later</p>' }));

        await submit(poolsUrl(7));

        expect(document.body.innerHTML).not.toContain('later');
        expect(refusalIn(memberCard(7))).toBeNull();
    });

    test('a success status without the success flag is not taken as recorded', async () => {
        loadPage();
        global.fetch.mockReturnValue(jsonResponse({ panels: { party: '<p>wrong</p>' } }));

        await submit(poolsUrl(7));

        expect(document.body.innerHTML).not.toContain('wrong');
        expect(refusalIn(memberCard(7))).toBe(REQUEST_FAILED);
    });

    test('is not posted twice while its first post is unanswered', async () => {
        loadPage();
        let answer;
        global.fetch.mockReturnValue(new Promise((resolve) => { answer = resolve; }));

        const first = expedition.submitAction(form(poolsUrl(7)));
        await flush();
        const second = await expedition.submitAction(form(poolsUrl(7)));

        expect(second).toBe(false);
        expect(global.fetch).toHaveBeenCalledTimes(1);
        answer(await recorded({}));
        expect(await first).toBe(true);
        // Answered, it can be posted again.
        global.fetch.mockReturnValue(recorded({}));
        expect(await expedition.submitAction(form(poolsUrl(7)))).toBe(true);
    });
});

describe('after a change, the keyboard is where the reader left it', () => {
    test('Set: the disclosure is still open and the Set button still has the focus', async () => {
        loadPage();
        memberCard(8).querySelector('details').open = true;
        byKey('set-8').focus();
        global.fetch.mockReturnValue(recorded({
            party: partyPanel([card(7), card(8, { fatigue: '40/44' }), card(9)]),
        }));

        await submit(poolsUrl(8));

        expect(memberCard(8).querySelector('[data-expedition-details="pools-8"]').open).toBe(true);
        expect(memberCard(8).querySelector('[data-expedition-details="dead-8"]').open).toBe(false);
        expect(memberCard(7).querySelector('details').open).toBe(false);
        expect(document.activeElement).toBe(byKey('set-8'));
    });

    test('Mark dead: the control is gone, so the focus is on that member\'s card', async () => {
        loadPage();
        byKey('mark-dead-8').focus();
        global.fetch.mockReturnValue(recorded({
            party: partyPanel([card(7), card(8, { dead: true }), card(9)]),
        }));

        await submit(markDeadUrl(8));

        expect(byKey('mark-dead-8')).toBeNull();
        expect(document.activeElement).toBe(byKey('member-8'));
    });

    test('Remove: asked first, then the focus is on the card that was next', async () => {
        loadPage();
        window.confirmDialog = jest.fn(() => {
            // The question takes the focus, as the page's confirm panel does.
            document.body.focus();
            document.activeElement.blur();
            return Promise.resolve(true);
        });
        byKey('remove-8').focus();
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(7), card(9)]) }));

        await submit(removeUrl(8));

        expect(memberCard(8)).toBeNull();
        expect(document.activeElement).toBe(byKey('member-9'));
    });

    test('Remove of the last card in the list: the focus is on the one before it', async () => {
        loadPage();
        window.confirmDialog = jest.fn(() => Promise.resolve(true));
        byKey('remove-9').focus();
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(7), card(8)]) }));

        await submit(removeUrl(9));

        expect(document.activeElement).toBe(byKey('member-8'));
    });

    test('Remove of the only member: the search box, or with none the panel itself', async () => {
        loadPage(partyPanel([card(7)]));
        window.confirmDialog = jest.fn(() => Promise.resolve(true));
        global.fetch.mockReturnValue(recorded({ party: partyPanel([]) }));
        await submit(removeUrl(7));
        expect(document.activeElement).toBe(document.querySelector('[data-picker-search]'));

        loadPage(partyPanel([card(7)], { withSearch: false }));
        window.confirmDialog = jest.fn(() => Promise.resolve(true));
        global.fetch.mockReturnValue(recorded({ party: partyPanel([], { withSearch: false }) }));
        await submit(removeUrl(7));
        expect(document.activeElement).toBe(panelElement());
    });

    test('Add: the result is gone, and the search box has the focus for the next name', async () => {
        loadPage(partyPanel([card(7)], { found: foundRow(9) }));
        byKey('add-9').focus();
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(7), card(9)]) }));

        await submit(ADD_URL);

        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({ character_id: '9' });
        expect(document.activeElement).toBe(document.querySelector('[data-picker-search]'));
    });

    test('a control that is gone once pressed: the first control of its panel has the focus', async () => {
        loadPage(undefined, { days: MOST_DAYS - 1 });
        const days = () => document.querySelector('[data-expedition-panel="days"]');
        global.fetch.mockReturnValue(recorded(
            { days: daysPanel(MOST_DAYS) }, `Days in the wilderness: ${MOST_DAYS} (was ${MOST_DAYS - 1})`,
        ));
        byKey('days-more').focus();

        byKey('days-more').closest('form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();

        expect(JSON.parse(global.fetch.mock.calls[0][1].body))
            .toEqual({ step: '1', seen_days: String(MOST_DAYS - 1), seen_terrain: SHOWN_TERRAIN });
        expect(global.fetch.mock.calls[0][0]).toContain(DAYS_URL);
        expect(days().querySelector('#expedition-days-count').textContent).toBe(String(MOST_DAYS));
        expect(byKey('days-more')).toBeNull();
        // Not lost to the body: on the next control that can be pressed.
        expect(document.activeElement).toBe(byKey('days-count'));
    });

    test('a day more: the button pressed still has the focus, and the count is the server\'s', async () => {
        loadPage(undefined, { days: 1 });
        global.fetch.mockReturnValue(recorded({ days: daysPanel(2) }, 'Days in the wilderness: 2 (was 1)'));
        byKey('days-more').focus();

        byKey('days-more').closest('form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();
        await flush();

        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({ step: '1', seen_days: '1', seen_terrain: SHOWN_TERRAIN });
        expect(document.getElementById('expedition-days-count').textContent).toBe('2');
        expect(document.activeElement).toBe(byKey('days-more'));
        expect(statusText()).toBe('Days in the wilderness: 2 (was 1)');
    });

    test('the count set outright is sent as typed, and a refusal is written in the days panel', async () => {
        loadPage(undefined, { days: 1 });
        global.fetch.mockReturnValue(jsonResponse({ error: 'The day count is already 1' }, { ok: false, status: 400 }));

        document.getElementById('days-set-form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();

        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({ seen_days: '1', seen_terrain: SHOWN_TERRAIN, days: '1' });
        expect(refusalIn(document.querySelector('[data-expedition-panel="days"]')))
            .toBe('The day count is already 1');
        expect(refusalIn(panelElement())).toBeNull();
    });

    test('a refusal that carries the record draws its panels, and is said on the panel drawn anew', async () => {
        loadPage(undefined, { days: 1 });
        global.fetch.mockReturnValue(jsonResponse(
            { success: false, error: 'changed since: it is 2 now', panels: { days: daysPanel(2) } },
            { ok: false, status: 409 },
        ));
        byKey('days-more').focus();

        byKey('days-more').closest('form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();
        await flush();

        const days = document.querySelector('[data-expedition-panel="days"]');
        expect(document.getElementById('expedition-days-count').textContent).toBe('2');
        expect(days.querySelector('input[name="seen_days"]').value).toBe('2');
        expect(refusalIn(days)).toBe('changed since: it is 2 now');
        expect(document.activeElement).toBe(byKey('days-more'));
        expect(refusalIn(panelElement())).toBeNull();
    });

    /** The log panel as the server draws it: its own refusal, then Undo,
     *  which is a scope of its own and names the line it would take back. */
    function logPanel(sequence) {
        return `${refusal()}
            <form action="/tarmar/gm/expeditions/4/undo/" class="expedition-undo" data-expedition-action data-expedition-error-scope>
                ${refusal()}
                <input type="hidden" name="sequence" value="${sequence}">
                <button type="submit" data-focus-key="undo">Undo</button>
            </form>
            <ol><li>line ${sequence}</li></ol>`;
    }

    test('an Undo from a page gone stale draws the log again and is said on the log panel, not on another', async () => {
        loadPage();
        expedition.paint({ panels: { log: logPanel(4) } });
        global.fetch.mockReturnValue(jsonResponse(
            { success: false, error: 'the log has moved on', panels: { log: logPanel(5), party: partyPanel([card(7)]) } },
            { ok: false, status: 409 },
        ));
        byKey('undo').focus();

        byKey('undo').closest('form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();
        await flush();

        const log = document.querySelector('[data-expedition-panel="log"]');
        // Sent as the page named it, and drawn again naming the line Undo
        // would take now.
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({ sequence: '4' });
        expect(log.querySelector('input[name="sequence"]').value).toBe('5');
        expect(refusalIn(log)).toBe('the log has moved on');
        expect(refusalIn(log.querySelector('form'))).toBeNull();
        expect(refusalIn(panelElement())).toBeNull();
        expect(document.activeElement).toBe(byKey('undo'));
    });

    test('a press in the combat panel from a page gone stale draws its panels again and is said on the combat panel', async () => {
        const row = (shown) => `${refusal()}
            <form action="/tarmar/gm/expeditions/4/combat/roll-initiative/" data-expedition-action>
                <input type="hidden" name="key" value="initiative,1,figure-21">
                <input type="hidden" name="shown" value="${shown}">
                <button type="submit" data-focus-key="figure-21-accept">Accept</button>
            </form>`;
        loadPage(undefined, { combat: row('1-4') });
        global.fetch.mockReturnValue(jsonResponse(
            { success: false, error: 'the roll has changed since', panels: { combat: row('2-6') } },
            { ok: false, status: 409 },
        ));

        byKey('figure-21-accept').closest('form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();
        await flush();

        const combat = document.querySelector('[data-expedition-panel="combat"]');
        expect(JSON.parse(global.fetch.mock.calls[0][1].body))
            .toEqual({ key: 'initiative,1,figure-21', shown: '1-4' });
        // Drawn again, Accept says the roll the page has now seen.
        expect(combat.querySelector('input[name="shown"]').value).toBe('2-6');
        expect(refusalIn(combat)).toBe('the roll has changed since');
    });

    test('each line that leads to the survival saves is drawn at its own place, whichever panels come with it', () => {
        const place = (name) => `<div data-expedition-saves-waiting="${name}"></div>`;
        loadPage(undefined, { combat: place('turn') });
        document.querySelector('[data-expedition-panel="days"]').innerHTML = place('days');
        const said = () => [...document.querySelectorAll('[data-expedition-saves-waiting]')]
            .map((line) => line.textContent).sort();

        expedition.paint({ panels: { log: '<p>wounded</p>' }, saves_waiting: { turn: 'Kael', days: 'the day: Kael', 'member-9': 'nowhere' } });
        expect(said()).toEqual(['Kael', 'the day: Kael']);

        // A panel drawn with it has its line in it by then.
        expedition.paint({ panels: { combat: `<p>drawn</p>${place('turn')}` }, saves_waiting: { turn: 'Mira', days: '' } });
        expect(said()).toEqual(['', 'Mira']);
    });

    test('every post says which survival saves the page shows, and who is new is said after the change', async () => {
        loadPage();
        const sent = () => JSON.parse(global.fetch.mock.calls.at(-1)[1].body);
        const post = async (answer) => {
            global.fetch = jest.fn(() => jsonResponse(answer, { ok: answer.success, status: answer.success ? 200 : 409 }));
            await submit(poolsUrl(7));
            await flush();
        };
        await post({ success: true, said: 'Kael wounded', saves_due: 'Now waiting: Kael', panels: { days: '<div data-saves-shown="k1 k2"></div>' } });
        expect(sent()).not.toHaveProperty('saves_shown');
        expect(statusText()).toBe('configured: Kael wounded + Now waiting: Kael');
        // Nobody new: the change's own line alone.
        await post({ success: true, said: 'Kael wounded', saves_due: '', panels: {} });
        expect(sent().saves_shown).toBe('k1 k2');
        expect(statusText()).toBe('Kael wounded');
        // A refusal is written where the press was; who is new is said.
        await post({ success: false, error: 'moved on', saves_due: 'Now waiting: Mira', panels: {} });
        expect(statusText()).toBe('Now waiting: Mira');
    });

    test('an answer read before one already drawn draws over none of what that one drew', () => {
        loadPage();
        const party = (fatigue) => partyPanel([card(7, { fatigue }), card(8)]);
        const text = (name) => document.querySelector(`[data-expedition-panel="${name}"]`).textContent;
        expedition.paint({ read_at: 20, panels: { party: party('20/44'), log: 'two lines' } });
        expedition.paint({ read_at: 10, panels: { party: party('10/44'), log: 'one line', encounters: 'a wolf' }, said: 'the first' });
        expect([text('log'), text('encounters')]).toEqual(['two lines', 'a wolf']);
        expect(memberCard(7).textContent).toContain('20/44');
        // A card of a panel drawn since is as old as the rest of it.
        const name = memberCard(7).dataset.expeditionCard;
        expedition.paint({ read_at: 15, cards: { [name]: card(7, { fatigue: '15/44' }) } });
        expect(memberCard(7).textContent).toContain('20/44');
        expedition.paint({ read_at: 30, cards: { [name]: card(7, { fatigue: '30/44' }) } });
        expedition.paint({ read_at: 25, cards: { [name]: card(7, { fatigue: '25/44' }) } });
        expect(memberCard(7).textContent).toContain('30/44');
        expedition.paint({ read_at: 40, panels: { log: 'three lines' } });
        expect(text('log')).toBe('three lines');
    });

    test('a refusal put away where nothing else can hold the keyboard leaves it on its named part', () => {
        loadPage();
        const part = document.querySelector('[data-expedition-panel="days"]');
        part.innerHTML = `<div data-expedition-error-scope tabindex="-1" id="named">
            <div data-expedition-error><p data-expedition-error-text>moved on</p><button data-expedition-error-dismiss>x</button></div></div>`;
        part.querySelector('button').focus();
        part.querySelector('button').click();
        expect(document.activeElement).toBe(document.getElementById('named'));
    });

    test('a focus in a box no change draws again stays there, whatever is drawn', () => {
        loadPage();
        const notes = document.getElementById('expedition-notes');
        notes.focus();

        expedition.paint({ panels: {
            party: partyPanel([card(7)]),
            log: '<p>one line</p>',
            days: daysPanel(3),
        } });

        expect(document.activeElement).toBe(notes);
    });

    test('a focus in a panel that was not drawn again is left where it was', () => {
        loadPage();
        byKey('pools-8').focus();
        const held = document.activeElement;

        // A rename's answer draws the log alone.
        expedition.paint({ panels: { log: '<p>Renamed</p>' } });

        expect(document.activeElement).toBe(held);
        expect(held.isConnected).toBe(true);
    });

    test('a focus with no name of its own, in a panel that was not drawn again, is not moved', () => {
        loadPage();
        expedition.showError(form(poolsUrl(8)), 'A refusal to put away');
        const dismiss = memberCard(8).querySelector('[data-expedition-error-dismiss]');
        expect(dismiss.dataset.focusKey).toBeUndefined();
        dismiss.focus();
        expect(document.activeElement).toBe(dismiss);

        // The log alone is drawn: the card, and the button on it, are still
        // in the page, so the focus is left on the button and not sent to
        // the first control of its card.
        expedition.paint({ panels: { log: '<p>one line</p>' } });

        expect(dismiss.isConnected).toBe(true);
        expect(document.activeElement).toBe(dismiss);
        expect(document.activeElement).not.toBe(byKey('member-8'));
    });

    test('a focus that was nowhere in a panel is left where it was', () => {
        loadPage();
        const elsewhere = document.querySelector('#site-header a');
        elsewhere.focus();

        expedition.paint({ panels: { party: partyPanel([card(7)]) } });

        expect(document.activeElement).toBe(elsewhere);
    });
});

describe('a refusal', () => {
    const refused = (error) => jsonResponse({ error }, { ok: false, status: 400, statusText: 'Bad Request' });

    test('is written on the card whose control was refused, and nowhere else', async () => {
        loadPage();
        global.fetch.mockReturnValue(refused('Fatigue cannot be above its maximum of 44; 60 was given'));

        const kept = await expedition.submitAction(form(poolsUrl(9)));

        expect(kept).toBe(false);
        expect(refusalIn(memberCard(9))).toBe('Fatigue cannot be above its maximum of 44; 60 was given');
        expect(refusalIn(memberCard(7))).toBeNull();
        expect(refusalIn(panelElement())).toBeNull();
        expect(memberCard(9).querySelector('.expedition-pool-figure').textContent).toBe('44/44');
    });

    test('is brought into view where it was written', async () => {
        loadPage();
        global.fetch.mockReturnValue(refused('no'));

        await submit(poolsUrl(9));

        const shown = memberCard(9).querySelector('[data-expedition-error]');
        expect(Element.prototype.scrollIntoView.mock.instances).toContain(shown);
        expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
    });

    test('of an Add is written by the search, not at the top of the panel', async () => {
        loadPage(partyPanel([card(7)], { found: foundRow(9) }));
        global.fetch.mockReturnValue(refused('Member 9 is already in the party'));

        await submit(ADD_URL);

        const addPart = document.querySelector('[data-picker]').closest('[data-expedition-error-scope]');
        expect(refusalIn(addPart)).toBe('Member 9 is already in the party');
        expect(refusalIn(panelElement())).toBeNull();
    });

    test('stays until its own button puts it away, and the focus stays on the card', async () => {
        loadPage();
        global.fetch.mockReturnValue(refused('no'));
        await submit(poolsUrl(9));
        await flush();
        expect(refusalIn(memberCard(9))).toBe('no');

        memberCard(9).querySelector('[data-expedition-error-dismiss]').click();

        expect(refusalIn(memberCard(9))).toBeNull();
        expect(document.activeElement).toBe(byKey('member-9'));
    });

    test('is gone once the panel is drawn again', async () => {
        loadPage();
        global.fetch.mockReturnValueOnce(refused('no'));
        await submit(poolsUrl(9));
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(7), card(8), card(9)]) }));

        await submit(poolsUrl(9));

        expect(refusalIn(memberCard(9))).toBeNull();
    });

    test('an answer with no words, and a request that never arrived, say the configured sentence', async () => {
        loadPage();
        global.fetch.mockReturnValue(jsonResponse({}, { ok: false, status: 500, statusText: 'Server Error' }));
        await submit(poolsUrl(7));
        expect(refusalIn(memberCard(7))).toBe(REQUEST_FAILED);

        loadPage();
        global.fetch.mockRejectedValue(new TypeError('Failed to fetch'));
        await submit(poolsUrl(7));
        expect(refusalIn(memberCard(7))).toBe(REQUEST_FAILED);
    });

    test('of a control in no scope of its own is written at the top of the panel', () => {
        loadPage();
        const loose = document.createElement('button');
        panelElement().appendChild(loose);

        expedition.showError(loose, 'somewhere');

        expect(refusalIn(panelElement())).toBe('somewhere');
    });
});

describe('a form that asks first', () => {
    test('asks its question beside itself and posts only on a yes', async () => {
        loadPage();
        window.confirmDialog = jest.fn(() => Promise.resolve(true));
        global.fetch.mockReturnValue(recorded({}));

        await submit(removeUrl(7));

        expect(window.confirmDialog).toHaveBeenCalledWith(
            'Remove Member 7 from The Grey Company?',
            { confirmLabel: 'Remove from party', anchor: form(removeUrl(7)) }
        );
        expect(global.fetch).toHaveBeenCalledTimes(1);
        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({});
    });

    test('a no posts nothing, and leaves the keyboard on the button that asked', async () => {
        loadPage();
        window.confirmDialog = jest.fn(() => {
            document.activeElement.blur();
            return Promise.resolve(false);
        });

        await submit(removeUrl(7));

        expect(global.fetch).not.toHaveBeenCalled();
        expect(document.activeElement).toBe(form(removeUrl(7)).querySelector('button[type="submit"]'));
    });

    test('a no given by going on to something else leaves the keyboard there', async () => {
        loadPage();
        document.body.insertAdjacentHTML('beforeend', '<button type="button" id="elsewhere">Elsewhere</button>');
        const elsewhere = document.getElementById('elsewhere');
        window.confirmDialog = jest.fn(() => {
            elsewhere.focus();
            return Promise.resolve(false);
        });

        await submit(removeUrl(7));

        expect(document.activeElement).toBe(elsewhere);
    });
});

describe('a form that is not the dashboard\'s', () => {
    test('is left to post itself', () => {
        loadPage();
        const plain = document.createElement('form');
        plain.action = '/tarmar/gm/expeditions/4/end/';
        document.getElementById('expedition-dashboard').appendChild(plain);
        const event = new Event('submit', { bubbles: true, cancelable: true });

        plain.dispatchEvent(event);

        expect(event.defaultPrevented).toBe(false);
        expect(global.fetch).not.toHaveBeenCalled();
    });
});

describe('an answer draws only what the change touched', () => {
    const fatigueBox = (id) => byKey(`fatigue-${id}`);

    test('a card in the answer takes the place of that card alone', async () => {
        loadPage();
        const eight = memberCard(8);
        const search = document.querySelector('[data-picker-search]');
        search.value = 'kae';
        global.fetch.mockReturnValue(jsonResponse({
            success: true,
            said: 'Member 7: set by the Game Master',
            cards: { 'member-7': card(7, { fatigue: '12/44' }) },
            panels: { log: '<ol><li>Member 7: set</li></ol>' },
        }));

        await submit(poolsUrl(7));

        expect(memberCard(7).querySelector('.expedition-pool-figure').textContent).toBe('12/44');
        // The very same elements as before: nothing else of the panel was drawn.
        expect(memberCard(8)).toBe(eight);
        expect(document.querySelector('[data-picker-search]')).toBe(search);
        expect(search.value).toBe('kae');
        expect(document.querySelector('[data-expedition-panel="log"] li').textContent).toBe('Member 7: set');
        expect(document.querySelectorAll('[data-expedition-card]')).toHaveLength(3);
    });

    test('Set on one card leaves a figure typed on another card as it was typed', async () => {
        loadPage();
        memberCard(8).querySelector('details').open = true;
        fatigueBox(8).value = '7';
        global.fetch.mockReturnValue(jsonResponse({
            success: true,
            said: 'Member 7: set',
            cards: { 'member-7': card(7, { fatigue: '12/44' }) },
            panels: { log: '<p>x</p>' },
        }));

        await submit(poolsUrl(7));

        expect(fatigueBox(8).value).toBe('7');
        expect(memberCard(8).querySelector('details').open).toBe(true);
    });

    test('the card drawn again keeps its open disclosure and the focus on the button pressed', async () => {
        loadPage();
        memberCard(7).querySelector('details').open = true;
        byKey('set-7').focus();
        global.fetch.mockReturnValue(jsonResponse({
            success: true,
            said: 'Member 7: set',
            cards: { 'member-7': card(7, { fatigue: '12/44' }) },
            panels: {},
        }));

        await submit(poolsUrl(7));

        expect(memberCard(7).querySelector('details').open).toBe(true);
        expect(document.activeElement).toBe(byKey('set-7'));
    });

    test('a card the page no longer has is left out without a fault', () => {
        loadPage();
        const before = panelElement().innerHTML;

        expedition.paint({ cards: { 'member-99': card(99) }, said: 'x' });

        expect(panelElement().innerHTML).toBe(before);
    });

    test('a panel drawn whole still leaves what was typed and not sent on its other cards', async () => {
        // A member removed: the whole party panel is drawn again, and the
        // figure being typed on another member's card is put back.
        loadPage();
        fatigueBox(8).value = '7';
        byKey('cause-9').value = 'a fall from the ford';
        global.confirm.mockReturnValue(true);
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(8), card(9)]) }));

        await submit(removeUrl(7));

        expect(memberCard(7)).toBeNull();
        expect(fatigueBox(8).value).toBe('7');
        expect(byKey('cause-9').value).toBe('a fall from the ford');
        // A box nobody touched shows what the server drew.
        expect(fatigueBox(9).value).toBe('40');
    });

    test('the form that was sent shows the server\'s figures, not what was typed into it', async () => {
        loadPage();
        fatigueBox(7).value = '7';
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(7), card(8), card(9)]) }));

        await submit(poolsUrl(7));

        // The card helper draws the box at 40: the server's figure.
        expect(fatigueBox(7).value).toBe('40');
    });

    test('a workbench choice refused is not put back: nothing would send it', async () => {
        const choices = `
            <form action="/choose/" data-expedition-action data-workbench-form data-expedition-typed-for="1,,">
                <select name="actor" data-focus-key="workbench-actor"><option value="">Choose</option><option value="member-7">M</option></select>
                <button type="submit">Choose</button>
            </form>`;
        loadPage(undefined, { combat: choices });
        byKey('workbench-actor').value = 'member-7';
        global.fetch.mockReturnValue(jsonResponse(
            { error: 'moved on', panels: { combat: choices } }, { ok: false, status: 409 },
        ));
        byKey('workbench-actor').form.requestSubmit();
        await flush();
        expect(byKey('workbench-actor').value).toBe('');
    });

    test('an action\'s dice refused are drawn as they now stand, the refusal said beside them', async () => {
        const dice = (total) => `
            <p data-expedition-error hidden id="panel-error"></p>
            <div data-expedition-error-scope>
                <form action="/dice/" data-expedition-action data-action-form data-expedition-typed-for="blow">
                    <input name="total" value="${total}" data-focus-key="action-total">
                    <p data-expedition-error hidden id="dice-error"></p>
                    <button type="submit" formaction="/accept/">Accept</button>
                </form>
            </div>`;
        loadPage(undefined, { combat: dice('12') });
        byKey('action-total').value = '3';
        const { form } = byKey('action-total');
        global.fetch.mockReturnValue(jsonResponse(
            { error: 'These have changed', panels: { combat: dice('20') } }, { ok: false, status: 409 },
        ));
        const sent = await expedition.submitAction(form, form.querySelector('button'), { total: '3', key: 'blow' });
        expect(sent).toBe(false);
        const [address, options] = global.fetch.mock.calls.at(-1);
        expect(address).toContain('/accept/');
        expect(JSON.parse(options.body)).toEqual({ total: '3', key: 'blow' });
        expect(byKey('action-total').value).toBe('20');
        expect(document.getElementById('dice-error').textContent).toBe('These have changed');
        expect(document.getElementById('dice-error').hidden).toBe(false);
        expect(document.getElementById('panel-error').hidden).toBe(true);
    });

    test('a figure typed for a card that is gone is dropped with the card', async () => {
        loadPage();
        fatigueBox(7).value = '7';
        global.fetch.mockReturnValue(recorded({ party: partyPanel([card(8)]) }));

        await submit(removeUrl(9));

        expect(fatigueBox(7)).toBeNull();
        expect(fatigueBox(8).value).toBe('40');
    });

    test('a list chosen from and not sent keeps its choice across a redraw', () => {
        loadPage(`${partyPanel([card(7)])}
            <select data-focus-key="kind"><option value="a" selected>A</option><option value="b">B</option></select>`);
        byKey('kind').value = 'b';

        expedition.paint({ panels: { party: `${partyPanel([card(7)])}
            <select data-focus-key="kind"><option value="a" selected>A</option><option value="b">B</option></select>` } });

        expect(byKey('kind').value).toBe('b');
    });
});

describe('encounters and monsters', () => {
    const monsters = () => document.querySelector('[data-expedition-panel="monsters"]');
    const encounter = (id) => document.querySelector(`[data-expedition-details="encounter-${id}"]`);
    const figure = (id) => document.querySelector(`[data-expedition-card="figure-${id}"]`);

    function press(key) {
        byKey(key).focus();
        byKey(key).closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        return flush();
    }

    test('a roll sends the terrain chosen and draws in what the server stood', async () => {
        loadPage();
        global.fetch.mockReturnValue(recorded({
            encounters: encountersPanel('forest'),
            monsters: monstersPanel([encounterGroup(3, [21, 22])]),
            log: '<ol><li>Encounter rolled for the forest</li></ol>',
        }, 'Encounter rolled for the forest'));

        await press('encounter-roll');
        await flush();

        const [url, options] = global.fetch.mock.calls[0];
        expect(url).toContain(ROLL_URL);
        expect(JSON.parse(options.body)).toEqual({ terrain: 'forest' });
        expect(monsters().querySelectorAll('[data-expedition-card]')).toHaveLength(2);
        expect(document.getElementById('expedition-no-monsters')).toBeNull();
        // The button pressed still has the focus, for the next roll.
        expect(document.activeElement).toBe(byKey('encounter-roll'));
        expect(statusText()).toBe('Encounter rolled for the forest');
        // The party was not drawn again.
        expect(memberCard(7)).not.toBeNull();
    });

    test('an encounter the reader folded away stays folded, and a new one arrives open', () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21])] });
        encounter(3).open = false;

        expedition.paint({ panels: { monsters: monstersPanel([encounterGroup(4, [31]), encounterGroup(3, [21])]) } });

        expect(encounter(3).open).toBe(false);
        expect(encounter(4).open).toBe(true);
    });

    test('a figure\'s controls stay as they were: open ones open, the rest shut', () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21, 22])] });
        figure(21).querySelector('details').open = true;

        expedition.paint({ panels: { monsters: monstersPanel([encounterGroup(3, [21, 22])]) } });

        expect(figure(21).querySelector('details').open).toBe(true);
        expect(figure(22).querySelector('details').open).toBe(false);
        expect(encounter(3).open).toBe(true);
    });

    test('a figure removed: the focus is on the card that was beside it', async () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21, 22])] });
        global.fetch.mockReturnValue(recorded({ monsters: monstersPanel([encounterGroup(3, [22])]) }));

        await press('figure-remove-21');

        expect(figure(21)).toBeNull();
        expect(figure(22).contains(document.activeElement)).toBe(true);
    });

    test('the last figure removed: the focus is on the monsters panel, not on the party\'s search', async () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21])] });
        global.fetch.mockReturnValue(recorded({ monsters: monstersPanel([encounterGroup(3, [])]) }));

        await press('figure-remove-21');

        expect(document.activeElement).toBe(monsters());
        expect(document.activeElement).not.toBe(document.querySelector('[data-picker-search]'));
    });

    test('an encounter cleared: the focus is on the next thing in the monsters panel', async () => {
        loadPage(undefined, { monsters: [encounterGroup(4, [31]), encounterGroup(3, [21])] });
        global.fetch.mockReturnValue(recorded({ monsters: monstersPanel([encounterGroup(3, [21])]) }));

        await press('clear-4');

        expect(encounter(4)).toBeNull();
        expect(document.activeElement).toBe(byKey('encounter-3'));
    });

    test('the only encounter cleared: the focus is on the monsters panel itself', async () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21])] });
        global.fetch.mockReturnValue(recorded({ monsters: monstersPanel([]) }));

        await press('clear-3');

        expect(document.getElementById('expedition-no-monsters')).not.toBeNull();
        expect(document.activeElement).toBe(monsters());
    });

    test('a refusal of a figure\'s control is written on that figure\'s card', async () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21, 22])] });
        global.fetch.mockReturnValue(jsonResponse({ error: 'Fatigue cannot be above its maximum' }, { ok: false, status: 400 }));

        figure(22).querySelector('details form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();

        expect(refusalIn(figure(22))).toBe('Fatigue cannot be above its maximum');
        expect(refusalIn(figure(21))).toBeNull();
        expect(refusalIn(encounter(3))).toBeNull();
        expect(refusalIn(monsters())).toBeNull();
        expect(refusalIn(panelElement())).toBeNull();
    });

    test('a refusal of Clear is written on its encounter, not on a figure', async () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21])] });
        global.fetch.mockReturnValue(jsonResponse({ error: 'No such expedition' }, { ok: false, status: 404 }));

        await press('clear-3');

        expect(refusalIn(encounter(3))).toBe('No such expedition');
        expect(refusalIn(figure(21))).toBeNull();
    });
});

describe('taking a party for an expedition that has none', () => {
    const SENTENCE = 'configured: use {party}? Changes here change {party} itself.';

    function loadWithChooser() {
        loadPage();
        document.getElementById('expedition-dashboard').insertAdjacentHTML('afterbegin', `
            <form method="post" action="/tarmar/gm/expeditions/4/party/choose/" id="chooser"
                  data-expedition-choose-party data-expedition-confirm-sentence="${SENTENCE}"
                  data-expedition-confirm-label="Use this party">
                <select name="party">
                    <option value="3">The Grey Company</option>
                    <option value="9" selected>  Another Group's Party </option>
                </select>
                <button type="submit">Use this party</button>
            </form>`);
        const chooser = document.getElementById('chooser');
        const sent = jest.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => {});
        return { chooser, sent };
    }

    afterEach(() => jest.restoreAllMocks());

    test('asks first, naming the party chosen in the list', async () => {
        const { chooser, sent } = loadWithChooser();
        global.confirm.mockReturnValue(false);

        const event = new Event('submit', { bubbles: true, cancelable: true });
        chooser.dispatchEvent(event);
        await flush();

        expect(event.defaultPrevented).toBe(true);
        expect(global.confirm).toHaveBeenCalledTimes(1);
        expect(global.confirm).toHaveBeenCalledWith(
            "configured: use Another Group's Party? Changes here change Another Group's Party itself.",
        );
        // A no sends nothing.
        expect(sent).not.toHaveBeenCalled();
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('a yes sends the form as an ordinary form, once', async () => {
        const { chooser, sent } = loadWithChooser();
        global.confirm.mockReturnValue(true);

        const went = await expedition.chooseParty(chooser);

        expect(went).toBe(true);
        expect(sent).toHaveBeenCalledTimes(1);
        expect(sent.mock.instances[0]).toBe(chooser);
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('another choice in the list is the one named', async () => {
        const { chooser } = loadWithChooser();
        chooser.querySelector('select').value = '3';
        global.confirm.mockReturnValue(false);

        await expedition.chooseParty(chooser);

        expect(global.confirm.mock.calls[0][0]).toContain('use The Grey Company?');
    });
});

describe('the boxes that save themselves', () => {
    function loadWithAutosave(page) {
        const initAutosave = jest.fn();
        setUpDom(undefined, page);
        window.initAutosave = initAutosave;
        requireExpedition();
        return initAutosave;
    }

    test('are handed to autosave.js with the address the page names', () => {
        const initAutosave = loadWithAutosave();

        expect(initAutosave).toHaveBeenCalledTimes(1);
        const [options] = initAutosave.mock.calls[0];
        expect(options.updateUrl).toBe(UPDATE_URL);
        expect(options.onSuccess).toBe(expedition.onFieldSaved);
        expect(options.buildBody).toBe(expedition.fieldBody);
    });

    test('a save says what its box started from: the text the server drew', () => {
        loadWithAutosave();

        expect(expedition.fieldBody('name', 'Over the Pass'))
            .toEqual({ field: 'name', value: 'Over the Pass', was: 'Into the Hills' });
        expect(expedition.fieldBody('notes', 'wolves at dusk'))
            .toEqual({ field: 'notes', value: 'wolves at dusk', was: 'as the page drew them' });
    });

    test('after a save, the next one starts from what the server stored', () => {
        loadWithAutosave();

        expedition.onFieldSaved('name', ' Over the Pass ', { success: true, value: 'Over the Pass' });
        expedition.onFieldSaved('notes', 'wolves', { success: true, value: 'wolves' });

        expect(expedition.fieldBody('name', 'Home').was).toBe('Over the Pass');
        expect(expedition.fieldBody('notes', 'wolves at dusk').was).toBe('wolves');
    });

    test('what was typed before the script ran is not what the box started from', () => {
        // The reader typed in the box while the page was still loading: the
        // box started from what the server drew, not from that.
        setUpDom();
        document.getElementById('expedition-notes').value = 'typed early';
        window.initAutosave = jest.fn();
        requireExpedition();

        expect(expedition.fieldBody('notes', 'typed early').was).toBe('as the page drew them');
    });

    test('a field the page drew no box for started from nothing', () => {
        loadWithAutosave();

        expect(expedition.fieldBody('terrain', 'forest').was).toBe('');
    });

    test('an ended expedition names no address, and nothing is handed over', () => {
        const initAutosave = loadWithAutosave({ ended: true });

        expect(initAutosave).not.toHaveBeenCalled();
    });

    test('a page without autosave.js loads without a fault', () => {
        expect(() => loadPage()).not.toThrow();
    });

    test('a saved name is written wherever the page shows it, as the server stored it', () => {
        loadPage();

        expedition.onFieldSaved('name', '  Over the Pass ', { success: true, value: 'Over the Pass', name: 'Over the Pass' });

        expect(document.querySelector('h1').textContent).toBe('Over the Pass');
        expect(document.querySelector('.breadcrumb [aria-current="page"]').textContent).toBe('Over the Pass');
        expect(document.title).toBe('Over the Pass');
        // The other steps of the trail are not the expedition's.
        expect(document.querySelector('.breadcrumb a').textContent).toBe('Tarmar');
    });

    test('a name is written as text, never as markup', () => {
        loadPage();

        expedition.onFieldSaved('name', 'x', {
            success: true, value: '<img src=x onerror=alert(1)>', name: '<img src=x onerror=alert(1)>',
        });

        expect(document.querySelector('h1').textContent).toBe('<img src=x onerror=alert(1)>');
        expect(document.querySelector('h1 img')).toBeNull();
    });

    test('a character\'s name on the page is not the expedition\'s to repaint', () => {
        loadPage();
        memberCard(7).insertAdjacentHTML('beforeend', '<h3><span data-name-chrome>Kael</span> died</h3>');

        expedition.onFieldSaved('name', 'Over the Pass', { success: true, value: 'Over the Pass' });

        expect(document.querySelector('[data-name-chrome]').textContent).toBe('Kael');
    });

    test('a rename draws its log line in and says it; the other panels are not touched', async () => {
        loadPage();
        const party = panelElement().innerHTML;
        const days = document.querySelector('[data-expedition-panel="days"]').innerHTML;

        expedition.onFieldSaved('name', 'Over the Pass', {
            success: true,
            value: 'Over the Pass',
            said: 'Renamed from Into the Hills to Over the Pass',
            panels: { log: '<ol><li>Renamed from Into the Hills to Over the Pass</li></ol>' },
        });
        await flush();

        expect(document.querySelector('[data-expedition-panel="log"] li').textContent)
            .toBe('Renamed from Into the Hills to Over the Pass');
        expect(statusText()).toBe('Renamed from Into the Hills to Over the Pass');
        expect(panelElement().innerHTML).toBe(party);
        expect(document.querySelector('[data-expedition-panel="days"]').innerHTML).toBe(days);
    });

    describe('the name on the record, which every answer carries', () => {
        const nameBox = () => document.getElementById('expedition-name');
        /** What the box's next save says it started from. */
        const startsFrom = () => expedition.fieldBody('name', 'Home').was;
        /** What autosave.js takes the box to hold unchanged, by field. */
        let savedText;

        beforeEach(() => {
            setUpDom();
            savedText = { name: 'Into the Hills', notes: 'as the page drew them' };
            window.initAutosave = jest.fn(() => ({
                updateOriginalValue: (field, value) => { savedText[field] = value; },
            }));
            requireExpedition();
        });

        /** Type a text, and have autosave.js store it: it notes the text and then says so. */
        function saved(field, text, answer) {
            savedText[field] = text;
            expedition.onFieldSaved(field, text, { success: true, value: text, ...answer });
        }

        function renamed(name, readAt) {
            saved('name', name, { name, read_at: readAt });
        }

        function expectName(name) {
            expect(document.querySelector('h1').textContent).toBe(name);
            expect(document.querySelector('.breadcrumb [aria-current="page"]').textContent).toBe(name);
            expect(document.title).toBe(name);
            expect(nameBox().value).toBe(name);
            expect(startsFrom()).toBe(name);
            expect(savedText.name).toBe(name);
        }

        test('an undo puts it back in the heading and in its box, whose next save starts from it', () => {
            nameBox().value = 'Over the Pass';
            renamed('Over the Pass', 10);
            expedition.paint({ name: 'Into the Hills', read_at: 20, panels: {} });

            expectName('Into the Hills');
        });

        test('an undo answered after a later rename changes no name', () => {
            nameBox().value = 'Over the Pass';
            renamed('Over the Pass', 20);
            expedition.paint({ name: 'Into the Hills', read_at: 10, panels: { log: 'undone' } });

            expectName('Over the Pass');
            expect(document.querySelector('[data-expedition-panel="log"]').textContent).toBe('undone');
        });

        test('a rename answered after a later undo gives way to it', () => {
            nameBox().value = 'Over the Pass';
            expedition.paint({ name: 'Into the Hills', read_at: 20, panels: {} });
            expect(nameBox().value).toBe('Over the Pass');
            renamed('Over the Pass', 10);

            expectName('Into the Hills');
        });

        test('what is typed after a rename is kept when a later undo came first, and starts from the rename', () => {
            nameBox().value = 'Over the Pass';
            expedition.paint({ name: 'Elsewhere', read_at: 20, panels: {} });
            nameBox().value = 'Over the Pass and Ho';
            renamed('Over the Pass', 10);

            expect(nameBox().value).toBe('Over the Pass and Ho');
            expect(document.querySelector('h1').textContent).toBe('Elsewhere');
            expect(startsFrom()).toBe('Over the Pass');
        });

        test('of two renames the one the server read last stands, whichever is answered last', () => {
            nameBox().value = 'Home';
            renamed('Home', 20);
            renamed('Over the Pass', 10);

            expectName('Home');
        });

        test('of two saves of the notes the next starts from the one stored last', () => {
            saved('notes', 'wolves and a bear', { read_at: 20 });
            saved('notes', 'wolves', { read_at: 10 });

            expect(expedition.fieldBody('notes', 'x').was).toBe('wolves and a bear');
            expect(savedText.notes).toBe('wolves and a bear');
        });

        test('a name typed and not saved is kept, and still says what it was typed over', () => {
            nameBox().value = 'Home Aga';
            expedition.paint({ name: 'Another Game Master\'s', read_at: 10, panels: {} });

            expect(nameBox().value).toBe('Home Aga');
            expect(document.querySelector('h1').textContent).toBe('Another Game Master\'s');
            // So the server refuses to write it over the name it never showed.
            expect(startsFrom()).toBe('Into the Hills');
            expect(savedText.name).toBe('Into the Hills');
        });

        test('a rename taken back in the box before it is answered leaves the box as a later answer has it', () => {
            // Sent, and the old name typed again before either answer comes.
            nameBox().value = 'Into the Hills';
            expedition.paint({ name: 'Into the Hills', read_at: 20, panels: {} });
            renamed('Over the Pass', 10);

            expectName('Into the Hills');
        });

        test('a name read while another was typed takes its place once the typing is cancelled', () => {
            loadPage();
            const box = nameBox();
            // As autosave.js puts the last saved name back, in the box itself.
            box.addEventListener(window.AUTOSAVE_PUT_BACK_EVENT, () => { box.value = savedText.name; });
            box.value = 'Home Aga';
            expedition.paint({ name: 'Elsewhere', read_at: 10, panels: {} });
            expect(box.value).toBe('Home Aga');
            box.dispatchEvent(new Event(window.AUTOSAVE_PUT_BACK_EVENT, { bubbles: true }));

            expectName('Elsewhere');
        });

        test('a space typed round the name is not a name typed', () => {
            nameBox().value = 'Into the Hills ';
            expedition.paint({ name: 'Over the Pass', read_at: 10, panels: {} });

            expectName('Over the Pass');
        });
    });

    test('saved notes change nothing else on the page', async () => {
        loadPage();
        const before = document.getElementById('expedition-dashboard').innerHTML;

        expedition.onFieldSaved('notes', 'wolves at dusk', { success: true, value: 'wolves at dusk' });
        await flush();

        expect(document.getElementById('expedition-dashboard').innerHTML).toBe(before);
        expect(document.title).toBe('Into the Hills');
        expect(statusText()).toBe('');
    });
});

describe('a member\'s sheet saved in the edit panel (#427)', () => {
    const saved = (characterId) => document.dispatchEvent(
        new CustomEvent(expedition.CHARACTER_SAVED_EVENT, { detail: { characterId } }));
    const repainted = (id, fatigue) => jsonResponse({
        success: true,
        cards: { [`member-${id}`]: card(id, { fatigue }) },
        panels: { combat: combatPanel([['member-7', 'figure-23']]) },
    });

    test('tells the card\'s address, and draws the card and the combat panel it answers with', async () => {
        loadPage(undefined, { combat: combatPanel() });
        global.fetch.mockReturnValue(repainted(7, '30/44'));

        saved(7);
        await flush();

        expect(global.fetch).toHaveBeenCalledTimes(1);
        const [url, options] = global.fetch.mock.calls[0];
        expect(url).toBe(repaintUrl(7));
        expect(options.method).toBe('POST');
        expect(options.headers['X-CSRFToken']).toBe('test-token');
        expect(memberCard(7).querySelector('.expedition-pool-figure').textContent).toBe('30/44');
        expect(memberCard(8).querySelector('.expedition-pool-figure').textContent).toBe('44/44');
        expect(document.querySelectorAll('.expedition-pairing')).toHaveLength(1);
    });

    test('saves that come while one is sent are drawn by one more post', async () => {
        loadPage();
        let answer;
        global.fetch.mockReturnValueOnce(new Promise((resolve) => { answer = resolve; }));
        global.fetch.mockReturnValue(repainted(7, '20/44'));

        saved(7);
        saved(7);
        saved(7);
        await flush();
        expect(global.fetch).toHaveBeenCalledTimes(1);
        answer({ ok: true, json: () => Promise.resolve({ success: true, cards: { 'member-7': card(7, { fatigue: '30/44' }) } }) });
        await flush();
        await flush();

        expect(global.fetch).toHaveBeenCalledTimes(2);
        expect(memberCard(7).querySelector('.expedition-pool-figure').textContent).toBe('20/44');
    });

    test('a save to another member is sent on its own', async () => {
        loadPage();
        global.fetch.mockImplementation((url) => repainted(url === repaintUrl(7) ? 7 : 8, '10/44'));

        saved(7);
        saved(8);
        await flush();

        expect(global.fetch.mock.calls.map(([url]) => url)).toEqual([repaintUrl(7), repaintUrl(8)]);
    });

    test('a character with two cards, a member\'s and a person\'s, has both drawn', async () => {
        loadPage();
        memberCard(8).dataset.characterId = '7';
        global.fetch.mockImplementation((url) => repainted(url === repaintUrl(7) ? 7 : 8, '10/44'));

        saved(7);
        await flush();
        await flush();

        expect(global.fetch.mock.calls.map(([url]) => url)).toEqual([repaintUrl(7), repaintUrl(8)]);
        expect(document.querySelector('[data-expedition-card="member-7"] .expedition-pool-figure').textContent).toBe('10/44');
        expect(document.querySelector('[data-expedition-card="member-8"] .expedition-pool-figure').textContent).toBe('10/44');
    });

    test('a card that cannot be drawn says so, and the character\'s other card is drawn still', async () => {
        loadPage();
        memberCard(8).dataset.characterId = '7';
        global.fetch.mockImplementation((url) => (url === repaintUrl(7)
            ? jsonResponse({ success: false, error: 'configured: gone' }, { ok: false, status: 404 })
            : repainted(8, '10/44')));

        saved(7);
        await flush();
        await flush();

        expect(refusalIn(document.querySelector('[data-expedition-card="member-7"]'))).toBe('configured: gone');
        expect(document.querySelector('[data-expedition-card="member-8"] .expedition-pool-figure').textContent).toBe('10/44');
    });

    test('a member with no card on the page, or no id, is not sent', async () => {
        loadPage();

        saved(99);
        document.dispatchEvent(new CustomEvent(expedition.CHARACTER_SAVED_EVENT, { detail: {} }));
        document.dispatchEvent(new CustomEvent(expedition.CHARACTER_SAVED_EVENT));
        await flush();

        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('a post that fails says so on the member\'s card, and the next save tries again', async () => {
        loadPage();
        global.fetch.mockResolvedValueOnce({ ok: false, statusText: 'Server Error', json: () => Promise.reject(new SyntaxError('not JSON')) });

        saved(7);
        await flush();

        expect(refusalIn(memberCard(7))).toBe(REQUEST_FAILED);
        global.fetch.mockReturnValue(repainted(7, '30/44'));
        saved(7);
        await flush();
        expect(global.fetch).toHaveBeenCalledTimes(2);
        expect(memberCard(7).querySelector('.expedition-pool-figure').textContent).toBe('30/44');
    });

    test('a refusal is said on the member\'s card in its own words', async () => {
        loadPage();
        global.fetch.mockReturnValue(jsonResponse({ success: false, error: 'configured: not a member' }, { ok: false, status: 404 }));

        saved(7);
        await flush();

        expect(refusalIn(memberCard(7))).toBe('configured: not a member');
    });

    test('a network failure says so on the member\'s card', async () => {
        loadPage();
        global.fetch.mockRejectedValue(new TypeError('Failed to fetch'));

        saved(7);
        await flush();

        expect(refusalIn(memberCard(7))).toBe(REQUEST_FAILED);
    });
});

/** What the days panel says under its list while a terrain is not set yet. */
const HELD = 'configured: not set yet';

/** The days panel's terrain form as the server draws it (#578). */
function terrainForm(terrain) {
    const option = (value) => `<option value="${value}"${terrain === value ? ' selected' : ''}>${value}</option>`;
    return `
        <form action="${DAYS_URL}" data-expedition-action data-expedition-days-terrain data-terrain-held="${HELD}">
            <input type="hidden" name="seen_terrain" value="${terrain}">
            <select name="terrain" data-focus-key="days-terrain">
                ${terrain ? '' : '<option value="" selected></option>'}
                ${['plains', 'forest', 'desert'].map(option).join('')}
            </select>
            <p role="status" data-expedition-terrain-held></p>
        </form>`;
}

const terrainList = () => byKey('days-terrain');
const heldLine = () => document.querySelector('[data-expedition-terrain-held]');

/** Choose a terrain as the pointer does, out of the open list. */
function chooseTerrain(value) {
    terrainList().value = value;
    terrainList().dispatchEvent(new Event('change', { bubbles: true }));
}

/** Press a key on the terrain list; whether the browser's own answer to it
 *  was left to it. */
function keyOnTerrain(key) {
    return terrainList().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
}

/** Step to a terrain with the list shut, as an arrow key does. */
function stepToTerrain(value) {
    keyOnTerrain('ArrowDown');
    chooseTerrain(value);
}

describe('choosing a terrain sets it (#578)', () => {
    const DAY_MORE = `
        <form id="day-more" action="${DAYS_URL}" data-expedition-action>
            <input type="hidden" name="step" value="1">
            <input type="hidden" name="seen_terrain" value="{terrain}">
            <button type="submit" data-focus-key="days-more">+1 day</button>
        </form>`;
    const UNDO_URL = '/tarmar/gm/expeditions/4/undo/';
    const undoPanel = (sequence) => `
        <form action="${UNDO_URL}" data-expedition-action data-expedition-undo>
            <input type="hidden" name="sequence" value="${sequence}">
            <button type="submit" data-focus-key="undo">Undo</button>
        </form>`;
    const terrainPanel = (terrain) => `${refusal()}${DAY_MORE.replace('{terrain}', terrain)}${terrainForm(terrain)}`;
    const daysPanelElement = () => document.querySelector('[data-expedition-panel="days"]');
    const sent = () => global.fetch.mock.calls.map(([, options]) => JSON.parse(options.body));

    /** Every answer still to be given, in the order asked for. */
    let answers;

    async function settle() {
        await flush();
        await flush();
    }

    /** Answer the oldest post not yet answered: the terrain it set. */
    async function answerSet(terrain) {
        answers.shift()({
            ok: true,
            json: () => Promise.resolve({ success: true, said: `Terrain: ${terrain}`, panels: { days: terrainPanel(terrain) } }),
        });
        await settle();
    }

    beforeEach(() => {
        loadPage();
        daysPanelElement().innerHTML = terrainPanel('forest');
        answers = [];
        global.fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
    });

    test('at once, held to the terrain the page shows, and the panel is drawn again', async () => {
        terrainList().focus();
        chooseTerrain('plains');
        await settle();

        expect(sent()).toEqual([{ seen_terrain: 'forest', terrain: 'plains' }]);
        await answerSet('plains');
        expect(terrainList().value).toBe('plains');
        expect(document.activeElement).toBe(terrainList());
        expect(statusText()).toBe('Terrain: plains');
        expect(global.fetch).toHaveBeenCalledTimes(1);
    });

    test('with none set before, the first is set the same way', async () => {
        daysPanelElement().innerHTML = terrainPanel('');
        chooseTerrain('desert');
        await settle();
        expect(sent()).toEqual([{ seen_terrain: '', terrain: 'desert' }]);
    });

    test('stepped through with the list shut, none is sent until it is left, and the page says so', async () => {
        terrainList().focus();
        stepToTerrain('plains');
        stepToTerrain('desert');
        await settle();
        expect(global.fetch).not.toHaveBeenCalled();
        expect(heldLine().textContent).toBe(HELD);

        byKey('days-more').focus();
        await settle();
        expect(sent()).toEqual([{ seen_terrain: 'forest', terrain: 'desert' }]);
        expect(heldLine().textContent).toBe('');
    });

    test('stepped to, Enter sets it and does nothing else; with nothing held Enter is the browser\'s', async () => {
        terrainList().focus();
        expect(keyOnTerrain('Enter')).toBe(true);
        stepToTerrain('plains');
        expect(keyOnTerrain('Enter')).toBe(false);
        await settle();
        expect(sent()).toEqual([{ seen_terrain: 'forest', terrain: 'plains' }]);
        expect(heldLine().textContent).toBe('');
    });

    test('stepped back to the terrain that stands, there is nothing to set', async () => {
        terrainList().focus();
        stepToTerrain('plains');
        stepToTerrain('forest');
        expect(heldLine().textContent).toBe('');
        byKey('days-more').focus();
        await settle();
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('a choice made out of the list a key opened is set at once', async () => {
        const clock = jest.spyOn(window.performance, 'now').mockReturnValue(1000);
        try {
            keyOnTerrain('ArrowDown');
            clock.mockReturnValue(2000);
            chooseTerrain('plains');
            await settle();
        } finally {
            clock.mockRestore();
        }
        expect(sent()).toEqual([{ seen_terrain: 'forest', terrain: 'plains' }]);
    });

    test('a panel drawn again under the focus keeps what is held, and does not set it', async () => {
        terrainList().focus();
        stepToTerrain('plains');
        expedition.paint({ panels: { days: terrainPanel('forest') } });
        await settle();
        expect(global.fetch).not.toHaveBeenCalled();
        expect(terrainList().value).toBe('plains');
        expect(document.activeElement).toBe(terrainList());
        expect(heldLine().textContent).toBe(HELD);
    });

    test('chosen again while one is on its way, the last chosen is sent after it and stands', async () => {
        chooseTerrain('plains');
        await settle();
        chooseTerrain('forest');
        chooseTerrain('desert');
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(1);

        await answerSet('plains');
        // The list never shows the one passed over.
        expect(terrainList().value).toBe('desert');
        expect(sent()[1]).toEqual({ seen_terrain: 'plains', terrain: 'desert' });
        await answerSet('desert');
        expect(terrainList().value).toBe('desert');
        expect(global.fetch).toHaveBeenCalledTimes(2);
    });

    test('chosen back while one is on its way, the terrain it started on is set again', async () => {
        chooseTerrain('plains');
        await settle();
        chooseTerrain('forest');
        await answerSet('plains');
        expect(sent()[1]).toEqual({ seen_terrain: 'plains', terrain: 'forest' });
        await answerSet('forest');
        expect(terrainList().value).toBe('forest');
    });

    test('refused, the list goes back to the terrain that stands and the panel says why', async () => {
        chooseTerrain('plains');
        await settle();
        chooseTerrain('desert');
        answers.shift()({ ok: false, status: 400, json: () => Promise.resolve({ success: false, error: 'configured: refused' }) });
        await settle();
        expect(terrainList().value).toBe('forest');
        expect(refusalIn(daysPanelElement())).toBe('configured: refused');
        // What was chosen after it goes with it.
        expect(global.fetch).toHaveBeenCalledTimes(1);

        // And the next choice is sent.
        chooseTerrain('desert');
        await settle();
        expect(sent()[1]).toEqual({ seen_terrain: 'forest', terrain: 'desert' });
    });

    test('refused as stale, the list shows the terrain the record has', async () => {
        chooseTerrain('plains');
        await settle();
        answers.shift()({
            ok: false,
            status: 409,
            json: () => Promise.resolve({ success: false, error: 'configured: moved on', panels: { days: terrainPanel('desert') } }),
        });
        await settle();
        expect(terrainList().value).toBe('desert');
        expect(refusalIn(daysPanelElement())).toBe('configured: moved on');
    });

    test('with no answer from the site, the list goes back and the panel says so', async () => {
        global.fetch.mockRejectedValue(new TypeError('Failed to fetch'));
        chooseTerrain('plains');
        await settle();
        expect(terrainList().value).toBe('forest');
        expect(refusalIn(daysPanelElement())).toBe(REQUEST_FAILED);
    });

    function pressDayMore() {
        document.getElementById('day-more').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        return settle();
    }

    test('a day more pressed straight after waits, and is checked in the new terrain', async () => {
        chooseTerrain('plains');
        await pressDayMore();
        expect(global.fetch).toHaveBeenCalledTimes(1);
        await answerSet('plains');
        expect(sent()[1]).toEqual({ step: '1', seen_terrain: 'plains' });
    });

    test('a day more pressed with a terrain held sets that first', async () => {
        terrainList().focus();
        stepToTerrain('plains');
        byKey('days-more').focus();
        await pressDayMore();
        expect(sent()).toEqual([{ seen_terrain: 'forest', terrain: 'plains' }]);
        await answerSet('plains');
        expect(sent()[1]).toEqual({ step: '1', seen_terrain: 'plains' });
    });

    /** Draw the log with Undo offering a line, and press it. */
    function drawUndo(sequence) {
        document.querySelector('[data-expedition-panel="log"]').innerHTML = undoPanel(sequence);
    }
    const pressUndo = () => submit(UNDO_URL);

    test('Undo pressed with a terrain on its way or held sets it and undoes nothing, the newer line offered instead', async () => {
        drawUndo(4);
        terrainList().focus();
        stepToTerrain('plains');
        await pressUndo();
        expect(sent()).toEqual([{ seen_terrain: 'forest', terrain: 'plains' }]);
        await pressUndo();
        expect(global.fetch).toHaveBeenCalledTimes(1);
        answers.shift()({
            ok: true,
            json: () => Promise.resolve({
                success: true, said: 'Terrain: plains', panels: { days: terrainPanel('plains'), log: undoPanel(5) },
            }),
        });
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(1);
        expect(refusalIn(daysPanelElement())).toBeNull();

        // Pressed again, it takes back the line it now names.
        await pressUndo();
        expect(sent()[1]).toEqual({ sequence: '5' });
    });

    test('Undo is sent at once with no terrain waiting', async () => {
        drawUndo(4);
        await pressUndo();
        expect(sent()).toEqual([{ sequence: '4' }]);
    });

    test('Undo is sent after a terrain that left its line as it was', async () => {
        drawUndo(4);
        chooseTerrain('plains');
        chooseTerrain('forest');
        await pressUndo();
        await settle();
        expect(sent()).toEqual([{ sequence: '4' }]);
    });

    test('Undo waiting on a terrain that is refused is not sent', async () => {
        drawUndo(4);
        chooseTerrain('plains');
        await pressUndo();
        answers.shift()({ ok: false, status: 400, json: () => Promise.resolve({ success: false, error: 'configured: refused' }) });
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(1);
        expect(refusalIn(daysPanelElement())).toBe('configured: refused');
    });

    test('a step is a step on a page so busy that the key was heard long after it went down', async () => {
        const key = new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true });
        Object.defineProperty(key, 'timeStamp', { value: window.performance.now() - 5000 });
        terrainList().dispatchEvent(key);
        chooseTerrain('plains');
        await settle();
        expect(global.fetch).not.toHaveBeenCalled();
        expect(heldLine().textContent).toBe(HELD);
    });

    test('a day more waiting on a terrain that is refused is not sent', async () => {
        chooseTerrain('plains');
        await pressDayMore();
        answers.shift()({ ok: false, status: 400, json: () => Promise.resolve({ success: false, error: 'configured: refused' }) });
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(1);
    });
});

describe('the days panel has its Set button only while pressing it would do something (#490, #582)', () => {
    const SAME = 'configured: the count is that already';
    const INVALID = 'configured: a whole number from 0 to 9999';
    const NO_TERRAIN = 'configured: no day until a terrain is set';
    const TOO_MANY = 'configured: no more than 30 days at once while each is checked';
    const MOST_ADDED = 30;

    /** The days panel's count form and its terrain as the server draws them:
     *  Set away, its reason under it, and the reasons on the form. */
    function switchedPanel({ count = 4, terrain = 'forest', checked = true } = {}) {
        const tooMany = terrain && checked ? ` data-most-added="${MOST_ADDED}" data-why-too-many="${TOO_MANY}"` : '';
        return `${refusal()}
            <form action="${DAYS_URL}" data-expedition-action data-expedition-days-count
                  data-why-same="${SAME}" data-why-invalid="${INVALID}" data-why-no-terrain="${terrain ? '' : NO_TERRAIN}"${tooMany}>
                <input type="hidden" name="seen_days" value="${count}">
                <input type="hidden" name="seen_terrain" value="${terrain}">
                <input type="number" name="days" value="${count}" max="${MOST_DAYS}" data-focus-key="days-count">
                <button type="submit" data-focus-key="days-set" aria-describedby="days-set-why" hidden disabled>Set</button>
                <p id="days-set-why">${SAME}</p>
            </form>
            ${terrainForm(terrain)}`;
    }

    function loadSwitched(options) {
        loadPage();
        document.querySelector('[data-expedition-panel="days"]').innerHTML = switchedPanel(options);
        expedition.refreshDaysControls(document);
    }

    const why = (id) => document.getElementById(id);

    function typeCount(value) {
        byKey('days-count').value = value;
        byKey('days-count').dispatchEvent(new Event('input', { bubbles: true }));
    }

    function expectOff(button, line, reason) {
        expect([button.hidden, button.disabled]).toEqual([true, true]);
        expect(line.hidden).toBe(false);
        expect(line.textContent).toBe(reason);
    }

    function expectOn(button, line) {
        expect([button.hidden, button.disabled]).toEqual([false, false]);
        expect(line.hidden).toBe(true);
        expect(line.textContent).toBe('');
    }

    test('as drawn, it is off and says why: the box holds the count', () => {
        loadSwitched();
        expectOff(byKey('days-set'), why('days-set-why'), SAME);
    });

    test('a form that carries no words for why a Set is off keeps it off, saying the page\'s own line', () => {
        loadSwitched();
        const countForm = byKey('days-set').closest('form');
        delete countForm.dataset.whyInvalid;
        typeCount('x');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        delete countForm.dataset.whySame;
        typeCount('4');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        delete countForm.dataset.whyTooMany;
        typeCount(String(4 + MOST_ADDED + 1));
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
    });

    test('with no words on the form or the page, a Set is still off', () => {
        loadSwitched();
        delete document.getElementById('expedition-dashboard').dataset.offWithoutReason;
        delete byKey('days-set').closest('form').dataset.whySame;
        typeCount('4');
        expectOff(byKey('days-set'), why('days-set-why'), ' ');
    });

    test('Set comes on for another count the box takes, and goes off again for the count', () => {
        loadSwitched();
        typeCount('7');
        expectOn(byKey('days-set'), why('days-set-why'));
        typeCount('2');
        expectOn(byKey('days-set'), why('days-set-why'));
        typeCount('4');
        expectOff(byKey('days-set'), why('days-set-why'), SAME);
    });

    test('Set stays off for anything that is not a count the box takes', () => {
        loadSwitched();
        ['', '-1', '3.5', '1e2', 'x', String(MOST_DAYS + 1)].forEach((typed) => {
            typeCount(typed);
            expectOff(byKey('days-set'), why('days-set-why'), INVALID);
        });
        // The box's own most is a count it takes, though in a terrain whose
        // days are checked it is too far above 4 to set at once.
        typeCount(String(MOST_DAYS));
        expectOff(byKey('days-set'), why('days-set-why'), TOO_MANY);
    });

    test('where days are checked, Set is off for a count more above it than may each be checked at once', () => {
        loadSwitched({ count: 4 });
        typeCount(String(4 + MOST_ADDED));
        expectOn(byKey('days-set'), why('days-set-why'));
        typeCount(String(4 + MOST_ADDED + 1));
        expectOff(byKey('days-set'), why('days-set-why'), TOO_MANY);
        // Any count lower is on: days taken back are not checked.
        typeCount('0');
        expectOn(byKey('days-set'), why('days-set-why'));
    });

    test('where days are not checked, any count the box takes may be set at once', () => {
        loadSwitched({ count: 4, checked: false });
        typeCount(String(MOST_DAYS));
        expectOn(byKey('days-set'), why('days-set-why'));
    });

    test('with no terrain, a higher count is off and says why, and a lower one is on', () => {
        loadSwitched({ count: 4, terrain: '' });
        typeCount('5');
        expectOff(byKey('days-set'), why('days-set-why'), NO_TERRAIN);
        typeCount('3');
        expectOn(byKey('days-set'), why('days-set-why'));
    });

    test('with no terrain and no words for it, a higher count is still off, saying the page\'s own line', () => {
        loadSwitched({ count: 4, terrain: '' });
        delete byKey('days-set').closest('form').dataset.whyNoTerrain;
        typeCount('5');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        typeCount('3');
        expectOn(byKey('days-set'), why('days-set-why'));
    });

    test('a count form missing the terrain it shows is off, saying the page\'s own line', () => {
        loadSwitched({ count: 4 });
        const countForm = byKey('days-set').closest('form');
        countForm.querySelector('input[name="seen_terrain"]').remove();
        typeCount('3');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
    });

    test('a days form carrying a count or a most that is not a whole number is off, saying the page\'s own line', () => {
        loadSwitched({ count: 4 });
        const seenDays = byKey('days-set').closest('form').querySelector('input[name="seen_days"]');
        seenDays.value = 'four';
        typeCount('7');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        seenDays.value = '4';
        typeCount('7');
        expectOn(byKey('days-set'), why('days-set-why'));
        ['lots', '-1', '2.5'].forEach((most) => {
            byKey('days-count').setAttribute('max', most);
            typeCount('7');
            expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        });
    });

    test('a form the page cannot read is off and logged, and the terrain\'s line is still worked out', () => {
        loadSwitched({ count: 4 });
        const errors = jest.spyOn(console, 'error').mockImplementation(() => {});
        const countForm = byKey('days-set').closest('form');
        const fault = new Error('unreadable form');
        // Working out its reason throws; its button is still found.
        const ownQuery = countForm.querySelector.bind(countForm);
        countForm.querySelector = (selector) => {
            if (selector.includes('button')) return ownQuery(selector);
            throw fault;
        };
        heldLine().textContent = 'left over';
        expect(() => expedition.refreshDaysControls(document)).not.toThrow();
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        expect(heldLine().textContent).toBe('');
        expect(errors).toHaveBeenCalledWith(fault);
        errors.mockRestore();
    });

    test('a count box with no most, or a form missing the count it shows, is off, saying the page\'s own line', () => {
        loadSwitched({ count: 4 });
        byKey('days-count').removeAttribute('max');
        typeCount('7');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        byKey('days-count').setAttribute('max', String(MOST_DAYS));
        typeCount('7');
        expectOn(byKey('days-set'), why('days-set-why'));
        byKey('days-set').closest('form').querySelector('input[name="seen_days"]').remove();
        typeCount('8');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
    });

    test('a Set pressed from the keyboard, taken away by its own answer, leaves the focus in its own form', async () => {
        loadSwitched();
        typeCount('7');
        byKey('days-set').focus();
        global.fetch.mockReturnValue(recorded({ days: switchedPanel({ count: 7 }) }, 'Days in the wilderness: 7 (was 4)'));
        document.querySelector('[data-expedition-days-count]').dispatchEvent(
            new Event('submit', { bubbles: true, cancelable: true }),
        );
        await flush();
        await flush();
        expect([byKey('days-set').hidden, byKey('days-set').disabled]).toEqual([true, true]);
        expect(document.activeElement).toBe(byKey('days-count'));
    });

    test('a panel drawn again with a count typed and not sent puts it back, and Set follows it', async () => {
        loadSwitched();
        typeCount('9');
        global.fetch.mockReturnValue(recorded({ days: switchedPanel({ terrain: 'plains' }) }, 'Terrain: plains'));
        // Another form's answer draws the days panel again.
        chooseTerrain('plains');
        await flush();
        await flush();
        expect(byKey('days-count').value).toBe('9');
        expectOn(byKey('days-set'), why('days-set-why'));
    });
});

describe('the encounters panel switches each Add off unless it names something to add (#490, #493)', () => {
    const EMPTY = 'configured: name the beast';
    const UNKNOWN = 'configured: no beast named {name}';
    const COUNT = 'configured: add from 1 to 30';
    const NO_ONE = 'configured: say who';
    const CHECKING = 'configured: checking who that is';
    const NO_BEAST = 'configured: no beast of that kind and difficulty';
    const UNREADABLE = 'configured: this page could not read the picks';
    const ADD_URL_BEAST = '/tarmar/gm/expeditions/4/encounters/add/';
    const ADD_URL_RANDOM = '/tarmar/gm/expeditions/4/encounters/add-random/';
    const ADD_URL_PERSON = '/tarmar/gm/expeditions/4/people/add/';
    const CHECK_URL = '/tarmar/gm/expeditions/4/encounters/person-check/';
    /** How long the person box waits after a key (expedition.js). */
    const CHECK_DELAY_MS = 250;
    const KNOWN = [['Cave Bear', 'cave-bear'], ['Wolf', 'wolf']];
    /** The kinds and difficulties with a beast, as the server sends them:
     *  no hard mammal. */
    const PICKS = [['', ''], ['', 'easy'], ['', 'hard'], ['mammals', ''], ['mammals', 'easy'],
        ['reptiles', ''], ['reptiles', 'hard']];

    /** The panel's three adds, as the server draws them: each by name off,
     *  saying why, until something is written in its name box. */
    function addsPanel() {
        const options = KNOWN.map(([name, slug]) => `<option value="${name}" data-slug="${slug}"></option>`);
        return `${refusal()}
            <datalist id="beast-names">${options.join('')}</datalist>
            <form action="${ADD_URL_BEAST}" data-expedition-action data-expedition-add
                  data-list-only data-why-empty="${EMPTY}" data-why-unknown="${UNKNOWN}" data-why-count="${COUNT}">
                <input type="text" name="beast" list="beast-names" data-focus-key="beast-name" data-expedition-add-name>
                <input type="number" name="count" value="1" min="1" max="30" data-focus-key="beast-count">
                <button type="submit" data-focus-key="beast-add" aria-describedby="beast-add-why" hidden disabled>Add</button>
                <p id="beast-add-why">${EMPTY}</p>
            </form>
            <form action="${ADD_URL_RANDOM}" data-expedition-action data-expedition-add data-why-count="${COUNT}"
                  data-random-picks='${JSON.stringify(PICKS)}' data-why-no-beast="${NO_BEAST}"
                  data-why-unreadable="${UNREADABLE}">
                <select name="category" data-focus-key="random-kind">
                    <option value="">Any</option><option value="mammals">Mammals</option><option value="reptiles">Reptiles</option>
                </select>
                <select name="difficulty" data-focus-key="random-difficulty">
                    <option value="">Any</option><option value="easy">Easy</option><option value="hard">Hard</option>
                </select>
                <input type="number" name="count" value="1" min="1" max="30" data-focus-key="random-count">
                <button type="submit" data-focus-key="random-add" aria-describedby="random-add-why">Add at random</button>
                <p id="random-add-why" hidden></p>
            </form>
            <form action="${ADD_URL_PERSON}" data-expedition-action data-expedition-add
                  data-why-empty="${NO_ONE}" data-why-count="${COUNT}"
                  data-person-check="${CHECK_URL}" data-why-checking="${CHECKING}">
                <input type="text" name="person" data-focus-key="person-calling" data-expedition-add-name>
                <input type="number" name="count" value="1" min="1" max="30" data-focus-key="person-count">
                <button type="submit" data-focus-key="person-add" aria-describedby="person-add-why" hidden disabled>Add</button>
                <p id="person-add-why">${NO_ONE}</p>
            </form>`;
    }

    /** The server's person check: it knows guards and bandits, by any
     *  spacing it reads as one, and no one else. */
    function personCheckAnswer(url) {
        const asked = new URL(url, 'http://test').searchParams.get('person');
        const known = ['guard', 'a scarred bandit'].includes(asked);
        return jsonResponse({ refusal: known ? '' : `configured: no one called ${asked}` });
    }

    /** Fetch answers the person check, and any other request with `other`. */
    function answering(other) {
        global.fetch.mockImplementation((url) => (
            String(url).startsWith(CHECK_URL) ? personCheckAnswer(url) : other()
        ));
    }

    function personChecks() {
        return global.fetch.mock.calls.filter(([url]) => String(url).startsWith(CHECK_URL));
    }

    function loadAdds() {
        loadPage();
        document.querySelector('[data-expedition-panel="encounters"]').innerHTML = addsPanel();
        expedition.refreshEncounterAdds(document);
    }

    function type(key, value) {
        byKey(key).value = value;
        byKey(key).dispatchEvent(new Event('input', { bubbles: true }));
    }

    function choose(key, value) {
        byKey(key).value = value;
        byKey(key).dispatchEvent(new Event('change', { bubbles: true }));
    }

    function expectAdd(button, reason) {
        const line = document.getElementById(byKey(button).getAttribute('aria-describedby'));
        expect([byKey(button).hidden, byKey(button).disabled]).toEqual([Boolean(reason), Boolean(reason)]);
        expect(line.hidden).toBe(!reason);
        expect(line.textContent).toBe(reason);
    }

    /** Let the typing stop, and the check it sends be answered. */
    async function untilChecked() {
        await jest.advanceTimersByTimeAsync(CHECK_DELAY_MS);
        await jest.advanceTimersByTimeAsync(0);
    }

    afterEach(() => {
        jest.useRealTimers();
    });

    test('as drawn, an Add with nothing written is off and says why', () => {
        loadAdds();
        expectAdd('beast-add', EMPTY);
        expectAdd('person-add', NO_ONE);
        expectAdd('random-add', '');
    });

    test('a beast\'s Add is on only for a name from its list, in any case, or its slug, and says the name it lacks', () => {
        loadAdds();
        type('beast-name', '   ');
        expectAdd('beast-add', EMPTY);
        type('beast-name', 'Dragon of the Deep');
        expectAdd('beast-add', 'configured: no beast named Dragon of the Deep');
        type('beast-name', '  cave bear ');
        expectAdd('beast-add', '');
        // The slug as the server takes it, and only as written.
        type('beast-name', 'cave-bear');
        expectAdd('beast-add', '');
        type('beast-name', 'Cave-Bear');
        expectAdd('beast-add', 'configured: no beast named Cave-Bear');
    });

    test('a beast\'s Add stays off for a name its list lacks when the form has no words for it, or the list is gone', () => {
        loadAdds();
        const byName = byKey('beast-add').closest('form');
        delete byName.dataset.whyUnknown;
        type('beast-name', 'Dragon of the Deep');
        expectAdd('beast-add', OFF_WITHOUT_REASON);
        type('beast-name', 'Wolf');
        expectAdd('beast-add', '');
        document.getElementById('beast-names').remove();
        type('beast-name', 'Wolf ');
        expectAdd('beast-add', OFF_WITHOUT_REASON);
    });

    test('at random, Add is off for a kind and a difficulty no beast is both, saying the server\'s words', () => {
        loadAdds();
        choose('random-kind', 'mammals');
        expectAdd('random-add', '');
        choose('random-difficulty', 'hard');
        expectAdd('random-add', NO_BEAST);
        choose('random-kind', 'reptiles');
        expectAdd('random-add', '');
        choose('random-difficulty', 'easy');
        expectAdd('random-add', NO_BEAST);
        choose('random-kind', '');
        expectAdd('random-add', '');
    });

    test('at random, a form whose picks cannot be read is off, saying so, not that no beast matches', () => {
        loadAdds();
        const random = byKey('random-add').closest('form');
        ['not json', '{"mammals": "easy"}', 'null'].forEach((unreadable) => {
            random.dataset.randomPicks = unreadable;
            expedition.refreshEncounterAdds(document);
            expectAdd('random-add', UNREADABLE);
        });
    });

    test('an Add whose form carries no words for why it is off is still off, saying the page\'s own line', async () => {
        jest.useFakeTimers();
        loadAdds();
        const random = byKey('random-add').closest('form');
        delete random.dataset.whyNoBeast;
        delete random.dataset.whyUnreadable;
        random.dataset.randomPicks = 'not json';
        expedition.refreshEncounterAdds(document);
        expectAdd('random-add', OFF_WITHOUT_REASON);
        random.dataset.randomPicks = JSON.stringify(PICKS);
        choose('random-kind', 'mammals');
        choose('random-difficulty', 'hard');
        expectAdd('random-add', OFF_WITHOUT_REASON);
        choose('random-difficulty', '');
        delete random.dataset.whyCount;
        type('random-count', '0');
        expectAdd('random-add', OFF_WITHOUT_REASON);

        const byName = byKey('beast-add').closest('form');
        delete byName.dataset.whyEmpty;
        type('beast-name', '  ');
        expectAdd('beast-add', OFF_WITHOUT_REASON);

        // Waiting for the person check with no words for it: off.
        answering(() => recorded({}));
        delete byKey('person-add').closest('form').dataset.whyChecking;
        type('person-calling', 'guard');
        expectAdd('person-add', OFF_WITHOUT_REASON);
        await untilChecked();
        expectAdd('person-add', '');
    });

    test('an Add count box missing either limit, or with one that is not a whole number, is off, saying the page\'s own line', () => {
        loadAdds();
        type('beast-name', 'Wolf');
        expectAdd('beast-add', '');
        [['min', '1'], ['max', '30']].forEach(([limit, drawn]) => {
            byKey('beast-count').removeAttribute(limit);
            type('beast-count', '2');
            expectAdd('beast-add', OFF_WITHOUT_REASON);
            ['one', '-1', '1.5'].forEach((odd) => {
                byKey('beast-count').setAttribute(limit, odd);
                type('beast-count', '2');
                expectAdd('beast-add', OFF_WITHOUT_REASON);
            });
            byKey('beast-count').setAttribute(limit, drawn);
            type('beast-count', '2');
            expectAdd('beast-add', '');
        });
    });

    test('an Add the page cannot read is off and logged, and the other Adds are still worked out', () => {
        loadAdds();
        const errors = jest.spyOn(console, 'error').mockImplementation(() => {});
        const byName = byKey('beast-add').closest('form');
        const fault = new Error('unreadable form');
        // Working out its reason throws; its button is still found.
        const ownQuery = byName.querySelector.bind(byName);
        byName.querySelector = (selector) => {
            if (selector.includes('button')) return ownQuery(selector);
            throw fault;
        };
        expect(() => expedition.refreshEncounterAdds(document)).not.toThrow();
        expectAdd('beast-add', OFF_WITHOUT_REASON);
        expectAdd('random-add', '');
        expectAdd('person-add', NO_ONE);
        expect(errors).toHaveBeenCalledWith(fault);
        errors.mockRestore();
    });

    test('a name box with no way to check it is off, saying the page\'s own line', () => {
        loadAdds();
        const byName = byKey('beast-add').closest('form');
        delete byName.dataset.listOnly;
        type('beast-name', 'Wolf');
        expectAdd('beast-add', OFF_WITHOUT_REASON);
        const people = byKey('person-add').closest('form');
        delete people.dataset.personCheck;
        type('person-calling', 'guard');
        expectAdd('person-add', OFF_WITHOUT_REASON);
    });

    test('with no words on the form or the page, an Add is still off', () => {
        loadAdds();
        delete document.getElementById('expedition-dashboard').dataset.offWithoutReason;
        const byName = byKey('beast-add').closest('form');
        delete byName.dataset.whyEmpty;
        type('beast-name', '');
        expectAdd('beast-add', ' ');
    });

    test('a person\'s Add waits for the server, then follows its answer for who is written', async () => {
        jest.useFakeTimers();
        loadAdds();
        answering(() => recorded({}));
        type('person-calling', 'a  scarred   bandit');
        expectAdd('person-add', CHECKING);
        await untilChecked();
        // Asked once, as the server reads it: its runs of space made one.
        expect(personChecks()).toHaveLength(1);
        const [url, options] = personChecks()[0];
        expect(url).toBe(`${CHECK_URL}?person=a+scarred+bandit`);
        expect(options.credentials).toBe('same-origin');
        expectAdd('person-add', '');

        type('person-calling', 'xyzzy');
        expectAdd('person-add', CHECKING);
        await untilChecked();
        expectAdd('person-add', 'configured: no one called xyzzy');

        // Someone the server answered for already is not asked about again.
        type('person-calling', 'a scarred bandit');
        expectAdd('person-add', '');
        await untilChecked();
        expect(personChecks()).toHaveLength(2);
    });

    test('a person\'s box asks once the typing stops, not at every key', async () => {
        jest.useFakeTimers();
        loadAdds();
        answering(() => recorded({}));
        ['g', 'gu', 'gua', 'guar', 'guard'].forEach((typed) => type('person-calling', typed));
        await untilChecked();
        expect(personChecks().map(([url]) => url)).toEqual([`${CHECK_URL}?person=guard`]);
        expectAdd('person-add', '');
    });

    test('an answer for who was written before switches nothing for who is written now', async () => {
        jest.useFakeTimers();
        loadAdds();
        let answerGuard;
        global.fetch.mockImplementation((url) => {
            if (String(url).includes('person=guard')) {
                return new Promise((resolve) => { answerGuard = resolve; });
            }
            return personCheckAnswer(url);
        });
        type('person-calling', 'guard');
        await jest.advanceTimersByTimeAsync(CHECK_DELAY_MS);
        type('person-calling', 'xyzzy');
        await untilChecked();
        expectAdd('person-add', 'configured: no one called xyzzy');
        answerGuard(await personCheckAnswer(`${CHECK_URL}?person=guard`));
        await jest.advanceTimersByTimeAsync(0);
        expectAdd('person-add', 'configured: no one called xyzzy');
    });

    test('a check that gets no answer leaves Add off, saying the request failed, and the next key asks again', async () => {
        jest.useFakeTimers();
        loadAdds();
        global.fetch.mockReturnValue(jsonResponse({}, { ok: false, status: 500, statusText: 'Server Error' }));
        type('person-calling', 'guard');
        await untilChecked();
        expectAdd('person-add', REQUEST_FAILED);
        // An answer it cannot read is no answer either.
        global.fetch.mockReturnValue(jsonResponse({ said: 'something else' }));
        type('person-calling', 'guard ');
        expectAdd('person-add', REQUEST_FAILED);
        await untilChecked();
        expectAdd('person-add', REQUEST_FAILED);
        answering(() => recorded({}));
        type('person-calling', ' guard');
        await untilChecked();
        expectAdd('person-add', '');
    });

    test('an Add is off for a count its box does not take', () => {
        loadAdds();
        type('beast-name', 'Wolf');
        ['', '0', '31', '2.5', '-1', 'x'].forEach((typed) => {
            type('beast-count', typed);
            expectAdd('beast-add', COUNT);
        });
        type('beast-count', '30');
        expectAdd('beast-add', '');
    });

    test('an Add sent, its name box drawn empty again, is off and the focus is in its name box', async () => {
        loadAdds();
        type('beast-name', 'Wolf');
        byKey('beast-add').focus();
        global.fetch.mockReturnValue(recorded({ encounters: addsPanel() }, 'Wolf added'));
        byKey('beast-add').closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();
        await flush();
        expectAdd('beast-add', EMPTY);
        expect(document.activeElement).toBe(byKey('beast-name'));
    });

    test('a person typed and not sent is put back when the panel is drawn again, and its Add follows the answer kept', async () => {
        jest.useFakeTimers();
        loadAdds();
        answering(() => recorded({ encounters: addsPanel() }, 'Wolf added'));
        type('person-calling', 'guard');
        await untilChecked();
        expectAdd('person-add', '');
        type('beast-name', 'Wolf');
        byKey('beast-add').closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await jest.advanceTimersByTimeAsync(0);
        await jest.advanceTimersByTimeAsync(0);
        expect(byKey('person-calling').value).toBe('guard');
        expectAdd('person-add', '');
        await untilChecked();
        expect(personChecks()).toHaveLength(1);
    });
});

describe('an answer that comes in the middle of a press is drawn once the press is over (#578)', () => {
    /** The longest any answer waits, over every limit expedition.js sets. */
    const LONGEST_WAIT_MS = 6000;
    const shownDays = () => document.getElementById('expedition-days-count').textContent;
    /** The posts to be answered by the test, by their address. */
    let answers;

    /** One of a press's events; jsdom has no PointerEvent of its own. */
    function pointer(type, target, { buttons = 0, pointerType = 'mouse' } = {}) {
        const event = new MouseEvent(type, { bubbles: true, cancelable: true, buttons });
        Object.defineProperty(event, 'pointerType', { value: pointerType });
        target.dispatchEvent(event);
    }

    const key = (type, target, options = {}) => target.dispatchEvent(
        new KeyboardEvent(type, { key: ' ', bubbles: true, cancelable: true, ...options }),
    );

    const pass = (milliseconds) => jest.advanceTimersByTimeAsync(milliseconds);

    /** Post a member's pools; answerDays(count) answers with the days panel. */
    function ask() {
        form(poolsUrl(7)).dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    }

    async function answerDays(count, readAt, name) {
        answers.shift()({
            ok: true,
            json: () => Promise.resolve({
                success: true, said: `Days: ${count}`, panels: { days: daysPanel(count) }, read_at: readAt, name,
            }),
        });
        await Promise.resolve();
        for (let turn = 0; turn < 10; turn += 1) await Promise.resolve();
    }

    beforeEach(() => {
        jest.useFakeTimers();
        loadPage();
        document.querySelector('[data-expedition-panel="days"]').innerHTML = daysPanel(0);
        answers = [];
        global.fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
    });

    afterEach(() => jest.useRealTimers());

    test('the control pressed is there for the click, which posts what it showed, and then the answer is drawn', async () => {
        ask();
        const more = byKey('days-more');
        pointer('pointerdown', more, { buttons: 1 });
        await answerDays(4);
        expect(more.isConnected).toBe(true);
        expect(statusText()).toBe('');

        pointer('pointerup', more);
        more.click();
        expect(more.isConnected).toBe(true);
        expect(JSON.parse(global.fetch.mock.calls[1][1].body)).toMatchObject({ step: '1', seen_days: '0' });

        await pass(0);
        expect(shownDays()).toBe('4');
        await pass(1);
        expect(statusText()).toBe('Days: 4');
    });

    test('an answer held behind a press does not put its older name over one saved meanwhile', async () => {
        ask();
        const more = byKey('days-more');
        pointer('pointerdown', more, { buttons: 1 });
        await answerDays(4, 10, 'Into the Hills');
        const box = document.getElementById('expedition-name');
        box.value = 'Over the Pass';
        expedition.onFieldSaved('name', 'Over the Pass', {
            success: true, value: 'Over the Pass', name: 'Over the Pass', read_at: 20, panels: { log: 'renamed' },
        });
        pointer('pointerup', more);
        pointer('click', more);
        await pass(LONGEST_WAIT_MS);

        expect(shownDays()).toBe('4');
        expect(document.querySelector('h1').textContent).toBe('Over the Pass');
        expect(box.value).toBe('Over the Pass');
        expect(expedition.fieldBody('name', 'Home').was).toBe('Over the Pass');
    });

    test('answers are drawn in the order they came', async () => {
        ask();
        form(removeUrl(7)).removeAttribute('data-expedition-confirm');
        form(removeUrl(7)).dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        const drawn = [];
        const watcher = new MutationObserver(() => drawn.push(statusText()));
        watcher.observe(document.querySelector('[data-expedition-status]'), { childList: true });
        const more = byKey('days-more');
        pointer('pointerdown', more, { buttons: 1 });
        await answerDays(4, 1);
        await answerDays(5, 2);
        expect(shownDays()).toBe('0');
        pointer('pointerup', more);
        pointer('click', more);
        await pass(LONGEST_WAIT_MS);
        watcher.disconnect();
        expect(shownDays()).toBe('5');
        expect(drawn[drawn.length - 1]).toBe('Days: 5');
    });

    test('a finger\'s click that comes a little after it is lifted is still waited for', async () => {
        ask();
        const more = byKey('days-more');
        pointer('pointerdown', more, { buttons: 1, pointerType: 'touch' });
        await answerDays(4);
        pointer('pointerup', more, { pointerType: 'touch' });
        await pass(100);
        expect(more.isConnected).toBe(true);
        pointer('click', more);
        await pass(0);
        expect(shownDays()).toBe('4');
    });

    test('a second press begun before the first is over holds the answer to its own end', async () => {
        ask();
        const more = byKey('days-more');
        pointer('pointerdown', more, { buttons: 1 });
        await answerDays(4);
        pointer('click', more);
        pointer('pointerdown', more, { buttons: 1 });
        await pass(100);
        expect(more.isConnected).toBe(true);
        pointer('click', more);
        await pass(0);
        expect(shownDays()).toBe('4');
    });

    test('Space down on a button holds an answer as the mouse does', async () => {
        ask();
        const more = byKey('days-more');
        key('keydown', more);
        await answerDays(4);
        expect(more.isConnected).toBe(true);
        key('keyup', more);
        pointer('click', more);
        await pass(0);
        expect(shownDays()).toBe('4');
    });

    test('Space held down does not hold an answer for ever', async () => {
        ask();
        const more = byKey('days-more');
        key('keydown', more);
        await answerDays(4);
        for (let held = 0; held < LONGEST_WAIT_MS; held += 100) {
            key('keydown', more, { repeat: true });
            await pass(100);
        }
        expect(shownDays()).toBe('4');
    });

    test('a release that never comes does not hold an answer for ever', async () => {
        ask();
        pointer('pointerdown', byKey('days-more'), { buttons: 1 });
        await answerDays(4);
        expect(shownDays()).toBe('0');
        await pass(LONGEST_WAIT_MS);
        expect(shownDays()).toBe('4');
    });

    test.each([
        ['a press that becomes a scroll', () => pointer('pointercancel', byKey('days-more'), { pointerType: 'touch' })],
        ['a drag', () => pointer('dragstart', byKey('days-more'))],
        ['a menu opened by it', () => pointer('contextmenu', byKey('days-more'))],
        ['the window left', () => window.dispatchEvent(new Event('blur'))],
        ['a mouse back with no button down', () => pointer('pointermove', document.body)],
    ])('%s ends it at once', async (_, givenUp) => {
        ask();
        pointer('pointerdown', byKey('days-more'), { buttons: 1 });
        await answerDays(4);
        givenUp();
        await pass(0);
        expect(shownDays()).toBe('4');
    });

    test('what does not end it: the mouse moved with its button down, and a box left', async () => {
        ask();
        const more = byKey('days-more');
        byKey('days-count').focus();
        pointer('pointerdown', more, { buttons: 1 });
        await answerDays(4);
        byKey('days-count').blur();
        pointer('pointermove', more, { buttons: 1 });
        await pass(100);
        expect(more.isConnected).toBe(true);
    });

    test('a refusal waits too, and a request that did not get through', async () => {
        ask();
        const more = byKey('days-more');
        pointer('pointerdown', more, { buttons: 1 });
        answers.shift()({ ok: false, status: 400, json: () => Promise.resolve({ error: 'No.' }) });
        await pass(100);
        expect(refusalIn(memberCard(7))).toBeNull();
        pointer('click', more);
        await pass(0);
        expect(refusalIn(memberCard(7))).toBe('No.');
    });

    describe('a form drawn again while it is being sent', () => {
        const NAME_URL = '/tarmar/gm/expeditions/4/encounters/add/';
        const TURN_URL = '/tarmar/gm/expeditions/4/combat/next-turn/';
        const days = () => document.querySelector('[data-expedition-panel="days"]');
        const naming = (extra = '') => `${extra}
            <form action="${NAME_URL}" data-expedition-action>
                <input type="text" name="name" value="" data-focus-key="beast-name" required>
                <button type="submit" data-focus-key="beast-add-now">Add</button>
            </form>`;
        const turning = (turn) => `
            <form action="${TURN_URL}" data-expedition-action>
                <input type="hidden" name="turn" value="${turn}">
                <button type="submit" data-focus-key="next-turn">Next turn</button>
            </form>`;
        const rolling = (roll, mark) => `
            <form action="${ROLL_URL}" data-expedition-action data-expedition-repeatable data-expedition-typed-for="${roll}">
                <input type="hidden" name="key" value="${roll}">
                <input type="hidden" name="shown" value="${mark}">
                <button type="submit" data-focus-key="roll-again">Roll</button>
            </form>`;
        const bodies = (address) => global.fetch.mock.calls
            .filter(([url]) => new URL(url, 'http://localhost').pathname === address)
            .map(([, options]) => JSON.parse(options.body));

        const answer = async (markup) => {
            answers.shift()({ ok: true, json: () => Promise.resolve({ success: true, panels: { days: markup } }) });
            await pass(1);
        };
        const press = (key) => byKey(key).click();

        /** Press a control again across the answer to its first press. */
        async function pressAcrossItsOwn(key, markup, meanwhile = () => {}) {
            press(key);
            await pass(1);
            meanwhile();
            pointer('pointerdown', byKey(key), { buttons: 1 });
            await answer(markup);
            press(key);
            await pass(1);
        }

        test.each([['across a press', true], ['with no press', false]])(
            'stays pending, and its own answer empties its box: another answer %s', async (_, held) => {
                days().innerHTML = naming();
                ask();
                byKey('beast-name').value = 'Wolf';
                if (held) {
                    pointer('pointerdown', byKey('beast-add-now'), { buttons: 1 });
                    await answer(naming('<p>Drawn</p>'));
                    press('beast-add-now');
                    await pass(1);
                } else {
                    press('beast-add-now');
                    await answer(naming('<p>Drawn</p>'));
                }
                expect(days().textContent).toContain('Drawn');
                expect(byKey('beast-name').value).toBe('Wolf');
                press('beast-add-now');
                await pass(1);
                expect(bodies(NAME_URL)).toEqual([{ name: 'Wolf' }]);

                await answer(naming());
                expect(byKey('beast-name').value).toBe('');
                expect(document.querySelector('[data-expedition-pending]')).toBeNull();
            },
        );

        test('a roll pressed again across its answer is thrown again, from what it then shows', async () => {
            days().innerHTML = rolling('save-7', 'a');
            await pressAcrossItsOwn('roll-again', rolling('save-7', 'b'));
            expect(bodies(ROLL_URL)).toEqual([{ key: 'save-7', shown: 'a' }, { key: 'save-7', shown: 'b' }]);
        });

        test('another roll come to stand there is not thrown', async () => {
            days().innerHTML = rolling('save-7', 'a');
            await pressAcrossItsOwn('roll-again', rolling('save-8', 'b'));
            expect(bodies(ROLL_URL)).toHaveLength(1);
        });

        test('Next turn pressed again across its answer begins no turn not seen', async () => {
            days().innerHTML = turning(1);
            await pressAcrossItsOwn('next-turn', turning(2));
            expect(bodies(TURN_URL)).toEqual([{ turn: '1' }]);
        });

        test('any other form pressed again across its answer sends nothing, and what was typed since stays', async () => {
            days().innerHTML = naming();
            byKey('beast-name').value = 'Wolf';
            await pressAcrossItsOwn('beast-add-now', naming(), () => { byKey('beast-name').value = 'Bear'; });
            expect(bodies(NAME_URL)).toEqual([{ name: 'Wolf' }]);
            expect(byKey('beast-name').value).toBe('Bear');
        });

        test('an initiative total typed since stays with the fighter it was typed for', async () => {
            const KAEL = 'member-7';
            const WOLF = 'figure-21';
            days().innerHTML = initiativeFold([[KAEL, 12], [WOLF, 7]]);
            byKey('initiative-fighter').value = WOLF;
            byKey('initiative-total').value = '30';
            await pressAcrossItsOwn('set-initiative', initiativeFold([[KAEL, 12], [WOLF, 30]]), () => {
                byKey('initiative-total').value = '31';
            });
            expect(bodies(INITIATIVE_URL)).toEqual([{ fighter: WOLF, total: '30' }]);
            expect(byKey('initiative-fighter').value).toBe(WOLF);
            expect(byKey('initiative-total').value).toBe('31');
        });

        test('one of another address come to stand there is not pending', async () => {
            const part = (pairing) => `<form action="/pairings/${pairing}/unpair/" data-expedition-action>
                <button type="submit" data-focus-key="part">Part</button></form>`;
            days().innerHTML = part(1);
            ask();
            press('part');
            await answer(part(2));
            press('part');
            await pass(1);
            expect(bodies('/pairings/1/unpair/')).toHaveLength(1);
            expect(bodies('/pairings/2/unpair/')).toHaveLength(1);
        });

        test('a day more pressed again is not sent in a terrain not shown', async () => {
            const more = (count, terrain) => `<form action="${DAYS_URL}" data-expedition-action data-expedition-repeatable>
                <input type="hidden" name="seen_days" value="${count}">
                <input type="hidden" name="seen_terrain" value="${terrain}">
                <button type="submit" data-focus-key="a-day-more">+1 day</button></form>`;
            days().innerHTML = more(0, 'forest');
            await pressAcrossItsOwn('a-day-more', more(1, 'desert'));
            expect(bodies(DAYS_URL)).toHaveLength(1);
        });

        test('Accept all pressed again across its answer takes no roll not seen', async () => {
            const ACCEPT_ALL = '/tarmar/gm/expeditions/4/saves/accept-all/';
            const set = (mark) => `<div>
                <form data-expedition-action data-expedition-gathered action="/x/">
                    <input type="hidden" name="shown" value="${mark}"></form>
                <form action="${ACCEPT_ALL}" data-expedition-action data-expedition-gathers="rolls">
                    <button type="submit" data-focus-key="accept-all">Accept all</button></form></div>`;
            days().innerHTML = set('a');
            await pressAcrossItsOwn('accept-all', set('b'));
            expect(bodies(ACCEPT_ALL)).toEqual([{ rolls: [{ shown: 'a' }] }]);
        });
    });

    describe('a control that asks first', () => {
        const UNDO = '/tarmar/gm/expeditions/4/undo/';
        const asking = (question, off = false) => `
            <form action="${UNDO}" data-expedition-action${question ? ` data-expedition-confirm="${question}"` : ''}>
                <button type="submit" data-focus-key="asks"${off ? ' disabled' : ''}>Do it</button>
            </form>`;
        const days = () => document.querySelector('[data-expedition-panel="days"]');

        /** Press it across an answer that draws its panel with this markup. */
        async function pressAcross(markup) {
            days().innerHTML = asking('Do the old?');
            window.confirmDialog = jest.fn(() => new Promise(() => {}));
            ask();
            pointer('pointerdown', byKey('asks'), { buttons: 1 });
            answers.shift()({ ok: true, json: () => Promise.resolve({ success: true, panels: { days: markup } }) });
            await pass(100);
            byKey('asks').click();
            await pass(LONGEST_WAIT_MS);
            return window.confirmDialog.mock.calls;
        }

        test('asks beside the form drawn anew, what that asks', async () => {
            const [[question, { anchor }], ...others] = await pressAcross(asking('Do the new?'));
            expect(question).toBe('Do the new?');
            expect(anchor).toBe(byKey('asks').form);
            expect(others).toEqual([]);
        });

        test.each([
            ['no longer asks', asking('')],
            ['is off', asking('Do the new?', true)],
            ['is gone', '<p>Nothing to do</p>'],
        ])('asks and posts nothing where it %s', async (_, markup) => {
            expect(await pressAcross(markup)).toEqual([]);
            expect(global.fetch).toHaveBeenCalledTimes(1);
        });
    });

    test('the log a saved name draws waits as well', async () => {
        pointer('pointerdown', byKey('days-more'), { buttons: 1 });
        expedition.onFieldSaved('name', 'New', { value: 'New', panels: { days: daysPanel(4) } });
        expect(shownDays()).toBe('0');
        pointer('click', byKey('days-more'));
        await pass(0);
        expect(shownDays()).toBe('4');
    });
});

describe('a page that is not the dashboard', () => {
    test('loads without a fault and does nothing', async () => {
        document.body.innerHTML = '<main><form data-expedition-action action="/x/"></form></main>';
        jest.resetModules();
        const loaded = require('../expedition.js');
        loaded.paint({ panels: { party: '<p>x</p>' } });
        await loaded.repaintCharacter(7);
        expect(document.body.innerHTML).not.toContain('<p>x</p>');
    });
});
