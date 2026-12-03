/**
 * Searchable pickers (picker.js, issue #864): typing asks the server for the
 * rows that match, the pager asks it for another page, and the answer
 * replaces the picker's body. A failed search says so and stays.
 */

function loadPicker() {
    let moduleExports;
    jest.isolateModules(() => {
        moduleExports = require('../picker.js');
    });
    return moduleExports;
}

/** A picker as templates/_picker.html renders it, inside a form. */
function buildPicker() {
    document.body.innerHTML = `
        <form id="host-form">
            <div class="picker" id="a-picker" data-picker
                 data-picker-url="/tarmar/things/picker/?session=4">
                <input type="search" data-picker-search>
                <div class="picker-body" data-picker-body>
                    <ul>
                        <li data-filter-text="morwen dmuser">Morwen</li>
                        <li data-filter-text="aldwin player">Aldwin</li>
                    </ul>
                    <p data-picker-status>2 characters, newest first</p>
                    <nav class="pagination">
                        <button type="button" data-picker-page="" disabled>Newer</button>
                        <span class="page-current">Page 1 of 2</span>
                        <button type="button" data-picker-page="2">Older</button>
                    </nav>
                </div>
            </div>
        </form>
    `;
    return document.getElementById('a-picker');
}

/** A fetch that answers each call with the next body in ``bodies``. */
function answering(...bodies) {
    const calls = [];
    global.fetch = jest.fn((url) => {
        calls.push(new URL(url));
        const body = bodies.shift();
        if (body instanceof Error) return Promise.reject(body);
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(body) });
    });
    return calls;
}

/** Let the queued promise callbacks run. */
async function settle() {
    for (let turn = 0; turn < 5; turn += 1) {
        // eslint-disable-next-line no-await-in-loop
        await Promise.resolve();
    }
}

beforeEach(() => {
    jest.useFakeTimers();
});

afterEach(() => {
    jest.useRealTimers();
    delete global.fetch;
});

test('typing asks the endpoint for the first page matching it, keeping its own query', async () => {
    const picker = buildPicker();
    const calls = answering('<ul><li>Wren</li></ul><p data-picker-status>1 character</p>');
    const { SEARCH_DELAY_MS } = loadPicker();
    const input = picker.querySelector('[data-picker-search]');

    input.value = ' wren ';
    input.dispatchEvent(new Event('input'));
    expect(global.fetch).not.toHaveBeenCalled();
    jest.advanceTimersByTime(SEARCH_DELAY_MS);
    await settle();

    expect(calls).toHaveLength(1);
    expect(calls[0].pathname).toBe('/tarmar/things/picker/');
    expect(calls[0].searchParams.get('q')).toBe('wren');
    expect(calls[0].searchParams.get('page')).toBe('1');
    expect(calls[0].searchParams.get('session')).toBe('4');
    expect(picker.querySelector('[data-picker-body]').textContent).toContain('Wren');
});

test('the rows on screen narrow at once while the server is asked', () => {
    const picker = buildPicker();
    answering('<ul></ul>');
    global.rosterFilter = require('../roster-filter.js');
    loadPicker();
    const input = picker.querySelector('[data-picker-search]');

    input.value = 'ald';
    input.dispatchEvent(new Event('input'));

    const rows = picker.querySelectorAll('li');
    expect(rows[0].hidden).toBe(true);
    expect(rows[1].hidden).toBe(false);
    delete global.rosterFilter;
});

test('Enter searches at once and does not submit the form the picker sits in', async () => {
    const picker = buildPicker();
    const calls = answering('<p data-picker-status>none</p>');
    loadPicker();
    const submitted = jest.fn((event) => event.preventDefault());
    document.getElementById('host-form').addEventListener('submit', submitted);
    const input = picker.querySelector('[data-picker-search]');
    input.value = 'kell';

    const enter = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
    input.dispatchEvent(enter);
    await settle();

    expect(enter.defaultPrevented).toBe(true);
    expect(calls).toHaveLength(1);
    expect(calls[0].searchParams.get('q')).toBe('kell');
    expect(submitted).not.toHaveBeenCalled();
});

test('the pager fetches the page it names and keeps the focus on the pager', async () => {
    const picker = buildPicker();
    const calls = answering(`
        <p data-picker-status>2 characters</p>
        <nav class="pagination">
            <button type="button" data-picker-page="1">Newer</button>
            <span class="page-current">Page 2 of 2</span>
            <button type="button" data-picker-page="" disabled>Older</button>
        </nav>`);
    loadPicker();

    picker.querySelectorAll('[data-picker-page]')[1].click();
    await settle();

    expect(calls[0].searchParams.get('page')).toBe('2');
    expect(picker.querySelector('.page-current').textContent).toBe('Page 2 of 2');
    // "Older" is disabled on the last page, so the focus moves to "Newer".
    expect(document.activeElement.textContent).toBe('Newer');
});

