/**
 * Unit tests for expedition-menu.js: the top bar's menu is shut by Escape and
 * by a press or the focus going elsewhere, stays open while it shows a
 * refusal or a question, and opens again for a refusal written in it while
 * it was shut.
 */

const {
    init, onKeydown, onElsewhere, showWhatIsAwaited, staysOpen, MENU,
} = require('../expedition-menu.js');

/** A stand-in for the id expedition.js gives the sheet drawer. */
const DRAWER = 'the-drawer';

function page({ open = true } = {}) {
    document.body.innerHTML = `
        <details id="menu" data-expedition-menu ${open ? 'open' : ''}>
            <summary id="button">Expedition</summary>
            <div>
                <div id="field" data-field="name"><input type="text" id="name"></div>
                <div id="actions"><button type="button" id="end">End</button></div>
            </div>
        </details>
        <button type="button" id="elsewhere">Sheet</button>
        <div id="${DRAWER}" hidden></div>`;
    return document.getElementById('menu');
}

function press(key, target = document.body) {
    target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
}

/** MutationObserver answers in a microtask. */
const observed = () => Promise.resolve();

beforeEach(() => {
    window.expedition = { DRAWER_ID: DRAWER };
});
afterEach(() => {
    delete window.expedition;
});

describe('the top bar\'s menu', () => {
    test('the page marks its menu as the script looks for it', () => {
        expect(page().matches(MENU)).toBe(true);
    });

    test('Escape shuts it, wherever the focus is', () => {
        const menu = page();
        init();
        press('Escape', document.getElementById('elsewhere'));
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
        press('Escape', name);
        expect(focused).toHaveBeenCalledTimes(1);
        expect(menu.open).toBe(false);
    });

    test('Escape with the focus elsewhere moves no focus', () => {
        const menu = page();
        init();
        const focused = jest.spyOn(document.getElementById('button'), 'focus');
        const elsewhere = document.getElementById('elsewhere');
        elsewhere.focus();
        press('Escape', elsewhere);
        expect(focused).not.toHaveBeenCalled();
        expect(document.activeElement).toBe(elsewhere);
        expect(menu.open).toBe(false);
    });

    test('any other key leaves it open', () => {
        const menu = page();
        init();
        press('Enter');
        press('Tab');
        expect(menu.open).toBe(true);
    });

    test('Escape is the sheet drawer\'s while the drawer is open', () => {
        const menu = page();
        init();
        document.getElementById(DRAWER).hidden = false;
        press('Escape');
        expect(menu.open).toBe(true);
        document.getElementById(DRAWER).hidden = true;
        press('Escape');
        expect(menu.open).toBe(false);
    });

    test('Escape shuts it on a page whose drawer the script cannot name', () => {
        const menu = page();
        delete window.expedition;
        document.getElementById(DRAWER).hidden = false;
        onKeydown(new KeyboardEvent('keydown', { key: 'Escape' }));
        expect(menu.open).toBe(false);
    });

    test('a press outside shuts it, and a press inside does not', () => {
        const menu = page();
        init();
        document.getElementById('end').click();
        document.getElementById('name').click();
        expect(menu.open).toBe(true);
        document.getElementById('elsewhere').click();
        expect(menu.open).toBe(false);
    });

    test('a press on something in it that the press takes off the page does not shut it', () => {
        // A question's No: notify.js removes the question, its buttons with
        // it, before the press reaches the document.
        const menu = page();
        init();
        const question = document.createElement('div');
        question.className = 'notice notice-confirm';
        const no = document.createElement('button');
        no.type = 'button';
        no.addEventListener('click', () => question.remove());
        question.append(no);
        document.getElementById('actions').append(question);
        no.click();
        expect(menu.contains(no)).toBe(false);
        expect(staysOpen(menu)).toBe(false);
        expect(menu.open).toBe(true);
    });

    test('the focus going outside shuts it, and the focus inside does not', () => {
        const menu = page();
        init();
        document.getElementById('name').focus();
        document.getElementById('end').focus();
        expect(menu.open).toBe(true);
        document.getElementById('elsewhere').focus();
        expect(menu.open).toBe(false);
    });

    test('shut already, a press or a key elsewhere opens nothing', () => {
        const menu = page({ open: false });
        init();
        document.getElementById('elsewhere').click();
        press('Escape');
        expect(menu.open).toBe(false);
    });

    test.each([
        ['a save it refused', () => document.getElementById('field').classList.add('error')],
        ['a question it asked', () => {
            const question = document.createElement('div');
            question.className = 'notice notice-confirm';
            document.getElementById('actions').append(question);
        }],
    ])('it stays open while it shows %s', (_what, show) => {
        const menu = page();
        init();
        show();
        expect(staysOpen(menu)).toBe(true);
        press('Escape');
        document.getElementById('elsewhere').click();
        document.getElementById('elsewhere').focus();
        expect(menu.open).toBe(true);
    });

    test('once the refusal is cleared it shuts as before', () => {
        const menu = page();
        init();
        const field = document.getElementById('field');
        field.classList.add('error');
        press('Escape');
        expect(menu.open).toBe(true);
        field.classList.remove('error');
        expect(staysOpen(menu)).toBe(false);
        press('Escape');
        expect(menu.open).toBe(false);
    });

    test('a refusal written in it while it is shut opens it again', async () => {
        const menu = page();
        init();
        // The press outside that left the name's box shut the menu; the
        // server's refusal of the name comes back after.
        document.getElementById('elsewhere').click();
        expect(menu.open).toBe(false);
        document.getElementById('field').classList.add('error');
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
        document.body.innerHTML = '<button type="button" id="elsewhere">Sheet</button>';
        expect(() => init()).not.toThrow();
        expect(() => {
            document.getElementById('elsewhere').click();
            press('Escape');
            onElsewhere({ target: null });
        }).not.toThrow();
    });
});
