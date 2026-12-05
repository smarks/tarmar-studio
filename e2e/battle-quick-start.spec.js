/**
 * A newcomer's first fight (tarmar-studio #200, #202).
 *
 * The battle list now says what a battle is, and offers a quick start: pick
 * one of your characters, and the site finds a single beast of about its
 * strength, rolls the seed and starts the fight under the default rules. This
 * walks a brand-new player with one finished character from the list,
 * through the quick start, to a turn of their own played on the board, at
 * desktop width and at a phone's 375 — a few clicks, no setup page.
 *
 * Every sentence a spec checks is read from configuration
 * (config/battle-rulings.toml), never typed here.
 */

const {
    test, expect, loginAs, submitPassphrase, escaped, advanceTurn, confirmTurn,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { readDjangoShell, runDjangoShell } = require('./django');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');
const { battleWord, rulingWords } = require('./rulings');
const { menuWords, sentencePattern, menuLine } = require('./turn-menu');

const VIEWPORTS = [
    { label: 'desktop', size: { width: 1280, height: 800 } },
    { label: 'phone', size: { width: 375, height: 812 } },
];

/** The newcomer for one viewport's test, named for the worker and repeat. */
const newcomerFor = (label, testInfo) =>
    specAccount(`quickstart-${label}`, 'quickstart-pass-202', testInfo);

/**
 * A brand-new player account holding one finished character and nothing
 * else: no battles, no parties.
 * @param {{username: string, password: string}} account
 * @param {string} characterName
 */
function seedNewcomer(account, characterName) {
    const seeded = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from common.test_helpers import create_character
User = get_user_model()
stale = User.objects.filter(username=${JSON.stringify(account.username)})
Battle.objects.filter(created_by__in=stale).delete()
stale.delete()
user = User.objects.create_user(username=${JSON.stringify(account.username)}, password=${JSON.stringify(account.password)})
create_character(user, name=${JSON.stringify(characterName)})
print('NEWCOMER', user.pk)
`);
    expect(seeded, `no newcomer seeded: ${seeded}`).toMatch(/NEWCOMER \d+/);
}

/**
 * A battle the newcomer owns, so their list has a table on it.
 * @param {{username: string}} account
 * @param {string} battleName
 */
function seedBattle(account, battleName) {
    const seeded = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
user = get_user_model().objects.get(username=${JSON.stringify(account.username)})
Battle.objects.create(name=${JSON.stringify(battleName)}, seed=1, created_by=user)
print('BATTLE SEEDED')
`);
    expect(seeded, `no battle seeded: ${seeded}`).toContain('BATTLE SEEDED');
}

/**
 * Whether the page scrolls sideways: a phone-width page must not.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<boolean>}
 */
function scrollsSideways(page) {
    return page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth
    );
}

/**
 * Whether ``locator``'s box runs past either side of the viewport.
 * @param {import('@playwright/test').Locator} locator
 * @returns {Promise<boolean>}
 */
async function spillsSideways(locator) {
    const box = await locator.boundingBox();
    const { width } = locator.page().viewportSize();
    return box.x < 0 || box.x + box.width > width;
}

/**
 * The most empty room, in CSS pixels, a compact form may leave: about the
 * form's own gap and the field's, with a little to spare.
 */
const SLACK = 24;

/**
 * How the quick start's form is laid out: how much taller the character
 * field is than its caption and select, and how far below the select the
 * button starts (negative when the button sits beside it). A form laid out
 * as a column stretched the field to its 14rem flex basis, leaving some
 * 180px of nothing between the select and the button.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<{fieldSlack: number, buttonDrop: number}>}
 */
async function quickStartFormLayout(page) {
    const field = await page.locator('.quick-start-field').boundingBox();
    const caption = await page.locator('.quick-start-field > span').boundingBox();
    const select = await page.locator('.quick-start-field select').boundingBox();
    const button = await page.locator('#quick-start-begin').boundingBox();
    return {
        fieldSlack: field.height - caption.height - select.height,
        buttonDrop: button.y - (select.y + select.height),
    };
}

