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

describe('a picker that grows in place of paging (the dashboard\'s Add a character list)', () => {
    const row = (id, name) => `<li><strong>${name}</strong><button type="button" data-picker-pick id="add-${id}">Add</button></li>`;
    /** One page of the list as the server renders it. */
    const page = (rows, status, next) => `
        <ul data-picker-rows>${rows.join('')}</ul>
        <p data-picker-status role="status">${status}</p>
        ${next ? `<button type="button" data-picker-more="${next}">Show more</button>` : ''}`;

    function buildGrowing() {
        document.body.innerHTML = `
            <div class="picker" id="a-picker" data-picker data-picker-url="/tarmar/gm/expeditions/3/party/addable/">
                <input type="search" data-picker-search>
                <div class="picker-body" data-picker-body>${page([row(1, 'Aldwin'), row(2, 'Brea')], '5 to add', 2)}</div>
            </div>`;
        return document.getElementById('a-picker');
    }
    const names = (picker) => Array.from(picker.querySelectorAll('[data-picker-rows] strong')).map((name) => name.textContent);
    const arrow = (target, key) => {
        const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
        target.dispatchEvent(event);
        return event;
    };

    test('the button brings the next page in after the rows showing, with its count line and its button', async () => {
        const picker = buildGrowing();
        const calls = answering(
            page([row(3, 'Cade'), row(4, 'Dara')], '5 to add', 3),
            page([row(5, 'Ewan')], '5 to add', null),
        );
        loadPicker();

        picker.querySelector('[data-picker-more]').click();
        await settle();

        expect(calls[0].searchParams.get('page')).toBe('2');
        expect(calls[0].searchParams.get('q')).toBe('');
        expect(names(picker)).toEqual(['Aldwin', 'Brea', 'Cade', 'Dara']);
        expect(picker.querySelectorAll('[data-picker-rows]')).toHaveLength(1);
        expect(picker.querySelectorAll('[data-picker-status]')).toHaveLength(1);
        expect(picker.querySelectorAll('[data-picker-more]')).toHaveLength(1);
        expect(picker.querySelector('[data-picker-more]').dataset.pickerMore).toBe('3');

        // The last page: its rows, and no button left to press.
        picker.querySelector('[data-picker-more]').click();
        await settle();
        expect(calls[1].searchParams.get('page')).toBe('3');
        expect(names(picker)).toEqual(['Aldwin', 'Brea', 'Cade', 'Dara', 'Ewan']);
        expect(picker.querySelector('[data-picker-more]')).toBeNull();
        expect(picker.querySelector('[data-picker-status]').textContent).toBe('5 to add');
    });

    test('the list scrolled to its end brings the next page, and scrolled short of it does not', async () => {
        const picker = buildGrowing();
        answering(page([row(3, 'Cade')], '5 to add', null));
        loadPicker();
        const list = picker.querySelector('[data-picker-rows]');
        const scrolledTo = (top) => {
            Object.defineProperty(list, 'scrollHeight', { configurable: true, value: 400 });
            Object.defineProperty(list, 'clientHeight', { configurable: true, value: 200 });
            list.scrollTop = top;
            list.dispatchEvent(new Event('scroll'));
        };

        scrolledTo(100);
        await settle();
        expect(global.fetch).not.toHaveBeenCalled();

        scrolledTo(190);
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(1);
        expect(names(picker)).toEqual(['Aldwin', 'Brea', 'Cade']);
    });

    test('a page already on its way is not asked for twice', async () => {
        const picker = buildGrowing();
        answering(page([row(3, 'Cade')], '5 to add', 3));
        loadPicker();

        picker.querySelector('[data-picker-more]').click();
        picker.querySelector('[data-picker-more]').click();
        await settle();

        expect(global.fetch).toHaveBeenCalledTimes(1);
        expect(names(picker)).toEqual(['Aldwin', 'Brea', 'Cade']);
    });

    test('a search typed while more is on its way wins: the late page is dropped', async () => {
        const picker = buildGrowing();
        let answerMore;
        const searched = page([row(9, 'Wren')], '1 matching', null);
        global.fetch = jest.fn((url) => {
            const asked = new URL(url);
            if (asked.searchParams.get('page') === '2') {
                return new Promise((resolve) => { answerMore = resolve; });
            }
            return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(searched) });
        });
        const { SEARCH_DELAY_MS } = loadPicker();

        picker.querySelector('[data-picker-more]').click();
        const input = picker.querySelector('[data-picker-search]');
        input.value = 'wren';
        input.dispatchEvent(new Event('input'));
        jest.advanceTimersByTime(SEARCH_DELAY_MS);
        await settle();
        expect(names(picker)).toEqual(['Wren']);

        answerMore({ ok: true, status: 200, text: () => Promise.resolve(page([row(3, 'Cade')], '5 to add', 3)) });
        await settle();
        expect(names(picker)).toEqual(['Wren']);
        expect(picker.querySelector('[data-picker-status]').textContent).toBe('1 matching');
    });

    test('a search out when more is asked for wins: more is not asked for, and the search lands', async () => {
        const picker = buildGrowing();
        let answerSearch;
        global.fetch = jest.fn(() => new Promise((resolve) => { answerSearch = resolve; }));
        const { SEARCH_DELAY_MS } = loadPicker();
        const input = picker.querySelector('[data-picker-search]');
        input.value = 'wren';
        input.dispatchEvent(new Event('input'));
        jest.advanceTimersByTime(SEARCH_DELAY_MS);
        expect(global.fetch).toHaveBeenCalledTimes(1);

        // The search is out. The button is pressed, and the list is scrolled
        // to its end: neither asks for a page.
        picker.querySelector('[data-picker-more]').click();
        const list = picker.querySelector('[data-picker-rows]');
        Object.defineProperty(list, 'scrollHeight', { configurable: true, value: 400 });
        Object.defineProperty(list, 'clientHeight', { configurable: true, value: 200 });
        list.scrollTop = 200;
        list.dispatchEvent(new Event('scroll'));
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(1);

        answerSearch({ ok: true, status: 200, text: () => Promise.resolve(page([row(9, 'Wren')], '1 matching', null)) });
        await settle();
        expect(names(picker)).toEqual(['Wren']);
        expect(picker.querySelector('[data-picker-status]').textContent).toBe('1 matching');
    });

    test('the same search sent again by Enter is a search out all the same: more waits for it', async () => {
        const picker = buildGrowing();
        let answerSearch;
        global.fetch = jest.fn(() => new Promise((resolve) => { answerSearch = resolve; }));
        loadPicker();
        const input = picker.querySelector('[data-picker-search]');
        // Enter with the box unchanged: the list is asked for afresh.
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
        expect(global.fetch).toHaveBeenCalledTimes(1);

        picker.querySelector('[data-picker-more]').click();
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(1);

        // Its answer is not dropped for a page nobody was given.
        answerSearch({ ok: true, status: 200, text: () => Promise.resolve(page([row(7, 'Gwen')], '1 to add', null)) });
        await settle();
        expect(names(picker)).toEqual(['Gwen']);
    });

    test('more out when a letter is typed loses: its page is dropped before the search is even sent', async () => {
        const picker = buildGrowing();
        let answerMore;
        const calls = [];
        global.fetch = jest.fn((url) => {
            calls.push(new URL(url));
            if (calls.length === 1) return new Promise((resolve) => { answerMore = resolve; });
            return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(page([row(9, 'Wren')], '1 matching', null)) });
        });
        const { SEARCH_DELAY_MS } = loadPicker();

        picker.querySelector('[data-picker-more]').click();
        expect(calls[0].searchParams.get('q')).toBe('');
        // A letter, typed while the page is out; the search waits out its pause.
        const input = picker.querySelector('[data-picker-search]');
        input.value = 'w';
        input.dispatchEvent(new Event('input'));
        answerMore({ ok: true, status: 200, text: () => Promise.resolve(page([row(3, 'Cade')], '5 to add', 3)) });
        await settle();
        // The page of the old search is not put under what was typed.
        expect(names(picker)).toEqual(['Aldwin', 'Brea']);
        expect(global.fetch).toHaveBeenCalledTimes(1);

        jest.advanceTimersByTime(SEARCH_DELAY_MS);
        await settle();
        expect(calls[1].searchParams.get('q')).toBe('w');
        expect(calls[1].searchParams.get('page')).toBe('1');
        expect(names(picker)).toEqual(['Wren']);
    });

    test('typed and not yet sent, more is not asked for: the rows on screen are the old search\'s', async () => {
        const picker = buildGrowing();
        answering(page([row(9, 'Wren')], '1 matching', 2), page([row(10, 'Wrenna')], '2 matching', null));
        const { SEARCH_DELAY_MS } = loadPicker();
        const input = picker.querySelector('[data-picker-search]');
        input.value = 'wren';
        input.dispatchEvent(new Event('input'));

        picker.querySelector('[data-picker-more]').click();
        await settle();
        expect(global.fetch).not.toHaveBeenCalled();

        // Sent and answered, the list is the search's, and more is more of it.
        jest.advanceTimersByTime(SEARCH_DELAY_MS);
        await settle();
        expect(names(picker)).toEqual(['Wren']);
        picker.querySelector('[data-picker-more]').click();
        await settle();
        expect(global.fetch).toHaveBeenCalledTimes(2);
        expect(names(picker)).toEqual(['Wren', 'Wrenna']);
    });

    test('spaces typed around a search are not a different search: more is asked for', async () => {
        const picker = buildGrowing();
        const input = picker.querySelector('[data-picker-search]');
        // The rows answer "bre"; the box holds it with a space either side,
        // which is the search the endpoint would be asked for all the same.
        input.setAttribute('value', 'bre');
        input.value = '  bre ';
        const calls = answering(page([row(3, 'Brennan')], '3 matching', null));
        loadPicker();

        picker.querySelector('[data-picker-more]').click();
        await settle();

        expect(global.fetch).toHaveBeenCalledTimes(1);
        expect(calls[0].searchParams.get('q')).toBe('bre');
        expect(calls[0].searchParams.get('page')).toBe('2');
        expect(names(picker)).toEqual(['Aldwin', 'Brea', 'Brennan']);
    });

    test('a page drawn for a search already typed offers more of that search', async () => {
        const picker = buildGrowing();
        const input = picker.querySelector('[data-picker-search]');
        // As the server renders a page for ?q=bre: the box holds it.
        input.setAttribute('value', 'bre');
        input.value = 'bre';
        const calls = answering(page([row(3, 'Brennan')], '3 matching', null));
        loadPicker();

        picker.querySelector('[data-picker-more]').click();
        await settle();

        expect(calls[0].searchParams.get('q')).toBe('bre');
        expect(calls[0].searchParams.get('page')).toBe('2');
        expect(names(picker)).toEqual(['Aldwin', 'Brea', 'Brennan']);
    });

    test('more that does not reach the server says so, and can be asked for again', async () => {
        const picker = buildGrowing();
        answering(new Error('offline'), page([row(3, 'Cade')], '5 to add', null));
        const { FAILED_ATTRIBUTE } = loadPicker();

        picker.querySelector('[data-picker-more]').click();
        await settle();
        expect(picker.querySelector('[data-picker-status]').hasAttribute(FAILED_ATTRIBUTE)).toBe(true);
        expect(names(picker)).toEqual(['Aldwin', 'Brea']);

        picker.querySelector('[data-picker-more]').click();
        await settle();
        expect(names(picker)).toEqual(['Aldwin', 'Brea', 'Cade']);
        expect(picker.querySelector('[data-picker-status]').hasAttribute(FAILED_ATTRIBUTE)).toBe(false);
    });

    test('pressed from the keyboard, the focus goes to the first row it brought', async () => {
        const picker = buildGrowing();
        answering(page([row(3, 'Cade'), row(4, 'Dara')], '5 to add', null));
        loadPicker();
        const more = picker.querySelector('[data-picker-more]');
        more.focus();

        more.click();
        await settle();

        expect(document.activeElement).toBe(document.getElementById('add-3'));
    });

    test('the arrow keys move from the search box down the rows to the button for more, and back', () => {
        const picker = buildGrowing();
        loadPicker();
        const input = picker.querySelector('[data-picker-search]');
        const stops = [input, document.getElementById('add-1'), document.getElementById('add-2'), picker.querySelector('[data-picker-more]')];
        input.focus();

        for (let index = 1; index < stops.length; index += 1) {
            const pressed = arrow(document.activeElement, 'ArrowDown');
            expect(pressed.defaultPrevented).toBe(true);
            expect(document.activeElement).toBe(stops[index]);
        }
        // At the end there is nowhere further, and the key is the page's own.
        expect(arrow(document.activeElement, 'ArrowDown').defaultPrevented).toBe(false);
        expect(document.activeElement).toBe(stops[3]);
        for (let index = stops.length - 2; index >= 0; index -= 1) {
            arrow(document.activeElement, 'ArrowUp');
            expect(document.activeElement).toBe(stops[index]);
        }
        expect(arrow(input, 'ArrowUp').defaultPrevented).toBe(false);
        // Any other key is left alone.
        expect(arrow(input, 'Tab').defaultPrevented).toBe(false);
        expect(document.activeElement).toBe(input);
    });

    test('a link in a row, such as one to the battle its character is in, is passed over by the arrow keys', () => {
        const picker = buildGrowing();
        loadPicker();
        const second = document.getElementById('add-2');
        second.closest('li').insertAdjacentHTML('afterbegin', '<a href="/battle/">In a battle</a>');
        const first = document.getElementById('add-1');
        first.focus();

        arrow(first, 'ArrowDown');

        expect(document.activeElement).toBe(second);
    });

    test('a row narrowed off the screen is passed over by the arrow keys', () => {
        const picker = buildGrowing();
        loadPicker();
        document.getElementById('add-1').closest('li').hidden = true;
        const input = picker.querySelector('[data-picker-search]');
        input.focus();

        arrow(input, 'ArrowDown');

        expect(document.activeElement).toBe(document.getElementById('add-2'));
    });

    test('an arrow key pressed anywhere else in the picker is left alone', () => {
        const picker = buildGrowing();
        loadPicker();
        const first = document.getElementById('add-1');
        first.focus();
        const elsewhere = picker.querySelector('[data-picker-status]');

        expect(arrow(elsewhere, 'ArrowDown').defaultPrevented).toBe(false);
        expect(arrow(elsewhere, 'ArrowUp').defaultPrevented).toBe(false);
        expect(document.activeElement).toBe(first);
    });

    test('a picker whose rows have no control of their own keeps its arrow keys', () => {
        const picker = buildPicker();
        loadPicker();
        const input = picker.querySelector('[data-picker-search]');
        input.focus();

        expect(arrow(input, 'ArrowDown').defaultPrevented).toBe(false);
        expect(document.activeElement).toBe(input);
    });
});
