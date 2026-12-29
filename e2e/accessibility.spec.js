/**
 * Axe over the pages the UI review found violations on (issues #696, #699,
 * #701, #707, #709, #715).
 *
 * The review measured the app with `@axe-core/playwright` and found 21
 * critical violations on the character editor alone, 2 more on the list, one
 * on the Games Master page, and a contrast failure in the header and footer of
 * every page tested. Every suite was green throughout, because nothing in the
 * suite could measure any of it. This spec is that measurement, so the count
 * cannot climb back without a red run.
 *
 * It asserts zero violations rather than a budget: the app is at zero on these
 * pages now, and a budget is a place to hide the next one. A page whose design
 * genuinely needs an exception should carry it as a named, reasoned disable
 * here rather than as a number.
 *
 * Run against the pre-fix markup these fail: the editor reports 16 `label`
 * and 5 `select-name`, the list 2 `label`, the Games Master page
 * `aria-required-children`, and every page `color-contrast` plus
 * `link-in-text-block` on the footer.
 */

const { refusal } = require('./refusals');
const AxeBuilder = require('@axe-core/playwright').default;
const {
    test, expect, loginAs, createNamedCharacter, TEST_USER, TEST_ADMIN,
    TEST_WATCHER, postAsGameMaster, characterIdFromUrl,
    untilAnswered,
    POSTS,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { pinDice } = require('./dice');
const { readDjangoShell } = require('./django');
const { violations, describe } = require('./axe');
const { renameElsewhereAndAwaitPoll, seedDownedFight, seedLongFight } = require('./battle-turn');
const { sessionIdFrom, sseBody } = require('./gm-session');
const {
    EXPEDITIONS_PATH, EXPEDITION_POSTS, CONFIRM_YES, REOPEN_EXPEDITION, startExpedition, openExpeditionMenu, shutExpeditionMenu, endExpedition, addMember, memberRow, saveBox,
    figureCards, addBeastNamed, addPeople, pinnedBand, deleteExpeditionsNamed, inTheDatabase,
    armWithASword, COMBAT, PAIRING, WORKBENCH, OTHERS_SIDE, partyCards, othersCards, fighterRef,
    chooseOnTheWorkbench, chooseThePricedAttack, stateOnTheWorkbench, DAYS_PANEL, daysThatMeetNothing,
    onTheRecord, WORKBENCH_ROLL, untilPainted, chooseAndPaint, typeAHit, LOG_ENTRY, OUTCOME,
    DAMAGE_SET, openDamageSet, BY_HAND, foldOf, openByHand, INITIATIVE_ROLLS, INITIATIVE_ROW, openOthersInitiative,
    SAVE_ROW, SAVES_WAITING, SAVES_PLACES, GRAVE, saveRow, savesOf, acceptEverySave,
    beginNextTurn, WORKBENCH_ROLL_THROWN, TURN_OVER, acceptEveryInitiative, setMonsterBody,
    openEditorOf,
} = require('./expedition');

//: The three widths the review walked, and the three this must hold at.
const VIEWPORTS = [
    { name: 'desktop', width: 1440, height: 900 },
    { name: 'laptop', width: 1024, height: 768 },
    { name: 'phone', width: 390, height: 844 },
];

test.describe('the character sheet is readable by assistive technology', () => {
    test('the editor has no axe violations at any of the three widths', async ({ page }) => {
        test.setTimeout(120000);
        const name = uniqueName('Axe Editor');
        await loginAs(page, TEST_USER);
        await createNamedCharacter(page, name);
        const editorUrl = page.url();

        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            await page.goto(editorUrl);
            const found = await violations(page);
            expect(found, `${viewport.name}:\n${describe(found)}`).toEqual([]);
        }
    });

    test('every attribute box and select carries its own name', async ({ page }) => {
        const name = uniqueName('Axe Named');
        // A Game Master's sheet, where every one of these is a control; a
        // player's attributes, provenance and wealth are text (issue #748).
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, name);

        // The six core attributes took their heading from a sibling table
        // cell, so a screen reader read "edit, 12" six times over (#696).
        for (const [field, label] of [
            ['strength', 'Strength'],
            ['charisma', 'Charisma'],
            ['provenance_class', 'Social Class'],
            ['location', 'Origin'],
            ['wealth_level', 'Wealth Level'],
        ]) {
            const control = page.locator(`.editable-field[data-field="${field}"] input, .editable-field[data-field="${field}"] select`);
            await expect(control, field).toHaveAttribute('aria-label', label);
        }
    });

    test('the character list has no axe violations with a row on it', async ({ page }) => {
        const name = uniqueName('Axe List');
        await loginAs(page, TEST_USER);
        await createNamedCharacter(page, name);
        await page.goto('/tarmar/characters/');

        const found = await violations(page);

        expect(found, describe(found)).toEqual([]);
    });
});

