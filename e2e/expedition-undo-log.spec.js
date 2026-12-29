/**
 * The entry Undo is at, in the adventure dashboard's log (tarmar-studio #592):
 * one entry only, bold and said in words when Undo would take it back, with the
 * reason under it when Undo is stopped there further down the list, marked
 * again after every change, and in reach however many newer lines stand over
 * it. A member who leaves on the party's own page does not stop Undo, and End
 * combat from a page of another turn ends nothing.
 */

const {
    test, expect, loginAs, TEST_ADMIN, createNamedCharacter,
} = require('./fixtures');
const { uniqueName } = require('./unique-name');
const {
    EXPEDITION_POSTS, startExpedition, addMember, addBeastNamed, deleteExpeditionsNamed,
    partyCards, othersCards, fighterRef, inTheDatabase, COMBAT, CONFIRM_YES, CONFIRM_PANEL, LOG_ENTRY,
    doOnTheWorkbench, memberRow, setFatigue, untilPainted, beginNextTurn,
} = require('./expedition');

const MARKED = `${LOG_ENTRY}.expedition-log-next, ${LOG_ENTRY}.expedition-log-stopped`;
const WOULD = '#expedition-undo-would';
const STOPPED = '#expedition-undo-stopped';
const SHOW = '.expedition-undo-show';
const PHONE = { width: 390, height: 844 };

/** How heavy the letters of each entry's line are, by its number. */
const weights = (page) => page.locator(LOG_ENTRY).evaluateAll((entries) => Object.fromEntries(
    entries.map((entry) => [
        entry.dataset.eventSequence,
        Number(getComputedStyle(entry.querySelector('.expedition-log-line')).fontWeight),
    ]),
));

