/**
 * A GM turn the page lost sight of still arrives (issue #515).
 *
 * The server runs a started turn to the end whether or not the page is
 * listening. When the stream drops after the server named the turn, the page
 * says the turn is still running, asks after it, and shows the session once
 * it is saved. A page loaded while a turn runs does the same.
 *
 * On the page of the session the turn saved into, the finished turn is shown
 * in place (issue #89): the conversation as the server holds it, from the
 * last turn the page holds, put in place of that turn and of what was
 * written live after it. A reload did this before and threw away the earlier
 * pages the reader had loaded.
 */

function setUpDom(config = {}) {
    const chatConfig = JSON.stringify({
        streamUrl: '/tarmar/gm/stream/',
        saveUrl: '/tarmar/gm/save/',
        deleteUrl: '/tarmar/gm/delete/',
        turnUrlTemplate: '/tarmar/gm/turns/{turn_id}/',
        historyUrlTemplate: '/tarmar/gm/sessions/{session_id}/history/',
        turnPollMs: 0,
        sessionId: 7,
        mode: 'play',
        ...config,
    });
    document.body.innerHTML = `
        <script id="chat-config" type="application/json">${chatConfig}<\/script>
        <div id="messages"></div>
        <p id="gm-status" hidden></p>
        <p id="gm-turn-running" hidden></p>
        <input id="user-input">
        <button id="send-btn"></button>
    `;
}

// Every chat.js loaded and not yet left, each standing for one page. A page's
// wait for its turn ends with the page; this file's jsdom outlives them all,
// so a page is left when the next one loads and when its test ends. A wait
// left running asks after its turn with the next test's fetch mock (#25).
const openPages = [];

function leaveOpenPages() {
    while (openPages.length) openPages.pop().stopWaitingForTurns();
}

function loadChat(config) {
    leaveOpenPages();
    jest.resetModules();
    setUpDom(config);
    global.marked = require('../marked.min.js').marked;
    global.DOMPurify = require('../dompurify.min.js');
    const chat = require('../chat.js');
    openPages.push(chat);
    return chat;
}

/** A stream response that delivers `chunks`, then fails as Safari does. */
function droppedStream(chunks, turnId) {
    const encoder = new TextEncoder();
    let index = 0;
    return {
        ok: true,
        status: 200,
        headers: { get: (name) => (name === 'X-GM-Turn' ? turnId : null) },
        body: {
            getReader: () => ({
                read: () => {
                    if (index < chunks.length) {
                        return Promise.resolve({ done: false, value: encoder.encode(chunks[index++]) });
                    }
                    return Promise.reject(new TypeError('Load failed'));
                },
            }),
        },
    };
}

function turnState(data) {
    return { ok: true, status: 200, json: () => Promise.resolve(data) };
}

/** gm:history_page's answer: entries rendered by gm/_history_entries.html. */
function historyPage(html) {
    return { ok: true, status: 200, text: () => Promise.resolve(html) };
}

/** One rendered turn: the player's message and the GM's reply. */
function renderedTurn(number, said, reply) {
    return `<div class="message user" data-history-turn="${number}"><div class="message-role">You</div>`
        + `<div class="message-content">${said}</div></div>`
        + `<div class="message assistant" data-history-turn="${number}"><div class="message-role">${TEST_ROLE_NAMES.ai.informal}</div>`
        + `<div class="message-content" data-markdown>${reply}</div></div>`;
}

/** The fetches a finished turn's page makes, by address. */
function answerByAddress(turn, history) {
    return (url) => Promise.resolve(url.includes('/history/') ? historyPage(history) : turnState(turn()));
}

async function settle() {
    for (let tick = 0; tick < 20; tick += 1) {
        await new Promise((resolve) => setTimeout(resolve, 0));
    }
}

beforeEach(() => {
    fetch.mockReset();
    alert.mockClear();
    window.history.replaceState(null, '', '/tarmar/gm/');
});

afterEach(leaveOpenPages);

