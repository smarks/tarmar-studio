/**
 * Shared test fixtures and helpers for Playwright E2E tests.
 */

const { GATE_PASSPHRASE, passGateOnCurrentPage } = require('./gate');
const { test: base, expect } = require('@playwright/test');
const { startCoverage, stopCoverage } = require('./coverage');
const { testTraces } = require('./traces');
const { BASE_ACCOUNTS, workerAccount } = require('./accounts');
const { readDjangoJson, readDjangoJsonOnce } = require('./django');
const {
    POSTS, isRequestTo, untilAnswered, untilAborted, untilLoadedAfter, requestSavingField, saveCell, advanceTurn, confirmTurn,
    pressAtAPersonsPace,
} = require('./answered');
const { battleWord } = require('./rulings');

// baseURL is 127.0.0.1; the classic arena is the same server under another
// name. Chromium resolves any *.localhost name to loopback with no DNS, so the
// second front door can be driven before its real hostname exists. Cookies
// are per-origin: a page moving there must pass the gate and sign in again.
const ARENA_ORIGIN = `http://melee.localhost:${process.env.E2E_PORT || '8000'}`;


// This worker's copy of each seeded account (issue #620; see accounts.js).
// Playwright sets TEST_PARALLEL_INDEX in every worker process; a spec that
// seeds rows for one of these users must name it through these constants.
const PARALLEL_INDEX = Number(process.env.TEST_PARALLEL_INDEX || 0);
const TEST_USER = workerAccount(BASE_ACCOUNTS.user, PARALLEL_INDEX);
const TEST_ADMIN = workerAccount(BASE_ACCOUNTS.admin, PARALLEL_INDEX);
// Seeded by global-setup with no roles and no seats: the spectator.
const TEST_WATCHER = workerAccount(BASE_ACCOUNTS.watcher, PARALLEL_INDEX);

/**
 * Submit the passphrase gate so subsequent requests are authenticated.
 * @param {import('@playwright/test').Page} page
 */
async function submitPassphrase(page) {
    await page.goto('/');
    await passGateOnCurrentPage(page);
}

/**
 * Extended test fixture with login helper and coverage collection.
 */
/**
 * The browser's report of a Content-Security-Policy violation, as Chromium
 * writes it to the console: "Refused to execute inline script because it
 * violates the following Content Security Policy directive ...". The suite
 * runs under the enforced policy (issue #178), so a source the policy misses
 * fails the test that loaded it instead of breaking a page in production.
 */
const CSP_VIOLATION_PATTERN = /Content Security Policy/;

/**
 * Collect the page's CSP violations as they are logged, to be asserted
 * empty when the test ends. Exported for a spec that opens a page of its own
 * (``browser.newContext()``), which the shared fixture does not see.
 * @param {import('@playwright/test').Page} page
 * @returns {string[]} the violations seen so far, filled in as they happen
 */
function watchForCspViolations(page) {
    const violations = [];
    page.on('console', (message) => {
        if (message.type() === 'error' && CSP_VIOLATION_PATTERN.test(message.text())) {
            violations.push(message.text());
        }
    });
    return violations;
}

const test = base.extend({
    // Every browser context a test opens for itself (`browser.newContext()`)
    // has its pages watched for policy violations as the shared page is,
    // so the Content-Security-Policy is held across the whole suite (issue
    // #178). The method is wrapped for the test's duration and restored.
    // Playwright opens the shared page's context through it too, so every
    // context a test uses is recorded here as well (issues #376, #393).
    contextsWatched: [async ({ browser }, use, testInfo) => {
        const violations = [];
        const traces = testTraces(testInfo);
        const newContext = browser.newContext.bind(browser);
        browser.newContext = async (...options) => {
            const context = await newContext(...options);
            await traces.record(context);
            context.on('page', (page) => {
                pressAtAPersonsPace(page);
                page.on('console', (message) => {
                    if (message.type() === 'error' && CSP_VIOLATION_PATTERN.test(message.text())) {
                        violations.push(message.text());
                    }
                });
            });
            return context;
        };
        try {
            await use(violations);
        } finally {
            browser.newContext = newContext;
            await traces.settle(violations.length > 0);
        }
        expect(violations, 'a page in a context the test opened violated its Content-Security-Policy').toEqual([]);
    }, { auto: true }],

    // Auto-collect coverage for all tests
    page: async ({ page }, use, testInfo) => {
        await startCoverage(page);
        const cspViolations = watchForCspViolations(page);
        // Pass through the passphrase gate once per test
        await submitPassphrase(page);
        await use(page);
        await stopCoverage(page, testInfo.title);
        expect(cspViolations, 'the page violated its Content-Security-Policy').toEqual([]);
    },

    // Authenticated page fixture
    authenticatedPage: async ({ page }, use) => {
        await loginAs(page, TEST_USER);
        await use(page);
    },

    // Admin authenticated page fixture
    adminPage: async ({ page }, use) => {
        await loginAs(page, TEST_ADMIN);
        await use(page);
    }
});

