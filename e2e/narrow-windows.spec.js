/**
 * No page scrolls sideways on a narrow window, at the default text size or
 * at twice it (issue #377, and the sweep that went with #253).
 *
 * Large browser text ran the header off the side of a narrow window: the
 * role badges would not wrap, the site's name would not either, and every
 * breakpoint was in pixels, so a window too narrow for the text kept the
 * desktop layout. The sweep found the same at twice the text on the
 * reference pages, the home page's guide, the journal, the character list,
 * the bestiary, the character sheet and the error pages, and the bestiary's
 * cards ran past a 320px window even at the default size, as the sheet's
 * tables did a window a little wider than a phone.
 *
 * Each page is opened in a browser whose own text size is set
 * (e2e/large-text.js) and measured at every width the sweep measured.
 * The battle page is measured at the narrowest of them, for a seated player
 * and for the Game Master who runs it: its player menus ran 40px past a
 * 320px window at twice the text (#392). The expeditions are not here while
 * their dashboard is reworked.
 *
 * What a page lists depends on what the database holds, and the suite shares
 * one database, so a page measured after other specs have run can hold more
 * than one measured alone: CI found the sheet scrolling sideways at 32px text
 * because the Game Master had more sessions than one page of its session
 * picker, and the picker's pager did not wrap. So the content is seeded at
 * its worst before measuring, whatever ran first: a character whose name and
 * item are as long as the sheet allows and break nowhere, more of the Game
 * Master's characters and sessions than one page lists (so every pager is
 * drawn), and a party and a battle, each named the same way. The pages that
 * list them (the sheet and its session picker, the character list, the
 * journal) are then measured at their worst.
 */

const { test, expect, scrollsSideways, TEST_ADMIN } = require('./fixtures');
const { readDjangoJson, runDjangoShell } = require('./django');
const { DEFAULT_TEXT, DOUBLE_TEXT, launchWithTextSize } = require('./large-text');
const { uniqueName, uniqueStamp } = require('./unique-name');
const { openTheWizardsStage } = require('./wizard-stage');

/**
 * The widths each text size is measured at: the phone widths, the edges of
 * the layouts' breakpoints, and a window just past the phone rule, where the
 * character sheet's tables got their full-size inputs back and ran past it.
 */
const SIZES = [
    { textSize: DEFAULT_TEXT, widths: [320, 500] },
    { textSize: DOUBLE_TEXT, widths: [320, 360, 390, 480, 600, 640, 641, 768, 1000] },
];
const WINDOW_HEIGHT = 800;

/** Stands for the character sheet the test seeds (seedTheWorstCase), in PAGES. */
const SHEET = 'the character sheet';

/**
 * One page of each kind the sweep found too wide, and every list of the
 * records seedTheWorstCase makes, read by a Game Master.
 */
const PAGES = [
    '/tarmar/about/',
    '/tarmar/',
    '/tarmar/journal/',
    '/tarmar/characters/',
    '/tarmar/gm/bestiary/',
    '/tarmar/reference/',
    '/tarmar/reference/public-rules/characters/attributes/',
    '/tarmar/reference/search/?q=tarmar',
    // An error page: the address answers GET with "method not allowed".
    '/tarmar/characters/import/',
    SHEET,
    // The parties, the battles, and the sessions with the AI-Game Master.
    '/tarmar/parties/',
    '/tarmar/battles/',
    '/tarmar/gm/',
];
/** And the pages a visitor sees, whose header has no name or badges. */
const VISITOR_PAGES = ['/tarmar/', '/tarmar/accounts/login/', '/tarmar/reference/'];

/**
 * Seed the Game Master's content at its worst for a narrow window (see the
 * file's comment): one character, rolled as the create page rolls one, with
 * a name and an item as long as the server allows, unbroken; one more
 * character and one more session than a page lists, so every list draws its
 * pager; and a party and a battle, which the journal lists newest first. Every name is as long as the server allows and unbroken; the
 * lengths are the server's own.
 * @param {string} stamp - unbroken, unique to this run; every name starts with it
 * @returns {number} the worst-case character's id
 */
