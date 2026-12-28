/**
 * Unit tests for expedition-edit-panel.js — the dashboard's edit panel and
 * the framed sheet's half of it (tarmar-studio #427).
 *
 * The panel opens a member's sheet in a frame, one at a time, and closes only
 * once the sheet says every change made on it was saved; otherwise it stays
 * open and says why. The two sides talk by postMessage: each sends to this
 * site's origin only and reads only a message from this origin, from the
 * other side's own window, with the panel's shape. These tests hold each side
 * to that, a message from the wrong origin, window or shape included. Whether
 * the sheet is in the panel at all the panel reads off the frame's page, the
 * sheet's own mark; a page that is not the sheet closes the panel. And the
 * sheet sends every way off it to the whole window, never into the panel.
 */

const { flush } = require('./test-helpers');

const SAVED_EVENT = 'expedition:character-saved';
const ORIGIN = window.location.origin;
const KAEL_SHEET = '/tarmar/characters/7/?embed=1';

let panelModule;
let api;
let listeners = [];
/** The jest.setup navigation the sheet's half replaces, put back after. */
const seamGo = global.pageNavigation.go;

/** Record each listener added to the window and the document while ``run``
 *  runs, so one test's halves do not hear the next test's events. */
function tracked(run) {
    const spies = [window, document].map((target) => {
        const add = target.addEventListener.bind(target);
        return jest.spyOn(target, 'addEventListener').mockImplementation((type, listener, options) => {
            listeners.push([target, type, listener, options]);
            add(type, listener, options);
        });
    });
    try {
        return run();
    } finally {
        spies.forEach((spy) => spy.mockRestore());
    }
}

beforeEach(() => {
    jest.resetModules();
    api = require('../api.js');
    panelModule = require('../expedition-edit-panel.js');
    HTMLDialogElement.prototype.showModal = jest.fn(function showModal() { this.open = true; });
    HTMLDialogElement.prototype.close = jest.fn(function close() { this.open = false; });
    window.expedition = { CHARACTER_SAVED_EVENT: SAVED_EVENT };
});

afterEach(() => {
    listeners.forEach(([target, type, listener, options]) => {
        target.removeEventListener(type, listener, options);
    });
    listeners = [];
    document.body.innerHTML = '';
    delete window.expedition;
    delete document.documentElement.dataset.editPanelSheet;
    global.pageNavigation.go = seamGo;
    window.history.replaceState(null, '', '/');
    jest.useRealTimers();
});

const memberName = (id, sheet, name) => `
    <li data-character-id="${id}" data-expedition-card="member-${id}">
        <a href="/tarmar/characters/${id}/" data-expedition-edit-panel="${sheet}" data-expedition-edit-panel-name="${name}" data-focus-key="member-${id}">${name}</a>
    </li>`;

function hostPage() {
    document.body.innerHTML = `
        <ul>${memberName(7, KAEL_SHEET, 'Kael')}${memberName(8, '/tarmar/characters/8/?embed=1', 'Mira')}</ul>
        <dialog id="expedition-edit-panel" data-heading="Editing {name}" data-frame-title="{name}'s sheet"
                data-waiting="configured: waiting" data-not-kept="configured: not kept" data-no-answer="configured: no answer">
            <div><h2 data-edit-panel-heading></h2><button type="button" data-edit-panel-close>Close</button></div>
            <p data-edit-panel-status></p>
            <div data-edit-panel-body></div>
        </dialog>`;
    const panel = document.getElementById('expedition-edit-panel');
    const host = tracked(() => panelModule.startHost(panel));
    return { panel, host };
}

const nameOf = (id) => document.querySelector(`[data-focus-key="member-${id}"]`);
const statusOf = (panel) => panel.querySelector('[data-edit-panel-status]').textContent;

/** A message as the framed sheet sends it. */
function fromSheet(host, type, extra = {}, { origin = ORIGIN, source, characterId = 7 } = {}) {
    host.onMessage({
        origin,
        source: source === undefined ? host.frame().contentWindow : source,
        data: { source: panelModule.MESSAGE_SOURCE, type, characterId, ...extra },
    });
}

