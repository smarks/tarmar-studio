/**
 * Unit tests for expedition-combat.js: the combat workbench's form is sent
 * when one of its controls changes, and nothing else is; the form that sets
 * a blow's damage turns Set on only while a box differs from the loss now.
 */

const { init, onChange, onInput, paintSet } = require('../expedition-combat.js');

// A stand-in for what expedition.js gives the page before this file: the
// event it fires after every redraw, under a name of the tests' own. Each
// init leaves its listeners on the shared document, so with the real name
// the earlier tests' listeners would answer the redraw test's paint and
// hide whether its own module listens. The tests that load neither leave
// jest.setup.js's console guard as it is.
const STAND_IN_PAINTED = 'expedition-combat-test:painted';
beforeEach(() => {
    window.expedition = { PAINTED_EVENT: STAND_IN_PAINTED };
});
afterEach(() => {
    delete window.expedition;
});

describe('the combat workbench', () => {
    beforeEach(() => {
        document.body.innerHTML = `
            <form id="bench" data-workbench-form data-expedition-action>
                <select name="actor" id="actor"><option value="">-</option><option value="member-1">Kael</option></select>
                <input type="radio" name="letter" value="j" id="letter">
            </form>
            <form id="other"><select name="arc" id="arc"><option value="front">Front</option><option value="rear">Rear</option></select></form>`;
    });

    test('a control of the workbench that changes sends its form', () => {
        const form = document.getElementById('bench');
        const sent = jest.fn((event) => event.preventDefault());
        form.addEventListener('submit', sent);
        init();
        const actor = document.getElementById('actor');
        actor.value = 'member-1';
        actor.dispatchEvent(new Event('change', { bubbles: true }));
        document.getElementById('letter').click();
        expect(sent).toHaveBeenCalledTimes(2);
    });

    test('a control of any other form does not', () => {
        const other = document.getElementById('other');
        const sent = jest.fn((event) => event.preventDefault());
        other.addEventListener('submit', sent);
        const arc = document.getElementById('arc');
        onChange({ target: arc });
        onChange({ target: null });
        expect(sent).not.toHaveBeenCalled();
    });
});

/** The damage form as the server draws it, the loss now 4 Fatigue and 0
 *  Body; `without` leaves a part of it out. */
function damageForm({ without = '' } = {}) {
    const numbers = without === 'number' ? 'data-fatigue="4"' : 'data-fatigue="4" data-body="0"';
    const body = without === 'box' ? ''
        : '<input type="number" name="body" value="0" id="body" data-focus-key="set-body">';
    return `
        <form id="set" data-damage-set ${numbers}>
            <input type="number" name="fatigue" value="4" id="fatigue" data-focus-key="set-fatigue">
            ${body}
            <button type="submit" id="button" disabled aria-describedby="unchanged">Set</button>
            <span id="unchanged" data-damage-set-unchanged data-unreadable="Reload">Change a box</span>
        </form>`;
}

describe('the damage set by hand', () => {
    beforeEach(() => {
        document.body.innerHTML = `${damageForm()}
            <form id="other"><input type="number" name="fatigue" value="4" id="elsewhere"></form>`;
    });

    function type(id, value) {
        const box = document.getElementById(id);
        box.value = value;
        box.dispatchEvent(new Event('input', { bubbles: true }));
    }

    test('Set is turned on once a box differs, and off again when both match', () => {
        init();
        const button = document.getElementById('button');
        const reason = document.getElementById('unchanged');
        type('body', '2');
        expect(button.disabled).toBe(false);
        expect(reason.hidden).toBe(true);
        expect(button.hasAttribute('aria-describedby')).toBe(false);
        type('body', '0');
        type('fatigue', '4');
        expect(button.disabled).toBe(true);
        expect(reason.hidden).toBe(false);
        expect(button.getAttribute('aria-describedby')).toBe('unchanged');
        type('fatigue', '5');
        expect(button.disabled).toBe(false);
    });

    test('a box of any other form changes nothing', () => {
        const button = document.getElementById('button');
        onInput({ target: document.getElementById('elsewhere') });
        onInput({ target: null });
        expect(button.disabled).toBe(true);
    });

    test.each(['number', 'box'])('a form missing a %s keeps Set off with its reason', (without) => {
        document.body.innerHTML = damageForm({ without });
        init();
        const button = document.getElementById('button');
        const reason = document.getElementById('unchanged');
        button.disabled = false;
        reason.hidden = true;
        // Typing in what is there throws nothing in the document's listener.
        expect(() => type('fatigue', '6')).not.toThrow();
        expect(button.disabled).toBe(true);
        expect(reason.hidden).toBe(false);
        expect(reason.textContent).toBe('Reload');
        expect(button.getAttribute('aria-describedby')).toBe('unchanged');
        expect(() => paintSet(document.getElementById('set'))).not.toThrow();
    });
});

describe('the damage set by hand, as the page loads', () => {
    test('a box that already differs turns Set on', () => {
        document.body.innerHTML = damageForm();
        document.getElementById('fatigue').value = '6';
        init();
        expect(document.getElementById('button').disabled).toBe(false);
        expect(document.getElementById('unchanged').hidden).toBe(true);
    });

    test('a part missing keeps Set off with its reason', () => {
        document.body.innerHTML = damageForm({ without: 'box' });
        document.getElementById('button').disabled = false;
        init();
        expect(document.getElementById('button').disabled).toBe(true);
        expect(document.getElementById('unchanged').textContent).toBe('Reload');
    });

    test('a reason with no words for an unreadable form keeps the words it shows', () => {
        document.body.innerHTML = damageForm({ without: 'number' });
        document.getElementById('unchanged').removeAttribute('data-unreadable');
        // On before the load, so that the paint is what turns it off.
        document.getElementById('button').disabled = false;
        init();
        expect(document.getElementById('button').disabled).toBe(true);
        expect(document.getElementById('unchanged').textContent).toBe('Change a box');
    });

    test('without expedition.js before it, it says so in the console', () => {
        document.body.innerHTML = damageForm();
        delete window.expedition;
        // The one message this test means to reach, kept out of the guard.
        const logged = jest.spyOn(console, 'error').mockImplementation(() => {});
        try {
            init();
            expect(logged).toHaveBeenCalledWith(
                expect.stringContaining('PAINTED_EVENT'),
            );
        } finally {
            logged.mockRestore();
        }
    });
});

describe('the damage set by hand, after the dashboard is drawn again', () => {
    test('a box typed in and put back by the redraw turns Set on', () => {
        jest.resetModules();
        // Handed on to jest.setup.js's guard, and counted: the real
        // expedition.js loaded first means nothing is said.
        const logged = jest.spyOn(console, 'error');
        try {
            document.body.innerHTML = `
                <div id="expedition-dashboard">
                    <div data-expedition-panel="combat">${damageForm()}</div>
                </div>`;
            const expedition = require('../expedition.js');
            const combat = require('../expedition-combat.js');
            combat.init();
            // Typed, and no input fired (as a redraw puts it back).
            document.getElementById('fatigue').value = '6';
            expedition.paint({ panels: { combat: damageForm() } });
            expect(document.getElementById('fatigue').value).toBe('6');
            expect(document.getElementById('button').disabled).toBe(false);
            expect(document.getElementById('unchanged').hidden).toBe(true);
            expect(logged).not.toHaveBeenCalled();
        } finally {
            logged.mockRestore();
        }
    });
});