/**
 * Log in as a specific user.
 * @param {import('@playwright/test').Page} page
 * @param {{username: string, password: string}} user
 * @param {{origin?: string}} [options] - sign in at another front door, e.g.
 *     ARENA_ORIGIN. Empty means the default baseURL.
 */
async function loginAs(page, user, { origin = '' } = {}) {
    await page.goto(`${origin}/tarmar/accounts/login/`);
    await page.fill('input[name="username"]', user.username);
    await page.fill('input[name="password"]', user.password);
    await page.click('button[type="submit"]');
    // Wait for redirect to complete
    await page.waitForURL(url => !url.pathname.includes('/login'));
}

/**
 * Log out the current user.
 * @param {import('@playwright/test').Page} page
 */
async function logout(page) {
    // Open menu first
    await page.click('#menuToggle');
    // Logging out is a POST, so the menu's control is a button that submits
    // the hidden logout form — there is no logout anchor to click.
    await page.click('.menu button[form="logout-form"]');
    // The form only renders for a signed-in user, so its absence is the
    // signal that the POST landed and the new page has rendered.
    await page.locator('#logout-form').waitFor({ state: 'detached' });
}

/**
 * Give an account characters with a history -- years, skills, gear -- in one
 * Django shell, and return their ids in the order given, opening none.
 *
 * Specs used to bring such a character in through the list page's import
 * form. A player's import now keeps only what a player sets on the sheet
 * (issue #744), so a player cannot import one; this writes each file's fields
 * as they stand, through the importer's own validation and the one create
 * path, for the account the spec plays as. One shell seeds them all: a shell
 * blocks the worker for about a second on a quiet machine and for four to
 * nine under heavy load, and a spec that seeded one at a time spent its
 * timeout on them (issue #319).
 *
 * ``freshAllowances`` names accounts whose rate windows the same shell
 * closes, every bucket counted against them, so a spec that posts to a
 * limited endpoint as the worker's shared accounts is not refused for what
 * the tests before it on the worker spent (issue #319: copies of one spec run
 * back to back under ``--repeat-each``).
 * @param {{username: string}} account
 * @param {object[]} payloads - tarmar-character export documents.
 * @param {{freshAllowances?: {username: string}[]}} [options]
 * @returns {number[]} The new characters' ids.
 */
function seedCharactersFromExport(account, payloads, { freshAllowances = [] } = {}) {
    return seedCharactersFromExportAndRead(account, payloads, { freshAllowances })
        .map(({ characterId }) => characterId);
}

/**
 * As ``seedCharactersFromExport``, and read a value from each character as
 * stored, in the same shell (issue #462): a spec that needs the server's word
 * on what it seeded pays one shell's boot inside its time budget, not two.
 * @param {{username: string}} account
 * @param {object[]} payloads - tarmar-character export documents.
 * @param {{freshAllowances?: {username: string}[], prelude?: string,
 *   readFrom?: string}} [options] - ``freshAllowances`` as for
 *   ``seedCharactersFromExport``; ``prelude`` is Python run once before the
 *   seeding (imports, definitions), and ``readFrom`` a Python expression of
 *   ``character``, the stored character, whose JSON is the value read
 * @returns {{characterId: number, value: *}[]} each new character's id and
 *   value, in the order given
 */
