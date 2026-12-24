/**
 * Unit tests for gm-panel-battle.js — the Battle tab's fight controls
 * (issue #345).
 *
 * The tab posts to the fight endpoint and then draws itself again as the
 * server renders it, in place (issue #89), so the board is always
 * server-rendered and the rest of the page -- the earlier turns the reader
 * loaded -- stays; these tests assert the request each control makes, the
 * tab it brings forward, the drawing that follows with no reload, and that
 * a failure lands in the tab's own error line (which stays until the next
 * attempt — no toasts). The board itself is battle.js's and is tested there.
 */

const BATTLE_PANEL_URL = '/tarmar/gm/sessions/{session_id}/battle/';

function setUpDom({ sessionId = null, withForm = true, withBattle = false } = {}) {
    const config = JSON.stringify({
        attachUrl: '/tarmar/gm/characters/attach/',
        detachUrl: '/tarmar/gm/characters/detach/',
        battlePanelUrlTemplate: BATTLE_PANEL_URL,
        sessionId,
        // The server's error-page messages (#94), under fixed words: the
        // tests prove which one is said and what fills it, not its wording.
        fightTimeoutMessage: 'GM_FIGHT_GATEWAY_TIMEOUT_MESSAGE',
        fightErrorPageMessage: 'GM_FIGHT_ERROR_PAGE_MESSAGE {status}',
        rulingSending: 'RULING_SENDING',
        // What the tab says while a fight is on its way and once it is set,
        // and its mark while one is on (the #405 review), under fixed words.
        settingTheBoard: 'SETTING_THE_BOARD',
        askingWhoYouFace: 'ASKING_WHO_YOU_FACE',
        boardSet: 'BOARD_SET {battle}',
        tabLive: 'TAB_LIVE',
    });
    document.body.innerHTML = `
        <script id="gm-panel-config" type="application/json">${config}<\/script>
        <button type="button" id="gm-fight-button">Fight</button>
        <button type="button" id="gm-panel-tab-battle">Battle</button>
        <aside id="gm-panel">
            <section id="gm-panel-battle" data-panel-container="battle" hidden>
                ${withForm ? `
                <form id="gm-fight-form" data-fight-url="/tarmar/gm/fight/">
                    <input type="text" id="gm-fight-foes">
                    <button type="submit" id="gm-fight-start">Fight</button>
                </form>
                <p id="gm-fight-under-way" hidden>FIGHT_UNDER_WAY</p>` : ''}
                <p id="gm-panel-battle-status" role="status" hidden></p>
                <p id="gm-panel-battle-error" role="alert" hidden></p>
                ${withBattle ? '<div id="gm-battle" data-battle-id="4"></div>' : ''}
            </section>
        </aside>
    `;
}

const { resolvedJsonResponse: jsonResponse } = require('./test-helpers');

/** An answer carrying HTML, as gm:battle_panel's. */
function htmlResponse(html, { ok = true, status = 200, statusText = 'OK' } = {}) {
    return Promise.resolve({ ok, status, statusText, text: () => Promise.resolve(html) });
}

/**
 * The Battle tab as gm/_panel_battle.html renders it for a fight on the board:
 * the form closed while it is on, a ruling form posting back to the address
 * it was rendered under, and the pop-out pointing at the battle's page.
 */
function renderedTab({ live = true } = {}) {
    return `
        <section class="gm-panel-tab gm-panel-battle" id="gm-panel-battle" data-panel-container="battle"
                 data-popout-url="/tarmar/battles/4/" hidden>
            <form id="gm-fight-form" data-fight-url="/tarmar/gm/fight/" data-live="${live}">
                <input type="text" id="gm-fight-foes"${live ? ' disabled' : ''}>
                <button type="submit" id="gm-fight-start"${live ? ' disabled aria-describedby="gm-fight-under-way"' : ''}>Fight</button>
            </form>
            <p id="gm-fight-under-way"${live ? '' : ' hidden'}>FIGHT_UNDER_WAY</p>
            <p id="gm-panel-battle-status" role="status" hidden></p>
            <p id="gm-panel-battle-error" role="alert" hidden></p>
            <div id="gm-battle" data-battle-id="4">
                <form method="post" action="/tarmar/battles/4/hth-agreement/" class="agreement-battle-form">
                    <input type="hidden" name="csrfmiddlewaretoken" value="form-token">
                    <input type="hidden" name="next" value="/tarmar/gm/sessions/12/battle/">
                    <input type="hidden" name="scope" value="battle">
                    <button type="submit" name="agreed" value="1" id="agree" data-focus-key="hth-whole-battle">Agree</button>
                </form>
                <form method="post" action="/tarmar/battles/4/working-grants/" class="working-grant-form">
                    <input type="hidden" name="csrfmiddlewaretoken" value="form-token">
                    <input type="hidden" name="next" value="/tarmar/gm/sessions/12/battle/">
                    <input type="hidden" name="granted" value="true">
                    <select name="combatant"><option value="7" selected>Mage</option></select>
                    <select name="effect"><option value="figment" selected>Figment</option></select>
                    <input type="number" name="tier" value="3">
                    <button type="submit" id="grant" data-focus-key="working-grant">Grant</button>
                </form>
                <details class="help" data-help="hth_agreement"><summary aria-label="Help for Hand-to-hand">?</summary><div class="help-body">A Game Master's tool.</div></details>
            </div>
        </section>`;
}

let panelBattle;

function loadTab() {
    jest.resetModules();
    panelBattle = require('../gm-panel-battle.js');
    panelBattle.init();
    return panelBattle;
}

