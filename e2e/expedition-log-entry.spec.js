/**
 * One action, one summary in the adventure dashboard's log (tarmar-studio
 * #521): a beast's blow resolved on the workbench is one line, the engine's
 * own summary of the blow, with the dice and the damage under it, one level
 * in on a desk and on a phone, and the summary not printed a second time.
 *
 * No words are this file's: the heading and the detail are held to what the
 * server draws them from (expeditions.log_entries.entry_of, asked through a
 * Django shell), and the engine's summary to the line's own payload.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter,
} = require('./fixtures');
const { readDjangoJson } = require('./django');
const { uniqueName } = require('./unique-name');
const {
    startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed,
    expeditionIdOf, LOG_ENTRY, COMBAT, WORKBENCH_LAST_BLOW, partyCards, othersCards, fighterRef,
    chooseThePricedAttack, typeAHit, onTheRecord,
} = require('./expedition');

/** A phone's screen, as the mobile preset of the browser pane has it. */
const PHONE = { width: 375, height: 812 };

/**
 * The newest action's line as the log draws it; the engine's option name,
 * summaries and roll lines its payload keeps.
 * @param {string} dashboard - the dashboard's path
 */
function newestAction(dashboard) {
    return readDjangoJson(`
import json
from battle.models import BattleEvent
from expeditions.log_entries import entry_of
from expeditions.models import KIND_ACTION, Expedition
from expeditions.resolve import PAYLOAD_ENGINE, PAYLOAD_OPTION
from expeditions.table import ENGINE_EVENT_TYPE, ENGINE_MESSAGE

line = Expedition.objects.get(pk=${expeditionIdOf(dashboard)}).events.filter(kind=KIND_ACTION).latest("sequence")
entry = entry_of(line)
print("LOG_ENTRY " + json.dumps({
    "sequence": line.sequence,
    "kind": line.kind,
    "stored": line.message,
    "heading": entry.heading,
    "details": [detail.text for detail in entry.details],
    "option": line.payload[PAYLOAD_OPTION],
    "summaries": [told[ENGINE_MESSAGE] for told in line.payload[PAYLOAD_ENGINE] if told[ENGINE_EVENT_TYPE] == BattleEvent.ACTION],
    "rolls": [message for told, message in zip(line.payload[PAYLOAD_ENGINE], line.lines) if told[ENGINE_EVENT_TYPE] == BattleEvent.ROLL],
}))
`, 'LOG_ENTRY');
}

test.describe('The adventure dashboard: an action in the log', () => {
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    test('a beast\'s blow is one summary with its dice one level in, on a desk and a phone', async ({ page }) => {
        test.setTimeout(180000);
        const member = uniqueName('Struck');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        const name = uniqueName('E2E Log Entry');
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);

        await chooseThePricedAttack(page, dashboard, {
            actor: await fighterRef(othersCards(page).first()),
            target: await fighterRef(partyCards(page).first()),
        });
        // The hit typed, each die the least it can show: the same blow on
        // every run, where dice the site rolled could miss or fumble (#527).
        await typeAHit(page);
        await expect(page.locator(`${COMBAT} ${WORKBENCH_LAST_BLOW}`)).toBeVisible();

        const action = newestAction(dashboard);
        const line = page.locator(`${LOG_ENTRY}[data-event-sequence="${action.sequence}"]`);
        await expect(line).toHaveAttribute('data-event-kind', action.kind);
        const heading = line.locator('.expedition-log-line');
        const details = line.locator('.expedition-log-under > li');

        // The heading is the server's, not the line as it was stored with
        // the engine's option name; the engine's summary is not under it.
        expect(action.summaries.length).toBe(1);
        expect(action.heading).not.toBe(action.stored);
        await expect(heading).toHaveText(action.heading);
        await expect(details).toHaveText(action.details);
        expect(action.details).not.toContain(action.summaries[0]);
        expect(action.details.length).toBeGreaterThan(0);

        // As it read before #521, the heading named the option in capitals
        // and the dice line sat beside the engine's summary: now the option's
        // name is nowhere in the line, the summary is not drawn under the
        // heading, and the dice line is inside the heading's detail list.
        await expect(line.locator('.expedition-log-line')).toHaveCount(1);
        await expect(heading).not.toContainText(action.option);
        await expect(line).not.toContainText(action.option);
        await expect(details.filter({ hasText: action.summaries[0] })).toHaveCount(0);
        expect(action.rolls.length).toBeGreaterThan(0);
        await expect(line.locator('.expedition-log-under').first().locator(':scope > li', { hasText: action.rolls[0] }))
            .toHaveCount(1);

        // The workbench's outcome, kept above the choices once resolved
        // (#520), is drawn the same way, the summary and the dice under it,
        // but without the engine's asides, which are the log's (#597).
        const { lastBlow } = onTheRecord(dashboard);
        const outcome = page.locator(`${COMBAT} ${WORKBENCH_LAST_BLOW}`);
        await expect(outcome.locator('.expedition-workbench-outcome-summary')).toHaveText(lastBlow.summary);
        await expect(outcome.locator('.expedition-log-under > li')).toHaveText(lastBlow.details);
        await expect(line).toContainText(/\bTN\b/);
        await expect(page.locator(COMBAT)).not.toContainText(/\bTN\b/);

        // One level in, on a desk and on a phone.
        for (const size of [null, PHONE]) {
            if (size) {
                await page.setViewportSize(size);
            }
            await heading.scrollIntoViewIfNeeded();
            const headingBox = await heading.boundingBox();
            const detailBox = await details.first().boundingBox();
            expect(detailBox.x, `the detail is in from its heading at ${size ? 'phone' : 'desk'} width`)
                .toBeGreaterThan(headingBox.x + 8);
            expect(detailBox.y).toBeGreaterThan(headingBox.y);
        }
    });
});
