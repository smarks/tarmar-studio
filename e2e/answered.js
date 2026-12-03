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
 * instead of passing on a page that happened to look right. A post the spec
 * aborts with ``route.abort`` has no answer to wait for: such an action is
 * left bare.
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
    roll: /\/characters\/\d+\/roll\/\w+\/$/,
    rollFatigue: '/roll-fatigue/',
    rollLiteracy: '/roll-literacy/',
    ruleLiteracy: '/rule-literacy/',
    setVisibility: '/set-visibility/',
    dismissImportNotice: '/dismiss-import-notice/',
    // The character list.
    restore: '/restore/',
    characterDelete: /\/characters\/\d+\/delete\/$/,
    // The Game Master's page.
    attach: '/gm/characters/attach/',
    detach: '/gm/characters/detach/',
    fight: '/gm/fight/',
    mode: '/gm/mode/',
    sessionDelete: '/gm/delete/',
    sessionSave: '/gm/save/',
    review: '/gm/reviews/',
    luck: '/luck/',
    ruling: '/rulings/',
    entity: '/entities/',
    thread: '/threads/',
    recap: '/recap/',
};

/**
 * Do something on a page that posts to the server, and come back once the
 * server has answered that post.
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
    const page = typeof target.page === 'function' ? target.page() : target;
    const matches = typeof post === 'string'
        ? (pathname) => pathname.endsWith(post)
        : (pathname) => post.test(pathname);
    const answered = page.waitForResponse((response) => (
        response.request().method() === 'POST'
        && matches(new URL(response.url()).pathname)
        && requestMatches(response.request())
    ));
    // An action that throws leaves the wait unawaited; its rejection, when
    // the page closes, must not surface as a second, unhandled error.
    answered.catch(() => {});
    await action();
    const response = await answered;
    const answer = `the answer to ${response.request().method()} ${new URL(response.url()).pathname}`;
    if (expectStatus === undefined) {
        expect(response.ok(), `${answer} is ${response.status()}`).toBe(true);
    } else {
        expect(response.status(), answer).toBe(expectStatus);
    }
    return response;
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
function savesField(field) {
    return (request) => request.postDataJSON().field === field;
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

module.exports = { POSTS, untilAnswered, savesField, advanceTurn, confirmTurn };