describe('a stream lost after the turn started', () => {
    test('says the turn is still running, not that it failed', async () => {
        const chat = loadChat();
        let finished = false;
        fetch.mockResolvedValueOnce(droppedStream(['data: {"token":"The crypt"}\n\n'], '41'));
        // Running until the assertions are done, then finished, so the page's
        // wait ends here instead of polling into the next test.
        fetch.mockImplementation(answerByAddress(
            () => ({ state: finished ? 'finished' : 'running', session_id: 7 }),
            renderedTurn(0, 'I search the crypt', 'The crypt is cold.'),
        ));

        document.getElementById('user-input').value = 'I search the crypt';
        chat.handleSubmit({ preventDefault() {} });
        await settle();

        const line = document.getElementById('gm-turn-running');
        expect(line.hidden).toBe(false);
        expect(line.textContent).toContain('your turn is still running');
        expect(line.textContent).toContain('The reply will appear here');
        expect(alert).not.toHaveBeenCalled();
        // The player's message stays in the transcript and is not handed back.
        expect(document.querySelector('.message.user').textContent).toContain('I search the crypt');
        expect(document.getElementById('user-input').value).toBe('');
        // Nothing can be sent into the session while the turn runs.
        expect(document.getElementById('send-btn').disabled).toBe(true);
        expect(fetch.mock.calls[1][0]).toBe('/tarmar/gm/turns/41/');
        // The page stays while the turn is still running.
        expect(pageNavigation.go).not.toHaveBeenCalled();

        finished = true;
        await settle();
        // Shown in place, from the server's history: the streamed words give
        // way to the reply as saved, and the page can be used again.
        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(pageNavigation.reload).not.toHaveBeenCalled();
        expect(document.querySelectorAll('#messages > .message')).toHaveLength(2);
        expect(document.querySelector('#messages > .message.assistant').textContent)
            .toContain('The crypt is cold.');
        expect(document.getElementById('send-btn').disabled).toBe(false);
    });

    test('shows the session once the turn has finished', async () => {
        const chat = loadChat();
        fetch.mockResolvedValueOnce(droppedStream([], '41'));
        fetch.mockResolvedValueOnce(turnState({ state: 'running', session_id: 7 }));
        fetch.mockResolvedValueOnce(turnState({ state: 'finished', session_id: 7 }));
        fetch.mockResolvedValueOnce(historyPage(renderedTurn(0, 'I search the crypt', 'Dust.')));

        await chat.streamMessage({ session_id: 7, message: 'I search the crypt' });
        await settle();

        expect(fetch.mock.calls[3][0]).toBe('/tarmar/gm/sessions/7/history/?since=0');
        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(document.getElementById('messages').textContent).toContain('Dust.');
        expect(document.getElementById('gm-turn-running').hidden).toBe(true);
    });

    test('keeps the earlier pages the reader loaded (#89)', async () => {
        const chat = loadChat();
        // Turns 0 and 1 a "Show earlier" loaded, 2 and 3 the page rendered,
        // and the player's message the page wrote live.
        const messages = document.getElementById('messages');
        messages.innerHTML = renderedTurn(0, 'one', 'One.') + renderedTurn(1, 'two', 'Two.')
            + renderedTurn(2, 'three', 'Three.') + renderedTurn(3, 'four', 'Four.');
        const earlier = Array.from(messages.querySelectorAll('[data-history-turn="0"], [data-history-turn="1"], [data-history-turn="2"]'));
        const onDone = jest.fn();
        document.addEventListener('gm-stream-done', onDone);
        fetch.mockResolvedValueOnce(droppedStream(['data: {"token":"The door"}\n\n'], '41'));
        fetch.mockResolvedValueOnce(turnState({
            state: 'finished', session_id: 7, map: { slug: 'tarmar' },
        }));
        // Turn 3 asked for again, as it may have grown, and the new turn 4.
        fetch.mockResolvedValueOnce(historyPage(
            renderedTurn(3, 'four', 'Four.') + renderedTurn(4, 'I open the door', 'It creaks.')));

        document.getElementById('user-input').value = 'I open the door';
        chat.handleSubmit({ preventDefault() {} });
        await settle();

        expect(fetch.mock.calls[2][0]).toBe('/tarmar/gm/sessions/7/history/?since=3');
        // The loaded pages are the very same elements, untouched.
        earlier.forEach((element) => expect(element.isConnected).toBe(true));
        const turns = Array.from(messages.children).map((child) => child.dataset.historyTurn);
        expect(turns).toEqual(['0', '0', '1', '1', '2', '2', '3', '3', '4', '4']);
        expect(messages.lastElementChild.textContent).toContain('It creaks.');
        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(pageNavigation.reload).not.toHaveBeenCalled();
        // The side panel follows it as it follows a streamed turn.
        expect(onDone).toHaveBeenCalledTimes(1);
        expect(onDone.mock.calls[0][0].detail.map).toEqual({ slug: 'tarmar' });
        document.removeEventListener('gm-stream-done', onDone);
    });

    test('a reply that cannot be shown says so, with a retry, and reloads nothing', async () => {
        const chat = loadChat();
        window.showNotice = jest.fn(() => {
            const notice = document.createElement('div');
            notice.append(Object.assign(document.createElement('button'), { className: 'notice-dismiss' }));
            document.body.append(notice);
            return notice;
        });
        fetch.mockResolvedValueOnce(droppedStream([], '41'));
        fetch.mockResolvedValueOnce(turnState({ state: 'finished', session_id: 7 }));
        fetch.mockResolvedValueOnce({ ok: false, status: 502, statusText: 'Bad Gateway' });

        await chat.streamMessage({ session_id: 7, message: 'I search the crypt' });
        await settle();

        expect(window.showNotice.mock.calls[0][0])
            .toBe('Your turn finished, but its reply could not be shown: Bad Gateway.');
        expect(document.querySelector('.notice-retry')).not.toBeNull();
        expect(document.getElementById('send-btn').disabled).toBe(false);
        expect(pageNavigation.go).not.toHaveBeenCalled();

        fetch.mockResolvedValueOnce(historyPage(renderedTurn(0, 'I search the crypt', 'Dust.')));
        document.querySelector('.notice-retry').click();
        await settle();
        expect(document.getElementById('messages').textContent).toContain('Dust.');
        delete window.showNotice;
    });

    test('a turn that failed on the server hands the message back', async () => {
        const chat = loadChat();
        document.getElementById('user-input').value = 'I search the crypt';
        fetch.mockResolvedValueOnce(droppedStream([], '41'));
        fetch.mockResolvedValueOnce(turnState({ state: 'failed', session_id: 7, error: 'the model went away' }));

        chat.handleSubmit({ preventDefault() {} });
        await settle();

        expect(alert.mock.calls[0][0]).toContain('That turn did not finish: the model went away.');
        expect(document.getElementById('user-input').value).toBe('I search the crypt');
        expect(document.getElementById('send-btn').disabled).toBe(false);
        expect(document.getElementById('gm-turn-running').hidden).toBe(true);
    });

    test('a stream that never started is still a broken connection', async () => {
        const chat = loadChat();
        fetch.mockRejectedValueOnce(new TypeError('Load failed'));

        await chat.streamMessage({ session_id: 7, message: 'I search the crypt' });

        expect(alert.mock.calls[0][0]).toContain(`The connection to the ${TEST_ROLE_NAMES.ai.formal} broke`);
        expect(document.getElementById('gm-turn-running').hidden).toBe(true);
    });
});

