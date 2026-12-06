/**
 * Unit tests for gm-reviews.js (issue #572): the reviews list reloads when a
 * review it rendered as open has moved on, and otherwise leaves the page be.
 */

const {
    POLL_INTERVAL_MS,
    renderedStatuses,
    statusesChanged,
    statusesQuery,
    initReviewsPage,
} = require('../gm-reviews');

function renderPage({ rows, openIds, statusesUrl = '/tarmar/gm/reviews/statuses/' }) {
    document.body.innerHTML = `
        <section id="gm-reviews" data-statuses-url="${statusesUrl}">
            <table><tbody>
                ${rows.map(([reviewId, reviewStatus]) => `<tr data-review-id="${reviewId}" data-review-status="${reviewStatus}"></tr>`).join('')}
            </tbody></table>
        </section>
        <script id="gm-reviews-open" type="application/json">${JSON.stringify(openIds)}</script>
    `;
}

function answer(reviews, ok = true) {
    return jest.fn().mockResolvedValue({ ok, json: async () => ({ reviews }) });
}

describe('renderedStatuses', () => {
    test('reads the status each open row was rendered with', () => {
        renderPage({ rows: [[3, 'pending'], [2, 'done'], [1, 'claimed']], openIds: [3, 1] });
        expect(renderedStatuses(document, [3, 1])).toEqual({ 3: 'pending', 1: 'claimed' });
    });

    test('skips an id with no row', () => {
        renderPage({ rows: [[3, 'pending']], openIds: [3, 9] });
        expect(renderedStatuses(document, [3, 9])).toEqual({ 3: 'pending' });
    });
});

describe('statusesChanged', () => {
    test('is false while every watched review stands where it did', () => {
        expect(statusesChanged({ 3: 'pending' }, { 3: 'pending' })).toBe(false);
    });

    test('is true when one has moved on', () => {
        expect(statusesChanged({ 3: 'pending', 1: 'claimed' }, { 3: 'pending', 1: 'done' })).toBe(true);
    });

    test('is true when one is missing from the answer', () => {
        expect(statusesChanged({ 3: 'pending' }, {})).toBe(true);
        expect(statusesChanged({ 3: 'pending' }, undefined)).toBe(true);
    });
});

test('statusesQuery names the watched reviews', () => {
    expect(statusesQuery('/s/', { 3: 'pending', 1: 'claimed' })).toBe('/s/?ids=1,3');
});

describe('initReviewsPage', () => {
    /** Just past `count` of the page's polls. */
    function polls(count) {
        return count * POLL_INTERVAL_MS + 100;
    }

    beforeEach(() => { jest.useFakeTimers(); });
    afterEach(() => {
        stopPagePolls();
        jest.useRealTimers();
    });

    test('does not poll when no review is open', async () => {
        renderPage({ rows: [[2, 'done']], openIds: [] });
        const fetchImpl = answer({});
        expect(initReviewsPage({ fetchImpl })).toBeNull();
        await jest.advanceTimersByTimeAsync(polls(2));
        expect(fetchImpl).not.toHaveBeenCalled();
    });

    test('does nothing off the reviews page', () => {
        document.body.innerHTML = '<p>elsewhere</p>';
        expect(initReviewsPage({ fetchImpl: answer({}) })).toBeNull();
    });

    test('polls the watched reviews on the interval and leaves an unchanged page alone', async () => {
        renderPage({ rows: [[3, 'pending'], [2, 'done']], openIds: [3] });
        const fetchImpl = answer({ 3: 'pending' });

        initReviewsPage({ fetchImpl });
        await jest.advanceTimersByTimeAsync(polls(1) - 200);
        expect(fetchImpl).not.toHaveBeenCalled();
        await jest.advanceTimersByTimeAsync(polls(2));

        expect(fetchImpl).toHaveBeenCalledTimes(3);
        expect(fetchImpl).toHaveBeenCalledWith('/tarmar/gm/reviews/statuses/?ids=3');
        expect(pageNavigation.reload).not.toHaveBeenCalled();
    });

    test('reloads once when a watched review changes, and polls no more', async () => {
        renderPage({ rows: [[3, 'pending']], openIds: [3] });
        const fetchImpl = answer({ 3: 'claimed' });
        const pollId = initReviewsPage({ fetchImpl });

        await jest.advanceTimersByTimeAsync(polls(3));

        expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
        expect(fetchImpl).toHaveBeenCalledTimes(1);
        expect(pollRunning(pollId)).toBe(false);
    });

    // #210: a reload aborts one already under way, so the second of two
    // answers outstanding at once must not ask again.
    test('an answer that lands after the page reloaded asks for nothing', async () => {
        renderPage({ rows: [[3, 'pending']], openIds: [3] });
        const answers = [];
        const fetchImpl = jest.fn(() => new Promise((resolve) => { answers.push(resolve); }));
        initReviewsPage({ fetchImpl });

        await jest.advanceTimersByTimeAsync(polls(2));
        expect(answers).toHaveLength(2);
        const claimed = { ok: true, json: async () => ({ reviews: { 3: 'claimed' } }) };
        answers[0](claimed);
        await jest.advanceTimersByTimeAsync(0);
        answers[1](claimed);
        await jest.advanceTimersByTimeAsync(0);

        expect(pageNavigation.reload).toHaveBeenCalledTimes(1);
    });

    test('a failed request or refused answer leaves the page as it is', async () => {
        renderPage({ rows: [[3, 'pending']], openIds: [3] });
        const failing = jest.fn().mockRejectedValue(new Error('offline'));
        const failingId = initReviewsPage({ fetchImpl: failing });
        await jest.advanceTimersByTimeAsync(polls(1));
        stopPagePoll(failingId);

        initReviewsPage({ fetchImpl: answer({}, false) });
        await jest.advanceTimersByTimeAsync(polls(1));

        expect(failing).toHaveBeenCalledTimes(1);
        expect(pageNavigation.reload).not.toHaveBeenCalled();
    });
});
