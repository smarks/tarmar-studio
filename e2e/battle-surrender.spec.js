/**
 * E2E: a player gives up a fight (tarmar-studio #411).
 *
 * Spencer, partway through a battle he was losing: "The yield or resign
 * option needs to be added." What only a browser proves: the button stands
 * beside Advance, where it is seen while the menu is; the question comes up
 * beside it and can be turned down; answered, the page comes back with the
 * battle over and who gave up named, or, with others still fighting, with the
 * fight going on; and a page somebody else has open drops the button by
 * itself.
 */

const { test, expect, createBattleViaSetup, linePlayers, advanceTurn } = require('./fixtures');
const { battleWord } = require('./rulings');
const { uniqueName } = require('./unique-name');
const {
    awaited, battleIdFromUrl, expectOver, expectWaitingOnViewer, rosterCard, whollyOnScreen,
} = require('./battle-turn');
const { E2E_GUEST_BATTLE_PREFIX, resetGuestBattleRate } = require('./cleanup');
const { specClientAddress, clientAddressHeaders } = require('./django');
const { startCoverage, stopCoverage } = require('./coverage');

/** The command bar's Surrender button. */
const surrenderButton = (page) => page.locator('#battle-surrender button[type="submit"]');

/** The question it asks before anything is given up. */
const question = (page) => page.locator('#battle-surrender .notice-confirm');

/** Each figure's name as its roster card gives it. */
const namesOnRoster = async (page) => (await page.locator('#battle-roster .combatant-name')
    .allTextContents()).map((name) => name.trim());

/** Start a battle of `count` duelists, the first played by hand, and stop at it. */
async function stoppedAtTheFirst(page, name, count) {
    await createBattleViaSetup(page, {
        name,
        fighters: Array(count).fill('unarmoured duelist'),
        seed: 42,
        linePlays: [linePlayers().runner],
    });
    await advanceTurn(page);
    return awaited(page, '');
}

test('a guest turns the question down, then gives up, and the battle is over', async ({ browser }, testInfo) => {
    test.setTimeout(90000);
    const address = specClientAddress(testInfo);
    resetGuestBattleRate(address);
    const context = await browser.newContext({ extraHTTPHeaders: clientAddressHeaders(address) });
    try {
        const page = await context.newPage();
        await startCoverage(page);
        const mine = await stoppedAtTheFirst(
            page, uniqueName(`${E2E_GUEST_BATTLE_PREFIX}Surrender`), 2
        );
        await expectWaitingOnViewer(page, mine);

        const button = surrenderButton(page);
        await expect(button).toHaveText(battleWord('surrender', 'button'));
        await expect(button).toHaveAccessibleName(
            battleWord('surrender', 'button_label', { name: mine })
        );
        await button.click();
        await expect(question(page)).toContainText(
            battleWord('surrender', 'question_ends', { name: mine })
        );
        expect(await whollyOnScreen(question(page))).toBe(true);
        await question(page).getByRole('button', { name: 'Cancel' }).click();
        await expect(question(page)).toHaveCount(0);
        await expectWaitingOnViewer(page, mine);

        await button.click();
        await question(page)
            .getByRole('button', { name: battleWord('surrender', 'confirm') }).click();
        await expectOver(page);
        await expect(page.locator('#battle-result')).toContainText(
            battleWord('battle_result', 'surrendered', { name: mine })
        );
        await expect(page.locator('#battle-log')).toContainText(
            battleWord('surrender', 'log_line', { name: mine })
        );
        await expect(surrenderButton(page)).toHaveCount(0);
        await stopCoverage(page, testInfo.title);
    } finally {
        await context.close();
    }
});

test('with others still fighting, the fight goes on, and an open page drops the button', async ({ adminPage: page }) => {
    test.setTimeout(90000);
    const mine = await stoppedAtTheFirst(page, uniqueName('E2E Surrender goes on'), 3);
    const watching = await page.context().newPage();
    await watching.goto(`/tarmar/battles/${battleIdFromUrl(page)}/`);
    await expect(surrenderButton(watching)).toBeVisible();

    // From the figure's own row, in the panel of who plays whom.
    await page.locator('.control-combatants-disclosure summary').click();
    const row = page.locator('.control-combatant .battle-surrender-form:not([hidden])');
    await expect(row).toHaveCount(1);
    await row.locator('button').click();
    const asked = page.locator('.control-combatant .notice-confirm');
    await expect(asked).toContainText(battleWord('surrender', 'question', { name: mine }));
    expect(await whollyOnScreen(asked)).toBe(true);
    await asked.getByRole('button', { name: battleWord('surrender', 'confirm') }).click();

    await expect(page.locator('#battle-log')).toContainText(
        battleWord('surrender', 'log_line', { name: mine })
    );
    await expect(surrenderButton(page)).toHaveCount(0);
    await expect(rosterCard(page, mine)).toHaveCount(0);
    expect(await namesOnRoster(page)).toHaveLength(2);
    await expect(page.locator('#battle-arena .arena-combatant')).toHaveCount(2);
    await expect(surrenderButton(watching)).toHaveCount(0);

    // Off the board, so off the Game Master's panels too (#412): the rulings'
    // forms offer only the two still on it, repainted on the open page, and
    // the panel of who plays whom lists them alone.
    for (const select of [
        '#battle-hth-agreement select[name="first"]',
        '#battle-magic-bounds select[name="combatant"]',
    ]) {
        await expect(page.locator(`${select} option`)).toHaveCount(2);
        await expect(page.locator(`${select} option`, { hasText: mine })).toHaveCount(0);
    }
    await page.reload();
    await expect(page.locator('.control-combatant')).toHaveCount(2);
    await expect(page.locator('.control-combatant', { hasText: mine })).toHaveCount(0);

    // The AI's two fight on: a turn plays out, waiting on nobody.
    const turn = Number(await page.locator('#battle-turn').textContent());
    await advanceTurn(page);
    await expect(page.locator('#battle-turn')).toHaveText(String(turn + 1));
});