describe('a page loaded while its turn runs', () => {
    test('says so plainly, then picks up the finished turn', async () => {
        fetch.mockResolvedValueOnce(turnState({ state: 'running', session_id: 7 }));
        fetch.mockResolvedValueOnce(turnState({ state: 'finished', session_id: 7 }));
        fetch.mockResolvedValueOnce(historyPage(renderedTurn(0, '5 years of campaigning', 'Done.')));

        loadChat({ runningTurn: { id: 52, message: '5 years of campaigning' } });

        const line = document.getElementById('gm-turn-running');
        expect(line.hidden).toBe(false);
        expect(line.textContent).toContain('still working on your last message ("5 years of campaigning")');
        expect(document.getElementById('send-btn').disabled).toBe(true);

        await settle();

        expect(fetch.mock.calls[0][0]).toBe('/tarmar/gm/turns/52/');
        expect(document.getElementById('messages').textContent).toContain('Done.');
        expect(document.getElementById('send-btn').disabled).toBe(false);
        expect(pageNavigation.go).not.toHaveBeenCalled();
    });

    test('keeps asking when the network is still down', async () => {
        fetch.mockRejectedValueOnce(new TypeError('Load failed'));
        fetch.mockResolvedValueOnce({ ok: false, status: 502, json: () => Promise.resolve({}) });
        fetch.mockResolvedValueOnce(turnState({ state: 'finished', session_id: 7 }));
        fetch.mockResolvedValueOnce(historyPage(renderedTurn(0, 'Hi', 'Hello.')));
        const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});

        loadChat({ runningTurn: { id: 52, message: 'Hi' } });
        await settle();

        expect(warn).toHaveBeenCalledTimes(2);
        expect(document.getElementById('messages').textContent).toContain('Hello.');
        expect(pageNavigation.go).not.toHaveBeenCalled();
        warn.mockRestore();
    });
});

