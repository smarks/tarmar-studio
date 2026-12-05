/**
 * Unit tests for autosave.js
 */

const { initAutosave } = require('../autosave.js');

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
        document.querySelector('[data-field="active"] input').checked = false;
        document.querySelector('[data-field="role"] select').value = 'dm';

        initAutosave({ updateUrl: '/update/' });
        await settle();
        expect(fetch).not.toHaveBeenCalled();

        // Leaving the field sends it, as it would send a value typed there.
        nameInput.dispatchEvent(new Event('blur'));
        await settle();
        expect(sentBodies()).toEqual([{ field: 'name', value: 'Put Back By The Browser' }]);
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
