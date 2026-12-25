/**
 * Unit tests for expedition-combat.js: the combat workbench's form is sent
 * when one of its controls changes, and nothing else is; the form that sets
 * a blow's damage turns Set on only while a box differs from the loss now.
 */

const { init, onChange, onInput } = require('../expedition-combat.js');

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

describe('the damage set by hand', () => {
    beforeEach(() => {
        document.body.innerHTML = `
            <form id="set" data-damage-set data-fatigue="4" data-body="0">
                <input type="number" name="fatigue" value="4" id="fatigue">
                <input type="number" name="body" value="0" id="body">
                <button type="submit" id="button" disabled aria-describedby="unchanged">Set</button>
                <span id="unchanged" data-damage-set-unchanged>Change a box</span>
            </form>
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
});
