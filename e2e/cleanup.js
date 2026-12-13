/**
 * What the suite leaves behind that no user delete reaches (issues #879, #882).
 *
 * The teardown removes the seeded accounts, and every battle a signed-in spec
 * makes goes with its account through `created_by`. A guest's battle has no
 * `created_by` (#305), so the guest spec's battles outlived every run. And the
 * guest rate limit counts every new guest battle per address, so a repeat
 * run of the guest spec spent the hour's allowance on its sixth battle and
 * then tested the rate limit instead of the arena.
 *
 * Both scripts are narrow on purpose: a developer's own guest battles in the
 * same dev database carry no `E2E Guest ` name and survive, and only one
 * address's guest-battle rate key is cleared, never another address's and
 * never the login or gate counters. The limit itself keeps its own server
 * test (battle/tests/test_guest_play.py).
 */

const { runDjangoShell } = require('./django');

/** Every battle the guest spec makes is named with this prefix. */
const E2E_GUEST_BATTLE_PREFIX = 'E2E Guest ';

/**
 * The Python that deletes guest battles and drafts named with `namePrefix`.
 * @param {string} namePrefix
 */
function guestBattleCleanupScript(namePrefix) {
    const prefix = JSON.stringify(namePrefix);
    return `
from battle.models import Battle, BattleDraft

battles, _ = Battle.objects.filter(
    created_by__isnull=True, name__startswith=${prefix}
).delete()
drafts, _ = BattleDraft.objects.filter(
    created_by__isnull=True, name__startswith=${prefix}
).delete()
print(f'Deleted {battles} guest battle object(s) and {drafts} guest draft object(s)')
`;
}

/**
 * The Python that closes one rate window: the counter row under the key
 * `keyExpression` evaluates to. The one spelling of that delete, for a spec
 * that runs it alone (resetRateWindow) or in a shell with more to do.
 * @param {string} keyExpression - a Python expression, such as a key as a
 *     JSON literal or a prefix the server declares plus an address
 * @returns {string}
 */
function rateWindowResetScript(keyExpression) {
    return `
from common.models import RateLimitCounter

RateLimitCounter.objects.filter(key=${keyExpression}).delete()
`;
}

/**
 * The Python that resets the guest-battle rate window for `clientAddress`.
 * @param {string} clientAddress
 */
function guestRateResetScript(clientAddress) {
    return `
from battle.limits import GUEST_RATE_KEY_PREFIX
${rateWindowResetScript(`GUEST_RATE_KEY_PREFIX + ${JSON.stringify(clientAddress)}`)}`;
}

/**
 * Close the rate window counted under `counterKey`, a key the server built
 * (e.g. common.decorators.signed_in_rate_limit_key or
 * common.middleware.gate_counter_key), so a spec that spent an allowance or a
 * budget of guesses gives it back (issues #174, #320). Only that key's window.
 * @param {string} counterKey
 */
function resetRateWindow(counterKey) {
    runDjangoShell(rateWindowResetScript(JSON.stringify(counterKey)));
}

/**
 * Delete the guest spec's battles and drafts (issue #879).
 *
 * @param {string} [namePrefix] - Narrower than the default only in the
 *     cleanup's own spec, which must not delete a guest test's battle while
 *     that test is running beside it.
 */
function deleteGuestTestBattles(namePrefix = E2E_GUEST_BATTLE_PREFIX) {
    runDjangoShell(guestBattleCleanupScript(namePrefix));
}

/**
 * Give the next guest test from `clientAddress` a fresh rate window (issue
 * #882). Only that address's window: another worker's guest test, arriving
 * from its own address (e2e/django.js specClientAddress), keeps its count.
 * @param {string} clientAddress
 */
function resetGuestBattleRate(clientAddress) {
    runDjangoShell(guestRateResetScript(clientAddress));
}

module.exports = {
    E2E_GUEST_BATTLE_PREFIX,
    deleteGuestTestBattles,
    resetGuestBattleRate,
    rateWindowResetScript,
    resetRateWindow,
};
