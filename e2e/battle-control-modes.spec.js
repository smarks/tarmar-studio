/**
 * Each figure's player (#308, #337), in a real browser.
 *
 * Every figure has one designated player, a person or the AI, named on the
 * setup's line for it and changed on the battle page's panel of who plays
 * each figure; nothing is battle-wide since #337.
 *
 * Three things only a browser proves, and each is one of the issue's
 * acceptance lines:
 *
 * 1. **A fully automatic battle plays with nothing but Advance clicks** —
 *    no prompt ever appears, the button never goes dark waiting on anyone.
 * 2. **A mixed battle stops, and says who it stopped for** — the button
 *    itself reads the configured waiting line naming it and is disabled, the awaited
 *    figure's menu is offered, and choosing lets the turn commit with the
 *    AI combatants' decisions in the same log.
 * 3. **The readout is state, not a flash** — a full reload says exactly the
 *    same thing, because the label is rendered from the stored pending
 *    state rather than pushed at the moment the pause happens.
 *
 * The control-change lines in the log are checked here too: a figure that
 * starts behaving differently mid-fight has to be explained somewhere the
 * reader can see.
 */

const { test, expect, createBattleViaSetup, advanceTurn, confirmTurn } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { battleLine, battleLineParts, battleWord } = require('./rulings');
const { menuWords, sentencePattern } = require('./turn-menu');
const { readDjangoJson } = require('./django');

/** ``text`` with its first letter capitalised, as Django's capfirst does. */
const capitalised = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const {
    awaited, battleIdFromUrl, waitingOn, waitingOnAnyone,
} = require('./battle-turn');

/**
 * Open the panel's list of figures so its rows can be driven.
 *
 * The rows sit in a closed <details> below the arena since #695: eight
 * combatants meant eight copies of one control above the hex board, which put
 * the board below the fold on a 1440x900 screen and two and a half screens
 * down on a phone.
 *
 * @param {import('@playwright/test').Page} page
 */
async function openPlayers(page) {
    const disclosure = page.locator('#battle-control .control-combatants-disclosure');
    await expect(disclosure).toHaveCount(1);
    if (!await disclosure.evaluate((node) => node.open)) {
        await disclosure.locator('summary').click();
    }
    await expect(disclosure).toHaveJSProperty('open', true);
}

/**
 * A panel row's Set button, found by the name a screen reader hears for it:
 * the configured "Set who plays {name}", distinct on every row.
 * @param {import('@playwright/test').Locator} row
 * @returns {Promise<import('@playwright/test').Locator>}
 */
async function setButton(row) {
    const name = (await row.locator('.control-combatant-name').textContent()).trim();
    const button = row.getByRole('button', {
        name: battleWord('control', 'set_who_plays', { name }), exact: true,
    });
    await expect(button).toHaveText(battleWord('control', 'set_player'));
    return button;
}

