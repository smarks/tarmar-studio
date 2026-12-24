/**
 * Aiming a spell from the board (#365, #368).
 *
 * A player aims a Fire Ball at a hex with a mouse, and before anything is
 * sent the page rings everyone the burst would catch, the caster and a
 * friend among them, and names them beside the button. The same is done from
 * the keyboard alone, and on a phone, where the board and the menu are not on
 * the screen together. And a click on a figure of several hexes names the
 * figure, until "A hex…" is pressed and it names the hex. An aim left half
 * made while the battle moves on is there on the next turn's menu, or the
 * page says what of it is not. A wizard with a foe beside him may move a hex
 * first: one control says whether a press on the board aims or picks that
 * hex, and whom the Ball would catch is told from where he would stand.
 *
 * Whom a burst strikes is the server's reading, tested against the engine's
 * in battle/tests/test_spell_aim.py; what only a browser shows is that the
 * page draws it where it is and the choice arrives as it was made. No die is
 * asserted: each cast is read from what the battle recorded.
 */

const { test, expect, advanceTurn, confirmTurn, escaped } = require('./fixtures');
const { uniqueName } = require('./unique-name');
const { openTheWizardsStage, stageSpell } = require('./wizard-stage');
const {
    BESIDE_ALL_THREE, FOE_AT, FRIEND_AT, PAST_THE_SHIFT, SHIFT_TO, placeToAim, takeSpellAway,
} = require('./place-to-aim');
const { middleIsPressable, settled, whollyOnScreen } = require('./battle-turn');
const { menuWords, menuLine, sentencePattern } = require('./turn-menu');
const { rulingWords } = require('./rulings');
const { readDjangoShell } = require('./django');
const { violations, describe: describeViolations } = require('./axe');
const { FONTS, expectFont, inFont, wearFont } = require('./fonts');

const LAPTOP = { width: 1280, height: 720 };
const PHONE = { width: 390, height: 844 };
const PHONE_ON_ITS_SIDE = { width: 568, height: 320 };
/** The same and larger ones with the browser's own bars: too low for both. */
const UNDER_THE_BROWSERS_BARS = [
    { width: 932, height: 200 },
    { width: 844, height: 250 },
    { width: 568, height: 232 },
];
/** What may stick to the window's bottom edge over the menu's choices (#462). */
const STICKS_TO_THE_BOTTOM = '#turn-panel .turn-footer, #turn-panel .turn-confirm';
/** Names that take the line of whom a spell would strike onto more lines. */
const LONG_NAMES = {
    friend: 'Bartholomew of the Three Bridges, Sworn to Wend',
    foe: 'Marguerite Undershaw, Warden of the Lower Gates',
};

/**
 * The cast the battle's first turn recorded, the wizard's: nobody else on the
 * board has a spell.
 * @param {number} battleId
 * @param {string[]} [more] - what else of the choice to give
 * @returns {{spell_key: string, target_id: number|null, target_hex:
 *     number[]|null}}
 */
function recordedCast(battleId, more = []) {
    const output = readDjangoShell(`
import json
from battle.models import BattleEvent
[chosen] = [
    event.payload["chosen"]
    for event in BattleEvent.objects.filter(battle_id=${battleId}, event_type="decision")
    if event.payload["chosen"].get("spell_key")
]
print("CHOSEN " + json.dumps({
    key: chosen.get(key)
    for key in ("spell_key", "target_id", "target_hex", *${JSON.stringify(more)})
}))
`);
    return JSON.parse(output.match(/^CHOSEN (.*)$/m)[1]);
}

/**
 * The wizard's stage open on a board set by placeToAim, and its parts.
 * @param {import('@playwright/test').Page} adminPage
 * @param {import('@playwright/test').Browser} browser
 * @param {string} name - the battle's
 * @param {object} [placing] - placeToAim's options
 */
