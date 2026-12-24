/**
 * E2E: the board's labels do not collide (tarmar-studio #400, #362).
 *
 * Fighters side by side had their names drawn at the same height, running
 * into each other ("Brana Duskmere" and "Ileth Hawkridge", in a pane 800
 * pixels wide), and an upper figure's fatigue and body bars covered the name
 * of the figure below it. Three fighters, each in a hex beside the other
 * two, are measured on the drawn page: no name, state word, bar or token of
 * one may cross any mark of another, at 800 pixels and at a phone's width,
 * on the Tarmar map (pointy-top) and the classic one (flat-top).
 */

const { test, expect, loginAs, TEST_ADMIN } = require('./fixtures');
const { readDjangoShell } = require('./django');
const { uniqueStamp } = require('./unique-name');

/**
 * Three hexes, each beside the other two, as each map's state names a
 * place: axial (q, r) on the Tarmar map, and the classic map's own 1-based
 * column and row, which it draws at axial (0, 0), (1, 0) and (0, 1).
 */
const TRIANGLE = { '': [[0, 0], [1, 0], [1, -1]], 'classic-melee': [[1, 1], [2, 1], [1, 2]] };
const NAMES = ['Brana Duskmere', 'Ileth Hawkridge', 'Wendeline Ashworth-Blackmoor'];
/** A name of one word, wider than a hex's room in any face. */
const UNBROKEN = 'Wwwwwwwwwwwwwwwwwwww';
/**
 * A name of one word that a hex's room holds once measured, though not at
 * the width a hidden board reckons for it: every letter as wide as the
 * widest.
 */
const NARROW = 'Iiiiiiiiiiiiiii';
const VIEWPORTS = [
    { width: 800, height: 900 },
    { width: 390, height: 844 },
];

/**
 * A Game Master's battle of three fighters standing in TRIANGLE, the last
 * one unconscious so its state word is drawn too.
 * @param {string} rulesProfile - '' for Tarmar, or 'classic-melee'
 * @param {string[]} [names] - the three fighters' names
 * @returns {string} the battle's id
 */
function seedTriangle(rulesProfile, names = NAMES) {
    const stamp = uniqueStamp();
    const output = readDjangoShell(`
from django.contrib.auth import get_user_model
from battle.models import Battle
from battle.services import create_battle
user = get_user_model().objects.get(username=${JSON.stringify(TEST_ADMIN.username)})
options = {"rules_profile": ${JSON.stringify(rulesProfile)}} if ${JSON.stringify(rulesProfile)} else {}
battle = create_battle(user, name=${JSON.stringify(`Labels ${stamp}`)}, count=3, seed=3, **options)
state = battle.state_json
places = ${JSON.stringify(TRIANGLE[rulesProfile])}
names = ${JSON.stringify(names)}
figures = state.get("combatants") or state.get("figures")
rows = list(battle.combatants.order_by("pk"))
for figure, row, (q, r), name in zip(figures, rows, places, names):
    if "q" in figure:
        figure["q"], figure["r"] = q, r
    else:
        figure["position"] = [q, r]
    figure["name"] = name
    row.display_name = name
    row.save(update_fields=["display_name"])
if "conscious" in figures[-1]:
    figures[-1]["conscious"] = False
else:
    figures[-1]["dropped_out"] = True
Battle.objects.filter(pk=battle.pk).update(state_json=state)
print("BATTLE", battle.pk)
`);
    const match = output.match(/BATTLE (\d+)/);
    expect(match, `no battle in: ${output}`).not.toBeNull();
    return match[1];
}

/**
 * Every mark each figure draws, as screen boxes, by figure.
 * @param {import('@playwright/test').Page} page
 */
async function drawnMarks(page) {
    return page.locator('#battle-arena .arena-combatant').evaluateAll((groups) =>
        groups.map((group) => ({
            id: group.dataset.combatant,
            marks: [...group.querySelectorAll(
                'circle, text, rect, .facing-wedge'
            )].map((mark) => {
                const box = mark.getBoundingClientRect();
                return {
                    mark: mark.getAttribute('class') || mark.tagName,
                    text: mark.textContent,
                    left: box.left, right: box.right, top: box.top, bottom: box.bottom,
                };
            }),
        })));
}

/** Every pair of marks of two different figures that share any area. */
function clashes(figures) {
    const found = [];
    figures.forEach((one, index) => {
        figures.slice(index + 1).forEach((other) => {
            one.marks.forEach((mine) => other.marks.forEach((theirs) => {
                // Two facing wedges may meet between hexes; neither is a
                // word or a gauge.
                if (mine.mark === 'facing-wedge' && theirs.mark === 'facing-wedge') { return; }
                if (mine.left < theirs.right && theirs.left < mine.right
                        && mine.top < theirs.bottom && theirs.top < mine.bottom) {
                    found.push(`${one.id} ${mine.mark} "${mine.text}" / ${other.id} ${theirs.mark} "${theirs.text}"`);
                }
            }));
        });
    });
    return found;
}

