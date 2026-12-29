/**
 * E2E: from the adventure dashboard to the battles that hold a character, and
 * back (tarmar-studio #573, #574).
 *
 * A member on the boards of two live battles is told of both, each linked.
 * Deleting the first from its own page comes back to the dashboard, which
 * names the one that is left. Surrendering in that one ends it, and its page,
 * drawn with the battle over, offers the way back to a dashboard where the
 * member is free. A battle opened from the list still goes back to the list.
 *
 * The words are configuration, so nothing is found by what it says.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter, advanceTurn, searchPicker,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { expectOver } = require('./battle-turn');
const {
    startExpedition, addMember, memberRow, deleteExpeditionsNamed, inTheDatabase,
    onALiveBoard, deleteBattlesNamed, CONFIRM_YES,
} = require('./expedition');

/** The note that names the battles holding a fighter, and its links. */
const HELD_BY = '.expedition-in-battle';
const WAY_BACK = '#battle-way-back';
const DELETE = 'form[action$="/delete/"]';

/** Have a person play a character in the battle of a name, so it may surrender. */
function playedByAPerson(characterName, battleName) {
    inTheDatabase(`
from battle import control
from battle.models import BattleCombatant
from battle.services import set_combatant_control_mode
seat = BattleCombatant.objects.get(
    battle__name=${JSON.stringify(battleName)}, character__name=${JSON.stringify(characterName)}
)
set_combatant_control_mode(seat.battle_id, seat.pk, control.MANUAL)
`);
}

/** Press Delete on a battle's page and answer its question. */
async function deleteTheBattle(page) {
    await page.locator(`${DELETE} button[type="submit"]`).click();
    await page.locator(CONFIRM_YES).click();
}

test.describe('The adventure dashboard and the battles that hold a member', () => {
    let battleNames = [];
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
        battleNames.forEach(deleteBattlesNamed);
        battleNames = [];
    });

    test('both battles are named, and each leads back to the dashboard once it lets them go', async ({ page }) => {
        test.setTimeout(120000);
        const name = uniqueName('E2E Way back');
        expeditionNames.push(name);
        const [ford, mill, weir] = ['Ford', 'Mill', 'Weir'].map((place) => uniqueName(`E2E ${place}`));
        battleNames.push(ford, mill, weir);
        const held = uniqueName('Boardbound');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, held);
        const paths = [ford, mill].map((battle) => onALiveBoard(held, battle));
        playedByAPerson(held, mill);

        const dashboard = await startExpedition(page, name);
        // Searched for: the list's first page holds whoever was made last,
        // by this worker or any other.
        await searchPicker(page, '#expedition-character-filter', held);
        const addRow = page.locator('.party-addable-row', { hasText: held });
        await expect(addRow.locator(`${HELD_BY} a`)).toHaveText([ford, mill]);
        await addMember(page, held);
        const links = memberRow(page, held).locator(`${HELD_BY} a`);
        await expect(links).toHaveText([ford, mill]);

        // The older one deleted: back here, with the other still named.
        await links.first().click();
        await expect(page).toHaveURL((url) => url.pathname === paths[0]);
        await expect(page.locator(WAY_BACK)).toBeVisible();
        await deleteTheBattle(page);
        await expect(page).toHaveURL((url) => url.pathname === dashboard);
        await expect(links).toHaveText([mill]);

        // Surrendered in the other, which ends it: the page it comes back to
        // offers the way back.
        await links.first().click();
        await expect(page).toHaveURL((url) => url.pathname === paths[1]);
        await page.locator('#battle-surrender button[type="submit"]').click();
        await page.locator(CONFIRM_YES).click();
        await expectOver(page);
        await expect(page.locator(WAY_BACK)).toHaveAttribute('href', dashboard);
        await page.locator(WAY_BACK).click();
        await expect(page).toHaveURL((url) => url.pathname === dashboard);
        await expect(memberRow(page, held)).toBeVisible();
        await expect(memberRow(page, held).locator(HELD_BY)).toHaveCount(0);

        // Opened any other way, a battle goes back to the list as before.
        const other = onALiveBoard(held, weir);
        await page.goto(other);
        await expect(page.locator(DELETE)).toBeVisible();
        await expect(page.locator(WAY_BACK)).toHaveCount(0);
        await deleteTheBattle(page);
        await expect(page).toHaveURL((url) => url.pathname === '/tarmar/battles/');
    });

    test('after a refused ruling, what battle.js draws again still leads back', async ({ page }) => {
        test.setTimeout(120000);
        const name = uniqueName('E2E Refused');
        expeditionNames.push(name);
        const pass = uniqueName('E2E Pass');
        battleNames.push(pass);
        const held = uniqueName('Passbound');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, held);
        onALiveBoard(held, pass);
        playedByAPerson(held, pass);
        const dashboard = await startExpedition(page, name);
        await addMember(page, held);
        await memberRow(page, held).locator(`${HELD_BY} a`).click();
        await expect(page.locator(WAY_BACK)).toBeVisible();
        const reached = page.url();

        // A pair of one figure is refused, and the page that says so stands
        // at the ruling's own address, which takes only a post.
        const agreement = page.locator('#battle-hth-agreement');
        const first = await agreement.locator('select[name="first"]').inputValue();
        await agreement.locator('select[name="second"]').selectOption(first);
        await agreement.locator('.agreement-add-form button').click();
        await expect(page).toHaveURL(/\/hth-agreement\/$/);
        await expect(page.locator('.setup-error')).toBeVisible();

        // Ruled from another tab, so this page draws the panel again.
        const other = await page.context().newPage();
        await other.goto(reached);
        await other.locator('.agreement-battle-form button').click();
        await expect(other.locator('.agreement-battle-form input[name="agreed"]')).toHaveValue('');
        await other.close();
        await advanceTurn(page);
        await expect(agreement.locator('.agreement-battle-form input[name="agreed"]')).toHaveValue('');

        await agreement.locator('.agreement-battle-form button').click();
        await expect(page).toHaveURL(reached);
        await page.locator('#battle-surrender button[type="submit"]').click();
        await page.locator(CONFIRM_YES).click();
        await expectOver(page);
        await expect(page).toHaveURL(reached);
        await expect(page.locator(WAY_BACK)).toHaveAttribute('href', dashboard);
    });
});
