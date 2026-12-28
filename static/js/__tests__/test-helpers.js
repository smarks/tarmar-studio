/**
 * Helpers shared by the Jest suites (#338 item 26).
 *
 * Several suites carried their own copies of these. They live here so a
 * change to how a fake response looks is made once. Jest only runs files
 * matching *.test.js, so this module is never collected as a suite.
 */

/**
 * A fake fetch Response carrying JSON, as the modules under test read it.
 * It clones, as a Response does, because the page's queue reads a change's
 * answer from a clone (api.js's answerSaysKept) before its caller reads it.
 * @param {*} data - the body `json()` resolves to
 * @param {{ok?: boolean, status?: number, statusText?: string}} [options] -
 *   a non-ok response reports status 400 unless told otherwise
 */
function jsonResponse(data, { ok = true, status = ok ? 200 : 400, statusText } = {}) {
    const response = { ok, status, json: () => Promise.resolve(data) };
    if (statusText !== undefined) response.statusText = statusText;
    response.clone = () => jsonResponse(data, { ok, status, statusText });
    return response;
}

/**
 * The same fake response already wrapped in a resolved promise, for suites
 * that hand it straight to a `fetch` mock and need to set the status text.
 * @param {*} body - the body `json()` resolves to
 * @param {{ok?: boolean, status?: number, statusText?: string}} [options]
 */
function resolvedJsonResponse(body, { ok = true, status = 200, statusText = 'OK' } = {}) {
    return Promise.resolve(jsonResponse(body, { ok, status, statusText }));
}

/** Let every already-queued promise callback run before asserting. */
function flush() {
    return new Promise((resolve) => setTimeout(resolve, 0));
}

/**
 * A MessageChannel for jsdom, which has none: a message posted is heard in the
 * next task. A test file gives it to the window its script runs in.
 */
class NextTaskChannel {
    constructor() {
        this.port1 = { onmessage: null, close: () => {} };
        this.port2 = { postMessage: () => setTimeout(() => this.port1.onmessage(), 0) };
    }
}

module.exports = { jsonResponse, resolvedJsonResponse, flush, NextTaskChannel };
