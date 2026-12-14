/**
 * E2E for the battle setup page's wording (tarmar-studio #331, #333, #335).
 *
 * A new draft arrives with a default name the reader can keep, so the battle
 * begins without typing one (#331). Every input carries a (?) whose help says
 * what it is for, and the help stays open until the reader closes it: no
 * hover tooltip, nothing that hides on a timer or a click elsewhere (#333).
 * The battle page's Game Master panels carry the same help (#335). Every
 * expected word is read from the configuration, never typed here.
 */

const { test, expect, advanceTurn } = require('./fixtures');
const { battleWord, magicBoundsHelp, rulingWords } = require('./rulings');
const { readDjangoJson } = require('./django');

/** How long the help is watched for a timer that would close it. */
const STAYS_OPEN_MS = 1500;

/**
 * The configured default name as a pattern: its ``{number}`` is the maker's
 * count of battles and drafts, which this spec does not know.
 * @returns {RegExp}
 */
function defaultNamePattern() {
    const sentence = rulingWords().battle_setup.default_name;
    const escaped = sentence.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return new RegExp(`^${escaped.replace('\\{number\\}', '\\d+')}$`);
}

/**
 * The configured name of the (?) beside ``label`` ("Help for Seed"), whole.
 * @param {string} label
 * @returns {string}
 */
function helpButtonName(label) {
    const sentence = readDjangoJson(`
import json
from common.refusal_words import refusal_words
print('HELP_BUTTON', json.dumps(refusal_words().help.button))
`, 'HELP_BUTTON');
    return sentence.replace('{label}', label);
}

/**
 * The (?) disclosure named ``key`` on the page.
 * @param {import('@playwright/test').Page} page
 * @param {string} key
 */
function help(page, key) {
    return page.locator(`details.help[data-help="${key}"]`);
}

test('the setup help stays open until closed, and the default name begins the battle', async ({ adminPage: page }) => {
    await page.goto('/tarmar/battles/');
    await page.click('.battle-list-masthead button[type="submit"]');
    await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);

    // The name arrives filled, and the heading already calls the draft by it.
    const nameInput = page.locator('input[name="name"]');
    await expect(nameInput).toHaveValue(defaultNamePattern());
    const defaultName = await nameInput.inputValue();
    await expect(page.locator('h1')).toHaveText(defaultName);

    // The seed's help: opened by its button, named for its label.
    const seedHelp = help(page, 'seed');
    const seedButton = seedHelp.locator('summary');
    await expect(seedButton).toHaveAccessibleName(
        helpButtonName(battleWord('setup_labels', 'seed'))
    );
    await expect(seedHelp.locator('.help-body')).toBeHidden();
    await seedButton.click();
    await expect(seedHelp).toHaveAttribute('open', '');
    await expect(seedHelp.locator('.help-body')).toHaveText(battleWord('setup_help', 'seed'));

    // It stays: past any timer, after a click elsewhere, after Escape.
    await page.waitForTimeout(STAYS_OPEN_MS);
    await page.locator('h1').click();
    await page.keyboard.press('Escape');
    await expect(seedHelp.locator('.help-body')).toBeVisible();

    // Dismissed by its own button, and only then.
    await seedButton.click();
    await expect(seedHelp.locator('.help-body')).toBeHidden();

    // The keyboard opens and closes one too.
    const nameHelp = help(page, 'battle_name');
    await nameHelp.locator('summary').focus();
    await page.keyboard.press('Enter');
    await expect(nameHelp.locator('.help-body')).toHaveText(battleWord('setup_help', 'battle_name'));
    await page.keyboard.press('Enter');
    await expect(nameHelp.locator('.help-body')).toBeHidden();

    // A help naming another configured word carries that word as configured:
    // the beasts' help names both of their buttons. (Was the battle-wide Who
    // decides, naming the Advance turn button; it went with #337.)
    const beastsHelp = help(page, 'beasts');
    await beastsHelp.locator('summary').click();
    await expect(beastsHelp.locator('.help-body')).toHaveText(battleWord(
        'setup_help', 'beasts', {
            add_beast: battleWord('battle_setup', 'add_beast'),
            add_random_beast: battleWord('battle_setup', 'add_random_beast'),
        }
    ));
    await beastsHelp.locator('summary').click();
    await expect(page.locator('select[name="control_mode"]')).toHaveCount(0);

    // The (?) does not join the name its input is read by.
    await expect(page.getByLabel(battleWord('setup_labels', 'seed'), { exact: true })).toHaveAttribute('name', 'seed');

    // Two fighters, the name untouched, and Begin.
    for (const archetype of ['archer', 'archer']) {
        await page.click(`.setup-fighter-grid form:has(input[value="${archetype}"]) button`);
        await page.waitForURL(/\/setup\/\d+\/$/);
    }
    await expect(nameInput).toHaveValue(defaultName);
    await page.locator('.setup-begin').click();
    await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);
    await expect(page.locator('h1')).toHaveText(defaultName);

    // The battle page's Game Master panels say what they are for, the same
    // way: the magic-bounds help names the bounds this canon imposes.
    const boundsHelp = help(page, 'magic_bounds');
    await boundsHelp.locator('summary').click();
    await expect(boundsHelp.locator('.help-body')).toHaveText(magicBoundsHelp());
    await boundsHelp.locator('summary').click();
    await expect(boundsHelp.locator('.help-body')).toBeHidden();

    const agreementHelp = help(page, 'hth_agreement');
    await agreementHelp.locator('summary').click();
    await expect(agreementHelp.locator('.help-body')).toHaveText(battleWord('hth_agreement', 'help'));
    await page.waitForTimeout(STAYS_OPEN_MS);
    await expect(agreementHelp.locator('.help-body')).toBeVisible();

    // The Game Master marks a pair from another tab, and this page's next
    // turn brings the panel's new record: it is drawn again in place, and
    // the help the reader opened stays open (tarmar-studio #335).
    const words = rulingWords().hth_agreement;
    const other = await page.context().newPage();
    await other.goto(page.url());
    await other.locator('#battle-hth-agreement')
        .getByRole('button', { name: words.mark_pair }).click();
    await expect(other.locator('#battle-hth-agreement .agreement-pair')).toHaveCount(1);
    await other.close();
    await advanceTurn(page);
    await expect(page.locator('#battle-hth-agreement .agreement-pair')).toHaveCount(1);
    await expect(agreementHelp).toHaveAttribute('open', '');
    await expect(agreementHelp.locator('.help-body')).toBeVisible();

    await agreementHelp.locator('summary').click();
    await expect(agreementHelp.locator('.help-body')).toBeHidden();
});