describe('a page whose wait is stopped (#25)', () => {
    /** Load a page waiting on turn 52, held mid-request until the test answers. */
    async function pageAskingAfterItsTurn() {
        let answer;
        fetch.mockImplementation(() => new Promise((resolve, reject) => { answer = { resolve, reject }; }));
        const chat = loadChat({ runningTurn: { id: 52, message: 'Hi' } });
        await settle();
        expect(fetch).toHaveBeenCalledTimes(1);
        return { chat, answer };
    }

    test('leaves no timer behind when stopped during its pause', async () => {
        jest.useFakeTimers();
        try {
            const chat = loadChat({ runningTurn: { id: 52, message: 'Hi' }, turnPollMs: 60000 });
            const timersWhileWaiting = jest.getTimerCount();

            chat.stopWaitingForTurns();

            expect(jest.getTimerCount()).toBe(timersWhileWaiting - 1);
        } finally {
            jest.useRealTimers();
        }
        await settle();
        expect(fetch).not.toHaveBeenCalled();
    });

    test('cancels every pause when the page holds two waits', async () => {
        window.sessionStorage.setItem('gmOwnSessionlessTurn',
                                      JSON.stringify({ id: '41', message: 'I open the iron box' }));
        let answerResume;
        jest.useFakeTimers();
        try {
            // The tab asks after its remembered turn; the player sends a new
            // one before the answer comes, and that stream drops.
            fetch.mockImplementationOnce(() => new Promise((resolve) => { answerResume = resolve; }));
            fetch.mockResolvedValueOnce(droppedStream([], '52'));
            const chat = loadChat({ sessionId: null, runningTurn: null, turnPollMs: 60000 });
            document.getElementById('user-input').value = 'I search the crypt';
            chat.handleSubmit({ preventDefault() {} });
            for (let tick = 0; tick < 50; tick += 1) await Promise.resolve();
            answerResume(turnState({ state: 'running', session_id: null }));
            for (let tick = 0; tick < 50; tick += 1) await Promise.resolve();
            const timersWhileWaiting = jest.getTimerCount();

            chat.stopWaitingForTurns();

            expect(jest.getTimerCount()).toBe(timersWhileWaiting - 2);
        } finally {
            jest.useRealTimers();
        }
        await settle();
        expect(fetch).toHaveBeenCalledTimes(2);
    });

    test.each([
        ['finished', () => Promise.resolve(turnState({ state: 'finished', session_id: 12 }))],
        ['still running', () => Promise.resolve(turnState({ state: 'running', session_id: null }))],
        ['unreachable', () => Promise.reject(new TypeError('Load failed'))],
    ])('ignores a remembered turn\'s answer (%s) that arrives after it stopped', async (_, answer) => {
        window.sessionStorage.setItem('gmOwnSessionlessTurn',
                                      JSON.stringify({ id: '41', message: 'I open the iron box' }));
        let release;
        fetch.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }).then(answer));
        const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
        const chat = loadChat({ sessionId: null, runningTurn: null });
        await settle();

        chat.stopWaitingForTurns();
        release();
        await settle();

        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(warn).not.toHaveBeenCalled();
        expect(document.getElementById('gm-turn-running').hidden).toBe(true);
        warn.mockRestore();
    });

    test('does nothing with an answer that arrives after it stopped', async () => {
        const { chat, answer } = await pageAskingAfterItsTurn();

        chat.stopWaitingForTurns();
        answer.resolve(turnState({ state: 'finished', session_id: 7 }));
        await settle();

        expect(pageNavigation.go).not.toHaveBeenCalled();
        expect(fetch).toHaveBeenCalledTimes(1);
    });

    test('neither warns nor asks again when the stopped request fails', async () => {
        const { chat, answer } = await pageAskingAfterItsTurn();
        const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});

        chat.stopWaitingForTurns();
        answer.reject(new TypeError('Load failed'));
        await settle();

        expect(warn).not.toHaveBeenCalled();
        expect(fetch).toHaveBeenCalledTimes(1);
        warn.mockRestore();
    });
});