test('after a page loads, a click on a row is the row\'s, not the pager\'s (issue #16)', async () => {
    // The picker notes the page it shows on itself; the pager's click
    // handler finds its buttons by data-picker-page, so that note must not
    // be one -- or every click inside the picker reads as a page turn.
    const picker = buildPicker();
    const calls = answering(`
        <ul><li><button type="button" class="row-add">Add Morwen</button></li></ul>
        <nav class="pagination">
            <button type="button" data-picker-page="1">Newer</button>
            <button type="button" data-picker-page="" disabled>Older</button>
        </nav>`);
    loadPicker();
    picker.querySelectorAll('[data-picker-page]')[1].click();
    await settle();
    expect(calls).toHaveLength(1);

    const click = new MouseEvent('click', { bubbles: true, cancelable: true });
    picker.querySelector('.row-add').dispatchEvent(click);
    await settle();

    expect(click.defaultPrevented).toBe(false);
    expect(calls).toHaveLength(1);
});

test('a disabled pager button asks for nothing', () => {
    const picker = buildPicker();
    answering();
    loadPicker();

    picker.querySelectorAll('[data-picker-page]')[0].click();

    expect(global.fetch).not.toHaveBeenCalled();
});

test('only the latest search paints: a slow earlier answer is dropped', async () => {
    const picker = buildPicker();
    let releaseFirst;
    global.fetch = jest.fn()
        .mockImplementationOnce(() => new Promise((resolve) => {
            releaseFirst = () => resolve({ ok: true, status: 200, text: () => Promise.resolve('<p>first</p>') });
        }))
        .mockImplementationOnce(() => Promise.resolve(
            { ok: true, status: 200, text: () => Promise.resolve('<p>second</p>') },
        ));
    const { loadPage } = loadPicker();

    const first = loadPage(picker, 1);
    await loadPage(picker, 1);
    releaseFirst();
    await first;

    expect(picker.querySelector('[data-picker-body]').textContent).toBe('second');
});

test('a failed search says so in the status line and leaves the rows', async () => {
    const picker = buildPicker();
    global.fetch = jest.fn(() => Promise.resolve({ ok: false, status: 500 }));
    const { loadPage } = loadPicker();

    await loadPage(picker, 1);

    expect(picker.querySelector('[data-picker-status]').textContent)
        .toContain('did not reach the server (the server answered 500)');
    expect(picker.querySelectorAll('li')).toHaveLength(2);
});

test('a failed search marks its status line, and the next answer clears it', async () => {
    // A page that folds the picker away keeps it open while the mark is there
    // (the Game Master page on a phone, issue #206).
    const picker = buildPicker();
    global.fetch = jest.fn(() => Promise.resolve({ ok: false, status: 500 }));
    const { loadPage, FAILED_ATTRIBUTE } = loadPicker();

    await loadPage(picker, 1);
    expect(picker.querySelector(`[${FAILED_ATTRIBUTE}]`)).not.toBeNull();

    answering('<ul><li>Wren</li></ul><p data-picker-status>1 character</p>');
    await loadPage(picker, 1);
    expect(picker.querySelector(`[${FAILED_ATTRIBUTE}]`)).toBeNull();
});

test('a network failure is reported the same way', async () => {
    const picker = buildPicker();
    answering(new Error('offline'));
    const { loadPage } = loadPicker();

    await loadPage(picker, 1);

    expect(picker.querySelector('[data-picker-status]').textContent).toContain('(offline)');
});

test('initPickers wires markup swapped in later, once', async () => {
    document.body.innerHTML = '<div id="slot"></div>';
    const { initPickers } = loadPicker();
    const slot = document.getElementById('slot');
    slot.innerHTML = `
        <div data-picker data-picker-url="/x/">
            <input data-picker-search><div data-picker-body></div>
        </div>`;
    const calls = answering('<p>found</p>');

    initPickers(slot);
    initPickers(slot);
    const input = slot.querySelector('[data-picker-search]');
    input.value = 'a';
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));
    await settle();

    expect(calls).toHaveLength(1);
    expect(slot.textContent).toContain('found');
});

/**
 * What holds a picker can be fetched again while a page is on its way (the
 * GM page's Characters tab, issue #14). The page asked for is what a
 * refetch asks for again, and the old picker's answer is dropped.
 */