function openKael() {
    const page = hostPage();
    page.host.open(nameOf(7));
    page.flushes = jest.spyOn(page.host.frame().contentWindow, 'postMessage');
    return page;
}

/** The frame's page as ``page`` (null: one not of this site). jsdom loads
 *  no page into a frame, so the page is stood in for. */
function framePage(host, page) {
    Object.defineProperty(host.frame(), 'contentDocument', { value: page, configurable: true });
    return page;
}

/** The sheet in the frame, its mark set as the sheet sets it once there. */
function markSheet(host, characterId = 7) {
    return framePage(host, {
        URL: `${ORIGIN}${KAEL_SHEET}`,
        documentElement: { dataset: { [panelModule.SHEET_MARK]: String(characterId) } },
    });
}

/** The frame's page as ``page``, then its load. */
function frameLoads(host, page) {
    framePage(host, page);
    host.onFrameLoad();
}

/** A page of this site that is not the sheet. */
const notTheSheet = () => ({
    URL: `${ORIGIN}/tarmar/characters/7/delete/?embed=1`,
    documentElement: { dataset: {} },
});

/** Hear the dashboard being told to draw a member again. */
function hearSaves() {
    const heard = jest.fn();
    document.addEventListener(SAVED_EVENT, heard);
    listeners.push([document, SAVED_EVENT, heard, undefined]);
    return heard;
}

describe('opening the panel', () => {
    test('frames the member\'s sheet under its name, as a modal', () => {
        const { panel, host } = hostPage();

        expect(host.open(nameOf(7))).toBe(true);

        const frame = host.frame();
        expect(frame.getAttribute('src')).toBe(KAEL_SHEET);
        expect(frame.title).toBe("Kael's sheet");
        expect(panel.querySelector('[data-edit-panel-heading]').textContent).toBe('Editing Kael');
        expect(panel.showModal).toHaveBeenCalled();
        expect(panel.open).toBe(true);
        expect(document.activeElement).toBe(panel.querySelector('[data-edit-panel-close]'));
    });

    test('a press on a member\'s name opens it', () => {
        const { panel, host } = hostPage();

        // The link is not followed: the sheet opens here.
        const press = new MouseEvent('click', { bubbles: true, cancelable: true });
        nameOf(8).dispatchEvent(press);

        expect(press.defaultPrevented).toBe(true);
        expect(panel.open).toBe(true);
        expect(host.frame().title).toBe("Mira's sheet");
    });

    test.each(['ctrlKey', 'metaKey', 'shiftKey', 'altKey'])('a press with %s held is left to the browser, for another tab', (held) => {
        const { panel } = hostPage();
        let followed = null;
        const heard = (event) => { followed = !event.defaultPrevented; event.preventDefault(); };
        window.addEventListener('click', heard);
        listeners.push([window, 'click', heard, undefined]);

        nameOf(8).dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, [held]: true }));

        expect(followed).toBe(true);
        expect(panel.open).toBe(false);
    });

    test('one panel at a time: another name does nothing while one is open', () => {
        const { host } = hostPage();
        host.open(nameOf(7));
        const first = host.frame();

        expect(host.open(nameOf(8))).toBe(false);
        expect(host.frame()).toBe(first);
    });
});

