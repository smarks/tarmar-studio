/**
 * Unit tests for expedition-menu.js: the top bar's menu is shut by Escape,
 * which cancels what was typed in it and not saved, and
 * by a press or the focus going elsewhere, stays open while it shows a
 * refusal or a question, and opens again for a refusal written in it while
 * it was shut.
 *
 * What the menu waits on is drawn here as its owners draw it: the refusal by
 * autosave.js's own class, the question by notify.js's confirmDialog, and
 * the key is api.js's.
 */

const { ESCAPE_KEY } = require('../api.js');
const {
    AUTOSAVE_PUT_BACK_EVENT, AUTOSAVE_REFUSED_CLASS, AUTOSAVE_REFUSED_FIELD,
} = require('../autosave.js');
const {
    init, onElsewhere, showWhatIsAwaited, staysOpen, MENU,
} = require('../expedition-menu.js');

function page({ open = true } = {}) {
    document.body.innerHTML = `
        <details id="menu" data-expedition-menu ${open ? 'open' : ''}>
            <summary id="button">Expedition</summary>
            <div>
                <div id="field" data-field="name"><input type="text" id="name" class="autosave"></div>
                <div id="actions"><button type="button" id="delete">Delete</button></div>
            </div>
        </details>
        <div id="beside"><button type="button" id="end">End</button></div>
        <button type="button" id="elsewhere">+1 day</button>
        <h2 id="words">The stage</h2>`;
    return document.getElementById('menu');
}

function press(key, target = document.body) {
    target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
}

/** A press beginning on something: the browser's pointerdown, which is all
 *  the document hears of a tap on words nothing is bound to, on a tablet. No
 *  click follows it here. */
function touch(target) {
    target.dispatchEvent(new Event('pointerdown', { bubbles: true }));
}

/** Mark the name's field as autosave.js marks one whose save it refused. */
function refuse() {
    document.getElementById('field').classList.add(AUTOSAVE_REFUSED_CLASS);
}

/** Answer Escape's cancelling as autosave.js does; what it was asked. */
function cancelsTyping() {
    const asked = jest.fn(() => {
        document.getElementById('field').classList.remove(AUTOSAVE_REFUSED_CLASS);
    });
    document.getElementById('name').addEventListener(AUTOSAVE_PUT_BACK_EVENT, asked);
    return asked;
}

/** Ask a question beside a button, Delete in the menu when none is named, as
 *  notify.js asks one; its panel. */
function ask(button = 'delete') {
    window.confirmDialog('Sure?', { anchor: document.getElementById(button) });
    return document.querySelector(`.${window.NOTICE_CONFIRM_CLASS}`);
}

/** MutationObserver answers in a microtask. */
const observed = () => Promise.resolve();

