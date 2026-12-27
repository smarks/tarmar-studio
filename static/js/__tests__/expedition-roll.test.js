/**
 * Unit tests for expedition-roll.js: what the number in a roll's box comes to
 * is looked up in the bands the server sent, and what accepts it is on only
 * for a number the dice can show; and for the address expedition.js posts to
 * when the button pressed names its own; and, for several rolls that wait
 * together, for the one Accept all they share, what it sends, and where a
 * number typed and the keyboard are once a row has gone.
 */

const { resolvedJsonResponse: jsonResponse, flush } = require('./test-helpers');

const CANNOT = 'configured: these dice cannot show that';
const BANDS = [[1, 1, 'Fumble'], [2, 11, 'Miss'], [12, 19, 'Hit'], [20, 20, 'Critical']];

/** A roll as the server draws it (expeditions/_roll.html). */
const roll = (value, bands = BANDS, thrown = '1-14') => `
    <div data-roll data-bands='${JSON.stringify(bands)}' data-cannot-show="${CANNOT}">
        <form action="/accept/" data-expedition-action data-expedition-typed-for="k,${thrown}">
            <input type="hidden" name="key" value="k">
            <input type="number" name="total" value="${value}" data-focus-key="total">
            <button type="submit" id="accept" data-roll-accept>Accept</button>
            <button type="submit" id="accept-all" data-roll-accept formaction="/accept-all/">Accept all</button>
        </form>
        <p data-roll-verdict aria-live="polite"></p>
    </div>`;

const verdict = () => document.querySelector('[data-roll-verdict]').textContent;
const accepts = () => [...document.querySelectorAll('[data-roll-accept]')].map((button) => !button.disabled);

function type(value) {
    const box = document.querySelector('input[name="total"]');
    box.value = value;
    box.dispatchEvent(new Event('input', { bubbles: true }));
}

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
        expect(accepts()).toEqual([false, false]);
        type('12');
        expect(verdict()).toBe('Hit');
        expect(accepts()).toEqual([true, true]);
    });

    test('the line is written only when its words change', () => {
        const written = new MutationObserver(() => {});
        written.observe(document.querySelector('[data-roll-verdict]'), { childList: true });
        type('15');
        expect(written.takeRecords()).toHaveLength(0);
        type('3');
        expect(written.takeRecords().length).toBeGreaterThan(0);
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
    beforeEach(() => {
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
        await flush();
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
            await flush();
            return document.querySelector('input[name="total"]').value;
        };
        type('1');
        expect(await refused(roll(14))).toBe('1');
        expect(verdict()).toBe('Fumble');
        expect(await refused(roll(3, BANDS, '2-3'))).toBe('3');
        expect(verdict()).toBe('Miss');
    });
});

const WHY_NOT = 'configured: a number above cannot be shown';
const D6 = [[1, 1, 'Comes to 3'], [2, 6, 'Comes to more']];

/** One row of a set (expeditions/_roll.html inside _roll_set.html). `thrown`
 *  is the roll as it stands: how often it was thrown, and its face. */
const row = (who, thrown = '1-4') => `
    <div data-roll data-expedition-row="set-${who}" data-bands='${JSON.stringify(D6)}' data-cannot-show="${CANNOT}">
        <form action="/again/" data-expedition-action>
            <input type="hidden" name="key" value="${who}">
            <button type="submit" data-focus-key="set-${who}-again">Roll</button>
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
    ${rows.length ? `<div data-roll-set data-why-not="${WHY_NOT}" data-expedition-focus-after="actor">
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
        byKey(key).focus();
        byKey(key).click();
        await flush();
        return JSON.parse(global.fetch.mock.calls[0][1].body);
    }

    beforeEach(() => {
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

    test('Accept all is off, and why is shown, while any one number cannot be shown', () => {
        // What describes the button is empty while it is on: hidden words
        // would still be read out as its description.
        const described = () => document.getElementById(all().getAttribute('aria-describedby')).textContent;
        expect([all().disabled, why().hidden, described()]).toEqual([false, true, '']);
        typeFor('b', '9');
        typeFor('c', '');
        expect([all().disabled, why().hidden, described()]).toEqual([true, false, WHY_NOT]);
        // The rows at fault say so; the other can still be accepted.
        expect(verdicts()).toEqual(['Comes to more', CANNOT, CANNOT]);
        expect(['a', 'b', 'c'].map((who) => byKey(`set-${who}-accept`).disabled)).toEqual([false, true, true]);
        expect(['a', 'b', 'c'].map((who) => byKey(`set-${who}-total`).getAttribute('aria-invalid')))
            .toEqual(['false', 'true', 'true']);
        typeFor('b', '1');
        expect([all().disabled, why().hidden]).toEqual([true, false]);
        typeFor('c', '6');
        expect([all().disabled, why().hidden, described()]).toEqual([false, true, '']);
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
        expect([byKey('set-b-total').value, all().disabled, why().hidden]).toEqual(['9', true, false]);
        await press('set-c-again', row('b'), row('c', '2-1'));
        expect([byKey('set-b-total').value, byKey('set-c-total').value]).toEqual(['9', '1']);
        await press('set-b-again', row('b', '2-6'), row('c', '2-1'));
        expect([byKey('set-b-total').value, all().disabled]).toEqual(['6', false]);
        expect(document.activeElement).toBe(byKey('set-b-again'));
    });

    test('a refused Accept all keeps what was typed for each roll still as it was', async () => {
        typeFor('a', '2');
        typeFor('b', '1');
        global.fetch = jest.fn(() => jsonResponse(
            { error: 'moved on', panels: { combat: panelOf(row('a', '2-5'), row('b'), row('c')) } }, { ok: false, status: 409 },
        ));
        all().click();
        await flush();
        expect([byKey('set-a-total').value, byKey('set-b-total').value]).toEqual(['5', '1']);
    });

    test('a row\'s own Accept refused keeps the number typed in it, unless its roll has changed', async () => {
        const refused = (...rows) => {
            global.fetch = jest.fn(() => jsonResponse(
                { error: 'moved on', panels: { combat: panelOf(...rows) } }, { ok: false, status: 409 },
            ));
            byKey('set-b-accept').click();
            return flush();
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

    test('a row accepted: the keyboard is on the next row\'s Accept, the one before\'s after the last', async () => {
        await press('set-b-accept', row('a'), row('c'));
        expect(document.activeElement).toBe(byKey('set-c-accept'));
        await press('set-c-accept', row('a'));
        expect(document.activeElement).toBe(byKey('set-a-accept'));
        await press('set-a-accept');
        expect(document.activeElement).toBe(byKey('actor'));
    });

    test('where the next row\'s Accept is off, the keyboard is in its box', async () => {
        typeFor('b', '9');
        await press('set-a-accept', row('b'), row('c'));
        expect(document.activeElement).toBe(byKey('set-b-total'));
    });
});