describe('a message from the sheet', () => {
    test('a save tells the dashboard which member to draw again', () => {
        const { host } = openKael();
        const heard = jest.fn();
        document.addEventListener(SAVED_EVENT, heard);

        fromSheet(host, panelModule.MESSAGE.SAVED);

        document.removeEventListener(SAVED_EVENT, heard);
        expect(heard).toHaveBeenCalledTimes(1);
        expect(heard.mock.calls[0][0].detail).toEqual({ characterId: 7 });
    });

    test.each([
        ['another origin', { origin: 'https://elsewhere.example' }],
        ['another window', { source: window }],
        ['no window at all', { source: null }],
        ['another character', { characterId: 8 }],
    ])('from %s is ignored', (what, how) => {
        const { host } = openKael();
        const heard = jest.fn();
        document.addEventListener(SAVED_EVENT, heard);

        fromSheet(host, panelModule.MESSAGE.SAVED, {}, how);

        document.removeEventListener(SAVED_EVENT, heard);
        expect(heard).not.toHaveBeenCalled();
    });

    test.each([
        ['not an object', 'saved'],
        ['another panel\'s', { source: 'someone-else', type: 'saved', characterId: 7 }],
        ['an unknown kind', { source: 'tarmar-edit-panel', type: 'flush', characterId: 7 }],
        ['a character id as text', { source: 'tarmar-edit-panel', type: 'saved', characterId: '7' }],
    ])('of the wrong shape (%s) is ignored', (what, data) => {
        const { host } = openKael();
        const heard = jest.fn();
        document.addEventListener(SAVED_EVENT, heard);

        host.onMessage({ origin: ORIGIN, source: host.frame().contentWindow, data });

        document.removeEventListener(SAVED_EVENT, heard);
        expect(heard).not.toHaveBeenCalled();
    });

    test('is ignored with the panel closed', () => {
        const { host } = hostPage();
        const heard = jest.fn();
        document.addEventListener(SAVED_EVENT, heard);

        host.onMessage({ origin: ORIGIN, source: null, data: { source: 'tarmar-edit-panel', type: 'saved', characterId: 7 } });

        document.removeEventListener(SAVED_EVENT, heard);
        expect(heard).not.toHaveBeenCalled();
    });
});

