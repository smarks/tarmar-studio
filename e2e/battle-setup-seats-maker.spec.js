/**
 * A battle built through the setup seats its maker in their own characters
 * (tarmar-studio #252).
 *
 * The setup used to leave the maker's own character unseated, and a Game
 * Master's account commands every unseated figure, so a Game Master opening
 * a player's battle read "played by you" on the player's card. Spencer's
 * ruling of 2026-12-08: the maker's own characters are seated to the maker;
 * the battle keeps the control mode the maker chose, so a seat under an
 * automatic battle is still played by the AI; and another owner's character
 * stays unseated until its owner joins.
 *
 * Every sentence the spec checks is read from configuration
 * (config/battle-rulings.toml), never typed here.
 */

const {
    test, expect, TEST_ADMIN, loginAs, submitPassphrase, createBattleViaSetup,
    advanceTurn,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoShell, runDjangoShell } = require('./django');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');
const { battleWord } = require('./rulings');
const { battleIdFromUrl, rosterCard } = require('./battle-turn');

/** The player who builds the battle, named for the worker and repeat. */
const makerFor = (testInfo) => specAccount('setupseat-maker', 'setupseat-pass-252', testInfo);

/** The owner of the public character the player borrows. */
const lenderFor = (testInfo) => specAccount('setupseat-lender', 'setupseat-lend-252', testInfo);

/**
 * Fresh accounts for the maker and the lender, each owning one finished
 * character; the lender's is public, so the maker's setup can borrow it. The
 * lender's is made first: the setup's shelf lists the newest first, and
 * both are then at its head.
 * @param {{username: string, password: string}} maker
 * @param {{username: string, password: string}} lender
 * @param {{own: string, borrowed: string}} names
 */
function seedOwners(maker, lender, names) {
    const seeded = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from common.test_helpers import create_character
User = get_user_model()
stale = User.objects.filter(username__in=[${JSON.stringify(maker.username)}, ${JSON.stringify(lender.username)}])
Battle.objects.filter(created_by__in=stale).delete()
stale.delete()
lender = User.objects.create_user(username=${JSON.stringify(lender.username)}, password=${JSON.stringify(lender.password)})
create_character(lender, name=${JSON.stringify(names.borrowed)}, is_public=True)
maker = User.objects.create_user(username=${JSON.stringify(maker.username)}, password=${JSON.stringify(maker.password)})
create_character(maker, name=${JSON.stringify(names.own)})
print('OWNERS SEEDED')
`);
    expect(seeded, `no owners seeded: ${seeded}`).toContain('OWNERS SEEDED');
}

/**
 * Who sits in each saved character's figure in the battle, by character
 * name: the holder's username, or "" for nobody.
 * @param {number} battleId
 * @returns {Record<string, string>}
 */
function seatHolders(battleId) {
    const printed = readDjangoShell(`
import json
from battle.models import BattleCombatant
rows = BattleCombatant.objects.filter(battle_id=${battleId}, character__isnull=False).select_related('character', 'player')
print('SEAT_HOLDERS', json.dumps({row.character.name: row.player.username if row.player else '' for row in rows}))
`);
    const match = printed.match(/SEAT_HOLDERS (.*)/);
    expect(match, `no seat holders read: ${printed}`).not.toBeNull();
    return JSON.parse(match[1]);
}

test.describe('The setup seats its maker (#252)', () => {
    test.afterAll(({}, testInfo) => {
        runDjangoShell(deleteSpecAccountsScript([makerFor(testInfo), lenderFor(testInfo)]));
    });

    test('a Game Master reads the player\'s name on their card in an automatic battle', async ({ page, browser }, testInfo) => {
        test.setTimeout(90000);
        const maker = makerFor(testInfo);
        const lender = lenderFor(testInfo);
        const names = {
            own: uniqueName('Seated Maker'),
            borrowed: uniqueName('Borrowed Hero'),
        };
        seedOwners(maker, lender, names);
        const ai = battleWord('control', 'ai_owner');
        const automaticFor = (holder) => battleWord(
            'control', 'automatic_seated_line', { ai, holder }
        );
        const unseatedLine = battleWord('control', 'automatic_line', { ai });
        const playedByYou = battleWord(
            'control', 'manual_line', { owner: battleWord('control', 'you') }
        );
        const controller = (onPage, name) => rosterCard(onPage, name)
            .locator('.combatant-controller');

        // The player builds the battle on the setup page: their own
        // character and the lender's, under automatic control.
        await loginAs(page, maker);
        await createBattleViaSetup(page, {
            name: uniqueName('Two Owners'),
            characterNames: [names.own, names.borrowed],
            controlMode: 'automatic',
        });
        const battleId = battleIdFromUrl(page);
        const battlePath = new URL(page.url()).pathname;

        // The player sits in their own character, and nobody sits in the
        // lender's until the lender joins.
        expect(seatHolders(battleId)).toEqual({
            [names.own]: maker.username,
            [names.borrowed]: '',
        });
        // The player's card says the AI plays it for them; the lender's
        // character names nobody.
        await expect(controller(page, names.own)).toHaveText(
            automaticFor(battleWord('control', 'you'))
        );
        await expect(controller(page, names.borrowed)).toHaveText(unseatedLine);

        // The Game Master opens it: the player's card names the player, not
        // him, and the lender's character is still nobody's seat.
        const masterContext = await browser.newContext();
        const masterPage = await masterContext.newPage();
        await submitPassphrase(masterPage);
        await loginAs(masterPage, TEST_ADMIN);
        await masterPage.goto(battlePath);
        await expect(controller(masterPage, names.own)).toHaveText(
            automaticFor(maker.username)
        );
        await expect(controller(masterPage, names.own)).not.toHaveText(playedByYou);
        await expect(controller(masterPage, names.borrowed)).toHaveText(unseatedLine);

        // A seat under an automatic battle is still the AI's to play: the
        // turn runs through without stopping for anybody.
        await advanceTurn(masterPage);
        await expect(masterPage.locator('.turn-group[data-turn="1"]')).toBeVisible();
        await expect(masterPage.locator('#turn-panel')).toBeHidden();
        await expect(controller(masterPage, names.own)).toHaveText(
            automaticFor(maker.username)
        );
        await masterContext.close();
    });
});
