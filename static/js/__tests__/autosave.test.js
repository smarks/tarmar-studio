/**
 * Unit tests for autosave.js
 */

const { AUTOSAVE_PUT_BACK_EVENT, initAutosave } = require('../autosave.js');
const { jsonResponse } = require('./test-helpers');

describe('initAutosave', () => {
    let fetchMock;

    beforeEach(() => {
        fetch.mockClear();
        fetchMock = fetch.mockResolvedValue({
            json: () => Promise.resolve({ success: true })
        });

        document.body.innerHTML = `
            <div data-field="name">
                <input class="autosave" type="text" value="Original Name">
            </div>
            <div data-field="email">
                <input class="autosave" type="text" value="test@example.com">
            </div>
            <div data-field="active">
                <input class="autosave" type="checkbox" checked>
            </div>
            <div data-field="role">
                <select class="autosave">
                    <option value="player" selected>Player</option>
                    <option value="dm">DM</option>
                </select>
            </div>
        `;
    });

    test('stores original values on init', () => {
        initAutosave({
            updateUrl: '/update/'
        });

        // Original values stored internally - verify by checking fields haven't changed
        const nameInput = document.querySelector('[data-field="name"] input');
        expect(nameInput.value).toBe('Original Name');
    });

    test('saves text field on blur when value changed', async () => {
        initAutosave({
            updateUrl: '/update/'
        });

        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        // Wait for async operations
        await new Promise(resolve => setTimeout(resolve, 0));

        expect(fetch).toHaveBeenCalledWith('/update/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': 'test-token'
            },
            body: JSON.stringify({ field: 'name', value: 'New Name' }),
            signal: expect.any(AbortSignal)
        });
    });

    test('does not save text field when value unchanged', async () => {
        initAutosave({
            updateUrl: '/update/'
        });

        const nameInput = document.querySelector('[data-field="name"] input');
        // Value unchanged
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(fetch).not.toHaveBeenCalled();
    });

    test('adds saving class during save', async () => {
        let resolvePromise;
        fetch.mockImplementation(() => new Promise(resolve => {
            resolvePromise = () => resolve({
                json: () => Promise.resolve({ success: true })
            });
        }));

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        // Should have saving class while request is pending
        expect(container.classList.contains('saving')).toBe(true);

        // Resolve the fetch
        resolvePromise();
        await new Promise(resolve => setTimeout(resolve, 0));

        expect(container.classList.contains('saving')).toBe(false);
    });

    test('adds saved class on success', async () => {
        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(container.classList.contains('saved')).toBe(true);
    });

    test('adds error class on failure', async () => {
        fetch.mockResolvedValue({
            ok: true,
            json: () => Promise.resolve({ success: false })
        });

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(container.classList.contains('error')).toBe(true);
    });

    test('reverts value on error', async () => {
        fetch.mockResolvedValue({
            ok: true,
            json: () => Promise.resolve({ success: false })
        });

        initAutosave({
            updateUrl: '/update/'
        });

        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(nameInput.value).toBe('Original Name');
    });

    test('treats non-2xx response without success field as failure', async () => {
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ error: 'Forbidden' })
        });

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));
        await new Promise(resolve => setTimeout(resolve, 0));

        expect(container.classList.contains('error')).toBe(true);
        expect(container.querySelector('.autosave-error').textContent).toBe('Forbidden');
    });

    test('shows server error message inline next to field on validation failure', async () => {
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ success: false, error: 'Name cannot contain emoji' })
        });

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = '🎲';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        const errorEl = container.querySelector('.autosave-error');
        expect(errorEl).not.toBeNull();
        expect(errorEl.textContent).toBe('Name cannot contain emoji');
        expect(errorEl.getAttribute('role')).toBe('alert');
    });

    test('shows generic error when server omits message', async () => {
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ success: false })
        });

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(container.querySelector('.autosave-error').textContent).toBe('Save failed');
    });

    test('shows network error on fetch rejection', async () => {
        fetch.mockRejectedValue(new Error('boom'));

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(container.querySelector('.autosave-error').textContent).toBe('Network error — try again');
    });

    test('error message is removed when user starts editing again', async () => {
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ success: false, error: 'Too long' })
        });

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));
        expect(container.querySelector('.autosave-error')).not.toBeNull();

        nameInput.dispatchEvent(new Event('input'));
        expect(container.querySelector('.autosave-error')).toBeNull();
        expect(container.classList.contains('error')).toBe(false);
    });

    test('successful save after error clears the error indicator', async () => {
        // First call: failure.
        fetch.mockResolvedValueOnce({
            ok: false,
            json: () => Promise.resolve({ success: false, error: 'bad' })
        });
        // Second call: success.
        fetch.mockResolvedValueOnce({
            ok: true,
            json: () => Promise.resolve({ success: true })
        });

        initAutosave({
            updateUrl: '/update/'
        });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'First';
        nameInput.dispatchEvent(new Event('blur'));
        await new Promise(resolve => setTimeout(resolve, 0));
        expect(container.querySelector('.autosave-error')).not.toBeNull();

        nameInput.value = 'Second';
        nameInput.dispatchEvent(new Event('blur'));
        await new Promise(resolve => setTimeout(resolve, 0));
        expect(container.querySelector('.autosave-error')).toBeNull();
        expect(container.classList.contains('saved')).toBe(true);
    });

    test('saves checkbox on change', async () => {
        initAutosave({
            updateUrl: '/update/'
        });

        const checkbox = document.querySelector('[data-field="active"] input');
        checkbox.checked = false;
        checkbox.dispatchEvent(new Event('change'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(fetch).toHaveBeenCalledWith('/update/', expect.objectContaining({
            body: JSON.stringify({ field: 'active', value: false })
        }));
    });

    test('saves select on change', async () => {
        initAutosave({
            updateUrl: '/update/'
        });

        const select = document.querySelector('[data-field="role"] select');
        select.value = 'dm';
        select.dispatchEvent(new Event('change'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(fetch).toHaveBeenCalledWith('/update/', expect.objectContaining({
            body: JSON.stringify({ field: 'role', value: 'dm' })
        }));
    });

    test('calls onSuccess callback when provided', async () => {
        const onSuccess = jest.fn();

        initAutosave({
            updateUrl: '/update/',
            onSuccess
        });

        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(onSuccess).toHaveBeenCalledWith('name', 'New Name', { success: true });
    });

    test('validates field when validate function provided', async () => {
        const validate = jest.fn().mockReturnValue(false);

        initAutosave({
            updateUrl: '/update/',
            validate
        });

        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.value = 'Invalid';
        nameInput.dispatchEvent(new Event('blur'));

        await new Promise(resolve => setTimeout(resolve, 0));

        expect(validate).toHaveBeenCalledWith('name', 'Invalid', nameInput);
        expect(fetch).not.toHaveBeenCalled();
        expect(nameInput.value).toBe('Original Name');
        // A refusal is said, not silent (issue #339, item 23).
        const container = document.querySelector('[data-field="name"]');
        expect(container.classList.contains('error')).toBe(true);
        expect(container.textContent).toContain('That value cannot be saved.');
    });

    test('a validator that gives a reason has it shown beside the field', async () => {
        initAutosave({
            updateUrl: '/update/',
            validate: (field, value) => (field === 'name' && !value ? 'A character needs a name.' : true),
        });

        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.value = '';
        nameInput.dispatchEvent(new Event('blur'));

        const container = document.querySelector('[data-field="name"]');
        expect(fetch).not.toHaveBeenCalled();
        expect(nameInput.value).toBe('Original Name');
        expect(container.textContent).toContain('A character needs a name.');
    });

    test('a reply that is not JSON is reported as a network error, not a refusal', async () => {
        // A 500 that returns Django's HTML error page. The saver says the
        // request did not get through, as it did before postForSuccess (#338).
        fetch.mockResolvedValue({
            ok: false,
            status: 500,
            json: () => Promise.reject(new Error('Unexpected token <'))
        });
        initAutosave({ updateUrl: '/update/' });

        const container = document.querySelector('[data-field="name"]');
        const nameInput = container.querySelector('input');
        nameInput.value = 'New Name';
        nameInput.dispatchEvent(new Event('blur'));
        await new Promise(resolve => setTimeout(resolve, 0));
        await new Promise(resolve => setTimeout(resolve, 0));

        expect(container.querySelector('.autosave-error').textContent).toBe('Network error — try again');
        expect(nameInput.value).toBe('Original Name');
    });

    test('saves on Enter key press', async () => {
        initAutosave({
            updateUrl: '/update/'
        });

        const nameInput = document.querySelector('[data-field="name"] input');

        // Focus the input first
        nameInput.focus();
        nameInput.value = 'New Name';

        // Dispatch Enter key which calls blur()
        const enterEvent = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true });
        nameInput.dispatchEvent(enterEvent);

        // The blur triggered by Enter will then trigger the save
        await new Promise(resolve => setTimeout(resolve, 0));

        expect(fetch).toHaveBeenCalled();
    });

    test('returns saveField function for external use', () => {
        const result = initAutosave({
            updateUrl: '/update/'
        });

        expect(typeof result.saveField).toBe('function');
    });

    test('a textarea reverts on error and keeps Enter for new lines (#339 item 17)', async () => {
        document.body.insertAdjacentHTML('beforeend', `
            <div data-field="description">
                <textarea class="autosave">Old words</textarea>
            </div>
        `);
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ success: false, error: 'Too long' })
        });
        initAutosave({ updateUrl: '/update/' });

        const textarea = document.querySelector('[data-field="description"] textarea');
        textarea.focus();
        const blurSpy = jest.spyOn(textarea, 'blur');
        const enterEvent = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
        textarea.dispatchEvent(enterEvent);
        expect(blurSpy).not.toHaveBeenCalled();
        expect(enterEvent.defaultPrevented).toBe(false);

        textarea.value = 'New words';
        textarea.dispatchEvent(new Event('blur'));
        await new Promise(resolve => setTimeout(resolve, 0));
        await new Promise(resolve => setTimeout(resolve, 0));

        const container = document.querySelector('[data-field="description"]');
        expect(container.classList.contains('error')).toBe(true);
        expect(container.textContent).toContain('Too long');
        expect(textarea.value).toBe('Old words');
    });

    describe('a field that keeps refused text (data-keeps-refused-text)', () => {
        function longField() {
            document.body.insertAdjacentHTML('beforeend', `
                <div data-field="notes">
                    <textarea class="autosave" data-keeps-refused-text>Old words</textarea>
                </div>
            `);
            initAutosave({ updateUrl: '/update/' });
            return document.querySelector('[data-field="notes"] textarea');
        }

        async function leave(textarea, text) {
            textarea.value = text;
            textarea.dispatchEvent(new Event('blur'));
            await new Promise(resolve => setTimeout(resolve, 0));
            await new Promise(resolve => setTimeout(resolve, 0));
        }

        test('a refused save says why and leaves what was typed', async () => {
            fetch.mockResolvedValue({
                ok: false,
                json: () => Promise.resolve({ error: 'Changed somewhere else' })
            });
            const textarea = longField();

            await leave(textarea, 'A long paragraph nobody wants to type twice');

            const container = document.querySelector('[data-field="notes"]');
            expect(container.classList.contains('error')).toBe(true);
            expect(container.classList.contains('saved')).toBe(false);
            expect(container.textContent).toContain('Changed somewhere else');
            expect(textarea.value).toBe('A long paragraph nobody wants to type twice');
        });

        test('a save that does not get through leaves what was typed too', async () => {
            fetch.mockRejectedValue(new Error('offline'));
            const textarea = longField();

            await leave(textarea, 'Typed while the network was away');

            expect(document.querySelector('[data-field="notes"]').classList.contains('error')).toBe(true);
            expect(textarea.value).toBe('Typed while the network was away');
        });

        test('the text kept is sent again when the field is left again', async () => {
            fetch.mockResolvedValueOnce({
                ok: false,
                json: () => Promise.resolve({ error: 'Not now' })
            });
            const textarea = longField();
            await leave(textarea, 'Kept and sent again');
            fetch.mockResolvedValue({
                ok: true,
                json: () => Promise.resolve({ success: true, value: 'Kept and sent again' })
            });

            textarea.dispatchEvent(new Event('blur'));
            await new Promise(resolve => setTimeout(resolve, 0));
            await new Promise(resolve => setTimeout(resolve, 0));

            expect(fetch).toHaveBeenCalledTimes(2);
            expect(JSON.parse(fetch.mock.calls[1][1].body).value).toBe('Kept and sent again');
            expect(document.querySelector('[data-field="notes"]').classList.contains('saved')).toBe(true);
            expect(textarea.value).toBe('Kept and sent again');
        });

        test('a field beside it without the mark is still put back', async () => {
            fetch.mockResolvedValue({
                ok: false,
                json: () => Promise.resolve({ success: false, error: 'No' })
            });
            document.body.insertAdjacentHTML('beforeend', `
                <div data-field="title"><input type="text" class="autosave" value="Old title"></div>
            `);
            longField();
            const title = document.querySelector('[data-field="title"] input');

            title.value = 'New title';
            title.dispatchEvent(new Event('blur'));
            await new Promise(resolve => setTimeout(resolve, 0));
            await new Promise(resolve => setTimeout(resolve, 0));

            expect(title.value).toBe('Old title');
        });
    });
});