function flushPromises() {
    return new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(() => {
    global.fetch.mockReset();
    window.history.replaceState(null, '', '/tarmar/gm/');
    window.gmPanel = {
        activate: jest.fn(),
        setOpen: jest.fn(),
        currentSessionId: (fallback) => {
            const fromUrl = new URLSearchParams(window.location.search).get('session');
            return fromUrl ? Number(fromUrl) : fallback;
        },
    };
});

afterEach(() => {
    delete window.gmPanel;
});

describe('startFight', () => {
    test('posts the named foes with the session and draws the fight in place', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({
            ok: true, session_id: 12, battle_id: 4, battle_name: 'Quest: fight',
        }));
        global.fetch.mockReturnValueOnce(jsonResponse({
            ok: true, session_id: 12, battle_id: 4, battle_name: 'Quest: fight',
        }));
        global.fetch.mockReturnValueOnce(htmlResponse(renderedTab()));

        const done = panelBattle.startFight('two gray wolves');
        expect(window.gmPanel.activate).toHaveBeenCalledWith('battle');
        expect(window.gmPanel.setOpen).toHaveBeenCalledWith(true);
        expect(document.getElementById('gm-panel-battle-status').textContent).toBe('SETTING_THE_BOARD');
        expect(document.getElementById('gm-fight-start').disabled).toBe(true);
        expect(document.getElementById('gm-fight-button').disabled).toBe(true);
        expect(await done).toBe(true);

        expect(global.fetch).toHaveBeenCalledTimes(2);
        const [url, options] = global.fetch.mock.calls[0];
        expect(url).toBe('/tarmar/gm/fight/');
        expect(options.method).toBe('POST');
        expect(options.headers['X-CSRFToken']).toBe('test-token');
        expect(JSON.parse(options.body)).toEqual({ session_id: 12, foes: 'two gray wolves' });
        expect(global.fetch.mock.calls[1][0]).toBe('/tarmar/gm/sessions/12/battle/');
        expect(document.getElementById('gm-battle')).not.toBeNull();
        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(pageNavigation.reload).not.toHaveBeenCalled();
    });

    test('the session in the URL wins over the one the page loaded with', async () => {
        setUpDom({ sessionId: null });
        window.history.replaceState(null, '', '?session=31');
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, session_id: 31, battle_id: 1, battle_name: 'x' }));
        await panelBattle.startFight('rat');
        expect(JSON.parse(global.fetch.mock.calls[0][1].body).session_id).toBe(31);
    });

    test('empty foes ask the GM, and say so while waiting', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, session_id: 12, battle_id: 4, battle_name: 'x' }));
        const done = panelBattle.startFight('   ');
        expect(document.getElementById('gm-panel-battle-status').textContent).toBe('ASKING_WHO_YOU_FACE');
        await done;
        expect(JSON.parse(global.fetch.mock.calls[0][1].body).foes).toBe('');
    });

    test('with no session nothing is posted and the tab says why', async () => {
        setUpDom({ sessionId: null });
        loadTab();
        expect(await panelBattle.startFight('wolf')).toBe(false);
        expect(global.fetch).not.toHaveBeenCalled();
        const error = document.getElementById('gm-panel-battle-error');
        expect(error.hidden).toBe(false);
        expect(error.textContent).toBe('Attach a character or send a message first.');
        expect(pageNavigation.go).not.toHaveBeenCalled();
    });

    test('a refusal stays in the tab and the controls come back', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(jsonResponse(
            { error: 'Attach a living character before starting a fight' },
            { ok: false, status: 400, statusText: 'Bad Request' },
        ));
        expect(await panelBattle.startFight('wolf')).toBe(false);
        const error = document.getElementById('gm-panel-battle-error');
        expect(error.hidden).toBe(false);
        expect(error.textContent).toBe('Attach a living character before starting a fight');
        expect(document.getElementById('gm-panel-battle-status').hidden).toBe(true);
        expect(document.getElementById('gm-fight-start').disabled).toBe(false);
        expect(document.getElementById('gm-fight-foes').disabled).toBe(false);
        expect(pageNavigation.go).not.toHaveBeenCalled();
    });

    test('a network failure is reported the same way', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(Promise.reject(new Error('offline')));
        expect(await panelBattle.startFight('wolf')).toBe(false);
        expect(document.getElementById('gm-panel-battle-error').textContent).toBe('Request failed: offline');
    });

    test('a proxy timeout page is reported in words with its status (issue #936)', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(Promise.resolve({
            ok: false,
            status: 504,
            statusText: 'Gateway Time-out',
            json: () => Promise.reject(new SyntaxError('Unexpected token < in JSON')),
        }));
        expect(await panelBattle.startFight('wolf')).toBe(false);
        const error = document.getElementById('gm-panel-battle-error');
        expect(error.hidden).toBe(false);
        expect(error.textContent).toBe('GM_FIGHT_GATEWAY_TIMEOUT_MESSAGE');
        expect(document.getElementById('gm-panel-battle-status').hidden).toBe(true);
        expect(document.getElementById('gm-fight-start').disabled).toBe(false);
        expect(pageNavigation.go).not.toHaveBeenCalled();
    });

    test('any other answer that is not JSON names its status', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(Promise.resolve({
            ok: false,
            status: 502,
            statusText: 'Bad Gateway',
            json: () => Promise.reject(new SyntaxError('Unexpected token <')),
        }));
        expect(await panelBattle.startFight('wolf')).toBe(false);
        expect(document.getElementById('gm-panel-battle-error').textContent)
            .toBe('GM_FIGHT_ERROR_PAGE_MESSAGE 502');
    });

    test('a page without the fight form cannot post', async () => {
        setUpDom({ sessionId: 12, withForm: false });
        loadTab();
        expect(await panelBattle.startFight('wolf')).toBe(false);
        expect(global.fetch).not.toHaveBeenCalled();
        expect(document.getElementById('gm-panel-battle-error').textContent).toBe('This page has no fight endpoint.');
    });

    test('works without gm-panel.js loaded', async () => {
        delete window.gmPanel;
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, session_id: 12, battle_id: 4, battle_name: 'x' }));
        expect(await panelBattle.startFight('wolf')).toBe(true);
        expect(panelBattle.currentSessionId()).toBe(12);
    });
});

