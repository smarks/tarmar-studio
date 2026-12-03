/**
 * The session's tools on a phone (issue #206).
 *
 * The session search, the mode's description, the session's name and the
 * command bar fold behind the mode strip's "Session tools" control. chat.css
 * folds them from the first paint on the mark base.html sets when scripts
 * run; chat.js says which way they are in the page's data-session-tools and
 * the control's aria-expanded, always together; /save opens them when it
 * sends the reader to the name field; and they stay open, or open, while
 * anything in them shows an error, which folded would go unseen.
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
        ? '<button type="button" id="gm-tools-toggle" aria-controls="session-menu-picker gm-session-header" aria-expanded="false">Session tools</button>'
        : '';
    document.body.innerHTML = `
        <script id="chat-config" type="application/json">${chatConfig}<\/script>
        <main class="chat-page">
            <div class="gm-mode-indicator">${toggle}</div>
            <div class="picker" id="session-menu-picker" data-picker>
                <div data-picker-body><p data-picker-status>3 sessions</p></div>
            </div>
            <div id="gm-session-header">
                <div class="session-name-field" data-field="name">
                    <input type="text" id="session-name" value="On the road">
                </div>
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
    window.picker = require('../picker.js');
    return require('../chat.js');
}

const page = () => document.querySelector('.chat-page');
const toggle = () => document.getElementById('gm-tools-toggle');
const nameField = () => document.querySelector('#gm-session-header [data-field]');

/** Let the MutationObserver's callbacks run. */
const settle = () => new Promise((resolve) => { setTimeout(resolve, 0); });

afterEach(() => { delete window.picker; });

describe('the session tools (issue #206)', () => {
    test('load says the tools are folded', () => {
        const chat = loadChat();
        expect(page().getAttribute('data-session-tools')).toBe('closed');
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

    test('they do not close while a field in them shows an error', () => {
        const chat = loadChat();
        toggle().click();
        nameField().classList.add('error');
        window.showFieldError(nameField(), 'The name could not be saved');
        toggle().click();
        expect(chat.sessionToolsOpen()).toBe(true);
        expect(toggle().getAttribute('aria-expanded')).toBe('true');
        expect(page().getAttribute('data-session-tools')).toBe('open');
    });

    test('a failed save while they are folded opens them', async () => {
        const chat = loadChat();
        expect(chat.sessionToolsOpen()).toBe(false);
        nameField().classList.add('error');
        await settle();
        expect(chat.sessionToolsOpen()).toBe(true);
        expect(toggle().getAttribute('aria-expanded')).toBe('true');
    });

    test('a failed session search while they are folded opens them', async () => {
        const chat = loadChat();
        document.querySelector('[data-picker-status]')
            .setAttribute(window.picker.FAILED_ATTRIBUTE, '');
        await settle();
        expect(chat.sessionToolsOpen()).toBe(true);
        expect(toggle().getAttribute('aria-expanded')).toBe('true');
    });

    test('once the error clears they close again', () => {
        const chat = loadChat();
        nameField().classList.add('error');
        chat.setSessionToolsOpen(true);
        nameField().classList.remove('error');
        toggle().click();
        expect(chat.sessionToolsOpen()).toBe(false);
        expect(toggle().getAttribute('aria-expanded')).toBe('false');
    });
});