describe('typing cancelled by another script (AUTOSAVE_PUT_BACK_EVENT)', () => {
    const box = () => document.querySelector('input');
    const holder = () => document.querySelector('[data-field]');
    const settled = () => new Promise((resolve) => { setTimeout(resolve, 0); });
    const cancel = () => box().dispatchEvent(new Event(AUTOSAVE_PUT_BACK_EVENT));

    function type(value) {
        box().value = value;
        box().dispatchEvent(new Event('input', { bubbles: true }));
    }

    beforeEach(() => {
        fetch.mockReset();
        document.body.innerHTML = `
            <div data-field="name">
                <input class="autosave" type="text" value="Saved" data-keeps-refused-text>
            </div>`;
        initAutosave({ updateUrl: '/update/' });
    });

    test('the event has one name, which other scripts read from the page', () => {
        expect(window.AUTOSAVE_PUT_BACK_EVENT).toBe(AUTOSAVE_PUT_BACK_EVENT);
    });

    test('text typed and not sent gives way to the saved text, and leaving the box sends nothing', async () => {
        type('Half a na');
        cancel();
        expect(box().value).toBe('Saved');
        box().dispatchEvent(new Event('blur'));
        await settled();
        expect(fetch).not.toHaveBeenCalled();
    });

    test('refused text gives way too, its refusal cleared, and is not sent again', async () => {
        fetch.mockResolvedValue(jsonResponse({ success: false, error: 'A name is needed' }, { status: 400 }));
        type('   ');
        box().dispatchEvent(new Event('blur'));
        await settled();
        expect(holder().classList.contains('error')).toBe(true);
        expect(box().value).toBe('   ');
        fetch.mockClear();

        cancel();
        expect(box().value).toBe('Saved');
        expect(holder().classList.contains('error')).toBe(false);
        box().dispatchEvent(new Event('blur'));
        await settled();
        expect(fetch).not.toHaveBeenCalled();
    });

    test('a refusal whose text has gone back already is cleared too', async () => {
        box().removeAttribute('data-keeps-refused-text');
        fetch.mockResolvedValue(jsonResponse({ success: false, error: 'A name is needed' }, { status: 400 }));
        type('Refused');
        box().dispatchEvent(new Event('blur'));
        await settled();
        expect(box().value).toBe('Saved');
        expect(holder().classList.contains('error')).toBe(true);
        cancel();
        expect(holder().classList.contains('error')).toBe(false);
    });

    test('a save on its way is not taken back: its text stands, and what was typed after it goes', async () => {
        let answer;
        fetch.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
        type('Sent');
        box().dispatchEvent(new Event('blur'));
        await settled();
        type('Sent and more');
        cancel();
        expect(box().value).toBe('Sent');
        answer(jsonResponse({ success: true, value: 'Sent' }));
        await settled();
        box().dispatchEvent(new Event('blur'));
        await settled();
        expect(fetch).toHaveBeenCalledTimes(1);
        // Kept, it is what the next cancel puts back.
        type('Other');
        cancel();
        expect(box().value).toBe('Sent');
    });
});