function seedCharactersFromExportAndRead(account, payloads, {
    freshAllowances = [], prelude = '', readFrom = 'None',
} = {}) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from characters import services
from characters.import_service import validate_import_payload
from characters.models import Character
from common.decorators import signed_in_rate_limit_key
from common.models import RateLimitCounter
${prelude}
User = get_user_model()
for fresh in User.objects.filter(username__in=json.loads(${JSON.stringify(JSON.stringify(freshAllowances.map((fresh) => fresh.username)))})):
    # The server's own spelling of the account's keys, split around the bucket.
    before, after = signed_in_rate_limit_key("\\0", fresh.pk).split("\\0")
    RateLimitCounter.objects.filter(key__startswith=before, key__endswith=after).delete()
user = User.objects.get(username=${JSON.stringify(account.username)})
seeded = []
for payload in json.loads(${JSON.stringify(JSON.stringify(payloads))}):
    # The shell's traceback names only "<string>"; say whose seed failed.
    try:
        imported = validate_import_payload(payload)
        created = services.create_character(user, imported.name, imported.fields)
        character = Character.objects.get(pk=created.pk)
        seeded.append({"id": character.pk, "value": ${readFrom}})
    except Exception as error:
        raise RuntimeError(f"seeding {payload['data'].get('name')!r} failed") from error
print("CHARACTERS " + json.dumps(seeded))
`, 'CHARACTERS').map(({ id, value }) => ({ characterId: id, value }));
}

/**
 * Give an account one character with a history and open its sheet
 * (seedCharactersFromExport).
 * @param {import('@playwright/test').Page} page
 * @param {{username: string}} account
 * @param {object} payload - A tarmar-character export document.
 * @returns {Promise<number>} The new character's id.
 */
async function seedCharacterFromExport(page, account, payload) {
    const [characterId] = seedCharactersFromExport(account, [payload]);
    await page.goto(`/tarmar/characters/${characterId}/`);
    return characterId;
}

/**
 * Create a character via the UI, rolling 3d6 for the core attributes.
 * The creation page asks for the name (issue #786); this gives it one.
 * @param {import('@playwright/test').Page} page
 * @param {string} [characterName] - The name typed on the roll card.
 */
async function createCharacter(page, characterName = 'E2E Hero') {
    await page.goto('/tarmar/characters/');
    await page.click('a:has-text("Create New Character")');
    await page.waitForURL('**/characters/create/');
    // The roll card asks for the name (issue #786); a player must give one.
    await page.fill('#roll-name', characterName);
    await page.click('button:has-text("Roll a New Character")');
    // Wait for character to be created and redirected
    await page.waitForURL(/\/characters\/\d+\//);
}

/**
 * Create a character on this page's account and rename it, so a test can find
 * it by an unmistakable name later. Ends on the character editor.
 * @param {import('@playwright/test').Page} page
 * @param {string} characterName
 */
async function createNamedCharacter(page, characterName) {
    await createCharacter(page);
    await page.fill('#id_name', characterName);
    await untilAnswered(page, POSTS.fieldSave, () => page.locator('#id_name').blur());
    await expect(page.locator('.name-field')).toHaveClass(/saved/);
}

// The archetype cycle as the setup page's fighter buttons offer it, in the
// same order generation cycles through, so a plain numeric `fighters` count
// reproduces the old create form's round-robin roster exactly.
const SETUP_ARCHETYPES = [
    'armoured fighter',
    'unarmoured duelist',
    'brawler',
    'archer',
    'wizard',
    'fighter-mage',
];

/**
 * Create a battle by driving the staged setup flow (#270/#271); ends on the
 * battle detail page (lobby or arena).
 *
 * @param {import('@playwright/test').Page} page - a DM's page
 * @param {object} options
 * @param {string} options.name - battle name (required)
 * @param {string|number} [options.seed] - deterministic seed
 * @param {number|string[]} [options.fighters] - generated fighters: an array
 *     of archetype names for per-slot control, or a count that draws the
 *     archetype cycle round-robin like the old form's `count` did
 * @param {number} [options.playerSeats] - open seats to add
 * @param {string[]} [options.beasts] - catalog beast slugs
 * @param {string} [options.rulesProfile] - e.g. 'classic-melee'
 * @param {string[]} [options.characterNames] - saved characters to seat,
 *     matched by their visible names on the setup page's shelf
 * @param {boolean} [options.autoStart]
 * @param {string} [options.origin] - drive the flow at another front door,
 *     e.g. 'http://melee.localhost:8000'. Empty means the default baseURL.
 *     Cookies are per-origin, so the caller passes a page already gated and
 *     signed in *there*.
 */
/**
 * The row for ``battleName`` on the battle list, turning pages until it is
 * there (#795). The list is paged at 50, newest first, and a full run makes
 * battles on every worker, so a battle a spec made a moment ago is not
 * certain to be on page 1. Starts from ``listUrl`` (a filter such as
 * ``?show=deleted`` keeps across pages) and returns the row locator; when no
 * page has the row it returns the last page's empty locator, so the
 * caller's own expectation fails naming the battle. The pages are read one
 * after another, not at once: a battle another worker deletes (or makes)
 * meanwhile shifts every later row by one, so a row can move across the
 * page boundary between reads and be missed.
 *
 * A row found is the only one of that name: a second context that opens the
 * battle from here (a player joining a lobby) must land on the battle this
 * spec made. Two workers' battles of one name once sent both players to the
 * same seat, and the failures read as lobby timeouts (issues #141, #143).
 * Only the page where the first match turns up is checked, so two such
 * battles either side of a page boundary would pass: the names being unique
 * since #141 is the fix, and this check is the safety net.
 */
async function battleRowOnList(page, battleName, listUrl = '/tarmar/battles/') {
    await page.goto(listUrl);
    const row = page.locator('tbody tr', { hasText: battleName });
    for (;;) {
        if (await row.count() > 0) {
            await expect(row, `one battle on the list is named "${battleName}"`).toHaveCount(1);
            return row;
        }
        const next = page.locator('.pagination a[rel="next"]');
        if (await next.count() === 0) { return row; }
        await Promise.all([page.waitForNavigation(), next.click()]);
    }
}

/**
 * Who may play a setup roster line (#337), as battle.control declares the
 * values the setup posts: ``{ai, runner, owner}``. Read once per worker.
 * @returns {{ai: string, runner: string, owner: string, key: string}}
 */
function linePlayers() {
    return readDjangoJsonOnce(`
