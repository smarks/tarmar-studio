/**
 * Unit tests for expedition-combat.js: the combat workbench's form is sent
 * when one of its controls changes, and nothing else is.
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