describe('controls', () => {
    test('submitting the form starts a fight with the typed foes', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, session_id: 12, battle_id: 4, battle_name: 'x' }));
        document.getElementById('gm-fight-foes').value = 'a dire wolf';
        // A submit bubbles, as a browser's does: the tab listens on its section.
        const event = new Event('submit', { cancelable: true, bubbles: true });
        document.getElementById('gm-fight-form').dispatchEvent(event);
        expect(event.defaultPrevented).toBe(true);
        await flushPromises();
        expect(JSON.parse(global.fetch.mock.calls[0][1].body).foes).toBe('a dire wolf');
    });

    test('the command bar Fight button asks the GM', async () => {
        setUpDom({ sessionId: 12 });
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, session_id: 12, battle_id: 4, battle_name: 'x' }));
        document.getElementById('gm-fight-button').click();
        await flushPromises();
        expect(JSON.parse(global.fetch.mock.calls[0][1].body).foes).toBe('');
    });

    test('showing the tab no longer touches the panel width (issue #351)', async () => {
        setUpDom({ sessionId: 12, withBattle: true });
        loadTab();
        const panel = document.getElementById('gm-panel');
        const container = document.getElementById('gm-panel-battle');
        container.hidden = false;
        await flushPromises();
        // The width belongs to the viewer now, dragged on the panel's
        // handle and kept in localStorage; no tab widens it.
        expect(panel.className).toBe('');
        expect(panel.style.width).toBe('');
    });
});

/**
 * How a fight ended, in the tab and in the chat (issue #785). The verdict
 * used to exist only in a hidden entry the model read on the player's next
 * message; the tab now asks the server to file it the moment the board says
 * the fight is over.
 */