import json
from battle import control
print('PLAYS ' + json.dumps({
    'ai': control.PLAYS_AI,
    'runner': control.PLAYS_RUNNER,
    'owner': control.PLAYS_OWNER,
    'key': control.PLAYS_KEY,
}))
`, 'PLAYS');
}

/**
 * Choose who plays one roster line from its "Played by" menu, as a player
 * would (#338), and wait for the page's autosave to mark it kept. A menu
 * already showing ``plays`` is left as it is: the autosave sends only a
 * change, so there is no save to wait for.
 * @param {import('@playwright/test').Page} page - on the draft's setup page
 * @param {number} index - the line's roster position
 * @param {string} plays - one of linePlayers()'s values
 */
async function chooseLinePlayer(page, index, plays) {
    const field = page.locator(`[data-field="${linePlayers().key}-${index}"]`);
    const menu = field.locator('select');
    if (await menu.inputValue() === plays) {
        return;
    }
    await menu.selectOption(plays);
    await expect(field).toHaveClass(/\bsaved\b/);
    await expect(menu).toHaveValue(plays);
}

async function createBattleViaSetup(page, options) {
    const {
        name,
        seed,
        fighters = 0,
        playerSeats = 0,
        beasts = [],
        rulesProfile = '',
        characterNames = [],
        autoStart = false,
        controlMode = '',
        linePlays = [],
        origin = '',
    } = options;
    await page.goto(`${origin}/tarmar/battles/`);
    await page.click('.battle-list-masthead button[type="submit"]');
    await page.waitForURL(/\/tarmar\/battles\/setup\/\d+\/$/);

    const archetypes = Array.isArray(fighters)
        ? fighters
        : Array.from(
            { length: fighters },
            (_unused, index) => SETUP_ARCHETYPES[index % SETUP_ARCHETYPES.length]
        );
    for (const archetype of archetypes) {
        await page.click(
            `.setup-fighter-grid form:has(input[value="${archetype}"]) button`
        );
        await page.waitForURL(/\/setup\/\d+\/$/);
    }
    for (const characterName of characterNames) {
        // Searched for: a manager's shelf offers every worker's characters.
        await searchPicker(page, '#character-filter', characterName);
        await page.click(
            `.setup-character:has-text(${JSON.stringify(characterName)}) button:has-text(${JSON.stringify(battleWord('battle_setup', 'add_character'))})`
        );
        await page.waitForURL(/\/setup\/\d+\/$/);
    }
    for (const slug of beasts) {
        const beastForm = page.locator('.setup-beast-form').first();
        await beastForm.locator('select[name="slug"]').selectOption(slug);
        await beastForm.locator('button').click();
        await page.waitForURL(/\/setup\/\d+\/$/);
    }
    for (let seat = 0; seat < playerSeats; seat += 1) {
        await page.click(`button:has-text(${JSON.stringify(battleWord('battle_setup', 'add_open_place'))})`);
        await page.waitForURL(/\/setup\/\d+\/$/);
    }

    await page.fill('input[name="name"]', name);
    if (seed !== undefined) {
        await page.fill('input[name="seed"]', String(seed));
    }
    if (rulesProfile) {
        await page.selectOption('select[name="rules_profile"]', rulesProfile);
    }
    // Who plays each line (#337): 'manual' hands every fighter and beast to
    // whoever runs the battle, a saved character keeping its default (its
    // owner, when the maker owns it or is a Game Master); 'automatic' gives
    // every line to the AI; '' keeps every line's default.
    if (controlMode) {
        const players = linePlayers();
        const characterLines = new Set(
            characterNames.map((_name, index) => archetypes.length + index)
        );
        const lines = archetypes.length + characterNames.length + beasts.length;
        for (let index = 0; index < lines; index += 1) {
            if (controlMode === 'automatic') {
                await chooseLinePlayer(page, index, players.ai);
            } else if (!characterLines.has(index)) {
                await chooseLinePlayer(page, index, players.runner);
            }
        }
    }
    // Or one line at a time (#339): linePlays[index] is who plays roster
    // line index, one of linePlayers()'s values; a line it leaves out keeps
    // the choice above.
    for (const [index, plays] of linePlays.entries()) {
        if (plays) {
            await chooseLinePlayer(page, index, plays);
        }
    }
    if (autoStart) {
        await page.check('input[name="auto_start"]');
    }
    await page.click('.setup-begin');
    await page.waitForURL(/\/tarmar\/battles\/\d+\/$/);
}

/**
 * POST JSON requests, in order, as this worker's Game Master, from one
 * context of its own signed in once, and return each one's {status, data}.
 * For seeding what only a Game Master may give -- coin, mana, a free item, a
 * school -- without a player importing it (the #757 review: a player's
 * import is not a way to grant anything). One sign-in for them all: a fresh
 * context and sign-in per request cost a spec its timeout under load (issue
 * #319).
 * @param {import('@playwright/test').Browser} browser
 * @param {{path: string, body: object}[]} requests - e.g. a path of
 *     `/tarmar/characters/7/coin/`
 * @returns {Promise<{status: number, data: object}[]>}
 */
async function postAllAsGameMaster(browser, requests) {
    const context = await browser.newContext();
    try {
        const gmPage = await context.newPage();
        await submitPassphrase(gmPage);
        await loginAs(gmPage, TEST_ADMIN);
        const answers = [];
        for (const { path, body } of requests) {
            answers.push(await gmPage.evaluate(async ({ url, payload }) => {
                // The CSRF cookie is HttpOnly; base.html's meta tag carries it.
                const token = document.querySelector('meta[name="csrf-token"]').content;
                const response = await fetch(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
                    body: JSON.stringify(payload),
                });
                return { status: response.status, data: await response.json() };
            }, { url: path, payload: body }));
        }
        return answers;
    } finally {
        await context.close();
    }
}

/**
 * POST one JSON request as this worker's Game Master (postAllAsGameMaster).
 * @param {import('@playwright/test').Browser} browser
 * @param {string} path - e.g. `/tarmar/characters/7/coin/`
 * @param {object} body
 * @returns {Promise<{status: number, data: object}>}
 */
async function postAsGameMaster(browser, path, body) {
    const [answer] = await postAllAsGameMaster(browser, [{ path, body }]);
    return answer;
}

/**
 * The character id in the current page's /characters/<id>/ URL.
 * @param {import('@playwright/test').Page} page
 * @returns {number}
 */
function characterIdFromUrl(page) {
    return Number(page.url().match(/\/characters\/(\d+)\//)[1]);
}

/**
 * The sheet's attack breakdown row whose label is ``label``, as its value
 * text.
 * @param {import('@playwright/test').Page} page
 * @param {string} label
 * @returns {import('@playwright/test').Locator}
 */
function breakdownValue(page, label) {
    return page
        .locator(`#attack-breakdown li:has(.attack-label:text-is("${label}")) .attack-value`)
        .first();
}

