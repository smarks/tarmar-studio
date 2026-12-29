/**
 * Unit tests for expedition-roll.js: what the number in a roll's box comes to
 * is looked up in the bands the server sent, and what accepts it is on only
 * for a number the dice can show; and for the address expedition.js posts to
 * when the button pressed names its own; and, for several rolls that wait
 * together, for the one Accept all they share, what it sends, and where a
 * number typed and the keyboard are once a row has gone.
 */

const { resolvedJsonResponse: jsonResponse, flush, NextTaskChannel } = require('./test-helpers');

window.MessageChannel = NextTaskChannel;

/** How long after one press expedition.js takes another for the second half
 *  of a double press, and how far from it. */
const DOUBLE_PRESS_MS = 500;
const FINGER_PX = 44;

/**
 * Press a control as a browser reports it: the mouse going down and the click,
 * or by the keyboard the click alone, which has no `detail` and no place.
 * @returns {boolean} whether the page let the click through
 */
function pressOn(control, { at, x = 100, y = 100, key = false }) {
    const event = (type) => Object.defineProperty(new MouseEvent(type, {
        bubbles: true, cancelable: true, detail: key ? 0 : 1, clientX: key ? 0 : x, clientY: key ? 0 : y,
    }), 'timeStamp', { value: at });
    if (!key) control.dispatchEvent(event('mousedown'));
    return control.dispatchEvent(event('click'));
}

const CANNOT = 'configured: these dice cannot show that';
const BANDS = [[1, 1, 'Fumble', false], [2, 11, 'Miss', false], [12, 19, 'Hit', false], [20, 20, 'Critical', false]];

/** A roll as the server draws it (expeditions/_roll.html). */
const roll = (value, bands = BANDS, thrown = '1-14', of = 'k') => `
    <div id="rolls" data-expedition-focus-after="heading"><div data-roll tabindex="-1" data-focus-key="roll" data-expedition-row="roll" data-expedition-row-of="${of}" data-bands='${JSON.stringify(bands)}' data-cannot-show="${CANNOT}">
        <form action="/again/" data-expedition-action><button type="submit" id="again" data-expedition-press-again data-focus-key="again">Roll</button></form>
        <form action="/accept/" data-expedition-action data-expedition-typed-for="k,${thrown}">
            <input type="hidden" name="key" value="k">
            <input type="number" name="total" value="${value}" data-focus-key="total">
            <button type="submit" id="accept" data-focus-key="accept" data-roll-accept>Accept</button>
            <button type="submit" id="accept-all" data-focus-key="accept-all" data-roll-accept formaction="/accept-all/">Accept all</button>
        </form>
        <p data-roll-verdict aria-live="polite"></p>
    </div></div>`;

const verdict = () => document.querySelector('[data-roll-verdict]').textContent;
const accepts = () => [...document.querySelectorAll('[data-roll-accept]')].map((button) => !button.disabled);
/** Whether a button is away: hidden, and disabled so that Enter sends nothing. */
const isAway = (button) => {
    expect(button.hidden).toBe(button.disabled);
    return button.hidden;
};

function type(value) {
    const box = document.querySelector('input[name="total"]');
    box.value = value;
    box.dispatchEvent(new Event('input', { bubbles: true }));
}

/** Say the reader pressed Tab, as they do to come to another control. */
const pressTab = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));

// init() listens on the document, which outlives each test's page.
let documentListeners = [];
beforeEach(() => {
    const addListener = document.addEventListener.bind(document);
    jest.spyOn(document, 'addEventListener').mockImplementation((...listener) => {
        documentListeners.push(listener);
        addListener(...listener);
    });
});
afterEach(() => {
    documentListeners.forEach((listener) => document.removeEventListener(...listener));
    documentListeners = [];
    document.addEventListener.mockRestore();
});

describe('a roll waiting to be accepted', () => {
    const { init, refresh } = require('../expedition-roll.js');

    beforeAll(() => init());
    beforeEach(() => {
        document.body.innerHTML = roll(14);
        refresh(document);
    });

    test('says what the number showing does', () => {
        expect(verdict()).toBe('Hit');
        expect(accepts()).toEqual([true, true]);
    });

    test.each([['1', 'Fumble'], ['2', 'Miss'], ['11', 'Miss'], ['12', 'Hit'], ['20', 'Critical']])(
        '%s typed is said to be a %s', (typed, words) => {
            type(typed);
            expect(verdict()).toBe(words);
            expect(accepts()).toEqual([true, true]);
        },
    );

    test.each(['0', '21', '-3', '', '4.5'])('%p cannot be accepted, and why is said', (typed) => {
        type(typed);
        expect(verdict()).toBe(CANNOT);
        expect([...document.querySelectorAll('[data-roll-accept]')].map(isAway)).toEqual([true, true]);
        type('12');
        expect(verdict()).toBe('Hit');
        expect([...document.querySelectorAll('[data-roll-accept]')].map(isAway)).toEqual([false, false]);
    });

    test('the line is written only when its words change', () => {
        const written = new MutationObserver(() => {});
        written.observe(document.querySelector('[data-roll-verdict]'), { childList: true });
        type('15');
        expect(written.takeRecords()).toHaveLength(0);
        type('3');
        expect(written.takeRecords().length).toBeGreaterThan(0);
    });

    test('a number somebody dies of is marked, and no longer once another is typed', () => {
        document.body.innerHTML = roll(9, [[3, 12, 'lives', false], [13, 18, 'dies', true]]);
        refresh(document);
        const marked = () => document.querySelector('[data-roll]').hasAttribute('data-roll-grave');
        expect([verdict(), marked()]).toEqual(['lives', false]);
        type('13');
        expect([verdict(), marked()]).toEqual(['dies', true]);
        type('19');
        expect([verdict(), marked()]).toEqual([CANNOT, false]);
        type('12');
        expect([verdict(), marked()]).toEqual(['lives', false]);
    });

    test('one that waits for a choice is left as the server drew it, off, its words kept', () => {
        document.body.innerHTML = roll('', []).replace('data-roll ', 'data-roll data-roll-waiting ')
            .replaceAll('data-roll-accept', 'disabled data-roll-accept')
            .replace('aria-live="polite">', 'aria-live="polite">Choose a response');
        refresh(document);
        type('12');
        expect(verdict()).toBe('Choose a response');
        expect(accepts()).toEqual([false, false]);
    });

    test('another box typed in changes nothing', () => {
        document.body.insertAdjacentHTML('beforeend', '<input type="number" name="total" id="elsewhere">');
        const box = document.getElementById('elsewhere');
        box.value = '1';
        box.dispatchEvent(new Event('input', { bubbles: true }));
        expect(verdict()).toBe('Hit');
    });
});

