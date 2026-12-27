/**
 * The survival saves waiting to be accepted on the adventure dashboard (issue
 * #561): one for each fighter dying, thrown as it falls due and shown over the
 * rest of the page, in a fight and out of one. Each says whether its fighter
 * lives or dies before Accept is pressed, Roll throws one again, a number
 * typed over it is what a player's dice showed, and one Accept all takes every
 * one as it stands.
 *
 * Which numbers save and which kill is never worked out here: the page is held
 * to the words the server sent with each roll and to what its records keep.
 * Every outcome a test asserts is of a number typed or of dice pinned.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter, scrollsSideways,
} = require('./fixtures');
const { pinDice } = require('./dice');
const { readDjangoJson } = require('./django');
const { uniqueName } = require('./unique-name');
const {
    PHONE_SCREEN, SMALL_PHONE_SCREEN, TABLET_SCREEN, LAPTOP_SCREEN, inEitherFont, expectTouchTarget,
} = require('./phone-layout');
const {
    EXPEDITION_POSTS, startExpedition, throwOtherNumbers, throwTheFirstNumbers, NEAR_THE_TOP, standAt, SEED_OF_A_THIRD_SET, thrownFor, addMember, addBeastNamed, deleteExpeditionsNamed, expeditionIdOf,
    armWithASword, partyCards, othersCards, fighterRef, untilPainted, setFatigue, setMonsterBody, memberRow,
    fatigueOf, LOG_ENTRY, SAVES_PANEL, SAVE_ROLLS, SAVE_ROW, SAVES_WAITING, SAVES_PLACES, GRAVE,
    savesLink, tabWhileAnAcceptIsAwaited, DOUBLE_PRESS_DAY, acceptWithADoublePress, figureCards,
    saveRow, savesWaiting, savesOf, acceptSave, acceptEverySave, rollSaveWithSeed, daysThatMeetNothing,
} = require('./expedition');

const ACCEPT_ALL = `${SAVE_ROLLS}-accept-all`;
const WHY_NOT = `${SAVE_ROLLS}-why-not`;
const NEXT_TURN = '#expedition-next-turn';
const DAYS_MORE = '#expedition-days-more';
const UNDO = '#expedition-undo';
const REFUSAL = `${SAVES_PANEL} [data-expedition-error]`;
/** A seed the site's dice are pinned to, whatever they show. */
const SOME_SEED = 427;

/**
 * What the records hold: who is dead, by ref; how many saves the log keeps;
 * the lines Undo would take back in one press, the first of them its own; and
 * the 3d6 the seed throws for a save.
 */
function kept(dashboard) {
    return readDjangoJson(`
import json
from characters.services import SURVIVAL_SAVE_DICE
from common.rolling import Roller
from expeditions import undo
from expeditions.combat import seats_at_the_table
from expeditions.models import KIND_SURVIVAL_SAVE, Expedition
from expeditions.seating import fall_of, seat_ref, seated

expedition = Expedition.objects.get(pk=${expeditionIdOf(dashboard)})
offered = undo.offer(expedition)
print("SAVES_KEPT " + json.dumps({
    "dead": {seat_ref(seat): fall_of(seated(seat, 1)).is_dead for seat in seats_at_the_table(expedition)},
    "saves": expedition.events.filter(kind=KIND_SURVIVAL_SAVE, undone_at__isnull=True).count(),
    "withIt": list(offered.with_it) if offered else [],
    "lastStands": offered.last_stands if offered else "",
    "seeded": Roller(seed=${SOME_SEED}).roll(SURVIVAL_SAVE_DICE, purpose="").total,
}))
`, 'SAVES_KEPT');
}