/**
 * Type into a searchable picker (issue #864) and wait for the server's
 * answer to land, so what the spec does next acts on the rows that match
 * rather than on the page the search is about to replace.
 * @param {import('@playwright/test').Page} page
 * @param {string} searchSelector - the picker's search box
 * @param {string} text - what to search for
 */
async function searchPicker(page, searchSelector, text) {
    const box = page.locator(searchSelector);
    await box.fill(text);
    const picker = page.locator('[data-picker]', { has: box });
    await expect(picker.locator('[data-picker-status]')).toContainText(`\u201c${text}\u201d`);
}

/**
 * Choose a character in the GM panel's attach picker by name: search for it,
 * then select it, as a reader with more characters than one page would.
 * @param {import('@playwright/test').Page} page
 * @param {string} name
 */
async function chooseToAttach(page, name) {
    await searchPicker(page, '#gm-attach-picker-search', name);
    await page.selectOption('#gm-character-select', { label: name });
}

/** The canon name the "World:" line prints when no TARMAR_CANON_DIR is set. */
const DEFAULT_CANON = 'default canon';

/**
 * The loaded canon's name, as the page in hand prints it on its "World:"
 * line (the GM chat and the reference pages carry one): "Tarmar canon" or
 * "default canon". A spec whose numbers belong to one canon reads it and
 * skips under the other rather than assuming which one the server runs.
 * @param {import('@playwright/test').Page} page - on a page with the line
 * @returns {Promise<string>}
 */
