/**
 * Unit tests for expedition-roll.js: what the number in a roll's box comes to
 * is looked up in the bands the server sent, and what accepts it is on only
 * for a number the dice can show; and for the address expedition.js posts to
 * when the button pressed names its own.
 */

const { resolvedJsonResponse: jsonResponse, flush } = require('./test-helpers');

const CANNOT = 'configured: these dice cannot show that';
const BANDS = [[1, 1, 'Fumble'], [2, 11, 'Miss'], [12, 19, 'Hit'], [20, 20, 'Critical']];

/** A roll as the server draws it (expeditions/_roll.html). */
const roll = (value, bands = BANDS) => `
    <div data-roll data-bands='${JSON.stringify(bands)}' data-cannot-show="${CANNOT}">
        <form action="/accept/" data-expedition-action>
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
});