describe('the button pressed says where the form is sent', () => {
    afterEach(() => jest.useRealTimers());

    beforeEach(() => {
        jest.useFakeTimers();
        jest.resetModules();
        document.body.innerHTML = `
            <main id="expedition-dashboard">
                <p role="status" data-expedition-status></p>
                <div data-expedition-panel="combat">${roll(14)}</div>
            </main>`;
        global.fetch = jest.fn(() => jsonResponse({ success: true, panels: { combat: roll(3) }, said: '' }));
        require('../expedition-roll.js');
        require('../expedition.js').init();
    });

    test.each([['accept', '/accept/'], ['accept-all', '/accept-all/']])('%s', async (button, address) => {
        document.getElementById(button).click();
        await jest.advanceTimersByTimeAsync(DOUBLE_PRESS_MS);
        const [url, request] = global.fetch.mock.calls[0];
        expect(new URL(url, 'http://localhost').pathname).toBe(address);
        expect(JSON.parse(request.body)).toEqual({ key: 'k', total: '14' });
        // The roll drawn in its place says what its own number does.
        expect(verdict()).toBe('Miss');
    });

    test.each(['accept', 'accept-all'])('%s refused keeps the number typed, unless the roll has changed', async (button) => {
        const refused = async (drawn) => {
            global.fetch = jest.fn(() => jsonResponse(
                { error: 'moved on', panels: { combat: drawn } }, { ok: false, status: 409 },
            ));
            document.getElementById(button).click();
            await jest.advanceTimersByTimeAsync(DOUBLE_PRESS_MS);
            return document.querySelector('input[name="total"]').value;
        };
        type('1');
        expect(await refused(roll(14))).toBe('1');
        expect(verdict()).toBe('Fumble');
        expect(await refused(roll(3, BANDS, '2-3'))).toBe('3');
        expect(verdict()).toBe('Miss');
    });
});

