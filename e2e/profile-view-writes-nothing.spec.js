/**
 * Opening a profile writes nothing to the account (issue #238).
 *
 * The profile's preferred-contact script used to save, as the page loaded,
 * the one contact method of an account that had only one, so an Admin who
 * only looked at an account changed it and left an audit line. The account
 * here is stored unsettled (one method, no choice), the shape the old script
 * corrected on load: opened by its holder and by an Admin, the page shows the
 * one method as the choice and sends no save. The second test edits contact
 * fields on a settled account and checks the choice still shows and saves.
 *
 * The script also posted the preference as a contact field was typed into,
 * which the server, settling it on the field's save, stored otherwise under
 * an audit line naming it. It posts nothing now; the preference is posted
 * only when it is picked, and a pick of a method not filled in on the server
 * is refused (the third test, an Admin on an account with no methods).
 */

const {
    test, expect, loginAs, logout, TEST_ADMIN, untilAnswered, requestSavingField, POSTS,
} = require('./fixtures');
const { uniqueStamp } = require('./unique-name');
const { readDjangoShell, runDjangoShell } = require('./django');

const PASSWORD = 'CopperLantern61-view';
const PHONE = '555-0100';
const PROFILE_PATH = '/tarmar/accounts/profile/';
const SELECT = '#id_preferred_contact';
// The fields the profile saves, and the methods a preference names.
const PREFERRED = 'preferred_contact';
const EMAIL_METHOD = 'email';
const PHONE_METHOD = 'phone';
const DISCORD_METHOD = 'discord';
/** A Discord name its validator refuses: two characters at least. */
const REFUSED_DISCORD = 'x';

/**
 * Make an account with only an email, or with no contact method at all, then
 * store its preferred contact as ``stored`` without settling it.
 * @param {string} username
 * @param {string} stored
 * @param {{withEmail?: boolean}} [options]
 * @returns {string} the account's pk
 */