describe('closing the panel', () => {
    test('a frame with no sheet in it yet closes at once, the focus back on the name', async () => {
        const { panel, host, flushes } = openKael();

        await expect(host.requestClose()).resolves.toBe(true);

        expect(panel.open).toBe(false);
        expect(host.frame()).toBeNull();
        expect(panel.querySelector('iframe')).toBeNull();
        expect(flushes).not.toHaveBeenCalled();
        expect(document.activeElement).toBe(nameOf(7));
    });

    test('waits for the sheet\'s saves, asking it at this origin only', async () => {
        const { panel, host, flushes } = openKael();
        markSheet(host);

        const closed = host.requestClose();
        await flush();

        expect(flushes).toHaveBeenCalledTimes(1);
        const [message, targetOrigin] = flushes.mock.calls[0];
        expect(targetOrigin).toBe(ORIGIN);
        expect(targetOrigin).not.toBe('*');
        expect(message).toEqual({ source: panelModule.MESSAGE_SOURCE, type: panelModule.MESSAGE.FLUSH, characterId: 7 });
        expect(statusOf(panel)).toBe('configured: waiting');
        expect(panel.open).toBe(true);

        // The card was drawn again meanwhile: the focus finds its new name.
        nameOf(7).closest('li').outerHTML = memberName(7, KAEL_SHEET, 'Kael');
        fromSheet(host, panelModule.MESSAGE.SETTLED, { kept: true });

        await expect(closed).resolves.toBe(true);
        expect(panel.open).toBe(false);
        expect(statusOf(panel)).toBe('');
        expect(document.activeElement).toBe(nameOf(7));
    });

    test('a Close pressed again while one waits is the same Close', async () => {
        const { host, flushes } = openKael();
        markSheet(host);

        const first = host.requestClose();
        const second = host.requestClose();
        await flush();

        expect(second).toBe(first);
        expect(flushes).toHaveBeenCalledTimes(1);
        fromSheet(host, panelModule.MESSAGE.SETTLED, { kept: true });
        await expect(first).resolves.toBe(true);
    });

    test('a change not saved keeps it open and says so; the next Close closes it at once', async () => {
        const { panel, host, flushes } = openKael();
        markSheet(host);

        const first = host.requestClose();
        await flush();
        fromSheet(host, panelModule.MESSAGE.SETTLED, { kept: false });

        await expect(first).resolves.toBe(false);
        expect(panel.open).toBe(true);
        expect(statusOf(panel)).toBe('configured: not kept');

        await expect(host.requestClose()).resolves.toBe(true);
        expect(flushes).toHaveBeenCalledTimes(1);
        expect(panel.open).toBe(false);
    });

    test('a sheet that does not answer in time keeps it open and says so; the next Close does not wait again', async () => {
        jest.useFakeTimers();
        const { panel, host, flushes } = openKael();
        markSheet(host);

        const closed = host.requestClose();
        jest.advanceTimersByTime(panelModule.FLUSH_TIMEOUT_MS - 1);
        expect(statusOf(panel)).toBe('configured: waiting');
        jest.advanceTimersByTime(1);

        await expect(closed).resolves.toBe(false);
        expect(panel.open).toBe(true);
        expect(statusOf(panel)).toBe('configured: no answer');

        await expect(host.requestClose()).resolves.toBe(true);
        expect(flushes).toHaveBeenCalledTimes(1);
        expect(panel.open).toBe(false);
    });

    test('after a Close done at once, the next opening\'s Close still works', async () => {
        // Review of the panel: a Close with nothing to wait for settled
        // before it was held, so it stayed held and every later Close
        // returned it and did nothing.
        const { panel, host } = openKael();
        await expect(host.requestClose()).resolves.toBe(true);

        host.open(nameOf(7));
        const flushes = jest.spyOn(host.frame().contentWindow, 'postMessage');
        markSheet(host);
        const closed = host.requestClose();
        await flush();

        expect(flushes).toHaveBeenCalledTimes(1);
        fromSheet(host, panelModule.MESSAGE.SETTLED, { kept: true });
        await expect(closed).resolves.toBe(true);
        expect(panel.open).toBe(false);
    });

    test('after a warned Close, the next opening waits for its sheet again', async () => {
        const { panel, host } = openKael();
        markSheet(host);
        const first = host.requestClose();
        await flush();
        fromSheet(host, panelModule.MESSAGE.SETTLED, { kept: false });
        await expect(first).resolves.toBe(false);
        await expect(host.requestClose()).resolves.toBe(true);

        host.open(nameOf(8));
        const flushes = jest.spyOn(host.frame().contentWindow, 'postMessage');
        markSheet(host, 8);
        const closed = host.requestClose();
        await flush();

        expect(panel.open).toBe(true);
        expect(flushes).toHaveBeenCalledTimes(1);
        fromSheet(host, panelModule.MESSAGE.SETTLED, { kept: true }, { characterId: 8 });
        await expect(closed).resolves.toBe(true);
        expect(panel.open).toBe(false);
    });

    test('waits longer for the sheet than a save waits for its own answer', () => {
        const { SAVE_TIMEOUT_MS } = require('../autosave.js');

        expect(panelModule.FLUSH_TIMEOUT_MS).toBeGreaterThan(SAVE_TIMEOUT_MS);
    });

    test('a sheet that took its mark off as it went closes at once', async () => {
        const { panel, host, flushes } = openKael();
        delete markSheet(host).documentElement.dataset[panelModule.SHEET_MARK];

        await expect(host.requestClose()).resolves.toBe(true);
        expect(flushes).not.toHaveBeenCalled();
        expect(panel.open).toBe(false);
    });

    test('another character\'s mark is not this sheet\'s', async () => {
        const { host, flushes } = openKael();
        markSheet(host, 8);

        await expect(host.requestClose()).resolves.toBe(true);
        expect(flushes).not.toHaveBeenCalled();
    });

    test('its Close button asks', async () => {
        const { panel } = openKael();

        panel.querySelector('[data-edit-panel-close]').click();
        await flush();

        expect(panel.open).toBe(false);
    });

    test('Escape pressed on the sheet asks', async () => {
        const { panel, host } = openKael();

        fromSheet(host, panelModule.MESSAGE.ESCAPE);
        await flush();

        expect(panel.open).toBe(false);
    });

    test('Escape on the panel is taken from the dialog and asks', async () => {
        const { panel } = openKael();
        const key = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });

        panel.querySelector('[data-edit-panel-close]').dispatchEvent(key);
        await flush();

        expect(key.defaultPrevented).toBe(true);
        expect(panel.open).toBe(false);
    });

    test('another key on the panel does nothing', () => {
        const { panel } = openKael();
        const key = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });

        panel.dispatchEvent(key);

        expect(key.defaultPrevented).toBe(false);
        expect(panel.open).toBe(true);
    });

    test('the dialog\'s own cancel is refused and asks instead', async () => {
        const { panel } = openKael();
        const cancel = new Event('cancel', { cancelable: true });

        panel.dispatchEvent(cancel);
        await flush();

        expect(cancel.defaultPrevented).toBe(true);
        expect(panel.open).toBe(false);
    });

    test('with the panel closed there is nothing to close', async () => {
        const { host } = hostPage();
        await expect(host.requestClose()).resolves.toBe(false);
    });
});