test.describe('the adventure dashboard passes axe for the Game Master who can open it', () => {
    let expeditionName = '';

    test.afterEach(() => {
        if (expeditionName) deleteExpeditionsNamed(expeditionName);
        expeditionName = '';
    });

    test('the dashboard has no axe violations at any of the three widths, its edit panel open or shut', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('Axe Member');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        // A sword in hand and the same numbers every run, so the member's
        // blow is priced whatever their attributes were rolled as: the steps
        // below state a die for it.
        armWithASword(member);
        expeditionName = uniqueName('Axe Expedition');
        const dashboard = await startExpedition(page, expeditionName);
        await addMember(page, member);
        // A monster standing as well, and a refusal showing beside the form
        // that asked for a beast the bestiary lacks.
        const firstBeast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, firstBeast, 2);
        // And a band of people, where the loaded canon's tables split one:
        // their cards are drawn too.
        const band = pinnedBand();
        if (band !== null) {
            await pinDice(page, '**/encounters/roll/', band.seed);
            await page.selectOption('#expedition-terrain', band.terrain);
            await untilAnswered(page, EXPEDITION_POSTS.encounterRoll, () => page.click('#expedition-encounter-roll'));
            await expect(page.locator('.expedition-person').first()).toBeVisible();
        }
        // A person added by hand, with the canon's tables for a person met
        // rolled for them where the loaded canon has such tables.
        await addPeople(page, 'guard', 1);
        const tablesRoll = page.locator('.expedition-person form[action$="/tables/"] button').first();
        if (await tablesRoll.count()) {
            await untilAnswered(page, EXPEDITION_POSTS.figureTables, () => tablesRoll.click());
            await expect(page.locator('.expedition-person-tables').first()).toBeVisible();
        }

        // The combat panel with a figure holding a stance, and on the
        // workbench a blow chosen and a die thrown at the table held for it
        // (a natural 20 always owes its confirm): the pairing it set is
        // listed, and the workbench draws what is held, Start over, and its
        // choices locked.
        const combat = page.locator(COMBAT);
        await untilAnswered(page, EXPEDITION_POSTS.stance, () => (
            combat.locator(`${OTHERS_SIDE} .expedition-stances button`).first().click()
        ));
        await chooseOnTheWorkbench(page, {
            actor: await fighterRef(partyCards(page).first()),
            target: await fighterRef(othersCards(page).first()),
        });
        await stateOnTheWorkbench(page, 20);
        await expect(combat.locator(`${WORKBENCH} #expedition-workbench-start-over`)).toHaveCount(1);
        await expect(combat.locator(PAIRING)).toHaveCount(1);

        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            await page.goto(dashboard);
            // Every control drawn: the member's row's disclosures opened,
            // and a monster's.
            for (const summary of await memberRow(page, member).locator('summary').all()) {
                await summary.click();
            }
            for (const summary of await figureCards(page).first().locator('details.expedition-control summary').all()) {
                await summary.click();
            }
            // A monster's Refine form, whichever card came first: every box
            // of its stat block, each attack's and the spare one's.
            const refine = page.locator('.expedition-figure details.expedition-refine').first();
            if (!(await refine.evaluate((details) => details.open))) await refine.locator('summary').click();
            await expect(refine.locator('textarea')).toBeVisible();
            // A name the bestiary lacks: Add is off with its reason beside
            // it, and the server's own refusal of the form sent anyway
            // shows too, so both are checked.
            await addBeastNamed(page, 'No Such Beast Anywhere', 1, { expectStatus: 400, sentAnyway: true });
            await expect(foldOf(page, BY_HAND.beastByName).locator('[data-expedition-error]')).toBeVisible();
            await expect(page.locator('#expedition-beast-add-why')).toBeVisible();
            // The rest of what is set by hand, open too.
            await openByHand(page, BY_HAND.daysCount, BY_HAND.beastAtRandom, BY_HAND.people);
            // And the top bar's menu, opened last: it is drawn over the page
            // under it, on a narrow screen the member's card.
            await openExpeditionMenu(page);
            const shut = await violations(page);
            expect(shut, `${viewport.name}:\n${describe(shut)}`).toEqual([]);

            await shutExpeditionMenu(page);
            await openEditorOf(page, memberRow(page, member));
            // The framed sheet too, a weapon among its equipment.
            const open = await violations(page);
            expect(open, `${viewport.name}, sheet open:\n${describe(open)}`).toEqual([]);
        }
    });

    test('the rolls for initiative have no axe violations at any of the three widths, one accepted and one that cannot be', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('Axe Roller');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        expeditionName = uniqueName('Axe Initiative');
        const dashboard = await startExpedition(page, expeditionName);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 3);
        await beginNextTurn(page);
        const rows = page.locator(INITIATIVE_ROW);
        // One of the beasts', in the fold: the member's would take them all.
        await openOthersInitiative(page);
        await untilPainted(page, EXPEDITION_POSTS.rollInitiative, () => (
            rows.nth(1).locator('button[data-roll-accept]').click()
        ));
        await expect(rows).toHaveCount(3);
        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            await page.goto(dashboard);
            const waiting = await violations(page);
            expect(waiting, `${viewport.name}, waiting:\n${describe(waiting)}`).toEqual([]);
            const fold = await openOthersInitiative(page);
            await rows.nth(1).locator('input[name="total"]').fill('9');
            await expect(page.locator(`${INITIATIVE_ROLLS}-accept-all`)).toBeHidden();
            const off = await violations(page);
            expect(off, `${viewport.name}, one that cannot be:\n${describe(off)}`).toEqual([]);
            await fold.locator('summary').click();
            await expect(rows.nth(1)).toBeHidden();
            const shut = await violations(page);
            expect(shut, `${viewport.name}, one in the shut fold that cannot be:\n${describe(shut)}`).toEqual([]);
        }
    });

    test('the log has no axe violations with its outcomes in their three colours, at any of the three widths', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('Axe Coloured');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        expeditionName = uniqueName('Axe Log Expedition');
        const dashboard = await startExpedition(page, expeditionName);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        // A blow landed by either side, and a day that met nothing (#551).
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        for (const [actor, target] of [[beastRef, memberRef], [memberRef, beastRef]]) {
            await chooseThePricedAttack(page, dashboard, { actor, target });
            await typeAHit(page);
        }
        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));

        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            await page.goto(dashboard);
            // The log scrolls within its own box, and axe measures the
            // contrast of what is in view: each colour is brought there.
            for (const tone of ['good', 'bad', 'neutral']) {
                await page.locator(`${LOG_ENTRY} ${OUTCOME}.is-${tone}`).first().scrollIntoViewIfNeeded();
                const found = await violations(page);
                expect(found, `${viewport.name}, ${tone}:\n${describe(found)}`).toEqual([]);
            }
        }
    });

    test('the dashboard has no axe violations with a refusal on its days panel, or ended with its count and notes kept', async ({ page }) => {
        test.setTimeout(120000);
        await loginAs(page, TEST_ADMIN);
        expeditionName = uniqueName('Axe Ended Expedition');
        const dashboard = await startExpedition(page, expeditionName);
        // A day whose checks meet nothing, so no figure stands by chance.
        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        await untilAnswered(page, EXPEDITION_POSTS.days, () => page.click('#expedition-days-more'));
        await saveBox(page, '#expedition-notes', 'Home by the north road.\n\nNobody lost.');
        // A count past the most the server holds: Set is away for it, with
        // its reason under it, and the form sent anyway (as a stale or
        // scripted page would) is refused, in words, on the panel.
        await openByHand(page, BY_HAND.daysCount);
        await page.locator('#expedition-days-set-count').evaluate((box) => box.removeAttribute('max'));
        await page.fill('#expedition-days-set-count', '10000');
        await expect(page.locator('#expedition-days-set')).toBeHidden();
        await expect(page.locator('#expedition-days-set-why')).toBeVisible();
        await untilAnswered(page, EXPEDITION_POSTS.days, () => (
            page.locator('#expedition-days-set-count').evaluate((box) => box.form.requestSubmit())
        ), { expectStatus: 400 });
        await expect(page.locator(`${DAYS_PANEL} [data-expedition-error]`)).toBeVisible();
        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            const refused = await violations(page);
            expect(refused, `${viewport.name}, refusal showing:\n${describe(refused)}`).toEqual([]);
        }

        await page.goto(dashboard);
        await endExpedition(page);
        await expect(page.locator('#expedition-notes-kept')).toBeVisible();
        // Reopen's question asked and the menu opened, so what an ended
        // expedition offers in both is read too.
        await page.click(REOPEN_EXPEDITION);
        await openExpeditionMenu(page);
        await expect(page.locator(CONFIRM_YES)).toBeVisible();
        await expect(page.locator('#expedition-delete')).toBeVisible();
        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            const ended = await violations(page);
            expect(ended, `${viewport.name}, ended:\n${describe(ended)}`).toEqual([]);
        }
    });

    test('the dashboard has no axe violations with a member and a monster dying, their saves waiting, and another dead', async ({ page }) => {
        test.setTimeout(120000);
        const member = uniqueName('Axe Member');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        expeditionName = uniqueName('Axe Fallen Expedition');
        const dashboard = await startExpedition(page, expeditionName);
        await addMember(page, member);
        const firstBeast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, firstBeast, 2);
        // The member's blow at the first chosen on the workbench, so its
        // boxes are drawn too.
        await chooseOnTheWorkbench(page, {
            actor: await fighterRef(partyCards(page).first()),
            target: await fighterRef(othersCards(page).first()),
        });
        // The member and the first beast deep enough below nothing to owe a
        // save, the second dead: set on the records, since which dice kill
        // is not this spec's to know.
        inTheDatabase(`
from expeditions.models import Expedition

expedition = Expedition.objects.get(name=${JSON.stringify(expeditionName)})
down, dead = expedition.figures.order_by("pk")
down.body_damage = down.body_maximum * 2
down.save(update_fields=["body_damage"])
dead.is_dead = True
dead.save(update_fields=["is_dead"])
character = expedition.party.memberships.get().character
character.fatigue_damage = character.pools()[0] * 2
character.save(update_fields=["fatigue_damage"])
`);
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        const total = (ref) => page.locator(`${saveRow(ref)}-total`);
        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            await page.goto(dashboard);
            // The saves over the page, and who is dying named at each place
            // that can make one due and on the card of each.
            await expect(page.locator(SAVE_ROW)).toHaveCount(2);
            await expect(page.locator(SAVES_WAITING)).toHaveCount(SAVES_PLACES.length + 2);
            await expect(page.locator('.expedition-figure form[action$="/combat/revive/"]')).toHaveCount(1);
            for (const summary of await figureCards(page).first().locator('details.expedition-control summary').all()) {
                await summary.click();
            }
            // One who lives beside one who dies, then a number no dice show.
            await total(memberRef).fill(String((await savesOf(page, memberRef)).lives.total));
            await total(beastRef).fill(String((await savesOf(page, beastRef)).dies.total));
            await expect(page.locator(saveRow(beastRef))).toHaveAttribute(GRAVE, '');
            const found = await violations(page);
            expect(found, `${viewport.name}:\n${describe(found)}`).toEqual([]);
            await total(memberRef).fill('2');
            await expect(page.locator(`${saveRow(memberRef)}-accept`)).toBeHidden();
            const impossible = await violations(page);
            expect(impossible, `${viewport.name}, impossible:\n${describe(impossible)}`).toEqual([]);
        }

        // Both made in one press: Undo says whom it takes back.
        for (const ref of [memberRef, beastRef]) {
            await total(ref).fill(String((await savesOf(page, ref)).lives.total));
        }
        await acceptEverySave(page);
        await expect(page.locator('#expedition-undo-with-it')).toBeVisible();
        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            const accepted = await violations(page);
            expect(accepted, `${viewport.name}, accepted:\n${describe(accepted)}`).toEqual([]);
        }
    });

    test('the combat workbench has no axe violations as a blow is chosen, rolled and written', async ({ page }) => {
        test.setTimeout(150000);
        const member = uniqueName('Axe Member');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        expeditionName = uniqueName('Axe Workbench Expedition');
        const dashboard = await startExpedition(page, expeditionName);
        await addMember(page, member);
        const firstBeast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, firstBeast, 1);
        const bench = page.locator(`${COMBAT} ${WORKBENCH}`);
        const outcome = bench.locator('#expedition-workbench-outcome');

        /** The workbench, as it stands, held to zero at each width. */
        const atEveryWidth = async (state) => {
            for (const viewport of VIEWPORTS) {
                await page.setViewportSize({ width: viewport.width, height: viewport.height });
                const found = await violations(page, { include: WORKBENCH });
                expect(found, `${viewport.name}, ${state}:\n${describe(found)}`).toEqual([]);
            }
        };

        // Nothing chosen: the roll waits, every control of it off (#581).
        await atEveryWidth('a roll that waits');

        // The member's blow at the beast chosen, no response: the boxes,
        // the options and responses, and the dice on.
        const memberRef = await fighterRef(partyCards(page).first());
        await chooseThePricedAttack(page, dashboard, {
            actor: memberRef,
            target: await fighterRef(othersCards(page).first()),
        });
        await atEveryWidth('a blow chosen');
        // The roll's box and each of its buttons are described by the verdict
        // and by the number needed, both on the page.
        const verdict = await bench.locator(`${WORKBENCH_ROLL}-verdict`).innerText();
        const needs = await bench.locator(`${WORKBENCH_ROLL}-needs`).innerText();
        expect(needs).not.toBe('');
        for (const control of ['total', 'again', 'accept', 'accept-all']) {
            await expect(bench.locator(`${WORKBENCH_ROLL}-${control}`), control)
                .toHaveAccessibleDescription(`${verdict} ${needs}`);
        }

        // A number no die shows: what accepts it off, and why.
        const roll = bench.locator(WORKBENCH_ROLL);
        await roll.locator('input[name="total"]').fill('0');
        await expect(roll.locator(`${WORKBENCH_ROLL}-accept`)).toBeDisabled();
        await atEveryWidth('a number the die cannot show');

        // A die held (a natural 20 always owes its confirm): the choices
        // locked with the reason above them, what is held, and Start over.
        await stateOnTheWorkbench(page, 20);
        await expect(bench.locator('#expedition-workbench-held')).toBeVisible();
        await atEveryWidth('a die held');

        // The rest typed. Each die is the least it can show, so the blow
        // cannot fell the beast, as a rolled one could on some throws: the
        // outcome written below stays the beast's whatever is thrown.
        while (await bench.locator(WORKBENCH_ROLL_THROWN).count()) {
            await stateOnTheWorkbench(page, await roll.locator('input[name="total"]').getAttribute('min'));
        }

        // Resolved: the outcome written above the choices, the damage set
        // by hand beside it, as the workbench moves on (issue #520).
        await expect(bench.locator('#expedition-workbench-last-blow')).toHaveAttribute('data-written', 'true');
        await expect(outcome).toHaveCount(0);
        await expect(bench.locator(DAMAGE_SET)).toBeVisible();
        await atEveryWidth('its outcome written');
        await openDamageSet(page);
        await atEveryWidth('its damage being set by hand');

        // Nobody the target for whoever the workbench is on: their own
        // options, and the responses off with their reason in their place.
        const { nobody } = onTheRecord(dashboard);
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-target').selectOption(nobody));
        await expect(bench.locator('#expedition-workbench-responses-why-not')).toBeVisible();
        await atEveryWidth('nobody the target');

        // One who has acted, chosen again; and the turn over (#583).
        await chooseAndPaint(page, () => bench.locator('#expedition-workbench-actor').selectOption(memberRef));
        await expect(bench.locator('#expedition-workbench-acted')).toBeVisible();
        await atEveryWidth('one who has acted');
        await acceptEveryInitiative(page);
        await setMonsterBody(page, 0);
        await expect(bench.locator(TURN_OVER)).toBeVisible();
        await atEveryWidth('the turn over');
    });

    test('the expedition list and the form that starts one have no axe violations', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        expeditionName = uniqueName('Axe Listed Expedition');
        await startExpedition(page, expeditionName);
        for (const path of [EXPEDITIONS_PATH, `${EXPEDITIONS_PATH}create/`]) {
            await page.goto(path);
            const found = await violations(page);
            expect(found, `${path}:\n${describe(found)}`).toEqual([]);
        }
    });
});