function seedTheWorstCase(stamp) {
    return readDjangoJson(`
import json
from datetime import UTC, datetime
from django.contrib.auth import get_user_model
from battle.models import Battle
from characters.constants import MAX_CHARACTER_NAME_LENGTH, MAX_EQUIPMENT_NAME_LENGTH
from characters.dice import roll_all_character_stats
from characters.equipment import ITEM_CATEGORIES
from characters.models import Character
from characters.views.characters import _create_character_from_stats
from common.pagination import PAGE_SIZE
from gm.models import GMSession
from parties.models import Party
stamp = ${JSON.stringify(stamp)}
def unbroken(length):
    return (stamp * (length // len(stamp) + 1))[:length]
user = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
# Rolled as the create page's Roll button rolls one, then given a carried item.
character = _create_character_from_stats(
    user, roll_all_character_stats(), name=unbroken(MAX_CHARACTER_NAME_LENGTH), is_public=False
)
character.equipment = [
    {"name": unbroken(MAX_EQUIPMENT_NAME_LENGTH), "category": ITEM_CATEGORIES[0][0], "quantity": 1}
]
character.save(update_fields=["equipment"])
# Every Game Master's character list shows every character, newest first, so
# these are dated to the epoch: they make the list longer than a page without
# pushing another worker's new character off the first page.
filler = Character.objects.bulk_create(
    Character(user=user, name=unbroken(MAX_CHARACTER_NAME_LENGTH)) for _ in range(PAGE_SIZE)
)
Character.objects.filter(pk__in=[row.pk for row in filler]).update(
    created_at=datetime.fromtimestamp(0, tz=UTC)
)
session_name = unbroken(GMSession._meta.get_field("name").max_length)
GMSession.objects.bulk_create(GMSession(user=user, name=session_name) for _ in range(PAGE_SIZE + 1))
# The journal lists the newest of these too.
Party.objects.create(owner=user, name=unbroken(Party._meta.get_field("name").max_length))
Battle.objects.create(created_by=user, seed=1, name=unbroken(Battle._meta.get_field("name").max_length))
print("WORST", json.dumps(character.pk))
`, 'WORST');
}

/**
 * Delete what seedTheWorstCase made.
 * @param {string} stamp - as given to it
 */