describe('a page loaded in the frame', () => {
    test('the sheet itself leaves the panel open', () => {
        const { panel, host } = openKael();
        const heard = hearSaves();
        markSheet(host);

        host.onFrameLoad();

        expect(panel.open).toBe(true);
        expect(heard).not.toHaveBeenCalled();
    });

    test('the blank page before the sheet loads is not taken for a page', () => {
        const { panel, host } = openKael();

        frameLoads(host, { URL: 'about:blank', documentElement: { dataset: {} } });

        expect(panel.open).toBe(true);
    });

    test.each([
        ['a page of this site that is not the sheet (a delete\'s answer)', notTheSheet],
        ['a page that is not this site\'s (a refused one)', () => null],
    ])('%s closes the panel and draws the member again', (what, page) => {
        const { panel, host } = openKael();
        markSheet(host);
        const heard = hearSaves();

        frameLoads(host, page());

        expect(panel.open).toBe(false);
        expect(host.frame()).toBeNull();
        expect(heard).toHaveBeenCalledTimes(1);
        expect(heard.mock.calls[0][0].detail).toEqual({ characterId: 7 });
        expect(document.activeElement).toBe(nameOf(7));
    });

    test('a Close waiting on the sheet ends with it, saying nothing after', async () => {
        jest.useFakeTimers();
        const { panel, host } = openKael();
        markSheet(host);
        const closed = host.requestClose();

        frameLoads(host, notTheSheet());

        await expect(closed).resolves.toBe(true);
        jest.advanceTimersByTime(panelModule.FLUSH_TIMEOUT_MS);
        expect(panel.open).toBe(false);
        expect(statusOf(panel)).toBe('');
    });
});

