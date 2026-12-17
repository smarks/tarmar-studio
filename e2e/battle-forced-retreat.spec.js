/**
 * E2E: whether to push an enemy back is the player's to say (tarmar-studio
 * #385, and #415 for the cards' headings).
 *
 * Spencer, of his own figure: "I never had hoss push anything and yet push
 * happened." What only a browser proves: the turn stops and the panel asks
 * about the push in words of its own, the hexes the enemy may go to are lit,
 * the hex picked is the one they go to, and an enemy let be stays put.
 */

const { test, expect, createBattleViaSetup, linePlayers, advanceTurn, confirmTurn } = require('./fixtures');
const { battleWord, rulingWords } = require('./rulings');
const { readDjangoJson } = require('./django');
const { uniqueName } = require('./unique-name');
const { battleIdFromUrl, canAdvance, optionRow } = require('./battle-turn');

/** More answers than either fight takes to come to its first push. */
const ANSWER_LIMIT = 40;

const panel = (page) => page.locator('#turn-panel');
const letBe = (page) => optionRow(page, rulingWords().push.let_be_name);

/** What the server asks about now, and where every figure stands. */
function asked(page) {
    return readDjangoJson(`
import json
from battle import profiles, push_menu
from battle.models import Battle
battle = Battle.objects.get(pk=${battleIdFromUrl(page)})
pending = battle.pending_input_json or {}
options = pending.get("candidates", [])
state = profiles.shown_state(battle)
print("ASKED " + json.dumps({
    "push": push_menu.asks_about_a_push(options),
    "figure": pending.get("combatant_id"),
    "enemy": options[0].get("target_id") if options else None,
    "aiPick": next((at for at, one in enumerate(options) if one["ai_choice"]), None),
    "turn": pending.get("turn"),
    "stands": {one.combatant_id: f"{one.q},{one.r}" for one in state.combatants},
    "names": {one.combatant_id: one.name for one in state.combatants},
}))
`, 'ASKED');
}

/**
 * Two duelists, the first played by hand, stopped at its first push. Until
 * then it takes the option the AI would.
 * @returns {Promise<object>} what the server asks about
 */
async function atAPush(page, name, seed) {
    await createBattleViaSetup(page, {
        name: uniqueName(name),
        fighters: Array(2).fill('unarmoured duelist'),
        seed,
        linePlays: [linePlayers().runner],
    });
    for (let answer = 0; answer < ANSWER_LIMIT; answer += 1) {
        if (await canAdvance(page)) { await advanceTurn(page); }
        const now = asked(page);
        if (now.push) { return now; }
        if (now.figure) {
            const answered = page.waitForResponse((response) => response.url().endsWith('/act/'));
            await panel(page).locator('.turn-option').nth(now.aiPick).click();
            await confirmTurn(panel(page).locator('.turn-confirm'));
            await answered;
        }
    }
    throw new Error('no push was asked about');
}

test('the turn asks before it pushes, and the enemy goes to the hex picked', async ({ adminPage: page }) => {
    test.setTimeout(120000);
    const before = await atAPush(page, 'E2E Push picked', 42);
    const [mine, enemy] = [before.names[before.figure], before.names[before.enemy]];
    const words = rulingWords();

    await expect(panel(page)).toContainText(
        battleWord('push_panel', 'your_move', { name: mine, turn: before.turn })
    );
    await expect(letBe(page)).toContainText(battleWord('push', 'let_be', { aimed: enemy }));
    const stand = optionRow(page, words.push.stand_name);
    await expect(stand).toContainText(enemy);
    // The rules give the answers no letter, so no empty badge is drawn.
    await expect(panel(page).locator('.turn-option-letter')).toHaveCount(0);

    await stand.click();
    const hexes = page.locator('#battle-arena .arena-destination');
    await expect(hexes.first()).toBeVisible();
    const picked = hexes.last();
    const hex = await picked.getAttribute('data-hex');
    expect(hex).not.toBe(before.stands[before.enemy]);
    await picked.click();
    await confirmTurn(panel(page).locator('.turn-confirm'));
    await expect(page.locator('#battle-log')).toContainText(`${mine} forces ${enemy} back a hex`);

    const after = asked(page);
    expect(after.stands[before.enemy]).toBe(hex);
    expect(after.stands[before.figure]).toBe(before.stands[before.figure]);
});

test('an enemy let be stays where they are', async ({ adminPage: page }) => {
    test.setTimeout(120000);
    const before = await atAPush(page, 'E2E Push declined', 43);
    const [mine, enemy] = [before.names[before.figure], before.names[before.enemy]];
    // The question survives a reload: it is stored, not shown in passing.
    await page.reload();
    await letBe(page).click();
    await confirmTurn(panel(page).locator('.turn-confirm'));
    await expect(page.locator('#battle-log')).toContainText(`${mine} does not push ${enemy} back`);

    const after = asked(page);
    expect(after.stands[before.enemy]).toBe(before.stands[before.enemy]);
    expect(after.stands[before.figure]).toBe(before.stands[before.figure]);
});

test('attacks at two enemies are headed by whom each is aimed at', async ({ adminPage: page }) => {
    await createBattleViaSetup(page, {
        name: uniqueName('E2E Headings'),
        fighters: Array(3).fill('unarmoured duelist'),
        seed: 42,
        linePlays: [linePlayers().runner],
    });
    await advanceTurn(page);
    await expect(panel(page).locator('.turn-option').first()).toBeVisible();
    const headings = (await panel(page).locator('.turn-option-name').allTextContents())
        .map((heading) => heading.trim());
    expect(new Set(headings).size).toBe(headings.length);
    const { names, figure } = asked(page);
    const enemies = Object.entries(names).filter(([id]) => Number(id) !== figure);
    for (const [, name] of enemies) {
        expect(headings.some((heading) => heading.endsWith(`: ${name}`))).toBe(true);
    }
});