test.describe('Quick start', () => {
    test.afterAll(({}, testInfo) => {
        runDjangoShell(deleteSpecAccountsScript(
            VIEWPORTS.map(({ label }) => newcomerFor(label, testInfo))
        ));
    });

    for (const { label, size } of VIEWPORTS) {
        test(`a newcomer goes from the list to a turn of their own (${label})`, async ({ page }, testInfo) => {
            test.setTimeout(90000);
            const account = newcomerFor(label, testInfo);
            const characterName = uniqueName('Quick Starter');
            seedNewcomer(account, characterName);
            await page.setViewportSize(size);
            await loginAs(page, account);

            // The list says what a battle is before anything else.
            await page.goto('/tarmar/battles/');
            await expect(page.locator('h1')).toHaveText(battleWord('battle_list', 'heading'));
            await expect(page.locator('.battle-list-lede')).toHaveText(
                battleWord('battle_list', 'lede', { ai: battleWord('control', 'ai_owner') })
            );
            // The whole page fits the viewport, whatever battles are on it
            // (#233), and so do the parts this page added.
            expect(await scrollsSideways(page)).toBe(false);
            for (const added of ['.battle-list-intro', '.battle-list-ways-in']) {
                expect(await spillsSideways(page.locator(added)), added).toBe(false);
            }

            // Click one: the quick start.
            const quickStart = page.locator('#quick-start-link');
            await expect(quickStart).toHaveText(battleWord('battle_list', 'quick_start_link'));
            await quickStart.click();
            await page.waitForURL(/\/tarmar\/battles\/quick-start\/$/);
            await expect(page.locator('h1')).toHaveText(battleWord('quick_start', 'heading'));
            // The newcomer's one character is already chosen, and the full
            // setup is one button away.
            await expect(page.locator('select[name="character_id"] option:checked'))
                .toHaveText(characterName);
            await expect(page.locator('.quick-start-full-setup button')).toHaveText(
                battleWord('quick_start', 'full_setup')
            );
            expect(await scrollsSideways(page)).toBe(false);
            // The field holds its caption and select and no more, and the
            // button follows the select, beside it or just below.
            const layout = await quickStartFormLayout(page);
            expect(layout.fieldSlack, 'room left in the character field')
                .toBeLessThanOrEqual(SLACK);
            expect(layout.buttonDrop, 'room between the select and the button')
                .toBeLessThanOrEqual(SLACK);

            // Click two: the fight starts, against one beast.
            await page.locator('#quick-start-begin').click();
            await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);
            await expect(page.locator('h1')).toHaveText(menuLine(
                rulingWords().quick_start.battle_name,
                { character: escaped(characterName) },
            ));

            // Click three: Advance runs the beast's side and stops at the
            // newcomer's own figure, whose menu they are offered.
            await advanceTurn(page);
            const panel = page.locator('#turn-panel');
            await expect(panel).toBeVisible();
            await expect(panel).toContainText(new RegExp(sentencePattern(menuWords().panel.your_move)));
            expect(await scrollsSideways(page)).toBe(false);

            // Clicks four and five: an action, confirmed; the turn commits.
            await panel.locator('.turn-option').first().click();
            await confirmTurn(panel.locator('.turn-confirm'));
            await expect(page.locator('.turn-group[data-turn="1"]')).toBeVisible();
            await expect(page.locator('#battle-turn')).toHaveText('1');
        });
    }

    // The list's table of battles (#233): seven columns, 470px wide, which
    // carried the whole page sideways on a phone. A phone gets cards; a width
    // between the phone's and the desktop's gets the table, scrolling inside
    // its own wrapper when a long battle name widens it.
    test('the battle list fits a phone with a battle on it', async ({ page }, testInfo) => {
        const account = newcomerFor('phone', testInfo);
        seedNewcomer(account, uniqueName('Quick Starter'));
        const battleName = uniqueName('Phone List');
        seedBattle(account, battleName);
        await page.setViewportSize({ width: 375, height: 812 });
        await loginAs(page, account);

        await page.goto('/tarmar/battles/');
        const row = page.locator('tbody tr', { hasText: battleName });
        await expect(row).toHaveCount(1);
        expect(await scrollsSideways(page)).toBe(false);
        // The row is a card: its cells labelled, its verbs on the screen.
        await expect(row.locator('td[data-label="Status"]')).toBeVisible();
        const verbs = await row.locator('.battle-row-actions .battle-button').all();
        expect(verbs.length, 'the row offers at least one verb').toBeGreaterThan(0);
        for (const verb of verbs) {
            expect(await spillsSideways(verb), await verb.textContent()).toBe(false);
        }
    });

    test('a long battle name scrolls the table, not the page', async ({ page }, testInfo) => {
        const account = newcomerFor('desktop', testInfo);
        seedNewcomer(account, uniqueName('Quick Starter'));
        const longName = 'W'.repeat(90);
        seedBattle(account, longName);
        await page.setViewportSize({ width: 700, height: 900 });
        await loginAs(page, account);

        await page.goto('/tarmar/battles/');
        await expect(page.locator('tbody tr', { hasText: longName })).toHaveCount(1);
        expect(await scrollsSideways(page)).toBe(false);
        const scrollsInside = await page.locator('.table-wrap').evaluate(
            wrap => wrap.scrollWidth > wrap.clientWidth
        );
        expect(scrollsInside, 'the table scrolls inside its wrapper').toBe(true);
    });

    test('an empty list says what to do next, signed in and as a guest', async ({ page, browser }, testInfo) => {
        // A signed-in player sees every site battle, so the run's other
        // battles keep the All list from being empty; the newcomer's own
        // Deleted list is empty by construction.
        const account = newcomerFor('desktop', testInfo);
        seedNewcomer(account, uniqueName('Quick Starter'));
        await loginAs(page, account);
        await page.goto('/tarmar/battles/?show=deleted');
        await expect(page.locator('.battle-list-empty')).toHaveText(
            battleWord('battle_list', 'empty_deleted')
        );

        // A visitor with no account and no guest battles: the guest's empty
        // list, and no quick start, which brings a saved character.
        const guest = await browser.newContext();
        const guestPage = await guest.newPage();
        await guestPage.goto('/tarmar/battles/');
        await expect(guestPage.locator('.battle-list-empty')).toHaveText(
            battleWord('battle_list', 'empty_guest')
        );
        await expect(guestPage.locator('#quick-start-link')).toHaveCount(0);
        await guest.close();
    });
});