describe('the verdict when the fight ends', () => {
    function setUpVerdictDom() {
        setUpDom({ sessionId: 12, withBattle: true });
        document.getElementById('gm-fight-form')
            .setAttribute('data-verdict-url', '/tarmar/gm/fight/verdict/');
        document.getElementById('gm-battle').insertAdjacentHTML(
            'beforeend',
            '<p id="gm-battle-party" hidden></p>',
        );
        document.body.insertAdjacentHTML('beforeend', '<div id="messages"></div>');
    }

    const PARTY = 'Aldwin: unconscious; Fatigue 0/12, Body 3/10.';
    const VERDICT = `The fight is over: The foes are victorious — Gray Wolf left on the field.\n${PARTY}`;

    test('shows the party in the tab, and the verdict once in the chat', async () => {
        setUpVerdictDom();
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, verdict: VERDICT, party: PARTY, battle_id: 4, notice: '4:90' }));

        await expect(panelBattle.showVerdict()).resolves.toBe(true);

        // Read back, never filed from the page (review of #785).
        expect(global.fetch.mock.calls[0][0]).toBe('/tarmar/gm/fight/verdict/?session_id=12');
        expect(global.fetch.mock.calls[0][1].method).toBeUndefined();
        const pane = document.getElementById('gm-battle-party');
        expect(pane.hidden).toBe(false);
        // Was: the whole verdict, whose winner the battle's result now names
        // in the same tab (tarmar-studio #366).
        expect(pane.textContent).toBe(PARTY);
        const notices = document.querySelectorAll('#messages [data-battle-verdict="4:90"]');
        expect(notices).toHaveLength(1);
        expect(notices[0].classList.contains('notice')).toBe(true);
        expect(notices[0].querySelector('.message-content').textContent).toBe(VERDICT);
        // The app speaking, not a GM bubble (#339 item 11).
        expect(notices[0].querySelector('.message-role').textContent).toBe('Notice');

        // Asked again -- another poll, another advance -- it is not doubled.
        await panelBattle.showVerdict();
        expect(document.querySelectorAll('#messages [data-battle-verdict="4:90"]')).toHaveLength(1);
    });

    test('an ending after a restart is a second notice; the first stays', async () => {
        setUpVerdictDom();
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, verdict: VERDICT, party: PARTY, battle_id: 4, notice: '4:90' }));
        await panelBattle.showVerdict();
        global.fetch.mockReturnValue(jsonResponse({
            ok: true, verdict: 'After the restart, the fight is over: x.', party: 'Aldwin: standing.', battle_id: 4, notice: '4:120',
        }));

        await panelBattle.showVerdict();

        const notices = document.querySelectorAll('#messages [data-battle-verdict]');
        expect(Array.from(notices).map((n) => n.dataset.battleVerdict)).toEqual(['4:90', '4:120']);
        expect(document.getElementById('gm-battle-party').textContent)
            .toBe('Aldwin: standing.');
    });

    test('a notice the page already rendered is not added again', async () => {
        setUpVerdictDom();
        document.getElementById('messages').innerHTML =
            '<div class="message assistant notice" data-battle-verdict="4"></div>';
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, verdict: VERDICT, party: PARTY, battle_id: 4, notice: '4:90' }));

        await panelBattle.showVerdict();

        expect(document.querySelectorAll('#messages [data-battle-verdict="4:90"]')).toHaveLength(1);
    });

    test('a fight still going shows nothing', async () => {
        setUpVerdictDom();
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, verdict: null, party: null, battle_id: null, notice: null }));

        await expect(panelBattle.showVerdict()).resolves.toBe(false);

        expect(document.getElementById('gm-battle-party').hidden).toBe(true);
        expect(document.getElementById('messages').children).toHaveLength(0);
    });

    test('a refusal stays in the tab\'s error line', async () => {
        setUpVerdictDom();
        loadTab();
        global.fetch.mockReturnValue(
            jsonResponse({ error: 'GM session not found' }, { ok: false, status: 404, statusText: 'Not Found' }),
        );

        await expect(panelBattle.showVerdict()).resolves.toBe(false);

        const error = document.getElementById('gm-panel-battle-error');
        expect(error.hidden).toBe(false);
        expect(error.textContent).toContain('GM session not found');
    });

    test('the board ending the fight asks for the verdict', async () => {
        setUpVerdictDom();
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, verdict: VERDICT, party: PARTY, battle_id: 4, notice: '4:90' }));

        document.dispatchEvent(new CustomEvent('battle-applied', { detail: { status: 'finished' } }));
        await flushPromises();
        await flushPromises();

        expect(global.fetch.mock.calls.map((call) => call[0])).toContain('/tarmar/gm/fight/verdict/?session_id=12');
        expect(document.getElementById('gm-battle-party').textContent).toBe(PARTY);
    });

    test('a fight with nobody of the party says nothing of them', async () => {
        setUpVerdictDom();
        loadTab();
        global.fetch.mockReturnValue(jsonResponse({ ok: true, verdict: VERDICT, party: '', battle_id: 4, notice: '4:90' }));

        await expect(panelBattle.showVerdict()).resolves.toBe(true);

        expect(document.getElementById('gm-battle-party').hidden).toBe(true);
        expect(document.querySelectorAll('#messages [data-battle-verdict]')).toHaveLength(1);
    });

    test('a restarted fight no longer says how the last one left the party', () => {
        setUpVerdictDom();
        const party = document.getElementById('gm-battle-party');
        party.textContent = PARTY;
        party.hidden = false;
        loadTab();

        document.dispatchEvent(new CustomEvent('battle-applied', { detail: { status: 'setup' } }));

        expect(party.hidden).toBe(true);
        expect(party.textContent).toBe('');
    });

    test('a turn that leaves the fight going asks for nothing', async () => {
        setUpVerdictDom();
        loadTab();

        document.dispatchEvent(new CustomEvent('battle-applied', { detail: { status: 'running' } }));
        await flushPromises();

        expect(global.fetch).not.toHaveBeenCalled();
    });
});

describe('the Fight form repaints from the board (issue #868)', () => {
    function disabledForm() {
        setUpDom({ sessionId: 12, withBattle: true });
        const input = document.getElementById('gm-fight-foes');
        const button = document.getElementById('gm-fight-start');
        const underWay = document.getElementById('gm-fight-under-way');
        input.disabled = true;
        button.disabled = true;
        button.setAttribute('aria-describedby', 'gm-fight-under-way');
        underWay.hidden = false;
        const tab = document.getElementById('gm-panel-tab-battle');
        tab.classList.add('is-live');
        tab.title = 'TAB_LIVE';
        return { input, button, tab, underWay };
    }

    function applied(detail) {
        document.dispatchEvent(new CustomEvent('battle-applied', { detail }));
    }

    test('a fight that ends opens the form without a reload', () => {
        const { input, button, tab, underWay } = disabledForm();
        loadTab();
        applied({ status: 'finished', live: false });
        expect(input.disabled).toBe(false);
        expect(button.disabled).toBe(false);
        // Nothing greys it, so nothing says why (#405).
        expect(underWay.hidden).toBe(true);
        expect(button.hasAttribute('aria-describedby')).toBe(false);
        expect(tab.classList.contains('is-live')).toBe(false);
        expect(tab.hasAttribute('title')).toBe(false);
    });

    test('a fight still on keeps it shut, and says why', () => {
        const { input, button, tab, underWay } = disabledForm();
        loadTab();
        applied({ status: 'paused', live: true });
        expect(input.disabled).toBe(true);
        expect(button.disabled).toBe(true);
        // Why is said beside it, in words a phone shows (#405), not a tooltip.
        expect(underWay.hidden).toBe(false);
        expect(button.getAttribute('aria-describedby')).toBe('gm-fight-under-way');
        expect(button.hasAttribute('title')).toBe(false);
        expect(tab.classList.contains('is-live')).toBe(true);
        expect(tab.title).toBe('TAB_LIVE');
    });

    test('a fight that starts shuts the form and says why beside it (#405)', () => {
        setUpDom({ sessionId: 12, withBattle: true });
        loadTab();
        const button = document.getElementById('gm-fight-start');
        const underWay = document.getElementById('gm-fight-under-way');
        expect(underWay.hidden).toBe(true);
        applied({ status: 'paused', live: true });
        expect(button.disabled).toBe(true);
        expect(underWay.hidden).toBe(false);
        expect(button.getAttribute('aria-describedby')).toBe('gm-fight-under-way');
    });

    test('a response without live leaves the form as it is', () => {
        const { input, button } = disabledForm();
        loadTab();
        applied({ status: 'finished' });
        applied(undefined);
        expect(input.disabled).toBe(true);
        expect(button.disabled).toBe(true);
    });

    test('painting a page without the form does nothing', () => {
        setUpDom({ withForm: false });
        loadTab();
        expect(() => panelBattle.paintFightForm(false)).not.toThrow();
        expect(() => panelBattle.paintFightForm(true)).not.toThrow();
    });
});