test.describe('the chrome and the Games Master page', () => {
    test('the signed-in chrome passes contrast on a plain page', async ({ page }) => {
        // .identity-since was #999 on white at 11.2px (2.84:1) and the
        // footer's links were #666 inside #888 with no underline (1.61:1),
        // on every page in the app (#709).
        await loginAs(page, TEST_USER);
        await page.goto('/tarmar/');

        const found = await violations(page);

        expect(found, describe(found)).toEqual([]);
    });

    test('the Games Master page has no axe violations', async ({ page }) => {
        await loginAs(page, TEST_USER);
        await page.goto('/tarmar/gm/');

        const found = await violations(page);

        expect(found, describe(found)).toEqual([]);
    });

    test('the panel tab strip fits its own controls', async ({ page }) => {
        // Four groups sharing 311px with flex: 1 gave each 78px, so the "+"
        // for Campaign was drawn over the final "n" and the "−" belonging to
        // Characters was not drawn at all (#699).
        await loginAs(page, TEST_USER);
        await page.goto('/tarmar/gm/');
        await page.waitForSelector('.gm-panel-tab-group');

        const clipped = await page.evaluate(() => {
            const groups = [...document.querySelectorAll('.gm-panel-tab-group')];
            return groups
                .map((group) => {
                    const tab = group.querySelector('.gm-panel-tab-button');
                    const split = group.querySelector('.gm-panel-split');
                    if (!tab || !split) return null;
                    const faults = [];
                    // The label ran under the split button: the "+" for
                    // Campaign was drawn on top of the final "n".
                    if (tab.scrollWidth > tab.clientWidth + 1) {
                        faults.push(`label clipped by ${Math.round(tab.scrollWidth - tab.clientWidth)}px`);
                    }
                    // And the "−" belonging to Characters was not drawn at
                    // all, because the group had no room left for it.
                    if (split.getBoundingClientRect().width < 1) {
                        faults.push('split control has no width');
                    }
                    return faults.length
                        ? `${tab.textContent.trim()}: ${faults.join(', ')}`
                        : null;
                })
                .filter(Boolean);
        });

        expect(clipped).toEqual([]);
    });

    test('the bestiary passes axe for the DM who can open it', async ({ page }) => {
        await loginAs(page, TEST_ADMIN);
        await page.goto('/tarmar/gm/bestiary/');

        const found = await violations(page);

        expect(found, describe(found)).toEqual([]);
    });
});

