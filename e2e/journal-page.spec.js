/**
 * The journal with the player's characters first (issue #312).
 *
 * A player's own page: their characters lead, each on a card, with a button
 * beside the heading that creates another; under them their sessions, the
 * parties they formed or their characters are in, and their battles. The unit
 * tests (accounts/tests/test_journal_page.py) pin what the page lists, whose
 * parties the new box holds and what each part says. What only a browser
 * proves is how it sits on a screen: the button and the first card on a
 * phone's first screen; the cards and the boxes stacked on a phone and side
 * by side on a laptop; every link and button tall enough for a thumb; a name
 * of any length never pushing the page sideways; a player with no character
 * yet meeting one centred button on the first screen; and axe finding nothing.
 *
 * The page's newer words are configuration, so nothing here is found by its
 * text. Each test signs in as an account of its own, seeded with names this
 * file fixes, because how much fits on a screen must not turn on what another
 * spec left in a shared account.
 */

const { test, expect, loginAs, scrollsSideways } = require('./fixtures');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, LAPTOP_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const { specAccount, createLongNamedPlayer, deleteSpecAccountsScript } = require('./accounts');
const { runDjangoShell, readDjangoJson } = require('./django');
const { violations, describe } = require('./axe');

const JOURNAL_URL = '/tarmar/journal/';
const CREATE_URL = '/tarmar/characters/create/';

const LEAD = '.journal-lead';
const LEAD_HEADING = '#your-characters-heading';
const CREATE_BUTTON = '#journal-create-character';
const FIRST_CHARACTER_BUTTON = '#journal-first-character';
const CARDS = '.journal-character';
const CARD_NAME = '.journal-character-head a';
const BOXES = '.journal-part';
const PARTIES_BOX = '#journal-parties';
/** Everything in the journal a thumb may be asked to hit. */
const CONTROLS = '#journal a, #journal button';

/** What the seeded journal holds, oldest first; the page lists the newest first. */
const CHARACTER_NAMES = ['Sable of the Northern Marches', 'Wren'];
const PARTY_NAME = 'The Wagon Finders';
const SESSION_NAME = 'The missing wagon';
const BATTLE_NAME = 'Bridge at dusk';

/**
 * Give `account` a journal: two characters, a party holding both, a session
 * and a battle. The account is made if it is not there.
 * @param {{username: string, password: string}} account
 * @param {{characters?: boolean, longNames?: boolean}} [options] - characters
 *     false seeds the account alone; longNames pads every name out to the
 *     length of its column, with no space to break at.
 * @returns {{partyPath: string, characterNames: string[]}} the party's page
 *     ('' without characters), and the characters' names as they were saved,
 *     oldest first
 */
function seedJournal(account, { characters = true, longNames = false } = {}) {
    return readDjangoJson(`
import json
from django.contrib.auth import get_user_model
from django.urls import reverse
from battle.models import Battle
from characters.models import Character
from common.test_helpers import create_character
from gm.models import GMSession
from parties.models import Party, PartyMembership

def named(model, name):
    if not ${longNames ? 'True' : 'False'}:
        return name
    return name.replace(' ', '-').ljust(model._meta.get_field('name').max_length, 'w')

user, _created = get_user_model().objects.get_or_create(username=${JSON.stringify(account.username)})
user.set_password(${JSON.stringify(account.password)})
user.save()
party_path = ''
character_names = []
if ${characters ? 'True' : 'False'}:
    party = Party.objects.create(name=named(Party, ${JSON.stringify(PARTY_NAME)}), owner=user)
    for name in ${JSON.stringify(CHARACTER_NAMES)}:
        character = create_character(user, name=named(Character, name))
        PartyMembership.objects.create(party=party, character=character, added_by=user)
        character_names.append(character.name)
    GMSession.objects.create(user=user, name=named(GMSession, ${JSON.stringify(SESSION_NAME)}))
    Battle.objects.create(name=named(Battle, ${JSON.stringify(BATTLE_NAME)}), seed=1, created_by=user)
    party_path = reverse('parties:detail', args=[party.pk])
print('JOURNAL', json.dumps({'partyPath': party_path, 'characterNames': character_names}))
`, 'JOURNAL');
}

/**
 * Run `body` signed in as an account of the test's own, and delete the
 * account and all it owns afterwards, pass or fail.
 * @param {import('@playwright/test').Page} page
 * @param {import('@playwright/test').TestInfo} testInfo
 * @param {{characters?: boolean}} options - as seedJournal takes them
 * @param {(journal: {partyPath: string, characterNames: string[]}) => Promise<void>} body
 */