async function openToAim(adminPage, browser, name, placing) {
    let battleId = 0;
    let figures = null;
    const page = await openTheWizardsStage(adminPage, browser, uniqueName(name), {
        fighters: 2,
        beforeTurn: (id) => {
            battleId = id;
            figures = placeToAim(id, placing);
        },
    });
    const panel = page.locator('#turn-panel');
    return {
        page,
        panel,
        battleId,
        figures,
        ball: stageSpell(page, 'Fire Ball'),
        confirm: panel.locator('.turn-confirm'),
        note: panel.locator('.turn-cast-note'),
        hexAt: ([q, r]) => page.locator(`.arena-aim-hex[data-hex="${q},${r}"]`),
        ringed: async () => (await page.locator('.arena-struck-figure').evaluateAll(
            (rings) => rings.map((ring) => Number(ring.dataset.struck))
        )).sort(),
    };
}

/** Figures' ids, in the order `ringed` gives them. */
const idsOf = (...figures) => figures.map(({ id }) => id).sort();

/**
 * Whom a burst gives a share of its damage, when that is the caster, the
 * friend and the foe, as the line before the button names them.
 * @param {{friend: {name: string}, foe: {name: string}}} figures
 * @returns {RegExp}
 */
function allThreeShare({ friend, foe }) {
    const { you, friend: ownSide } = rulingWords().spell_aim;
    return new RegExp([
        escaped(you),
        sentencePattern(ownSide, { name: escaped(friend.name) }),
        escaped(foe.name),
    ].join('.*'));
}

