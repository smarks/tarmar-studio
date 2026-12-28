/**
 * Waiting for the server's answer to a post before checking the page (F1).
 *
 * An expectation after a click or a blur is about what the page paints from
 * the server's answer. Left to cover the round trip as well, its five seconds
 * were also a deadline on the server, which a loaded machine misses: the gate
 * failed with Advance still disabled and a name field still "saving", the
 * request in flight and nothing wrong with the page. ``untilAnswered`` waits
 * for the answer first, so each expectation after it times the page alone,
 * and a repaint that never comes still fails in five seconds.
 *
 * An action that posts nothing to the path named fails at the test's timeout,
 * instead of passing on a page that happened to look right.
 *
 * A request the spec aborts with ``route.abort`` has no answer, and the same
 * five seconds would cover the browser failing it: the gate once found the
 * failure's notice a moment after giving up on it (issue #376).
 * ``untilAborted`` waits for the browser to report the request as failed.
 *
 * The answer is checked too: an error status fails here, naming the post,
 * rather than five seconds later as a page check that timed out, which is
 * the misleading symptom this module exists to remove. A spec whose point is
 * the refusal names the status it expects.
 *
 * The wait is registered before the action runs, but it takes the first
 * matching answer that arrives after that, so an earlier request to the same
 * path still in flight would satisfy it. A spec that leaves one in flight
 * names the request it means with ``requestMatches``.
 */

const { expect } = require('@playwright/test');

// The posts a page action makes, by the end of the path it posts to. A string
// is matched as the end of the path; a pattern where the end alone would also
// match another post on the same pages.
const POSTS = {
    // Battles.
    advance: '/advance/',
    act: '/act/',
    battleRename: /\/battles\/\d+\/rename\/$/,
    restart: '/restart/',
    seatTake: '/take/',
    seatReturn: '/return/',
    seatTakeUp: '/take-up/',
    hthAgreement: '/hth-agreement/',
    setupUpdate: /\/setup\/\d+\/update\/$/,
    // A character's sheet.
    fieldSave: '/update-field/',
    setPools: '/set-pools/',
    attack: '/attack/',
    equipmentAdd: '/equipment/add/',
    equipmentRemove: '/equipment/remove/',
    equipmentUpdate: '/equipment/update/',
    renameSkill: '/rename-skill/',
    allocateSkill: '/allocate-skill/',
    addYears: '/add-years/',
    skillCheck: '/skill-check/',
    castSpell: '/cast-spell/',
    chooseSchool: '/choose-school/',
    learnSpell: '/learn-spell/',
    weaponSkill: '/weapon-skill/',
    survivalSave: '/survival-save/',
    roll: /\/characters\/\d+\/roll\/\w+\/$/,
    rollFatigue: '/roll-fatigue/',
    rollLiteracy: '/roll-literacy/',
    ruleLiteracy: '/rule-literacy/',
    setVisibility: '/set-visibility/',
    markDead: '/mark-dead/',
    dismissImportNotice: '/dismiss-import-notice/',
    // The character list.
    restore: '/restore/',
    characterDelete: /\/characters\/\d+\/delete\/$/,
    // The Game Master's page.
    attach: '/gm/characters/attach/',
    detach: '/gm/characters/detach/',
    fight: '/gm/fight/',
    mode: '/gm/mode/',
    turn: '/gm/stream/',
    sessionDelete: '/gm/delete/',
    sessionSave: '/gm/save/',
    review: '/gm/reviews/',
    luck: '/luck/',
    ruling: '/rulings/',
    entity: '/entities/',
    thread: '/threads/',
    recap: '/recap/',
};

/** The page a target is, or is on. */
function pageOf(target) {
    return typeof target.page === 'function' ? target.page() : target;
}

/**
 * Whether a request is one by ``method`` to ``address``.
 * @param {string|RegExp} address - one of POSTS, or the end of a path
 * @param {import('@playwright/test').Request} request
 * @param {string} method - e.g. 'POST'
 * @returns {boolean}
 */
function isRequestTo(address, request, method) {
    if (request.method() !== method) return false;
    const { pathname } = new URL(request.url());
    return typeof address === 'string' ? pathname.endsWith(address) : address.test(pathname);
}

/**
 * Whether a request is a POST to ``post``.
 * @param {string|RegExp} post - one of POSTS
 * @param {import('@playwright/test').Request} request
 * @returns {boolean}
 */
function isPostTo(post, request) {
    return isRequestTo(post, request, 'POST');
}

/** The pages where a press right after one of a button, a link or a fold, at the
 *  same place, is its second half and does nothing, whatever it lands on but
 *  a control marked data-expedition-press-again (issue #561). */
const TAKES_DOUBLE_PRESSES = '/gm/expeditions/';

/**
 * Wait until the next press on the adventure dashboard is one of its own
 * wherever it falls, and no longer the second half of the last, even on a
 * control that cannot be undone (data-expedition-no-undo), which counts from
 * when the page last drew an answer too.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<void>}
 */
async function untilTheNextPressCounts(page) {
    await page.waitForFunction(() => !window.expedition?.pressedLately(undefined, true));
}

