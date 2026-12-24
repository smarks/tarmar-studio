/**
 * Searchable pickers (issue #864): the search box asks the server.
 *
 * Every picker on a page is a `[data-picker]` element rendered from
 * templates/_picker.html: a search box, and a body holding one page of the
 * picker's rows, how many match, and a pager. Typing asks the picker's
 * endpoint (`data-picker-url`) for the body that matches what was typed, and
 * the pager asks it for another page; the answer replaces the body. The
 * server renders the body for the page's first load and for each search from
 * the same template, so nothing here builds a row.
 *
 * While the answer is on its way, rows already on screen that carry
 * `data-filter-text` are narrowed at once (roster-filter.js, when the page
 * loads it), so typing finds a row on this page without waiting; the server's
 * answer then brings in the rows from every other page.
 *
 * A failed search says so in the picker's status line, where it stays until
 * the next search succeeds; nothing here dismisses itself.
 *
 * What holds a picker can be fetched again while a page is on its way (the
 * GM page's Characters tab, while a turn runs), replacing the picker. The
 * page asked for is recorded on the picker before the request goes, so the
 * refetch asks the new picker for the page the reader turned to, and the
 * answer to the old picker is dropped unwritten (issue #14).
 */
// Under Node/Jest there is no shared script scope, so require api.js for the
// names base.html's copy publishes in the browser (SCRIPT_CALLER_HEADERS).
if (typeof module !== 'undefined' && module.exports) {
    require('./api.js');
}