describe('two saves of the same field (issue #660)', () => {
    beforeEach(() => {
        fetch.mockReset();
        document.body.innerHTML = `
            <div data-field="name">
                <input class="autosave" type="text" value="Original Name">
            </div>
        `;
    });

    /**
     * A fetch mock whose responses settle in the order the test chooses.
     * @param {number[]} order - indexes of the calls, in the order they answer
     * @returns {{settle: () => void}} - settles them all, in that order
     */
    function outOfOrderFetch(order) {
        const settlers = [];
        fetch.mockImplementation(() => new Promise((resolve) => {
            settlers.push(() => resolve({ json: () => Promise.resolve({ success: true }) }));
        }));
        return {
            settle: () => order.forEach((index) => settlers[index] && settlers[index]()),
        };
    }

    test('the second is not sent until the first has answered', async () => {
        const responses = outOfOrderFetch([0, 1]);
        initAutosave({ updateUrl: '/update/' });
        const input = document.querySelector('[data-field="name"] input');

        input.value = 'First';
        input.dispatchEvent(new Event('blur'));
        input.value = 'Second';
        input.dispatchEvent(new Event('blur'));
        await new Promise((resolve) => setTimeout(resolve, 0));

        // Nothing used to hold the second back, so both were outstanding at
        // once and the server could answer them in either order.
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(JSON.parse(fetch.mock.calls[0][1].body).value).toBe('First');

        responses.settle();
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(fetch).toHaveBeenCalledTimes(2);
        expect(JSON.parse(fetch.mock.calls[1][1].body).value).toBe('Second');
    });

    test('a refusal after two saves reverts to what the server holds', async () => {
        // The first save succeeds, the second is refused: the input must go
        // back to the first value, which is the one on the row -- not to the
        // value the page loaded with, which the old code would have written
        // when the two answers crossed.
        fetch
            .mockResolvedValueOnce({ json: () => Promise.resolve({ success: true }) })
            .mockResolvedValueOnce({
                ok: false,
                json: () => Promise.resolve({ success: false, error: 'No' }),
            });
        initAutosave({ updateUrl: '/update/' });
        const input = document.querySelector('[data-field="name"] input');

        input.value = 'First';
        input.dispatchEvent(new Event('blur'));
        await new Promise((resolve) => setTimeout(resolve, 0));
        input.value = 'Second';
        input.dispatchEvent(new Event('blur'));
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(input.value).toBe('First');
        expect(document.querySelector('[data-field="name"]').classList.contains('error')).toBe(true);
    });

    test('a failed save does not strand the next one behind it', async () => {
        fetch
            .mockRejectedValueOnce(new TypeError('Failed to fetch'))
            .mockResolvedValueOnce({ json: () => Promise.resolve({ success: true }) });
        initAutosave({ updateUrl: '/update/' });
        const input = document.querySelector('[data-field="name"] input');

        input.value = 'First';
        input.dispatchEvent(new Event('blur'));
        input.value = 'Second';
        input.dispatchEvent(new Event('blur'));
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(fetch).toHaveBeenCalledTimes(2);
        expect(document.querySelector('[data-field="name"]').classList.contains('saved')).toBe(true);
    });
});

describe('one queue for the page (issue #241)', () => {
    beforeEach(() => {
        fetch.mockReset();
        document.body.innerHTML = `
            <div data-field="discord">
                <input class="autosave" type="text" value="">
            </div>
            <div data-field="preferred_contact">
                <select class="autosave">
                    <option value="" selected>---</option>
                    <option value="discord">Discord</option>
                </select>
            </div>
        `;
    });

    /** Let every settled promise run its callbacks. */
    const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

    /**
     * A fetch whose answers are held until the test lets each one go.
     * @returns {function(number, object, boolean=): void} release(index, body, ok)
     */
    function heldFetch() {
        const answers = [];
        fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
        return (index, body, ok = true) => answers[index]({ ok, json: () => Promise.resolve(body) });
    }

    test('a save of another field waits for the one in flight', async () => {
        const release = heldFetch();
        initAutosave({ updateUrl: '/update/' });
        const discord = document.querySelector('[data-field="discord"] input');
        const select = document.querySelector('[data-field="preferred_contact"] select');

        discord.value = 'quickpicker';
        discord.dispatchEvent(new Event('blur'));
        select.value = 'discord';
        select.dispatchEvent(new Event('change'));
        await settle();

        // The pick used to go at once, beside the Discord save it depends on,
        // so the server could read the account before Discord was on it.
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(JSON.parse(fetch.mock.calls[0][1].body).field).toBe('discord');

        release(0, { success: true });
        await settle();

        expect(fetch).toHaveBeenCalledTimes(2);
        expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ field: 'preferred_contact', value: 'discord' });
    });

    test('a refused save does not hold back the next field', async () => {
        const release = heldFetch();
        initAutosave({ updateUrl: '/update/' });
        const discord = document.querySelector('[data-field="discord"] input');
        const select = document.querySelector('[data-field="preferred_contact"] select');

        discord.value = 'x';
        discord.dispatchEvent(new Event('blur'));
        select.value = 'discord';
        select.dispatchEvent(new Event('change'));
        release(0, { success: false, error: 'Too short' }, false);
        await settle();

        expect(fetch).toHaveBeenCalledTimes(2);
        expect(document.querySelector('[data-field="discord"]').textContent).toContain('Too short');
    });

    test('a save that never reaches the server does not hold back the next field', async () => {
        fetch
            .mockRejectedValueOnce(new TypeError('Failed to fetch'))
            .mockResolvedValueOnce({ ok: true, json: () => Promise.resolve({ success: true }) });
        initAutosave({ updateUrl: '/update/' });
        const discord = document.querySelector('[data-field="discord"] input');
        const select = document.querySelector('[data-field="preferred_contact"] select');

        discord.value = 'quickpicker';
        discord.dispatchEvent(new Event('blur'));
        select.value = 'discord';
        select.dispatchEvent(new Event('change'));
        await settle();

        expect(fetch).toHaveBeenCalledTimes(2);
        expect(document.querySelector('[data-field="discord"]').textContent).toContain(FIELD_NETWORK_ERROR);
        expect(document.querySelector('[data-field="preferred_contact"]').classList.contains('saved')).toBe(true);
    });

    test('a save waiting behind another field shows as saving until it is answered', async () => {
        const release = heldFetch();
        initAutosave({ updateUrl: '/update/' });
        const discord = document.querySelector('[data-field="discord"] input');
        const select = document.querySelector('[data-field="preferred_contact"] select');
        const pickCell = document.querySelector('[data-field="preferred_contact"]');

        discord.value = 'quickpicker';
        discord.dispatchEvent(new Event('blur'));
        select.value = 'discord';
        select.dispatchEvent(new Event('change'));

        // Not sent yet, and it says so rather than looking settled.
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(pickCell.classList.contains('saving')).toBe(true);

        release(0, { success: true });
        await settle();
        release(1, { success: true });
        await settle();
        expect(pickCell.classList.contains('saving')).toBe(false);
        expect(pickCell.classList.contains('saved')).toBe(true);
    });

    test('each save is sent with a signal that gives up on it after a time', () => {
        heldFetch();
        const timeout = jest.spyOn(AbortSignal, 'timeout');
        initAutosave({ updateUrl: '/update/' });
        const select = document.querySelector('[data-field="preferred_contact"] select');

        select.value = 'discord';
        select.dispatchEvent(new Event('change'));

        expect(timeout).toHaveBeenCalledTimes(1);
        expect(fetch.mock.calls[0][1].signal).toBe(timeout.mock.results[0].value);
        timeout.mockRestore();
    });

    test('a browser without AbortSignal.timeout still sends the save, without a limit', async () => {
        // Safari before 16. The call used to throw inside send(), so the save
        // never went and the field stayed marked as saving.
        fetch.mockResolvedValue({ ok: true, json: () => Promise.resolve({ success: true }) });
        const timeout = Object.getOwnPropertyDescriptor(AbortSignal, 'timeout');
        Object.defineProperty(AbortSignal, 'timeout', { value: undefined, configurable: true, writable: true });
        try {
            initAutosave({ updateUrl: '/update/' });
            const select = document.querySelector('[data-field="preferred_contact"] select');

            select.value = 'discord';
            select.dispatchEvent(new Event('change'));
            await settle();

            expect(fetch).toHaveBeenCalledTimes(1);
            expect(fetch.mock.calls[0][1].signal).toBeUndefined();
            expect(document.querySelector('[data-field="preferred_contact"]').classList.contains('saved')).toBe(true);
        } finally {
            Object.defineProperty(AbortSignal, 'timeout', timeout);
        }
    });

    test('a save that times out keeps what was typed and is sent again on the next blur', async () => {
        // A worker can outlast the client's limit and keep the save, so
        // putting the old value back could leave the page disagreeing with
        // the row (#660). The field keeps the value and says the save got no
        // answer.
        fetch
            .mockRejectedValueOnce(new DOMException('signal timed out', 'TimeoutError'))
            .mockResolvedValueOnce({ ok: true, json: () => Promise.resolve({ success: true }) });
        initAutosave({ updateUrl: '/update/' });
        const discord = document.querySelector('[data-field="discord"] input');
        const cell = document.querySelector('[data-field="discord"]');
        const heardInput = jest.fn();
        discord.addEventListener('input', heardInput);

        discord.value = 'slow_name';
        discord.dispatchEvent(new Event('blur'));
        await settle();

        expect(discord.value).toBe('slow_name');
        expect(heardInput).not.toHaveBeenCalled();
        expect(cell.classList.contains('error')).toBe(true);
        expect(cell.classList.contains('saving')).toBe(false);
        expect(cell.textContent).toContain('no answer in time');
        expect(cell.textContent).not.toContain(FIELD_NETWORK_ERROR);

        discord.dispatchEvent(new Event('blur'));
        await settle();

        expect(fetch).toHaveBeenCalledTimes(2);
        expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ field: 'discord', value: 'slow_name' });
        expect(cell.classList.contains('saved')).toBe(true);
    });

    test('a page with nothing in flight posts at once', () => {
        heldFetch();
        initAutosave({ updateUrl: '/update/' });
        const select = document.querySelector('[data-field="preferred_contact"] select');

        select.value = 'discord';
        select.dispatchEvent(new Event('change'));

        expect(fetch).toHaveBeenCalledTimes(1);
    });
});

