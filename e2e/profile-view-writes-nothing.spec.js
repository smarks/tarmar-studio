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
 *
 * A pick waits for the contact saves before it (issue #241). The page sent
 * them side by side, so a player who typed a Discord name and picked Discord
 * at once could have the pick read before the name was saved, and refused.
 * The fourth test holds the Discord save back to make that happen on demand.
 * A refused contact save also tells the select, which used to go on offering
 * the method the server had just refused (the third test).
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
/** A Discord name its validator takes. */
const ACCEPTED_DISCORD = 'quick_picker';
/**
 * How long a held contact save waits for a pick that is not coming: a pick
 * sent without waiting for it is answered well inside this.
 */
const PICK_GRACE_MS = 2000;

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
 * Hold the page's save of ``field`` back from the server until the promise
 * ``release`` returns settles (it is called when that save is sent), and
 * record the order in which field saves are let through to the server.
 * @param {import('@playwright/test').Page} page
 * @param {string} field
 * @param {() => Promise<unknown>} release
 * @returns {Promise<string[]>} the fields, filled in as they are let through
 */
async function holdSaveOf(page, field, release) {
    const arrivals = [];
    await page.route(`**${POSTS.fieldSave}`, async (route) => {
        const saved = route.request().postDataJSON().field;
        if (saved === field) await release();
        arrivals.push(saved);
        await route.continue();
    });
    return arrivals;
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

        // A Discord name the server refuses, picked before its save is
        // answered. The pick waits for that save (#241); the refusal puts the
        // name back and takes Discord out of the select, which is left on the
        // one method filled in; the pick, sent after, is refused as well.
        let releaseDiscord;
        const discordReleased = new Promise((resolve) => { releaseDiscord = resolve; });
        const arrivals = await holdSaveOf(page, DISCORD_METHOD, () => discordReleased);
        await discord.fill(REFUSED_DISCORD);
        await expect(select).toBeEnabled();
        // holdSaveOf holds this save until releaseDiscord. The pick is sent
        // only once this save is answered, so the wait on the pick below
        // covers it; `arrivals` checks the order.
        // no answer awaited: the route is holding it back on purpose
        await discord.blur();
        await select.selectOption(DISCORD_METHOD);
        await untilAnswered(select, POSTS.fieldSave, async () => releaseDiscord(), {
            expectStatus: 400, requestMatches: requestSavingField(PREFERRED),
        });
        expect(arrivals).toEqual([DISCORD_METHOD, PREFERRED]);
        await expect(discord).toHaveValue('');
        await expect(page.locator(`[data-field="${DISCORD_METHOD}"] .autosave-error`)).toBeVisible();
        await expect(page.locator(`[data-field="${PREFERRED}"] .autosave-error`)).toHaveText(refusal);
        await expect(select).toHaveValue(PHONE_METHOD);
        await expect(select).toBeDisabled();
        await expect(select.locator(`option[value="${DISCORD_METHOD}"]`)).toHaveCSS('display', 'none');
        expect(storedContact(username).preferred).toBe(PHONE_METHOD);
    } finally {
        deleteAccount(username);
    }
});

test('a pick made just after typing its method waits for that save (#241)', async ({ page }) => {
    const username = `e2e_pquick_${uniqueStamp()}`;
    makeAccount(username, EMAIL_METHOD);
    const select = page.locator(SELECT);
    const discord = page.locator('#id_discord');
    try {
        await loginAs(page, { username, password: PASSWORD });
        await page.goto(PROFILE_PATH);
        await expect(select).toBeDisabled();

        // The Discord save is held until the pick has been answered, or for
        // PICK_GRACE_MS when the pick is waiting behind it. A pick sent
        // without waiting reaches the server first and is refused, since the
        // account has no Discord name yet.
        const pickAnswered = page.waitForResponse((response) => (
            new URL(response.url()).pathname.endsWith(POSTS.fieldSave)
            && requestSavingField(PREFERRED)(response.request())
        )).catch(() => {});
        const grace = () => new Promise((resolve) => setTimeout(resolve, PICK_GRACE_MS));
        const arrivals = await holdSaveOf(
            page, DISCORD_METHOD, () => Promise.race([pickAnswered, grace()]),
        );

        await discord.fill(ACCEPTED_DISCORD);
        await expect(select).toBeEnabled();
        // holdSaveOf holds this save until the pick is answered or the grace
        // runs out; the wait on the pick covers it.
        // no answer awaited: the route is holding it back on purpose
        await discord.blur();
        await untilAnswered(select, POSTS.fieldSave, () => select.selectOption(DISCORD_METHOD), {
            requestMatches: requestSavingField(PREFERRED),
        });

        expect(arrivals).toEqual([DISCORD_METHOD, PREFERRED]);
        await expect(page.locator(`[data-field="${PREFERRED}"]`)).toHaveClass(/saved/);
        await expect(page.locator(`[data-field="${PREFERRED}"] .autosave-error`)).toHaveCount(0);
        expect(storedContact(username).preferred).toBe(DISCORD_METHOD);
        await page.reload();
        await expect(select).toHaveValue(DISCORD_METHOD);
    } finally {
        deleteAccount(username);
    }
});