describe('one roll whose place the blow\'s next die takes', () => {
    const at = (id) => document.getElementById(id);
    const wait = (time) => jest.advanceTimersByTimeAsync(time);
    const bench = (dice) => `<h3 id="heading" tabindex="-1" data-focus-key="heading">Workbench</h3>${dice}
        <form action="/next/" data-expedition-action><button type="submit" id="next" data-focus-key="next">Next actor</button></form>`;
    const damage = roll(3, BANDS, '1-3', 'damage');

    /** Answer each post `after` milliseconds late, with the next of these. */
    function answers(after, ...benches) {
        global.fetch = jest.fn(() => new Promise((resolve) => {
            const drawn = bench(benches.shift());
            setTimeout(() => resolve(jsonResponse(
                { success: true, panels: { combat: drawn }, said: 'done' },
            )), after);
        }));
    }

    beforeEach(() => {
        jest.useFakeTimers();
        jest.resetModules();
        document.body.innerHTML = `
            <main id="expedition-dashboard">
                <p role="status" data-expedition-status></p>
                <div data-expedition-panel="combat">${bench(roll(14))}</div>
            </main>`;
        require('../expedition-roll.js');
        require('../expedition.js').init();
    });

    afterEach(() => jest.useRealTimers());

    const damageStands = () => document.querySelector('[data-expedition-row-of="damage"]');

    test.each([
        ['accept', 0], ['accept', 3000], ['accept-all', 0], ['accept-all', 3000],
    ])('%s pressed twice, answered after %i ms, takes one die and leaves the keyboard on the next', async (id, after) => {
        answers(after, damage, '');
        at(id).focus();
        pressOn(at(id), { at: 1000 });
        await wait(200);
        expect(Boolean(damageStands())).toBe(!after);
        pressOn(at(id), { at: 1200 });
        await wait(after);
        // A third is a double press with the second, however long after the
        // first.
        pressOn(at(id), { at: 1200 + DOUBLE_PRESS_MS });
        expect(global.fetch).toHaveBeenCalledTimes(1);
        expect(document.activeElement).toBe(damageStands());
        pressOn(at(id), { at: 1201 + DOUBLE_PRESS_MS * 2 });
        expect(global.fetch).toHaveBeenCalledTimes(2);
    });

    test('the second half is known by its place: whatever stands there, and nothing elsewhere', async () => {
        let now = 0;
        const press = async ({ after = 100, ...second }) => {
            now += 10000;
            document.querySelector('[data-expedition-panel="combat"]').innerHTML = bench(roll(14));
            answers(0, damage, '');
            pressOn(at('accept'), { at: now });
            await wait(0);
            const heard = pressOn(at('next'), { at: now + after, ...second });
            await wait(0);
            return [heard, global.fetch.mock.calls.length];
        };
        expect(await press({})).toEqual([false, 1]);
        expect(await press({ x: 100 + FINGER_PX })).toEqual([false, 1]);
        // A form that posts lets no click through; the second post says the
        // press was heard.
        expect((await press({ x: 101 + FINGER_PX }))[1]).toBe(2);
        expect((await press({ y: 101 + FINGER_PX }))[1]).toBe(2);
        expect((await press({ after: 1 + DOUBLE_PRESS_MS }))[1]).toBe(2);
    });

    test('the mouse going down on what came there takes no focus and opens nothing', async () => {
        answers(0, '');
        pressOn(at('accept'), { at: 1000 });
        await wait(0);
        const down = (time) => {
            const event = new MouseEvent('mousedown', { bubbles: true, cancelable: true, detail: 2, clientX: 100, clientY: 100 });
            Object.defineProperty(event, 'timeStamp', { value: time });
            return at('next').dispatchEvent(event);
        };
        expect(down(1100)).toBe(false);
        expect(down(1101 + DOUBLE_PRESS_MS)).toBe(true);
    });

    describe('a press on words, which nothing is bound to', () => {
        let heard;
        beforeEach(() => {
            document.body.insertAdjacentHTML('beforeend', '<p id="words" tabindex="-1">Some words</p>');
            heard = jest.fn();
            at('words').addEventListener('mousedown', heard);
            at('words').addEventListener('click', heard);
        });

        test('does nothing as the second half of a control\'s, the page having moved', () => {
            answers(0, '');
            pressOn(at('accept'), { at: 1000 });
            expect(pressOn(at('words'), { at: 1100 })).toBe(false);
            expect(heard).not.toHaveBeenCalled();
            expect(pressOn(at('words'), { at: 1101 + DOUBLE_PRESS_MS })).toBe(true);
            expect(heard).toHaveBeenCalledTimes(2);
        });

        test('is heard at once elsewhere, so what it shuts is shut', () => {
            answers(0, '');
            pressOn(at('accept'), { at: 1000 });
            expect(pressOn(at('words'), { at: 1100, x: 101 + FINGER_PX })).toBe(true);
            expect(heard).toHaveBeenCalledTimes(2);
        });

        test('is heard twice over, no control pressed just before, so it selects a word', () => {
            for (const time of [1000, 1100]) expect(pressOn(at('words'), { at: time })).toBe(true);
            expect(heard).toHaveBeenCalledTimes(4);
        });
    });

    test('a second Enter works nothing the script gave the focus to, and what the reader went to at once', async () => {
        // Refused, the roll thrown again elsewhere: the focus is on Accept,
        // which would now take a number nobody has read.
        global.fetch = jest.fn(() => jsonResponse(
            { error: 'moved on', panels: { combat: bench(roll(3, BANDS, '2-3')) } }, { ok: false, status: 409 },
        ));
        at('accept').focus();
        pressOn(at('accept'), { at: 1000, key: true });
        await wait(0);
        expect(document.activeElement).toBe(at('accept'));
        pressOn(at('accept'), { at: 1100, key: true });
        await wait(0);
        expect(global.fetch).toHaveBeenCalledTimes(1);
        pressTab();
        at('next').focus();
        pressOn(at('next'), { at: 1150, key: true });
        expect(global.fetch).toHaveBeenCalledTimes(2);
    });

    test('a press that asked first is the one that answered yes', async () => {
        document.querySelector('[data-expedition-panel="combat"]').innerHTML = `${bench('')}
            <form action="/end/" data-expedition-action data-expedition-confirm="End it?"><button type="submit" id="end">End</button></form>
            <button type="button" id="yes">Yes</button>`;
        let yes;
        window.confirmDialog = jest.fn(() => new Promise((resolve) => { yes = resolve; }));
        at('yes').addEventListener('click', () => yes(true));
        answers(0, '');
        try {
            pressOn(at('end'), { at: 1000, y: 100 });
            await wait(0);
            pressOn(at('yes'), { at: 5000, y: 300 });
            await wait(0);
            expect(global.fetch).toHaveBeenCalledTimes(1);
            pressOn(at('next'), { at: 5100, y: 300 });
            expect(global.fetch).toHaveBeenCalledTimes(1);
        } finally {
            delete window.confirmDialog;
        }
    });

    test('the last die accepted leaves the keyboard on the heading', async () => {
        answers(0, '');
        at('accept').focus();
        at('accept').click();
        await wait(DOUBLE_PRESS_MS);
        expect(document.activeElement).toBe(at('heading'));
    });

    test('Roll is drawn as it is answered, and is ready to press again', async () => {
        answers(0, roll(9, BANDS, '2-9'), roll(5, BANDS, '3-5'));
        for (const thrown of ['9', '5']) {
            at('again').focus();
            at('again').click();
            await wait(0);
            expect(document.querySelector('input[name="total"]').value).toBe(thrown);
            expect(document.activeElement).toBe(at('again'));
        }
    });

    test('Roll pressed again at once, in the same place, throws again', async () => {
        answers(0, roll(9, BANDS, '2-9'), roll(5, BANDS, '3-5'));
        pressOn(at('again'), { at: 1000 });
        await wait(0);
        pressOn(at('again'), { at: 1100 });
        await wait(0);
        expect(document.querySelector('input[name="total"]').value).toBe('5');
    });

    test.each([['the mouse', {}], ['Enter', { key: true }]])('any other control pressed twice by %s, answered between the two, posts once', async (by, how) => {
        answers(0, '');
        at('next').focus();
        pressOn(at('next'), { at: 1000, ...how });
        await wait(0);
        pressOn(at('next'), { at: 1100, ...how });
        await wait(0);
        expect(global.fetch).toHaveBeenCalledTimes(1);
        pressOn(at('next'), { at: 1101 + DOUBLE_PRESS_MS, ...how });
        expect(global.fetch).toHaveBeenCalledTimes(2);
    });

    describe('a control whose press cannot be undone, drawn where another was pressed', () => {
        const nextTurn = `<form action="/turn/" data-expedition-action>
            <button type="submit" id="turn" data-expedition-no-undo>Next turn</button></form>`;
        const now = () => performance.now();

        /** Press Accept, its answer `after` milliseconds late, drawing both. */
        async function drawnAfter(after) {
            answers(after, nextTurn, '');
            pressOn(at('accept'), { at: now() });
            await wait(after);
            expect(at('turn')).not.toBeNull();
        }

        test('takes no press made there until it has stood half a second, however late the answer', async () => {
            await drawnAfter(3000);
            expect(pressOn(at('turn'), { at: now() + 100 })).toBe(false);
            expect(global.fetch).toHaveBeenCalledTimes(1);
            pressOn(at('turn'), { at: now() + 101 + DOUBLE_PRESS_MS });
            expect(global.fetch).toHaveBeenCalledTimes(2);
        });

        test('any other control is heard as soon as the first press is long past', async () => {
            await drawnAfter(3000);
            pressOn(at('next'), { at: now() + 100 });
            expect(global.fetch).toHaveBeenCalledTimes(2);
        });

        test('takes a press at once elsewhere on the screen', async () => {
            await drawnAfter(3000);
            pressOn(at('turn'), { at: now() + 100, y: 101 + FINGER_PX });
            expect(global.fetch).toHaveBeenCalledTimes(2);
        });

        test('a page can ask whether it would be taken yet', async () => {
            await drawnAfter(3000);
            const { pressedLately } = window.expedition;
            expect([pressedLately(now()), pressedLately(now(), true)]).toEqual([false, true]);
            expect(pressedLately(now() + 1 + DOUBLE_PRESS_MS, true)).toBe(false);
        });
    });

    test('a press made while the answer is awaited counts, though it posts nothing', async () => {
        answers(1000, '');
        pressOn(at('accept'), { at: 1000 });
        pressOn(at('accept'), { at: 1850 });
        await wait(1000);
        pressOn(at('next'), { at: 2244 });
        expect(global.fetch).toHaveBeenCalledTimes(1);
    });

    test('so does one the browser refused to send', async () => {
        answers(0, '');
        document.querySelector('input[name="total"]').required = true;
        document.querySelector('input[name="total"]').value = '';
        pressOn(at('accept'), { at: 1000 });
        pressOn(at('next'), { at: 1100 });
        expect(global.fetch).not.toHaveBeenCalled();
    });

    test('an Enter is a press of its own once something is typed, and two bare ones count once', async () => {
        answers(0, '', '', '');
        at('next').focus();
        pressOn(at('next'), { at: 1000, key: true });
        await wait(0);
        at('next').dispatchEvent(new InputEvent('input', { bubbles: true }));
        pressOn(at('next'), { at: 1100, key: true });
        await wait(0);
        expect(global.fetch).toHaveBeenCalledTimes(2);
        pressOn(at('next'), { at: 1200, key: true });
        expect(global.fetch).toHaveBeenCalledTimes(2);
    });

    test.each([['the mouse', {}], ['Enter', { key: true }]])('the second half of a press that asks, by %s, does not answer yes', async (by, how) => {
        document.querySelector('[data-expedition-panel="combat"]').innerHTML = `
            <form action="/end/" data-expedition-action data-expedition-confirm="End it?"><button type="submit" id="end">End</button></form>
            <button type="button" id="yes">Yes</button>`;
        const yes = jest.fn();
        at('yes').addEventListener('click', yes);
        window.confirmDialog = jest.fn(() => { at('yes').focus(); return new Promise(() => {}); });
        try {
            at('end').focus();
            pressOn(at('end'), { at: 1000, ...how });
            await wait(0);
            pressOn(at('yes'), { at: 1100, ...how });
            expect(yes).not.toHaveBeenCalled();
            pressOn(at('yes'), { at: 1101 + DOUBLE_PRESS_MS, ...how });
            expect(yes).toHaveBeenCalledTimes(1);
        } finally {
            delete window.confirmDialog;
        }
    });

    test('a button no script here hears, outside the dashboard, is pressed once like any other', () => {
        document.body.insertAdjacentHTML('afterbegin', '<button type="button" id="outside">Menu</button><a href="#there" id="link">Link</a>');
        const heard = jest.fn();
        at('outside').addEventListener('click', heard);
        at('link').addEventListener('click', heard);
        at('outside').focus();
        pressOn(at('outside'), { at: 1000, key: true });
        pressOn(at('outside'), { at: 1100, key: true });
        expect(heard).toHaveBeenCalledTimes(1);
        // The menu opened, its item reached with Tab.
        pressTab();
        at('link').focus();
        pressOn(at('link'), { at: 1200, key: true });
        expect(heard).toHaveBeenCalledTimes(2);
    });

    test.each(['link', 'fold'])('a %s moves the page, and the second half of its press does nothing', (id) => {
        document.body.insertAdjacentHTML('afterbegin', '<a href="#there" id="link">Link</a><details><summary id="fold">Fold</summary></details>');
        answers(0, '');
        pressOn(at(id), { at: 1000 });
        pressOn(at('accept'), { at: 1100 });
        expect(global.fetch).not.toHaveBeenCalled();
        pressOn(at('accept'), { at: 1101 + DOUBLE_PRESS_MS });
        expect(global.fetch).toHaveBeenCalledTimes(1);
    });

    test('Enter or Space held down repeats nothing, but where it writes', () => {
        document.body.insertAdjacentHTML('afterbegin', '<textarea id="notes"></textarea><input type="text" id="name">');
        const lets = (id, key, repeat) => at(id).dispatchEvent(new KeyboardEvent('keydown', {
            key, repeat, bubbles: true, cancelable: true,
        }));
        for (const id of ['again', 'accept', 'next']) {
            for (const key of ['Enter', ' ']) expect([lets(id, key, false), lets(id, key, true)]).toEqual([true, false]);
        }
        expect([lets('name', 'Enter', true), lets('name', ' ', true), lets('name', 'a', true)]).toEqual([false, true, true]);
        expect([lets('notes', 'Enter', true), lets('notes', ' ', true)]).toEqual([true, true]);
    });

    test('Roll come to by the second half of an Accept does nothing', async () => {
        answers(0, damage);
        pressOn(at('accept'), { at: 1000 });
        await wait(0);
        pressOn(at('again'), { at: 1100 });
        expect(global.fetch).toHaveBeenCalledTimes(1);
    });

    test('a box chosen by its label is pressed where the label was', async () => {
        document.querySelector('[data-expedition-panel="combat"]').innerHTML = `${bench('')}
            <form action="/choose/" data-expedition-action data-workbench-form><label id="label"><input type="radio" name="letter" value="A">A</label></form>`;
        const form = document.querySelector('form[action="/choose/"]');
        form.addEventListener('change', () => form.requestSubmit());
        answers(0, '');
        pressOn(at('label'), { at: 1000 });
        await wait(0);
        expect(global.fetch).toHaveBeenCalledTimes(1);
        pressOn(at('next'), { at: 1100 });
        expect(global.fetch).toHaveBeenCalledTimes(1);
    });

    test('nothing else waits: Roll, and any other form, right after an Accept', async () => {
        answers(0, damage, roll(5, BANDS, '2-5', 'damage'), '');
        at('accept').click();
        await wait(0);
        at('again').click();
        await wait(0);
        expect(document.querySelector('input[name="total"]').value).toBe('5');
        at('next').click();
        await wait(0);
        expect(global.fetch).toHaveBeenCalledTimes(3);
        expect(document.querySelector('[data-roll]')).toBeNull();
        await wait(DOUBLE_PRESS_MS);
    });

    test('while it waits nothing is said, nothing about the focused button changes, and Tab keeps its place', async () => {
        answers(3000, damage);
        at('accept').focus();
        const changed = [];
        const heard = new MutationObserver((records) => {
            changed.push(...records.map((record) => record.attributeName || 'live'));
        });
        heard.observe(document.querySelector('[role="status"]'), { childList: true, characterData: true, subtree: true });
        heard.observe(document.querySelector('[data-roll-verdict]'), { childList: true, characterData: true, subtree: true });
        heard.observe(at('accept'), { attributes: true });
        at('accept').click();
        await wait(200);
        at('accept').click();
        await wait(1000);
        expect(changed).toEqual([]);
        at('next').focus();
        await wait(3000);
        expect(document.activeElement).toBe(at('next'));
    });
});

