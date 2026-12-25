/**
 * Unit tests for expedition.js — the adventure dashboard's controls
 * (tarmar-studio #427).
 *
 * The page keeps nothing: a control posts, and the panels the server drew in
 * its answer are put in place. These tests assert the request each control
 * makes; that the answer's markup is what ends up on the page, with what was
 * open still open, the focus given back and the change said aloud; that a
 * refusal lands on the card whose control was refused and stays until it is
 * put away; that the sheet drawer opens, holds the keyboard, closes and
 * hands the focus back; and that the boxes that save themselves (the name,
 * the notes) are handed to autosave.js, whose saved name is written wherever
 * the page shows it.
 */

const { resolvedJsonResponse: jsonResponse, flush } = require('./test-helpers');

const REQUEST_FAILED = 'configured: the request did not get through';
const OFF_WITHOUT_REASON = 'configured: off, and the page could not say why';
const ADD_URL = '/tarmar/gm/expeditions/4/party/add/';

const poolsUrl = (id) => `/tarmar/gm/expeditions/4/party/${id}/pools/`;
const removeUrl = (id) => `/tarmar/gm/expeditions/4/party/${id}/remove/`;
const markDeadUrl = (id) => `/tarmar/gm/expeditions/4/party/${id}/mark-dead/`;
const sheetUrl = (id) => `/tarmar/gm/expeditions/4/sheet/${id}/`;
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
        <form action="${DAYS_URL}" data-expedition-action>
            <input type="hidden" name="step" value="1">
            <input type="hidden" name="seen_days" value="${count}">
            <input type="hidden" name="seen_terrain" value="${SHOWN_TERRAIN}">
            <button type="submit" data-focus-key="days-more"${count >= MOST_DAYS ? ' disabled' : ''}>+1 day</button>
        </form>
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
            <button type="button" data-expedition-sheet="${sheetUrl(id)}" data-focus-key="member-${id}">Member ${id}</button>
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

const PAIR_URL = '/tarmar/gm/expeditions/4/combat/pair/';

/** A fighter's card on the combat panel as the server draws it. */
function fighterCard(ref, name) {
    return `
        <li data-fighter="${ref}">
            <button type="button" data-expedition-pick="${ref}" data-fighter-name="${name}" aria-pressed="false" data-focus-key="pick-${ref}">${name}</button>
        </li>`;
}

/**
 * The combat panel as the server draws it: Kael and Mira on one side, two
 * wolves on the other, and a row for each pairing given.
 * @param {Array<[string, string]>} pairings - attacker and target references
 */
function combatPanel(pairings = []) {
    return `${refusal()}
        <div data-expedition-combat data-picked-words="{name} attacks: choose a target" data-let-go-words="{name} is let go">
            <svg data-expedition-arrows aria-hidden="true"></svg>
            <ul>${fighterCard('member-7', 'Kael')}${fighterCard('member-8', 'Mira')}</ul>
            <ul>${fighterCard('figure-21', 'Wolf')}${fighterCard('figure-22', 'Wolf (2)')}
                <li data-fighter="figure-23"><strong>Nobody's</strong></li></ul>
        </div>
        <form action="${PAIR_URL}" id="expedition-pair-form" data-expedition-action hidden>
            <input type="hidden" name="attacker" value=""><input type="hidden" name="target" value="">
        </form>
        <ul>${pairings.map(([attacker, target], index) => `
            <li class="expedition-exchange" data-pairing-id="${index + 1}" data-attacker="${attacker}" data-target="${target}">${attacker} against ${target}</li>`).join('')}</ul>`;
}

function setUpDom(panel = partyPanel([card(7), card(8), card(9)]), { days = 1, ended = false, monsters = [], combat = null } = {}) {
    document.title = 'Into the Hills';
    document.body.innerHTML = `
        <header id="site-header"><a href="/">Tarmar Studio</a></header>
        <main>
            <nav id="trail" class="breadcrumb"><a href="/tarmar/">Tarmar</a><span aria-current="page">Into the Hills</span></nav>
            <div id="expedition-dashboard" data-request-failed="${REQUEST_FAILED}" data-off-without-reason="${OFF_WITHOUT_REASON}"${ended ? '' : ` data-update-url="${UPDATE_URL}"`}>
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
                    <div data-field="name"><input type="text" id="expedition-name" class="autosave" value="Into the Hills"></div>
                </div>
                <aside id="expedition-sheet-drawer" hidden>
                    <button type="button" data-expedition-drawer-close>Close the sheet</button>
                    <div data-expedition-drawer-body tabindex="-1"></div>
                </aside>
            </div>
        </main>
        <footer id="site-footer"><a href="/source/">Source code</a></footer>`;
}