test.describe('Aiming a spell from the board', () => {
    test('with a mouse, at a hex between friend and foe', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const aiming = await openToAim(adminPage, browser, 'E2E Aim mouse');
        const { page, panel, figures, ball, confirm, note, hexAt, ringed } = aiming;
        await page.setViewportSize(LAPTOP);
        await ball.row.click();
        // One foe to aim at, so it is aimed there, at the friend beside too.
        await expect(ball.target(figures.foe.name)).toHaveAttribute('aria-pressed', 'true');
        expect(await ringed()).toEqual(idsOf(figures.friend, figures.foe));

        await ball.aHex.click();
        // The board is on the screen under the menu, with the button.
        expect(await whollyOnScreen(confirm)).toBe(true);
        for (const hex of [FRIEND_AT, BESIDE_ALL_THREE, [4, 0], [-4, 0]]) {
            expect(await whollyOnScreen(hexAt(hex))).toBe(true);
        }

        // Pointing shows it, and chooses nothing.
        const chosen = await note.textContent();
        await hexAt(BESIDE_ALL_THREE).hover();
        expect(await ringed()).toEqual(idsOf(figures.wizard, figures.friend, figures.foe));
        await expect(note).toHaveText(chosen);

        const sent = [];
        page.on('request', (request) => {
            if (request.method() === 'POST') { sent.push(request.url()); }
        });
        // Marked only where it would hurt the caster or his friend.
        await hexAt([-4, 0]).click();
        await expect(hexAt([-4, 0])).toHaveAttribute('aria-pressed', 'true');
        await expect(note).not.toHaveClass(/is-own-side/);
        await hexAt(BESIDE_ALL_THREE).click();
        await expect(hexAt(BESIDE_ALL_THREE)).toHaveAttribute('aria-pressed', 'true');
        await expect(note).toHaveClass(/is-own-side/);
        await expect(note).toHaveText(allThreeShare(figures));
        expect(await whollyOnScreen(note)).toBe(true);
        expect(await whollyOnScreen(ball.aHex)).toBe(true);
        await page.mouse.move(0, 0);
        expect(await ringed()).toEqual(idsOf(figures.wizard, figures.friend, figures.foe));
        await expect(panel.locator('.turn-cast-hex-only'))
            .toHaveText(menuWords().panel.cast_hex_only);
        const found = await violations(page);
        expect(found, describeViolations(found)).toEqual([]);
        expect(sent).toEqual([]);

        await confirmTurn(confirm);
        await expect(page.locator('#battle-turn')).toHaveText('1');
        await expect(page.locator('.arena-aim')).toHaveCount(0);
        // Everyone reads in the log where it went, from the caster.
        const { battle_log: log, spell_aim: said } = rulingWords();
        await expect(page.locator('#battle-log .event-play').filter({ hasText: 'Fire Ball' }))
            .toHaveText(menuLine(log.cast_aimed, {
                name: escaped(figures.wizard.name),
                spell: 'Fire Ball',
                at: escaped(said.hex_from.replace('{bearing}', '1 hex north-east')
                    .replace('{origin}', said.from_them)),
            }));
        expect(recordedCast(aiming.battleId)).toEqual({
            spell_key: 'fire_ball', target_id: null, target_hex: BESIDE_ALL_THREE,
        });
        await page.context().close();
    });

    test('from the keyboard alone', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const aiming = await openToAim(adminPage, browser, 'E2E Aim keys');
        const { page, figures, ball, confirm, note, hexAt, ringed } = aiming;
        await page.setViewportSize(LAPTOP);
        await ball.row.focus();
        await page.keyboard.press('Enter');
        await ball.aHex.focus();
        await page.keyboard.press('Enter');

        // The aim starts where the foe stands, and the board is one stop.
        await expect(hexAt(FOE_AT)).toBeFocused();
        await expect(page.locator('.arena-aim-hex[tabindex="0"]')).toHaveCount(1);
        await page.keyboard.press('ArrowLeft');
        await expect(hexAt(BESIDE_ALL_THREE)).toBeFocused();
        expect(await ringed()).toEqual(idsOf(figures.wizard, figures.friend, figures.foe));
        await page.keyboard.press('Enter');
        await expect(hexAt(BESIDE_ALL_THREE)).toBeFocused();
        await expect(note).toHaveText(allThreeShare(figures));

        await page.keyboard.press('Escape');
        await expect(ball.aHex).toBeFocused();
        await confirm.focus();
        await page.keyboard.press('Enter');
        await expect(page.locator('#battle-turn')).toHaveText('1');
        expect(recordedCast(aiming.battleId)).toEqual({
            spell_key: 'fire_ball', target_id: null, target_hex: BESIDE_ALL_THREE,
        });
        await page.context().close();
    });

    /** The stage of a wizard a foe holds, and the choice of what the board does. */
    async function openEngaged(adminPage, browser, name) {
        const aiming = await openToAim(adminPage, browser, name, { engaged: true });
        const { page, panel } = aiming;
        const words = menuWords().panel;
        const [q, r] = SHIFT_TO;
        return {
            ...aiming,
            words,
            toShifts: panel.getByRole('button', { name: words.board_shifts, exact: true }),
            toAim: panel.getByRole('button', {
                name: words.board_aims.replace('{spell}', 'Fire Ball'), exact: true,
            }),
            shiftHex: page.locator(`.arena-destination[data-hex="${q},${r}"]`),
            moving: panel.locator('.turn-destination-line'),
            wouldStand: new RegExp(escaped(rulingWords().spell_aim.from_you_moved)),
        };
    }

    /** The cast sent has both choices, and the log, which prints the choice
     * before the Shift, counts from the hex the caster will stand in. */
    async function expectCastFromTheShift({ page, battleId, figures, confirm }) {
        await confirmTurn(confirm);
        await expect(page.locator('#battle-turn')).toHaveText('1');
        expect(recordedCast(battleId, ['destination'])).toEqual({
            spell_key: 'fire_ball', target_id: null,
            target_hex: PAST_THE_SHIFT, destination: SHIFT_TO,
        });
        const { battle_log: log, spell_aim: said } = rulingWords();
        await expect(page.locator('#battle-log .event-play').filter({ hasText: 'Fire Ball' }))
            .toHaveText(menuLine(log.cast_aimed, {
                name: escaped(figures.wizard.name),
                spell: 'Fire Ball',
                at: escaped(said.hex_from.replace('{bearing}', '1 hex south-east')
                    .replace('{origin}', said.from_them_moved)),
            }));
    }

    test('with a mouse, and a Shift to pick before it', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const aiming = await openEngaged(adminPage, browser, 'E2E Aim shift mouse');
        const {
            page, panel, figures, ball, note, hexAt, ringed, toShifts, toAim, shiftHex,
            moving, wouldStand,
        } = aiming;
        await page.setViewportSize(LAPTOP);
        await ball.row.click();

        // It opens aiming: the Shift's hex shows, and a press there aims.
        await expect(toAim).toHaveAttribute('aria-pressed', 'true');
        await expect(shiftHex).toBeVisible();
        await ball.aHex.click();
        await hexAt(SHIFT_TO).click();
        await expect(hexAt(SHIFT_TO)).toHaveAttribute('aria-pressed', 'true');
        await expect(moving).toHaveCount(0);

        // Two hexes off, it would reach nobody.
        await hexAt(PAST_THE_SHIFT).click();
        await expect(note).not.toHaveClass(/is-own-side/);
        await page.mouse.move(0, 0);
        expect(await ringed()).toEqual([]);

        // Turned to the Shift, the same press picks the hex to move to. The
        // click is the mouse's own, at the hex's middle, so whatever is drawn
        // over it there is what takes it.
        await toShifts.click();
        await expect(moving).toBeVisible();
        const arena = page.locator('#battle-arena');
        await settled(page);
        const before = await arena.boundingBox();
        const box = await shiftHex.boundingBox();
        await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
        await expect(shiftHex).toHaveClass(/is-chosen/);
        await settled(page);
        expect((await arena.boundingBox()).y).toBeCloseTo(before.y, 0);

        // And the board aims again, the Ball told from where he would stand.
        await expect(toAim).toHaveAttribute('aria-pressed', 'true');
        await expect(note).toHaveText(wouldStand);
        await expect(note).toHaveClass(/is-own-side/);
        await page.mouse.move(0, 0);
        expect(await ringed()).toEqual(idsOf(figures.wizard));
        const found = await violations(page);
        expect(found, describeViolations(found)).toEqual([]);

        // Left unpicked, it reaches nobody again; picked again, it does.
        await panel.locator('.turn-destination-clear').click();
        await expect(note).not.toHaveClass(/is-own-side/);
        await toShifts.click();
        await shiftHex.click();
        await expect(note).toHaveClass(/is-own-side/);
        await expectCastFromTheShift(aiming);
        await page.context().close();
    });

    test('from the keyboard alone, and a Shift to pick before it', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const aiming = await openEngaged(adminPage, browser, 'E2E Aim shift keys');
        const {
            page, ball, confirm, note, hexAt, toShifts, toAim, shiftHex, moving,
        } = aiming;
        await page.setViewportSize(LAPTOP);
        await ball.row.focus();
        await page.keyboard.press('Enter');

        // Escape comes back with nothing picked.
        await toShifts.focus();
        await page.keyboard.press('Enter');
        await expect(page.locator('.arena-destination:focus')).toHaveCount(1);
        await expect(page.locator('.arena-aim-hex[tabindex]')).toHaveCount(0);
        await page.keyboard.press('Escape');
        await expect(toShifts).toBeFocused();
        await expect(toAim).toHaveAttribute('aria-pressed', 'true');

        await page.keyboard.press('Enter');
        await shiftHex.focus();
        await page.keyboard.press('Enter');
        await expect(shiftHex).toHaveClass(/is-chosen/);
        const moves = await moving.textContent();
        // The keyboard is on the aim: a second press picks no other Shift,
        // and does not aim the Ball at his own hex.
        await expect(page.locator('.arena-aim-hex:focus')).toHaveCount(1);
        await expect(hexAt(SHIFT_TO)).not.toBeFocused();
        await page.keyboard.press('Enter');
        await expect(moving).toHaveText(moves);
        await expect(hexAt(SHIFT_TO)).toHaveAttribute('aria-pressed', 'false');

        await ball.aHex.focus();
        await page.keyboard.press('Enter');
        await hexAt(PAST_THE_SHIFT).focus();
        await page.keyboard.press('Enter');
        await expect(note).toHaveClass(/is-own-side/);
        await confirm.focus();
        await expectCastFromTheShift(aiming);
        await page.context().close();
    });

    for (const font of FONTS) {
        test(`on a phone on its side, the choices and whom it would strike are both in reach${inFont(font)}`, async ({ adminPage, browser }) => {
            test.setTimeout(120000);
            const aiming = await openToAim(adminPage, browser, 'E2E Aim sideways', {
                names: LONG_NAMES,
            });
            const { page, panel, figures, ball, confirm, note, hexAt } = aiming;
            await page.setViewportSize(PHONE_ON_ITS_SIDE);
            await wearFont(page.context(), font);
            await page.reload();
            await expectFont(page, font);
            await panel.locator('.turn-option-cast').click();
            await ball.row.click();

            // Each choice can be brought out above the line and its button,
            // and pressed there. It is brought out first, as a player scrolls
            // it clear: its middle to the middle of the room above whatever
            // sticks to the window's bottom edge (the footer, or the button
            // alone where the footer gives way). Then nothing is over the
            // middle a press lands on, and the press does not wait on
            // Playwright's own search for a clear place, which under load can
            // run out of time (#462).
            const everyChoicePresses = async () => {
                const choices = panel.locator('.turn-choices button:enabled');
                expect(await choices.count()).toBeGreaterThan(5);
                for (const choice of await choices.all()) {
                    await choice.evaluate((button, stickers) => {
                        button.scrollIntoView({ block: 'center' });
                        const room = Math.min(window.innerHeight, ...[...document.querySelectorAll(stickers)]
                            .filter((sticker) => getComputedStyle(sticker).position === 'sticky')
                            .map((sticker) => sticker.getBoundingClientRect())
                            .filter((box) => box.bottom > box.top && box.top < window.innerHeight)
                            .map((box) => box.top));
                        const { top, bottom } = button.getBoundingClientRect();
                        window.scrollBy(0, (top + bottom) / 2 - room / 2);
                    }, STICKS_TO_THE_BOTTOM);
                    expect(await middleIsPressable(choice)).toBe(true);
                    await choice.click({ trial: true, timeout: 5000 });
                }
            };
            await everyChoicePresses();

            await ball.aHex.click();
            await hexAt(BESIDE_ALL_THREE).click();
            const wayBack = page.locator('#menu-return');
            await wayBack.click();
            await expect(wayBack).toBeHidden();
            await everyChoicePresses();
            // And wherever the menu is, the warning is there with the button.
            await ball.row.scrollIntoViewIfNeeded();
            await expect(note).toHaveText(allThreeShare(figures));
            await expect(note).toHaveClass(/is-own-side/);
            expect(await whollyOnScreen(note)).toBe(true);
            expect(await whollyOnScreen(confirm)).toBe(true);

            // Lower still, the choices come first, and the button stays.
            for (const size of UNDER_THE_BROWSERS_BARS) {
                await page.setViewportSize(size);
                await everyChoicePresses();
                expect(await whollyOnScreen(confirm)).toBe(true);
            }
            await page.context().close();
        });
    }

    // Where the board comes to rest turns on the height of all above it.
    for (const font of FONTS) {
        test(`on a phone, a tap and then a hex at a time${inFont(font)}`, async ({ adminPage, browser }) => {
            test.setTimeout(120000);
            const aiming = await openToAim(adminPage, browser, 'E2E Aim phone');
            const { page, figures, ball, confirm, note, hexAt } = aiming;
            await page.setViewportSize(PHONE);
            if (font) {
                await wearFont(page.context(), font);
                await page.reload();
                await expectFont(page, font);
                await page.locator('#turn-panel .turn-option-cast').click();
            }
            await ball.row.click();
            await ball.aHex.click();
            const board = page.locator('#battle-arena');
            const bar = page.locator('#arena-aim-bar');
            const line = bar.locator('.turn-cast-note');
            // The menu led to the board, and what the aim would do is under it.
            expect(await whollyOnScreen(board)).toBe(true);
            expect(await whollyOnScreen(line)).toBe(true);

            await hexAt([0, -1]).click();
            const east = bar.getByRole('button', {
                name: menuLine(menuWords().panel.aim_step, { direction: 'east' }),
                exact: true,
            });
            expect(await whollyOnScreen(east)).toBe(true);
            await east.click();
            await expect(hexAt(BESIDE_ALL_THREE)).toHaveAttribute('aria-pressed', 'true');
            await expect(line).toHaveText(allThreeShare(figures));
            expect(await whollyOnScreen(board)).toBe(true);

            // Back to the button that casts it, and what it would do beside it.
            const wayBack = page.locator('#menu-return');
            const { to_cast: toCast, to_cast_own_side: ownSide } = menuWords().panel;
            await expect(wayBack).toHaveText(menuLine(`${toCast} ${ownSide}`, { spell: 'Fire Ball' }));
            await wayBack.click();
            await expect(confirm).toBeFocused();
            expect(await whollyOnScreen(confirm)).toBe(true);
            expect(await whollyOnScreen(note)).toBe(true);
            await expect(note).toHaveText(allThreeShare(figures));
            await confirmTurn(confirm);
            await expect(page.locator('#battle-turn')).toHaveText('1');
            expect(recordedCast(aiming.battleId)).toEqual({
                spell_key: 'fire_ball', target_id: null, target_hex: BESIDE_ALL_THREE,
            });
            await page.context().close();
        });
    }

    test('is kept when the Game Master has the AI take the turn, or said to be lost', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const aiming = await openToAim(adminPage, browser, 'E2E Aim kept');
        const { page, panel, battleId, ball, confirm, note, hexAt } = aiming;
        await page.setViewportSize(LAPTOP);
        const turn = page.locator('#battle-turn');
        const aiTakesTheTurn = async (number) => {
            await adminPage.locator('.turn-ai-choose').click();
            await expect(turn).toHaveText(String(number));
            await expect(panel).toBeHidden();
            await advanceTurn(adminPage);
            await expect(panel).toBeVisible();
        };
        await ball.row.click();
        await ball.aHex.click();
        await hexAt(BESIDE_ALL_THREE).click();
        await aiTakesTheTurn(1);

        // The same hex, told from wherever the wizard now stands.
        await expect(hexAt(BESIDE_ALL_THREE)).toHaveAttribute('aria-pressed', 'true');
        await expect(note).toContainText(
            rulingWords().spell_aim.burst.split('{')[0].trim()
        );
        await expect(confirm).toBeEnabled();
        await expect(panel.locator('.turn-cast-lost')).toHaveCount(0);

        takeSpellAway(battleId, 'fire_ball');
        await aiTakesTheTurn(2);
        const lost = panel.locator('.turn-cast-lost');
        await expect(lost).toHaveText(
            menuLine(menuWords().panel.cast_lost, { spell: 'Fire Ball' })
        );
        expect(await whollyOnScreen(lost)).toBe(true);
        await expect(confirm).toBeDisabled();
        await expect(page.locator('.arena-aim')).toHaveCount(0);
        const found = await violations(page, { include: '#turn-panel' });
        expect(found, describeViolations(found)).toEqual([]);
        // It is there until something else is chosen.
        await panel.locator('.turn-option').first().click();
        await expect(lost).toHaveCount(0);
        await page.context().close();
    });

    test('a foe of three hexes is named by any of them, or a hex of its body aimed at', async ({ adminPage, browser }) => {
        test.setTimeout(120000);
        const aiming = await openToAim(adminPage, browser, 'E2E Aim giant', { foeHexes: 3 });
        const { page, figures: { foe }, ball, confirm, note, hexAt } = aiming;
        await page.setViewportSize(LAPTOP);
        await ball.row.click();
        const followed = await note.textContent();
        const away = ([q, r]) => Math.max(Math.abs(q), Math.abs(r), Math.abs(q + r));
        // It may have turned since it was placed: its hexes are the ones that
        // offer to aim at it.
        const body = await page.locator('.arena-aim').getByRole('button', {
            name: menuLine(menuWords().panel.aim_figure, { name: escaped(foe.name) }),
        }).evaluateAll((hexes) => hexes.map(({ dataset }) => dataset.hex.split(',').map(Number)));
        expect(body).toHaveLength(3);
        const far = body.reduce((one, other) => (away(other) > away(one) ? other : one));
        expect(away(far)).toBeGreaterThan(Math.min(...body.map(away)));

        // Wherever on it the click falls, the spell goes where the engine
        // would send it.
        for (const cell of body) {
            await hexAt(cell).click();
            await expect(ball.target(foe.name)).toHaveAttribute('aria-pressed', 'true');
            await expect(note).toHaveText(followed);
        }

        await ball.aHex.click();
        await hexAt(far).click();
        await expect(ball.target(foe.name)).toHaveAttribute('aria-pressed', 'false');
        await expect(note).not.toHaveText(followed);
        await confirmTurn(confirm);
        await expect(page.locator('#battle-turn')).toHaveText('1');
        expect(recordedCast(aiming.battleId)).toEqual({
            spell_key: 'fire_ball', target_id: null, target_hex: far,
        });
        await page.context().close();
    });
});