function deleteTheWorstCase(stamp) {
    runDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from characters.models import Character
from gm.models import GMSession
from parties.models import Party
user = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
Character.objects.filter(user=user, name__startswith=${JSON.stringify(stamp)}).delete()
GMSession.objects.filter(user=user, name__startswith=${JSON.stringify(stamp)}).delete()
Party.objects.filter(owner=user, name__startswith=${JSON.stringify(stamp)}).delete()
Battle.objects.filter(created_by=user, name__startswith=${JSON.stringify(stamp)}).delete()
`);
}

/** The narrowest window measured, a small phone's. */
const NARROWEST = Math.min(...SIZES.flatMap(({ widths }) => widths));

/**
 * What runs past the window's right edge, deepest first, for the report.
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<string[]>} one line per element, its class and its right edge.
 */
const pastTheEdge = (page) => page.evaluate(() => Array
    .from(document.body.querySelectorAll('*'))
    .filter((node) => node.getBoundingClientRect().right > document.documentElement.clientWidth)
    .filter((node) => !Array.from(node.children)
        .some((child) => child.getBoundingClientRect().right > document.documentElement.clientWidth))
    .map((node) => `${node.tagName.toLowerCase()}.${node.className}: ${Math.round(node.getBoundingClientRect().right)}px`));

/**
 * Open each of ``paths`` and say at which widths it scrolls sideways.
 * @param {import('@playwright/test').Page} page
 * @param {string[]} paths
 * @param {number[]} widths
 * @returns {Promise<string[]>} one line per page and width that does.
 */
async function sidewaysAt(page, paths, widths) {
    const found = [];
    for (const path of paths) {
        await page.goto(path);
        for (const width of widths) {
            await page.setViewportSize({ width, height: WINDOW_HEIGHT });
            if (await scrollsSideways(page)) {
                found.push(`${path} at ${width}px: ${(await pastTheEdge(page)).join('; ')}`);
            }
        }
    }
    return found;
}

test.describe('Narrow windows', () => {
    for (const { textSize, widths } of SIZES) {
        test(`no page scrolls sideways with ${textSize}px text`, async ({ adminPage, baseURL }) => {
            test.setTimeout(120000);
            const stamp = uniqueStamp();
            const signedIn = await adminPage.context().storageState();
            const visitor = {
                ...signedIn,
                cookies: signedIn.cookies.filter((cookie) => cookie.name !== 'sessionid'),
            };
            const browser = await launchWithTextSize(textSize);
            try {
                // Seeded inside the try, so a seed that fails part way is
                // still deleted.
                const sheet = `/tarmar/characters/${seedTheWorstCase(stamp)}/`;
                const found = [];
                for (const [state, paths] of [[signedIn, PAGES], [visitor, VISITOR_PAGES]]) {
                    const context = await browser.newContext({ storageState: state, baseURL });
                    const page = await context.newPage();
                    await page.goto('/tarmar/about/');
                    await expect(page.locator('html')).toHaveCSS('font-size', `${textSize}px`);
                    const resolved = paths.map((path) => (path === SHEET ? sheet : path));
                    found.push(...await sidewaysAt(page, resolved, widths));
                    await context.close();
                }
                expect(found).toEqual([]);
            } finally {
                // Delete first: a browser that fails to close must not
                // leave the seeded rows behind.
                try {
                    deleteTheWorstCase(stamp);
                } finally {
                    await browser.close();
                }
            }
        });
    }
});

test.describe('A narrow window on the battle page', () => {
    test(`it does not scroll sideways at ${NARROWEST}px with ${DOUBLE_TEXT}px text`, async ({ adminPage, browser, baseURL }) => {
        test.setTimeout(120000);
        const seated = await openTheWizardsStage(adminPage, browser, uniqueName('E2E Narrow battle'), {
            fighters: 2,
        });
        const battlePath = new URL(seated.url()).pathname;
        const large = await launchWithTextSize(DOUBLE_TEXT);
        try {
            const found = [];
            const viewport = { width: NARROWEST, height: WINDOW_HEIGHT };
            const measure = async (page, when) => {
                if (await scrollsSideways(page)) {
                    found.push(`${when}: ${(await pastTheEdge(page)).join('; ')}`);
                }
            };

            const player = await large.newContext({
                storageState: await seated.context().storageState(), baseURL, viewport,
            });
            const playerPage = await player.newPage();
            await playerPage.goto(battlePath);
            await expect(playerPage.locator('html')).toHaveCSS('font-size', `${DOUBLE_TEXT}px`);
            await expect(playerPage.locator('#battle-my-control')).toBeVisible();
            await measure(playerPage, 'the player, the menu closed');
            await playerPage.locator('#turn-panel .turn-option-cast').click();
            await measure(playerPage, 'the player, casting');

            const runner = await large.newContext({
                storageState: await adminPage.context().storageState(), baseURL, viewport,
            });
            const runnerPage = await runner.newPage();
            await runnerPage.goto(battlePath);
            await runnerPage.locator('.control-combatants-disclosure > summary').click();
            await expect(runnerPage.locator('.control-combatant').first()).toBeVisible();
            await measure(runnerPage, 'the Game Master, the players open');

            expect(found).toEqual([]);
        } finally {
            await large.close();
            await seated.context().close();
        }
    });
});
