/**
 * The session's tools on a phone (issue #206).
 *
 * The session search, the mode's description, the session's name and the
 * command bar fold behind the mode strip's Tools control. chat.js folds them
 * on load and shows the control, which the markup leaves hidden so a page
 * without JavaScript folds nothing; the page's data-session-tools and the
 * control's aria-expanded always agree; and /save opens them when it sends
 * the reader to the name field.
 */

function setUpDom({ withToggle = true } = {}) {
    const chatConfig = JSON.stringify({
        streamUrl: '/tarmar/gm/stream/',
        saveUrl: '/tarmar/gm/save/',
        deleteUrl: '/tarmar/gm/delete/',
        sessionId: 7,
        mode: 'play',
    });
    const toggle = withToggle
        ? '<button type="button" id="gm-tools-toggle" aria-expanded="true" hidden>Tools</button>'
        : '';
    document.body.innerHTML = `
        <script id="chat-config" type="application/json">${chatConfig}<\/script>
        <main class="chat-page">
            <div class="gm-mode-indicator">${toggle}</div>
            <div id="gm-session-header">
                <input type="text" id="session-name" value="On the road">
            </div>
            <div id="messages"></div>
            <input id="user-input">
            <button id="send-btn"></button>
        </main>
    `;
}

function loadChat(options) {
    jest.resetModules();
    setUpDom(options);
    global.marked = require('../marked.min.js').marked;
    global.DOMPurify = require('../dompurify.min.js');
    return require('../chat.js');
}

const page = () => document.querySelector('.chat-page');
const toggle = () => document.getElementById('gm-tools-toggle');

describe('the session tools (issue #206)', () => {
    test('load folds the tools and shows the control', () => {
        const chat = loadChat();
        expect(page().getAttribute('data-session-tools')).toBe('closed');
        expect(toggle().hidden).toBe(false);
        expect(toggle().getAttribute('aria-expanded')).toBe('false');
        expect(chat.sessionToolsOpen()).toBe(false);
    });

    test('the control opens and closes them, and says which', () => {
        const chat = loadChat();
        toggle().click();
        expect(page().getAttribute('data-session-tools')).toBe('open');
        expect(toggle().getAttribute('aria-expanded')).toBe('true');
        expect(chat.sessionToolsOpen()).toBe(true);
        toggle().click();
        expect(page().getAttribute('data-session-tools')).toBe('closed');
        expect(toggle().getAttribute('aria-expanded')).toBe('false');
    });

    test('a page without the control folds nothing', () => {
        const chat = loadChat({ withToggle: false });
        expect(page().hasAttribute('data-session-tools')).toBe(false);
        expect(chat.setSessionToolsOpen(false)).toBe(false);
        expect(chat.sessionToolsOpen()).toBe(true);
    });

    test('a reader at the latest turn stays there when the tools move', () => {
        const chat = loadChat();
        const messages = document.getElementById('messages');
        // jsdom lays nothing out, so the transcript's size is stated.
        Object.defineProperty(messages, 'scrollHeight', { configurable: true, value: 900 });
        Object.defineProperty(messages, 'clientHeight', { configurable: true, value: 300 });
        messages.scrollTop = 600;
        chat.setSessionToolsOpen(true);
        expect(messages.scrollTop).toBe(900);
    });

    test('a reader further up is left where they are', () => {
        const chat = loadChat();
        const messages = document.getElementById('messages');
        Object.defineProperty(messages, 'scrollHeight', { configurable: true, value: 900 });
        Object.defineProperty(messages, 'clientHeight', { configurable: true, value: 300 });
        messages.scrollTop = 100;
        chat.setSessionToolsOpen(true);
        expect(messages.scrollTop).toBe(100);
    });

    test('/save opens the tools at the session name', async () => {
        const chat = loadChat();
        await chat.promptSave();
        expect(chat.sessionToolsOpen()).toBe(true);
        expect(toggle().getAttribute('aria-expanded')).toBe('true');
        expect(document.activeElement).toBe(document.getElementById('session-name'));
    });
});