test.describe('Battle control modes', () => {
    test('an automatic battle plays with nothing but Advance clicks', async ({ adminPage }) => {
        const battleName = uniqueName('E2E Automatic');
        await createBattleViaSetup(adminPage, {
            name: battleName,
            fighters: 2,
            seed: 42,
            controlMode: 'automatic',
        });

        // The panel says so before anything is pressed, from stored state.
        await expect(adminPage.locator('#battle-control .control-count'))
            .toHaveText(battleWord('control', 'nothing_waits', {
                advance: battleWord('control', 'advance_turn'),
            }));
        await expect(adminPage.locator('#advance-turn'))
            .toHaveText(battleWord('control', 'advance_turn'));

        // Six presses, no prompt, no pause: the only control is the button.
        for (let turn = 1; turn <= 6; turn += 1) {
            if (await adminPage.locator('#advance-turn').isDisabled()) {
                break; // the fight ended, which is the other legal stop
            }
            await advanceTurn(adminPage);
            await expect(adminPage.locator(`.turn-group[data-turn="${turn}"]`)).toBeVisible();
            await expect(adminPage.locator('#turn-panel')).toBeHidden();
            await expect(adminPage.locator('#battle-status')).not.toHaveText('Awaiting players');
        }

        // Every roster card says the AI is playing it.
        const controllers = adminPage.locator('.combatant-card .combatant-controller');
        await expect(controllers.first()).toContainText('Automatic');
    });

    test('a mixed battle stops at the manual figure and names it', async ({ adminPage }) => {
        const battleName = uniqueName('E2E Mixed');
        await createBattleViaSetup(adminPage, {
            name: battleName,
            fighters: 3,
            seed: 42,
            controlMode: 'automatic',
        });

        // Take one figure by hand from its own menu, which names the person
        // who would play it ("You", to the runner) and the AI; every other
        // figure stays with the AI.
        await openPlayers(adminPage);
        const row = adminPage.locator('#battle-control .control-combatant').first();
        const mineName = (await row.locator('.control-combatant-name').textContent()).trim();
        const menu = row.getByRole('combobox', {
            name: battleWord('control', 'who_plays', { name: mineName }),
        });
        await expect(menu.locator('option')).toHaveText([
            capitalised(battleWord('control', 'you')),
            capitalised(battleWord('control', 'ai_owner')),
        ]);
        await menu.selectOption('manual');
        await (await setButton(row)).click();
        await adminPage.waitForURL(/\/tarmar\/battles\/\d+\/$/);

        await expect(adminPage.locator('#battle-control .control-count'))
            .toHaveText(battleWord('control', 'waiting_count', { count: 1, total: 3 }));
        // The change is in the log, where a reader can find out why this
        // figure is about to behave differently.
        for (const part of battleLineParts('control', 'played_by_hand')) {
            await expect(adminPage.locator('.event-status').last()).toContainText(part);
        }

        // One press runs the AI figures and stops at the manual one.
        await advanceTurn(adminPage);
        const advance = adminPage.locator('#advance-turn');
        await expect(advance).toHaveText(waitingOn(mineName));
        await expect(advance).toBeDisabled();
        await expect(adminPage.locator('#battle-status')).toHaveText('Awaiting players');

        // The readout is stored state, not a flash: a reload repeats it.
        await adminPage.reload();
        await expect(adminPage.locator('#advance-turn'))
            .toHaveText(waitingOn(mineName));
        await expect(adminPage.locator('#advance-turn')).toBeDisabled();

        // The owner is offered the menu and takes an action; the turn then
        // commits, with the AI figures' decisions in the same log.
        const panel = adminPage.locator('#turn-panel');
        await expect(panel).toBeVisible();
        await expect(panel).toContainText(new RegExp(sentencePattern(menuWords().panel.your_move)));
        await panel.locator('.turn-option').first().click();
        await confirmTurn(panel.locator('.turn-confirm'));

        await expect(adminPage.locator('.turn-group[data-turn="1"]')).toBeVisible();
        await expect(adminPage.locator('#battle-turn')).toHaveText('1');
        await expect(adminPage.locator('#advance-turn')).toHaveText(battleWord('control', 'advance_turn'));
        await expect(adminPage.locator('#advance-turn')).toBeEnabled();
        // The manual figure's decision is credited to the person, the
        // others to the AI's own reasoning.
        await expect(adminPage.locator('.event-decision').first()).toContainText('chooses');
    });

    test('handing the awaited figure to the AI unsticks the battle', async ({ adminPage }) => {
        const battleName = uniqueName('E2E Handback');
        await createBattleViaSetup(adminPage, {
            name: battleName,
            fighters: 2,
            seed: 42,
            controlMode: 'manual',
        });

        await expect(adminPage.locator('#battle-control .control-count'))
            .toHaveText(battleWord('control', 'waiting_count', { count: 2, total: 2 }));
        await advanceTurn(adminPage);
        // Wait for the server's readout, not for the optimistic disable the
        // click itself applies — otherwise the label is still "Advance turn".
        const awaitedFigure = await awaited(adminPage, '');
        await expect(adminPage.locator('#advance-turn')).toBeDisabled();

        // Hand that very figure to the AI while the turn is paused on it.
        await openPlayers(adminPage);
        const row = adminPage.locator('#battle-control .control-combatant')
            .filter({ hasText: awaitedFigure }).first();
        await row.locator('select[name="control_mode"]').selectOption('automatic');
        await (await setButton(row)).click();
        await adminPage.waitForURL(/\/tarmar\/battles\/\d+\/$/);

        // Nobody waits on the figure the AI now decides: the turn is asked
        // again at once and stops for the other manual figure, with no
        // Advance pressed (#154 review).
        const nowWaiting = adminPage.locator('#advance-turn');
        // Server-drawn after the form's redirect, so the label keeps its
        // template's surrounding whitespace.
        await expect(nowWaiting).toHaveText(waitingOnAnyone());
        await expect(nowWaiting).not.toContainText(awaitedFigure);
        await expect(nowWaiting).toBeDisabled();
        const handed = adminPage.locator('.event-status').last();
        await expect(handed).toContainText(battleLine('control', 'ai_owner'));
        for (const part of battleLineParts('control', 'hands_to_ai')) {
            await expect(handed).toContainText(part);
        }
    });

    test('handing a seat that chose to the AI keeps the choices made before it', async ({ adminPage }) => {
        await createBattleViaSetup(adminPage, {
            name: uniqueName('E2E Partial clear'),
            fighters: 3,
            seed: 42,
            controlMode: 'manual',
        });
        const battleId = battleIdFromUrl(adminPage);
        const advance = adminPage.locator('#advance-turn');
        const panel = adminPage.locator('#turn-panel');
        const chooseFirstOption = async () => {
            await expect(panel).toBeVisible();
            await panel.locator('.turn-option').first().click();
            await confirmTurn(panel.locator('.turn-confirm'));
        };

        // The first seat chooses, then the second; the turn waits on the third.
        await advanceTurn(adminPage);
        const first = await awaited(adminPage, '');
        await chooseFirstOption();
        const second = await awaited(adminPage, first);
        await chooseFirstOption();
        const third = await awaited(adminPage, second);

        // The Game Master hands the second seat to the AI mid-turn.
        await openPlayers(adminPage);
        const row = adminPage.locator('#battle-control .control-combatant')
            .filter({ hasText: second }).first();
        await row.locator('select[name="control_mode"]').selectOption('automatic');
        await (await setButton(row)).click();
        await adminPage.waitForURL(/\/tarmar\/battles\/\d+\/$/);

        // The turn the second seat chose on changes from it on, so its choice
        // goes and the log says whose; the first seat's choice stands, and the
        // third seat is asked again with no Advance (#154 review, #215).
        await expect(advance).toHaveText(waitingOn(third));
        const handed = adminPage.locator('.event-status').last();
        await expect(handed).toContainText(
            battleLine('services', 'later_choices_cleared', { names: second })
        );
        await expect(handed).not.toContainText(battleLine('services', 'choices_cleared'));
        const standing = readDjangoJson(`
import json
from battle.models import Battle
battle = Battle.objects.get(pk=${battleId})
names = dict(battle.combatants.values_list('pk', 'display_name'))
print('STANDING', json.dumps([names[int(seat)] for seat in battle.turn_inputs_json]))
`, 'STANDING');
        expect(standing).toEqual([first]);
    });

    test('there is no battle-wide setting; each figure is set on its own', async ({ adminPage }) => {
        // Was: "Set every combatant to follow the battle" cleared the
        // overrides. #337 removed the battle-wide mode and that button with
        // it; handing every figure back is one menu per figure.
        await createBattleViaSetup(adminPage, {
            name: uniqueName('E2E Each its own'),
            fighters: 2,
            seed: 42,
            controlMode: 'manual',
        });
        const panel = adminPage.locator('#battle-control');
        await expect(panel.locator('form[action$="/control/"]:not([action*="/combatants/"])'))
            .toHaveCount(0);
        await expect(panel.locator('input[name="apply_to_all"]')).toHaveCount(0);
        await expect(panel.locator('.control-combatants-disclosure > summary'))
            .toHaveText(battleWord('control', 'players_list', { count: 2 }));

        for (let left = 2; left > 0; left -= 1) {
            await openPlayers(adminPage);
            const row = panel.locator('.control-combatant')
                .filter({ has: adminPage.locator('option[value="manual"][selected]') })
                .first();
            await row.locator('select[name="control_mode"]').selectOption('automatic');
            await (await setButton(row)).click();
            await adminPage.waitForURL(/\/tarmar\/battles\/\d+\/$/);
        }
        await expect(panel.locator('.control-count'))
            .toHaveText(battleWord('control', 'nothing_waits', {
                advance: battleWord('control', 'advance_turn'),
            }));
        await expect(adminPage.locator('#advance-turn')).toBeEnabled();
    });
});