//: One session, so the chat header renders its rename field (#737).
const SEED_SESSION_FOR_FOCUS = `
from django.contrib.auth import get_user_model
from gm.models import GMSession
user = get_user_model().objects.get(username=${JSON.stringify(TEST_USER.username)})
session = GMSession.objects.create(user=user, name='Focus Ring Session')
print('SESSION', session.pk)
`.trim().replace(/\n/g, '; ');

/**
 * The focus indicator a control renders when a keyboard user reaches it.
 *
 * The Tab press is what makes the focus a keyboard focus: Chromium matches
 * `:focus-visible` on a scripted focus when the last interaction was a key,
 * and does not when it was a click. Tabbing all the way to a control on the
 * editor would take fifty presses and would say nothing extra.
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} selector - the control to focus.
 * @returns {Promise<{focusVisible: boolean, outline: number, shadow: string}>}
 *     whether `:focus-visible` matched, the outline's width in px (0 when the
 *     style is `none`), and the computed box-shadow.
 */
async function keyboardFocusIndicator(page, selector) {
    await page.keyboard.press('Tab');
    await page.locator(selector).first().focus();
    const measured = await page.evaluate((target) => {
        const element = document.activeElement;
        const style = getComputedStyle(element);
        return {
            isTarget: element.matches(target),
            focusVisible: element.matches(':focus-visible'),
            outline: style.outlineStyle === 'none' ? 0 : parseFloat(style.outlineWidth),
            shadow: style.boxShadow,
        };
    }, selector);
    expect(measured.isTarget, `${selector} did not take focus`).toBe(true);
    return measured;
}