describe('a revert tells the field (issue #241)', () => {
    beforeEach(() => {
        fetch.mockReset();
        document.body.innerHTML = `
            <div data-field="discord">
                <input class="autosave" type="text" value="old_name">
            </div>
            <div data-field="active">
                <input class="autosave" type="checkbox" checked>
            </div>
        `;
    });

    const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

    /**
     * Record the value the field holds each time it hears `input`.
     * @param {HTMLInputElement} input
     * @returns {string[]}
     */
    function heard(input) {
        const values = [];
        input.addEventListener('input', () => {
            values.push(input.type === 'checkbox' ? String(input.checked) : input.value);
        });
        return values;
    }

    test('a refused save puts the value back, fires input, and keeps the message', async () => {
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ success: false, error: 'Not a Discord name' }),
        });
        initAutosave({ updateUrl: '/update/' });
        const input = document.querySelector('[data-field="discord"] input');
        const values = heard(input);

        input.value = 'x';
        input.dispatchEvent(new Event('blur'));
        await settle();

        expect(input.value).toBe('old_name');
        // Heard once, after the value went back, so a listener reads the
        // value the server holds.
        expect(values).toEqual(['old_name']);
        const container = document.querySelector('[data-field="discord"]');
        expect(container.classList.contains('error')).toBe(true);
        expect(container.textContent).toContain('Not a Discord name');
    });

    test('a save that never reaches the server fires input as it reverts', async () => {
        fetch.mockRejectedValue(new TypeError('Failed to fetch'));
        initAutosave({ updateUrl: '/update/' });
        const input = document.querySelector('[data-field="discord"] input');
        const values = heard(input);

        input.value = 'new_name';
        input.dispatchEvent(new Event('blur'));
        await settle();

        expect(values).toEqual(['old_name']);
        expect(document.querySelector('[data-field="discord"]').textContent).toContain(FIELD_NETWORK_ERROR);
    });

    test("a validator's refusal fires input as it reverts, and keeps its message", () => {
        initAutosave({ updateUrl: '/update/', validate: () => 'Say something' });
        const input = document.querySelector('[data-field="discord"] input');
        const values = heard(input);

        input.value = 'new_name';
        input.dispatchEvent(new Event('blur'));

        expect(values).toEqual(['old_name']);
        expect(fetch).not.toHaveBeenCalled();
        expect(document.querySelector('[data-field="discord"]').textContent).toContain('Say something');
    });

    test('a refused checkbox fires input and never change, which would save it again', async () => {
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ success: false, error: 'No' }),
        });
        initAutosave({ updateUrl: '/update/' });
        const box = document.querySelector('[data-field="active"] input');
        const values = heard(box);

        box.checked = false;
        box.dispatchEvent(new Event('change'));
        await settle();

        expect(box.checked).toBe(true);
        expect(values).toEqual(['true']);
        expect(fetch).toHaveBeenCalledTimes(1);
    });

    test('a refusal leaves alone a value typed since, whose save is still to go', async () => {
        const answers = [];
        fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
        initAutosave({ updateUrl: '/update/' });
        const input = document.querySelector('[data-field="discord"] input');
        const values = heard(input);

        input.value = 'x';
        input.dispatchEvent(new Event('blur'));
        input.value = 'newer_name';
        input.dispatchEvent(new Event('blur'));
        answers[0]({ ok: false, json: () => Promise.resolve({ success: false, error: 'Too short' }) });
        await settle();

        // Putting back old_name here would leave the page showing it while
        // newer_name was saved behind it.
        expect(input.value).toBe('newer_name');
        expect(values).toEqual([]);

        answers[1]({ ok: true, json: () => Promise.resolve({ success: true }) });
        await settle();
        expect(input.value).toBe('newer_name');
        expect(document.querySelector('[data-field="discord"]').classList.contains('saved')).toBe(true);
    });

    test('a refusal leaves alone a correction the player is still typing', async () => {
        // From review: the name's save is slow, the Discord save waits behind
        // it, and the player goes back to Discord to fix it before either is
        // answered. The refusal used to write the old name over the fix.
        document.body.insertAdjacentHTML('beforeend', `
            <div data-field="name"><input class="autosave" type="text" value="a0"></div>
        `);
        const answers = [];
        fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
        initAutosave({ updateUrl: '/update/' });
        const name = document.querySelector('[data-field="name"] input');
        const discord = document.querySelector('[data-field="discord"] input');
        const values = heard(discord);

        name.value = 'a1';
        name.dispatchEvent(new Event('blur'));
        discord.value = 'bad';
        discord.dispatchEvent(new Event('blur'));
        await settle();
        discord.dispatchEvent(new Event('focus'));
        discord.value = 'fixed-in-progress';
        answers[0]({ ok: true, json: () => Promise.resolve({ success: true }) });
        await settle();
        answers[1]({ ok: false, json: () => Promise.resolve({ success: false, error: 'No' }) });
        await settle();

        expect(discord.value).toBe('fixed-in-progress');
        expect(values).toEqual([]);
        expect(document.querySelector('[data-field="discord"]').textContent).toContain('No');
    });

    describe('a refusal of the value the field already holds fires nothing', () => {
        beforeEach(() => {
            document.body.insertAdjacentHTML('beforeend', `
                <div data-field="role">
                    <select class="autosave">
                        <option value="player" selected>Player</option>
                        <option value="dm">DM</option>
                    </select>
                </div>
            `);
            fetch.mockResolvedValue({
                ok: false,
                json: () => Promise.resolve({ success: false, error: 'No' }),
            });
        });

        test.each([
            ['a text field', 'discord', 'input', 'old_name'],
            ['a select', 'role', 'select', 'player'],
            ['a checkbox', 'active', 'input', true],
        ])('%s', async (_kind, field, tag, held) => {
            const { saveField } = initAutosave({ updateUrl: '/update/' });
            const control = document.querySelector(`[data-field="${field}"] ${tag}`);
            const values = heard(control);

            await saveField(field, held);

            expect(values).toEqual([]);
            expect(document.querySelector(`[data-field="${field}"]`).textContent).toContain('No');
        });
    });
});

