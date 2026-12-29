/**
 * Unit tests for expedition-combat.js: the combat workbench's form is sent
 * when one of its controls changes, and nothing else is; the Action Resolution
 * panel's numbers and presses are sent one at a time, in the order they were
 * made, each for the action it was made for; a box of the form that sets a
 * blow's damage is never left empty, nor sent so.
 */

const { init, onChange, refresh } = require('../expedition-combat.js');

// Listened for once, on the document each test fills anew.
init();

/** What was sent and not answered yet: the form, the button and the fields,
 *  and what answers it. */
let sent;

const byId = (id) => document.getElementById(id);
const settle = () => new Promise((resolve) => { setTimeout(resolve); });

/** Answer what was sent first: taken or not, the page drawn meanwhile. */
async function answer(taken, draw) {
    if (draw) draw();
    sent.shift().answer(taken);
    await settle();
}

const bodyOf = (form) => Object.fromEntries(new FormData(form));

beforeEach(() => {
    sent = [];
    window.expedition = {
        bodyOf,
        say: jest.fn(),
        showError: jest.fn(),
        submitAction: jest.fn((form, pressed, body) => new Promise((resolve) => {
            sent.push({ form, pressed, body: body || bodyOf(form), answer: resolve });
        })),
    };
});

afterEach(async () => {
    // Nothing of one test waits in the next.
    while (sent.length) await answer(false);
    document.body.innerHTML = '';
});

describe('the combat workbench', () => {
    /** The workbench's form, its option lettered as the server letters it. */
    const bench = ({ actor = '', letter = 'j', options = ['member-1', 'figure-2'] } = {}) => `
        <form id="bench" data-workbench-form data-expedition-action>
            <select name="actor" id="actor"><option value="">-</option>${options.map((ref) => (
        `<option value="${ref}"${ref === actor ? ' selected' : ''}>${ref}</option>`)).join('')}</select>
            <input type="hidden" name="letter" value="">
            <input type="radio" name="letter" value="${letter}" id="letter" aria-labelledby="letter-name">
            <b id="letter-name">Attack</b>
            <input type="number" name="modifier" id="modifier" value="0">
        </form>`;

    function choose(id, value) {
        byId(id).value = value;
        byId(id).dispatchEvent(new Event('change', { bubbles: true }));
    }

    beforeEach(() => {
        document.body.innerHTML = `<section id="workbench" data-choice-not-made="Not made."></section>${bench()}
            <form id="other"><select name="arc" id="arc"><option value="front">Front</option></select></form>`;
    });

    test('a control of the workbench that changes sends its form', async () => {
        choose('actor', 'member-1');
        expect(sent).toHaveLength(1);
        expect(sent[0].form).toBe(byId('bench'));
        expect(sent[0].body.actor).toBe('member-1');
    });

    test('a control of any other form does not', () => {
        onChange({ target: byId('arc') });
        onChange({ target: null });
        expect(window.expedition.submitAction).not.toHaveBeenCalled();
    });

    test('a choice made while another is on its way is made in the form then drawn, the option found by its words', async () => {
        document.body.innerHTML = bench({ actor: 'member-1' });
        choose('modifier', '1');
        byId('letter').click();
        expect(sent).toHaveLength(1);
        await answer(true, () => { document.body.innerHTML = bench({ actor: 'member-1', letter: 'k' }); });
        expect(sent).toHaveLength(1);
        expect(byId('letter').checked).toBe(true);
        expect(sent[0].body.letter).toBe('k');
    });

    test('one the form then drawn does not offer, or for another fighter, is not made, and that is said', async () => {
        const redraw = (state) => () => { byId('bench').outerHTML = bench(state); };
        const saidOnce = () => {
            expect(window.expedition.showError.mock.calls).toEqual([[byId('workbench'), 'Not made.']]);
            window.expedition.showError.mockClear();
        };
        choose('modifier', '1');
        choose('actor', 'figure-2');
        await answer(true, redraw({ options: ['member-1'] }));
        expect(sent).toHaveLength(0);
        saidOnce();

        choose('actor', 'member-1');
        choose('modifier', '2');
        await answer(true, redraw());
        expect(sent).toHaveLength(0);
        expect(byId('modifier').value).toBe('0');
        saidOnce();

        // With the turn over there is no form left to choose in.
        choose('actor', 'member-1');
        choose('modifier', '2');
        await answer(true, () => byId('bench').remove());
        saidOnce();
    });

    test('one that fails with an error is reported, and what waits after it is still sent', async () => {
        const broken = new Error('broken');
        const written = jest.spyOn(console, 'error').mockImplementation(() => {});
        window.expedition.submitAction.mockImplementationOnce(() => Promise.reject(broken));
        choose('modifier', '1');
        choose('modifier', '2');
        await settle();
        expect(written.mock.calls).toEqual([[broken]]);
        written.mockRestore();
        expect(sent.map(({ body }) => body.modifier)).toEqual(['2']);
    });
});