test.describe('The survival saves waiting to be accepted', () => {
    /** The expeditions each test starts, deleted when the test is over. */
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /**
     * A member and a beast at the table, both dying, in no fight.
     * @returns {Promise<{dashboard: string, member: string, memberRef: string, beastRef: string, whole: number}>}
     *     whole: the member's most Fatigue.
     */
    async function twoDying(page, prefix) {
        const member = uniqueName('Swordhand');
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        armWithASword(member);
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        const memberRef = await fighterRef(partyCards(page).first());
        const beastRef = await fighterRef(othersCards(page).first());
        await expect(page.locator(SAVE_ROW)).toHaveCount(0);

        // A wound's own answer shows the save it made due.
        const { maximum: whole } = await fatigueOf(memberRow(page, member));
        await setFatigue(page, member, -whole);
        expect(Object.keys(await savesWaiting(page))).toEqual([memberRef]);
        const most = await page.locator('.expedition-figure input[name="body"]').first().getAttribute('max');
        await setMonsterBody(page, -Number(most));
        expect(Object.keys(await savesWaiting(page))).toEqual([memberRef, beastRef]);
        return {
            dashboard, member, memberRef, beastRef, whole,
        };
    }

    const part = (page, ref, name) => page.locator(`${saveRow(ref)}-${name}`);
    const type = (page, ref, total) => part(page, ref, 'total').fill(String(total));

    test('in a fight: one made and one a death, each said before Accept and only then so', async ({ page }) => {
        test.setTimeout(150000);
        const {
            dashboard, member, memberRef, beastRef,
        } = await twoDying(page, 'E2E Saves one by one');
        // Next turn asks for the turn's own saves, in its answer.
        await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
        expect(Object.keys(await savesWaiting(page))).toEqual([memberRef, beastRef]);
        // They stand over the rest of the page, whoever is dying named at each
        // place where a press can make one due, with a link to them, and each
        // on their own card, with a link to theirs.
        const saves = await page.locator(SAVES_PANEL).boundingBox();
        expect(saves.y + saves.height).toBeLessThanOrEqual((await page.locator('.expedition-grid').boundingBox()).y);
        for (const place of SAVES_PLACES) {
            await expect(page.locator(savesLink(place))).toContainText(member);
            // The saves are over the rest, out of sight from here.
            await standAt(page, savesLink(place), NEAR_THE_TOP);
            await page.click(savesLink(place));
            await expect(page.locator(SAVE_ROLLS)).toBeInViewport();
            await expect(page.locator(SAVE_ROLLS)).toBeFocused();
        }
        for (const [card, ref] of [[memberRow(page, member), memberRef], [figureCards(page).first(), beastRef]]) {
            await card.locator(savesLink(ref)).click();
            await expect(page.locator(saveRow(ref))).toBeFocused();
        }

        const words = await savesOf(page, memberRef);
        expect(words.lives.words).toContain(member);
        expect(words.dies.words).toContain(member);
        expect(words.dies.words).not.toBe(words.lives.words);
        const row = page.locator(saveRow(memberRef));
        await type(page, memberRef, words.dies.total);
        await expect(part(page, memberRef, 'verdict')).toHaveText(words.dies.words);
        await expect(row).toHaveAttribute(GRAVE, '');
        await type(page, memberRef, words.lives.total);
        await expect(part(page, memberRef, 'verdict')).toHaveText(words.lives.words);
        await expect(row).not.toHaveAttribute(GRAVE);
        await acceptSave(page, memberRef);
        const line = page.locator(LOG_ENTRY).first();
        await expect(line).toHaveAttribute('data-event-kind', 'survival_save');
        await expect(line).toContainText(member);
        expect(kept(dashboard)).toMatchObject({ dead: { [memberRef]: false, [beastRef]: false }, saves: 1 });

        // The other's is a death, and nobody is dead of it until Accept.
        const { dies } = await savesOf(page, beastRef);
        await type(page, beastRef, dies.total);
        await expect(part(page, beastRef, 'verdict')).toHaveText(dies.words);
        await expect(page.locator(saveRow(beastRef))).toHaveAttribute(GRAVE, '');
        await expect(page.locator('form[action$="/combat/revive/"]')).toHaveCount(0);
        await acceptSave(page, beastRef);
        expect(kept(dashboard)).toMatchObject({ dead: { [memberRef]: false, [beastRef]: true }, saves: 2 });
        await expect(page.locator('.expedition-figure form[action$="/combat/revive/"]')).toHaveCount(1);
        await expect(page.locator(SAVE_ROLLS)).toHaveCount(0);
        await expect(page.locator(SAVES_WAITING)).toHaveCount(0);
        // The keyboard is where the fight goes on, on a heading, which no
        // press works.
        await expect(page.locator('#expedition-combat-heading')).toBeFocused();
    });

    test('Roll throws one again with no line written, and a refresh shows the same dice', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, memberRef, beastRef } = await twoDying(page, 'E2E Saves refresh');
        const { seeded } = kept(dashboard);
        const lines = await page.locator(LOG_ENTRY).count();
        const thrown = await savesWaiting(page);
        await type(page, beastRef, seeded === 3 ? 4 : 3);
        const typed = (await savesWaiting(page))[beastRef];
        await rollSaveWithSeed(page, memberRef, SOME_SEED);
        // The number typed beside it stands.
        expect(await savesWaiting(page)).toEqual({ [memberRef]: seeded, [beastRef]: typed });
        expect(await thrownFor(page, saveRow(beastRef))).toBe(thrown[beastRef]);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines);
        await throwOtherNumbers(page);
        await page.reload();
        expect(await savesWaiting(page)).toEqual({ ...thrown, [memberRef]: seeded });
        expect(kept(dashboard).saves).toBe(0);
    });

    test('Accept all takes one made and one a death together, and the death stands', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, memberRef, beastRef } = await twoDying(page, 'E2E Saves together');
        await type(page, memberRef, (await savesOf(page, memberRef)).lives.total);
        await type(page, beastRef, (await savesOf(page, beastRef)).dies.total);
        await expect(page.locator(`${SAVE_ROLLS} [${GRAVE}]`)).toHaveCount(1);
        const lines = await page.locator(LOG_ENTRY).count();
        await acceptEverySave(page);
        await expect(page.locator(LOG_ENTRY)).toHaveCount(lines + 2);
        const { dead, saves, lastStands } = kept(dashboard);
        expect({ dead, saves }).toEqual({ dead: { [memberRef]: false, [beastRef]: true }, saves: 2 });
        // A death is not undone, and Undo's offer says so.
        expect(lastStands).not.toBe('');
        await expect(page.locator('#expedition-undo-would')).toHaveText(lastStands);
    });

    test('Undo names everybody a press takes back, and takes them back together', async ({ page }) => {
        test.setTimeout(120000);
        const {
            dashboard, member, memberRef, beastRef,
        } = await twoDying(page, 'E2E Saves undone');
        const thrown = await savesWaiting(page);
        for (const ref of [memberRef, beastRef]) {
            await type(page, ref, (await savesOf(page, ref)).lives.total);
        }
        await acceptEverySave(page);
        const { saves, withIt } = kept(dashboard);
        expect(saves).toBe(2);
        expect(withIt).toHaveLength(1);
        const together = page.locator('#expedition-undo-with-it');
        await expect(together.locator('li')).toHaveText(withIt);
        const said = `${await page.locator('#expedition-undo-would').textContent()} ${withIt[0]}`;
        expect(said).toContain(member);
        await expect(page.locator(UNDO)).toHaveAccessibleDescription(new RegExp(
            withIt[0].replace(/[.*+?^${}()|[\]\\]/g, '\\$&'),
        ));
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(UNDO));
        expect(kept(dashboard).saves).toBe(0);
        await expect(together).toHaveCount(0);
        expect(Object.keys(await savesWaiting(page))).toEqual(Object.keys(thrown));
    });

    test('a number the dice cannot show holds back its own row and Accept all, and says why', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, memberRef, beastRef } = await twoDying(page, 'E2E Saves impossible');
        const why = await page.locator(saveRow(memberRef)).getAttribute('data-cannot-show');
        const thrown = await savesWaiting(page);
        await throwOtherNumbers(page);
        await expect(page.locator(WHY_NOT)).toBeHidden();
        for (const wrong of ['2', '19', '']) {
            await type(page, memberRef, wrong);
            await expect(part(page, memberRef, 'verdict')).toHaveText(why);
            await expect(page.locator(saveRow(memberRef))).not.toHaveAttribute(GRAVE);
            await expect(part(page, memberRef, 'accept')).toBeDisabled();
            await expect(page.locator(ACCEPT_ALL)).toBeDisabled();
            await expect(page.locator(WHY_NOT)).toBeVisible();
        }
        // The other row goes on, and the reason stands beside this one.
        await type(page, beastRef, (await savesOf(page, beastRef)).lives.total);
        await acceptSave(page, beastRef);
        await expect(page.locator(ACCEPT_ALL)).toBeDisabled();
        await expect(page.locator(WHY_NOT)).toBeVisible();
        expect(await thrownFor(page, saveRow(memberRef))).toBe(thrown[memberRef]);
        // Put right, both are on again and the reason is gone.
        await type(page, memberRef, (await savesOf(page, memberRef)).lives.total);
        await expect(page.locator(WHY_NOT)).toBeHidden();
        await acceptEverySave(page);
        expect(kept(dashboard)).toMatchObject({ dead: { [memberRef]: false, [beastRef]: false }, saves: 2 });
    });

    test('a wound in another tab: Accept as first drawn is refused, and the page shows the new save', async ({ page, context }) => {
        test.setTimeout(150000);
        const {
            dashboard, member, memberRef, beastRef, whole,
        } = await twoDying(page, 'E2E Saves wounded');
        const other = await context.newPage();
        // The new save is thrown for the other tab: this page, on numbers of
        // its own, shows the same only if the server kept that one roll.
        await throwOtherNumbers(page, SEED_OF_A_THIRD_SET);
        await throwOtherNumbers(other);
        const thrown = await savesWaiting(page);
        await other.goto(dashboard);
        expect(await savesWaiting(other)).toEqual(thrown);
        const before = await savesOf(page, memberRef);
        await type(page, memberRef, before.lives.total);
        await type(page, beastRef, 3);
        await setFatigue(other, member, -whole - 1);

        await acceptSave(page, memberRef, { expectStatus: 409 });
        const refusal = page.locator(REFUSAL);
        await expect(refusal).toBeVisible();
        await expect(refusal.locator('[data-expedition-error-text]')).not.toBeEmpty();
        expect(kept(dashboard).saves).toBe(0);
        // The save for these wounds is another roll; the beast's is as it
        // was, with the number typed for it.
        const now = await savesWaiting(page);
        expect(Object.keys(now)).toEqual([memberRef, beastRef]);
        expect(now[memberRef]).toBe((await savesWaiting(other))[memberRef]);
        expect(now[beastRef]).toBe(3);
        for (const tab of [page, other]) {
            expect(await thrownFor(tab, saveRow(beastRef))).toBe(thrown[beastRef]);
        }

        // Healed in the other tab, nothing is owed there; here the old roll
        // is refused, and gone.
        await setFatigue(other, member, 1);
        expect(Object.keys(await savesWaiting(other))).toEqual([beastRef]);
        await acceptSave(page, memberRef, { expectStatus: 409 });
        expect(Object.keys(await savesWaiting(page))).toEqual([beastRef]);
        expect(kept(dashboard).saves).toBe(0);
        await other.close();
    });

    test('out of a fight, +1 day asks each of them for another', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, memberRef, beastRef } = await twoDying(page, 'E2E Saves by the day');
        for (const ref of [memberRef, beastRef]) {
            await type(page, ref, (await savesOf(page, ref)).lives.total);
        }
        await acceptEverySave(page);
        await expect(page.locator(SAVES_WAITING)).toHaveCount(0);

        await pinDice(page, '**/days/', daysThatMeetNothing().seed);
        await standAt(page, DAYS_MORE);
        await untilPainted(page, EXPEDITION_POSTS.days, () => page.click(DAYS_MORE));
        expect(Object.keys(await savesWaiting(page))).toEqual([memberRef, beastRef]);
        await expect(page.locator(savesLink('days'))).toBeInViewport();
        await type(page, memberRef, (await savesOf(page, memberRef)).lives.total);
        await acceptSave(page, memberRef);
        await type(page, beastRef, (await savesOf(page, beastRef)).dies.total);
        await acceptSave(page, beastRef);
        expect(kept(dashboard)).toMatchObject({ dead: { [memberRef]: false, [beastRef]: true }, saves: 4 });
    });

    test('a double press of Accept takes the one save, and never the death that moves up', async ({ page }) => {
        test.setTimeout(240000);
        await page.clock.install({ time: DOUBLE_PRESS_DAY });
        const { dashboard, memberRef, beastRef } = await twoDying(page, 'E2E Saves double press');
        let saves = 0;
        for (const by of ['click', 'Enter']) {
            for (const late of [false, true]) {
                await type(page, memberRef, (await savesOf(page, memberRef)).lives.total);
                const deadly = (await savesOf(page, beastRef)).dies.total;
                const thrown = await thrownFor(page, saveRow(beastRef));
                await type(page, beastRef, deadly);
                await throwOtherNumbers(page);
                await acceptWithADoublePress(page, {
                    row: saveRow(memberRef), next: saveRow(beastRef), post: EXPEDITION_POSTS.fighterSave, by, late, hour: saves + 1,
                });
                await expect(page.locator(saveRow(beastRef))).toHaveAttribute(GRAVE, '');
                await expect(part(page, beastRef, 'total')).toHaveValue(String(deadly));
                expect(await thrownFor(page, saveRow(beastRef))).toBe(thrown);
                await throwTheFirstNumbers(page);
                saves += 1;
                expect(kept(dashboard)).toMatchObject({ dead: { [memberRef]: false, [beastRef]: false }, saves });
                // The next turn asks both again.
                await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
                expect(Object.keys(await savesWaiting(page))).toEqual([memberRef, beastRef]);
            }
        }
    });

    test('a double press of the last Accept, or of Accept all, presses nothing that moves up', async ({ page }) => {
        test.setTimeout(240000);
        await page.clock.install({ time: DOUBLE_PRESS_DAY });
        const { dashboard, member, memberRef, beastRef } = await twoDying(page, 'E2E Saves double press last');
        let hour = 0;
        for (const by of ['click', 'Enter']) {
            for (const late of [false, true]) {
                for (const button of ['accept', 'accept-all']) {
                    hour += 1;
                    for (const ref of [memberRef, beastRef]) {
                        await type(page, ref, (await savesOf(page, ref)).lives.total);
                    }
                    if (button === 'accept') await acceptSave(page, memberRef);
                    await acceptWithADoublePress(page, {
                        row: saveRow(beastRef),
                        control: button === 'accept' ? `${saveRow(beastRef)}-accept` : ACCEPT_ALL,
                        after: hour === 1 ? '#expedition-days-heading' : '#expedition-combat-heading',
                        post: EXPEDITION_POSTS.fighterSave, by, late, hour,
                    });
                    expect(kept(dashboard).saves).toBe(hour * 2);
                    await expect(memberRow(page, member)).toBeVisible();
                    await untilPainted(page, EXPEDITION_POSTS.nextTurn, () => page.click(NEXT_TURN));
                }
            }
        }
    });

    test('while an Accept is awaited nothing is heard, and Tab keeps its place', async ({ page }) => {
        test.setTimeout(120000);
        const { memberRef, beastRef } = await twoDying(page, 'E2E Saves awaited');
        await type(page, memberRef, (await savesOf(page, memberRef)).lives.total);
        await tabWhileAnAcceptIsAwaited(page, {
            row: saveRow(memberRef),
            post: EXPEDITION_POSTS.fighterSave,
            tabbedTo: `${saveRow(beastRef)}-again`,
            then: `${saveRow(beastRef)}-again`,
        });
    });

    test('whoever newly owes a save is named in the live status, whatever made it due', async ({ page, context }) => {
        test.setTimeout(150000);
        const {
            dashboard, member, memberRef, whole,
        } = await twoDying(page, 'E2E Saves said');
        const status = page.locator('[data-expedition-status]');
        const beast = await page.locator('.expedition-figure-name').first().textContent();
        // The wound that made the beast's due says so, and not the member's,
        // which the page was showing.
        await expect(status).toContainText(beast);
        await expect(status).not.toContainText(member);
        // The member healed, then wounded again in another tab: this page's
        // next press, which heals the beast and says nothing of the member
        // itself, names the save that is new to it.
        await setFatigue(page, member, 1);
        const other = await context.newPage();
        await other.goto(dashboard);
        await setFatigue(other, member, -whole);
        await other.close();
        await setMonsterBody(page, 1);
        expect(Object.keys(await savesWaiting(page))).toEqual([memberRef]);
        await expect(status).toContainText(beast);
        await expect(status).toContainText(member);
    });

    test('the keyboard alone: from one Accept to the next', async ({ page }) => {
        test.setTimeout(120000);
        const { dashboard, memberRef, beastRef } = await twoDying(page, 'E2E Saves keyboard');
        const made = String((await savesOf(page, memberRef)).lives.total);
        const death = String((await savesOf(page, beastRef)).dies.total);
        const press = (key, post) => untilPainted(page, post, () => page.keyboard.press(key));

        await part(page, memberRef, 'again').focus();
        await press('Enter', EXPEDITION_POSTS.reroll);
        await expect(part(page, memberRef, 'again')).toBeFocused();
        await page.keyboard.press('Tab');
        await expect(part(page, memberRef, 'total')).toBeFocused();
        await page.keyboard.press('ControlOrMeta+a');
        await page.keyboard.type(made);
        // Enter in the box accepts it, and the keyboard is on the next row
        // itself, where Tab goes to its Roll and then its box.
        await press('Enter', EXPEDITION_POSTS.fighterSave);
        await expect(page.locator(saveRow(beastRef))).toBeFocused();
        await page.keyboard.press('Tab');
        await expect(part(page, beastRef, 'again')).toBeFocused();
        await page.keyboard.press('Tab');
        await expect(part(page, beastRef, 'total')).toBeFocused();
        await page.keyboard.press('ControlOrMeta+a');
        await page.keyboard.type(death);
        await page.keyboard.press('Tab');
        await expect(part(page, beastRef, 'accept')).toBeFocused();
        await page.keyboard.press('Tab');
        await expect(page.locator(ACCEPT_ALL)).toBeFocused();
        await press('Space', EXPEDITION_POSTS.fighterSave);
        // In no fight, on to the days.
        await expect(page.locator('#expedition-days-heading')).toBeFocused();
        expect(kept(dashboard)).toMatchObject({ dead: { [memberRef]: false, [beastRef]: true }, saves: 2 });
    });

    test('tall enough to touch, a death marked by more than colour, and nothing past the edge of any screen', async ({ page }) => {
        test.setTimeout(150000);
        const { memberRef, beastRef } = await twoDying(page, 'E2E Saves widths');
        await type(page, memberRef, (await savesOf(page, memberRef)).lives.total);
        await type(page, beastRef, (await savesOf(page, beastRef)).dies.total);
        const drawnAs = (ref) => part(page, ref, 'verdict').evaluate((line) => {
            const { fontWeight, borderLeftWidth } = getComputedStyle(line);
            return { weight: Number(fontWeight), bar: parseFloat(borderLeftWidth) };
        });
        const [lives, dies] = [await drawnAs(memberRef), await drawnAs(beastRef)];
        expect(dies.weight).toBeGreaterThan(lives.weight);
        expect(dies.bar).toBeGreaterThan(lives.bar);
        for (const screen of [LAPTOP_SCREEN, TABLET_SCREEN, PHONE_SCREEN, SMALL_PHONE_SCREEN]) {
            await page.setViewportSize(screen);
            await inEitherFont(page, async (font) => {
                const at = `at ${screen.width}px${font}`;
                expect(await scrollsSideways(page), `the page scrolls sideways ${at}`).toBe(false);
                for (const ref of [memberRef, beastRef]) {
                    for (const name of ['label', 'again', 'total', 'accept', 'verdict']) {
                        const drawn = await part(page, ref, name).boundingBox();
                        expect(drawn.x, `${name} starts on the screen ${at}`).toBeGreaterThanOrEqual(0);
                        expect(drawn.x + drawn.width, `${name} ends on the screen ${at}`).toBeLessThanOrEqual(screen.width);
                    }
                    if (screen.width <= TABLET_SCREEN.width) {
                        for (const name of ['again', 'total', 'accept']) {
                            await expectTouchTarget(part(page, ref, name), `${name} ${at}`);
                        }
                    }
                }
                if (screen.width <= TABLET_SCREEN.width) {
                    await expectTouchTarget(page.locator(ACCEPT_ALL), `Accept all ${at}`);
                    for (const link of await page.locator(`${SAVES_WAITING} a`).all()) {
                        await expectTouchTarget(link, `the link to the saves ${at}`);
                    }
                }
            });
        }
    });
});