/**
 * Have every spec press at a person's pace on the adventure dashboard: a click
 * or a key given through a page or a locator waits until it counts. A press
 * made with page.mouse, page.touchscreen or page.keyboard is as quick as the
 * spec makes it.
 * @param {import('@playwright/test').Page} page - any page: what is changed is
 *   Playwright's own classes, once for each worker
 */
function pressAtAPersonsPace(page) {
    const locators = Object.getPrototypeOf(page.locator('html'));
    if (locators.pressesAtAPersonsPace) return;
    locators.pressesAtAPersonsPace = true;
    for (const presses of [Object.getPrototypeOf(page), locators]) {
        for (const name of ['click', 'check', 'press']) {
            const press = presses[name];
            presses[name] = async function atAPersonsPace(...given) {
                const on = pageOf(this);
                if (on.url().includes(TAKES_DOUBLE_PRESSES)) await untilTheNextPressCounts(on);
                return press.apply(this, given);
            };
        }
    }
}

/**
 * Do something on a page that posts to the server, and come back once the
 * server has answered that post, and, on the adventure dashboard, once the
 * next press is one of its own wherever it falls: a spec presses the next
 * control sooner than anyone could choose it.
 * @param {import('@playwright/test').Page|import('@playwright/test').Locator} target
 *   the page that posts, or a locator on it
 * @param {string|RegExp} post - one of POSTS
 * @param {() => Promise<unknown>} action - what posts, e.g. a click
 * @param {{expectStatus?: number,
 *   requestMatches?: (request: import('@playwright/test').Request) => boolean}} [options]
 *   expectStatus is the status a refusal under test answers with; without
 *   it any status but a 2xx fails. requestMatches narrows the wait to one
 *   request when another to the same path may answer first.
 * @returns {Promise<import('@playwright/test').Response>} the server's answer
 */
async function untilAnswered(target, post, action, { expectStatus, requestMatches = () => true } = {}) {
    const answered = pageOf(target).waitForResponse((response) => (
        isPostTo(post, response.request()) && requestMatches(response.request())
    ));
    // An action that throws leaves the wait unawaited; its rejection, when
    // the page closes, must not surface as a second, unhandled error.
    answered.catch(() => {});
    await action();
    const response = await answered;
    const answer = `the answer to ${response.request().method()} ${new URL(response.url()).pathname}`;
    if (expectStatus === undefined) {
        // A refusal is named in the server's own words (issue #319): a 429
        // and a 400 call for different fixes.
        const said = response.ok() ? '' : await whatTheAnswerSaid(response);
        expect(response.ok(), `${answer} is ${response.status()}${said}`).toBe(true);
    } else {
        expect(response.status(), answer).toBe(expectStatus);
    }
    if (new URL(response.url()).pathname.includes(TAKES_DOUBLE_PRESSES)) {
        await untilTheNextPressCounts(pageOf(target));
    }
    return response;
}

/**
 * Do something on a page that requests ``address`` while the spec aborts it,
 * and come back once the browser has failed the request (issue #376).
 * @param {import('@playwright/test').Page|import('@playwright/test').Locator} target
 *   the page that requests, or a locator on it
 * @param {string|RegExp} address - one of POSTS, or the end of a path
 * @param {() => Promise<unknown>} action - what requests, e.g. a click
 * @param {{method?: string}} [options] - the request's method: a POST unless
 *   told otherwise, as a read the page makes is a GET
 * @returns {Promise<void>}
 */
async function untilAborted(target, address, action, { method = 'POST' } = {}) {
    const aborted = pageOf(target).waitForEvent(
        'requestfailed', (request) => isRequestTo(address, request, method),
    );
    // As in untilAnswered: an action that throws leaves this unawaited.
    aborted.catch(() => {});
    await action();
    await aborted;
}

/**
 * What an answer that is not a 2xx says, as the end of the failure's
 * sentence: where a redirect points (its body is not kept, and Playwright
 * refuses to read one), or the ``error`` of a JSON body, as the page writes
 * it beside the control, or the body's opening text when it is not JSON.
 * @param {import('@playwright/test').Response} response
 * @returns {Promise<string>} e.g. `` to /tarmar/accounts/login/`` or
 *     ``: Rate limit exceeded. Please try again later.``
 */
async function whatTheAnswerSaid(response) {
    const status = response.status();
    if (status >= 300 && status < 400) {
        return ` to ${response.headers().location ?? 'no location'}`;
    }
    const body = await response.text();
    let parsed;
    try {
        parsed = JSON.parse(body);
    } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
        return `: ${body.slice(0, 200)}`;
    }
    return `: ${parsed && typeof parsed.error === 'string' ? parsed.error : body.slice(0, 200)}`;
}

