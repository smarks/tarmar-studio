/**
 * The seeded test accounts, and the copy of each that a worker signs in as.
 *
 * Playwright runs every worker in its own process and sets
 * TEST_PARALLEL_INDEX there, 0..workers-1. Each worker gets its own copy of
 * each account, seeded by global-setup, because a Games Master turn started
 * by a first message has no session yet, and a page opened without one
 * resumes its user's newest such turn (issue #515). With one shared account
 * a page in one worker adopted the turn another worker had just started and
 * showed that test's characters (issue #620). Worker 0 keeps the plain
 * names, so a single-worker run, and every seeding script that names
 * `testuser` or `admin` through these constants, is unchanged.
 */

const { runDjangoShell, readDjangoJsonOnce } = require('./django');

const BASE_ACCOUNTS = {
    user: {
        username: 'testuser',
        password: 'testpass123',
        is_admin: false,
        is_dm: false,
    },
    admin: {
        username: 'admin',
        password: 'adminpass123',
        is_admin: true,
        is_dm: true,
    },
    // No roles and no seats: the spectator.
    watcher: {
        username: 'watcher',
        password: 'watchpass123',
        is_admin: false,
        is_dm: false,
    },
};

/**
 * The copy of `account` that the worker at `parallelIndex` signs in as.
 * @param {{username: string, password: string, is_admin: boolean, is_dm: boolean}} account
 * @param {number} parallelIndex
 */
function workerAccount(account, parallelIndex) {
    const username = parallelIndex === 0
        ? account.username
        : `${account.username}-w${parallelIndex}`;
    return { ...account, username };
}

/**
 * Every copy of `account` that a run with `workerCount` workers can sign in
 * as: what global-setup seeds and global-teardown removes.
 * @param {{username: string, password: string, is_admin: boolean, is_dm: boolean}} account
 * @param {number} workerCount
 */
function workerCopies(account, workerCount) {
    return Array.from(
        { length: workerCount },
        (_unused, parallelIndex) => workerAccount(account, parallelIndex)
    );
}

/**
 * Every account a run with `workerCount` workers can sign in as.
 * @param {number} workerCount
 */
function allWorkerAccounts(workerCount) {
    return Object.values(BASE_ACCOUNTS).flatMap(
        account => workerCopies(account, workerCount)
    );
}

/**
 * A spec's own account for one test, named for the worker and the repeat
 * (issue #889).
 *
 * A spec that signs in as an account of its own and resets it in a hook
 * cannot share that account between copies of itself: `--repeat-each` runs
 * the copies in parallel across workers, and one copy's reset deleted the
 * session another copy was mid-turn in. Only one test runs in a worker at a
 * time, so the worker and the repeat together name an account no running
 * copy shares.
 * @param {string} baseUsername - the spec's own name for the account.
 * @param {string} password
 * @param {{parallelIndex: number, repeatEachIndex: number}} testInfo
 * @returns {{username: string, password: string}}
 */
function specAccount(baseUsername, password, testInfo) {
    return {
        username: `${baseUsername}-w${testInfo.parallelIndex}r${testInfo.repeatEachIndex}`,
        password,
    };
}

/**
 * A player whose name is as long as an account's can be, with no space to
 * break at: what a page that prints the name must fit (issue #312). The
 * name is padded out to the username column's own length, which the server
 * declares; it cannot change under a running server, so it is read once a
 * worker (readDjangoJsonOnce, issue #319). Nothing is made here: a spec that
 * seeds the account with more in one shell makes it there, and
 * createLongNamedPlayer makes it alone.
 * @param {{parallelIndex: number, repeatEachIndex: number}} testInfo
 * @returns {{username: string, password: string}}
 */
function longNamedPlayer(testInfo) {
    const seed = specAccount('longname', 'longname-pass-312', testInfo);
    const { longest } = readDjangoJsonOnce(`
import json
from django.contrib.auth import get_user_model
print('USERNAME_LENGTH', json.dumps({'longest': get_user_model()._meta.get_field('username').max_length}))
`, 'USERNAME_LENGTH');
    return { username: seed.username.padEnd(longest, 'w'), password: seed.password };
}

/**
 * The long-named player (longNamedPlayer), made with its password. The
 * sign-up form takes fewer characters, so the account is made in the Django
 * shell. The caller deletes it (deleteSpecAccountsScript).
 * @param {{parallelIndex: number, repeatEachIndex: number}} testInfo
 * @returns {{username: string, password: string}}
 */
function createLongNamedPlayer(testInfo) {
    const player = longNamedPlayer(testInfo);
    runDjangoShell(specAccountsScript([player]));
    return player;
}

/**
 * The Django shell lines that make these spec accounts afresh: each made if
 * it is missing, its password set, and it made a Game Master or not, as its
 * ``dm`` says. The names and passwords reach Python as JSON literals.
 *
 * The loop leaves ``user`` at the last account; a spec that seeds more reads
 * each account back by username.
 * @param {{username: string, password: string, dm?: boolean}[]} accounts -
 *     ``dm``: make this one a Game Master; by default it is not
 * @returns {string}
 */
function specAccountsScript(accounts) {
    const rows = accounts
        .map((account) => `    (${JSON.stringify(account.username)}, ${JSON.stringify(account.password)}, ${account.dm ? 'True' : 'False'}),`)
        .join('\n');
    return `
from django.contrib.auth import get_user_model
for username, password, is_dm in [
${rows}
]:
    user, _created = get_user_model().objects.get_or_create(username=username)
    user.is_dm = is_dm
    user.set_password(password)
    user.save()
`;
}

/**
 * The Django shell lines that delete spec accounts and everything they own,
 * for a spec's afterAll. The names reach Python as JSON literals.
 * @param {{username: string}[]} accounts
 * @returns {string}
 */
function deleteSpecAccountsScript(accounts) {
    const usernames = JSON.stringify(accounts.map(account => account.username));
    return `
from django.contrib.auth import get_user_model
from battle.models import Battle
users = get_user_model().objects.filter(username__in=${usernames})
Battle.objects.filter(created_by__in=users).delete()
users.delete()
`;
}

module.exports = {
    BASE_ACCOUNTS,
    workerAccount,
    workerCopies,
    allWorkerAccounts,
    specAccount,
    longNamedPlayer,
    createLongNamedPlayer,
    specAccountsScript,
    deleteSpecAccountsScript,
};