describe('a page on its way when the picker is replaced (#14)', () => {
    /** A fetch held until the returned function answers it with ``body``. */
    function holdingFetch() {
        let answer;
        global.fetch = jest.fn(() => new Promise((resolve) => {
            answer = (body, ok = true) => resolve({ ok, status: ok ? 200 : 500, text: () => Promise.resolve(body) });
        }));
        return (body, ok) => answer(body, ok);
    }

    test('shownPage names the page on its way, then the page shown', async () => {
        const picker = buildPicker();
        const answer = holdingFetch();
        const { shownPage } = loadPicker();

        picker.querySelectorAll('[data-picker-page]')[1].click();
        expect(shownPage(picker)).toBe('2');
        answer('<p>page two</p>');
        await settle();

        expect(shownPage(picker)).toBe('2');
        expect('pickerAskedPage' in picker.dataset).toBe(false);
    });

    test('a pending page of an earlier search is not the page of the one typed since', () => {
        const picker = buildPicker();
        holdingFetch();
        const { shownPage } = loadPicker();

        picker.querySelectorAll('[data-picker-page]')[1].click();
        picker.querySelector('[data-picker-search]').value = 'wren';

        expect(shownPage(picker)).toBe('1');
    });

    test('the answer to a picker that was replaced writes nothing', async () => {
        const picker = buildPicker();
        const answer = holdingFetch();
        loadPicker();

        picker.querySelectorAll('[data-picker-page]')[1].click();
        const replaced = picker.querySelector('[data-picker-body]');
        picker.outerHTML = picker.outerHTML;
        answer('<p>stale</p>');
        await settle();

        expect(document.body.textContent).not.toContain('stale');
        expect(replaced.textContent).not.toContain('stale');
    });

    test('a failure answering a picker that was replaced is not reported on it', async () => {
        const picker = buildPicker();
        const answer = holdingFetch();
        loadPicker();

        picker.querySelectorAll('[data-picker-page]')[1].click();
        const status = picker.querySelector('[data-picker-status]');
        picker.outerHTML = picker.outerHTML;
        answer('', false);
        await settle();

        expect(status.textContent).toBe('2 characters, newest first');
    });
});

describe('where the focus goes when a page lands', () => {
    test('a page with no pager to press puts the focus on the search box, not the body', async () => {
        const picker = buildPicker();
        answering('<ul><li>Only one</li></ul><p data-picker-status>1 character</p>');
        loadPicker();
        const older = picker.querySelectorAll('[data-picker-page]')[1];
        older.focus();

        older.click();
        await settle();

        expect(document.activeElement).toBe(picker.querySelector('[data-picker-search]'));
    });

    test('a reader who moved on keeps the focus where they put it', async () => {
        const picker = buildPicker();
        document.body.insertAdjacentHTML('beforeend', '<input id="user-input">');
        let answer;
        global.fetch = jest.fn(() => new Promise((resolve) => { answer = resolve; }));
        loadPicker();
        picker.querySelectorAll('[data-picker-page]')[1].click();
        const messageBox = document.getElementById('user-input');
        messageBox.focus();

        answer({ ok: true, status: 200, text: () => Promise.resolve('<nav><button type="button" data-picker-page="1">Newer</button></nav>') });
        await settle();

        expect(picker.querySelector('[data-picker-body]').textContent).toContain('Newer');
        expect(document.activeElement).toBe(messageBox);
    });
});

test('rows painted by a search are written in the viewer\'s zone, and the page is told (issue #62)', async () => {
    const picker = buildPicker();
    answering('<ul><li><time class="local-time" datetime="2026-10-15T02:50:00+00:00">2026-10-15 02:50</time></li></ul>');
    global.applyLocalTimes = jest.fn();
    const { SEARCH_DELAY_MS, PAINTED_EVENT } = loadPicker();
    const body = picker.querySelector('[data-picker-body]');
    const painted = jest.fn();
    document.addEventListener(PAINTED_EVENT, painted);
    const input = picker.querySelector('[data-picker-search]');

    input.value = 'wren';
    input.dispatchEvent(new Event('input'));
    jest.advanceTimersByTime(SEARCH_DELAY_MS);
    await settle();

    // Asked about the new body, after the answer is in it.
    expect(global.applyLocalTimes).toHaveBeenCalledTimes(1);
    expect(global.applyLocalTimes).toHaveBeenCalledWith(body);
    expect(body.querySelector('time')).not.toBeNull();
    expect(painted).toHaveBeenCalledTimes(1);
    expect(painted.mock.calls[0][0].target).toBe(body);
    document.removeEventListener(PAINTED_EVENT, painted);
    delete global.applyLocalTimes;
});

test('a failed search paints nothing, so local times are not asked for', async () => {
    const picker = buildPicker();
    answering(new Error('offline'));
    global.applyLocalTimes = jest.fn();
    const { SEARCH_DELAY_MS } = loadPicker();
    const input = picker.querySelector('[data-picker-search]');

    input.value = 'wren';
    input.dispatchEvent(new Event('input'));
    jest.advanceTimersByTime(SEARCH_DELAY_MS);
    await settle();

    expect(global.applyLocalTimes).not.toHaveBeenCalled();
    delete global.applyLocalTimes;
});