const WHY_NOT = 'configured: a number above cannot be shown';
const D6 = [[1, 1, 'Comes to 3'], [2, 6, 'Comes to more']];

/** One row of a set (expeditions/_roll.html inside _roll_set.html). `thrown`
 *  is the roll as it stands: how often it was thrown, and its face. */
const row = (who, thrown = '1-4') => `
    <div data-roll tabindex="-1" data-focus-key="set-${who}" data-expedition-row="set-${who}" data-bands='${JSON.stringify(D6)}' data-cannot-show="${CANNOT}">
        <form action="/again/" data-expedition-action>
            <input type="hidden" name="key" value="${who}">
            <button type="submit" data-expedition-press-again data-focus-key="set-${who}-again">Roll</button>
        </form>
        <form action="/accept/" data-expedition-action data-expedition-gathered data-expedition-typed-for="${who},${thrown}">
            <input type="hidden" name="key" value="${who}">
            <input type="hidden" name="shown" value="${thrown}">
            <input type="number" name="total" value="${thrown.split('-')[1]}" data-focus-key="set-${who}-total">
            <button type="submit" data-focus-key="set-${who}-accept" data-roll-accept>Accept</button>
        </form>
        <p data-roll-verdict></p>
    </div>`;

/** The panel: the set, while any row is in it, over the control that follows. */
const panelOf = (...rows) => `
    <button data-focus-key="next-turn">Next turn</button>
    ${rows.length ? `<div id="set" data-roll-set data-why-not="${WHY_NOT}" data-expedition-focus-after="actor">
        ${rows.join('')}
        <form action="/accept/" data-expedition-action data-expedition-gathers="rolls">
            <button type="submit" data-focus-key="set-accept-all" data-roll-set-accept aria-describedby="set-why-not">Accept all</button>
            <p id="set-why-not" data-roll-set-why-not hidden></p>
        </form>
    </div>` : ''}
    <select data-focus-key="actor"><option value="">Choose</option></select>`;