/**
 * Assert a control shows a keyboard user where the focus is (#701, #737).
 *
 * Either an outline with width, or a box-shadow ring for the one control that
 * draws its own. A border tint is not an indicator: that is the swap #701
 * rejected sitewide, and it is what every rule this covers substituted.
 *
 * @param {import('@playwright/test').Page} page
 * @param {string} selector - the control to focus.
 */
async function expectFocusVisible(page, selector) {
    const measured = await keyboardFocusIndicator(page, selector);
    expect(measured.focusVisible, `${selector} does not match :focus-visible`).toBe(true);
    expect(
        measured.outline > 0 || (measured.shadow && measured.shadow !== 'none'),
        `${selector}: outline ${measured.outline}px, box-shadow ${measured.shadow}`
    ).toBe(true);
}

/*
 * #737: seven `outline: none` declarations outlived the sitewide rule #701
 * installed -- two in chat.css, one of them written into the `:focus-visible`
 * rule itself so the ring was removed from exactly the state it exists for,
 * and five in character-edit.css that had never been read. Six are gone; the
 * seventh stays because the skill name draws its own teal ring.
 *
 * Axe does not measure focus visibility, so the zero-violation tests above
 * were green throughout. These press a key and then read the computed style,
 * which is the only thing that can tell a ring from a border tint.
 */