/** A Game Master account for one test, named for the worker and repeat. */
const gameMasterFor = (testInfo) =>
    specAccount('quickstart-master', 'quickstart-master-pass-237', testInfo);

/**
 * A Game Master account, made afresh with the DM role.
 * @param {{username: string, password: string}} account
 */
function seedGameMaster(account) {
    runDjangoShell(`
from django.contrib.auth import get_user_model
User = get_user_model()
user, _created = User.objects.get_or_create(username=${JSON.stringify(account.username)})
user.set_password(${JSON.stringify(account.password)})
user.is_dm = True
user.save()
`);
}

test.describe('A quick start seats its player (#237)', () => {
    test.afterAll(({}, testInfo) => {
        runDjangoShell(deleteSpecAccountsScript([
            newcomerFor('seated', testInfo), gameMasterFor(testInfo),
        ]));
    });

    test('a Game Master opening the battle reads the player\'s name on their card', async ({ page, browser }, testInfo) => {
        // Quick start left the player's character unseated, and a Game
        // Master's account commands every unseated figure, so his view of
        // the player's card read "played by you". The player now sits in it.
        test.setTimeout(60000);
        const player = newcomerFor('seated', testInfo);
        const gameMaster = gameMasterFor(testInfo);
        const characterName = uniqueName('Seated Starter');
        seedNewcomer(player, characterName);
        seedGameMaster(gameMaster);

        await loginAs(page, player);
        await page.goto('/tarmar/battles/quick-start/');
        await page.locator('#quick-start-begin').click();
        await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);
        const battlePath = new URL(page.url()).pathname;
        const theirCard = (onPage) => onPage
            .locator('.combatant-card', { hasText: characterName })
            .locator('.combatant-controller');
        const playedBy = (owner) => battleWord('control', 'manual_line', { owner });
        // The player's own card says they play it.
        await expect(theirCard(page)).toHaveText(
            playedBy(battleWord('control', 'you'))
        );

        const masterContext = await browser.newContext();
        const masterPage = await masterContext.newPage();
        await submitPassphrase(masterPage);
        await loginAs(masterPage, gameMaster);
        await masterPage.goto(battlePath);
        await expect(theirCard(masterPage)).toHaveText(playedBy(player.username));
        await masterContext.close();
    });
});