async function withJournalOf(page, testInfo, options, body) {
    const account = specAccount('journal-keeper', 'journal-pass-312', testInfo);
    // A run that was killed may have left the account behind, journal and all.
    runDjangoShell(deleteSpecAccountsScript([account]));
    try {
        const journal = seedJournal(account, options);
        await loginAs(page, account);
        await body(journal);
    } finally {
        runDjangoShell(deleteSpecAccountsScript([account]));
    }
}

/**
 * Where an element is drawn.
 * @param {import('@playwright/test').Locator} element
 * @param {string} name - names the element in a failure
 */
async function boxOf(element, name) {
    const box = await element.boundingBox();
    expect(box, `${name} is not drawn`).not.toBeNull();
    return box;
}

/**
 * The element ends on the first screen.
 * @param {import('@playwright/test').Page} page - at the top of the journal
 * @param {string} selector
 * @param {string} state - names the state in a failure
 */
async function expectOnTheFirstScreen(page, selector, state) {
    const box = await boxOf(page.locator(selector).first(), `${state}: ${selector}`);
    expect(box.y, `${state}: ${selector} starts above the screen`).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height, `${state}: ${selector} runs below the first screen`)
        .toBeLessThanOrEqual(page.viewportSize().height);
}

/**
 * Each element starts under the one before it, at the same left edge.
 * @param {import('@playwright/test').Page} page
 * @param {string} selector
 * @param {string} state - names the state in a failure
 */
async function expectStacked(page, selector, state) {
    const boxes = [];
    for (const element of await page.locator(selector).all()) {
        boxes.push(await boxOf(element, `${state}: ${selector}`));
    }
    expect(boxes.length, `${state}: fewer than two of ${selector} to stack`).toBeGreaterThan(1);
    for (let place = 1; place < boxes.length; place += 1) {
        const above = boxes[place - 1];
        expect(boxes[place].x, `${state}: ${selector} ${place} is not under the one before`).toBe(above.x);
        expect(boxes[place].y, `${state}: ${selector} ${place} is not under the one before`)
            .toBeGreaterThanOrEqual(above.y + above.height);
    }
}

/**
 * Each element stands to the right of the one before it, on the same line.
 * @param {import('@playwright/test').Page} page
 * @param {string} selector
 */
async function expectSideBySide(page, selector) {
    const boxes = [];
    for (const element of await page.locator(selector).all()) {
        boxes.push(await boxOf(element, selector));
    }
    expect(boxes.length, `fewer than two of ${selector} to set side by side`).toBeGreaterThan(1);
    for (let place = 1; place < boxes.length; place += 1) {
        const before = boxes[place - 1];
        expect(boxes[place].y, `${selector} ${place} is not on the line of the one before`).toBe(before.y);
        expect(boxes[place].x, `${selector} ${place} is not to the right of the one before`)
            .toBeGreaterThanOrEqual(before.x + before.width);
    }
}

/**
 * Every link and button in the journal is tall enough for a thumb.
 * @param {import('@playwright/test').Page} page
 */
async function expectEveryControlTouchable(page) {
    const controls = await page.locator(CONTROLS).all();
    expect(controls.length).toBeGreaterThan(0);
    for (const control of controls) {
        await expectTouchTarget(control, `"${(await control.textContent()).trim()}"`);
    }
}

/**
 * Axe finds nothing on the page.
 * @param {import('@playwright/test').Page} page
 * @param {string} state - names the state in a failure
 */
async function expectNoViolations(page, state) {
    const found = await violations(page);
    expect(found, `${state}:\n${describe(found)}`).toEqual([]);
}