async function loadedCanon(page) {
    const line = await page.locator('.canon-line').textContent();
    return line.replace('World:', '').trim();
}

/**
 * Text made safe to put inside a regular expression: every character that
 * means something to a pattern is escaped, so a name with a parenthesis or
 * a dot matches itself and nothing else.
 * @param {string} text
 * @returns {string}
 */
function escaped(text) {
    return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * Whether the page scrolls sideways: a phone-width page must not. The one
 * page-level check of it; a spec does not measure the page's width itself.
 *
 * The page is measured against the root's clientWidth, the width it has for
 * content: where a browser draws a vertical scrollbar that takes room, that
 * is narrower than window.innerWidth, and a page overflowing by less than
 * the scrollbar would pass against innerWidth. The suite's headless Chromium
 * draws no such scrollbar, so the two read alike there; a headed run does.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<boolean>}
 */
function scrollsSideways(page) {
    return page.evaluate(
        () => document.documentElement.scrollWidth > document.documentElement.clientWidth
    );
}

module.exports = {
    DEFAULT_CANON,
    SETUP_ARCHETYPES,
    scrollsSideways,
    escaped,
    loadedCanon,
    ARENA_ORIGIN,
    battleRowOnList,
    GATE_PASSPHRASE,
    passGateOnCurrentPage,
    test,
    expect,
    TEST_USER,
    TEST_ADMIN,
    TEST_WATCHER,
    loginAs,
    logout,
    createCharacter,
    createNamedCharacter,
    POSTS,
    isRequestTo,
    untilAnswered,
    untilAborted,
    untilLoadedAfter,
    requestSavingField,
    saveCell,
    advanceTurn,
    confirmTurn,
    createBattleViaSetup,
    chooseLinePlayer,
    linePlayers,
    seedCharactersFromExport,
    seedCharactersFromExportAndRead,
    seedCharacterFromExport,
    submitPassphrase,
    postAllAsGameMaster,
    postAsGameMaster,
    characterIdFromUrl,
    breakdownValue,
    searchPicker,
    chooseToAttach,
    watchForCspViolations,
};