let expedition;
// init() listens on the document for the drawer's keys, and nothing removes
// a listener, so each is recorded as it is added and removed after the test:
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

    test('says what the change did in the live status, in the log line the server wrote', async () => {
        loadPage();
        expect(statusText()).toBe('');
        global.fetch.mockReturnValue(recorded({}, 'Member 7: set by the Game Master to Fatigue 40/44'));

        await submit(poolsUrl(7));
        await flush();

        expect(statusText()).toBe('Member 7: set by the Game Master to Fatigue 40/44');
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

    test('a control that came back switched off: the first control of its panel has the focus', async () => {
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
        expect(byKey('days-more').disabled).toBe(true);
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
        expedition.paintPanels({ log: logPanel(4) });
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

    test('a press on a combat row from a page gone stale draws its panels again and is said on the combat panel', async () => {
        const row = (saves) => `${refusal()}
            <ul><li class="expedition-exchange" data-pairing-id="1" data-expedition-error-scope>
                ${refusal()}
                <form action="/tarmar/gm/expeditions/4/combat/save/" data-expedition-action>
                    <input type="hidden" name="fighter" value="figure-21">
                    <input type="hidden" name="turn" value="0">
                    <input type="hidden" name="saves" value="${saves}">
                    <button type="submit" data-focus-key="save-1-figure-21">Roll survival save</button>
                </form>
            </li></ul>`;
        loadPage(undefined, { combat: row(0) });
        global.fetch.mockReturnValue(jsonResponse(
            { success: false, error: 'a save has been rolled since', panels: { combat: row(1) } },
            { ok: false, status: 409 },
        ));

        byKey('save-1-figure-21').closest('form')
            .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flush();
        await flush();

        const combat = document.querySelector('[data-expedition-panel="combat"]');
        expect(JSON.parse(global.fetch.mock.calls[0][1].body))
            .toEqual({ fighter: 'figure-21', turn: '0', saves: '0' });
        // Drawn again, the button says the save the page has now seen.
        expect(combat.querySelector('input[name="saves"]').value).toBe('1');
        expect(refusalIn(combat)).toBe('a save has been rolled since');
        expect(refusalIn(combat.querySelector('.expedition-exchange'))).toBeNull();
    });

    test('a focus in a box no change draws again stays there, whatever is drawn', () => {
        loadPage();
        const notes = document.getElementById('expedition-notes');
        notes.focus();

        expedition.paintPanels({
            party: partyPanel([card(7)]),
            log: '<p>one line</p>',
            days: daysPanel(3),
        });

        expect(document.activeElement).toBe(notes);
    });

    test('a focus in a panel that was not drawn again is left where it was', () => {
        loadPage();
        byKey('pools-8').focus();
        const held = document.activeElement;

        // A rename's answer draws the log alone.
        expedition.paintPanels({ log: '<p>Renamed</p>' });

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
        expedition.paintPanels({ log: '<p>one line</p>' });

        expect(dismiss.isConnected).toBe(true);
        expect(document.activeElement).toBe(dismiss);
        expect(document.activeElement).not.toBe(byKey('member-8'));
    });

    test('a focus that was nowhere in a panel is left where it was', () => {
        loadPage();
        const elsewhere = document.querySelector('#site-header a');
        elsewhere.focus();

        expedition.paintPanels({ party: partyPanel([card(7)]) });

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

    test('a no posts nothing', async () => {
        loadPage();
        window.confirmDialog = jest.fn(() => Promise.resolve(false));

        await submit(removeUrl(7));

        expect(global.fetch).not.toHaveBeenCalled();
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

describe('the sheet drawer', () => {
    const SHEET = '<article class="gm-sheet"><a href="/tarmar/characters/7/" id="sheet-name">Member 7</a><a href="#last" id="sheet-last">Last</a></article>';

    function sheetResponse(markup, ok = true) {
        return Promise.resolve({ ok, statusText: ok ? 'OK' : 'Not Found', text: () => Promise.resolve(markup) });
    }

    const drawer = () => document.getElementById('expedition-sheet-drawer');
    const drawerBody = () => drawer().querySelector('[data-expedition-drawer-body]');
    const closeButton = () => drawer().querySelector('[data-expedition-drawer-close]');
    const key = (name, options = {}) => new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true, ...options });

    async function opened(id = 7) {
        global.fetch.mockReturnValue(sheetResponse(SHEET));
        await expedition.openSheet(byKey(`member-${id}`));
    }

    test('a name opens that member\'s sheet, fetched from the server', async () => {
        loadPage();
        global.fetch.mockReturnValue(sheetResponse(SHEET));

        byKey('member-7').click();
        await flush();

        expect(global.fetch).toHaveBeenCalledWith(sheetUrl(7), { credentials: 'same-origin' });
        expect(drawer().hidden).toBe(false);
        expect(drawerBody().innerHTML).toContain('Member 7');
        expect(document.activeElement).toBe(closeButton());
    });

    test('it stays open until closed, and closing hands the focus back to the name', async () => {
        loadPage();
        await opened(8);
        await flush();
        expect(drawer().hidden).toBe(false);

        closeButton().click();

        expect(drawer().hidden).toBe(true);
        expect(drawerBody().innerHTML).toBe('');
        expect(document.activeElement).toBe(byKey('member-8'));
    });

    test('Escape closes it from anywhere on the page, and does nothing when it is shut', async () => {
        loadPage();
        document.dispatchEvent(key('Escape'));
        expect(drawer().hidden).toBe(true);

        await opened();
        // The focus has wandered out of the drawer and out of the dashboard.
        document.querySelector('#site-footer a').focus();
        document.querySelector('#site-footer a').dispatchEvent(key('Escape'));

        expect(drawer().hidden).toBe(true);
        expect(document.activeElement).toBe(byKey('member-7'));
    });

    /** Open the drawer as a phone draws it: over the whole screen. */
    async function openedOverThePage(id = 7) {
        Object.defineProperty(document.documentElement, 'clientWidth', { value: 390, configurable: true });
        drawer().getBoundingClientRect = () => ({ width: 390 });
        await opened(id);
    }

    /** Open the drawer as a desktop draws it: beside the page. */
    async function openedBesideThePage(id = 7) {
        Object.defineProperty(document.documentElement, 'clientWidth', { value: 1440, configurable: true });
        drawer().getBoundingClientRect = () => ({ width: 448 });
        await opened(id);
    }

    test('covering the screen, Tab stays inside it: past the last control to the first, and back', async () => {
        loadPage();
        await openedOverThePage();
        const last = document.getElementById('sheet-last');

        last.focus();
        const forward = key('Tab');
        last.dispatchEvent(forward);
        expect(forward.defaultPrevented).toBe(true);
        expect(document.activeElement).toBe(closeButton());

        const backward = key('Tab', { shiftKey: true });
        closeButton().dispatchEvent(backward);
        expect(backward.defaultPrevented).toBe(true);
        expect(document.activeElement).toBe(last);

        // Between its controls Tab is the browser's own.
        closeButton().focus();
        const between = key('Tab');
        closeButton().dispatchEvent(between);
        expect(between.defaultPrevented).toBe(false);
    });

    test('a value a form carries is not a control: Tab turns at the last thing that can be pressed', async () => {
        loadPage();
        Object.defineProperty(document.documentElement, 'clientWidth', { value: 390, configurable: true });
        drawer().getBoundingClientRect = () => ({ width: 390 });
        global.fetch.mockReturnValue(sheetResponse(
            `${SHEET}<form><input type="hidden" name="token" value="x" id="sheet-carried"></form>`,
        ));
        await expedition.openSheet(byKey('member-7'));
        const last = document.getElementById('sheet-last');

        last.focus();
        const forward = key('Tab');
        last.dispatchEvent(forward);
        expect(forward.defaultPrevented).toBe(true);
        expect(document.activeElement).toBe(closeButton());

        const backward = key('Tab', { shiftKey: true });
        closeButton().dispatchEvent(backward);
        expect(document.activeElement).toBe(last);
    });

    test('beside the page, Tab is the browser\'s own: the page is still in reach', async () => {
        loadPage();
        await openedBesideThePage();
        const last = document.getElementById('sheet-last');
        const outside = document.querySelector('#site-header a');

        for (const [from, options] of [
            [last, {}],
            [closeButton(), { shiftKey: true }],
            [outside, {}],
            [outside, { shiftKey: true }],
        ]) {
            from.focus();
            const event = key('Tab', options);
            from.dispatchEvent(event);
            expect(event.defaultPrevented).toBe(false);
            expect(document.activeElement).toBe(from);
        }
        // Escape still closes it, from anywhere.
        outside.dispatchEvent(key('Escape'));
        expect(drawer().hidden).toBe(true);
    });

    test('opened beside the page after covering it, it lets Tab go again', async () => {
        loadPage();
        await openedOverThePage();
        expedition.closeSheet();
        await openedBesideThePage();
        const last = document.getElementById('sheet-last');
        last.focus();

        const event = key('Tab');
        last.dispatchEvent(event);

        expect(event.defaultPrevented).toBe(false);
    });

    test('covering the screen, a Tab from outside it comes into it', async () => {
        loadPage();
        await openedOverThePage();
        const outside = document.querySelector('#site-header a');
        outside.focus();

        outside.dispatchEvent(key('Tab'));
        expect(document.activeElement).toBe(closeButton());

        outside.focus();
        outside.dispatchEvent(key('Tab', { shiftKey: true }));
        expect(document.activeElement).toBe(document.getElementById('sheet-last'));
    });

    test('shut, it leaves Tab alone', () => {
        loadPage();
        const event = key('Tab');
        document.dispatchEvent(event);
        expect(event.defaultPrevented).toBe(false);
    });

    test('covering the whole screen, it makes the page behind it inert until it is closed', async () => {
        loadPage();
        Object.defineProperty(document.documentElement, 'clientWidth', { value: 390, configurable: true });
        drawer().getBoundingClientRect = () => ({ width: 390 });

        await opened();

        const behind = ['site-header', 'site-footer', 'trail', 'grid'].map((id) => document.getElementById(id));
        behind.forEach((element) => expect(element.inert).toBe(true));
        expect(drawer().inert).toBeFalsy();
        expect(document.getElementById('expedition-dashboard').inert).toBeFalsy();

        expedition.closeSheet();

        behind.forEach((element) => expect(element.inert).toBe(false));
    });

    test('beside the page, on a wide screen, it leaves the page alone', async () => {
        loadPage();
        Object.defineProperty(document.documentElement, 'clientWidth', { value: 1440, configurable: true });
        drawer().getBoundingClientRect = () => ({ width: 448 });

        await opened();

        expect(document.getElementById('grid').inert).toBeFalsy();
        expect(document.getElementById('site-header').inert).toBeFalsy();
    });

    test('a sheet that cannot be fetched says so on that member\'s card and opens nothing', async () => {
        loadPage();
        global.fetch.mockReturnValue(sheetResponse('', false));

        const shown = await expedition.openSheet(byKey('member-9'));

        expect(shown).toBe(false);
        expect(drawer().hidden).toBe(true);
        expect(refusalIn(memberCard(9))).toBe(REQUEST_FAILED);
        expect(refusalIn(panelElement())).toBeNull();
    });

    test('closing still finds the name when its card was drawn again meanwhile', async () => {
        loadPage();
        await opened();
        expedition.paintPanels({ party: partyPanel([card(7, { fatigue: '12/44' })]) });

        expedition.closeSheet();

        expect(document.activeElement).toBe(byKey('member-7'));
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

        expedition.paintPanels({ monsters: monstersPanel([encounterGroup(4, [31]), encounterGroup(3, [21])]) });

        expect(encounter(3).open).toBe(false);
        expect(encounter(4).open).toBe(true);
    });

    test('a figure\'s controls stay as they were: open ones open, the rest shut', () => {
        loadPage(undefined, { monsters: [encounterGroup(3, [21, 22])] });
        figure(21).querySelector('details').open = true;

        expedition.paintPanels({ monsters: monstersPanel([encounterGroup(3, [21, 22])]) });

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

describe('the combat panel', () => {
    const pickButton = (ref) => document.querySelector(`[data-expedition-pick="${ref}"]`);
    const pressed = () => Array.from(document.querySelectorAll('[data-expedition-pick][aria-pressed="true"]'))
        .map((button) => button.dataset.expeditionPick);
    const arrows = () => document.querySelectorAll('[data-expedition-arrows] line');
    const paired = (pairings) => recorded({ combat: combatPanel(pairings) }, '');

    function click(ref) {
        pickButton(ref).focus();
        pickButton(ref).dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
        return flush();
    }

    /** Give each fighter's card a place on the screen, which jsdom does not. */
    function placeCards(places) {
        document.querySelector('[data-expedition-combat]').getBoundingClientRect = () => (
            { left: 100, top: 50, width: 600, height: 300 }
        );
        Object.entries(places).forEach(([ref, [left, top]]) => {
            document.querySelector(`[data-fighter="${ref}"]`).getBoundingClientRect = () => (
                { left, top, width: 200, height: 40 }
            );
        });
    }

    test('one press chooses an attacker and says so, and a second on another fighter sets them against each other', async () => {
        loadPage(undefined, { combat: combatPanel() });
        global.fetch.mockReturnValue(paired([['member-7', 'figure-21']]));

        await click('member-7');
        expect(pressed()).toEqual(['member-7']);
        expect(statusText()).toBe('Kael attacks: choose a target');
        expect(global.fetch).not.toHaveBeenCalled();

        await click('figure-21');
        await flush();
        const [url, options] = global.fetch.mock.calls[0];
        expect(url).toContain(PAIR_URL);
        expect(JSON.parse(options.body)).toEqual({ attacker: 'member-7', target: 'figure-21' });
        // The panel is the server's again: nobody is chosen, the pairing is
        // listed, and the keyboard is on the fighter last pressed.
        expect(pressed()).toEqual([]);
        expect(document.querySelectorAll('.expedition-exchange')).toHaveLength(1);
        expect(document.activeElement).toBe(pickButton('figure-21'));
    });

    test('a second press on the same fighter lets go, and so does Escape', async () => {
        loadPage(undefined, { combat: combatPanel() });

        await click('member-7');
        await click('member-7');
        expect(pressed()).toEqual([]);

        await click('figure-22');
        expect(pressed()).toEqual(['figure-22']);
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        expect(pressed()).toEqual([]);
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('letting go is said in the live status, in the page\'s own words, by Escape and by a second press', async () => {
        loadPage(undefined, { combat: combatPanel() });

        await click('figure-22');
        await flush();
        expect(statusText()).toBe('Wolf (2) attacks: choose a target');
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        await flush();
        expect(statusText()).toBe('Wolf (2) is let go');

        await click('member-7');
        await flush();
        expect(statusText()).toBe('Kael attacks: choose a target');
        await click('member-7');
        await flush();
        expect(statusText()).toBe('Kael is let go');

        // With nobody chosen, Escape says nothing new.
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        await flush();
        expect(statusText()).toBe('Kael is let go');
    });

    test('a target chosen is not said to be let go: the server\'s answer is what is said', async () => {
        loadPage(undefined, { combat: combatPanel() });
        global.fetch.mockReturnValue(paired([['member-7', 'figure-21']]));

        await click('member-7');
        await click('figure-21');
        await flush();

        expect(statusText()).not.toContain('let go');
    });

    test('anyone may be set against anyone: a monster against a member', async () => {
        loadPage(undefined, { combat: combatPanel() });
        global.fetch.mockReturnValue(paired([['figure-21', 'member-8']]));

        await click('figure-21');
        await click('member-8');
        await flush();

        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({ attacker: 'figure-21', target: 'member-8' });
    });

    test('a refusal is said on the panel and nobody stays chosen', async () => {
        loadPage(undefined, { combat: combatPanel([['member-7', 'figure-21']]) });
        global.fetch.mockReturnValue(jsonResponse({ error: 'Kael is set against Wolf already' }, 400));

        await click('member-7');
        await click('figure-21');
        await flush();

        expect(refusalIn(document.querySelector('[data-expedition-panel="combat"]')))
            .toBe('Kael is set against Wolf already');
        expect(pressed()).toEqual([]);
    });

    test('a drag from one fighter dropped on another\'s card sets the first against the second', async () => {
        loadPage(undefined, { combat: combatPanel() });
        global.fetch.mockReturnValue(paired([['member-8', 'figure-22']]));
        const page = document.getElementById('expedition-dashboard');
        const target = document.querySelector('[data-fighter="figure-22"]');
        document.elementFromPoint = jest.fn(() => target);

        pickButton('member-8').dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 10, clientY: 10 }));
        await expedition.endDrag(page, { clientX: 310, clientY: 60 });
        await flush();

        expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({ attacker: 'member-8', target: 'figure-22' });
    });

    test('a press that hardly moved, a drop on nobody and a drop on oneself pair no one', async () => {
        loadPage(undefined, { combat: combatPanel() });
        const page = document.getElementById('expedition-dashboard');
        const down = (ref) => pickButton(ref).dispatchEvent(
            new MouseEvent('pointerdown', { bubbles: true, clientX: 10, clientY: 10 }),
        );

        document.elementFromPoint = jest.fn(() => document.querySelector('[data-fighter="figure-22"]'));
        down('member-8');
        expect(await expedition.endDrag(page, { clientX: 12, clientY: 13 })).toBe(false);

        // A card with nobody to pair: its fighter cannot be seated.
        document.elementFromPoint = jest.fn(() => document.querySelector('[data-fighter="figure-23"]'));
        down('member-8');
        expect(await expedition.endDrag(page, { clientX: 310, clientY: 60 })).toBe(false);

        document.elementFromPoint = jest.fn(() => document.querySelector('[data-fighter="member-8"]'));
        down('member-8');
        expect(await expedition.endDrag(page, { clientX: 310, clientY: 60 })).toBe(false);

        document.elementFromPoint = jest.fn(() => null);
        down('member-8');
        expect(await expedition.endDrag(page, { clientX: 310, clientY: 60 })).toBe(false);
        // With no press held, the end of a drag is nothing.
        expect(await expedition.endDrag(page, { clientX: 310, clientY: 60 })).toBe(false);
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('an arrow runs from the edge of one card to the edge of the other', () => {
        loadPage(undefined, { combat: combatPanel() });
        const left = { left: 0, top: 0, width: 200, height: 40 };
        const right = { left: 400, top: 0, width: 200, height: 40 };

        expect(expedition.arrowGeometry(left, right)).toEqual({ x1: 200, y1: 20, x2: 400, y2: 20 });
        expect(expedition.arrowGeometry(right, left)).toEqual({ x1: 400, y1: 20, x2: 200, y2: 20 });
        // One above the other: from the bottom edge to the top edge.
        const below = { left: 0, top: 100, width: 200, height: 40 };
        expect(expedition.arrowGeometry(left, below)).toEqual({ x1: 100, y1: 40, x2: 100, y2: 100 });
        // Moved to the right of its own direction, so the arrow back does not
        // lie on it: going right that is down the screen, going left, up.
        expect(expedition.arrowGeometry(left, right, 6)).toEqual({ x1: 200, y1: 26, x2: 400, y2: 26 });
        expect(expedition.arrowGeometry(right, left, 6)).toEqual({ x1: 400, y1: 14, x2: 200, y2: 14 });
        // A card on top of itself has no direction, and still an arrow of no length.
        expect(expedition.arrowGeometry(left, left)).toEqual({ x1: 100, y1: 20, x2: 100, y2: 20 });
    });

    test('an arrow leaves a card by its nearer edge towards a card aslant', () => {
        loadPage(undefined, { combat: combatPanel() });
        const box = { left: 0, top: 0, width: 200, height: 40 };

        // Steeply down: out through the bottom, short of the corner.
        expect(expedition.edgePoint(box, { x: 120, y: 220 })).toEqual({ x: 102, y: 40 });
        // Nearly level: out through the side.
        expect(expedition.edgePoint(box, { x: 500, y: 30 })).toEqual({ x: 200, y: 22.5 });
    });

    test('an arrow\'s head points where the arrow ends', () => {
        loadPage(undefined, { combat: combatPanel() });

        expect(expedition.arrowHeadPath({ x1: 0, y1: 0, x2: 100, y2: 0 })).toBe('M 100 0 L 90 4 L 90 -4 Z');
    });

    test('an arrow is drawn for each pairing listed, between the cards as they lie', () => {
        loadPage(undefined, { combat: combatPanel([['member-7', 'figure-21'], ['figure-21', 'member-7']]) });
        placeCards({ 'member-7': [100, 50], 'figure-21': [500, 50] });

        expedition.drawArrows(document.getElementById('expedition-dashboard'));

        // Measured from the panel's own corner, each to the right of its way.
        const [there, back] = Array.from(arrows()).map((line) => (
            ['x1', 'y1', 'x2', 'y2'].map((name) => Number(line.getAttribute(name)))
        ));
        expect(there).toEqual([200, 26, 400, 26]);
        expect(back).toEqual([400, 14, 200, 14]);
        expect(document.querySelectorAll('[data-expedition-arrows] path')).toHaveLength(2);
    });

    test('the arrows are drawn again when the panel is, and none for a fighter who is not on it', async () => {
        loadPage(undefined, { combat: combatPanel() });
        expect(arrows()).toHaveLength(0);
        global.fetch.mockReturnValue(paired([['member-7', 'figure-21'], ['member-8', 'figure-99']]));

        await click('member-7');
        await click('figure-21');
        await flush();

        expect(arrows()).toHaveLength(1);
        expect(arrows()[0].getAttribute('data-arrow')).toBe('1');
    });

    test('where the stylesheet hides the arrows, none is drawn', () => {
        loadPage(undefined, { combat: combatPanel([['member-7', 'figure-21']]) });
        const page = document.getElementById('expedition-dashboard');
        expedition.drawArrows(page);
        expect(arrows()).toHaveLength(1);

        document.querySelector('[data-expedition-arrows]').style.display = 'none';
        expedition.drawArrows(page);

        expect(arrows()).toHaveLength(0);
    });

    test('a page with no combat panel draws nothing and pairs no one', async () => {
        loadPage();
        const page = document.getElementById('expedition-dashboard');

        expedition.drawArrows(page);
        expect(await expedition.pair('member-7', 'figure-21')).toBe(false);
        expect(global.fetch).not.toHaveBeenCalled();
    });
});

describe('what a press did', () => {
    const RESOLVE_ALL_URL = '/tarmar/gm/expeditions/4/combat/resolve-all/';
    /** The combat panel with Resolve every monster's attack and the place
     *  under it where what a press did is shown, hidden as the server draws it. */
    const withOutcome = () => `${combatPanel()}
        <form method="post" action="${RESOLVE_ALL_URL}" data-expedition-action>
            <button type="submit" id="expedition-resolve-all" data-focus-key="resolve-all">Resolve every monster's attack</button>
        </form>
        <div class="expedition-outcome" data-expedition-outcome="resolve-all" hidden>
            <p data-expedition-outcome-text></p>
            <button type="button" data-expedition-outcome-dismiss aria-label="Dismiss">x</button>
        </div>`;
    const outcome = () => document.querySelector('[data-expedition-outcome="resolve-all"]');
    const answered = (outcomes, said = '2 resolved') => jsonResponse(
        { success: true, said, panels: { combat: withOutcome() }, outcomes },
    );

    test('is shown under its control, as well as said, and stays', async () => {
        loadPage(undefined, { combat: withOutcome() });
        expect(outcome().hidden).toBe(true);
        global.fetch.mockReturnValue(answered({ 'resolve-all': '2 resolved' }));

        await submit(RESOLVE_ALL_URL);
        await flush();

        expect(outcome().hidden).toBe(false);
        expect(outcome().textContent).toContain('2 resolved');
        expect(statusText()).toBe('2 resolved');
    });

    test('is put away by its own button, and the focus stays in the panel', async () => {
        loadPage(undefined, { combat: withOutcome() });
        global.fetch.mockReturnValue(answered({ 'resolve-all': '2 resolved' }));
        await submit(RESOLVE_ALL_URL);

        outcome().querySelector('[data-expedition-outcome-dismiss]').click();

        expect(outcome().hidden).toBe(true);
        expect(outcome().querySelector('[data-expedition-outcome-text]').textContent).toBe('');
        expect(document.activeElement.closest('[data-expedition-panel="combat"]')).not.toBeNull();
    });

    test('is gone once its panel is drawn again by another change', async () => {
        loadPage(undefined, { combat: withOutcome() });
        global.fetch.mockReturnValueOnce(answered({ 'resolve-all': '2 resolved' }));
        await submit(RESOLVE_ALL_URL);
        global.fetch.mockReturnValue(answered(undefined, ''));

        await submit(RESOLVE_ALL_URL);

        expect(outcome().hidden).toBe(true);
    });

    test('is put away when a later press of the panel is refused', async () => {
        loadPage(undefined, { combat: withOutcome() });
        global.fetch.mockReturnValueOnce(answered({ 'resolve-all': '3 resolved' }));
        await submit(RESOLVE_ALL_URL);
        expect(outcome().hidden).toBe(false);
        global.fetch.mockReturnValue(jsonResponse(
            { error: 'Nothing to resolve' }, { ok: false, status: 400, statusText: 'Bad Request' },
        ));

        await submit(RESOLVE_ALL_URL);
        await flush();

        const combat = document.querySelector('[data-expedition-panel="combat"]');
        expect(refusalIn(combat)).toBe('Nothing to resolve');
        expect(outcome().hidden).toBe(true);
        expect(outcome().textContent).not.toContain('3 resolved');
    });

    test('an outcome with no place on the page shows nothing and stops nothing', async () => {
        loadPage(undefined, { combat: withOutcome() });
        global.fetch.mockReturnValue(answered({ elsewhere: 'lost' }, 'said all the same'));

        await submit(RESOLVE_ALL_URL);
        await flush();

        expect(outcome().hidden).toBe(true);
        expect(document.body.textContent).not.toContain('lost');
        expect(statusText()).toBe('said all the same');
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

        expedition.onFieldSaved('name', '  Over the Pass ', { success: true, value: 'Over the Pass' });

        expect(document.querySelector('h1').textContent).toBe('Over the Pass');
        expect(document.querySelector('.breadcrumb [aria-current="page"]').textContent).toBe('Over the Pass');
        expect(document.title).toBe('Over the Pass');
        // The other steps of the trail are not the expedition's.
        expect(document.querySelector('.breadcrumb a').textContent).toBe('Tarmar');
    });

    test('a name is written as text, never as markup', () => {
        loadPage();

        expedition.onFieldSaved('name', 'x', { success: true, value: '<img src=x onerror=alert(1)>' });

        expect(document.querySelector('h1').textContent).toBe('<img src=x onerror=alert(1)>');
        expect(document.querySelector('h1 img')).toBeNull();
    });

    test('a character\'s name in an open sheet is not the expedition\'s to repaint', async () => {
        loadPage();
        global.fetch.mockReturnValue(Promise.resolve({
            ok: true,
            status: 200,
            text: () => Promise.resolve('<h3><span data-name-chrome>Kael</span> died</h3>'),
        }));
        await expedition.openSheet(byKey('member-7'));
        expect(document.querySelector('[data-name-chrome]').textContent).toBe('Kael');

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
        expect(document.querySelectorAll('.expedition-exchange')).toHaveLength(1);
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

describe('the days panel switches its Set buttons off unless pressing them is a valid choice (#490)', () => {
    const SAME = 'configured: the count is that already';
    const INVALID = 'configured: a whole number from 0 to 9999';
    const NO_TERRAIN = 'configured: no day until a terrain is set';
    const TERRAIN_SAME = 'configured: in the forest already';
    const CHOOSE = 'configured: choose a terrain';
    const TOO_MANY = 'configured: no more than 30 days at once while each is checked';
    const MOST_ADDED = 30;

    /** The days panel's two Set forms as the server draws them: each button
     *  off, its reason beside it, and the reasons on the form. */
    function switchedPanel({ count = 4, terrain = 'forest', checked = true } = {}) {
        const tooMany = terrain && checked ? ` data-most-added="${MOST_ADDED}" data-why-too-many="${TOO_MANY}"` : '';
        return `${refusal()}
            <form action="${DAYS_URL}" data-expedition-action data-expedition-days-count
                  data-why-same="${SAME}" data-why-invalid="${INVALID}" data-why-no-terrain="${terrain ? '' : NO_TERRAIN}"${tooMany}>
                <input type="hidden" name="seen_days" value="${count}">
                <input type="hidden" name="seen_terrain" value="${terrain}">
                <input type="number" name="days" value="${count}" max="${MOST_DAYS}" data-focus-key="days-count">
                <button type="submit" data-focus-key="days-set" aria-describedby="days-set-why" disabled>Set</button>
                <p id="days-set-why">${SAME}</p>
            </form>
            <form action="${DAYS_URL}" data-expedition-action data-expedition-days-terrain
                  data-why-same="${terrain ? TERRAIN_SAME : ''}" data-why-choose="${CHOOSE}">
                <input type="hidden" name="seen_terrain" value="${terrain}">
                <select name="terrain" data-focus-key="days-terrain">
                    ${terrain ? '' : '<option value="" selected></option>'}
                    <option value="plains">Plains</option>
                    <option value="forest"${terrain === 'forest' ? ' selected' : ''}>Forest</option>
                </select>
                <button type="submit" data-focus-key="days-terrain-set" aria-describedby="days-terrain-why" disabled>Set terrain</button>
                <p id="days-terrain-why">${terrain ? TERRAIN_SAME : CHOOSE}</p>
            </form>`;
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

    function chooseTerrain(value) {
        byKey('days-terrain').value = value;
        byKey('days-terrain').dispatchEvent(new Event('change', { bubbles: true }));
    }

    function expectOff(button, line, reason) {
        expect(button.disabled).toBe(true);
        expect(line.hidden).toBe(false);
        expect(line.textContent).toBe(reason);
    }

    function expectOn(button, line) {
        expect(button.disabled).toBe(false);
        expect(line.hidden).toBe(true);
        expect(line.textContent).toBe('');
    }

    test('as drawn, both are off and say why: the box holds the count and the list the terrain', () => {
        loadSwitched();
        expectOff(byKey('days-set'), why('days-set-why'), SAME);
        expectOff(byKey('days-terrain-set'), why('days-terrain-why'), TERRAIN_SAME);
    });

    test('a form that carries no words for why a Set is off keeps it off, saying the page\'s own line', () => {
        loadSwitched();
        const countForm = byKey('days-set').closest('form');
        const terrainForm = byKey('days-terrain-set').closest('form');
        delete countForm.dataset.whyInvalid;
        typeCount('x');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        delete countForm.dataset.whySame;
        typeCount('4');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        delete countForm.dataset.whyTooMany;
        typeCount(String(4 + MOST_ADDED + 1));
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        delete terrainForm.dataset.whySame;
        chooseTerrain('forest');
        expectOff(byKey('days-terrain-set'), why('days-terrain-why'), OFF_WITHOUT_REASON);
    });

    test('with no terrain chosen and no words for it, Set terrain stays off, saying the page\'s own line', () => {
        loadSwitched({ terrain: '' });
        delete byKey('days-terrain-set').closest('form').dataset.whyChoose;
        chooseTerrain('');
        expectOff(byKey('days-terrain-set'), why('days-terrain-why'), OFF_WITHOUT_REASON);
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
        expectOff(byKey('days-terrain-set'), why('days-terrain-why'), CHOOSE);
        chooseTerrain('plains');
        expectOn(byKey('days-terrain-set'), why('days-terrain-why'));
    });

    test('with no terrain and no words for it, a higher count is still off, saying the page\'s own line', () => {
        loadSwitched({ count: 4, terrain: '' });
        delete byKey('days-set').closest('form').dataset.whyNoTerrain;
        typeCount('5');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        typeCount('3');
        expectOn(byKey('days-set'), why('days-set-why'));
    });

    test('a days form missing the terrain it shows, or its list, is off, saying the page\'s own line', () => {
        loadSwitched({ count: 4 });
        const countForm = byKey('days-set').closest('form');
        countForm.querySelector('input[name="seen_terrain"]').remove();
        typeCount('3');
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        const terrainForm = byKey('days-terrain-set').closest('form');
        chooseTerrain('plains');
        expectOn(byKey('days-terrain-set'), why('days-terrain-why'));
        terrainForm.querySelector('input[name="seen_terrain"]').remove();
        chooseTerrain('plains');
        expectOff(byKey('days-terrain-set'), why('days-terrain-why'), OFF_WITHOUT_REASON);
    });

    test('a terrain form missing its list is off, saying the page\'s own line, and does not throw', () => {
        loadSwitched({ count: 4 });
        byKey('days-terrain').remove();
        expect(() => expedition.refreshDaysControls(document)).not.toThrow();
        expectOff(byKey('days-terrain-set'), why('days-terrain-why'), OFF_WITHOUT_REASON);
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

    test('a form the page cannot read is off and logged, and the others are still worked out', () => {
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
        chooseTerrain('plains');
        expect(() => expedition.refreshDaysControls(document)).not.toThrow();
        expectOff(byKey('days-set'), why('days-set-why'), OFF_WITHOUT_REASON);
        expectOn(byKey('days-terrain-set'), why('days-terrain-why'));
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

    test('Set terrain comes on for another terrain, and goes off again for the one set', () => {
        loadSwitched();
        chooseTerrain('plains');
        expectOn(byKey('days-terrain-set'), why('days-terrain-why'));
        chooseTerrain('forest');
        expectOff(byKey('days-terrain-set'), why('days-terrain-why'), TERRAIN_SAME);
    });

    test('a Set pressed from the keyboard, switched off by its own answer, leaves the focus in its own form', async () => {
        loadSwitched();
        typeCount('7');
        byKey('days-set').focus();
        global.fetch.mockReturnValue(recorded({ days: switchedPanel({ count: 7 }) }, 'Days in the wilderness: 7 (was 4)'));
        document.querySelector('[data-expedition-days-count]').dispatchEvent(
            new Event('submit', { bubbles: true, cancelable: true }),
        );
        await flush();
        await flush();
        expect(byKey('days-set').disabled).toBe(true);
        expect(document.activeElement).toBe(byKey('days-count'));

        chooseTerrain('plains');
        byKey('days-terrain-set').focus();
        global.fetch.mockReturnValue(recorded({ days: switchedPanel({ count: 7, terrain: 'plains' }) }, 'Terrain: plains'));
        document.querySelector('[data-expedition-days-terrain]').dispatchEvent(
            new Event('submit', { bubbles: true, cancelable: true }),
        );
        await flush();
        await flush();
        expect(byKey('days-terrain-set').disabled).toBe(true);
        expect(document.activeElement).toBe(byKey('days-terrain'));
    });

    test('a panel drawn again with a count typed and not sent puts it back, and Set follows it', async () => {
        loadSwitched();
        typeCount('9');
        global.fetch.mockReturnValue(recorded({ days: switchedPanel() }, 'a change elsewhere'));
        // Another form's answer draws the days panel again.
        document.querySelector('[data-expedition-days-terrain]').dispatchEvent(
            new Event('submit', { bubbles: true, cancelable: true }),
        );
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
                <button type="submit" data-focus-key="beast-add" aria-describedby="beast-add-why" disabled>Add</button>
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
                <button type="submit" data-focus-key="person-add" aria-describedby="person-add-why" disabled>Add</button>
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
        expect(byKey(button).disabled).toBe(Boolean(reason));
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

describe('a page that is not the dashboard', () => {
    test('loads without a fault and does nothing', () => {
        document.body.innerHTML = '<main><form data-expedition-action action="/x/"></form></main>';
        jest.resetModules();
        const loaded = require('../expedition.js');
        loaded.paintPanels({ party: '<p>x</p>' });
        loaded.closeSheet();
        expect(document.body.innerHTML).not.toContain('<p>x</p>');
    });
});