describe('an edit made before the script ran (issue #282)', () => {
    const settle = () => new Promise(resolve => setTimeout(resolve, 0));
    const sentBodies = () => fetch.mock.calls.map(([, request]) => JSON.parse(request.body));

    // How the page was reached, as the browser's navigation entry says;
    // jsdom keeps none, so each test says it.
    const reachedBy = (type) => {
        performance.getEntriesByType = jest.fn(
            (kind) => (kind === 'navigation' && type ? [{ type }] : []),
        );
    };

    beforeEach(() => {
        reachedBy('navigate');
        fetch.mockClear();
        fetch.mockResolvedValue({ json: () => Promise.resolve({ success: true }) });
        document.body.innerHTML = `
            <div data-field="name">
                <input class="autosave" type="text" value="Original Name">
            </div>
            <div data-field="notes">
                <textarea class="autosave">Old notes</textarea>
            </div>
            <div data-field="active">
                <input class="autosave" type="checkbox" checked>
            </div>
            <div data-field="role">
                <select class="autosave">
                    <option value="player" selected>Player</option>
                    <option value="dm">DM</option>
                </select>
            </div>
            <div data-field="rank">
                <select class="autosave">
                    <option value="" disabled>Choose</option>
                    <option value="low">Low</option>
                    <option value="high">High</option>
                </select>
            </div>
        `;
    });

    afterEach(() => {
        if (document.activeElement) document.activeElement.blur();
        delete performance.getEntriesByType;
    });

    test('a field typed in and still focused is sent when it is left', async () => {
        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.focus();
        nameInput.value = 'Typed Early';

        initAutosave({ updateUrl: '/update/' });
        await settle();
        expect(fetch).not.toHaveBeenCalled();

        nameInput.dispatchEvent(new Event('blur'));
        await settle();
        expect(sentBodies()).toEqual([{ field: 'name', value: 'Typed Early' }]);
    });

    test('a field typed in and already left is sent as the script starts', async () => {
        document.querySelector('[data-field="notes"] textarea').value = 'New notes';

        initAutosave({ updateUrl: '/update/' });
        await settle();

        expect(sentBodies()).toEqual([{ field: 'notes', value: 'New notes' }]);
    });

    test('a tick and a pick made early are sent as the script starts', async () => {
        document.querySelector('[data-field="active"] input').checked = false;
        document.querySelector('[data-field="role"] select').value = 'dm';

        initAutosave({ updateUrl: '/update/' });
        await settle();

        expect(sentBodies()).toEqual([
            { field: 'active', value: false },
            { field: 'role', value: 'dm' },
        ]);
    });

    test('fields left as the server rendered them send nothing, then or on leaving', async () => {
        initAutosave({ updateUrl: '/update/' });
        await settle();
        document.querySelectorAll('.autosave').forEach(control => {
            control.dispatchEvent(new Event('blur'));
            control.dispatchEvent(new Event('change'));
        });
        await settle();

        // The checkbox saves on every change, as it always has; nothing else
        // goes, the select with no option marked included.
        expect(sentBodies()).toEqual([{ field: 'active', value: true }]);
    });

    test('a select with no option marked starts from the first it can show', async () => {
        const rank = document.querySelector('[data-field="rank"] select');
        expect(rank.value).toBe('low');

        initAutosave({ updateUrl: '/update/' });
        rank.value = 'high';
        rank.dispatchEvent(new Event('change'));
        await settle();

        expect(sentBodies()).toEqual([{ field: 'rank', value: 'high' }]);
    });

    test('a pick and a tick made early in a control that keeps the focus are sent as the script starts', async () => {
        const select = document.querySelector('[data-field="role"] select');
        select.focus();
        select.value = 'dm';
        initAutosave({ updateUrl: '/update/' });
        await settle();
        expect(sentBodies()).toEqual([{ field: 'role', value: 'dm' }]);

        fetch.mockClear();
        document.body.innerHTML = `
            <div data-field="active"><input class="autosave" type="checkbox" checked></div>
        `;
        const box = document.querySelector('[data-field="active"] input');
        box.focus();
        box.checked = false;
        initAutosave({ updateUrl: '/update/' });
        await settle();
        expect(sentBodies()).toEqual([{ field: 'active', value: false }]);
    });

    test('a phone number typed early and left is sent as the script starts', async () => {
        document.body.innerHTML = `
            <div data-field="phone"><input class="autosave" type="tel" value="555-0100"></div>
        `;
        document.querySelector('[data-field="phone"] input').value = '555-0199';

        initAutosave({ updateUrl: '/update/' });
        await settle();

        expect(sentBodies()).toEqual([{ field: 'phone', value: '555-0199' }]);
    });

    test.each([
        ['a reload', 'reload'],
        ['a step back or forward through history', 'back_forward'],
        ['a browser that does not say', undefined],
    ])('on %s, what the fields hold as the script starts is not sent', async (_how, type) => {
        reachedBy(type);
        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.value = 'Put Back By The Browser';
        document.querySelector('[data-field="notes"] textarea').value = 'Put back notes';
        document.querySelector('[data-field="active"] input').checked = false;
        document.querySelector('[data-field="role"] select').value = 'dm';

        initAutosave({ updateUrl: '/update/' });
        await settle();
        expect(fetch).not.toHaveBeenCalled();

        // Each field shows what the server rendered, not what the browser put
        // back (issue #289), so leaving it has nothing to send: tabbing
        // through used to save the put-back value, which could be stale.
        expect(nameInput.value).toBe('Original Name');
        expect(document.querySelector('[data-field="notes"] textarea').value).toBe('Old notes');
        expect(document.querySelector('[data-field="active"] input').checked).toBe(true);
        expect(document.querySelector('[data-field="role"] select').value).toBe('player');
        nameInput.dispatchEvent(new Event('blur'));
        document.querySelector('[data-field="notes"] textarea').dispatchEvent(new Event('blur'));
        await settle();
        expect(fetch).not.toHaveBeenCalled();
    });

    test.each([
        [
            'a one-line select with none marked: the first option it can show',
            `<optgroup label="Closed" disabled><option value="shut">Shut</option></optgroup>
             <option value="off" disabled>Off</option>
             <option value="open">Open</option>
             <option value="later">Later</option>`,
            '',
            'open',
        ],
        [
            'a one-line select with two marked: the last',
            `<option value="a" selected>A</option><option value="b" selected>B</option>`,
            '',
            'b',
        ],
        [
            'a list box with none marked: none',
            `<option value="a">A</option><option value="b">B</option>`,
            ' size="3"',
            '',
        ],
        [
            'a multiple select: its first marked',
            `<option value="a">A</option><option value="b" selected>B</option>
             <option value="c" selected>C</option>`,
            ' multiple',
            'b',
        ],
    ])('%s', async (_shape, options, attributes, expected) => {
        document.body.innerHTML = `
            <div data-field="pick"><select class="autosave"${attributes}>${options}</select></div>
        `;
        const select = document.querySelector('select');
        // The browser's own reading of the same markup.
        expect(select.value).toBe(expected);

        initAutosave({ updateUrl: '/update/' });
        await settle();
        expect(fetch).not.toHaveBeenCalled();

        // Picking something else is a change from what the server rendered.
        const other = Array.from(select.options).find(
            (option) => option.value !== expected && !option.disabled && !option.closest('optgroup'),
        );
        select.value = other.value;
        select.dispatchEvent(new Event('change'));
        await settle();
        expect(sentBodies()).toEqual([{ field: 'pick', value: other.value }]);
    });

    test('a page nobody touched writes nothing as it opens, whatever the browser cleaned', async () => {
        document.body.innerHTML = `
            <div data-field="name">
                <input class="autosave" type="text" value="  Spaced Name  ">
            </div>
            <div data-field="wealth">
                <input class="autosave" type="number" value="1,000">
            </div>
        `;
        expect(document.querySelector('[data-field="wealth"] input').value).toBe('');

        initAutosave({ updateUrl: '/update/' });
        await settle();

        expect(fetch).not.toHaveBeenCalled();
    });

    test('a refusal of an early edit puts back what the server rendered', async () => {
        fetch.mockResolvedValue({ ok: true, json: () => Promise.resolve({ success: false }) });
        const nameInput = document.querySelector('[data-field="name"] input');
        nameInput.focus();
        nameInput.value = 'Typed Early';

        initAutosave({ updateUrl: '/update/' });
        nameInput.dispatchEvent(new Event('blur'));
        await settle();

        expect(nameInput.value).toBe('Original Name');
    });
});

