/**
 * The battle page opens on the log's last few turns (#662).
 *
 * `arena_context` fetched every BattleEvent row for the battle and the
 * template rendered all of them, uncapped, for every viewer on every load —
 * spectators included, for whom the docstring calls the replay free. A plain
 * six-fighter battle run to its end wrote 1,834 events over 83 turns, and a
 * battle may hold twelve combatants.
 *
 * What only a browser proves: that the reader is told how much is being
 * held back, that following the offer actually shows it, and that the
 * choice is state they carry — a reload lands on the same log, and the way
 * back is there too. Nothing here is a toggle that forgets itself.
 */

const { test, expect, createBattleViaSetup, advanceTurn, escaped } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { rulingWords } = require('./rulings');
const { readDjangoJson } = require('./django');
const { battleIdFromUrl } = require('./battle-turn');

/**
 * The log's headings for a battle, from the server (battle.views.turn_heading):
 * each of ``turns``', and the setup's when the battle filed anything before
 * its first turn (#351), as a classic battle's crossing notes are.
 * @param {number} battleId
 * @param {number[]} turns
 * @returns {{setup: (string|null), turns: string[]}}
 */
function logHeadings(battleId, turns) {
    return readDjangoJson(`
import json
from battle.models import Battle, BattleEvent
from battle.views import turn_heading
battle = Battle.objects.get(pk=${battleId})
has_setup = battle.events.filter(turn=BattleEvent.SETUP_TURN).exists()
print("headings " + json.dumps({
    "setup": turn_heading(BattleEvent.SETUP_TURN) if has_setup else None,
    "turns": [turn_heading(turn) for turn in ${JSON.stringify(turns)}],
}))
`, 'headings');
}

/**
 * Whether ``text`` reads as one of the configured option lines, whatever fills
 * its {names}.
 * @param {string} text
 * @param {Object<string, string>} optionLines ``[battle_log.options]``
 * @returns {boolean}
 */
function readsAsAnOptionLine(text, optionLines) {
    return Object.values(optionLines).some((line) => new RegExp(
        `^${line.split(/\{[a-z]+\}/).map(escaped).join('.+')}$`
    ).test(text.trim()));
}

// One more than the server's window, so a battle that reaches it has
// something to hold back.
const TURNS_TO_PLAY = 14;

