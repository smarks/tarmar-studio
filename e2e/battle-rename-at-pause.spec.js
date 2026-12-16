/**
 * A rename while the battle waits reaches the page that waits (#340).
 *
 * The pause stores what the awaited player reads: the menu's lines, the
 * turn so far and the board (#330). A rename used to reach only the board,
 * so the menu and the preview went on naming the figure by its old name
 * until the turn saved. Now the battle is parked again from the renamed
 * state, and the page sitting open on the pause draws the new menu, turn so
 * far and arena from its ordinary state poll, with no reload; the menu it
 * then chooses from is the current one, so the choice plays.
 *
 * Driven as a Game Master would meet it: a Tarmar battle whose AI figure
 * acts first and closes in (seed 3, the maker's line played by hand), the
 * battle page open on the pause, and the rename typed into the roster in
 * another tab, or in the paused tab itself. The tab that renames repaints
 * from the rename's own answer, before any poll, so a choice confirmed
 * straight away names the current menu and is not refused as stale.
 */

const {
    test, expect, createBattleViaSetup, advanceTurn, confirmTurn, linePlayers,
    untilAnswered, POSTS,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoJson } = require('./django');
const { battleIdFromUrl } = require('./battle-turn');

/** The seed under which the AI's figure acts first and closes in. */
const AI_CLOSES_FIRST_SEED = 3;
/** The roster lines: the maker's, played by hand, and the AI's. */
const MAKER_LINE = 0;
const AI_LINE = 1;
/** The name the AI's figure is given; no generated figure carries it. */
const NEW_NAME = 'Quillon Ashgrove';

/**
 * The figure the pause does not wait on, the AI's, by id and name.
 * @param {number} battleId
 * @returns {{ai: number, aiName: string}}
 */
function aiFigure(battleId) {
    return readDjangoJson(`
import json
from battle.models import Battle
battle = Battle.objects.get(pk=${battleId})
ai = battle.combatants.exclude(pk=battle.pending_input_json["combatant_id"]).get()
print("ai " + json.dumps({"ai": ai.pk, "aiName": ai.display_name}))
`, 'ai');
}

/**
 * Start the battle, advance to the pause, and read who the AI's figure is.
 * @param {import('@playwright/test').Page} page - the Game Master's page
 * @returns {Promise<{battleId: number, ai: number, aiName: string}>}
 */
async function pausedBattle(page) {
    const players = linePlayers();
    const linePlays = [];
    linePlays[MAKER_LINE] = players.runner;
    linePlays[AI_LINE] = players.ai;
    await createBattleViaSetup(page, {
        name: uniqueName('E2E Rename at pause'),
        seed: AI_CLOSES_FIRST_SEED,
        fighters: ['armoured fighter', 'unarmoured duelist'],
        linePlays,
    });
    const battleId = battleIdFromUrl(page);
    await advanceTurn(page);
    await expect(page.locator('#battle-status')).toHaveText('Awaiting players');
    return { battleId, ...aiFigure(battleId) };
}

/**
 * What the paused page shows that names a figure: the menu, the turn so far
 * and the AI figure's marker on the arena, by name.
 * @param {import('@playwright/test').Page} page
 * @param {number} ai - the AI figure's combatant id
 */
function pausedParts(page, ai) {
    return {
        menu: page.locator('#turn-panel'),
        soFar: page.locator('#battle-log #battle-turn-so-far'),
        arenaName: (name) => page.locator(
            `#battle-arena .arena-combatant[data-combatant="${ai}"]`,
            { hasText: name }
        ),
    };
}

/**
 * Type ``name`` into the roster's rename field for figure ``ai`` and wait
 * for the server's answer.
 * @param {import('@playwright/test').Page} page
 * @param {number} ai
 * @param {string} name
 */
async function renameInRoster(page, ai, name) {
    await page.locator(`#battle-roster [data-combatant="${ai}"] .combatant-name`).click();
    const editor = page.locator('.combatant-rename-input');
    await editor.fill(name);
    await untilAnswered(editor, POSTS.battleRename, () => editor.press('Enter'));
}

/**
 * The page names the AI figure ``name`` everywhere, and ``was`` nowhere.
 * @param {ReturnType<typeof pausedParts>} parts
 * @param {string} name
 * @param {string} was
 */
async function expectNamed(parts, name, was) {
    await expect(parts.menu).toContainText(name);
    await expect(parts.menu).not.toContainText(was);
    await expect(parts.soFar).toContainText(name);
    await expect(parts.soFar).not.toContainText(was);
    await expect(parts.arenaName(name)).toHaveCount(1);
}

/**
 * Choose the menu's first option, confirm it (the act must be answered
 * 2xx, so not refused as a stale menu), and see the saved turn name ``name``.
 * @param {import('@playwright/test').Page} page
 * @param {ReturnType<typeof pausedParts>} parts
 * @param {string} name
 */
async function chooseAndSee(page, parts, name) {
    await parts.menu.locator('.turn-option').first().click();
    await confirmTurn(parts.menu.locator('.turn-confirm'));
    await expect(page.locator('#battle-turn')).toHaveText('1');
    await expect(page.locator('#battle-log .turn-group[data-turn="1"]'))
        .toContainText(name);
}

test.describe('A rename while the battle waits', () => {
    test('reaches the open page\'s menu, turn so far and arena without a reload',
        async ({ adminPage }) => {
            const { battleId, ai, aiName } = await pausedBattle(adminPage);
            const parts = pausedParts(adminPage, ai);
            // The premise: everything the pause wrote names the AI's figure.
            await expect(parts.menu.locator('.turn-option').first()).toBeVisible();
            await expect(parts.menu).toContainText(aiName);
            await expect(parts.soFar).toContainText(aiName);
            await expect(parts.arenaName(aiName)).toHaveCount(1);
            // Survives only while the page is not loaded again.
            await adminPage.evaluate(() => { window.renameAtPauseMark = 'kept'; });

            // In another tab, the Game Master renames the AI's figure.
            const renamer = await adminPage.context().newPage();
            await renamer.goto(`/tarmar/battles/${battleId}/`);
            await renameInRoster(renamer, ai, NEW_NAME);
            await renamer.close();

            // The open page's poll draws the renamed pause.
            await expectNamed(parts, NEW_NAME, aiName);
            expect(await adminPage.evaluate(() => window.renameAtPauseMark)).toBe('kept');

            // The menu on the page is the current one: a choice from it plays.
            await chooseAndSee(adminPage, parts, NEW_NAME);
            expect(await adminPage.evaluate(() => window.renameAtPauseMark)).toBe('kept');
        });

    test('renamed from the paused tab itself, its answer repaints the menu, and an immediate choice plays',
        async ({ adminPage }) => {
            const { ai, aiName } = await pausedBattle(adminPage);
            const parts = pausedParts(adminPage, ai);
            await expect(parts.menu).toContainText(aiName);
            // No poll reaches the server meanwhile: only the rename's own
            // answer can repaint the page.
            const polls = '**/tarmar/battles/*/state/**';
            // no abort awaited: nothing below looks for what a failed poll does
            await adminPage.route(polls, (route) => route.abort());

            await renameInRoster(adminPage, ai, NEW_NAME);

            await expectNamed(parts, NEW_NAME, aiName);
            await chooseAndSee(adminPage, parts, NEW_NAME);
            await adminPage.unroute(polls);
        });
});
