/**
 * The adventure dashboard's edit panel (tarmar-studio #427): the name of a
 * party member, or of a person among the monsters (#576), opens their sheet in
 * a panel on the dashboard, to be changed there, with no change of page. The panel closes only once every change made on
 * the sheet is saved, and the member's card is drawn again from the record.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, createNamedCharacter, TEST_ADMIN, untilAnswered, POSTS, scrollsSideways,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { PHONE_SCREEN, expectTouchTarget } = require('./phone-layout');
const {
    EXPEDITION_POSTS, startExpedition, memberRow, addMember, addBeastNamed, deleteExpeditionsNamed,
    armWithASword, COMBAT, WORKBENCH, partyCards, othersCards, fighterRef,
    chooseOnTheWorkbench, addPeople,
    EDIT_PANEL: PANEL, EDIT_PANEL_CLOSE: CLOSE, OPENS_EDITOR, openEditorOf,
    ACTION_WHY_NOT, ATTACK_ROLL, actionBox, typeOnTheAction,
} = require('./expedition');

const PERSON = '.expedition-figure.expedition-person';
const STATUS = `${PANEL} [data-edit-panel-status]`;
const FRAME = `${PANEL} iframe`;
const SHEET_NAME = '#id_name';
const SAVE = `**${POSTS.fieldSave}`;

test.describe('The adventure dashboard: the edit panel', () => {
    let expeditionName;

    test.afterEach(() => {
        if (expeditionName) deleteExpeditionsNamed(expeditionName);
        expeditionName = null;
    });

    /**
     * A Game Master's dashboard with one member, and that member's name.
     * ``armed`` puts a broadsword in their hand and fixes their numbers
     * first (armWithASword), for a test that pairs them: a rolled character
     * with bare hands may have no blow to offer at all.
     */
    async function dashboardWithAMember(page, { armed = false } = {}) {
        const member = uniqueName('E2E Framed');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        if (armed) armWithASword(member);
        expeditionName = uniqueName('E2E Edit Panel Expedition');
        const path = await startExpedition(page, expeditionName);
        await addMember(page, member);
        // Set on the page now: still set later only if the page never changed.
        await page.evaluate(() => { window.stillThisPage = true; });
        return { member, path };
    }

    async function openPanel(page, member) {
        const sheet = await openEditorOf(page, memberRow(page, member));
        await expect(sheet.locator(SHEET_NAME)).toHaveValue(member);
        return sheet;
    }

    async function expectSamePage(page, path) {
        expect(new URL(page.url()).pathname).toBe(path);
        expect(await page.evaluate(() => window.stillThisPage)).toBe(true);
    }

    test('a change made in the panel is saved, and the card shows it, on the same page', async ({ page }) => {
        test.setTimeout(90000);
        const { member, path } = await dashboardWithAMember(page);
        const sheet = await openPanel(page, member);

        // The sheet, framed: the editor itself, without the site's header.
        await expect(sheet.locator('body > header')).toBeHidden();
        await expect(page.locator(CLOSE)).toBeFocused();

        // A new name typed and the panel closed straight away: leaving the
        // box saves it, and the panel waits for that save.
        const renamed = uniqueName('E2E Renamed');
        await sheet.locator(SHEET_NAME).fill(renamed);
        await untilAnswered(page, POSTS.fieldSave, () => page.click(CLOSE));

        await expect(page.locator(PANEL)).toBeHidden();
        await expect(memberRow(page, renamed).locator('.expedition-member-name')).toHaveText(renamed);
        await expect(memberRow(page, renamed).locator('.expedition-member-name')).toBeFocused();
        await expectSamePage(page, path);

        // The record holds it: the dashboard drawn afresh says the same.
        await page.reload();
        await expect(memberRow(page, renamed)).toBeVisible();
    });

    test('a change made in the panel leaves the log scrolled where it was', async ({ page }) => {
        test.setTimeout(90000);
        const { member } = await dashboardWithAMember(page);
        // Low enough for its first two lines to scroll, however it is drawn again.
        await page.addStyleTag({ content: '#expedition-log { max-height: 2rem !important; }' });
        const log = page.locator('#expedition-log');
        const scrolledTo = () => log.evaluate((list) => list.scrollTop);
        await log.evaluate((list) => { list.scrollTop = 12; });
        expect(await scrolledTo()).toBe(12);
        await log.evaluate((list) => { list.firstElementChild.dataset.drawnBefore = ''; });

        const sheet = await openPanel(page, member);
        const renamed = uniqueName('E2E Renamed');
        await sheet.locator(SHEET_NAME).fill(renamed);
        await untilAnswered(page, POSTS.fieldSave, () => page.click(CLOSE));

        await expect(memberRow(page, renamed)).toBeVisible();
        await expect(log.locator('[data-drawn-before]')).toHaveCount(0);
        expect(await scrolledTo()).toBe(12);
    });

    test('Close waits for a save still on its way, and stays open when one is refused', async ({ page }) => {
        test.setTimeout(90000);
        const { member, path } = await dashboardWithAMember(page);
        const sheet = await openPanel(page, member);

        // A save held back a moment: Close says it is waiting, and closes
        // only once the save is answered.
        let release;
        const held = new Promise((resolve) => { release = resolve; });
        await page.route(SAVE, async (route) => {
            await held;
            await route.continue();
        });
        const renamed = uniqueName('E2E Waited');
        await sheet.locator(SHEET_NAME).fill(renamed);
        await page.click(CLOSE);
        await expect(page.locator(STATUS)).not.toBeEmpty();
        await expect(page.locator(PANEL)).toBeVisible();
        await untilAnswered(page, POSTS.fieldSave, async () => release());
        await expect(page.locator(PANEL)).toBeHidden();
        await expect(memberRow(page, renamed)).toBeVisible();
        await page.unroute(SAVE);

        // A save refused: the panel stays open and says so, and the next
        // Close closes it without that change.
        await memberRow(page, renamed).locator('.expedition-member-name').click();
        await expect(sheet.locator(SHEET_NAME)).toHaveValue(renamed);
        await page.route(SAVE, (route) => route.fulfill({
            status: 400,
            contentType: 'application/json',
            body: JSON.stringify({ success: false, error: 'refused by the spec' }),
        }));
        await sheet.locator(SHEET_NAME).fill(uniqueName('E2E Refused'));
        await untilAnswered(page, POSTS.fieldSave, () => page.click(CLOSE), { expectStatus: 400 });
        await expect(page.locator(STATUS)).not.toBeEmpty();
        await expect(page.locator(PANEL)).toBeVisible();
        const before = await page.locator(STATUS).textContent();
        await page.click(CLOSE);
        await expect(page.locator(PANEL)).toBeHidden();
        expect(before).not.toBe('');
        await page.unroute(SAVE);
        await expect(memberRow(page, renamed)).toBeVisible();
        await expectSamePage(page, path);
    });

    test('a Close pressed while the sheet is still loading closes it, and the next opening\'s Close still works', async ({ page }) => {
        test.setTimeout(90000);
        const { member, path } = await dashboardWithAMember(page);

        // The sheet held back: Close has nothing to wait for and closes.
        let release;
        const held = new Promise((resolve) => { release = resolve; });
        const sheetAddress = await memberRow(page, member)
            .locator('.expedition-member-name').getAttribute('data-expedition-edit-panel');
        const sheetPath = new URL(sheetAddress, page.url()).pathname;
        await page.route((url) => url.pathname === sheetPath, async (route) => {
            await held;
            await route.continue();
        });
        await memberRow(page, member).locator('.expedition-member-name').click();
        await expect(page.locator(PANEL)).toBeVisible();
        await page.click(CLOSE);
        await expect(page.locator(PANEL)).toBeHidden();
        release();
        await page.unroute((url) => url.pathname === sheetPath);

        // Opened again, a change made and Close pressed: it waits for the
        // save and closes, as every Close does.
        const sheet = await openPanel(page, member);
        const renamed = uniqueName('E2E After Quick Close');
        await sheet.locator(SHEET_NAME).fill(renamed);
        await untilAnswered(page, POSTS.fieldSave, () => page.click(CLOSE));
        await expect(page.locator(PANEL)).toBeHidden();
        await expect(memberRow(page, renamed)).toBeVisible();
        await expectSamePage(page, path);
    });

    test('Escape closes it from the sheet or the panel', async ({ page }) => {
        test.setTimeout(90000);
        const { member } = await dashboardWithAMember(page);

        // From inside the sheet: the focus in its name box.
        const sheet = await openPanel(page, member);
        await sheet.locator(SHEET_NAME).focus();
        await page.keyboard.press('Escape');
        await expect(page.locator(PANEL)).toBeHidden();
        await expect(memberRow(page, member).locator('.expedition-member-name')).toBeFocused();

        // From the panel's own bar.
        await openPanel(page, member);
        await expect(page.locator(CLOSE)).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(page.locator(PANEL)).toBeHidden();
    });

    test('a person among the monsters is edited by their name too, and their card shows the change', async ({ page }) => {
        test.setTimeout(90000);
        await loginAs(page, TEST_ADMIN);
        expeditionName = uniqueName('E2E Edit A Person');
        const path = await startExpedition(page, expeditionName);
        await addPeople(page, 'bandits', 1);
        await page.evaluate(() => { window.stillThisPage = true; });
        const person = page.locator(PERSON);
        const name = person.locator(OPENS_EDITOR);

        // From the keyboard: Enter on the name.
        const sheet = await openEditorOf(page, person, async () => {
            await name.focus();
            await page.keyboard.press('Enter');
        });
        // A change that shows on the card: the pools follow the Constitution.
        const pool = person.locator('.expedition-pool-fatigue .expedition-pool-figure');
        const before = await pool.textContent();
        const constitution = sheet.locator('[data-field="constitution"] input');
        const was = Number(await constitution.inputValue());
        await constitution.fill(String(was > 10 ? was - 2 : was + 2));
        await untilAnswered(page, EXPEDITION_POSTS.figureSheetChanged, () => page.click(CLOSE));
        await expect(page.locator(PANEL)).toBeHidden();
        await expect(pool).not.toHaveText(before);
        await expect(name).toBeFocused();
        await expectSamePage(page, path);
    });

    test('the names say they edit, and on a phone each opens the editor over the whole screen', async ({ page }) => {
        test.setTimeout(120000);
        const { member } = await dashboardWithAMember(page);
        await addPeople(page, 'bandits', 1);
        await page.setViewportSize(PHONE_SCREEN);
        for (const card of [memberRow(page, member), page.locator(PERSON)]) {
            const name = card.locator(OPENS_EDITOR);
            await expectTouchTarget(name, 'the name');
            // The word a reader sees after the name is the page's own.
            const cue = await name.getAttribute('data-edit-cue');
            expect(cue).toMatch(/\S/);
            expect(await name.evaluate((link) => getComputedStyle(link, '::after').content)).toBe(`"${cue}"`);
            // Inline-block, so the name's underline stops short of it.
            expect(await name.evaluate((link) => getComputedStyle(link, '::after').display)).toBe('inline-block');
            expect(await name.getAttribute('aria-label')).toContain((await name.textContent()).trim());

            await openEditorOf(page, card);
            const drawn = await page.locator(PANEL).boundingBox();
            expect(Math.round(drawn.width)).toBe(PHONE_SCREEN.width);
            await page.click(CLOSE);
            await expect(page.locator(PANEL)).toBeHidden();
        }
        expect(await scrollsSideways(page), 'the page scrolls sideways').toBe(false);
    });

    test('with no scripts a name leads to the sheet to edit', async ({ page, browser }) => {
        test.setTimeout(90000);
        const { member, path } = await dashboardWithAMember(page);
        const address = new URL(page.url()).origin;
        const context = await browser.newContext({
            javaScriptEnabled: false, storageState: await page.context().storageState(),
        });
        try {
            const plain = await context.newPage();
            await plain.goto(`${address}${path}`);
            await memberRow(plain, member).locator(OPENS_EDITOR).click();
            await expect(plain.locator(SHEET_NAME)).toHaveValue(member);
        } finally {
            await context.close();
        }
    });

    test('a link off the sheet goes in the whole window, and there is no link back to the list', async ({ page }) => {
        test.setTimeout(90000);
        const { member } = await dashboardWithAMember(page);
        const sheet = await openPanel(page, member);

        // The panel's Close is the way back: the sheet's own link to the
        // character list is not drawn here.
        await expect(sheet.locator('.actions a[href$="/characters/"]')).toHaveCount(0);

        // The rules the injury note links to open in the window, never in the
        // panel (whose frame those pages refuse).
        const rules = sheet.locator('#injury-counts-against a');
        const address = new URL(await rules.getAttribute('href'), page.url()).pathname;
        await rules.click();
        await page.waitForURL(`**${address}`);
        await expect(page.locator(PANEL)).toHaveCount(0);
    });

    test('a member deleted in the panel closes it, and the card says they are gone', async ({ page }) => {
        test.setTimeout(90000);
        const { member, path } = await dashboardWithAMember(page);
        const sheet = await openPanel(page, member);

        await sheet.locator('#delete-character-form button[type="submit"]').click();
        await sheet.locator('.notice-confirm .confirm-actions .button.danger').click();

        await expect(page.locator(PANEL)).toBeHidden();
        await expect(page.locator(FRAME)).toHaveCount(0);
        await expect(memberRow(page, member)).toHaveClass(/expedition-member-gone/);
        await expectSamePage(page, path);
        // The dashboard drawn afresh says the same.
        const drawn = await memberRow(page, member).getAttribute('class');
        await page.reload();
        await expect(memberRow(page, member)).toHaveAttribute('class', drawn);
    });

    test('a number typed for the member\'s blow is kept while their sheet is changed, and the choices with it', async ({ page }) => {
        test.setTimeout(120000);
        const { member, path } = await dashboardWithAMember(page, { armed: true });
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const bench = page.locator(`${COMBAT} ${WORKBENCH}`);
        await chooseOnTheWorkbench(page, {
            actor: await fighterRef(partyCards(page).first()),
            target: await fighterRef(othersCards(page).first()),
        });
        // A natural 20, which no die the spec's seed throws first shows.
        await typeOnTheAction(page, 20);
        const attack = bench.locator(actionBox(ATTACK_ROLL));
        await expect(attack).toHaveValue('20');

        // The member's sheet changed in the panel while the dice are shown.
        const sheet = await openPanel(page, member);
        const renamed = uniqueName('E2E Held');
        await sheet.locator(SHEET_NAME).fill(renamed);
        await untilAnswered(page, POSTS.fieldSave, () => page.click(CLOSE));
        await expect(page.locator(PANEL)).toBeHidden();
        await expect(bench.locator('#expedition-workbench-actor')).toContainText(renamed);
        await expect(attack).toHaveValue('20');
        await expectSamePage(page, path);

        // On the record, not only in the box.
        await page.reload();
        await expect(attack).toHaveValue('20');
        await expect(bench.locator(ACTION_WHY_NOT)).toHaveCount(0);
    });

    test('on a phone the panel takes the screen and the sheet scrolls inside it', async ({ page }) => {
        test.setTimeout(90000);
        const { member } = await dashboardWithAMember(page);
        await page.setViewportSize(PHONE_SCREEN);
        const sheet = await openPanel(page, member);

        const panel = await page.locator(PANEL).boundingBox();
        expect(Math.round(panel.width)).toBe(PHONE_SCREEN.width);
        expect(Math.round(panel.height)).toBe(PHONE_SCREEN.height);
        // The frame runs to the panel's foot, and the sheet scrolls inside it.
        const frame = await page.locator(FRAME).boundingBox();
        expect(Math.round(frame.y + frame.height)).toBe(Math.round(panel.y + panel.height));
        expect(await sheet.locator('html').evaluate(
            (root) => root.scrollHeight > root.clientHeight,
        )).toBe(true);
        // The dashboard itself does not scroll sideways under it.
        expect(await page.evaluate(
            () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
        )).toBe(true);
        await page.click(CLOSE);
        await expect(page.locator(PANEL)).toBeHidden();
    });
});
