/**
 * E2E for a record-writing fight whose records moved under it (issue #842).
 *
 * A fight that writes to the character records (a Games Master session's
 * fight, or a battle a Game Master runs) used to fight on from the pools it
 * paused with, whatever healing the Game Master had recorded since. It is now
 * refused, the page says why for as long as it is so, and a Game Master takes
 * the pools from the records. Coordinator's ruling under the standing rule;
 * Spencer may overrule.
 */

const { refusal } = require('./refusals');
const { battleLineParts, battleWord } = require('./rulings');
const { test, expect, loginAs, TEST_ADMIN, advanceTurn, confirmTurn } = require('./fixtures');
const { uniqueStamp } = require('./unique-name');
const { expectWaitingOnViewer } = require('./battle-turn');
const { readDjangoShell } = require('./django');

/**
 * Press "Take the pools from the records" and say yes to the question it
 * asks first: the take overwrites the board's pools (#406).
 * @param {import('@playwright/test').Page} page
 */
async function takeThePools(page) {
    await page.click('#resnapshot-pools');
    const question = page.locator('.notice-confirm');
    await expect(question).toContainText(battleWord('control', 'resnapshot_confirm'));
    await question.getByRole('button', {
        name: battleWord('control', 'resnapshot_confirm_button'), exact: true,
    }).click();
}

/** Heal a character on the record, as a Game Master's sheet would. */
function heal(characterId) {
    readDjangoShell(`
from characters.models import Character
Character.objects.filter(pk=${characterId}).update(fatigue_damage=0, body_damage=0)
`);
}

/** A Game Master's paused fight whose character the fight has hurt. */
function seedHurtFight(name) {
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from battle.services import advance_turn, create_battle
from characters.models import Character
from common.test_helpers import create_character
user = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
found = None
for seed in range(1, 40):
    character = create_character(user, name=${JSON.stringify(name)})
    battle = create_battle(user, name=${JSON.stringify(`${name} duel`)}, count=1, seed=seed, character_ids=(character.pk,))
    for _turn in range(6):
        battle, _events = advance_turn(battle.pk)
        character.refresh_from_db()
        if battle.status in (Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE):
            break
        if character.fatigue_damage or character.body_damage:
            found = battle
            break
    if found:
        break
print('BATTLE', found.pk, 'CHARACTER', character.pk)
`);
    const match = output.match(/BATTLE (\d+) CHARACTER (\d+)/);
    expect(match, `no battle in: ${output}`).not.toBeNull();
    return { battleId: match[1], characterId: match[2] };
}

/** Wound a character on the record, as a fight elsewhere would. */
function wound(characterId) {
    readDjangoShell(`
from characters.models import Character
Character.objects.filter(pk=${characterId}).update(fatigue_damage=1)
`);
}

/** A Game Master's manual fight, paused on a choice he makes. */
function seedPausedManualFight(name) {
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from battle.services import advance_turn
from battle.tests.played_by_hand import create_battle_played_by_hand
from common.test_helpers import create_character
user = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
character = create_character(user, name=${JSON.stringify(name)})
battle = create_battle_played_by_hand(user, name=${JSON.stringify(`${name} duel`)}, count=1, seed=3, character_ids=(character.pk,))
battle, _events = advance_turn(battle.pk)
assert battle.status == Battle.STATUS_AWAITING, battle.status
print('BATTLE', battle.pk, 'CHARACTER', character.pk)
`);
    const match = output.match(/BATTLE (\d+) CHARACTER (\d+)/);
    expect(match, `no battle in: ${output}`).not.toBeNull();
    return { battleId: match[1], characterId: match[2] };
}

/**
 * A Game Master's manual fight of two saved characters, the first seat's
 * choice stored and the turn awaiting the second (#154).
 */
