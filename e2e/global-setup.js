/**
 * Playwright global setup - creates test users before E2E tests run.
 */

const { runDjangoCommand, runDjangoShell } = require('./django');
const { BASE_ACCOUNTS, workerCopies, allWorkerAccounts } = require('./accounts');

/**
 * @param {import('@playwright/test').FullConfig} config - its `workers` is
 *     the resolved count, so every worker finds its own copy of each account
 *     (issue #620).
 */
async function globalSetup(config) {
    // CI starts from a bare checkout with no dev database, so migrate before
    // touching any model.
    console.log('\n[E2E Setup] Applying migrations...');
    runDjangoCommand('migrate --noinput');

    console.log(`[E2E Setup] Creating test users for ${config.workers} worker(s)...`);

    for (const user of allWorkerAccounts(config.workers)) {
        const script = `
from django.contrib.auth import get_user_model
User = get_user_model()

# Delete if exists (clean slate)
User.objects.filter(username=${JSON.stringify(user.username)}).delete()

# Create user
u = User.objects.create_user(
    username=${JSON.stringify(user.username)},
    password=${JSON.stringify(user.password)},
)
u.is_role_admin = ${user.is_admin ? 'True' : 'False'}
u.is_dm = ${user.is_dm ? 'True' : 'False'}
u.save()
print('Created user:', u.username)
`;

        try {
            runDjangoShell(script);
        } catch (error) {
            console.error(`Failed to create user ${user.username}:`, error.message);
            throw error;
        }
    }

    console.log('[E2E Setup] Test users created successfully.');

    clearRateLimits();

    for (const owner of workerCopies(BASE_ACCOUNTS.user, config.workers)) {
        seedCharacters(owner.username);
    }

    seedBeasts();

    console.log('[E2E Setup] Setup complete.\n');
}

// Rate-limit counters live in the persistent dev database (RateLimitCounter
// rows and DatabaseCache entries), so they survive across runs. The login
// limiter's fixed 300s window outlives several back-to-back suite runs, and
// each run leaks one charge from auth.spec's deliberate wrong-password test —
// stack a few runs plus the parallel workers' in-flight charges and legitimate
// logins start drawing 429s. Each run starts from a clean slate instead, as
// each unit test's transaction rolls its own counters back. The cache still
// holds the counters of origami-common's rate_limit decorator: origami-auth's
// profile auto-save and account delete, and accounts.views'
// PROFILE_UPDATE_LIMIT, which shares their bucket (issue #320).
function clearRateLimits() {
    console.log('[E2E Setup] Clearing rate-limit counters...');

    const script = `
from django.core.cache import cache

from common.models import RateLimitCounter

deleted, _ = RateLimitCounter.objects.all().delete()
cache.clear()
print(f'Cleared {deleted} rate-limit counter(s) and the cache')
`;

    try {
        runDjangoShell(script);
    } catch (error) {
        console.error('Failed to clear rate limits:', error.message);
        throw error;
    }
}

// Seed two living characters for a worker's copy of `testuser`, which the GM
// specs pick by name ("Aldwin the Bold"), and assert the count so a seeding
// failure breaks the run loudly. Deleted rows are seeded by the specs that
// read them, under accounts of their own (issue #949).
function seedCharacters(ownerUsername) {
    console.log(`[E2E Setup] Seeding characters for ${ownerUsername}...`);

    const script = `
from django.contrib.auth import get_user_model
from characters.models import Character

User = get_user_model()
owner = User.objects.get(username=${JSON.stringify(ownerUsername)})
Character.objects.filter(user=owner).delete()  # clean slate

common = dict(
    strength=12, dexterity=12, intelligence=12, wisdom=12,
    constitution=12, charisma=12,
    appearance_roll='3', height_roll='3', weight_roll='3', fatigue_roll=7,
)
for character_name in ['Aldwin the Bold', 'Mira Quickhand']:
    Character.objects.create(user=owner, name=character_name, **common)

count = Character.objects.filter(user=owner).count()
assert count == 2, f'expected 2 seeded characters, got {count}'
print(f'Seeded {count} characters for {owner.username}')
`;

    try {
        runDjangoShell(script);
    } catch (error) {
        console.error('Failed to seed characters:', error.message);
        throw error;
    }
}

// Load the bestiary catalog and clear generated variants left by earlier
// runs, so the bestiary spec always starts from the canonical 239 beasts.
function seedBeasts() {
    console.log('[E2E Setup] Loading bestiary fixture...');

    const script = `
from bestiary.models import Beast
Beast.objects.filter(is_generated=True).delete()
`;

    try {
        runDjangoShell(script);
        runDjangoCommand('loaddata beasts');
    } catch (error) {
        console.error('Failed to seed beasts:', error.message);
        throw error;
    }
}

module.exports = globalSetup;