describe('several rolls waiting to be accepted together', () => {
    const byKey = (key) => document.querySelector(`[data-focus-key="${key}"]`);
    const all = () => byKey('set-accept-all');
    const why = () => document.querySelector('[data-roll-set-why-not]');
    const verdicts = () => [...document.querySelectorAll('[data-roll-verdict]')].map((line) => line.textContent);

    function typeFor(who, value) {
        const box = byKey(`set-${who}-total`);
        box.value = value;
        box.dispatchEvent(new Event('input', { bubbles: true }));
    }

    /** Press a control that answers with the panel holding these rows. */
    async function press(key, ...rows) {
        global.fetch = jest.fn(() => jsonResponse({ success: true, panels: { combat: panelOf(...rows) }, said: '' }));
        pressTab();
        byKey(key).focus();
        byKey(key).click();
        await jest.advanceTimersByTimeAsync(DOUBLE_PRESS_MS);
        return JSON.parse(global.fetch.mock.calls[0][1].body);
    }

    afterEach(() => jest.useRealTimers());

    beforeEach(() => {
        jest.useFakeTimers();
        jest.resetModules();
        document.body.innerHTML = `
            <main id="expedition-dashboard">
                <p role="status" data-expedition-status></p>
                <div data-expedition-panel="combat">${panelOf(row('a'), row('b'), row('c'))}</div>
            </main>`;
        const { init } = require('../expedition-roll.js');
        init();
        require('../expedition.js').init();
    });

    test('Accept all is away, and why is shown, while any one number cannot be shown', () => {
        // What describes the button is empty while it is there: hidden words
        // would still be read out as its description.
        const described = () => document.getElementById(all().getAttribute('aria-describedby')).textContent;
        expect([isAway(all()), why().hidden, described()]).toEqual([false, true, '']);
        typeFor('b', '9');
        typeFor('c', '');
        expect([isAway(all()), why().hidden, described()]).toEqual([true, false, WHY_NOT]);
        // The rows at fault say so; the other can still be accepted.
        expect(verdicts()).toEqual(['Comes to more', CANNOT, CANNOT]);
        expect(['a', 'b', 'c'].map((who) => isAway(byKey(`set-${who}-accept`)))).toEqual([false, true, true]);
        expect(['a', 'b', 'c'].map((who) => byKey(`set-${who}-total`).getAttribute('aria-invalid')))
            .toEqual(['false', 'true', 'true']);
        typeFor('b', '1');
        expect([isAway(all()), why().hidden]).toEqual([true, false]);
        typeFor('c', '6');
        expect([isAway(all()), why().hidden, described()]).toEqual([false, true, '']);
    });

    test('Accept all sends every row with the number in its box', async () => {
        typeFor('b', '1');
        expect(await press('set-accept-all')).toEqual({
            rolls: [
                { key: 'a', shown: '1-4', total: '4' },
                { key: 'b', shown: '1-4', total: '1' },
                { key: 'c', shown: '1-4', total: '4' },
            ],
        });
        // The set is gone: the keyboard goes to what comes next, not to the
        // first control of the panel, which begins another turn.
        expect(document.activeElement).toBe(byKey('actor'));
    });

    test('a number typed in one row outlasts another\'s Accept and Roll, and not its own Roll', async () => {
        typeFor('b', '9');
        expect(await press('set-a-accept', row('b'), row('c'))).toEqual({ key: 'a', shown: '1-4', total: '4' });
        expect([byKey('set-b-total').value, isAway(all()), why().hidden]).toEqual(['9', true, false]);
        await press('set-c-again', row('b'), row('c', '2-1'));
        expect([byKey('set-b-total').value, byKey('set-c-total').value]).toEqual(['9', '1']);
        await press('set-b-again', row('b', '2-6'), row('c', '2-1'));
        expect([byKey('set-b-total').value, isAway(all())]).toEqual(['6', false]);
        expect(document.activeElement).toBe(byKey('set-b-again'));
    });

    test('a refused Accept all keeps what was typed for each roll still as it was', async () => {
        typeFor('a', '2');
        typeFor('b', '1');
        global.fetch = jest.fn(() => jsonResponse(
            { error: 'moved on', panels: { combat: panelOf(row('a', '2-5'), row('b'), row('c')) } }, { ok: false, status: 409 },
        ));
        all().click();
        await jest.advanceTimersByTimeAsync(DOUBLE_PRESS_MS);
        expect([byKey('set-a-total').value, byKey('set-b-total').value]).toEqual(['5', '1']);
    });

    test('a row\'s own Accept refused keeps the number typed in it, unless its roll has changed', async () => {
        const refused = (...rows) => {
            global.fetch = jest.fn(() => jsonResponse(
                { error: 'moved on', panels: { combat: panelOf(...rows) } }, { ok: false, status: 409 },
            ));
            byKey('set-b-accept').click();
            return jest.advanceTimersByTimeAsync(DOUBLE_PRESS_MS);
        };
        typeFor('b', '1');
        await refused(row('a'), row('b'), row('c'));
        expect([byKey('set-b-total').value, verdicts()[1]]).toEqual(['1', 'Comes to 3']);
        // The second press sends the player's number, not the site's.
        expect(await press('set-b-accept', row('a'), row('c'))).toEqual({ key: 'b', shown: '1-4', total: '1' });

        document.querySelector('[data-expedition-panel]').innerHTML = panelOf(row('a'), row('b'), row('c'));
        typeFor('b', '1');
        await refused(row('a'), row('b', '2-5'), row('c'));
        expect(byKey('set-b-total').value).toBe('5');
    });

    test('a row accepted: the keyboard is on the next row itself, the one before after the last', async () => {
        await press('set-b-accept', row('a'), row('c'));
        expect(document.activeElement).toBe(byKey('set-c'));
        byKey('set-c-total').focus();
        await press('set-c-accept', row('a'));
        expect(document.activeElement).toBe(byKey('set-a'));
        await press('set-a-accept');
        expect(document.activeElement).toBe(byKey('actor'));
    });

    test('where the next row\'s Accept is off, the keyboard is on that row all the same', async () => {
        typeFor('b', '9');
        await press('set-a-accept', row('b'), row('c'));
        expect(document.activeElement).toBe(byKey('set-b'));
    });

    describe('a double press', () => {
        const rows = () => [...document.querySelectorAll('[data-expedition-row]')]
            .map((one) => one.dataset.expeditionRow);
        const wait = (time) => jest.advanceTimersByTimeAsync(time);

        /** Answer every post, `after` milliseconds late, with these rows left. */
        function answers(after, ...left) {
            global.fetch = jest.fn(() => new Promise((resolve) => {
                setTimeout(() => resolve(jsonResponse(
                    { success: true, panels: { combat: panelOf(...left) }, said: '' },
                )), after);
            }));
        }

        test.each([
            ['at once', 0], ['between the two presses', 100], ['late', 3000],
        ])('answered %s takes the one row, and none that moves up', async (_when, after) => {
            answers(after, row('b'), row('c'));
            byKey('set-a-accept').focus();
            pressOn(byKey('set-a-accept'), { at: 1000 });
            await wait(200);
            // Drawn as soon as it came, the keyboard on the next row itself.
            const drawn = after < 200;
            expect(rows()).toEqual(drawn ? ['set-b', 'set-c'] : ['set-a', 'set-b', 'set-c']);
            expect(document.activeElement).toBe(byKey(drawn ? 'set-b' : 'set-a-accept'));
            pressOn(byKey(drawn ? 'set-b-accept' : 'set-a-accept'), { at: 1200 });
            await wait(after);
            pressOn(byKey('set-b-accept'), { at: 1300 });
            pressOn(byKey('set-accept-all'), { at: 1400 });
            expect(global.fetch).toHaveBeenCalledTimes(1);
            expect(rows()).toEqual(['set-b', 'set-c']);
            expect(document.activeElement).toBe(byKey('set-b'));
            // Another row's Accept, elsewhere, is a press of its own at once.
            pressOn(byKey('set-c-accept'), { at: 1500, y: 100 + FINGER_PX * 2 });
            expect(global.fetch).toHaveBeenCalledTimes(2);
        });

        test('a refused Accept all, its rolls thrown again since, is not pressed again by the second half', async () => {
            global.fetch = jest.fn(() => jsonResponse(
                { error: 'moved on', panels: { combat: panelOf(row('a', '2-6'), row('b'), row('c')) } }, { ok: false, status: 409 },
            ));
            pressOn(all(), { at: 1000 });
            await wait(0);
            pressOn(all(), { at: 1100 });
            await wait(0);
            expect(global.fetch).toHaveBeenCalledTimes(1);
            pressOn(all(), { at: 1101 + DOUBLE_PRESS_MS });
            expect(global.fetch).toHaveBeenCalledTimes(2);
        });

        test('Roll takes no row away: its answer is drawn as it comes', async () => {
            answers(0, row('a', '2-6'), row('b'), row('c'));
            byKey('set-a-again').click();
            await wait(0);
            expect(byKey('set-a-total').value).toBe('6');
        });

        test('a number typed in the next row while the answer is awaited, or after it, stays', async () => {
            answers(100, row('b'), row('c'));
            byKey('set-a-accept').click();
            typeFor('b', '2');
            await wait(100);
            typeFor('c', '1');
            await wait(DOUBLE_PRESS_MS);
            expect([byKey('set-b-total').value, byKey('set-c-total').value]).toEqual(['2', '1']);
        });

        test('a rename saved around an Accept keeps its log line and Undo', async () => {
            const log = (said) => `<p>${said}</p><button data-focus-key="undo">Undo ${said}</button>`;
            document.getElementById('expedition-dashboard')
                .insertAdjacentHTML('beforeend', `<div data-expedition-panel="log">${log('Turn 1')}</div>`);
            const logged = () => document.querySelector('[data-expedition-panel="log"]').textContent;
            const renamed = { value: 'Hills', said: 'Renamed', panels: { log: log('Renamed') }, read_at: 20 };
            const accepted = (readAt) => jsonResponse({
                success: true, said: 'Accepted', panels: { combat: panelOf(row('b')), log: log('Accepted') }, read_at: readAt,
            });
            const { onFieldSaved } = require('../expedition.js');
            // Accepted, then renamed inside the half second.
            global.fetch = jest.fn(() => accepted(10));
            byKey('set-a-accept').click();
            await wait(100);
            expect(logged()).toBe('AcceptedUndo Accepted');
            onFieldSaved('name', 'Hills', renamed);
            await wait(DOUBLE_PRESS_MS * 2);
            expect(logged()).toBe('RenamedUndo Renamed');
            // Renamed after the Accept was read, the Accept's answer the
            // later to arrive: its own panel is drawn, and not its log.
            global.fetch = jest.fn(() => new Promise((resolve) => {
                setTimeout(() => resolve(accepted(15)), 200);
            }));
            byKey('set-b-accept').click();
            await wait(DOUBLE_PRESS_MS);
            expect(logged()).toBe('RenamedUndo Renamed');
        });

        test.each([['at once', 0], ['later', 100]])(
            'a form pressed right after an Accept answered %s, its own request failing, says so on the card in view',
            async (_when, after) => {
                const card = (fatigue) => `<div data-expedition-card="member-7" data-expedition-error-scope>
                    <p hidden data-expedition-error><span data-expedition-error-text></span></p>
                    <form id="pools" action="/pools/" data-expedition-action>
                        <input name="fatigue" value="${fatigue}" data-focus-key="set-fatigue"><button data-focus-key="set">Set</button>
                    </form></div>`;
                const page = document.getElementById('expedition-dashboard');
                page.dataset.requestFailed = 'did not get through';
                page.insertAdjacentHTML('beforeend', card('3'));
                global.fetch = jest.fn((url) => new Promise((resolve, reject) => {
                    if (String(url).includes('/pools/')) setTimeout(() => reject(new Error('offline')), 300);
                    else {
                        setTimeout(() => resolve(jsonResponse({
                            success: true, said: '', panels: { combat: panelOf(row('b')) }, cards: { 'member-7': card('3') },
                        })), after);
                    }
                }));
                byKey('set-a-accept').click();
                byKey('set').click();
                await wait(DOUBLE_PRESS_MS * 2);
                const refusal = page.querySelector('[data-expedition-error]');
                expect([refusal.hidden, refusal.textContent.trim()]).toEqual([false, 'did not get through']);
            },
        );

        test('one that got no answer says so, and may be pressed again at once', async () => {
            global.fetch = jest.fn(() => Promise.reject(new Error('offline')));
            byKey('set-a-accept').click();
            await wait(DOUBLE_PRESS_MS);
            expect(rows()).toEqual(['set-a', 'set-b', 'set-c']);
            byKey('set-a-accept').click();
            expect(global.fetch).toHaveBeenCalledTimes(2);
        });
    });
});

