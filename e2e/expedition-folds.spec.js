/**
 * What the adventure dashboard folds away (tarmar-studio #553): every value
 * the Game Master may set by hand over what the page made is under a line of
 * its own, shut until it is opened, and every fold's line begins with the
 * same drawn triangle.
 *
 * No control is found by what it says: the dashboard's words are
 * configuration (config/expeditions.toml).
 */

const {
    test, expect, loginAs, TEST_ADMIN, untilAnswered, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed, DAYS_PANEL,
    COMBAT, EXPEDITION_MENU, BY_HAND, foldOf, openByHand, untilPainted, chooseAndPaint, figureCards,
} = require('./expedition');

/** Every fold on the page but the top bar's menu, which keeps its own mark. */
const FOLDS = `#expedition-dashboard details:not(${EXPEDITION_MENU})`;
const FIGHTER = '#expedition-initiative-fighter';
const TOTAL = '#expedition-initiative-total';

test.describe('The adventure dashboard: what is folded away', () => {
    let expeditionName = null;

    test.afterEach(() => {
        if (expeditionName) deleteExpeditionsNamed(expeditionName);
        expeditionName = null;
    });

    /** An expedition with a member and two beasts, its initiative rolled. */
    async function aFight(page) {
        const member = uniqueName('Folder');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        expeditionName = uniqueName('E2E Folds');
        await startExpedition(page, expeditionName);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 2);
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click('#expedition-next-turn'));
        await page.reload();
    }

    test('each value set by hand is shut under one line, the whole of it pressed, and what the page makes stays in view', async ({ page }) => {
        test.setTimeout(120000);
        await aFight(page);
        for (const made of [
            '#expedition-days-more', '#expedition-days-terrain', '#expedition-encounter-roll', '.expedition-initiative-order',
        ]) {
            await expect(page.locator(made), made).toBeVisible();
        }
        for (const form of Object.values(BY_HAND)) {
            const fold = foldOf(page, form);
            const line = fold.locator('summary');
            await expect(fold, form).toBeVisible();
            await expect(page.locator(form), form).toBeHidden();
            // Shut, it is its line and nothing more.
            const [shut, pressed] = [await fold.boundingBox(), await line.boundingBox()];
            expect(shut.height - pressed.height, `${form}: no blank space`).toBeLessThan(2);
            expect(shut.width - pressed.width, `${form}: the whole line`).toBeLessThan(2);
            // Pressed at its far end, clear of the words, it opens.
            await line.click({ position: { x: pressed.width - 3, y: pressed.height / 2 } });
            await expect(page.locator(form), form).toBeVisible();
        }
    });

    test('every fold begins with the drawn triangle, right while shut and down while open, in either scheme and in forced colours', async ({ page }) => {
        test.setTimeout(120000);
        await aFight(page);
        // How each fold's mark is drawn: its shape, which way it points, and
        // whether it is in the colour of words: its line's own, or, where the
        // reader's colours are forced on the page, theirs.
        const marks = (forced) => page.locator(FOLDS).evaluateAll((folds, theirs) => folds.map((fold) => {
            const summary = fold.querySelector(':scope > summary');
            const mark = getComputedStyle(summary, '::before');
            return {
                fold: fold.dataset.expeditionDetails || fold.id,
                open: fold.open,
                text: mark.content,
                shape: mark.clipPath,
                turned: mark.transform !== 'none',
                inTheWordsColour: mark.backgroundColor === (theirs
                    ? getComputedStyle(document.documentElement).color
                    : getComputedStyle(summary).color),
                browsersOwn: getComputedStyle(summary).display === 'list-item',
            };
        }), forced);
        const looks = [
            { colorScheme: 'light', forcedColors: 'none' },
            { colorScheme: 'dark', forcedColors: 'none' },
            { colorScheme: 'dark', forcedColors: 'active' },
        ];
        for (const open of [false, true]) {
            await page.locator(FOLDS).evaluateAll((folds, opened) => folds.forEach((fold) => { fold.open = opened; }), open);
            for (const look of looks) {
                await page.emulateMedia(look);
                const drawn = await marks(look.forcedColors === 'active');
                expect(drawn.map(({ fold }) => fold)).toEqual(expect.arrayContaining([
                    'initiative-set', 'days-set', 'beast-by-name', 'beast-at-random', 'people-by-hand',
                    'expedition-zone-side-fold', expect.stringMatching(/^encounter-/), expect.stringMatching(/^pools-/),
                    expect.stringMatching(/^figure-refine-/),
                ]));
                for (const mark of drawn) {
                    expect(mark, `${JSON.stringify(look)} ${mark.fold}`).toMatchObject({
                        open, turned: open, text: '""', inTheWordsColour: true, browsersOwn: false,
                    });
                    expect(mark.shape).toContain('polygon');
                }
            }
        }
        // The menu's button keeps its own.
        const menu = await page.locator(`${EXPEDITION_MENU} > summary`).evaluate((button) => (
            getComputedStyle(button, '::before').content
        ));
        expect(menu).toBe('none');
    });

    test('a redraw keeps the fold open and the total typed in it, for the fighter it was typed for', async ({ page }) => {
        test.setTimeout(120000);
        await aFight(page);
        await openByHand(page, BY_HAND.initiative);
        const last = await page.locator(`${FIGHTER} option`).last().getAttribute('value');
        await page.locator(FIGHTER).selectOption(last);
        await page.locator(TOTAL).fill('41');
        // The workbench's own choice draws the combat panel again.
        const actor = page.locator('#expedition-workbench-actor');
        const first = await actor.locator('option:not([disabled]):not([value=""])').first().getAttribute('value');
        await chooseAndPaint(page, () => actor.selectOption(first));
        await expect(page.locator(FIGHTER)).toBeVisible();
        await expect(page.locator(FIGHTER)).toHaveValue(last);
        await expect(page.locator(TOTAL)).toHaveValue('41');
        await untilPainted(page, EXPEDITION_POSTS.setInitiative, () => page.click('#expedition-set-initiative'));
        await expect(page.locator(`${COMBAT} [data-initiative-ref="${last}"]`)).toHaveAttribute('data-initiative-total', '41');
        await expect(page.locator('#expedition-set-initiative')).toBeFocused();
    });

    test('a refusal in a fold that was shut opens it', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        expeditionName = uniqueName('E2E Folded Refusal');
        await startExpedition(page, expeditionName);
        const fold = foldOf(page, BY_HAND.beastByName);
        const refusal = fold.locator('[data-expedition-error]');
        await expect(fold).not.toHaveAttribute('open', '');
        // As one shut again while its answer is awaited.
        await untilAnswered(page, EXPEDITION_POSTS.beastsAdd, () => page.locator(BY_HAND.beastByName).evaluate((form) => {
            form.elements.namedItem('beast').value = 'No Such Beast Anywhere';
            form.requestSubmit();
        }), { expectStatus: 400 });
        await expect(refusal).toBeVisible();
        await expect(fold).toHaveAttribute('open', '');
        await refusal.locator('[data-expedition-error-dismiss]').click();
        await expect(refusal).toBeHidden();
        await expect(fold.locator('summary')).toBeFocused();
        await expect(figureCards(page)).toHaveCount(0);
        await expect(page.locator(`${DAYS_PANEL} [data-expedition-error]:visible`)).toHaveCount(0);
    });
});