test.describe('The entry Undo is at, in the log', () => {
    let expeditionNames = [];

    test.afterEach(() => {
        expeditionNames.forEach(deleteExpeditionsNamed);
        expeditionNames = [];
    });

    /** A dashboard with a member and a beast. */
    async function aTable(page, prefix) {
        const member = uniqueName('Undone');
        const name = uniqueName(prefix);
        expeditionNames.push(name);
        await loginAs(page, TEST_ADMIN);
        await createNamedCharacter(page, member);
        const dashboard = await startExpedition(page, name);
        await addMember(page, member);
        const beast = await page.locator('#expedition-beast-names option').first().getAttribute('value');
        await addBeastNamed(page, beast, 1);
        return {
            name, member, beast, dashboard,
            memberRef: await fighterRef(partyCards(page).first()),
            beastRef: await fighterRef(othersCards(page).first()),
        };
    }

    /** The one entry marked is bold, and alone in it; the page names it above
     *  the log. Gives its number. */
    async function expectNext(page) {
        const marked = page.locator(MARKED);
        await expect(marked).toHaveCount(1);
        await expect(marked).toHaveClass(/expedition-log-next/);
        await expect(marked).toContainText('(Undo takes this back)');
        const number = await marked.getAttribute('data-event-sequence');
        const heavy = Object.entries(await weights(page)).filter(([, weight]) => weight >= 600);
        expect(heavy.map(([sequence]) => sequence)).toEqual([number]);
        await expect(page.locator(WOULD)).toContainText(
            (await marked.locator('.expedition-log-line').textContent()).trim(),
        );
        await expect(page.locator('.expedition-undo [name="sequence"]')).toHaveValue(number);
        return number;
    }

    const undo = (page) => untilPainted(page, EXPEDITION_POSTS.undo, () => page.click('#expedition-undo'));

    test('it is bold and said in words, one entry only, and moves back as Undo is pressed', async ({ page }) => {
        test.setTimeout(150000);
        const { member } = await aTable(page, 'E2E Undo Marked');
        await setFatigue(page, member, 5);
        const first = await expectNext(page);
        await expect(page.locator(SHOW)).toHaveCount(0);
        await setFatigue(page, member, 4);
        const second = await expectNext(page);
        expect(Number(second)).toBeGreaterThan(Number(first));

        await undo(page);
        expect(await expectNext(page)).toBe(first);
        await expect(page.locator(`${LOG_ENTRY}[data-event-sequence="${second}"]`)).toContainText('(undone)');
        // The undo's own line stands over it now, so there is a way to it.
        await page.click(SHOW);
        await expect(page.locator(MARKED)).toBeFocused();
        await expect(page.locator(MARKED)).toBeInViewport();
        await page.reload();
        expect(await expectNext(page)).toBe(first);
    });

    test('stopped at a death, that entry has the stop and the reason, until Revive', async ({ page }) => {
        test.setTimeout(150000);
        const { member, beast } = await aTable(page, 'E2E Undo Stopped');
        await setFatigue(page, member, 5);
        const before = await expectNext(page);
        const card = memberRow(page, member);
        const dead = card.locator('details:has(> form[action$="/mark-dead/"])');
        await dead.locator('summary').click();
        await dead.locator('[name="cause"]').fill('a fall');
        await untilPainted(page, EXPEDITION_POSTS.markDead, () => dead.locator('button[type="submit"]').click());

        const marked = page.locator(MARKED);
        await expect(marked).toHaveCount(1);
        await expect(marked).toHaveClass(/expedition-log-stopped/);
        await expect(marked).toContainText('(Undo is stopped here)');
        // The reason is right above it, and not said again on the entry.
        await expect(page.locator(STOPPED)).toContainText('Revive');
        const why = marked.locator('.expedition-log-why');
        await expect(why).toHaveCount(0);
        await expect(page.locator('#expedition-undo')).toHaveCount(0);
        expect(Object.values(await weights(page)).filter((weight) => weight >= 600)).toEqual([]);

        // Further down it has the reason with it.
        await addBeastNamed(page, beast, 1);
        await page.click('#expedition-undo');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        await expect(marked).toHaveClass(/expedition-log-stopped/);
        const said = (await why.textContent()).trim();
        expect(said).toContain('Revive');
        await expect(page.locator(STOPPED)).toContainText(said);
        await expect(page.locator(SHOW)).toHaveCount(1);

        await card.locator('form[action$="/revive/"] button').click();
        await untilPainted(page, /\/revive\/$/, () => page.click(CONFIRM_YES));
        await expect(page.locator(STOPPED)).toHaveCount(0);
        expect(await expectNext(page)).toBe(before);
    });

    test('under more lines than the log shows it is still there, and on a phone too', async ({ page }) => {
        test.setTimeout(150000);
        const { name, member } = await aTable(page, 'E2E Undo Pushed Down');
        await setFatigue(page, member, 5);
        const entry = await expectNext(page);
        // Lines that only report, as an undo's own does.
        inTheDatabase(`
from expeditions.models import Expedition, ExpeditionEvent
expedition = Expedition.objects.get(name=${JSON.stringify(name)})
ExpeditionEvent.objects.bulk_create(
    ExpeditionEvent(expedition=expedition, sequence=${Number(entry)} + number, kind='undone', message=f'Report {number}')
    for number in range(1, 61)
)
`);
        await page.setViewportSize(PHONE);
        await page.reload();
        await expect(page.locator(LOG_ENTRY)).toHaveCount(51);
        expect(await expectNext(page)).toBe(entry);
        const last = page.locator(LOG_ENTRY).last();
        await expect(last).toHaveAttribute('data-event-sequence', entry);
        await expect(last).not.toBeInViewport();
        await page.locator(SHOW).click();
        await expect(last).toBeInViewport();
        await expect(last).toBeFocused();
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(PHONE.width);

        await undo(page);
        await expect(page.locator(`${LOG_ENTRY}[data-event-sequence="${entry}"]`)).toHaveCount(0);
        expect(Number(await expectNext(page))).toBeLessThan(Number(entry));
    });

    test('a member who went down and left on the party\'s page does not stop Undo', async ({ page }) => {
        test.setTimeout(150000);
        const { name, member, dashboard, memberRef } = await aTable(page, 'E2E Undo Left');
        await setFatigue(page, member, 5);
        const older = await expectNext(page);
        await doOnTheWorkbench(page, dashboard, memberRef, 'goDown');
        const down = await expectNext(page);
        inTheDatabase(`
from parties.models import PartyMembership
PartyMembership.objects.filter(party__name=${JSON.stringify(name)}).delete()
`);
        await page.goto(dashboard);
        await beginNextTurn(page);
        const place = page.locator(`${LOG_ENTRY}[data-event-kind="left_table"]`);
        await expect(place).toContainText(`${member}'s place on the combat table is let go`);

        await page.click('#expedition-undo');
        await expect(page.locator(CONFIRM_PANEL)).toContainText('Go back to before turn 1?');
        await untilPainted(page, EXPEDITION_POSTS.undo, () => page.click(CONFIRM_YES));
        expect(await expectNext(page)).toBe(await place.getAttribute('data-event-sequence'));
        await undo(page);
        expect(await expectNext(page)).toBe(down);
        await undo(page);
        expect(await expectNext(page)).toBe(older);
        await undo(page);
        await expect(page.locator(`${LOG_ENTRY}[data-event-sequence="${older}"]`)).toContainText('(undone)');
    });

    test('End combat from a page of another turn ends nothing, and the page is drawn again', async ({ page }) => {
        test.setTimeout(150000);
        const { dashboard, memberRef } = await aTable(page, 'E2E Undo Stale End');
        await doOnTheWorkbench(page, dashboard, memberRef, 'goDown');
        const other = await page.context().newPage();
        await other.goto(dashboard);
        await beginNextTurn(other);
        await other.close();

        const end = page.locator('#expedition-end-combat');
        const press = async () => {
            await end.click();
            await page.click(CONFIRM_YES);
        };
        await untilPainted(page, EXPEDITION_POSTS.endCombat, press, { expectStatus: 409 });
        await expect(page.locator(`${COMBAT} [data-expedition-error]`).first()).toContainText('It is turn 1 now');
        await expect(page.locator('#expedition-turn')).toHaveAttribute('data-turn', '1');
        await expect(end).toBeEnabled();
        await untilPainted(page, EXPEDITION_POSTS.endCombat, press);
        await expect(end).toHaveCount(0);
    });
});