describe('the rolls folded under one line', () => {
    const byKey = (key) => document.querySelector(`[data-focus-key="${key}"]`);
    const why = () => document.querySelector('[data-roll-set-why-not]');
    const fold = () => document.querySelector('details');

    /** A party's row, which sends the fold beside its own roll. */
    const listed = (who, isLast) => row(who)
        .replace('<div data-roll ', `<div data-roll data-roll-name="${who}" ${isLast ? 'data-roll-takes-folded' : ''} `)
        .replace('data-expedition-gathered', 'data-expedition-gathered data-expedition-sends-folded="others"');
    const folded = (who, thrown) => row(who, thrown).replace('<div data-roll ', `<div data-roll data-roll-name="${who}" `);

    const panel = (party, others) => `<div id="set" data-roll-set data-why-not="${WHY_NOT}" data-expedition-focus-after="actor"
        data-fold-why-not="Open it: {names} are wrong" data-fold-why-not-one="Open it: {names} is wrong" data-joiner=", ">
        <div data-roll-set-listed>${party.join('')}</div>
        ${others.length ? `<details data-expedition-details="initiative-others" data-roll-set-folded>
            <summary data-focus-key="fold">Everyone else</summary>${others.join('')}</details>` : ''}
        <form action="/accept/" data-expedition-action data-expedition-gathers="rolls">
            <button type="submit" data-focus-key="set-accept-all" data-roll-set-accept>Accept all</button>
            <p data-roll-set-why-not hidden></p>
        </form></div><select data-focus-key="actor"></select>`;

    function typeFor(who, value) {
        byKey(`set-${who}-total`).value = value;
        byKey(`set-${who}-total`).dispatchEvent(new Event('input', { bubbles: true }));
    }

    /** Open or shut the fold, and tell the page as a browser does. */
    function setOpen(open) {
        fold().open = open;
        fold().dispatchEvent(new Event('toggle'));
    }

    function draw(party, others) {
        document.body.innerHTML = `<main id="expedition-dashboard"><p role="status" data-expedition-status></p>
            <div data-expedition-panel="combat">${panel(party, others)}</div></main>`;
        require('../expedition-roll.js').init();
        require('../expedition.js').init();
    }

    async function press(key, party, others) {
        global.fetch = jest.fn(() => jsonResponse({ success: true, panels: { combat: panel(party, others) }, said: '' }));
        pressTab();
        byKey(key).focus();
        byKey(key).click();
        await jest.advanceTimersByTimeAsync(DOUBLE_PRESS_MS);
        return JSON.parse(global.fetch.mock.calls[0][1].body);
    }

    beforeEach(() => {
        jest.useFakeTimers();
        jest.resetModules();
    });
    afterEach(() => jest.useRealTimers());

    test('one of the party\'s sends the fold as it stands; one in it, and Accept all, send each once', async () => {
        draw([listed('a'), listed('b')], [folded('c')]);
        typeFor('c', '2');
        const own = (key, total = '4') => ({ key, shown: '1-4', total });
        expect(await press('set-accept-all', [listed('a'), listed('b')], [folded('c')]))
            .toEqual({ rolls: [own('a'), own('b'), own('c', '2')] });
        expect(await press('set-a-accept', [listed('b', true)], [folded('c')]))
            .toEqual({ ...own('a'), others: [own('c', '2')] });
        // Typed in the shut fold and not taken: kept.
        expect(byKey('set-c-total').value).toBe('2');
        expect(await press('set-c-accept', [listed('b')], [])).toEqual(own('c', '2'));
        expect(await press('set-b-accept', [], [])).toEqual({ ...own('b'), others: [] });
    });

    test('a wrong number in the shut fold is named under Accept all, and said by its own row once open', () => {
        draw([listed('a'), listed('b')], [folded('c'), folded('d')]);
        typeFor('c', '9');
        expect([isAway(byKey('set-accept-all')), why().hidden, why().textContent]).toEqual([true, false, 'Open it: c is wrong']);
        typeFor('d', '9');
        expect(why().textContent).toBe('Open it: c, d are wrong');
        typeFor('a', '9');
        expect(why().textContent).toBe(`${WHY_NOT} Open it: c, d are wrong`);
        setOpen(true);
        expect(why().textContent).toBe(WHY_NOT);
        setOpen(false);
        ['a', 'c', 'd'].forEach((who) => typeFor(who, '1'));
        expect([isAway(byKey('set-accept-all')), why().hidden, why().textContent]).toEqual([false, true, '']);
    });

    test('only the row that takes the fold with it loses its Accept to a wrong number there', () => {
        draw([listed('a'), listed('b')], [folded('c')]);
        typeFor('c', '9');
        expect(['a', 'b', 'c'].map((who) => isAway(byKey(`set-${who}-accept`)))).toEqual([false, false, true]);
        jest.resetModules();
        draw([listed('b', true)], [folded('c')]);
        typeFor('c', '9');
        expect(isAway(byKey('set-b-accept'))).toBe(true);
        typeFor('c', '2');
        expect(isAway(byKey('set-b-accept'))).toBe(false);
        typeFor('b', '9');
        expect(isAway(byKey('set-b-accept'))).toBe(true);
    });

    test('the fold stays as it was left, and the keyboard never goes into it while it is shut', async () => {
        draw([listed('a'), listed('b')], [folded('c')]);
        // The row before it, in view, sooner than the one after it, folded.
        await press('set-b-accept', [listed('a')], [folded('c')]);
        expect([fold().open, document.activeElement]).toEqual([false, byKey('set-a')]);
        // None left in view: the line that opens the fold.
        await press('set-a-accept', [], [folded('c'), folded('d')]);
        expect(document.activeElement).toBe(byKey('fold'));
        setOpen(true);
        await press('set-c-accept', [], [folded('d')]);
        expect([fold().open, document.activeElement]).toEqual([true, byKey('set-d')]);
    });
});