describe('the top bar\'s menu', () => {
    test('the page marks its menu as the script looks for it', () => {
        expect(page().matches(MENU)).toBe(true);
    });

    test('Escape shuts it, wherever the focus is', () => {
        const menu = page();
        init();
        press(ESCAPE_KEY, document.getElementById('elsewhere'));
        expect(menu.open).toBe(false);
    });

    test('Escape with the focus inside puts the focus on its button first', () => {
        const menu = page();
        init();
        const button = document.getElementById('button');
        const focused = jest.spyOn(button, 'focus').mockImplementation(() => {
            // The box is left, and so saved, while the menu is still open.
            expect(menu.open).toBe(true);
        });
        const name = document.getElementById('name');
        name.focus();
        press(ESCAPE_KEY, name);
        expect(focused).toHaveBeenCalledTimes(1);
        expect(menu.open).toBe(false);
    });

    test('Escape with the focus elsewhere moves no focus', () => {
        const menu = page();
        init();
        const focused = jest.spyOn(document.getElementById('button'), 'focus');
        const elsewhere = document.getElementById('elsewhere');
        elsewhere.focus();
        press(ESCAPE_KEY, elsewhere);
        expect(focused).not.toHaveBeenCalled();
        expect(document.activeElement).toBe(elsewhere);
        expect(menu.open).toBe(false);
    });

    test.each([
        ['in the name\'s box', () => document.getElementById('name')],
        ['on its button', () => document.getElementById('button')],
        ['on nothing', () => null],
    ])('Escape with the focus %s cancels a refused name before the box is left, and shuts it', (_where, focus) => {
        const menu = page();
        init();
        const asked = cancelsTyping();
        const left = jest.fn(() => { expect(asked).toHaveBeenCalledTimes(1); });
        document.getElementById('name').addEventListener('blur', left);
        refuse();
        const focused = focus();
        if (focused) focused.focus();
        press(ESCAPE_KEY, focused || document.body);
        expect(asked).toHaveBeenCalledTimes(1);
        expect(menu.open).toBe(false);
    });

    test('Escape pressed elsewhere on the page cancels nothing, and leaves a refusal standing', () => {
        const menu = page();
        init();
        const asked = cancelsTyping();
        refuse();
        // The refusal came while the focus was there already.
        const elsewhere = document.getElementById('elsewhere');
        elsewhere.focus();
        press(ESCAPE_KEY, elsewhere);
        expect(asked).not.toHaveBeenCalled();
        expect(menu.open).toBe(true);
    });

    test('Escape cancels a name beside a question, which still holds it open', () => {
        const menu = page();
        init();
        const asked = cancelsTyping();
        refuse();
        ask();
        press(ESCAPE_KEY, document.getElementById('name'));
        expect(asked).toHaveBeenCalledTimes(1);
        expect(menu.open).toBe(true);
    });

    test('what cancels is heard on the page above the box, after the box', () => {
        page();
        init();
        const heard = [];
        document.body.addEventListener(AUTOSAVE_PUT_BACK_EVENT, () => heard.push('page'), { once: true });
        document.getElementById('name').addEventListener(AUTOSAVE_PUT_BACK_EVENT, () => heard.push('box'));
        press(ESCAPE_KEY);
        expect(heard).toEqual(['box', 'page']);
    });

    test('any other key leaves it open', () => {
        const menu = page();
        init();
        press('Enter');
        press('Tab');
        expect(menu.open).toBe(true);
    });

    test('the names it reads are on the page as their owners put them', () => {
        page();
        refuse();
        expect(document.getElementById('field').matches(AUTOSAVE_REFUSED_FIELD)).toBe(true);
        expect(window.AUTOSAVE_REFUSED_FIELD).toBe(AUTOSAVE_REFUSED_FIELD);
        expect(window.ESCAPE_KEY).toBe(ESCAPE_KEY);
        expect(ask().closest(MENU)).not.toBeNull();
    });

    test('a press beginning outside shuts it, with no click to follow', () => {
        const menu = page();
        init();
        touch(document.getElementById('elsewhere'));
        expect(menu.open).toBe(false);
    });

    test('a press beginning on words nothing is bound to shuts it', () => {
        const menu = page();
        init();
        touch(document.getElementById('words'));
        expect(menu.open).toBe(false);
    });

    test('a press inside it, or on its own button, does not shut it', () => {
        const menu = page();
        init();
        touch(document.getElementById('delete'));
        touch(document.getElementById('name'));
        touch(document.getElementById('button'));
        expect(menu.open).toBe(true);
    });

    test('a press outside leaves the box the focus is in before the menu shuts', () => {
        const menu = page();
        init();
        const name = document.getElementById('name');
        name.focus();
        const left = jest.fn(() => {
            // Leaving the box is what saves it, and it is left while the
            // menu is still open.
            expect(menu.open).toBe(true);
        });
        name.addEventListener('blur', left);
        touch(document.getElementById('words'));
        expect(left).toHaveBeenCalledTimes(1);
        expect(document.activeElement).not.toBe(name);
        expect(menu.open).toBe(false);
    });

    test('a press outside with the focus outside takes the focus from nothing', () => {
        const menu = page();
        init();
        const elsewhere = document.getElementById('elsewhere');
        elsewhere.focus();
        touch(document.getElementById('words'));
        expect(document.activeElement).toBe(elsewhere);
        expect(menu.open).toBe(false);
    });

    test('answering a question in it leaves it open, the question gone', () => {
        const menu = page();
        init();
        const no = ask().querySelector('button.secondary');
        // The whole press: it begins on the button, and the click that ends
        // it is what answers, and takes the button off the page.
        touch(no);
        no.click();
        expect(menu.contains(no)).toBe(false);
        expect(staysOpen(menu)).toBe(false);
        expect(menu.open).toBe(true);
    });

    test('the focus going outside shuts it, and the focus inside does not', () => {
        const menu = page();
        init();
        document.getElementById('name').focus();
        document.getElementById('delete').focus();
        expect(menu.open).toBe(true);
        document.getElementById('elsewhere').focus();
        expect(menu.open).toBe(false);
    });

    test('shut already, a press or a key elsewhere opens nothing', () => {
        const menu = page({ open: false });
        init();
        touch(document.getElementById('elsewhere'));
        press(ESCAPE_KEY);
        expect(menu.open).toBe(false);
    });

    test.each([
        ['a save it refused', refuse],
        ['a question it asked', () => ask()],
    ])('it stays open while it shows %s', (_what, show) => {
        const menu = page();
        init();
        show();
        expect(staysOpen(menu)).toBe(true);
        document.getElementById('elsewhere').focus();
        press(ESCAPE_KEY, document.getElementById('elsewhere'));
        touch(document.getElementById('elsewhere'));
        touch(document.getElementById('words'));
        document.getElementById('elsewhere').focus();
        expect(menu.open).toBe(true);
    });

    test('End beside it in the bar is elsewhere: a press on it shuts the menu, and its question does not hold it open', () => {
        const menu = page();
        init();
        touch(document.getElementById('end'));
        expect(menu.open).toBe(false);
        menu.open = true;
        expect(ask('end').closest(MENU)).toBeNull();
        expect(staysOpen(menu)).toBe(false);
        // The question took the focus, which is not in the menu.
        expect(menu.open).toBe(false);
    });

    test('once the refusal is cleared it shuts as before', () => {
        const menu = page();
        init();
        refuse();
        press(ESCAPE_KEY);
        expect(menu.open).toBe(true);
        document.getElementById('field').classList.remove(AUTOSAVE_REFUSED_CLASS);
        expect(staysOpen(menu)).toBe(false);
        press(ESCAPE_KEY);
        expect(menu.open).toBe(false);
    });

    test('a refusal written in it while it is shut opens it again', async () => {
        const menu = page();
        init();
        // The press outside that left the name's box shut the menu; the
        // server's refusal of the name comes back after.
        touch(document.getElementById('elsewhere'));
        expect(menu.open).toBe(false);
        refuse();
        await observed();
        expect(menu.open).toBe(true);
    });

    test('a class changed in it that is no refusal opens nothing', async () => {
        const menu = page({ open: false });
        init();
        document.getElementById('field').classList.add('saving');
        document.getElementById('field').classList.add('saved');
        await observed();
        expect(menu.open).toBe(false);
        showWhatIsAwaited(menu);
        expect(menu.open).toBe(false);
    });

    test('a page with no menu is left alone', () => {
        document.body.innerHTML = '<button type="button" id="elsewhere">+1 day</button>';
        expect(() => init()).not.toThrow();
        expect(() => {
            touch(document.getElementById('elsewhere'));
            press(ESCAPE_KEY);
            onElsewhere({ target: null });
        }).not.toThrow();
    });
});
