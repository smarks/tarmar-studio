/**
 * E2E: the GM chat's Battle tab asks before it overwrites or gives up
 * (tarmar-studio #406).
 *
 * The tab posts the board's forms itself, as a script caller, and redraws
 * in place. A form that asks first was posted at once there and asked as
 * well, and a yes then posted it a second time as a plain form, leaving the
 * chat for the battle page. It now asks once: a no posts nothing, a yes
 * posts once, and the page stays on the chat. Both such forms the tab draws
 * are covered: taking the pools from the records, and Surrender.
 */

const { test, expect, loginAs, TEST_ADMIN } = require('./fixtures');
const { battleWord } = require('./rulings');
const { readDjangoShell } = require('./django');
const { uniqueStamp } = require('./unique-name');
const { sessionIdFrom } = require('./gm-session');

/**
 * The Game Master's own session, whose fight is played by hand and waits
 * on their character; with ``hurt``, the character's record has moved
 * since, so the fight's pools are stale.
 * @param {{hurt: boolean}} options
 * @returns {string} the session's id
 */
function seedSessionFight({ hurt }) {
    const name = `Asks${uniqueStamp()}`;
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from battle.services import advance_turn
from battle.tests.played_by_hand import create_battle_played_by_hand
from characters.models import Character
from common.test_helpers import create_character
from gm.models import GMSession
user = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
character = create_character(user, name=${JSON.stringify(name)})
battle = create_battle_played_by_hand(user, name=${JSON.stringify(`${name} fight`)}, count=1, seed=3, character_ids=(character.pk,))
battle, _events = advance_turn(battle.pk)
assert battle.status == Battle.STATUS_AWAITING, battle.status
session = GMSession.objects.create(user=user, name=${JSON.stringify(`${name} session`)}, history=[], battle=battle)
session.characters.add(character)
if ${hurt ? 'True' : 'False'}:
    Character.objects.filter(pk=character.pk).update(fatigue_damage=1)
print('SESSION', session.pk)
`);
    return sessionIdFrom(output);
}

/**
 * Open the session's chat on its Battle tab, counting every POST to a URL
 * that ends in ``endpoint``.
 * @param {import('@playwright/test').Page} page
 * @param {string} sessionId
 * @param {string} endpoint
 * @returns {Promise<{posts: string[], chatUrl: string}>}
 */
async function openBattleTab(page, sessionId, endpoint) {
    await loginAs(page, TEST_ADMIN);
    const chatUrl = `/tarmar/gm/?session=${sessionId}`;
    await page.goto(chatUrl);
    await page.click('#gm-panel-tab-battle');
    await expect(page.locator('#gm-battle')).toBeVisible();
    const posts = [];
    page.on('request', (request) => {
        if (request.method() === 'POST' && new URL(request.url()).pathname.endsWith(endpoint)) {
            posts.push(request.url());
        }
    });
    return { posts, chatUrl: page.url() };
}

test.describe('GM chat Battle tab — a form that asks first (#406)', () => {
    test('taking the pools asks once: a no posts nothing, a yes posts once and stays on the chat', async ({ page }) => {
        const sessionId = seedSessionFight({ hurt: true });
        const { posts, chatUrl } = await openBattleTab(page, sessionId, '/resnapshot/');
        const take = page.locator('#gm-battle #resnapshot-pools');
        await expect(take).toBeVisible();
        const question = page.locator('.notice-confirm');

        await take.click();
        await expect(question).toHaveCount(1);
        await expect(question).toContainText(battleWord('control', 'resnapshot_confirm'));
        await question.getByRole('button', { name: 'Cancel', exact: true }).click();
        await expect(question).toHaveCount(0);
        await expect(page.locator('#gm-battle #battle-stale-pools')).toBeVisible();
        expect(posts).toEqual([]);

        await take.click();
        await expect(question).toHaveCount(1);
        await question.getByRole('button', {
            name: battleWord('control', 'resnapshot_confirm_button'), exact: true,
        }).click();
        await expect(page.locator('#gm-battle #battle-stale-pools')).toHaveCount(0);
        await expect(page.locator('.notice-confirm')).toHaveCount(0);
        expect(page.url()).toBe(chatUrl);
        expect(posts).toHaveLength(1);
    });

    test('Surrender asks once: a no posts nothing, a yes posts once and stays on the chat', async ({ page }) => {
        const sessionId = seedSessionFight({ hurt: false });
        const { posts, chatUrl } = await openBattleTab(page, sessionId, '/surrender/');
        const form = page.locator('#gm-battle #battle-surrender form.battle-surrender-form');
        await expect(form).toBeVisible();
        const surrender = form.locator('button[type="submit"]');
        const question = page.locator('#gm-battle .notice-confirm');

        await surrender.click();
        await expect(question).toHaveCount(1);
        await question.getByRole('button', { name: 'Cancel', exact: true }).click();
        await expect(question).toHaveCount(0);
        expect(posts).toEqual([]);

        await surrender.click();
        await expect(question).toHaveCount(1);
        await question.locator('.confirm-actions button').nth(1).click();
        await expect(page.locator('#gm-battle #battle-surrender form')).toHaveCount(0);
        expect(page.url()).toBe(chatUrl);
        expect(posts).toHaveLength(1);
    });
});