test.describe('the journal of a player with characters', () => {
    test('a phone\'s first screen holds the create button and the first card, above the boxes', async ({ page }, testInfo) => {
        await withJournalOf(page, testInfo, {}, async () => {
            await page.setViewportSize(PHONE_SCREEN);
            await page.goto(JOURNAL_URL);
            // The Play buttons are drawn by a script; the cards have their
            // full height once the first is there.
            await expect(page.locator(`${CARDS} .play-with-gm`).first()).toBeVisible();
            await expect(page.locator(CARDS)).toHaveCount(CHARACTER_NAMES.length);
            await expect(page.locator(CARD_NAME).first()).toHaveText(CHARACTER_NAMES.at(-1));

            await inEitherFont(page, async (font) => {
                const state = `a phone${font}`;
                await expectOnTheFirstScreen(page, CREATE_BUTTON, state);
                await expectOnTheFirstScreen(page, CARDS, state);
                expect(await scrollsSideways(page), `${state}: the journal scrolls sideways`).toBe(false);
                // The characters lead: their whole part ends before a box starts.
                const lead = await boxOf(page.locator(LEAD), `${state}: the characters`);
                const firstBox = await boxOf(page.locator(BOXES).first(), `${state}: the first box`);
                expect(lead.y + lead.height, `${state}: a box starts above the characters' end`)
                    .toBeLessThanOrEqual(firstBox.y);
                await expectStacked(page, CARDS, state);
                await expectStacked(page, BOXES, state);
            });
            await expectEveryControlTouchable(page);
            await expectNoViolations(page, 'the journal on a phone');
        });
    });

    test('on a small phone the cards and the boxes stack and nothing scrolls sideways', async ({ page }, testInfo) => {
        await withJournalOf(page, testInfo, {}, async () => {
            await page.setViewportSize(SMALL_PHONE_SCREEN);
            await page.goto(JOURNAL_URL);
            await expect(page.locator(`${CARDS} .play-with-gm`).first()).toBeVisible();

            await inEitherFont(page, async (font) => {
                const state = `a small phone${font}`;
                expect(await scrollsSideways(page), `${state}: the journal scrolls sideways`).toBe(false);
                await expectOnTheFirstScreen(page, CREATE_BUTTON, state);
                await expectStacked(page, CARDS, state);
                await expectStacked(page, BOXES, state);
            });
            await expectEveryControlTouchable(page);
        });
    });

    test('on a laptop the button stands beside the heading, and the cards and the boxes side by side', async ({ page }, testInfo) => {
        await withJournalOf(page, testInfo, {}, async () => {
            await page.setViewportSize(LAPTOP_SCREEN);
            await page.goto(JOURNAL_URL);
            await expect(page.locator(`${CARDS} .play-with-gm`).first()).toBeVisible();

            const heading = await boxOf(page.locator(LEAD_HEADING), 'the heading');
            const button = await boxOf(page.locator(CREATE_BUTTON), 'the create button');
            expect(button.x).toBeGreaterThanOrEqual(heading.x + heading.width);
            expect(button.y).toBeLessThan(heading.y + heading.height);
            expect(button.y + button.height).toBeGreaterThan(heading.y);
            await expectSideBySide(page, CARDS);
            await expectSideBySide(page, BOXES);
            // The characters have the page's whole width; the boxes share it.
            const lead = await boxOf(page.locator(LEAD), 'the characters');
            const boxes = await page.locator(BOXES).all();
            const firstBox = await boxOf(boxes[0], 'the first box');
            const lastBox = await boxOf(boxes.at(-1), 'the last box');
            expect(firstBox.x).toBe(lead.x);
            expect(lastBox.x + lastBox.width).toBeCloseTo(lead.x + lead.width, 0);
            expect(lead.y + lead.height).toBeLessThanOrEqual(firstBox.y);
            await expectOnTheFirstScreen(page, CREATE_BUTTON, 'a laptop');
            await expectOnTheFirstScreen(page, CARDS, 'a laptop');
            expect(await scrollsSideways(page)).toBe(false);
            await expectNoViolations(page, 'the journal on a laptop');
        });
    });

    test('the create button opens the creation page, and a party\'s line the party', async ({ page }, testInfo) => {
        await withJournalOf(page, testInfo, {}, async ({ partyPath }) => {
            await page.goto(JOURNAL_URL);
            const party = page.locator(`${PARTIES_BOX} a[href="${partyPath}"]`);
            await expect(party).toHaveText(PARTY_NAME);
            await party.click();
            await page.waitForURL(url => url.pathname === partyPath);
            await expect(page.locator('h1')).toHaveText(PARTY_NAME);

            await page.goto(JOURNAL_URL);
            await page.locator(CREATE_BUTTON).click();
            await page.waitForURL(url => url.pathname === CREATE_URL);
            expect(new URL(page.url()).pathname).toBe(CREATE_URL);
        });
    });

    test('names as long as each can be, with no space in them, never push the page sideways', async ({ page }, testInfo) => {
        const player = createLongNamedPlayer(testInfo);
        // A run that was killed may have left the account behind, journal and
        // all; seedJournal makes it again under the same name.
        runDjangoShell(deleteSpecAccountsScript([player]));
        try {
            const { characterNames } = seedJournal(player, { longNames: true });
            for (const [place, name] of characterNames.entries()) {
                expect(name.length, 'a seeded name was not padded').toBeGreaterThan(CHARACTER_NAMES[place].length);
                expect(name).not.toContain(' ');
            }
            await loginAs(page, player);
            for (const screen of [SMALL_PHONE_SCREEN, PHONE_SCREEN, LAPTOP_SCREEN]) {
                await page.setViewportSize(screen);
                await page.goto(JOURNAL_URL);
                await expect(page.locator(`${CARDS} .play-with-gm`).first()).toBeVisible();
                // Every name is there whole, broken wherever it must be.
                await expect(page.locator(CARD_NAME)).toHaveText([...characterNames].reverse());
                await inEitherFont(page, async (font) => {
                    const state = `${screen.width}px${font}`;
                    expect(await scrollsSideways(page), `${state}: the journal scrolls sideways`).toBe(false);
                    const lead = await boxOf(page.locator(LEAD), `${state}: the characters`);
                    for (const card of await page.locator(CARDS).all()) {
                        const cardBox = await boxOf(card, `${state}: a card`);
                        expect(cardBox.x + cardBox.width, `${state}: a card runs past the characters' edge`)
                            .toBeLessThanOrEqual(lead.x + lead.width);
                        const name = await boxOf(card.locator(CARD_NAME), `${state}: a card's name`);
                        expect(name.x + name.width, `${state}: a name runs past its card`)
                            .toBeLessThanOrEqual(cardBox.x + cardBox.width);
                    }
                    for (const box of await page.locator(BOXES).all()) {
                        const boxBox = await boxOf(box, `${state}: a box`);
                        expect(boxBox.x + boxBox.width, `${state}: a box runs past the screen`)
                            .toBeLessThanOrEqual(screen.width);
                        for (const link of await box.locator('a').all()) {
                            const linkBox = await boxOf(link, `${state}: a box's link`);
                            expect(linkBox.x + linkBox.width, `${state}: a link runs past its box`)
                                .toBeLessThanOrEqual(boxBox.x + boxBox.width);
                        }
                    }
                });
            }
        } finally {
            runDjangoShell(deleteSpecAccountsScript([player]));
        }
    });
});