test.describe('a keyboard user can see where the focus is', () => {
    test('the Games Master page shows the ring on the controls that suppressed it', async ({ page }) => {
        test.setTimeout(120000);
        // The rename field is only rendered for a session that exists, so the
        // page is opened on a seeded one.
        const sessionId = sessionIdFrom(readDjangoShell(SEED_SESSION_FOR_FOCUS));
        await loginAs(page, TEST_USER);
        await page.goto(`/tarmar/gm/?session=${sessionId}`);

        // The choice buttons appear when a GM reply ends in a numbered list
        // (#342). The stream is stubbed, as e2e/gm-choices.spec.js stubs it,
        // because the e2e run has no Ollama.
        const reply = 'The gate is barred.\n\n1. Knock\n2. Climb the wall';
        await page.route('**/tarmar/gm/stream/', async (route) => {
            await route.fulfill({
                status: 200,
                contentType: 'text/event-stream',
                body: sseBody(reply),
            });
        });
        await page.fill('#user-input', 'I approach the gate.');
        await untilAnswered(page, POSTS.turn, () => page.click('#send-btn'));
        await expect(page.locator('.choice-btn').first()).toBeVisible();

        // A choice button is a <button>, which base.css's
        // input/select/textarea rule does not reach, so chat.css gives it the
        // same gold ring by name.
        await expectFocusVisible(page, '.choice-btn');

        // The session rename field in the chat header: an <input>, so
        // base.css's sitewide rule paints it once chat.css stops suppressing.
        await page.locator('.session-name-input').waitFor({ state: 'visible' });
        await expectFocusVisible(page, '.session-name-input');
    });

    test('the character editor shows the ring on the fields that suppressed it', async ({ page, browser }) => {
        test.setTimeout(120000);
        // A Game Master's sheet, which carries every kind of field (#748).
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, uniqueName('Axe Focus'));

        for (const selector of [
            '.editable-field input',
            '.editable-field select',
            '[data-field="total_xp"] input',
        ]) {
            await expectFocusVisible(page, selector);
        }

        // The equipment row's notes field is drawn by character-edit.js once
        // there is something carried, so it needs a row first. Gear is bought
        // now (issue #757) and a rolled Rich character has no coin, so a Game
        // Master gives one first.
        const given = await postAsGameMaster(
            browser, `/tarmar/characters/${characterIdFromUrl(page)}/coin/`, { amount: 1 }
        );
        expect(given.status).toBe(200);
        await page.selectOption('#equipment-category', 'gear');
        await page.selectOption('#equipment-item', 'candle');
        await untilAnswered(page, POSTS.equipmentAdd, () => page.locator('#add-equipment-btn').click());
        await expect(page.locator('.equipment-row')).toHaveCount(1);

        await expectFocusVisible(page, '.equipment-row .item-notes input');
    });
});

/** What a keyboard can stop on, as a browser's Tab order reads it. */
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), '
    + 'select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';
/** Turns behind the long fight: more than the log's box holds at any width. */
const LONG_FIGHT_TURNS = 12;
/** Columns in the seeded reply's table, too many for a phone's width. */
const WIDE_TABLE_COLUMNS = 14;
/** Terms in the seeded reply's one line of code, far wider than the bubble. */
const LONG_CODE_TERMS = 120;

/**
 * A session of plain replies, a screen and more of them, ending in a reply
 * with a wide table and a long line of code; its id.
 * @param {string} name
 * @returns {number}
 */
function seedLongConversation(name) {
    return sessionIdFrom(readDjangoShell(`
from django.contrib.auth import get_user_model
from gm.models import GMSession
user = get_user_model().objects.get(username=${JSON.stringify(TEST_USER.username)})
heading = '| ' + ' | '.join(f'Heading {number}' for number in range(${WIDE_TABLE_COLUMNS})) + ' |'
rule = '|' + '---|' * ${WIDE_TABLE_COLUMNS}
cells = '| ' + ' | '.join(f'cell {number}' for number in range(${WIDE_TABLE_COLUMNS})) + ' |'
code = 'total = ' + ' + '.join(str(number) for number in range(${LONG_CODE_TERMS}))
fence = chr(96) * 3
history = []
for number in range(1, 30):
    history.append({'role': 'user', 'content': f'Player move {number}.'})
    history.append({'role': 'assistant', 'content': f'GM reply {number}, in plain words with nothing to click.'})
wide = chr(10).join([heading, rule, cells, '', fence, code, fence])
history.append({'role': 'assistant', 'content': wide})
session = GMSession.objects.create(user=user, name=${JSON.stringify(name)}, history=history)
print('SESSION', session.pk)
`));
}

/**
 * The box scrolls on ``axis``, and nothing in it is a place the Tab key can
 * stop: the state #380 was found in.
 * @param {import('@playwright/test').Locator} box
 * @param {'x'|'y'} axis
 * @param {string} [besides] - boxes inside it that are stops for the same
 *     reason, and are checked on their own.
 */
async function expectAScrollerWithNothingToStopOn(box, axis, besides) {
    const measured = await box.evaluate((element, [focusable, direction, own]) => ({
        overflows: direction === 'x'
            ? element.scrollWidth > element.clientWidth
            : element.scrollHeight > element.clientHeight,
        stops: [...element.querySelectorAll(focusable)]
            .filter((each) => !(own && each.matches(own)))
            .filter((each) => each.getClientRects().length > 0).length,
    }), [FOCUSABLE, axis, besides]);
    expect(measured).toEqual({ overflows: true, stops: 0 });
}

/**
 * With the focus on ``box``, a key scrolls it, and not the page around it.
 *
 * Each step starts from a box at rest, and leaves it at rest (tarmar-studio
 * #469). A key scrolls the box smoothly, over a few frames. Chromium loses a
 * key pressed just after a script moves the box while such a scroll is still
 * finishing. So the box is put at its end only once the last key's scroll is
 * over, and the key is pressed only once that move is over too. Both are
 * heard from the browser's ``scrollend``, not guessed at with a timeout.
 * @param {import('@playwright/test').Page} page
 * @param {import('@playwright/test').Locator} box
 * @param {{axis: 'x'|'y', key: string, from: 'start'|'end'}} how - the key
 *     pressed, and the end of the box it starts at.
 */
