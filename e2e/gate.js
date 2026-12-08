/**
 * The passphrase gate, as the browser tests and dev scripts meet it.
 *
 * The dev passphrase itself is declared once in Python (common/gate.py
 * DEV_GATE_PASSPHRASE); this is its single JavaScript counterpart, so a change
 * there has one place to follow here rather than one per spec (issue #337).
 */

const { runDjangoShell } = require('./django');

/** The dev server's gate passphrase; mirrors common/gate.py. */
const GATE_PASSPHRASE = 'mellon';

/**
 * Answer the gate on whatever page and origin the page is currently showing.
 *
 * Does nothing when no gate form is present. Waits for the gate form itself to
 * go rather than for a URL change: the gate renders at whatever path was
 * asked for, so the path never says whether the visitor is still behind it.
 * @param {import('@playwright/test').Page} page
 */
async function passGateOnCurrentPage(page) {
    const gateForm = page.locator('form input[name="passphrase"]');
    if (await gateForm.count() > 0) {
        await gateForm.fill(GATE_PASSPHRASE);
        await page.click('button[type="submit"]');
        await gateForm.waitFor({ state: 'detached' });
    }
}

/**
 * Release the wrong guesses a spec charged against its own address at the
 * gate, so the next run starts with the whole budget.
 * @param {string} counterKey - the address's gate counter key
 */
function releaseGateGuesses(counterKey) {
    runDjangoShell(`
from common.models import RateLimitCounter
deleted, _ = RateLimitCounter.objects.filter(key=${JSON.stringify(counterKey)}).delete()
print(f'Released {deleted} gate counter row(s) for the spec client')
`);
}

module.exports = { GATE_PASSPHRASE, passGateOnCurrentPage, releaseGateGuesses };