describe('a blank page and a session-less turn (issue #650)', () => {
    beforeEach(() => {
        window.sessionStorage.clear();
    });

    test('a blank page with no turn of its own is usable, not locked', async () => {
        loadChat({ sessionId: null, runningTurn: null });
        await settle();

        expect(fetch).not.toHaveBeenCalled();
        expect(document.getElementById('send-btn').disabled).toBe(false);
        expect(document.getElementById('gm-turn-running').hidden).toBe(true);
    });

    test('the tab that sent the turn remembers it and waits for it on reload', async () => {
        const chat = loadChat({ sessionId: null, runningTurn: null });
        fetch.mockResolvedValueOnce(droppedStream(['data: {"token":"The box"}\n\n'], '41'));
        fetch.mockImplementation(() => Promise.resolve(turnState({ state: 'running', session_id: null })));
        document.getElementById('user-input').value = 'I open the iron box';
        chat.handleSubmit({ preventDefault() {} });
        await settle();

        expect(JSON.parse(window.sessionStorage.getItem('gmOwnSessionlessTurn')))
            .toEqual({ id: '41', message: 'I open the iron box' });

        // The same tab, reloaded: the server offers nothing, the tab does.
        fetch.mockReset();
        fetch.mockImplementation(() => Promise.resolve(turnState({ state: 'running', session_id: null })));
        loadChat({ sessionId: null, runningTurn: null });
        await settle();

        expect(document.getElementById('gm-turn-running')).toHaveProperty('hidden', false);
        expect(document.getElementById('gm-turn-running').textContent)
            .toContain('I open the iron box');
        expect(document.getElementById('send-btn').disabled).toBe(true);
    });

    test('a different tab is not locked by it and is not sent to its session', async () => {
        // What the other tab stored is its own; this one has nothing.
        window.sessionStorage.clear();
        loadChat({ sessionId: null, runningTurn: null });
        await settle();

        expect(document.getElementById('send-btn').disabled).toBe(false);
        expect(pageNavigation.go).not.toHaveBeenCalled();
    });

    test('a tab coming back to a turn that already landed is taken to its session', async () => {
        window.sessionStorage.setItem('gmOwnSessionlessTurn',
                                      JSON.stringify({ id: '41', message: 'I open the iron box' }));
        fetch.mockImplementation(() => Promise.resolve(turnState({ state: 'finished', session_id: 12 })));
        loadChat({ sessionId: null, runningTurn: null });
        await settle();

        // Once, by this page: a wait an earlier test left running used to
        // make this call too, and pass this test for it (#25).
        expect(pageNavigation.go).toHaveBeenCalledTimes(1);
        expect(pageNavigation.go).toHaveBeenCalledWith('/tarmar/gm/?session=12');
        expect(window.sessionStorage.getItem('gmOwnSessionlessTurn')).toBeNull();
    });

    test('a tab coming back to a turn that is gone recovers instead of locking', async () => {
        window.sessionStorage.setItem('gmOwnSessionlessTurn',
                                      JSON.stringify({ id: '41', message: 'I open the iron box' }));
        fetch.mockImplementation(() => Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve({}) }));
        loadChat({ sessionId: null, runningTurn: null });
        await settle();

        expect(document.getElementById('send-btn').disabled).toBe(false);
        expect(window.sessionStorage.getItem('gmOwnSessionlessTurn')).toBeNull();
        expect(pageNavigation.go).not.toHaveBeenCalled();
    });

    test('a turn that has made its session is the server\'s to resume, not the tab\'s', async () => {
        const chat = loadChat({ sessionId: null, runningTurn: null });
        fetch.mockResolvedValueOnce(droppedStream(
            ['data: {"session_id":12}\n\n', 'data: {"token":"The box"}\n\n'], '41'));
        fetch.mockImplementation(() => Promise.resolve(turnState({ state: 'running', session_id: 12 })));
        document.getElementById('user-input').value = 'I open the iron box';
        chat.handleSubmit({ preventDefault() {} });
        await settle();

        expect(window.sessionStorage.getItem('gmOwnSessionlessTurn')).toBeNull();
    });
});

describe('a remembered turn the page cannot reach (issue #650)', () => {
    beforeEach(() => {
        window.sessionStorage.clear();
    });

    test('a network failure leaves the page usable and keeps the turn for later', async () => {
        window.sessionStorage.setItem('gmOwnSessionlessTurn',
                                      JSON.stringify({ id: '41', message: 'I open the iron box' }));
        fetch.mockImplementation(() => Promise.reject(new TypeError('Load failed')));
        const warn = jest.spyOn(console, 'warn').mockImplementation(() => {});
        loadChat({ sessionId: null, runningTurn: null });
        await settle();

        expect(document.getElementById('send-btn').disabled).toBe(false);
        expect(JSON.parse(window.sessionStorage.getItem('gmOwnSessionlessTurn')))
            .toEqual({ id: '41', message: 'I open the iron box' });
        // The page asked once and stopped; it is not waiting on the turn.
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(warn).toHaveBeenCalledTimes(1);
        expect(warn).toHaveBeenCalledWith('Could not ask after GM turn 41: Load failed');
        warn.mockRestore();
    });
});