async function expectAKeyScrolls(page, box, { axis, key, from }) {
    const offset = axis === 'x' ? 'scrollLeft' : 'scrollTop';
    const start = await box.evaluate((element, [property, end]) => new Promise((resolve) => {
        const span = property === 'scrollLeft'
            ? element.scrollWidth - element.clientWidth
            : element.scrollHeight - element.clientHeight;
        const target = end === 'start' ? 0 : span;
        // Already there: nothing moves, so no scroll will end.
        if (Math.abs(element[property] - target) < 1) {
            resolve(element[property]);
            return;
        }
        element.addEventListener('scrollend', () => resolve(element[property]), { once: true });
        element[property] = target;
    }), [offset, from]);
    await expect(box).toBeFocused();
    // Listened for before the key goes down, so its end cannot be missed;
    // held in an object, as a handle to a bare promise waits for it.
    const keysScrollEnds = await box.evaluateHandle((element) => ({
        ended: new Promise((resolve) => {
            element.addEventListener('scrollend', () => resolve(), { once: true });
        }),
    }));
    await page.keyboard.press(key);
    const moved = () => box.evaluate((element, property) => element[property], offset);
    if (from === 'start') {
        await expect.poll(moved).toBeGreaterThan(start);
    } else {
        await expect.poll(moved).toBeLessThan(start);
    }
    await keysScrollEnds.evaluate((listening) => listening.ended);
    await keysScrollEnds.dispose();
}

/*
 * tarmar-studio #380: axe found the battle log a box that scrolls and that no
 * keyboard could reach, once the AI's scoring was hidden and nothing in it
 * could take the focus. Every check above ran on a page whose boxes did not
 * overflow, so none saw it. These build each box that scrolls with nothing
 * in it to stop on, at a width where it overflows, and press the keys.
 */
test.describe('a box that scrolls can be scrolled from the keyboard (tarmar-studio #380)', () => {
    test('the battle log, long and with the scoring hidden', async ({ page }) => {
        test.setTimeout(180000);
        const { battle } = seedLongFight(LONG_FIGHT_TURNS, uniqueName('Axe Log'));
        await loginAs(page, TEST_ADMIN);
        const desktop = VIEWPORTS.find((viewport) => viewport.name === 'desktop');
        await page.setViewportSize({ width: desktop.width, height: desktop.height });
        await page.goto(`/tarmar/battles/${battle}/`);

        const log = page.locator('#battle-log');
        const scoring = page.locator('#battle-log-scoring');
        await expect(scoring).not.toBeChecked();
        await expect(log).toHaveClass(/(^|\s)scoring-hidden(\s|$)/);
        await expectAScrollerWithNothingToStopOn(log, 'y');
        const found = await violations(page);
        expect(found, describe(found)).toEqual([]);

        // The next stop after the switch above it, named by its heading.
        await scoring.focus();
        await page.keyboard.press('Tab');
        await expect(log).toBeFocused();
        await expect(log).toHaveRole('region');
        await expect(log).toHaveAccessibleName(
            (await page.locator('#battle-log-heading').textContent()).trim()
        );
        await expectAKeyScrolls(page, log, { axis: 'y', key: 'PageDown', from: 'start' });
        await expectAKeyScrolls(page, log, { axis: 'y', key: 'Home', from: 'end' });
        await expectFocusVisible(page, '#battle-log');
    });

    test('the Games Master conversation and a reply\'s table and code on a phone', async ({ page }) => {
        test.setTimeout(120000);
        const sessionId = seedLongConversation(uniqueName('Axe Conversation'));
        await loginAs(page, TEST_USER);
        const phone = VIEWPORTS.find((viewport) => viewport.name === 'phone');
        await page.setViewportSize({ width: phone.width, height: phone.height });
        await page.goto(`/tarmar/gm/?session=${sessionId}`);

        const tableSelector = '#messages .message-content table';
        const codeSelector = '#messages .message-content pre';
        const conversation = page.locator('#messages');
        const table = page.locator(tableSelector);
        const code = page.locator(codeSelector);
        await expect(code).toBeVisible();
        await expectAScrollerWithNothingToStopOn(conversation, 'y', `${tableSelector}, ${codeSelector}`);
        for (const box of [table, code]) {
            await expect(box).toHaveAttribute('tabindex', '0');
            await expectAScrollerWithNothingToStopOn(box, 'x');
        }
        const found = await violations(page, { include: '#messages' });
        expect(found, describe(found)).toEqual([]);

        await expect(conversation).toHaveRole('region');
        await expect(conversation).toHaveAccessibleName(/\S/);
        await expectFocusVisible(page, '#messages');
        await expectAKeyScrolls(page, conversation, { axis: 'y', key: 'Home', from: 'end' });
        for (const [box, selector] of [[table, tableSelector], [code, codeSelector]]) {
            await expectFocusVisible(page, selector);
            await expectAKeyScrolls(page, box, { axis: 'x', key: 'ArrowRight', from: 'start' });
        }
    });
});