describe('the bare-handed line repaints from the board (#844 review)', () => {
    function withLine(text) {
        setUpDom({ sessionId: 12, withBattle: true });
        document.getElementById('gm-panel-battle').insertAdjacentHTML(
            'afterbegin', `<p id="gm-panel-unarmed">${text}</p>`
        );
        return document.getElementById('gm-panel-unarmed');
    }

    function applied(detail) {
        document.dispatchEvent(new CustomEvent('battle-applied', { detail }));
    }

    test('a figure that picks a weapon up, or a fight that ends, clears it', () => {
        const line = withLine('Bare is on the board with no weapon, fighting bare-handed.');
        loadTab();
        applied({ status: 'paused', live: true, bareHanded: '' });
        expect(line.hidden).toBe(true);
        expect(line.textContent).toBe('');
    });

    test('the server sentence is painted as it stands', () => {
        const line = withLine('');
        line.hidden = true;
        loadTab();
        applied({ status: 'paused', live: true, bareHanded: 'Tam is on the board with no weapon, fighting bare-handed.' });
        expect(line.hidden).toBe(false);
        expect(line.textContent).toBe('Tam is on the board with no weapon, fighting bare-handed.');
    });

    test('an older payload without it leaves the line alone, and no line is no error', () => {
        const line = withLine('Bare is on the board.');
        loadTab();
        applied({ status: 'paused', live: true });
        expect(line.textContent).toBe('Bare is on the board.');
        line.remove();
        expect(() => panelBattle.paintBareHanded('x')).not.toThrow();
    });
});

/**
 * The tab drawn again in place (issue #89). A fight started from the page, a
 * restart made elsewhere and a ruling posted from the board each used to
 * reload the page, and the reload threw away the earlier turns the reader had
 * loaded. The tab is drawn from the server's rendering instead, inside the
 * section that stays, and nothing else on the page is touched.
 */