describe('the sheet\'s half', () => {
    const SHEET_PATH = '/tarmar/characters/7/';

    function guest() {
        window.history.replaceState(null, '', `${SHEET_PATH}?embed=1`);
        const parent = { postMessage: jest.fn() };
        const top = { location: { assign: jest.fn() } };
        const sheet = tracked(() => panelModule.startGuest({ characterId: 7, parent, top }));
        return {
            parent, top, sheet, sent: () => parent.postMessage.mock.calls.map(([message]) => message.type),
        };
    }

    /** Click ``element`` as a reader would, the default navigation kept from
     *  jsdom (which has none) once the sheet's half has seen it. */
    function clickWithoutNavigating(element) {
        const stop = (event) => event.preventDefault();
        document.addEventListener('click', stop);
        element.click();
        document.removeEventListener('click', stop);
    }

    function fromPanel(sheet, parent, { origin = ORIGIN, source = parent, data } = {}) {
        return sheet.onMessage({
            origin,
            source,
            data: data || { source: panelModule.MESSAGE_SOURCE, type: panelModule.MESSAGE.FLUSH, characterId: 7 },
        });
    }

    test('marks its page with the character while it is there, and takes the mark off as it goes', () => {
        guest();

        expect(document.documentElement.dataset[panelModule.SHEET_MARK]).toBe('7');
        window.dispatchEvent(new Event('pagehide'));
        expect(document.documentElement.dataset[panelModule.SHEET_MARK]).toBeUndefined();
    });

    test('a post to its character answered with success says a change was saved, to this origin only', () => {
        const { parent, sent } = guest();

        document.dispatchEvent(new CustomEvent(api.POST_ANSWERED_EVENT, {
            detail: { ok: true, url: `${SHEET_PATH}update-field/` },
        }));

        expect(sent()).toEqual(['saved']);
        expect(parent.postMessage).toHaveBeenCalledWith(
            { source: panelModule.MESSAGE_SOURCE, type: panelModule.MESSAGE.SAVED, characterId: 7 },
            ORIGIN,
        );
    });

    test.each([
        ['refused', { ok: false, url: `${SHEET_PATH}update-field/` }],
        ['to another place (the Play button\'s)', { ok: true, url: '/tarmar/gm/characters/attach/' }],
        ['to another character', { ok: true, url: '/tarmar/characters/70/update-field/' }],
        ['naming no place', { ok: true }],
    ])('a post %s says nothing', (what, detail) => {
        const { sent } = guest();

        document.dispatchEvent(new CustomEvent(api.POST_ANSWERED_EVENT, { detail }));

        expect(sent()).toEqual([]);
    });

    test.each([
        ['another page', '/tarmar/characters/', '_top'],
        ['the reference', '/tarmar/reference/public-rules/x/', '_top'],
        ['another site', 'https://elsewhere.example/', '_top'],
        ['a place on the sheet', '#equipment', ''],
        ['the sheet itself at another place', `${SHEET_PATH}?embed=1#skills`, ''],
    ])('a link to %s goes to the whole window only when it leaves the sheet', (what, href, target) => {
        document.body.innerHTML = `<a id="link" href="${href}">go</a>`;
        guest();
        const link = document.getElementById('link');

        clickWithoutNavigating(link);

        expect(link.target).toBe(target);
    });

    test('a link that names where it goes keeps it', () => {
        document.body.innerHTML = '<a id="link" href="/tarmar/characters/" target="_blank">go</a>';
        guest();
        const link = document.getElementById('link');

        clickWithoutNavigating(link);

        expect(link.target).toBe('_blank');
    });

    test('a link drawn after the sheet loaded goes the same way', () => {
        guest();
        document.body.innerHTML = '<a id="link" href="/tarmar/characters/"><span id="words">go</span></a>';

        clickWithoutNavigating(document.getElementById('words'));

        expect(document.getElementById('link').target).toBe('_top');
    });

    test('each form goes to the whole window, but one that names the frame', () => {
        document.body.innerHTML = `
            <form id="away" method="post" action="/tarmar/battles/1/setup/"></form>
            <form id="delete" method="post" action="${SHEET_PATH}delete/?embed=1" target="_self"></form>`;
        guest();

        expect(document.getElementById('away').target).toBe('_top');
        expect(document.getElementById('delete').target).toBe('_self');
    });

    test('a form drawn after the sheet loaded goes to the whole window as it is sent', () => {
        guest();
        document.body.innerHTML = '<form id="later" method="post" action="/tarmar/battles/1/setup/"></form>';
        const later = document.getElementById('later');
        const stop = (event) => event.preventDefault();
        document.addEventListener('submit', stop);

        later.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

        document.removeEventListener('submit', stop);
        expect(later.target).toBe('_top');
    });

    test('a script going to an address goes in the whole window', () => {
        const { top } = guest();

        window.pageNavigation.go('/tarmar/gm/?session=4');

        expect(top.location.assign).toHaveBeenCalledWith(`${ORIGIN}/tarmar/gm/?session=4`);
        expect(seamGo).not.toHaveBeenCalled();
    });

    test.each([
        ['on the page', '<p id="target">Ysolde</p>'],
        // A box has no Escape of its own; Close leaves it, which saves it.
        ['in a box being typed in', '<input id="target">'],
    ])('Escape %s goes to the panel', (where, markup) => {
        document.body.innerHTML = markup;
        const { sent } = guest();

        document.getElementById('target').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

        expect(sent()).toEqual(['escape']);
    });

    test('Escape in a dialog the sheet opened is the sheet\'s own', () => {
        document.body.innerHTML = '<dialog open><button id="target">x</button></dialog>';
        const { sent } = guest();

        document.getElementById('target').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

        expect(sent()).toEqual([]);
    });

    test('Escape already taken, or another key, says nothing', () => {
        document.body.innerHTML = '<p id="words">Ysolde</p>';
        const { sent } = guest();
        const taken = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
        taken.preventDefault();

        document.getElementById('words').dispatchEvent(taken);
        document.getElementById('words').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));

        expect(sent()).toEqual([]);
    });

    test('answers the panel\'s Close once every save was kept', async () => {
        const { parent, sheet } = guest();

        await fromPanel(sheet, parent);

        expect(parent.postMessage).toHaveBeenLastCalledWith(
            { source: panelModule.MESSAGE_SOURCE, type: panelModule.MESSAGE.SETTLED, characterId: 7, kept: true },
            ORIGIN,
        );
    });

    test('answers that a save was not kept', async () => {
        api.registerPageSaveQueue(() => Promise.reject(new api.EarlierSaveNotKept('configured')));
        const { parent, sheet } = guest();

        await fromPanel(sheet, parent);

        expect(parent.postMessage.mock.calls.at(-1)[0]).toMatchObject({ type: 'settled', kept: false });
    });

    test.each([
        ['another origin', { origin: 'https://elsewhere.example' }],
        ['another window', { source: window }],
        ['another character', { data: { source: 'tarmar-edit-panel', type: 'flush', characterId: 8 } }],
        ['another kind', { data: { source: 'tarmar-edit-panel', type: 'saved', characterId: 7 } }],
        ['not an object', { data: 'flush' }],
    ])('ignores a Close from %s', async (what, how) => {
        const { parent, sheet, sent } = guest();

        await fromPanel(sheet, parent, how);
        await flush();

        expect(sent()).toEqual([]);
    });
});

