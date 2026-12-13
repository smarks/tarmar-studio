/**
 * The users list offers no Delete button a DM cannot use (issue #632).
 *
 * The endpoint used to accept a DM's deletion of a role admin, which on a site
 * with one Admin account left nobody who could grant the role back. The server
 * refuses that now; this spec is about the other half — the page rendering what
 * the server will accept, rather than a button that answers "Permission
 * denied" when pressed.
 *
 * The DM signed in here is seeded by the spec rather than taken from
 * accounts.js: the shared `admin` account holds both roles, and a DM *without*
 * the Admin role is exactly what this test needs. Its name carries the worker
 * index, like every other per-worker account, so parallel runs do not share it.
 *
 * origami-auth ranks the account written to (its may_manage_target): a DM
 * manages neither an Admin nor a superuser, and an Admin not a superuser. The
 * spec seeds a superuser too, and checks the list's buttons and the profile's
 * fields follow that rank: an outranking account's profile is shown
 * read-only, with no field that would save.
 */

const { test, expect, TEST_ADMIN, TEST_USER, loginAs } = require('./fixtures');
const { runDjangoShell } = require('./django');
const { specAccountsScript, deleteSpecAccountsScript } = require('./accounts');

const PARALLEL_INDEX = Number(process.env.TEST_PARALLEL_INDEX || 0);
const DM_ONLY = {
    username: `dmonly-w${PARALLEL_INDEX}`,
    password: 'dmonlypass123',
};
const SUPERUSER = {
    username: `superonly-w${PARALLEL_INDEX}`,
    password: 'superonlypass123',
};
/** The fields a profile saves as they change, each read-only when outranked. */
const CONTACT_INPUTS = ['#id_real_name', '#id_phone', '#id_discord'];
const PREFERRED_SELECT = '#id_preferred_contact';
const READ_ONLY_NOTE = '#profile-read-only';

/** The users-table row whose Username cell links to `username`. */
function rowFor(page, username) {
    return page.locator('.users-table tbody tr').filter({
        has: page.locator(`td.cell-name a:text-is("${username}")`),
    });
}

test.beforeAll(() => {
    runDjangoShell(`${deleteSpecAccountsScript([DM_ONLY])}${specAccountsScript([{ ...DM_ONLY, dm: true }])}
from django.contrib.auth import get_user_model
User = get_user_model()
dungeon_master = User.objects.get(username=${JSON.stringify(DM_ONLY.username)})
User.objects.filter(username=${JSON.stringify(SUPERUSER.username)}).delete()
superuser = User.objects.create_superuser(
    username=${JSON.stringify(SUPERUSER.username)},
    password=${JSON.stringify(SUPERUSER.password)},
)
superuser.is_role_admin = True
superuser.save()
print('seeded', dungeon_master.username, superuser.username)
`);
});

test.afterAll(() => {
    runDjangoShell(`
from django.contrib.auth import get_user_model
get_user_model().objects.filter(
    username__in=${JSON.stringify([DM_ONLY.username, SUPERUSER.username])},
).delete()
`);
});

test.describe('Users list delete buttons', () => {
    test('a DM is offered no Delete button on an Admin account', async ({ page }) => {
        await loginAs(page, DM_ONLY);
        await page.goto('/tarmar/accounts/users/');

        const adminRow = rowFor(page, TEST_ADMIN.username);
        await expect(adminRow).toHaveCount(1);
        await expect(adminRow.locator('.delete-btn-outline')).toHaveCount(0);

        // ...while an account with no Admin role still carries one, so the
        // absence above is the guard and not an empty page.
        const playerRow = rowFor(page, TEST_USER.username);
        await expect(playerRow).toHaveCount(1);
        await expect(playerRow.locator('.delete-btn-outline')).toHaveCount(1);
    });

    test('an Admin is offered the Delete button on every other account', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await page.goto('/tarmar/accounts/users/');

        const dmRow = rowFor(page, DM_ONLY.username);
        await expect(dmRow).toHaveCount(1);
        await expect(dmRow.locator('.delete-btn-outline')).toHaveCount(1);
    });

    test('an Admin is offered no Delete button on a superuser', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await page.goto('/tarmar/accounts/users/');

        const superuserRow = rowFor(page, SUPERUSER.username);
        await expect(superuserRow).toHaveCount(1);
        await expect(superuserRow.locator('.delete-btn-outline')).toHaveCount(0);
    });
});

test.describe('Profiles of an account that outranks the viewer', () => {
    /**
     * Open `username`'s profile from the users list.
     * @param {import('@playwright/test').Page} page
     * @param {string} username
     */
    async function openProfileFromList(page, username) {
        await page.goto('/tarmar/accounts/users/');
        await rowFor(page, username).locator('td.cell-name a').click();
        await expect(page.locator('h1')).toContainText(username);
    }

    /**
     * Expect the open profile to offer nothing to save.
     * @param {import('@playwright/test').Page} page
     */
    async function expectReadOnly(page) {
        await expect(page.locator(READ_ONLY_NOTE)).toBeVisible();
        for (const input of CONTACT_INPUTS) {
            await expect(page.locator(input)).not.toBeEditable();
        }
        await expect(page.locator(PREFERRED_SELECT)).toBeDisabled();
        await expect(page.locator('.autosave')).toHaveCount(0);
        await expect(page.locator('#id_is_role_admin')).toHaveCount(0);
        await expect(page.locator('#email-set-button')).toHaveCount(0);
    }

    test('a DM sees an Admin\'s profile read-only', async ({ page }) => {
        await loginAs(page, DM_ONLY);
        await openProfileFromList(page, TEST_ADMIN.username);
        await expectReadOnly(page);
    });

    test('an Admin sees a superuser\'s profile read-only, and a DM\'s editable', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await openProfileFromList(page, SUPERUSER.username);
        await expectReadOnly(page);

        // The same Admin on an account it outranks gets the fields to save,
        // so the read-only page above is the rank and not the page.
        await openProfileFromList(page, DM_ONLY.username);
        await expect(page.locator(READ_ONLY_NOTE)).toHaveCount(0);
        await expect(page.locator('#id_real_name')).toBeEditable();
        await expect(page.locator('#id_is_role_admin')).toHaveCount(1);
    });
});