/**
 * Do something that posts to ``post`` and, once the server keeps it, loads
 * a page (reloads the sheet, opens the new session); come back once that page
 * has loaded (issue #319).
 *
 * A refused post loads nothing: the page writes the refusal beside the
 * control and stays. A wait on the load alone then spent the test's whole
 * timeout and said only that no load came, so a 429 read as a slow machine.
 * This waits on the answer first, as untilAnswered does, and a refusal fails
 * at once in the server's words.
 *
 * It is for a post the page sends with fetch and the server answers in JSON,
 * then loads a page from its script. A plain form post is the navigation
 * itself: its answer is the next page or a redirect, so its load comes
 * whatever the server said, and a spec checks that page instead.
 * @param {import('@playwright/test').Page} page
 * @param {string|RegExp} post - one of POSTS
 * @param {() => Promise<unknown>} action - what posts, e.g. a click
 * @returns {Promise<void>}
 */
async function untilLoadedAfter(page, post, action) {
    const loaded = page.waitForEvent('load');
    // A refusal fails before the load is awaited; its wait must not surface
    // as a second, unhandled error when the page closes.
    loaded.catch(() => {});
    await untilAnswered(page, post, action);
    await loaded;
}

/**
 * A ``requestMatches`` for a wait on POSTS.fieldSave that names the field
 * saved, for a page that saves another field to the same path by itself.
 * The profile does: as it loads, the preferred contact is chosen for an
 * account with one way to reach it, and saved, so a wait armed after the
 * load can be answered by that save instead of the one the action made.
 * @param {string} field - the field's name, as autosave.js posts it
 * @returns {(request: import('@playwright/test').Request) => boolean}
 */
function requestSavingField(field) {
    return (request) => request.postDataJSON().field === field;
}

/**
 * A value other than ``value`` for an autosaving cell to hold for a moment:
 * the next whole number inside the cell's own min and max for a number cell,
 * and blank for any other.
 * @param {import('@playwright/test').Locator} input
 * @param {string} value
 * @returns {Promise<string>}
 * @throws {Error} when the only stand-in on offer is ``value`` itself (a
 *   blank typed into a cell that is already blank), which would save nothing
 */
async function standInFor(input, value) {
    if (await input.getAttribute('type') !== 'number') {
        if (value === '') {
            throw new Error('saveCell has no stand-in for a blank that is already blank');
        }
        return '';
    }
    const lowest = await input.getAttribute('min');
    const below = Number(value) - 1;
    return String(lowest === null || below >= Number(lowest) ? below : Number(value) + 1);
}

/**
 * Type a value into one autosaving cell of a character sheet and wait for the
 * server to save it.
 *
 * autosave.js posts on blur only when the cell's value differs from the one
 * it last saved, so typing what the cell already holds posts nothing and a
 * wait for that save never ends. A cell a roll filled can hold any value,
 * the one a spec types included: a DEX rolled as the 16 a spec types hung
 * the wait. So a cell already holding the value is first saved as a stand-in
 * (``standInFor``), and the value named is always saved last, by the sheet's
 * own save, with the repaint the spec checks following that save.
 *
 * The stand-in is a real save, so this is only for a cell the viewer may save
 * twice, such as one on a Game Master's sheet. It is unsafe for the name,
 * which the page refuses blank before posting, and on a player's sheet, where
 * a typed score locks once saved (#748) and a rolled one cannot be retyped
 * (#948).
 * @param {import('@playwright/test').Page} page
 * @param {string} field - the cell's data-field
 * @param {string|number} value
 * @returns {Promise<import('@playwright/test').Response>} the answer to the
 *   save of ``value``
 */
async function saveCell(page, field, value) {
    const cell = page.locator(`[data-field="${field}"]`);
    const input = cell.locator('input');
    const typed = String(value);
    if (await input.inputValue() === typed) {
        await input.fill(await standInFor(input, typed));
        await untilAnswered(input, POSTS.fieldSave, () => input.blur());
        // The answer's headers arrive before the page reads its body and
        // records the stand-in as saved; a blur before that compares the
        // value against the old one, finds no change, and posts nothing.
        await expect(cell).toHaveClass(/saved/);
    }
    await input.fill(typed);
    const answer = await untilAnswered(input, POSTS.fieldSave, () => input.blur());
    await expect(cell).toHaveClass(/saved/);
    return answer;
}

/**
 * Press a battle's Advance and wait for the server's answer to it.
 * @param {import('@playwright/test').Page} page
 * @param {{expectStatus?: number}} [options] - as for untilAnswered
 * @returns {Promise<import('@playwright/test').Response>}
 */
async function advanceTurn(page, options) {
    return untilAnswered(page, POSTS.advance, () => page.click('#advance-turn'), options);
}

/**
 * Confirm the chosen move and wait for the server's answer to it.
 * @param {import('@playwright/test').Locator} confirm - the panel's confirm
 *   button
 * @param {{expectStatus?: number}} [options] - as for untilAnswered
 * @returns {Promise<import('@playwright/test').Response>}
 */
async function confirmTurn(confirm, options) {
    return untilAnswered(confirm, POSTS.act, () => confirm.click(), options);
}

module.exports = {
    POSTS, isRequestTo, untilAnswered, untilTheNextPressCounts, pressAtAPersonsPace, untilAborted, untilLoadedAfter, requestSavingField, saveCell, advanceTurn, confirmTurn,
};