(function (root) {
    /** How long typing must pause before the server is asked. */
    const SEARCH_DELAY_MS = 200;
    /**
     * Fired on a picker's body each time an answer is painted into it, for a
     * page that has to finish what the server's markup cannot (issue #62).
     */
    const PAINTED_EVENT = 'picker:painted';

    /** A picker's search box, its body, and its pager's buttons. */
    const SEARCH_BOX = '[data-picker-search]';
    const PICKER_BODY = '[data-picker-body]';
    const PAGER_BUTTON = '[data-picker-page]';
    /**
     * A picker that grows in place of paging (the adventure dashboard's Add
     * a character list): the list its rows are in, the button under it that
     * brings the next page in after them, and each row's own control, which
     * the arrow keys move between.
     */
    const ROWS = '[data-picker-rows]';
    const MORE_BUTTON = '[data-picker-more]';
    const ROW_PICK = '[data-picker-pick]';
    /** How near its end a list is scrolled before the next page is asked for. */
    const NEAR_THE_END_PX = 24;
    /**
     * Marks a status line that reports a failed search, so a page that folds
     * the picker away can tell an error is showing in it (issue #206). The
     * next answer replaces the line, and the mark goes with it.
     */
    const FAILED_ATTRIBUTE = 'data-picker-failed';

    /** What a picker's search box holds, as the endpoint is asked for it. */
    function typedQuery(input) {
        return input ? input.value.trim() : '';
    }

    /**
     * The search the rows on screen answer: the last one whose answer was
     * painted, else the one the server drew the page for, which the search
     * box was rendered holding.
     *
     * @param {HTMLElement} picker - The `[data-picker]` element.
     * @returns {string}
     */
    function shownQuery(picker) {
        if ('pickerShownQuery' in picker.dataset) return picker.dataset.pickerShownQuery;
        const input = picker.querySelector(SEARCH_BOX);
        return input ? (input.getAttribute('value') || '').trim() : '';
    }

    /**
     * Bring the next page of a growing picker in after the rows it shows.
     *
     * The answer is the same body any page is: its rows go on the end of
     * the list, and its count line and its button (if a page is still to
     * come) take the place of the ones showing.
     *
     * More is more of the list on screen, so a search always wins over it,
     * whichever started first. While a search is out, or typed and not yet
     * sent, nothing more is asked for: the rows on screen are the old
     * search's, and the next page of the new one does not belong under
     * them. And a page that comes back after the box has changed is
     * dropped, for the same reason the other way round.
     *
     * @param {HTMLElement} picker - The `[data-picker]` element.
     * @returns {Promise<void>}
     */
    async function loadMore(picker) {
        const button = picker.querySelector(MORE_BUTTON);
        if (!button || picker.dataset.pickerGrowing === 'yes') return;
        // A search is out: its answer is the list, and brings its own button.
        if ('pickerAskedPage' in picker.dataset) return;
        const input = picker.querySelector(SEARCH_BOX);
        const asked = typedQuery(input);
        // Typed and not yet sent: the list on screen is not this query's.
        if (asked !== shownQuery(picker)) return;
        const url = new URL(picker.dataset.pickerUrl, root.document.baseURI);
        url.searchParams.set('q', asked);
        url.searchParams.set('page', button.dataset.pickerMore);
        const ticket = String(Number(picker.dataset.pickerTicket || '0') + 1);
        picker.dataset.pickerTicket = ticket;
        picker.dataset.pickerGrowing = 'yes';
        let html;
        try {
            const response = await root.fetch(url.toString(), {
                headers: { ...root.SCRIPT_CALLER_HEADERS },
                credentials: 'same-origin',
            });
            if (!response.ok) {
                throw new Error(`the server answered ${response.status}`);
            }
            html = await response.text();
        } catch (error) {
            if (!picker.isConnected) return;
            delete picker.dataset.pickerGrowing;
            if (picker.dataset.pickerTicket !== ticket) return;
            showFailure(picker, error);
            return;
        }
        if (!picker.isConnected) return;
        delete picker.dataset.pickerGrowing;
        if (picker.dataset.pickerTicket !== ticket) return;
        // The box has changed since this page was asked for: it is a page
        // of a search nobody is looking at any more.
        if (typedQuery(input) !== asked) return;
        const body = picker.querySelector(PICKER_BODY);
        const rows = body.querySelector(ROWS);
        const answered = root.document.createElement('div');
        answered.innerHTML = html;
        const more = answered.querySelector(ROWS);
        if (!rows || !more) {
            // Nothing to add to, or nothing to add: the answer is the list.
            body.innerHTML = html;
            return;
        }
        const hadFocus = root.document.activeElement === button;
        const first = more.firstElementChild;
        rows.append(...Array.from(more.children));
        body.querySelectorAll(`[data-picker-status], ${MORE_BUTTON}`).forEach((old) => old.remove());
        body.append(...Array.from(answered.children).filter((child) => child !== more));
        if (typeof root.applyLocalTimes === 'function') root.applyLocalTimes(body);
        body.dispatchEvent(new root.CustomEvent(PAINTED_EVENT, { bubbles: true }));
        // Pressed from the keyboard, the button is gone or moved: the focus
        // goes to the first of the rows it brought.
        const pick = first ? first.querySelector(ROW_PICK) : null;
        if (hadFocus && pick) pick.focus();
    }

    /**
     * The arrow keys in a picker whose rows have a control of their own:
     * down from the search box into the list and on through it, to the
     * button that brings more; up, back again. Enter on a row's control is
     * the control's own press.
     *
     * @param {HTMLElement} picker - The `[data-picker]` element.
     * @param {KeyboardEvent} event
     */
    function moveThroughRows(picker, event) {
        if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
        const stops = [
            picker.querySelector(SEARCH_BOX),
            ...Array.from(picker.querySelectorAll(ROW_PICK)).filter((pick) => !pick.closest('[hidden]')),
            picker.querySelector(MORE_BUTTON),
        ].filter(Boolean);
        const here = stops.indexOf(event.target);
        if (here === -1) return;
        const there = here + (event.key === 'ArrowDown' ? 1 : -1);
        if (there < 0 || there >= stops.length) return;
        event.preventDefault();
        stops[there].focus();
    }

    /**
     * Ask a picker's endpoint for one page of results and show it.
     *
     * @param {HTMLElement} picker - The `[data-picker]` element.
     * @param {number|string} page - The page to fetch.
     * @param {string} [focusDirection] - After a pager press, which pager
     *   button ("previous" or "next") keeps the focus.
     * @returns {Promise<void>}
     */
    async function loadPage(picker, page, focusDirection) {
        const input = picker.querySelector(SEARCH_BOX);
        const url = new URL(picker.dataset.pickerUrl, root.document.baseURI);
        url.searchParams.set('q', input ? input.value.trim() : '');
        url.searchParams.set('page', String(page));
        // Only the latest request may paint: a slow answer to an earlier
        // query must not replace the answer to the one typed since.
        const ticket = String(Number(picker.dataset.pickerTicket || '0') + 1);
        picker.dataset.pickerTicket = ticket;
        // The page on its way, so a refetch of what holds the picker while it
        // is out asks for it again rather than for the page it replaces.
        picker.dataset.pickerAskedPage = String(page);
        picker.dataset.pickerAskedQuery = url.searchParams.get('q');
        let html;
        try {
            const response = await root.fetch(url.toString(), {
                headers: { ...root.SCRIPT_CALLER_HEADERS },
                credentials: 'same-origin',
            });
            if (!response.ok) {
                throw new Error(`the server answered ${response.status}`);
            }
            html = await response.text();
        } catch (error) {
            // A picker replaced meanwhile is not the reader's any more.
            if (!picker.isConnected || picker.dataset.pickerTicket !== ticket) return;
            delete picker.dataset.pickerAskedPage;
            delete picker.dataset.pickerAskedQuery;
            showFailure(picker, error);
            return;
        }
        if (!picker.isConnected || picker.dataset.pickerTicket !== ticket) return;
        delete picker.dataset.pickerAskedPage;
        delete picker.dataset.pickerAskedQuery;
        const body = picker.querySelector(PICKER_BODY);
        // The pager keeps the focus only from where the press left it: on
        // the pager, or lost with it (on the page's body, or on what holds
        // the picker, where a refetch puts a focus it could not place).
        const focused = root.document.activeElement;
        const focusFollows = Boolean(focusDirection) && (!focused
            || focused === root.document.body
            || body.contains(focused)
            || focused.contains(picker));
        body.innerHTML = html;
        // Rows arrive as <time> in UTC; local-time.js writes them in the
        // viewer's zone, as it did the rows the page loaded with (issue #62).
        if (typeof root.applyLocalTimes === 'function') root.applyLocalTimes(body);
        body.dispatchEvent(new root.CustomEvent(PAINTED_EVENT, { bubbles: true }));
        // The page shown and the search it is a page of, so a refetch of
        // what holds the picker can ask for it again instead of falling back
        // to the first (issue #16). Not data-picker-page: that names the
        // pager's buttons, and the click handler finds them by it.
        picker.dataset.pickerShownPage = String(page);
        picker.dataset.pickerShownQuery = url.searchParams.get('q');
        if (focusFollows) focusPager(picker, focusDirection);
    }

    /**
     * The page a picker shows, as the page to ask for again when what holds
     * it is refetched (issue #16) or a row on it is deleted (issue #15): the
     * page on its way, if the reader asked for one (issue #14), else the
     * page last loaded, while the search box still holds the search it was
     * asked for. A page of an earlier search is no page of the one typed
     * since, so then the first; and a picker never paged shows the first.
     *
     * @param {HTMLElement} picker - The `[data-picker]` element.
     * @returns {string}
     */
    function shownPage(picker) {
        const search = picker.querySelector(SEARCH_BOX);
        const typed = search ? search.value.trim() : '';
        const { dataset } = picker;
        if ('pickerAskedPage' in dataset && dataset.pickerAskedQuery === typed) {
            return dataset.pickerAskedPage;
        }
        const sameSearch = (dataset.pickerShownQuery || '') === typed;
        return sameSearch ? dataset.pickerShownPage || '1' : '1';
    }

    /** Write a failed search into the picker's status line, to stay. */
    function showFailure(picker, error) {
        const status = picker.querySelector('[data-picker-status]');
        if (!status) return;
        status.textContent = `The search did not reach the server (${error.message}); `
            + 'type again to retry.';
        status.setAttribute(FAILED_ATTRIBUTE, '');
    }

    /**
     * Put the focus back on the pager after it turned a page: the button in
     * the direction pressed, else the other one, else the search box, so a
     * page with no pager to press does not leave the focus on the page's body.
     */
    function focusPager(picker, direction) {
        const buttons = picker.querySelectorAll(PAGER_BUTTON);
        const first = buttons[0];
        const last = buttons[buttons.length - 1];
        const pager = direction === 'previous' ? [first, last] : [last, first];
        [...pager, picker.querySelector(SEARCH_BOX)].some((candidate) => {
            if (!candidate || candidate.disabled) return false;
            candidate.focus();
            return root.document.activeElement === candidate;
        });
    }

    /** Narrow the rows already on screen, while the server is asked. */
    function narrowOnScreen(picker, query) {
        if (!root.rosterFilter) return;
        const body = picker.querySelector(PICKER_BODY);
        root.rosterFilter.filterCharacters(body, query);
    }

    /**
     * Wire one picker: typing searches, Enter searches at once (and never
     * submits the form the picker sits in), the pager turns pages.
     *
     * @param {HTMLElement} picker - The `[data-picker]` element.
     */
    function initPicker(picker) {
        if (picker.dataset.pickerReady === 'yes') return;
        picker.dataset.pickerReady = 'yes';
        const input = picker.querySelector(SEARCH_BOX);
        let timer = null;
        if (input) {
            input.addEventListener('input', () => {
                narrowOnScreen(picker, input.value);
                clearTimeout(timer);
                timer = setTimeout(() => loadPage(picker, 1), SEARCH_DELAY_MS);
            });
            input.addEventListener('keydown', (event) => {
                if (event.key !== 'Enter') return;
                event.preventDefault();
                clearTimeout(timer);
                loadPage(picker, 1);
            });
        }
        picker.addEventListener('keydown', (event) => moveThroughRows(picker, event));
        picker.addEventListener('click', (event) => {
            if (event.target.closest(MORE_BUTTON)) {
                event.preventDefault();
                loadMore(picker);
            }
        });
        // A list scrolled to its end brings the next page, as the button
        // under it does. Scrolling does not bubble, so it is heard on the
        // way down.
        picker.addEventListener('scroll', (event) => {
            const list = event.target;
            if (!(list instanceof root.Element) || !list.matches(ROWS)) return;
            if (list.scrollTop + list.clientHeight >= list.scrollHeight - NEAR_THE_END_PX) {
                loadMore(picker);
            }
        }, true);
        picker.addEventListener('click', (event) => {
            const button = event.target.closest(PAGER_BUTTON);
            if (!button || button.disabled || !button.dataset.pickerPage) return;
            event.preventDefault();
            const buttons = Array.from(picker.querySelectorAll(PAGER_BUTTON));
            const direction = buttons.indexOf(button) === 0 ? 'previous' : 'next';
            loadPage(picker, button.dataset.pickerPage, direction);
        });
    }

    /**
     * Wire every picker inside `scope` not wired yet. A page that swaps in
     * markup holding a picker (the GM panel's Characters tab) calls it again.
     *
     * @param {ParentNode} [scope]
     */
    function initPickers(scope) {
        (scope || root.document).querySelectorAll('[data-picker]').forEach(initPicker);
    }

    if (typeof document !== 'undefined') {
        initPickers(document);
    }

    const api = {
        initPickers, initPicker, loadPage, loadMore, shownPage, SEARCH_DELAY_MS,
        PAINTED_EVENT, FAILED_ATTRIBUTE,
    };
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    }
    root.picker = api;
}(typeof window !== 'undefined' ? window : globalThis));
