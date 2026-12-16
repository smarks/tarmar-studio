/**
 * A weapon used mounted only stays out of a player's hand (issue #372).
 *
 * Spencer's ruling of 2026-12-15: the Cavalry Lance can't be taken in hand on
 * foot, unless a Game Master says so. The Attack panel names it apart from the
 * weapons it offers, a player who readies it is told why not and sees the
 * weapon still in hand, and a Game Master's readying holds for the player.
 * On the battle board a player who picks one up from the ground is told the
 * same, and still has the menu to choose from.
 */

const {
    test, expect, loginAs, logout, TEST_USER, TEST_ADMIN, untilAnswered, POSTS,
    advanceTurn, confirmTurn, createBattleViaSetup,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoShell } = require('./django');
const { refusal } = require('./refusals');
const { awaited, battleIdFromUrl, optionRow } = require('./battle-turn');

/** The sentence a player is refused with, on the sheet and on the board. */
const refused = () => refusal('characters', 'common', 'mounted_only', { weapon: 'Cavalry Lance' });

/**
 * Seed a player's character carrying a dagger and a Cavalry Lance.
 * @param {string} name
 * @returns {number} its id
 */
function seedLancer(name) {
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
from characters.models import Character
from common.test_helpers import CHARACTER_DEFAULTS
owner = get_user_model().objects.get(username=${JSON.stringify(TEST_USER.username)})
carried = [{"item_id": "dagger", "quantity": 1}, {"item_id": "cavalry_lance", "quantity": 1}]
values = dict(CHARACTER_DEFAULTS, name=${JSON.stringify(name)}, equipment=carried)
print("CHARACTER", Character.objects.create(user=owner, **values).pk)
`);
    return Number(output.match(/CHARACTER (\d+)/)[1]);
}

/**
 * Lay a Cavalry Lance in every figure's own hex, through the battle's state.
 * @param {number} battleId
 */
function layLances(battleId) {
    const output = readDjangoShell(`
from battle import profiles
from battle.engine.state import GroundWeapon
from battle.models import Battle
from battle.persistence import dump_state
from battle.services import _catalog_weapon
battle = Battle.objects.get(pk=${battleId})
state = profiles.for_battle(battle).load(battle.state_json)
for figure in state.combatants:
    state.ground_weapons.append(
        GroundWeapon(q=figure.q, r=figure.r, weapon=_catalog_weapon("cavalry_lance"))
    )
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
print("LAID", len(state.ground_weapons))
`);
    expect(output).toContain('LAID 2');
}

test('a player may not ready the Cavalry Lance, and a Game Master may (#372)', async ({ page }) => {
    const characterId = seedLancer(uniqueName('Lancer'));
    const sheet = `/tarmar/characters/${characterId}/`;
    const inHand = (index) => page.locator(`.equipment-row[data-index="${index}"] input[name="held-weapons"]`);
    const footnote = page.locator('#attack-mounted-only');

    await loginAs(page, TEST_USER);
    await page.goto(sheet);
    await expect(footnote).toBeVisible();
    await expect(page.locator('#attack-mounted-only-names')).toHaveText('Cavalry Lance');
    await expect(page.locator('#attack-weapon option')).toHaveCount(1);
    await expect(inHand(0)).toBeChecked();

    await untilAnswered(page, POSTS.equipmentUpdate, () => inHand(1).click(), { expectStatus: 400 });
    await expect(page.locator('.equipment-row[data-index="1"]').getByRole('alert')).toContainText(refused());
    await expect(inHand(0)).toBeChecked();
    await expect(inHand(1)).not.toBeChecked();

    await logout(page);
    await loginAs(page, TEST_ADMIN);
    await page.goto(sheet);
    await untilAnswered(page, POSTS.equipmentUpdate, () => inHand(1).check());
    await expect(footnote).toBeHidden();
    await expect(page.locator('#attack-weapon option')).toHaveCount(2);

    await logout(page);
    await loginAs(page, TEST_USER);
    await page.goto(sheet);
    await expect(inHand(1)).toBeChecked();
    await expect(page.locator('#attack-weapon option:checked')).toContainText('Cavalry Lance');
});

test('a player may not pick a Cavalry Lance up on the board (#372)', async ({ authenticatedPage: page }) => {
    await createBattleViaSetup(page, {
        name: uniqueName('E2E Lance'),
        fighters: ['unarmoured duelist', 'unarmoured duelist'],
        seed: 42,
        controlMode: 'manual',
    });
    layLances(battleIdFromUrl(page));
    await page.reload();
    await advanceTurn(page);
    const mover = await awaited(page, '');

    await optionRow(page, 'PICK UP WEAPON').click();
    await confirmTurn(page.locator('#turn-panel .turn-confirm'), { expectStatus: 400 });
    await expect(page.locator('.notice .notice-text').first()).toContainText(refused());

    // The turn still waits on the same figure, which may do something else.
    await expect(page.locator('#battle-turn')).toHaveText('0');
    expect(await awaited(page, '')).toBe(mover);
    await optionRow(page, 'DODGE').click();
    await confirmTurn(page.locator('#turn-panel .turn-confirm'));
    expect(await awaited(page, mover)).not.toBe(mover);
});