describe('the tab drawn again in place (#89)', () => {
    let section;

    /** The page on session 12 with an earlier page of the chat loaded. */
    function setUpSession({ withBoard = false } = {}) {
        setUpDom({ sessionId: 12 });
        window.history.replaceState(null, '', '/tarmar/gm/?session=12');
        if (withBoard) {
            const holder = document.createElement('template');
            holder.innerHTML = renderedTab().trim();
            document.getElementById('gm-panel-battle')
                .replaceChildren(...holder.content.firstElementChild.childNodes);
        }
        document.body.insertAdjacentHTML('beforeend', `
            <div id="messages"><div class="message user" data-history-turn="0" id="loaded-earlier"></div></div>`);
        window.battlePage = { initBattlePage: jest.fn(), REWOUND_EVENT: 'battle-rewound' };
        window.gmPanelLayout = { isActive: () => true, paintPopouts: jest.fn() };
        window.showConversationAsStored = jest.fn(() => Promise.resolve(true));
        loadTab();
        section = document.getElementById('gm-panel-battle');
    }

    afterEach(() => {
        delete window.battlePage;
        delete window.gmPanelLayout;
        delete window.showConversationAsStored;
    });

    test('a fight puts the server\'s board in the tab and its lines in the chat', async () => {
        setUpSession();
        const earlier = document.getElementById('loaded-earlier');
        global.fetch.mockReturnValueOnce(jsonResponse({
            ok: true, session_id: 12, battle_id: 4, battle_name: 'Quest: fight',
        }));
        global.fetch.mockReturnValueOnce(htmlResponse(renderedTab()));

        expect(await panelBattle.startFight('two gray wolves')).toBe(true);

        // The same section, holding the server's rendering of the tab.
        expect(document.getElementById('gm-panel-battle')).toBe(section);
        expect(section.querySelector('#gm-battle')).not.toBeNull();
        expect(section.getAttribute('data-popout-url')).toBe('/tarmar/battles/4/');
        expect(section.hidden).toBe(true);
        // Its forms go back to this page, not to the fragment's address.
        expect(section.querySelector('input[name="next"]').value).toBe('/tarmar/gm/?session=12');
        // battle.js wires the new arena; the pane's chrome is painted again.
        expect(window.battlePage.initBattlePage).toHaveBeenCalledWith(section);
        expect(window.gmPanelLayout.paintPopouts).toHaveBeenCalled();
        // The form is the server's, shut while the fight is on, and the tab lit.
        expect(document.getElementById('gm-fight-start').disabled).toBe(true);
        expect(document.getElementById('gm-panel-tab-battle').classList.contains('is-live')).toBe(true);
        expect(document.getElementById('gm-fight-button').disabled).toBe(false);
        // The fight's lines come into the chat as stored, and the page stays.
        expect(window.showConversationAsStored).toHaveBeenCalledTimes(1);
        expect(earlier.isConnected).toBe(true);
        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(pageNavigation.reload).not.toHaveBeenCalled();
    });

    test('a board that cannot be drawn says so, and the fight still shows as on', async () => {
        setUpSession();
        global.fetch.mockReturnValueOnce(jsonResponse({
            ok: true, session_id: 12, battle_id: 4, battle_name: 'Quest: fight',
        }));
        global.fetch.mockReturnValueOnce(htmlResponse('', { ok: false, status: 500, statusText: 'Server Error' }));

        expect(await panelBattle.startFight('wolf')).toBe(true);

        const error = document.getElementById('gm-panel-battle-error');
        expect(error.hidden).toBe(false);
        expect(error.textContent).toBe('The board changed, but the page could not show it: Server Error');
        expect(document.getElementById('gm-panel-battle-status').hidden).toBe(true);
        expect(document.getElementById('gm-fight-start').disabled).toBe(true);
        expect(document.getElementById('gm-panel-tab-battle').classList.contains('is-live')).toBe(true);
        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(pageNavigation.reload).not.toHaveBeenCalled();
    });

    /** A request left on its way until the test answers it. */
    function pending() {
        let answer;
        const promise = new Promise((resolve) => { answer = resolve; });
        return { promise, answer: (body) => answer({ ok: true, status: 200, json: () => Promise.resolve(body) }) };
    }

    /** Ask for a restart elsewhere to draw the tab again, and let it land. */
    async function redrawFromElsewhere() {
        section.querySelector('#gm-battle').dispatchEvent(
            new CustomEvent('battle-rewound', { bubbles: true, cancelable: true })
        );
        await flushPromises();
        await flushPromises();
    }

    const FIGHT_URL = '/tarmar/gm/fight/';
    const RULING_URL = 'http://localhost/tarmar/battles/4/hth-agreement/';

    function sentTo(url) {
        return global.fetch.mock.calls.filter(([called]) => called === url).length;
    }

    function fightControls() {
        return ['gm-fight-start', 'gm-fight-foes', 'gm-fight-button']
            .map((id) => document.getElementById(id));
    }

    test('a fight on its way keeps its controls held through a repaint and a redraw (#142)', async () => {
        setUpSession({ withBoard: true });
        // The board on the tab is over: its form is open.
        panelBattle.paintFightForm(false);
        const fight = pending();
        global.fetch.mockImplementation((url) => (url === FIGHT_URL
            ? fight.promise
            : htmlResponse(renderedTab({ live: false }))));

        const started = panelBattle.startFight('two gray wolves');
        expect(fightControls().every((control) => control.disabled)).toBe(true);

        // A board response says the fight is not on: the form stays held.
        document.dispatchEvent(new CustomEvent('battle-applied', { detail: { live: false } }));
        expect(fightControls().every((control) => control.disabled)).toBe(true);
        // A restart elsewhere draws the tab again: the fresh form is held,
        // and still says why, in the status line each control is described
        // by (the #405 review).
        const before = document.getElementById('gm-fight-start');
        await redrawFromElsewhere();
        expect(document.getElementById('gm-fight-start')).not.toBe(before);
        expect(fightControls().every((control) => control.disabled)).toBe(true);
        const status = document.getElementById('gm-panel-battle-status');
        expect([status.hidden, status.textContent]).toEqual([false, 'SETTING_THE_BOARD']);
        expect(fightControls().map((control) => control.getAttribute('aria-describedby')))
            .toEqual(Array(3).fill('gm-panel-battle-status'));
        // A second press, from the command bar or /fight, sends nothing.
        expect(await panelBattle.startFight('')).toBe(false);
        expect(sentTo(FIGHT_URL)).toBe(1);

        // The answer frees them, to the state the board was drawn in.
        fight.answer({ ok: false, error: 'Attach a character first' });
        expect(await started).toBe(false);
        expect(fightControls().every((control) => !control.disabled)).toBe(true);
        expect(fightControls().some((control) => control.hasAttribute('aria-describedby')))
            .toBe(false);
        expect(sentTo(FIGHT_URL)).toBe(1);
    });

    test.each([
        ['declined, nothing is posted', 0, 0],
        ['confirmed, it is posted once', 1, 1],
    ])('a form that asks first asks before the tab posts it: %s (#406)', async (_, answer, posts) => {
        setUpSession({ withBoard: true });
        global.fetch.mockImplementation((url) => (url === RULING_URL
            ? jsonResponse({ status: 'paused', turn: 1 })
            : htmlResponse(renderedTab())));
        const form = section.querySelector('.agreement-battle-form');
        form.dataset.confirm = 'Overwrite the pools?';
        form.dataset.confirmLabel = 'Take them';
        form.submit = jest.fn();

        form.requestSubmit(document.getElementById('agree'));
        await flushPromises();
        const question = document.querySelector('.notice-confirm');
        expect(question.querySelector('.notice-text').textContent).toBe('Overwrite the pools?');
        expect(sentTo(RULING_URL)).toBe(0);

        question.querySelectorAll('.confirm-actions button')[answer].click();
        await flushPromises();
        await flushPromises();
        expect(sentTo(RULING_URL)).toBe(posts);
        // Asked once, by the tab: the page's own hook never posts it natively.
        expect(document.querySelectorAll('.notice-confirm')).toHaveLength(0);
        expect(form.submit).not.toHaveBeenCalled();
    });

    test('the board set, the status says so in the configured words while it loads (the #405 review)', async () => {
        setUpSession({ withBoard: true });
        panelBattle.paintFightForm(false);
        let drawBoard;
        const board = new Promise((resolve) => { drawBoard = resolve; });
        global.fetch.mockImplementation((url) => (url === FIGHT_URL
            ? jsonResponse({ ok: true, session_id: 12, battle_id: 4, battle_name: 'Quest: fight' })
            : board));

        const started = panelBattle.startFight('two gray wolves');
        await flushPromises();
        await flushPromises();
        const status = document.getElementById('gm-panel-battle-status');
        expect([status.hidden, status.textContent]).toEqual([false, 'BOARD_SET Quest: fight']);

        drawBoard(htmlResponse(renderedTab({ live: true })));
        expect(await started).toBe(true);
    });

    test('a redraw with a fight on the board keeps both reasons on the held Fight button (the #405 review)', async () => {
        setUpSession({ withBoard: true });
        panelBattle.paintFightForm(false);
        const fight = pending();
        global.fetch.mockImplementation((url) => (url === FIGHT_URL
            ? fight.promise
            : htmlResponse(renderedTab({ live: true }))));

        const started = panelBattle.startFight('two gray wolves');
        // The tab is drawn again from a board whose fight is on, while this
        // request is still out: the button is greyed for both reasons.
        await redrawFromElsewhere();
        const describedBy = () => document.getElementById('gm-fight-start')
            .getAttribute('aria-describedby').split(' ').sort();
        expect(describedBy()).toEqual(['gm-fight-under-way', 'gm-panel-battle-status']);

        // Answered, the request's reason goes and the board's stays.
        fight.answer({ ok: false, error: 'Attach a character first' });
        expect(await started).toBe(false);
        expect(describedBy()).toEqual(['gm-fight-under-way']);
    });

    test('a ruling on its way keeps its button held through a redraw (#142)', async () => {
        setUpSession({ withBoard: true });
        const ruling = pending();
        global.fetch.mockImplementation((url) => (url === RULING_URL
            ? ruling.promise
            : htmlResponse(renderedTab())));

        section.querySelector('.agreement-battle-form').requestSubmit(document.getElementById('agree'));
        await flushPromises();
        expect(document.getElementById('agree').disabled).toBe(true);
        // The greyed button says why, in the status line it is described by
        // (tarmar-studio #405).
        const status = document.getElementById('gm-panel-battle-status');
        expect([status.hidden, status.textContent]).toEqual([false, 'RULING_SENDING']);
        expect(document.getElementById('agree').getAttribute('aria-describedby'))
            .toBe('gm-panel-battle-status');

        const before = document.getElementById('agree');
        await redrawFromElsewhere();
        const fresh = document.getElementById('agree');
        expect(fresh).not.toBe(before);
        expect(fresh.disabled).toBe(true);
        // A fresh draw of the tab still says so.
        const freshStatus = document.getElementById('gm-panel-battle-status');
        expect([freshStatus.hidden, freshStatus.textContent]).toEqual([false, 'RULING_SENDING']);
        expect(fresh.getAttribute('aria-describedby')).toBe('gm-panel-battle-status');
        // The fresh form, submitted all the same, sends nothing.
        fresh.closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        await flushPromises();
        expect(sentTo(RULING_URL)).toBe(1);

        // Recorded: the tab is drawn from the answer and the button is free.
        ruling.answer({ status: 'paused', turn: 1 });
        await flushPromises();
        await flushPromises();
        await flushPromises();
        expect(document.getElementById('agree').disabled).toBe(false);
        expect(document.getElementById('agree').hasAttribute('aria-describedby')).toBe(false);
        expect(document.getElementById('gm-panel-battle-status').hidden).toBe(true);
        expect(sentTo(RULING_URL)).toBe(1);
    });

    test.each([
        ['the chat input', () => {
            document.body.insertAdjacentHTML('beforeend', '<textarea id="message-input"></textarea>');
            return 'message-input';
        }],
        ['the Fight form\'s foes', () => 'gm-fight-foes'],
    ])('a field the Game Master moved to keeps the focus when the ruling is freed: %s (#142)', async (_, field) => {
        setUpSession({ withBoard: true });
        panelBattle.paintFightForm(false);
        const fieldId = field();
        const ruling = pending();
        global.fetch.mockImplementation((url) => (url === RULING_URL
            ? ruling.promise
            : htmlResponse(renderedTab({ live: false }))));

        const button = document.getElementById('agree');
        button.focus();
        section.querySelector('.agreement-battle-form').requestSubmit(button);
        await flushPromises();
        document.getElementById(fieldId).focus();

        ruling.answer({ status: 'paused', turn: 1 });
        await flushPromises();
        await flushPromises();
        await flushPromises();

        expect(document.getElementById('agree').disabled).toBe(false);
        expect(document.activeElement).toBe(document.getElementById(fieldId));
    });

    test('an open (?) stays open through a redraw, and keeps the focus (tarmar-studio #335)', async () => {
        setUpSession({ withBoard: true });
        const opened = section.querySelector('details.help');
        opened.open = true;
        opened.querySelector('summary').focus();
        global.fetch.mockReturnValueOnce(htmlResponse(renderedTab({ live: false })));

        section.querySelector('#gm-battle').dispatchEvent(
            new CustomEvent('battle-rewound', { bubbles: true, cancelable: true })
        );
        await flushPromises();
        await flushPromises();

        const help = section.querySelector('details.help');
        expect(help).not.toBe(opened);
        expect(help.open).toBe(true);
        expect(document.activeElement).toBe(help.querySelector('summary'));
    });

    test('a restart made elsewhere draws the tab again, not the page', async () => {
        setUpSession({ withBoard: true });
        global.fetch.mockReturnValueOnce(htmlResponse(renderedTab({ live: false })));

        const rewound = new CustomEvent('battle-rewound', { bubbles: true, cancelable: true });
        section.querySelector('#gm-battle').dispatchEvent(rewound);
        await flushPromises();
        await flushPromises();

        expect(rewound.defaultPrevented).toBe(true);
        expect(global.fetch.mock.calls[0][0]).toBe('/tarmar/gm/sessions/12/battle/');
        expect(window.battlePage.initBattlePage).toHaveBeenCalledWith(section);
        expect(document.getElementById('gm-fight-start').disabled).toBe(false);
        // A restart writes nothing into the chat.
        expect(window.showConversationAsStored).not.toHaveBeenCalled();
        expect(pageNavigation.reload).not.toHaveBeenCalled();
    });

    test('a ruling posts as a script caller and draws the tab again', async () => {
        setUpSession({ withBoard: true });
        global.fetch.mockReturnValueOnce(jsonResponse({ status: 'paused', turn: 1 }));
        global.fetch.mockReturnValueOnce(htmlResponse(renderedTab()));

        const form = section.querySelector('.agreement-battle-form');
        form.requestSubmit(document.getElementById('agree'));
        await flushPromises();
        await flushPromises();

        const [url, options] = global.fetch.mock.calls[0];
        expect(url).toBe('http://localhost/tarmar/battles/4/hth-agreement/');
        expect(options.method).toBe('POST');
        expect(options.headers['X-Requested-With']).toBe('XMLHttpRequest');
        expect(options.body.get('scope')).toBe('battle');
        expect(options.body.get('agreed')).toBe('1');
        expect(global.fetch.mock.calls[1][0]).toBe('/tarmar/gm/sessions/12/battle/');
        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(pageNavigation.reload).not.toHaveBeenCalled();
    });

    test('the grant of a working posts its figure, effect and tier as a script caller (tarmar-studio #208)', async () => {
        setUpSession({ withBoard: true });
        global.fetch.mockReturnValueOnce(jsonResponse({ status: 'paused', turn: 1 }));
        global.fetch.mockReturnValueOnce(htmlResponse(renderedTab()));

        section.querySelector('.working-grant-form').requestSubmit(document.getElementById('grant'));
        await flushPromises();
        await flushPromises();

        const [url, options] = global.fetch.mock.calls[0];
        expect(url).toBe('http://localhost/tarmar/battles/4/working-grants/');
        expect(options.method).toBe('POST');
        expect(options.headers['X-Requested-With']).toBe('XMLHttpRequest');
        expect(Object.fromEntries(options.body.entries())).toEqual({
            csrfmiddlewaretoken: 'form-token',
            next: '/tarmar/gm/sessions/12/battle/',
            granted: 'true',
            combatant: '7',
            effect: 'figment',
            tier: '3',
        });
        // Answered in JSON, the tab is drawn again from the record.
        expect(global.fetch.mock.calls[1][0]).toBe('/tarmar/gm/sessions/12/battle/');
        expect(pageNavigation.go).not.toHaveBeenCalled();
    });

    test('the ruling\'s button waits for the redraw, and the focus comes back to it', async () => {
        setUpSession({ withBoard: true });
        let answerDraw;
        global.fetch.mockReturnValueOnce(jsonResponse({ status: 'paused', turn: 1 }));
        global.fetch.mockReturnValueOnce(new Promise((resolve) => { answerDraw = resolve; }));

        const button = document.getElementById('agree');
        button.focus();
        section.querySelector('.agreement-battle-form').requestSubmit(button);
        await flushPromises();
        await flushPromises();
        // Recorded, the tab on its way: the button is still held.
        expect(global.fetch).toHaveBeenCalledTimes(2);
        expect(button.disabled).toBe(true);

        answerDraw({ ok: true, status: 200, text: () => Promise.resolve(renderedTab()) });
        await flushPromises();
        await flushPromises();

        const drawn = document.getElementById('agree');
        expect(drawn).not.toBe(button);
        expect(drawn.disabled).toBe(false);
        expect(document.activeElement).toBe(drawn);
    });

    test('a refused ruling stays in the tab\'s error line and draws nothing', async () => {
        setUpSession({ withBoard: true });
        global.fetch.mockReturnValueOnce(jsonResponse(
            { error: 'Only the Game Master running this fight can rule on it' },
            { ok: false, status: 403, statusText: 'Forbidden' },
        ));

        section.querySelector('.agreement-battle-form').requestSubmit();
        await flushPromises();

        expect(global.fetch).toHaveBeenCalledTimes(1);
        const error = document.getElementById('gm-panel-battle-error');
        expect(error.hidden).toBe(false);
        expect(error.textContent).toBe('Only the Game Master running this fight can rule on it');
    });

    test('draws asked for while one is on its way collapse into one more', async () => {
        setUpSession({ withBoard: true });
        let answerFirst;
        global.fetch.mockReturnValueOnce(new Promise((resolve) => { answerFirst = resolve; }));
        global.fetch.mockReturnValueOnce(htmlResponse(renderedTab()));

        const first = panelBattle.drawTab();
        panelBattle.drawTab();
        panelBattle.drawTab();
        answerFirst({ ok: true, status: 200, text: () => Promise.resolve(renderedTab()) });
        await first;
        await flushPromises();
        await flushPromises();

        expect(global.fetch).toHaveBeenCalledTimes(2);
    });
});