test.describe('the way from signing in to the journal (issues #786, #827, #828, #924, #952)', () => {
    test('the journal page and its Play buttons pass at every width', async ({ page }) => {
        test.setTimeout(120000);
        await loginAs(page, TEST_USER);
        await createNamedCharacter(page, uniqueName('Axe Home'));

        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            await page.goto('/tarmar/journal/');
            await expect(page.locator('#journal .play-with-gm').first()).toBeVisible();
            const found = await violations(page);
            expect(found, `${viewport.name}:\n${describe(found)}`).toEqual([]);
        }
    });

    test('the empty journal passes too', async ({ page }) => {
        await loginAs(page, TEST_WATCHER);
        await page.goto('/tarmar/journal/');
        await expect(page.locator('#journal-first-character')).toBeVisible();

        const found = await violations(page);

        expect(found, describe(found)).toEqual([]);
    });

    for (const [role, account] of [['a player', TEST_USER], ['a Game Master', TEST_ADMIN]]) {
        test(`the creation page and its name fields pass at every width for ${role}`, async ({ page }) => {
            test.setTimeout(120000);
            await loginAs(page, account);
            for (const viewport of VIEWPORTS) {
                await page.setViewportSize({ width: viewport.width, height: viewport.height });
                await page.goto('/tarmar/characters/create/');
                await expect(page.locator('#roll-name')).toBeVisible();
                const found = await violations(page);
                expect(found, `${viewport.name}:\n${describe(found)}`).toEqual([]);
            }
        });
    }

    test('a refused name on the creation page passes', async ({ page }) => {
        await loginAs(page, TEST_USER);
        await page.goto('/tarmar/characters/create/');
        await page.fill('#roll-name', 'Wren\u{1F525}');
        await page.click('button:has-text("Roll a New Character")');
        await expect(page.locator('#point-buy-server-error')).toBeVisible();

        const found = await violations(page);

        expect(found, describe(found)).toEqual([]);
    });

    test("the sheet's Play with the Game Master control passes at every width", async ({ page }) => {
        test.setTimeout(120000);
        await loginAs(page, TEST_USER);
        await createNamedCharacter(page, uniqueName('Axe Play'));
        const sheetUrl = page.url();

        for (const viewport of VIEWPORTS) {
            await page.setViewportSize({ width: viewport.width, height: viewport.height });
            await page.goto(sheetUrl);
            await expect(page.locator('form.play-with-gm')).toBeVisible();
            const found = await violations(page, { include: 'form.play-with-gm' });
            expect(found, `${viewport.name}:\n${describe(found)}`).toEqual([]);
        }
    });
});

test.describe('Battle roster — a downed figure and the notes on its card (issue #16)', () => {
    /**
     * The roster's contrast, checked by axe, and what it measured for each
     * piece of text on the downed card, kept as annotations on the test.
     */
    async function rosterContrast(page, testInfo, step) {
        const results = await new AxeBuilder({ page })
            .include('#battle-roster')
            .withRules(['color-contrast'])
            .analyze();
        const unmeasured = (results.incomplete.find((rule) => rule.id === 'color-contrast') || { nodes: [] }).nodes;
        unmeasured.forEach((node) => {
            testInfo.annotations.push({
                type: `contrast ${step} unmeasured`,
                description: `${node.target.join(' ')} ${(node.any[0] && node.any[0].message) || ''}`,
            });
        });
        const measured = (results.passes.find((rule) => rule.id === 'color-contrast') || { nodes: [] }).nodes;
        measured.forEach((node) => {
            const data = node.any[0] && node.any[0].data;
            testInfo.annotations.push({
                type: `contrast ${step}`,
                description: `${node.target.join(' ')} ${data ? `${data.contrastRatio}:1 (${data.fgColor} on ${data.bgColor})` : ''}`,
            });
        });
        return results.violations;
    }

    // The battle and the refusal's words, made and read here, outside the
    // test's time budget: a Django shell's boot is a second on a quiet
    // machine and seven under load, and the setup page's walk, the turn and
    // the shell downing the figure ran the test out of its 30 s (issues #462,
    // #473). Each run of the test, a --repeat-each copy or a retry, starts a
    // worker of its own and so a battle of its own.
    let fight;
    let nameTaken;
    test.beforeAll(() => {
        fight = seedDownedFight(uniqueName('E2E Down contrast'));
        nameTaken = refusal('battle', 'services', 'name_taken');
    });

    test('passes color-contrast with a "renamed meanwhile" note and a refusal on it', async ({ page }, testInfo) => {
        const { battleId, downedId, otherName } = fight;
        await loginAs(page, TEST_ADMIN);
        await page.goto(`/tarmar/battles/${battleId}/`);
        const down = page.locator(`#battle-roster [data-combatant="${downedId}"]`);
        await expect(down).toHaveClass(/is-down/);

        // A rename begun on it, and the figure renamed meanwhile elsewhere:
        // the next poll redraws the roster with the note under the field.
        await down.locator('.combatant-name').click();
        await page.locator('.combatant-rename-input').fill('Down and out');
        await down.evaluate((node) => { node.dataset.beforePoll = 'yes'; });
        await renameElsewhereAndAwaitPoll(page, battleId, downedId, 'Renamed Elsewhere');
        await expect(page.locator('#battle-roster [data-before-poll]')).toHaveCount(0);
        await expect(down.locator('.rename-changed-note')).toBeVisible();
        const withChangedNote = await rosterContrast(page, testInfo, 'renamed-meanwhile');
        expect(withChangedNote, describe(withChangedNote)).toEqual([]);

        // Refused: the name another figure already has.
        await page.locator('.combatant-rename-input').fill(otherName);
        await untilAnswered(page, POSTS.battleRename, () => page.keyboard.press('Enter'), { expectStatus: 400 });
        await expect(down.locator('.roster-rename-note')).toContainText(nameTaken);
        const withRefusal = await rosterContrast(page, testInfo, 'refusal');
        expect(withRefusal, describe(withRefusal)).toEqual([]);
    });
});