describe('other posts on the page join its queue (issue #255)', () => {
    beforeEach(() => {
        fetch.mockReset();
        document.body.innerHTML = `
            <div data-field="intelligence">
                <input class="autosave" type="number" value="10">
            </div>
        `;
    });

    const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
    const ROLL_URL = '/roll-literacy/';
    const UPDATE_URL = '/update/';

    /**
     * A fetch whose answers are held until the test lets each one go, in the
     * order the posts were sent.
     * @returns {function(number, object, boolean=): void} release(index, body, ok)
     */
    function heldFetch() {
        const answers = [];
        fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
        return (index, body, ok = true) => answers[index]({ ok, json: () => Promise.resolve(body) });
    }

    const sentUrls = () => fetch.mock.calls.map(([url]) => url);

    /** Change INT and leave the field, which saves it. */
    function changeIntelligence(value) {
        const input = document.querySelector('[data-field="intelligence"] input');
        input.value = value;
        input.dispatchEvent(new Event('blur'));
    }

    test('on a page with nothing in flight a post is sent at once', () => {
        heldFetch();
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });

        enqueue(() => postJson(ROLL_URL, {}));

        expect(sentUrls()).toEqual([ROLL_URL]);
    });

    test('a roll waits for the save in flight and its repaint, then goes', async () => {
        const release = heldFetch();
        const order = [];
        const { enqueue } = initAutosave({
            updateUrl: UPDATE_URL,
            onSuccess: (field) => order.push(`repainted ${field}`),
        });

        changeIntelligence('14');
        const rolled = enqueue(() => {
            order.push('roll sent');
            return postJson(ROLL_URL, {});
        });
        await settle();
        // The roll used to go beside the save, so the server could roll
        // against the INT the save was replacing.
        expect(sentUrls()).toEqual([UPDATE_URL]);

        release(0, { success: true });
        await settle();
        expect(sentUrls()).toEqual([UPDATE_URL, ROLL_URL]);
        expect(order).toEqual(['repainted intelligence', 'roll sent']);

        release(1, { success: true, literacy_roll: 9 });
        await expect(rolled).resolves.toMatchObject({ ok: true, data: { literacy_roll: 9 } });
    });

    test('a save made after a post waits for that post', async () => {
        const release = heldFetch();
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });

        enqueue(() => postJson(ROLL_URL, {}));
        changeIntelligence('14');
        await settle();
        expect(sentUrls()).toEqual([ROLL_URL]);

        release(0, { success: true });
        await settle();
        expect(sentUrls()).toEqual([ROLL_URL, UPDATE_URL]);
    });

    test('a post that fails reaches its caller and holds back nothing', async () => {
        fetch
            .mockRejectedValueOnce(new TypeError('Failed to fetch'))
            .mockResolvedValueOnce({ ok: true, json: () => Promise.resolve({ success: true }) });
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });

        const rolled = enqueue(() => postJson(ROLL_URL, {}));
        changeIntelligence('14');

        await expect(rolled).rejects.toThrow('Failed to fetch');
        await settle();
        expect(sentUrls()).toEqual([ROLL_URL, UPDATE_URL]);
        expect(document.querySelector('[data-field="intelligence"]').classList.contains('saved')).toBe(true);
    });

    test('a task that throws as it is called rejects, and holds back nothing', async () => {
        fetch.mockResolvedValue({ ok: true, json: () => Promise.resolve({ success: true }) });
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });

        const broken = enqueue(() => { throw new Error('no roll URL'); });
        changeIntelligence('14');

        await expect(broken).rejects.toThrow('no roll URL');
        await settle();
        expect(sentUrls()).toEqual([UPDATE_URL]);
    });

    test('a refused save does not hold back the post behind it', async () => {
        const release = heldFetch();
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });

        changeIntelligence('99');
        const rolled = enqueue(() => postJson(ROLL_URL, {}));
        release(0, { success: false, error: 'INT runs from 3 to 18' }, false);
        await settle();

        expect(sentUrls()).toEqual([UPDATE_URL, ROLL_URL]);
        expect(document.querySelector('[data-field="intelligence"] input').value).toBe('10');
        release(1, { success: true });
        await expect(rolled).resolves.toMatchObject({ ok: true });
    });

    test('a post that never answers holds the queue no longer than a save may wait', async () => {
        jest.useFakeTimers();
        try {
            heldFetch();
            const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });

            enqueue(() => postJson(ROLL_URL, {}));
            changeIntelligence('14');
            await jest.advanceTimersByTimeAsync(29000);
            expect(sentUrls()).toEqual([ROLL_URL]);

            await jest.advanceTimersByTimeAsync(1000);
            expect(sentUrls()).toEqual([ROLL_URL, UPDATE_URL]);
        } finally {
            jest.useRealTimers();
        }
    });

    test('a post queued behind a slow one gets its whole time from when it is sent', async () => {
        jest.useFakeTimers();
        try {
            const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });
            const sent = [];
            let answerSlow;
            enqueue(() => {
                sent.push('slow');
                return new Promise((resolve) => { answerSlow = resolve; });
            });
            // Both queued at once, behind the slow one; the first never answers.
            enqueue(() => {
                sent.push('unanswered');
                return new Promise(() => {});
            });
            enqueue(() => {
                sent.push('last');
                return Promise.resolve();
            });

            await jest.advanceTimersByTimeAsync(25000);
            answerSlow();
            await jest.advanceTimersByTimeAsync(0);
            expect(sent).toEqual(['slow', 'unanswered']);

            // Timed from when it was queued, the unanswered post's turn was
            // over at 30 s, 5 s after it went, and the last went beside it.
            await jest.advanceTimersByTimeAsync(29999);
            expect(sent).toEqual(['slow', 'unanswered']);

            await jest.advanceTimersByTimeAsync(1);
            expect(sent).toEqual(['slow', 'unanswered', 'last']);
        } finally {
            jest.useRealTimers();
        }
    });
});

