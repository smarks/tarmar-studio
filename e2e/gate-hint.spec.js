/**
 * E2E for the gate's hint after repeated wrong passphrases (issue #55).
 *
 * What only a browser proves: that after GATE_HINT_AFTER_WRONG_GUESSES wrong
 * submits on the real gate page the hint is drawn, visible, under "The doors
 * remain shut." The unit tests (common/tests/test_gate.py GateHintTest) pin
 * the counting -- no hint below the threshold, the hint from it on, the hint
 * on the 429 -- and are not repeated here. The browser arrives from an
 * address of this worker's own (e2e/django.js specClientAddress), so no
 * other spec's guesses, and no other spec's release of its row, reach the
 * counter the hint is drawn from; on the address every spec shares,
 * gate-post-guard.spec.js deleted that row in its `finally` while this spec
 * was guessing. A retry in the same worker may still meet a counter its
 * earlier attempt charged, so this spec asserts only that the hint is
 * present after its own guesses, never that it was absent before, and it
 * deletes its own row when the test ends, so retries and back-to-back runs
 * inside the limiter's window start from zero.
 *
 * The hints are configuration, not code: config/gate-hints.txt, loaded into
 * settings.GATE_HINTS at startup, and one is drawn at random for every
 * response (issue #77), so the spec checks membership, not one sentence. The
 * hints and the threshold are read from the running settings rather than
 * mirrored here: the file is Spencer's to edit, with no Python and no spec.
 */

const { test, expect } = require('./fixtures');
const {
    readDjangoJson,
    runDjangoShell,
    specClientAddress,
    clientAddressHeaders,
} = require('./django');

const WRONG_PASSPHRASE = 'gandalf';

/**
 * settings.GATE_HINTS and settings.GATE_HINT_AFTER_WRONG_GUESSES, as the server
 * in hand has them, with the gate's path and the limiter's counter key for
 * `clientAddress` (common/gate.py, common/middleware.py), so neither is
 * retyped here. The shell prints its own "N objects imported" line first, so
 * the values follow a marker, the way seedCharacterFromExport reads an id.
 * @param {string} clientAddress
 * @returns {{hints: string[], wrongGuessesBeforeHint: number, path: string, counterKey: string}}
 */
function gateHintSettings(clientAddress) {
    return readDjangoJson(`
import json
from django.conf import settings
from common.gate import GATE_PATH
from common.middleware import gate_counter_key
print('GATE_HINT_SETTINGS', json.dumps({
    'hints': list(settings.GATE_HINTS),
    'wrongGuessesBeforeHint': settings.GATE_HINT_AFTER_WRONG_GUESSES,
    'path': GATE_PATH,
    'counterKey': gate_counter_key(${JSON.stringify(clientAddress)}),
}))
`, 'GATE_HINT_SETTINGS');
}

/** Release the wrong guesses this spec charged against its own address. */
function releaseGateGuesses(counterKey) {
    runDjangoShell(`
from common.models import RateLimitCounter
deleted, _ = RateLimitCounter.objects.filter(key=${JSON.stringify(counterKey)}).delete()
print(f'Released {deleted} gate counter row(s) for the spec client')
`);
}

test('the gate offers its hint under the refusal after enough wrong guesses', async ({ browser }, testInfo) => {
    // The shared `page` fixture answers the gate before every test, so a
    // visitor who has not is a context of this spec's own, arriving from this
    // worker's address.
    const clientAddress = specClientAddress(testInfo);
    const { hints, wrongGuessesBeforeHint, path, counterKey } = gateHintSettings(clientAddress);
    const context = await browser.newContext({
        extraHTTPHeaders: clientAddressHeaders(clientAddress),
    });
    try {
        const page = await context.newPage();
        await page.goto('/tarmar/');
        const passphraseField = page.locator('input[name="passphrase"]');
        await expect(passphraseField).toBeVisible();

        // The click waits for the navigation it starts, so the refusal check
        // runs against the new document; the response wait is there so a
        // POST the click did not start is never mistaken for one it did.
        expect(wrongGuessesBeforeHint).toBeGreaterThan(0);
        expect(hints.length).toBeGreaterThan(0);
        for (let guess = 0; guess < wrongGuessesBeforeHint; guess += 1) {
            await passphraseField.fill(WRONG_PASSPHRASE);
            await Promise.all([
                page.waitForResponse(response =>
                    response.request().method() === 'POST' && new URL(response.url()).pathname === path),
                page.click('button[type="submit"]'),
            ]);
            await expect(page.locator('.error')).toBeVisible();
        }

        const hint = page.locator('.hint');
        await expect(hint).toBeVisible();
        expect(hints).toContain((await hint.textContent()).trim());
    } finally {
        // The release first: it is what the header promises, and it must not
        // depend on the browser context closing cleanly.
        releaseGateGuesses(counterKey);
        await context.close();
    }
});