test.describe('the journal of a player with no character yet', () => {
    for (const screen of [PHONE_SCREEN, SMALL_PHONE_SCREEN]) {
        test(`one centred button on the first screen at ${screen.width}px`, async ({ page }, testInfo) => {
            await withJournalOf(page, testInfo, { characters: false }, async () => {
                await page.setViewportSize(screen);
                await page.goto(JOURNAL_URL);

                // One way to create a character, not two.
                await expect(page.locator(FIRST_CHARACTER_BUTTON)).toBeVisible();
                await expect(page.locator(CREATE_BUTTON)).toHaveCount(0);
                await expect(page.locator(CARDS)).toHaveCount(0);
                await inEitherFont(page, async (font) => {
                    const state = `no characters at ${screen.width}px${font}`;
                    await expectOnTheFirstScreen(page, FIRST_CHARACTER_BUTTON, state);
                    expect(await scrollsSideways(page), `${state}: the journal scrolls sideways`).toBe(false);
                    const lead = await boxOf(page.locator(LEAD), `${state}: the characters`);
                    const button = await boxOf(page.locator(FIRST_CHARACTER_BUTTON), `${state}: the button`);
                    const line = await boxOf(page.locator(`${LEAD} .journal-empty-lead p`), `${state}: the line`);
                    expect(
                        Math.abs((button.x + button.width / 2) - (lead.x + lead.width / 2)),
                        `${state}: the button is off centre`
                    ).toBeLessThanOrEqual(1);
                    expect(line.y + line.height, `${state}: the button is not under its line`)
                        .toBeLessThanOrEqual(button.y);
                    const firstBox = await boxOf(page.locator(BOXES).first(), `${state}: the first box`);
                    expect(lead.y + lead.height).toBeLessThanOrEqual(firstBox.y);
                    await expectStacked(page, BOXES, state);
                });
                await expectEveryControlTouchable(page);
                await expectNoViolations(page, `the empty journal at ${screen.width}px`);
            });
        });
    }

    test('the button opens the creation page', async ({ page }, testInfo) => {
        await withJournalOf(page, testInfo, { characters: false }, async () => {
            await page.goto(JOURNAL_URL);
            await page.locator(FIRST_CHARACTER_BUTTON).click();
            await page.waitForURL(url => url.pathname === CREATE_URL);
            expect(new URL(page.url()).pathname).toBe(CREATE_URL);
        });
    });
});