describe('a roll or a pick goes only when the saves before it were kept (issue #255 review)', () => {
    const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
    const ROLL_URL = '/roll-literacy/';
    const UPDATE_URL = '/update/';
    const NOT_SENT = 'Not sent: an earlier change was not kept (test words).';
    const NEEDS_EARLIER_SAVES = { needsEarlierSaves: true };

    beforeEach(() => {
        fetch.mockReset();
        document.body.innerHTML = `
            <div data-field="intelligence">
                <input class="autosave" type="number" value="10">
            </div>
            <div data-field="origin">
                <input class="autosave" type="text" value="City">
            </div>
        `;
    });

    const sentUrls = () => fetch.mock.calls.map(([url]) => url);

    /** Change a field and leave it, which saves it. */
    function change(field, value) {
        const input = document.querySelector(`[data-field="${field}"] input`);
        input.value = value;
        input.dispatchEvent(new Event('blur'));
    }

    /** Answer each save with the next of `answers`, then every other post with success. */
    function answerSaves(...answers) {
        fetch.mockImplementation((url) => {
            if (url !== UPDATE_URL) return Promise.resolve({ ok: true, json: () => Promise.resolve({ success: true }) });
            const answer = answers.shift();
            if (answer instanceof Error) return Promise.reject(answer);
            return Promise.resolve({ ok: answer.success, json: () => Promise.resolve(answer) });
        });
    }

    const kept = { success: true };
    const refused = { success: false, error: 'INT runs from 3 to 18' };

    test.each([
        ['refused', refused],
        ['lost on the way', new TypeError('Failed to fetch')],
    ])('behind a save that was %s, it is not sent and its caller is told why', async (_how, answer) => {
        answerSaves(kept, answer);
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        change('origin', 'Village');
        change('intelligence', '99');
        const rolled = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);

        const failure = await rolled.catch((error) => error);
        expect(failure).toBeInstanceOf(EarlierSaveNotKept);
        expect(whyNotSent(failure)).toBe(NOT_SENT);
        // Rolled against the INT the save was replacing, the result would
        // have stood, and a player has the one roll.
        expect(sentUrls()).toEqual([UPDATE_URL, UPDATE_URL]);
    });

    test('behind saves that were all kept, it is sent', async () => {
        answerSaves(kept, kept);
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        change('origin', 'Village');
        change('intelligence', '14');
        const rolled = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);

        await expect(rolled).resolves.toMatchObject({ ok: true });
        expect(sentUrls()).toEqual([UPDATE_URL, UPDATE_URL, ROLL_URL]);
    });

    test('a save refused before it was asked for does not hold it back', async () => {
        answerSaves(refused);
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        change('intelligence', '99');
        await settle();
        // The refusal is on the page; the roll comes after the player saw it.
        const rolled = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);

        await expect(rolled).resolves.toMatchObject({ ok: true });
        expect(sentUrls()).toEqual([UPDATE_URL, ROLL_URL]);
    });

    test('a save made after it is not waited on for its answer', async () => {
        answerSaves(refused);
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        const rolled = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);
        change('intelligence', '99');

        await expect(rolled).resolves.toMatchObject({ ok: true });
        await settle();
        expect(sentUrls()).toEqual([ROLL_URL, UPDATE_URL]);
    });

    test('a save and a plain post behind a refused save go as before', async () => {
        answerSaves(refused, kept);
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        change('intelligence', '99');
        const posted = enqueue(() => postJson(ROLL_URL, {}));
        change('origin', 'Village');

        await expect(posted).resolves.toMatchObject({ ok: true });
        await settle();
        expect(sentUrls()).toEqual([UPDATE_URL, ROLL_URL, UPDATE_URL]);
        expect(document.querySelector('[data-field="origin"]').classList.contains('saved')).toBe(true);
    });

    /**
     * Answer each post by its URL: a save of a field with the next of
     * `saveAnswers`, any other URL as `answersByUrl` says, success otherwise.
     */
    function answerByUrl(answersByUrl, ...saveAnswers) {
        fetch.mockImplementation((url) => {
            const answer = url === UPDATE_URL ? saveAnswers.shift() : (answersByUrl[url] || kept);
            return Promise.resolve(jsonResponse(answer, { ok: answer.success === true }));
        });
    }

    const EQUIPMENT_URL = '/equipment/update/';
    const WEAPON_SKILL_URL = '/weapon-skill/';
    const SKILL_CHECK_URL = '/skill-check/';
    const FATIGUE_URL = '/roll-fatigue/';

    test.each([
        ['kept', kept, [EQUIPMENT_URL, ROLL_URL]],
        ['refused', { success: false, error: 'Too heavy' }, [EQUIPMENT_URL]],
    ])('a change that is not a field save, %s, decides whether the roll behind it goes', async (_how, answer, sent) => {
        answerByUrl({ [EQUIPMENT_URL]: answer });
        initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        // An equipment change posts the Response itself, as character-edit.js
        // does; its caller reads the body after the queue has judged it.
        const changed = sendChangeAfterPageSaves(() => postWithCsrf(EQUIPMENT_URL, csrfToken(), { index: 0 }));
        const rolled = sendAfterKeptSaves(() => postJson(ROLL_URL, {}));

        await expect((await changed).json()).resolves.toEqual(answer);
        const outcome = await rolled.then(() => 'sent', (error) => error);
        expect(outcome === 'sent' ? 'sent' : whyNotSent(outcome)).toBe(answer === kept ? 'sent' : NOT_SENT);
        expect(sentUrls()).toEqual(sent);
    });

    test('a pick that was refused holds back the roll queued behind it', async () => {
        // A refused Weapon-skill tie, then a skill check: made, the check
        // would be recorded against the skill the tie did not change.
        answerByUrl({ [WEAPON_SKILL_URL]: { success: false, error: 'Tie a weapon you carry' } });
        initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        const picked = sendPickAfterKeptSaves(() => postJson(WEAPON_SKILL_URL, {}));
        const checked = sendAfterKeptSaves(() => postJson(SKILL_CHECK_URL, {}));

        await expect(picked).resolves.toMatchObject({ ok: false });
        await expect(checked).rejects.toBeInstanceOf(EarlierSaveNotKept);
        expect(sentUrls()).toEqual([WEAPON_SKILL_URL]);
    });

    test('a roll that was refused does not hold back the roll queued behind it', async () => {
        // A Fatigue roll already made, then the literacy roll before the
        // first answer: the refusal changed nothing the second is made
        // against, and "your earlier change was not saved" would not fit.
        answerByUrl({ [FATIGUE_URL]: { success: false, error: 'Fatigue is already rolled' } });
        initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        const fatigue = sendAfterKeptSaves(() => postJson(FATIGUE_URL, {}));
        const literacy = sendAfterKeptSaves(() => postJson(ROLL_URL, {}));

        await expect(fatigue).resolves.toMatchObject({ ok: false });
        await expect(literacy).resolves.toMatchObject({ ok: true });
        expect(sentUrls()).toEqual([FATIGUE_URL, ROLL_URL]);
    });

    test('a post that changes nothing, refused, does not hold a roll back', async () => {
        answerByUrl({ '/attach/': { success: false, error: 'Not at this table' } });
        initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        const attached = sendAfterPageSaves(() => postJson('/attach/', {}));
        const rolled = sendAfterKeptSaves(() => postJson(ROLL_URL, {}));

        await expect(attached).resolves.toMatchObject({ ok: false });
        await expect(rolled).resolves.toMatchObject({ ok: true });
        expect(sentUrls()).toEqual(['/attach/', ROLL_URL]);
    });

    test('a refused save the player corrected before the roll does not hold it back', async () => {
        answerByUrl({}, refused, kept);
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        change('intelligence', '99');
        change('intelligence', '14');
        const rolled = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);

        // The field's latest save is what the roll is made against.
        await expect(rolled).resolves.toMatchObject({ ok: true });
        expect(sentUrls()).toEqual([UPDATE_URL, UPDATE_URL, ROLL_URL]);
    });

    test("a kept save the player changed again, refused, before the roll still holds it back", async () => {
        answerByUrl({}, kept, refused);
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        change('intelligence', '14');
        change('intelligence', '99');
        const rolled = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);

        await expect(rolled).rejects.toBeInstanceOf(EarlierSaveNotKept);
        expect(sentUrls()).toEqual([UPDATE_URL, UPDATE_URL]);
    });

    test('where the browser has no AbortSignal.timeout, a save never answered holds back only the rolls queued in its time', async () => {
        // Safari before 16: the save goes without a limit, so its request
        // may never settle. Left unsettled, it would refuse every later
        // roll for the life of the page.
        const timeout = Object.getOwnPropertyDescriptor(AbortSignal, 'timeout');
        Object.defineProperty(AbortSignal, 'timeout', { value: undefined, configurable: true, writable: true });
        jest.useFakeTimers();
        try {
            fetch.mockImplementation((url) => (url === UPDATE_URL
                ? new Promise(() => {})
                : Promise.resolve(jsonResponse(kept))));
            const { enqueue } = initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

            change('intelligence', '14');
            const rolledInItsTime = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);
            const heldBack = rolledInItsTime.catch((error) => error);
            await jest.advanceTimersByTimeAsync(30000);
            expect(await heldBack).toBeInstanceOf(EarlierSaveNotKept);

            const rolledLater = enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES);
            await expect(rolledLater).resolves.toMatchObject({ ok: true });
            expect(sentUrls()).toEqual([UPDATE_URL, ROLL_URL]);
        } finally {
            jest.useRealTimers();
            Object.defineProperty(AbortSignal, 'timeout', timeout);
        }
    });

    test('a page that asks for it without the words to say it is told at once', () => {
        const { enqueue } = initAutosave({ updateUrl: UPDATE_URL });

        expect(() => enqueue(() => postJson(ROLL_URL, {}), NEEDS_EARLIER_SAVES))
            .toThrow('earlierSaveNotKeptMessage');
        expect(fetch).not.toHaveBeenCalled();
    });

    test("api.js's helpers reach the queue initAutosave registered", async () => {
        answerSaves(refused);
        initAutosave({ updateUrl: UPDATE_URL, earlierSaveNotKeptMessage: NOT_SENT });

        change('intelligence', '99');
        const posted = sendAfterPageSaves(() => postJson('/attach/', {}));
        const rolled = sendAfterKeptSaves(() => postJson(ROLL_URL, {}));

        await expect(posted).resolves.toMatchObject({ ok: true });
        await expect(rolled).rejects.toBeInstanceOf(EarlierSaveNotKept);
        expect(sentUrls()).toEqual([UPDATE_URL, '/attach/']);
    });
});