function makeAccount(username, stored, { withEmail = true } = {}) {
    const email = withEmail ? `${username}@example.test` : '';
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
User = get_user_model()
account = User.objects.create_user(
    username=${JSON.stringify(username)},
    email=${JSON.stringify(email)},
    email_verified=${withEmail ? 'True' : 'False'},
    password=${JSON.stringify(PASSWORD)},
)
User.objects.filter(pk=account.pk).update(preferred_contact=${JSON.stringify(stored)})
print('ACCOUNT', account.pk)
`);
    const accountId = output.match(/^ACCOUNT (\d+)$/m)?.[1];
    expect(accountId, output).toBeTruthy();
    return accountId;
}

/**
 * What the database holds for the account's contact fields.
 * @param {string} username
 * @returns {{preferred: string, phone: string}}
 */
function storedContact(username) {
    const output = readDjangoShell(`
import json
from django.contrib.auth import get_user_model
account = get_user_model().objects.get(username=${JSON.stringify(username)})
print('STORED', json.dumps({'preferred': account.preferred_contact, 'phone': account.phone}))
`);
    const stored = output.match(/^STORED (.+)$/m)?.[1];
    expect(stored, output).toBeTruthy();
    return JSON.parse(stored);
}

function deleteAccount(username) {
    runDjangoShell(`
from django.contrib.auth import get_user_model
get_user_model().objects.filter(username=${JSON.stringify(username)}).delete()
`);
}

/**
 * Record the field each post to the profile's update path names, from now on.
 * @param {import('@playwright/test').Page} page
 * @returns {string[]} the fields, filled in as the posts go
 */
function recordFieldSaves(page) {
    const fields = [];
    page.on('request', (request) => {
        if (request.method() === 'POST' && new URL(request.url()).pathname.endsWith(POSTS.fieldSave)) {
            fields.push(request.postDataJSON().field);
        }
    });
    return fields;
}

/**
 * Open ``path`` and wait for the page to go quiet.
 * @param {import('@playwright/test').Page} page
 * @param {string} path
 */
async function openQuietly(page, path) {
    await page.goto(path);
    await page.waitForLoadState('networkidle');
}

/** The configured refusal of a preference naming an empty method. */
function preferenceRefusal() {
    const output = readDjangoShell(`
from accounts.wording import pages_words
print('REFUSAL', pages_words().profile.preference_not_filled_in)
`);
    const refusal = output.match(/^REFUSAL (.+)$/m)?.[1];
    expect(refusal, output).toBeTruthy();
    return refusal;
}

test('opening a one-method profile, as its holder and as an Admin, saves nothing', async ({ page }) => {
    const username = `e2e_pview_${uniqueStamp()}`;
    const accountId = makeAccount(username, '');
    try {
        await loginAs(page, { username, password: PASSWORD });
        const saves = recordFieldSaves(page);
        await openQuietly(page, PROFILE_PATH);
        await expect(page.locator(SELECT)).toHaveValue(EMAIL_METHOD);
        expect(saves).toEqual([]);
        expect(storedContact(username).preferred).toBe('');

        await logout(page);
        await loginAs(page, TEST_ADMIN);
        await openQuietly(page, `${PROFILE_PATH}${accountId}/`);
        await expect(page.locator(SELECT)).toHaveValue(EMAIL_METHOD);
        expect(saves).toEqual([]);
        expect(storedContact(username).preferred).toBe('');
    } finally {
        deleteAccount(username);
    }
});

test('the preferred contact still shows and saves as contact fields change', async ({ page }) => {
    const username = `e2e_pedit_${uniqueStamp()}`;
    makeAccount(username, EMAIL_METHOD);
    const select = page.locator(SELECT);
    const phone = page.locator('#id_phone');
    try {
        await loginAs(page, { username, password: PASSWORD });
        const saves = recordFieldSaves(page);
        await page.goto(PROFILE_PATH);
        await expect(select).toHaveValue(EMAIL_METHOD);
        await expect(select).toBeDisabled();

        // A second method: the choice is open and stays where it was.
        await phone.fill(PHONE);
        await untilAnswered(phone, POSTS.fieldSave, () => phone.blur(), {
            requestMatches: requestSavingField(PHONE_METHOD),
        });
        await expect(select).toBeEnabled();
        await expect(select).toHaveValue(EMAIL_METHOD);
        expect(storedContact(username)).toEqual({ preferred: EMAIL_METHOD, phone: PHONE });

        await untilAnswered(select, POSTS.fieldSave, () => select.selectOption(PHONE_METHOD), {
            requestMatches: requestSavingField(PREFERRED),
        });
        expect(storedContact(username).preferred).toBe(PHONE_METHOD);

        // Clearing the chosen method moves the choice to the one left on the
        // page; the server settles it when the cleared phone saves, and only
        // the phone is posted.
        await phone.fill('');
        await expect(select).toHaveValue(EMAIL_METHOD);
        await expect(select).toBeDisabled();
        await untilAnswered(phone, POSTS.fieldSave, () => phone.blur(), {
            requestMatches: requestSavingField(PHONE_METHOD),
        });
        expect(storedContact(username)).toEqual({ preferred: EMAIL_METHOD, phone: '' });
        expect(saves).toEqual([PHONE_METHOD, PREFERRED, PHONE_METHOD]);

        await page.reload();
        await expect(select).toHaveValue(EMAIL_METHOD);
    } finally {
        deleteAccount(username);
    }
});

test('an Admin typing the first method posts no preference, and a pick of an empty one is refused', async ({ page }) => {
    const username = `e2e_pfirst_${uniqueStamp()}`;
    const accountId = makeAccount(username, '', { withEmail: false });
    const refusal = preferenceRefusal();
    const select = page.locator(SELECT);
    const phone = page.locator('#id_phone');
    const discord = page.locator('#id_discord');
    try {
        await loginAs(page, TEST_ADMIN);
        const saves = recordFieldSaves(page);
        await page.goto(`${PROFILE_PATH}${accountId}/`);
        await expect(select).toHaveValue('');

        // Each keystroke moves the select; none posts the preference.
        await phone.pressSequentially(PHONE);
        await expect(select).toHaveValue(PHONE_METHOD);
        await untilAnswered(phone, POSTS.fieldSave, () => phone.blur(), {
            requestMatches: requestSavingField(PHONE_METHOD),
        });
        expect(saves).toEqual([PHONE_METHOD]);
        expect(storedContact(username)).toEqual({ preferred: PHONE_METHOD, phone: PHONE });

        // A Discord name the server refuses leaves Discord empty there, so
        // picking it is refused too, and the select goes back.
        await discord.fill(REFUSED_DISCORD);
        await untilAnswered(discord, POSTS.fieldSave, () => discord.blur(), {
            expectStatus: 400, requestMatches: requestSavingField(DISCORD_METHOD),
        });
        await untilAnswered(select, POSTS.fieldSave, () => select.selectOption(DISCORD_METHOD), {
            expectStatus: 400, requestMatches: requestSavingField(PREFERRED),
        });
        await expect(page.locator(`[data-field="${PREFERRED}"] .autosave-error`)).toHaveText(refusal);
        await expect(select).toHaveValue(PHONE_METHOD);
        expect(storedContact(username).preferred).toBe(PHONE_METHOD);
    } finally {
        deleteAccount(username);
    }
});
