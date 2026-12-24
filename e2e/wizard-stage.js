/**
 * The seated wizard's spell stage, set up for a spec (issues #960, #37).
 *
 * A battle with one generated fighter and the test user's generated wizard,
 * every die pinned, started and advanced to the wizard's first choice: what
 * e2e/battle-push.spec.js and e2e/battle-magic-bounds.spec.js both stand on.
 * The seeds were chosen by running the turn on the started battle for each
 * (see e2e/battle-push.spec.js). The True Magic specs (tarmar-studio #208)
 * stand on it too, with the test user's saved True mage claiming the seat
 * instead (e2e/true-magic.js).
 */

const {
    expect, TEST_USER, loginAs, submitPassphrase, createBattleViaSetup, battleRowOnList,
    advanceTurn, escaped,
} = require('./fixtures');
const { startCoverage } = require('./coverage');
const { pinDice } = require('./dice');
const { runDjangoShell } = require('./django');
const { battleIdFromUrl } = require('./battle-turn');
const { battleWord } = require('./rulings');

/** The battle's seed: the opponent and every roll of the turn. */
const BATTLE_SEED = 11;
/**
 * The turns' seed for the push branch, set after the battle starts: turn 1's
 * pushed casting roll succeeds under the default canon, so its Control Roll
 * is made.
 */
const PUSH_TURNS_SEED = 1;
/** The claim's seed: the generated wizard's attributes, INT 17 among them. */
const WIZARD_SEED = 17;
/**
 * The Django shell script that sets the started battle's seed, which every
 * later turn's dice follow; the figures are already made. A spec with more
 * to write before the turn runs it in the same shell as the rest (#447),
 * since each shell costs seconds on a loaded machine.
 *
 * @param {number} battleId
 * @param {number} seed
 * @returns {string}
 */
function pinTheTurnsScript(battleId, seed) {
    return `
from battle.models import Battle
Battle.objects.filter(pk=${battleId}).update(seed=${seed})
`;
}

/**
 * Set the started battle's seed (pinTheTurnsScript), in a shell of its own.
 *
 * @param {number} battleId
 * @param {number} seed
 */
function pinTheTurns(battleId, seed) {
    runDjangoShell(pinTheTurnsScript(battleId, seed));
}

/**
 * Claim the lobby's first open seat with a generated wizard, its attributes
 * from ``seed``, and ready it.
 *
 * @param {import('@playwright/test').Page} page - the claimant's page, on the
 *     battle
 * @param {number} seed - the claim's dice
 * @returns {Promise<string>} the seated wizard's name
 */
async function claimAWizard(page, seed) {
    await pinDice(page, /\/seats\/\d+\/claim\/$/, seed);
    const open = page.locator('.lobby-seat.is-open').first();
    await open.locator(`summary:has-text(${JSON.stringify(battleWord('lobby', 'take_place'))})`).click();
    await open.locator('select[name="archetype"]').selectOption('wizard');
    await open.locator('button:has-text("Join with a generated fighter")').click();
    const mine = page.locator('.lobby-seat.is-you');
    await expect(mine).toBeVisible();
    await mine.locator('button:has-text("I\'m ready")').click();
    await expect(mine.locator('.lobby-ready-chip.is-ready')).toBeVisible();
    return (await mine.locator('.lobby-seat-name').textContent()).trim();
}

/**
 * A battle with one generated fighter and the test user's generated wizard,
 * started, with the wizard's spell stage open on the first turn.
 *
 * @param {import('@playwright/test').Page} adminPage
 * @param {import('@playwright/test').Browser} browser
 * @param {string} battleName
 * @param {{
 *     beforeTurn?: (battleId: number, wizardName: string) => (void|Promise<void>),
 *     fighters?: number,
 *     characterNames?: string[],
 *     claim?: (page: import('@playwright/test').Page) => Promise<string>,
 * }} options - what to do to the started battle before its first turn is
 *     advanced, given the battle and the seated wizard's name; how many
 *     generated fighters oppose the wizard (one unless said); the Game
 *     Master's saved characters seated beside them (none unless said),
 *     seated to him and, like the fighters, played by the AI (#337: a
 *     character's line defaults to its owner, who would be waited on); and
 *     how the
 *     player claims the seat, returning the seated figure's name (a
 *     generated wizard from WIZARD_SEED unless said: a saved True mage, for
 *     e2e/true-magic.js)
 * @returns {Promise<import('@playwright/test').Page>} the player's page
 */
async function openTheWizardsStage(
    adminPage, browser, battleName,
    {
        beforeTurn, fighters = 1, characterNames = [],
        claim = (page) => claimAWizard(page, WIZARD_SEED),
    } = {}
) {
    await createBattleViaSetup(adminPage, {
        name: battleName, fighters, characterNames, seed: BATTLE_SEED, playerSeats: 1,
        controlMode: 'automatic',
    });
    await expect(adminPage.locator('#battle-status')).toHaveText('Lobby');
    const battleId = battleIdFromUrl(adminPage);

    const playerContext = await browser.newContext();
    const page = await playerContext.newPage();
    await startCoverage(page);
    await submitPassphrase(page);
    await loginAs(page, TEST_USER);
    const listRow = await battleRowOnList(page, battleName);
    await listRow.locator('a', { hasText: battleName }).first().click();
    const wizardName = await claim(page);

    await expect(adminPage.locator('.lobby-ready-chip.is-ready'))
        .toBeVisible({ timeout: 15000 });
    await adminPage.click('.battle-start-form button[type="submit"]');
    await expect(page.locator('#battle-arena')).toBeVisible({ timeout: 15000 });
    if (beforeTurn) {
        await beforeTurn(battleId, wizardName);
        await adminPage.reload();
    }
    await advanceTurn(adminPage);
    await expect(adminPage.locator('#battle-status')).toHaveText('Awaiting players');

    const castOption = page.locator('#turn-panel .turn-option-cast');
    await expect(castOption).toBeVisible({ timeout: 15000 });
    await castOption.click();
    return page;
}

/**
 * One spell on the open cast stage (#365): its row, the whole it opens into
 * with its targets and the mana for it, and a target's button by name.
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} name - the spell's
 * @param {{trueCast?: boolean}} [options] - whether the True cast of it is
 *     meant, where the stage has both
 * @returns {{row: import('@playwright/test').Locator, open:
 *     import('@playwright/test').Locator, targets:
 *     import('@playwright/test').Locator, aHex:
 *     import('@playwright/test').Locator, target: (name: string) =>
 *     import('@playwright/test').Locator}} `targets` are the figures' buttons,
 *     `aHex` the choice of a hex in their place
 */
function stageSpell(page, name, { trueCast = false } = {}) {
    const called = {
        has: page.locator('.turn-spell-name', { hasText: new RegExp(`^${escaped(name)}$`) }),
    };
    const stage = page.locator('#turn-panel .turn-cast-stage');
    const row = stage.locator(
        trueCast ? '.turn-spell.turn-true-cast' : '.turn-spell:not(.turn-true-cast)', called
    );
    const open = stage.locator('.turn-spell-group', called);
    const targets = open.locator('.turn-craft-target-figure:not(.turn-cast-hex)');
    return {
        row,
        open,
        targets,
        aHex: open.locator('.turn-cast-hex').last(),
        target: (figure) => targets.filter({ hasText: figure }),
    };
}

module.exports = {
    stageSpell, BATTLE_SEED, PUSH_TURNS_SEED, WIZARD_SEED, pinTheTurns, pinTheTurnsScript, claimAWizard,
    openTheWizardsStage,
};