describe('a reload or a return through history shows what the server holds (issue #289)', () => {
    const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
    const reachedBy = (type) => {
        performance.getEntriesByType = jest.fn(
            (kind) => (kind === 'navigation' && type ? [{ type }] : []),
        );
    };

    beforeEach(() => {
        fetch.mockReset();
        fetch.mockResolvedValue({ ok: true, json: () => Promise.resolve({ success: true }) });
        document.body.innerHTML = `
            <div data-field="name">
                <input class="autosave" type="text" value="Saved Name">
            </div>
            <label><input type="checkbox" id="visibility" data-holds-saved-value> Public</label>
            <div id="pools" data-holds-saved-value>
                <input type="number" id="fatigue-now" value="12">
                <input type="hidden" id="pool-token" value="kept">
            </div>
            <input type="text" id="filter" value="">
            <input type="text" id="search" autocomplete="off" class="autosave-unrelated" value="">
        `;
    });

    afterEach(() => {
        delete performance.getEntriesByType;
    });

    test.each([
        ['a reload', 'reload'],
        ['a step back or forward through history', 'back_forward'],
    ])('on %s, a marked control is put back too, and its listeners hear it', async (_how, type) => {
        reachedBy(type);
        const visibility = document.getElementById('visibility');
        const fatigue = document.getElementById('fatigue-now');
        const filter = document.getElementById('filter');
        visibility.checked = true;
        fatigue.value = '3';
        filter.value = 'sword';
        const heard = jest.fn();
        visibility.addEventListener('input', heard);

        initAutosave({ updateUrl: '/update/' });
        await settle();

        expect(visibility.checked).toBe(false);
        expect(fatigue.value).toBe('12');
        expect(heard).toHaveBeenCalledTimes(1);
        // A control that shows no saved value is the page's own to keep.
        expect(filter.value).toBe('sword');
        expect(fetch).not.toHaveBeenCalled();
    });

    test('on a reload, the text field the player is already typing in is left to them', async () => {
        reachedBy('reload');
        const name = document.querySelector('[data-field="name"] input');
        const fatigue = document.getElementById('fatigue-now');
        name.focus();
        name.value = 'Typed While Loading';
        fatigue.value = '3';

        initAutosave({ updateUrl: '/update/' });
        await settle();

        // The other controls are put back; the one in use keeps the typing,
        // and leaving it sends it, as an edit made on this page.
        expect(fatigue.value).toBe('12');
        expect(name.value).toBe('Typed While Loading');
        name.blur();
        expect(fetch).toHaveBeenCalledTimes(1);
        expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ field: 'name', value: 'Typed While Loading' });
    });

    test('on a reload, a focused tick is still put back', async () => {
        reachedBy('reload');
        const visibility = document.getElementById('visibility');
        visibility.focus();
        visibility.checked = true;

        initAutosave({ updateUrl: '/update/' });
        await settle();

        expect(visibility.checked).toBe(false);
        visibility.blur();
    });

    test('on a page navigated to, a marked control is left as it is', async () => {
        reachedBy('navigate');
        const visibility = document.getElementById('visibility');
        visibility.checked = true;

        initAutosave({ updateUrl: '/update/' });
        await settle();

        expect(visibility.checked).toBe(true);
    });

    test('leaving turns autocomplete off on the saved-value controls only, and a return from the cache turns it back', () => {
        reachedBy('navigate');
        initAutosave({ updateUrl: '/update/' });
        const name = document.querySelector('[data-field="name"] input');
        const visibility = document.getElementById('visibility');
        const fatigue = document.getElementById('fatigue-now');
        const search = document.getElementById('search');
        name.value = 'Typed Since';
        visibility.checked = true;

        window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }));

        // A control whose autocomplete is off is not remembered with the
        // page, so a browser has nothing of it to put back.
        expect(name.getAttribute('autocomplete')).toBe('off');
        expect(visibility.getAttribute('autocomplete')).toBe('off');
        expect(fatigue.getAttribute('autocomplete')).toBe('off');
        expect(document.getElementById('pool-token').hasAttribute('autocomplete')).toBe(false);
        expect(document.getElementById('filter').hasAttribute('autocomplete')).toBe(false);
        // What each shows is its rendered value now, so a browser that puts
        // an autocomplete-off control back to that on a return from the
        // back-forward cache puts back what the page showed, not what it
        // first loaded with.
        expect(name.defaultValue).toBe('Typed Since');
        expect(visibility.defaultChecked).toBe(true);

        window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));

        // Autofill serves the open page again; an "off" of the page's own stays.
        expect(name.hasAttribute('autocomplete')).toBe(false);
        expect(visibility.hasAttribute('autocomplete')).toBe(false);
        expect(fatigue.hasAttribute('autocomplete')).toBe(false);
        expect(search.getAttribute('autocomplete')).toBe('off');
    });

    test('a select keeps its pick as its rendered value when the page is left', () => {
        reachedBy('navigate');
        document.body.innerHTML = `
            <div data-field="role">
                <select class="autosave">
                    <option value="player" selected>Player</option>
                    <option value="dm">DM</option>
                </select>
            </div>
        `;
        initAutosave({ updateUrl: '/update/' });
        const select = document.querySelector('select');
        select.value = 'dm';

        window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }));

        expect(Array.from(select.options).map((option) => option.defaultSelected)).toEqual([false, true]);
        expect(select.value).toBe('dm');
        window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
    });
});