test.describe('The battle event log', () => {
    test('reads as play first, the AI\'s working behind the scoring switch (#205)',
        async ({ adminPage }) => {
            await createBattleViaSetup(adminPage, {
                name: uniqueName('E2E Log as play'),
                fighters: 2,
                seed: 42,
                controlMode: 'automatic',
            });
            await advanceTurn(adminPage);
            await expect(adminPage.locator('.turn-group[data-turn="1"]'))
                .toBeVisible();

            // A decision opens on what its figure means to do, in its option's
            // configured line; the engine's forecast and the scored options
            // are not on screen.
            const decision = adminPage.locator('.event-decision').first();
            const play = decision.locator('.event-play');
            await expect(play).toBeVisible();
            const optionLines = rulingWords().battle_log.options;
            expect(readsAsAnOptionLine(await play.innerText(), optionLines))
                .toBe(true);
            await expect(play).not.toContainText('P(hit)');
            const working = decision.locator('.event-working');
            await expect(working).toBeHidden();
            const log = adminPage.locator('#battle-log');
            expect(await log.innerText()).not.toContain('P(hit)');
            expect(await log.innerText()).not.toContain('Forecast —');
            // A phase banner reads as its name; how the phase orders its
            // figures is the engine's working too.
            await expect(log.locator('.event-phase').first()).toBeVisible();
            expect(await log.innerText()).not.toContain('order, high to low');

            // The switch is a permanent control, unchecked by default, in the
            // turn menu's own words; a Game Master reads the odds through it.
            const toggle = adminPage.locator('#battle-log-scoring');
            await expect(toggle).not.toBeChecked();
            await expect(adminPage.locator('label[for="battle-log-scoring"]'))
                .toContainText(rulingWords().turn_panel.show_scoring);
            await toggle.check();
            await expect(working).toBeVisible();
            expect(await log.innerText()).toContain('order, high to low');
            await expect(working.locator('summary')).toContainText('Forecast —');
            await working.locator('summary').click();
            await expect(working.locator('ul li').first()).toContainText('score');

            // It is the reader's state: a reload keeps it, and turning it off
            // hides the working again without dropping it from the page.
            await adminPage.reload();
            await expect(toggle).toBeChecked();
            await expect(adminPage.locator('.event-decision .event-working').first()).toBeVisible();
            await toggle.uncheck();
            await expect(adminPage.locator('.event-decision .event-working').first()).toBeHidden();
            await expect(adminPage.locator('.event-decision .event-working').first())
                .toContainText('Forecast —');
        });

    test('marks each classic turn once, by its own heading (#205)',
        async ({ adminPage }) => {
            await createBattleViaSetup(adminPage, {
                name: uniqueName('E2E Classic turn marks'),
                fighters: 2,
                seed: 4242,
                rulesProfile: 'classic-melee',
            });
            const log = adminPage.locator('#battle-log');
            const turns = [1, 2];
            const headings = logHeadings(battleIdFromUrl(adminPage), turns);
            // The premise: this seed re-arms a figure, so the battle's setup
            // holds the crossing note, headed apart from turn 1 (#351).
            expect(headings.setup, 'the battle filed a setup').not.toBeNull();
            // The classic engine ends a turn with "— Turn 2 —" for the next;
            // the log's heading marks that turn already, live and on reload.
            const engineMarker = /— Turn \d+ —/;
            for (const [index, turn] of turns.entries()) {
                await advanceTurn(adminPage);
                await expect(log.locator(`.turn-group[data-turn="${turn}"] h3`))
                    .toHaveText(headings.turns[index]);
                expect(await log.innerText()).not.toMatch(engineMarker);
            }
            await adminPage.reload();
            await expect(log.locator('.turn-group h3'))
                .toHaveText([...headings.turns].reverse().concat(headings.setup));
            expect(await log.innerText()).not.toMatch(engineMarker);
        });

    test('opens on its last turns and offers the earlier ones by URL',
        async ({ adminPage }) => {
            test.setTimeout(180000);
            await createBattleViaSetup(adminPage, {
                name: uniqueName('E2E Log window'),
                fighters: 2,
                seed: 4242,
                controlMode: 'automatic',
            });
            const battleUrl = adminPage.url();

            const advance = adminPage.locator('#advance-turn');
            for (let turn = 1; turn <= TURNS_TO_PLAY; turn += 1) {
                if (await advance.isDisabled()) { break; } // the fight ended
                await advanceTurn(adminPage);
                await expect(adminPage.locator(`.turn-group[data-turn="${turn}"]`))
                    .toBeVisible();
            }
            const playedTurns = Number(
                await adminPage.locator('#battle-turn').textContent()
            );
            test.skip(
                playedTurns <= 10,
                'this seed ended the fight inside the window'
            );

            // Everything played so far is on the page — it was put in as
            // it happened. A reload is where the window applies.
            await adminPage.goto(battleUrl);
            const window = adminPage.locator('.battle-log-window');
            await expect(window).toContainText('Showing the last 10 turns');
            await expect(window).toContainText('earlier turn');
            await expect(adminPage.locator('.turn-group')).toHaveCount(10);
            await expect(adminPage.locator('.turn-group[data-turn="1"]'))
                .toHaveCount(0);
            // The offer follows the log, whose oldest turn is last (#364).
            await expect(adminPage.locator('#battle-log + .battle-log-window'))
                .toHaveCount(1);

            // Following the offer shows the whole log.
            await window.locator('a').click();
            await adminPage.waitForURL(/\?log=all$/);
            await expect(adminPage.locator('.turn-group[data-turn="1"]'))
                .toBeVisible();
            await expect(adminPage.locator('.turn-group'))
                .toHaveCount(playedTurns);
            await expect(adminPage.locator('.battle-log-window'))
                .toContainText('Showing every turn');

            // And it is the reader's state, not a flash: reloading the URL
            // shows the same log, and the way back is offered.
            await adminPage.reload();
            await expect(adminPage.locator('.turn-group[data-turn="1"]'))
                .toBeVisible();
            await adminPage.locator('.battle-log-window a').click();
            await expect(adminPage.locator('.turn-group')).toHaveCount(10);
            await expect(adminPage.locator('.turn-group[data-turn="1"]'))
                .toHaveCount(0);
        });
});
