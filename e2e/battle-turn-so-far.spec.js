/**
 * At a pause the page shows the moment the player decides in (#330).
 *
 * Production battle 22: the AI's figure ran seven hexes to stand beside the
 * seated one before the seated one was asked, but the arena drew it where
 * it started and the log said nothing, so a menu with no Move looked wrong.
 * This drives it as Spencer met it: a Tarmar battle whose AI figure acts
 * first and moves (seed 1, two figures, the first played by hand), Advance,
 * then the arena, the log's "so far" section and the menu all describe the
 * same moment; choosing replaces the "so far" section with the saved turn.
 */

const { test, expect, advanceTurn, confirmTurn, TEST_ADMIN } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');

/** The seed under which, of two figures, the AI's acts first and moves. */
const AI_MOVES_FIRST_SEED = 1;

/**
 * A two-figure Tarmar battle of this worker's Game Master's, the first
 * figure played by hand.
 * @returns {{battle: number, seated: number, ai: number, aiName: string,
 *     soFarHeading: string}}
 */
function seedBattle() {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from battle import control
from battle.services import create_battle, set_combatant_control_mode
from battle.wording import words
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
battle = create_battle(owner, name=${JSON.stringify(uniqueName('E2E So far'))}, count=2, seed=${AI_MOVES_FIRST_SEED})
seated, ai = battle.combatants.order_by("pk")
set_combatant_control_mode(battle.pk, seated.pk, control.MANUAL)
print("seeded " + json.dumps({
    "battle": battle.pk,
    "seated": seated.pk,
    "ai": ai.pk,
    "aiName": ai.display_name,
    "soFarHeading": words().battle_log.so_far_heading.format(turn=1),
}))
`, 'seeded');
}

/**
 * The hex distance between the two figures on the saved state and on the
 * paused board, and whether the paused menu offers a move.
 * @param {number} battleId
 * @returns {{started: number, paused: number, menuMoves: boolean}}
 */
function pauseFacts(battleId) {
    return readDjangoJson(`
import json
from tarmar_engine import hexes
from battle import profiles
from battle.models import Battle
from battle.services import PAUSED_BOARD_KEY
battle = Battle.objects.get(pk=${battleId})
profile = profiles.for_battle(battle)
def apart(snapshot):
    first, second = profile.load(snapshot).combatants
    return hexes.distance(first.position, second.position)
pending = battle.pending_input_json
print("facts " + json.dumps({
    "started": apart(battle.state_json),
    "paused": apart(pending[PAUSED_BOARD_KEY]),
    "menuMoves": any(option["name"].startswith("MOVE") for option in pending["candidates"]),
}))
`, 'facts');
}

/**
 * Where a figure's marker is drawn, in the arena's units.
 * @param {import('@playwright/test').Page} page
 * @param {number} combatantId
 * @returns {Promise<{x: number, y: number}>}
 */
async function drawnAt(page, combatantId) {
    const circle = page.locator(
        `#battle-arena .arena-combatant[data-combatant="${combatantId}"] circle`
    ).first();
    return {
        x: Number(await circle.getAttribute('cx')),
        y: Number(await circle.getAttribute('cy')),
    };
}

/** The distance between two drawn centres. */
function apart(one, other) {
    return Math.hypot(one.x - other.x, one.y - other.y);
}

test.describe('The page at a pause shows the moment the player decides in', () => {
    test('the arena, the turn so far and the menu agree, until the turn is saved',
        async ({ adminPage }) => {
            const seeded = seedBattle();
            await adminPage.goto(`/tarmar/battles/${seeded.battle}/`);
            const seatedStart = await drawnAt(adminPage, seeded.seated);
            const aiStart = await drawnAt(adminPage, seeded.ai);

            await advanceTurn(adminPage);
            await expect(adminPage.locator('#battle-status')).toHaveText('Awaiting players');
            const facts = pauseFacts(seeded.battle);
            // The fixture's premise: the AI's figure closed in before the pause.
            expect(facts.paused).toBeLessThan(facts.started);

            // The arena draws the figures where they stand now: the seated
            // figure, yet to act, where it was; the AI's figure moved, and
            // nearer. Drawn from the saved state, the AI's marker would not
            // have moved at all.
            const seatedPaused = await drawnAt(adminPage, seeded.seated);
            const aiPaused = await drawnAt(adminPage, seeded.ai);
            expect(seatedPaused).toEqual(seatedStart);
            expect(aiPaused).not.toEqual(aiStart);
            expect(apart(seatedPaused, aiPaused)).toBeLessThan(apart(seatedStart, aiStart));

            // The log says what the turn has done so far, its lines unsaved.
            const soFar = adminPage.locator('#battle-log #battle-turn-so-far');
            await expect(soFar.locator('h3')).toHaveText(seeded.soFarHeading);
            await expect(soFar).toContainText(seeded.aiName);
            await expect(soFar.locator('[id^="event-"]')).toHaveCount(0);

            // The menu is the one the board explains: no Move beside a foe.
            const panel = adminPage.locator('#turn-panel');
            await expect(panel.locator('.turn-option').first()).toBeVisible();
            expect(facts.menuMoves).toBe(false);

            // A reload draws the same moment.
            await adminPage.reload();
            await expect(soFar.locator('h3')).toHaveText(seeded.soFarHeading);
            expect(await drawnAt(adminPage, seeded.seated)).toEqual(seatedPaused);
            expect(await drawnAt(adminPage, seeded.ai)).toEqual(aiPaused);

            // Choosing saves the turn: its lines replace the "so far" section.
            await panel.locator('.turn-option').first().click();
            await confirmTurn(panel.locator('.turn-confirm'));
            await expect(adminPage.locator('#battle-turn')).toHaveText('1');
            await expect(soFar).toHaveCount(0);
            const savedTurn = adminPage.locator('#battle-log .turn-group[data-turn="1"]');
            await expect(savedTurn).toContainText(seeded.aiName);

            await adminPage.reload();
            await expect(adminPage.locator('#battle-log .turn-group[data-turn="1"]'))
                .toBeVisible();
            await expect(soFar).toHaveCount(0);
        });
});
