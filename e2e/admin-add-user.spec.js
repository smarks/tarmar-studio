/**
 * Django's admin adds a whole account on one page.
 *
 * What only the running server proves: a superuser signed in at the admin's
 * own door opens the add page, finds the name, the address, its confirmation
 * and the three roles beside the username and password, with Player already
 * ticked, and one Save makes the account with all of it. The form's fields,
 * their rules and the address rule of issue #931 are pinned by the unit tests
 * (accounts/tests/test_admin_add_user.py); this spec drives the page once and
 * reads the account back.
 *
 * The admin's paths are the server's to name and are read from it
 * (django.urls.reverse), not retyped. Both accounts are this spec's own, named
 * for the worker and the repeat, and deleted in `finally`.
 */

const { test, expect, passGateOnCurrentPage, watchForCspViolations } = require('./fixtures');
const { readDjangoJson, runDjangoShell } = require('./django');
const { specAccount, deleteSpecAccountsScript } = require('./accounts');

const NEW_REAL_NAME = 'Wren Ashdown';
const NEW_PASSWORD = 'LanternBridge42x';

/**
 * The admin's sign-in, index and add-user paths, as the server declares them.
 * @returns {{loginPath: string, indexPath: string, addPath: string}}
 */
function adminPaths() {
    return readDjangoJson(`
import json
from django.urls import reverse
print('ADMIN_PATHS', json.dumps({
    'loginPath': reverse('admin:login'),
    'indexPath': reverse('admin:index'),
    'addPath': reverse('admin:accounts_user_add'),
}))
`, 'ADMIN_PATHS');
}

/** A superuser of this spec's own, so the admin's door can sign it in. */
function createSuperuser(account) {
    runDjangoShell(`
from django.contrib.auth import get_user_model
User = get_user_model()
User.objects.filter(username=${JSON.stringify(account.username)}).delete()
User.objects.create_superuser(${JSON.stringify(account.username)}, password=${JSON.stringify(account.password)})
`);
}

/** The added account as the database holds it, or null when there is none. */
function savedAccount(username) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
user = get_user_model().objects.filter(username=${JSON.stringify(username)}).first()
print('SAVED_ACCOUNT', json.dumps(user and {
    'realName': user.real_name,
    'email': user.email,
    'emailVerified': user.email_verified,
    'isPlayer': user.is_player,
    'isDm': user.is_dm,
    'isRoleAdmin': user.is_role_admin,
    'isStaff': user.is_staff,
    'passwordWorks': user.check_password(${JSON.stringify(NEW_PASSWORD)}),
}))
`, 'SAVED_ACCOUNT');
}

test('a superuser adds a whole account on the one add page', async ({ browser }, testInfo) => {
    const { loginPath, indexPath, addPath } = adminPaths();
    const keeper = specAccount('add-keeper', 'keeper-pass-12345', testInfo);
    const added = specAccount('added', NEW_PASSWORD, testInfo);
    const newEmail = `${added.username}@example.test`;
    createSuperuser(keeper);
    runDjangoShell(deleteSpecAccountsScript([added]));
    // A context of this spec's own, as in admin-login-limit.spec.js: the
    // shared `page` fixture's cookies are this worker's and best left alone.
    const context = await browser.newContext();
    try {
        const page = await context.newPage();
        const cspViolations = watchForCspViolations(page);
        await page.goto(loginPath);
        await passGateOnCurrentPage(page);
        await page.goto(loginPath);
        await page.fill('#login-form input[name="username"]', keeper.username);
        await page.fill('#login-form input[name="password"]', keeper.password);
        await page.click('#login-form input[type="submit"]');
        await page.waitForURL(url => url.pathname === indexPath);

        await page.goto(addPath);
        // Player starts ticked; the other roles and the confirmation do not.
        await expect(page.locator('#id_is_player')).toBeChecked();
        await expect(page.locator('#id_is_dm')).not.toBeChecked();
        await expect(page.locator('#id_is_role_admin')).not.toBeChecked();
        await expect(page.locator('#id_email_verified')).not.toBeChecked();

        await page.fill('#id_username', added.username);
        await page.fill('#id_password1', added.password);
        await page.fill('#id_password2', added.password);
        await page.fill('#id_real_name', NEW_REAL_NAME);
        await page.fill('#id_email', newEmail);
        await page.check('#id_is_dm');
        await page.click('input[name="_save"]');

        // Saved: Django's user admin lands on the new account's change page
        // with its success message, not on the add page with errors.
        await expect(page.locator('.messagelist .success')).toContainText(added.username);
        await expect(page.locator('.errornote')).toHaveCount(0);

        expect(savedAccount(added.username)).toEqual({
            realName: NEW_REAL_NAME,
            email: newEmail,
            // Typed but not ticked: unconfirmed (issue #931).
            emailVerified: false,
            isPlayer: true,
            isDm: true,
            isRoleAdmin: false,
            isStaff: false,
            passwordWorks: true,
        });
        expect(cspViolations).toEqual([]);
    } finally {
        runDjangoShell(deleteSpecAccountsScript([added, keeper]));
        await context.close();
    }
});