describe('savesKept', () => {
    test('leaves the box being typed in, with the focus still on the sheet', async () => {
        document.body.innerHTML = '<input id="box">';
        const box = document.getElementById('box');
        box.focus();
        jest.spyOn(document, 'hasFocus').mockReturnValue(true);
        const left = jest.fn();
        box.addEventListener('blur', left);

        await expect(panelModule.savesKept()).resolves.toBe(true);

        expect(left).toHaveBeenCalled();
        document.hasFocus.mockRestore();
    });

    test('leaves the focus alone once it has gone to the panel', async () => {
        document.body.innerHTML = '<input id="box">';
        const box = document.getElementById('box');
        box.focus();
        jest.spyOn(document, 'hasFocus').mockReturnValue(false);
        const left = jest.fn();
        box.addEventListener('blur', left);

        await panelModule.savesKept();

        expect(left).not.toHaveBeenCalled();
        document.hasFocus.mockRestore();
    });

    test('waits behind the page\'s saves', async () => {
        let release;
        api.registerPageSaveQueue((send) => new Promise((resolve) => { release = () => resolve(send()); }));
        let settled = false;

        const waiting = panelModule.savesKept().then((kept) => { settled = kept; });
        await flush();
        expect(settled).toBe(false);
        release();
        await waiting;

        expect(settled).toBe(true);
    });

    test('a failure that is not a save refused is not taken for one', async () => {
        api.registerPageSaveQueue(() => Promise.reject(new Error('unexpected')));

        await expect(panelModule.savesKept()).rejects.toThrow('unexpected');
    });
});

describe('leavesPage', () => {
    test('reads the address but for the part after #', () => {
        const page = new URL(`${ORIGIN}/tarmar/characters/7/?embed=1`);

        expect(panelModule.leavesPage('#skills', page)).toBe(false);
        expect(panelModule.leavesPage('/tarmar/characters/7/?embed=1#x', page)).toBe(false);
        expect(panelModule.leavesPage('/tarmar/characters/7/', page)).toBe(true);
        expect(panelModule.leavesPage('/tarmar/characters/8/?embed=1', page)).toBe(true);
        expect(panelModule.leavesPage('https://elsewhere.example/tarmar/characters/7/?embed=1', page)).toBe(true);
    });
});

describe('isMessageAbout', () => {
    test('reads the source, the kind and the character', () => {
        const kinds = new Set(['saved']);
        const good = { source: panelModule.MESSAGE_SOURCE, type: 'saved', characterId: 7 };

        expect(panelModule.isMessageAbout(good, 7, kinds)).toBe(true);
        expect(panelModule.isMessageAbout(null, 7, kinds)).toBe(false);
        expect(panelModule.isMessageAbout({ ...good, characterId: 8 }, 7, kinds)).toBe(false);
        expect(panelModule.isMessageAbout({ ...good, type: 'other' }, 7, kinds)).toBe(false);
        expect(panelModule.isMessageAbout({ ...good, source: 'x' }, 7, kinds)).toBe(false);
    });
});
