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

/** The held-open label, as config/gm-refusals.toml would give it. */
const HELD_LABEL = 'Tools held open by an error';

function setUpDom({ withToggle = true } = {}) {
    const chatConfig = JSON.stringify({
        streamUrl: '/tarmar/gm/stream/',
        saveUrl: '/tarmar/gm/save/',
        deleteUrl: '/tarmar/gm/delete/',
        sessionId: 7,
        mode: 'play',
        sessionToolsHeldOpen: HELD_LABEL,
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
            <form id="chat-form">
                <input id="user-input">
                <button id="send-btn"></button>
            </form>
        </main>
    `;
}

function loadChat(options) {
    jest.resetModules();
    setUpDom(options);
    return requireChat();
}

/** chat.js, required onto the page already set up. */
function requireChat() {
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

afterEach(() => {
    delete window.picker;
    delete global.ResizeObserver;
    jest.restoreAllMocks();
});

/**
 * A transcript box that scrolls as a browser's does: its scrollTop stops at
 * the end, and its height can change. jsdom lays nothing out.
 */
function scrollingBox(messages, { content, height }) {
    let top = 0;
    let shown = height;
    Object.defineProperty(messages, 'scrollHeight', { configurable: true, get: () => content });
    Object.defineProperty(messages, 'clientHeight', { configurable: true, get: () => shown });
    Object.defineProperty(messages, 'scrollTop', {
        configurable: true,
        get: () => top,
        set: (value) => { top = Math.max(0, Math.min(value, content - shown)); },
    });
    return {
        resize(newHeight) {
            shown = newHeight;
            top = Math.min(top, content - shown);
        },
        distanceFromEnd: () => content - top - shown,
    };
}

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

    test('while an error holds them open the control says so, and its own label comes back', async () => {
        const chat = loadChat();
        expect(toggle().textContent).toBe('Session tools');
        nameField().classList.add('error');
        await settle();
        expect(toggle().textContent).toBe(HELD_LABEL);
        toggle().click();
        expect(toggle().textContent).toBe(HELD_LABEL);
        expect(chat.sessionToolsOpen()).toBe(true);

        nameField().classList.remove('error');
        await settle();
        expect(toggle().textContent).toBe('Session tools');
        expect(chat.sessionToolsOpen()).toBe(true);
    });

    test('the control works when a later step of wiring the page throws', () => {
        jest.resetModules();
        setUpDom();
        jest.spyOn(document.getElementById('chat-form'), 'addEventListener')
            .mockImplementation(() => { throw new Error('a later step failed'); });

        expect(requireChat).toThrow('a later step failed');
        expect(page().getAttribute('data-session-tools')).toBe('closed');
        toggle().click();
        expect(page().getAttribute('data-session-tools')).toBe('open');
        expect(toggle().getAttribute('aria-expanded')).toBe('true');
    });
});

describe('the transcript keeps a reader at the latest turn (issue #206)', () => {
    let resized;

    beforeEach(() => {
        resized = null;
        global.ResizeObserver = class {
            constructor(callback) { resized = callback; }

            observe() {}
        };
    });

    test('a reader who scrolled up and then sent stays at the end when the box shrinks', () => {
        jest.resetModules();
        setUpDom();
        const messages = document.getElementById('messages');
        const box = scrollingBox(messages, { content: 900, height: 300 });
        global.fetch = jest.fn(() => new Promise(() => {}));
        const chat = requireChat();
        expect(box.distanceFromEnd()).toBe(0);

        messages.scrollTop = 100;
        messages.dispatchEvent(new Event('scroll'));
        document.getElementById('user-input').value = 'I wait by the door.';
        chat.handleSubmit({ preventDefault() {} });
        // The page's own scroll to the end, which the listener sets aside.
        messages.dispatchEvent(new Event('scroll'));
        expect(box.distanceFromEnd()).toBe(0);

        box.resize(200);
        resized();
        expect(box.distanceFromEnd()).toBe(0);
    });

    test('a reader who scrolled up is left there when the box shrinks', () => {
        jest.resetModules();
        setUpDom();
        const messages = document.getElementById('messages');
        const box = scrollingBox(messages, { content: 900, height: 300 });
        requireChat();

        messages.scrollTop = 100;
        messages.dispatchEvent(new Event('scroll'));
        box.resize(200);
        resized();
        expect(messages.scrollTop).toBe(100);
    });
});