describe('the Action Resolution panel', () => {
    /** The panel with an attack's number, a damage's and the points lost. */
    const panel = ({
        key = 'blow', revision = '1', result = 'hit', attack = '14', thrown = '0', fatigue = '5', waits = false,
    } = {}) => {
        const off = waits ? ' disabled' : '';
        return `
        <div ${waits ? 'data-action-waiting' : ''}>
        <form id="dice" data-action-form data-expedition-action data-correct-first="Correct it first." data-not-saved="Not saved.">
            <input type="hidden" name="seen" value="bench">
            <input type="hidden" name="key" value="${key}">
            <input type="hidden" name="revision" value="${revision}">
            <input type="hidden" name="result" value="${result}">
            <button type="submit" name="slot" value="1-attack-1" id="roll" data-focus-key="action-roll-1-attack-1"${off}>Roll</button>
            <span data-expedition-typed-for="${key},1-attack-1,${thrown}">
                <input type="number" name="total:1-attack-1" id="attack" value="${attack}" min="1" max="20" data-action-box data-focus-key="action-total-1-attack-1"${off}>
                <strong id="verdict" data-action-verdict>Hit</strong>
                <span id="attack-wrong" data-action-wrong="1d20 shows 1 to 20." hidden></span>
            </span>
            <span data-expedition-typed-for="${key},points">
                <input type="number" name="fatigue" id="fatigue" value="${fatigue}" min="0" data-action-box data-focus-key="action-fatigue"${off}>
                <input type="number" name="body" id="body" value="0" min="0" data-action-box data-focus-key="action-body"${off}>
                <span id="points-wrong" data-action-wrong="A whole number." hidden></span>
            </span>
            <button type="submit" name="slot" value="" id="reroll" data-focus-key="action-reroll"${off}>Reroll</button>
            <button type="submit" id="accept" data-action-accept data-focus-key="action-accept"${off}>Accept</button>
            <p id="correct" data-action-correct hidden></p>
        </form></div>`;
    };

    /** Draw the panel, as an answer does. */
    const draw = (state) => () => {
        byId('dashboard').innerHTML = panel(state);
        refresh(document);
    };

    function type(id, value) {
        byId(id).focus();
        byId(id).value = value;
        byId(id).dispatchEvent(new Event('input', { bubbles: true }));
    }

    async function leave(id) {
        byId(id).blur();
        await settle();
    }

    const pressEnter = (id) => {
        const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
        byId(id).dispatchEvent(event);
        return event;
    };

    beforeEach(() => {
        document.body.innerHTML = '<div id="expedition-dashboard"><div id="dashboard"></div></div>';
        draw()();
    });

    test('a number is sent alone as its box is left, the others as they were drawn', async () => {
        type('attack', '3');
        byId('fatigue').value = '9';
        await leave('attack');
        expect(sent).toHaveLength(1);
        expect(sent[0].pressed).toBeNull();
        expect(sent[0].body).toEqual({
            seen: 'bench', key: 'blow', revision: '1', result: 'hit', 'total:1-attack-1': '3', fatigue: '5', body: '0',
        });
    });

    test('Enter sends it too, and not the form\'s first button; leaving the box then sends nothing more', async () => {
        type('attack', '3');
        expect(pressEnter('attack').defaultPrevented).toBe(true);
        expect(sent).toHaveLength(1);
        await leave('attack');
        await answer(true, draw({ attack: '3', revision: '2' }));
        expect(sent).toHaveLength(0);
        expect(window.expedition.submitAction).toHaveBeenCalledTimes(1);
    });

    test('a number that is what was drawn is not sent', async () => {
        type('attack', '14');
        pressEnter('attack');
        await leave('attack');
        expect(sent).toHaveLength(0);
    });

    test.each([['attack', ''], ['attack', '0'], ['attack', '21'], ['attack', '-1'], ['attack', '1.5'], ['fatigue', ''], ['body', '-1']])(
        'the %s set to "%s" is not sent, says why, and holds Accept off until it is put right',
        async (id, wrong) => {
            const reason = byId(id === 'attack' ? 'attack-wrong' : 'points-wrong');
            const right = byId(id).value;
            type(id, wrong);
            expect(byId(id).getAttribute('aria-invalid')).toBe('true');
            expect(reason.hidden).toBe(false);
            expect(reason.textContent).toBe(reason.dataset.actionWrong);
            expect(byId('verdict').hidden).toBe(id === 'attack');
            expect(byId('accept').disabled).toBe(true);
            expect(byId('correct').textContent).toBe('Correct it first.');
            pressEnter(id);
            await leave(id);
            expect(sent).toHaveLength(0);
            expect(window.expedition.say).toHaveBeenCalledWith(byId('expedition-dashboard'), reason.textContent);
            type(id, right);
            expect(byId(id).getAttribute('aria-invalid')).toBe('false');
            expect(reason.hidden).toBe(true);
            expect(byId('accept').disabled).toBe(false);
            expect(byId('correct').hidden).toBe(true);
        },
    );

    test('a result is not shown beside a number it is not for', () => {
        type('attack', '3');
        expect(byId('verdict').hasAttribute('data-action-old')).toBe(true);
        type('attack', '14');
        expect(byId('verdict').hasAttribute('data-action-old')).toBe(false);
    });

    test('a panel that waits for a choice is left as the server drew it', () => {
        draw({ waits: true, attack: '' })();
        expect(byId('accept').disabled).toBe(true);
        expect(byId('correct').hidden).toBe(true);
    });

    test('Accept straight from a box is sent after the number, with the result shown when it was pressed', async () => {
        type('attack', '3');
        await leave('attack');
        byId('accept').click();
        expect(sent).toHaveLength(1);
        expect(sent[0].body['total:1-attack-1']).toBe('3');
        await answer(true, draw({ attack: '3', revision: '2', result: 'miss', fatigue: '0' }));
        expect(sent).toHaveLength(1);
        expect(sent[0].pressed).toBe(byId('accept'));
        expect(sent[0].body).toMatchObject({
            key: 'blow', revision: '2', result: 'hit', 'total:1-attack-1': '3', fatigue: '0',
        });
    });

    test('presses made while one is on its way are each sent by their own button, in order', async () => {
        byId('roll').click();
        byId('reroll').click();
        byId('roll').click();
        expect(sent.map(({ body }) => body.slot)).toEqual(['1-attack-1']);
        await answer(true, draw({ revision: '2' }));
        expect(sent.map(({ body }) => [body.slot, body.revision])).toEqual([['', '2']]);
        expect(sent[0].pressed).toBe(byId('reroll'));
        await answer(true, draw({ revision: '3' }));
        expect(sent.map(({ body }) => [body.slot, body.revision])).toEqual([['1-attack-1', '3']]);
    });

    test('a press for one action keeps saying so when another has taken its place', async () => {
        byId('roll').click();
        byId('accept').click();
        await answer(true, draw({ key: 'other', result: 'other' }));
        expect(sent[0].body).toMatchObject({ key: 'blow', result: 'hit' });
        await answer(false);

        draw()();
        byId('roll').click();
        byId('reroll').click();
        await answer(true, draw({ key: 'other' }));
        expect(sent[0].body).toMatchObject({ slot: '', key: 'blow' });
    });

    test('a press whose button is gone or off by its turn is not sent', async () => {
        byId('roll').click();
        byId('accept').click();
        await answer(true, draw({ waits: true }));
        expect(sent).toHaveLength(0);
    });

    test('a number typed over one throw is not sent for the next, nor for another action', async () => {
        for (const next of [{ thrown: '1', attack: '8' }, { key: 'other', attack: '8' }]) {
            draw()();
            byId('roll').click();
            type('attack', '3');
            await leave('attack');
            await answer(true, draw(next));
            expect(sent).toHaveLength(0);
            expect(byId('attack').value).toBe('8');
        }
    });

    test('Accept pressed twice is sent once, whatever is drawn for the second press', async () => {
        byId('accept').click();
        byId('accept').click();
        expect(sent).toHaveLength(1);
        await answer(true, draw({ key: 'other', result: 'other' }));
        expect(byId('accept').disabled).toBe(false);
        expect(sent).toHaveLength(0);
        expect(window.expedition.submitAction).toHaveBeenCalledTimes(1);
    });

    test('a number waiting when what went before it is refused is still sent', async () => {
        byId('roll').click();
        type('fatigue', '9');
        await leave('fatigue');
        await answer(false);
        expect(sent.map(({ body }) => body.fatigue)).toEqual(['9']);
        await answer(true, draw({ fatigue: '9', revision: '2' }));
        expect(byId('points-wrong').hidden).toBe(true);
    });

    test.each([['attack', '3', 'attack-wrong'], ['fatigue', '9', 'points-wrong']])(
        'the %s refused says it is not saved once nothing is on its way, until it is typed again',
        async (id, typed, note) => {
            type(id, typed);
            expect(byId(note).hidden).toBe(true);
            pressEnter(id);
            refresh(document);
            expect(byId(note).hidden).toBe(true);
            await answer(false);
            expect(byId(note).hidden).toBe(false);
            expect(byId(note).textContent).toBe('Not saved.');
            expect(byId('verdict').hidden).toBe(id === 'attack');
            expect(byId('accept').disabled).toBe(false);
            type(id, typed);
            expect(byId(note).hidden).toBe(true);
            // Left, it is sent again.
            await leave(id);
            expect(sent).toHaveLength(1);
        },
    );

    test('what was pressed after one refused, or after an action accepted, goes with it', async () => {
        for (const [first, taken] of [['roll', false], ['accept', true]]) {
            draw()();
            byId(first).click();
            byId('reroll').click();
            await answer(taken, draw({ revision: '2' }));
            expect(sent).toHaveLength(0);
            // And the next press is heard.
            byId('roll').click();
            expect(sent).toHaveLength(1);
            await answer(true);
        }
    });
});

describe('a roll\'s box emptied', () => {
    beforeEach(() => {
        document.body.innerHTML = `
            <input type="number" id="roll" value="9" data-empty-is-zero>
            <input type="number" id="elsewhere" value="4">`;
    });

    const box = (id) => document.getElementById(id);

    function leave(id, value) {
        box(id).focus();
        box(id).value = value;
        box(id).blur();
    }

    test('goes to 0 when it is left, and what follows the box hears it', () => {
        const heard = jest.fn();
        document.body.addEventListener('input', heard, { once: true });
        leave('roll', '');
        expect(box('roll').value).toBe('0');
        expect(heard).toHaveBeenCalledTimes(1);
    });

    test('one with a number keeps it', () => {
        leave('roll', '12');
        expect(box('roll').value).toBe('12');
    });

    test('any other box may be left empty', () => {
        leave('elsewhere', '');
        expect(box('elsewhere').value).toBe('');
    });

    test('what the browser cannot read as a number is left as typed', () => {
        Object.defineProperty(box('roll'), 'validity', { value: { badInput: true } });
        leave('roll', '');
        expect(box('roll').value).toBe('');
    });
});
