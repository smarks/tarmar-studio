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

/**
 * Make an account with only an email, then store its preferred contact as
 * ``stored`` without settling it.
 * @param {string} username
 * @param {string} stored
 * @returns {string} the account's pk
 */
function makeAccount(username, stored) {
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
User = get_user_model()
account = User.objects.create_user(
    username=${JSON.stringify(username)},
    email=${JSON.stringify(`${username}@example.test`)},
    email_verified=True,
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
 * Open ``path`` and collect every post to the profile's update path until
 * the page has gone quiet.
 * @param {import('@playwright/test').Page} page
 * @param {string} path
 * @returns {Promise<string[]>} the bodies posted
 */
async function postsWhileOpening(page, path) {
    const posts = [];
    const watch = (request) => {
        if (request.method() === 'POST' && new URL(request.url()).pathname.endsWith(POSTS.fieldSave)) {
            posts.push(request.postData() || '');
        }
    };
    page.on('request', watch);
    try {
        await page.goto(path);
        await page.waitForLoadState('networkidle');
    } finally {
        page.off('request', watch);
    }
    return posts;
}

test('opening a one-method profile, as its holder and as an Admin, saves nothing', async ({ page }) => {
    const username = `e2e_pview_${uniqueStamp()}`;
    const accountId = makeAccount(username, '');
    try {
        await loginAs(page, { username, password: PASSWORD });
        expect(await postsWhileOpening(page, PROFILE_PATH)).toEqual([]);
        await expect(page.locator(SELECT)).toHaveValue(EMAIL_METHOD);
        expect(storedContact(username).preferred).toBe('');

        await logout(page);
        await loginAs(page, TEST_ADMIN);
        expect(await postsWhileOpening(page, `${PROFILE_PATH}${accountId}/`)).toEqual([]);
        await expect(page.locator(SELECT)).toHaveValue(EMAIL_METHOD);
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

        // Clearing the chosen method moves the choice to the one left, saved
        // as the typing changes it, and the cleared phone saves on leaving.
        await untilAnswered(phone, POSTS.fieldSave, () => phone.fill(''), {
            requestMatches: requestSavingField(PREFERRED),
        });
        await expect(select).toHaveValue(EMAIL_METHOD);
        await expect(select).toBeDisabled();
        await untilAnswered(phone, POSTS.fieldSave, () => phone.blur(), {
            requestMatches: requestSavingField(PHONE_METHOD),
        });
        expect(storedContact(username)).toEqual({ preferred: EMAIL_METHOD, phone: '' });

        await page.reload();
        await expect(select).toHaveValue(EMAIL_METHOD);
    } finally {
        deleteAccount(username);
    }
});