test.describe('Battle board — labels of neighbouring figures (#400, #362)', () => {
    for (const [mapName, profile] of [['Tarmar', ''], ['classic', 'classic-melee']]) {
        for (const viewport of VIEWPORTS) {
            test(`three neighbours on the ${mapName} map at ${viewport.width} px keep clear of each other`, async ({ page }, testInfo) => {
                const battleId = seedTriangle(profile);
                await page.setViewportSize(viewport);
                await loginAs(page, TEST_ADMIN);
                await page.goto(`/tarmar/battles/${battleId}/`);
                const arena = page.locator('#battle-arena');
                await expect(arena.locator('.arena-combatant')).toHaveCount(3);
                await expect(arena.locator('.arena-state')).toHaveCount(1);
                await arena.scrollIntoViewIfNeeded();
                await arena.screenshot({ path: testInfo.outputPath('board.png') });

                const figures = await drawnMarks(page);
                expect(figures.every((figure) => figure.marks.length >= 4)).toBe(true);
                expect(clashes(figures)).toEqual([]);
                // The whole name is kept where the board shortens it.
                const titles = await arena.locator('.arena-combatant title').allTextContents();
                expect(titles.sort()).toEqual([...NAMES].sort());
            });
        }
    }

    test('names drawn while the board is hidden keep clear once it is shown', async ({ page }) => {
        // The Game Master's Battle tab is redrawn by a poll while hidden,
        // where no text can be measured: the board is served hidden here, so
        // its first draw reckons every width, and the labels are fitted
        // again by what the browser measures once it is shown.
        // Two neighbours squeezed in the hidden draw: one still too wide
        // once measured, one that then fits whole.
        const battleId = seedTriangle('', [UNBROKEN, NARROW, NAMES[2]]);
        await page.setViewportSize(VIEWPORTS[0]);
        await loginAs(page, TEST_ADMIN);
        await page.addInitScript(() => {
            const hide = () => {
                const style = document.createElement('style');
                style.id = 'arena-hidden';
                style.textContent = '#battle-arena { display: none; }';
                document.documentElement.appendChild(style);
            };
            if (document.documentElement) { hide(); return; }
            new MutationObserver((_changes, watcher) => {
                if (!document.documentElement) { return; }
                watcher.disconnect();
                hide();
            }).observe(document, { childList: true });
        });
        await page.goto(`/tarmar/battles/${battleId}/`);
        const arena = page.locator('#battle-arena');
        await expect(arena.locator('.arena-combatant')).toHaveCount(3);
        // Drawn hidden: both neighbours' names squeezed to a reckoned width.
        for (const name of [UNBROKEN, NARROW]) {
            await expect(arena.locator('.arena-name', { hasText: name })).toHaveAttribute('textLength', /\d/);
        }
        await page.locator('#arena-hidden').evaluate((style) => style.remove());
        await arena.scrollIntoViewIfNeeded();
        await expect.poll(async () => clashes(await drawnMarks(page))).toEqual([]);
        // Every name fits its room: a squeezed one is drawn no wider than the
        // squeeze, and one left whole is not wider than its neighbours allow.
        const overruns = await arena.locator('.arena-name').evaluateAll((names) =>
            names.filter((name) => {
                const squeeze = name.getAttribute('textLength');
                const drawn = name.getBBox().width;
                return squeeze !== null && drawn > Number(squeeze) + 0.5;
            }).map((name) => name.textContent));
        expect(overruns).toEqual([]);
        // And a squeeze is kept only where the words, measured as drawn
        // unsqueezed, need it: the name that fits whole loses the hidden
        // draw's squeeze and reads in full.
        const needless = await arena.locator('.arena-name[textLength]').evaluateAll((names) =>
            names.filter((name) => {
                const plain = name.cloneNode(true);
                plain.removeAttribute('textLength');
                plain.removeAttribute('lengthAdjust');
                name.parentNode.appendChild(plain);
                const natural = plain.getComputedTextLength();
                plain.remove();
                return natural <= Number(name.getAttribute('textLength'));
            }).map((name) => name.textContent));
        expect(needless).toEqual([]);
        await expect(arena.locator('.arena-name', { hasText: NARROW })).toHaveText(NARROW);
        await expect(arena.locator('.arena-name', { hasText: NARROW })).not.toHaveAttribute('textLength');
    });
});