function seedFightWithOneChoiceStored(first, second) {
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from battle.services import advance_turn, record_player_action
from battle.tests.played_by_hand import create_battle_played_by_hand
from common.test_helpers import create_character
user = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
characters = [create_character(user, name=name) for name in (${JSON.stringify(first)}, ${JSON.stringify(second)})]
battle = create_battle_played_by_hand(user, name=${JSON.stringify(`${first} and ${second}`)}, count=1, seed=3, character_ids=tuple(character.pk for character in characters))
battle, _events = advance_turn(battle.pk)
pending = battle.pending_input_json
option = pending['candidates'][0]
chosen = battle.combatants.get(pk=pending['combatant_id'])
battle, _events = record_player_action(battle.pk, user, combatant_id=chosen.pk, turn=pending['turn'], letter=option['letter'], target_id=option.get('target_id'), spell_key=option.get('spell_key') or '')
assert battle.status == Battle.STATUS_AWAITING, battle.status
assert list(battle.turn_inputs_json) == [str(chosen.pk)], battle.turn_inputs_json
print('BATTLE', battle.pk, 'CHARACTER', characters[0].pk, 'CHOSEN', chosen.display_name)
`);
    const match = output.match(/BATTLE (\d+) CHARACTER (\d+) CHOSEN (.+)/);
    expect(match, `no battle in: ${output}`).not.toBeNull();
    return { battleId: match[1], characterId: match[2], chosenName: match[3].trim() };
}

test.describe('Battle page — a fight whose records moved under it', () => {
    test('says so, holds the turn, and the Game Master takes the pools from the records', async ({ page }, testInfo) => {
        const name = `Aldo${uniqueStamp()}`;
        const { battleId, characterId } = seedHurtFight(name);
        heal(characterId);
        await loginAs(page, TEST_ADMIN);
        await page.goto(`/tarmar/battles/${battleId}/`);

        const notice = page.locator('#battle-stale-pools');
        await expect(notice).toBeVisible();
        await expect(notice).toContainText(
            refusal('battle', 'services', 'stale_pools', { names: name })
        );
        await expect(page.locator('#advance-turn')).toBeDisabled();
        await expect(page.locator('#advance-turn')).toHaveText(battleWord('control', 'pools_changed'));
        await page.screenshot({ path: testInfo.outputPath('stale-pools.png'), fullPage: true });

        // The notice stays until something changes the state it reads.
        await page.reload();
        await expect(notice).toBeVisible();

        // The take asks first, and a no leaves the board as it was (#406).
        await page.click('#resnapshot-pools');
        const question = page.locator('.notice-confirm');
        await expect(question).toContainText(battleWord('control', 'resnapshot_confirm'));
        await question.getByRole('button', { name: 'Cancel', exact: true }).click();
        await expect(question).toHaveCount(0);
        await expect(notice).toBeVisible();
        await expect(page.locator('#advance-turn')).toBeDisabled();

        await takeThePools(page);
        await page.waitForURL(new RegExp(`/tarmar/battles/${battleId}/$`));
        await expect(page.locator('#battle-stale-pools')).toHaveCount(0);
        await expect(page.locator('#advance-turn')).toBeEnabled();
        await expect(page.locator('#battle-log')).toContainText(
            battleLineParts('services', 'pools_taken')[0]
        );
    });

    test('a page open when the records move gets the notice and the control from the refusal', async ({ page }) => {
        const name = `Alda${uniqueStamp()}`;
        const { battleId, characterId } = seedHurtFight(name);
        await loginAs(page, TEST_ADMIN);
        await page.goto(`/tarmar/battles/${battleId}/`);
        await expect(page.locator('#battle-stale-pools')).toHaveCount(0);

        heal(characterId);
        await advanceTurn(page, { expectStatus: 409 });

        await expect(page.locator('#battle-stale-pools')).toContainText(
            refusal('battle', 'services', 'stale_pools', { names: name })
        );
        await expect(page.locator('#advance-turn')).toBeDisabled();
        await takeThePools(page);
        await page.waitForURL(new RegExp(`/tarmar/battles/${battleId}/$`));
        await expect(page.locator('#battle-stale-pools')).toHaveCount(0);
        await expect(page.locator('#advance-turn')).toBeEnabled();
    });

    test('a choice made when the records moved gets the notice and the control from its refusal (#112)', async ({ page }) => {
        const name = `Aldc${uniqueStamp()}`;
        const { battleId, characterId } = seedPausedManualFight(name);
        await loginAs(page, TEST_ADMIN);
        await page.goto(`/tarmar/battles/${battleId}/`);
        await expect(page.locator('#battle-stale-pools')).toHaveCount(0);
        const panel = page.locator('#turn-panel');
        await expect(panel.locator('.turn-option').first()).toBeVisible();

        wound(characterId);
        await panel.locator('.turn-option').first().click();
        // The Game Master's poll brings the notice too while the move is
        // awaited (#892), so the act's own answer is what is checked.
        const response = await confirmTurn(panel.locator('.turn-confirm'), { expectStatus: 409 });

        expect((await response.json()).stale_html).toContain('id="resnapshot-pools"');
        await expect(page.locator('#battle-stale-pools')).toContainText(
            refusal('battle', 'services', 'stale_pools', { names: name })
        );
        await expect(page.locator('#resnapshot-pools')).toBeVisible();
        await expect(page.locator('#advance-turn')).toBeDisabled();
        await expect(page.locator('#advance-turn')).toHaveText(battleWord('control', 'pools_changed'));
        // Rendered as a refusal, not reported as a failed request: a page
        // that only the poll repaints says the sending failed, in the
        // configured notice (the #405 review), whatever the detail.
        const cut = '\u0000';
        const sendingFailed = battleWord('turn_panel', 'action_failed', {
            action: battleWord('turn_panel', 'sending_action'), detail: cut,
        }).split(cut)[0];
        await expect(page.locator('#notice-region .notice-text', {
            hasText: sendingFailed,
        })).toHaveCount(0);
    });

    test('taking the pools clears the choices already made and asks the first seat again (#154)', async ({ page }) => {
        const stamp = uniqueStamp();
        const { battleId, characterId, chosenName } = seedFightWithOneChoiceStored(
            `Alde${stamp}`, `Brae${stamp}`,
        );
        wound(characterId);
        await loginAs(page, TEST_ADMIN);
        await page.goto(`/tarmar/battles/${battleId}/`);
        await expect(page.locator('#battle-stale-pools')).toBeVisible();

        await takeThePools(page);
        await page.waitForURL(new RegExp(`/tarmar/battles/${battleId}/$`));

        const log = page.locator('#battle-log');
        await expect(log).toContainText(battleLineParts('services', 'pools_taken')[0]);
        await expect(log).toContainText(battleLineParts('services', 'choices_cleared')[0]);
        // No menu is left from the old pools: the first seat, whose stored
        // choice went with the take, is asked again at once, with no Advance
        // to press (#215).
        await expectWaitingOnViewer(page, chosenName);
        const panel = page.locator('#turn-panel');
        await expect(panel.locator('.turn-option').first()).toBeVisible();
        // The prompt's own name, not an option row naming the figure.
        await expect(panel.locator('.turn-prompt strong')).toHaveText(chosenName);
    });
});
