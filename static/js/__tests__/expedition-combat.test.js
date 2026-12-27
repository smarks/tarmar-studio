/**
 * Unit tests for expedition-combat.js: the combat workbench's form is sent
 * when one of its controls changes, and nothing else is; a box of the form
 * that sets a blow's damage is never left empty, nor sent so.
 */

const { init, onChange } = require('../expedition-combat.js');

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
            <form id="set" data-damage-set data-expedition-action>
                <input type="number" name="fatigue" value="4" id="fatigue">
                <input type="number" name="body" value="0" id="body">
                <button type="submit">Set</button>
            </form>
            <form id="other"><input type="number" name="fatigue" value="4" id="elsewhere"></form>`;
        init();
    });

    const box = (id) => document.getElementById(id);

    function leave(id, value) {
        box(id).focus();
        box(id).value = value;
        box(id).blur();
    }

    test('a box emptied goes to 0 when it is left, and one with a number keeps it', () => {
        leave('fatigue', '');
        leave('body', '12');
        expect(box('fatigue').value).toBe('0');
        expect(box('body').value).toBe('12');
    });

    test('a roll\'s box emptied goes to 0 too, and what follows the box hears it', () => {
        box('other').insertAdjacentHTML('beforeend', '<input type="number" id="roll" value="9" data-empty-is-zero>');
        const heard = jest.fn();
        document.body.addEventListener('input', heard, { once: true });
        leave('roll', '');
        expect(box('roll').value).toBe('0');
        expect(heard).toHaveBeenCalledTimes(1);
    });

    test('a box of any other form may be left empty', () => {
        leave('elsewhere', '');
        expect(box('elsewhere').value).toBe('');
    });

    test('what the browser cannot read as a number is left as typed', () => {
        Object.defineProperty(box('fatigue'), 'validity', { value: { badInput: true } });
        leave('fatigue', '');
        expect(box('fatigue').value).toBe('');
    });

    test('a box still empty when the form is sent is sent as 0', () => {
        box('fatigue').focus();
        box('fatigue').value = '';
        let sent = null;
        const form = box('set');
        // Read where expedition.js reads it, on the way up.
        form.addEventListener('submit', (event) => {
            event.preventDefault();
            sent = Object.fromEntries(new FormData(form));
        });
        form.requestSubmit();
        expect(sent).toEqual({ fatigue: '0', body: '0' });
    });
});
