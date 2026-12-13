/**
 * Spencer's hand-to-hand rulings (tarmar-engine #116), in a real browser.
 *
 * Hand-to-hand takes free hands or a dagger. A figure holding a Broadsword
 * may still grapple, strike in close or CHARGE ATTACK into hand-to-hand, and
 * the menu says the Broadsword is dropped; kept in close, it swings at range
 * zero, and the menu says so with the engine's penalty; SHEATHE WEAPON is
 * offered engaged (w) and in hand-to-hand (x). Each board is two duelists
 * played by hand, laid out once through the Django shell before the first
 * turn, each holding a Broadsword.
 */

const { test, expect, escaped, createBattleViaSetup, advanceTurn } = require('./fixtures');
const { readDjangoJson } = require('./django');
const { menuWords, menuLine, sentencePattern, tarmarOdds } = require('./turn-menu');
const { rulingWords } = require('./rulings');
const { filledSentence } = require('./sentences');
const { uniqueName } = require('./unique-name');
const {
    battleIdFromUrl, awaited, optionRow, chooseOption, secondFigureHolds,
} = require('./battle-turn');

/** The engine's names for the options these boards offer. */
const OPTIONS = {
    attack: 'ATTACK',
    charge: 'CHARGE ATTACK (HTH)',
    closeStrike: 'HTH ATTACK',
    sheathe: 'SHEATHE WEAPON',
};

/**
 * Lay the battle's two figures out for one board, each holding a
 * Broadsword, and read what the spec checks against: the figures' names,
 * the Broadsword's name as the menu names it, the range-zero penalty as the
 * menu writes it, and the words the engine's attack line uses for it.
 *
 * ``close``: side by side, facing, in hand-to-hand. ``engaged``: side by
 * side, facing, not in hand-to-hand. ``apart``: four hexes apart, the second
 * figure the slower, so the first may CHARGE ATTACK into hand-to-hand with it
 * (hand-to-hand-and-grappling.md: an enemy with the lower movement modifier
 * may be entered upon).
 *
 * @param {number} battleId
 * @param {'close'|'engaged'|'apart'} board
 * @returns {{first: string, second: string, weapon: string, penalty: string, rangeZero: string}}
 */
function layOut(battleId, board) {
    return readDjangoJson(`
import json
from tarmar_engine import combat_math, hexes
from battle.models import Battle
from battle.persistence import dump_state, load_state
from battle.services import _catalog_weapon
from gm.rules_lookup import signed
battle = Battle.objects.get(pk=${battleId})
state = load_state(battle.state_json, battle.rules_profile)
first, second = state.combatants
board = ${JSON.stringify(board)}
for figure in (first, second):
    figure.weapon = _catalog_weapon("broadsword")
    figure.spare_weapons = []
first.q, first.r, first.facing = 0, 0, 0
second.q, second.r, second.facing = (4 if board == "apart" else 1), 0, 3
if board == "close":
    first.hth_with = [second.combatant_id]
    second.hth_with = [first.combatant_id]
if board == "apart":
    second.movement_modifier = first.movement_modifier - 1
battle.state_json = dump_state(state)
battle.save(update_fields=["state_json"])
print("LAID_OUT", json.dumps({
    "first": first.name,
    "second": second.name,
    "weapon": first.weapon.name,
    "penalty": signed(hexes.RANGE_ZERO_TO_HIT),
    "rangeZero": combat_math.RANGE_ZERO_WORDS,
}))
`, 'LAID_OUT');
}

/**
 * Start a two-duelist battle played by hand on ``board`` and stop at the
 * first figure the turn waits on.
 *
 * @param {import('@playwright/test').Page} page - a Game Master's page
 * @param {string} label - names the battle
 * @param {'close'|'engaged'|'apart'} board
 * @returns {Promise<{first: string, second: string, weapon: string, penalty: string, rangeZero: string, up: string}>}
 */
async function startOn(page, label, board) {
    await createBattleViaSetup(page, {
        name: uniqueName(`E2E ${label}`),
        fighters: ['unarmoured duelist', 'unarmoured duelist'],
        seed: 42,
        controlMode: 'manual',
    });
    const laid = layOut(battleIdFromUrl(page), board);
    await advanceTurn(page);
    return { ...laid, up: await awaited(page, '') };
}

/**
 * Turn 1's lines once it has committed: each decision as it reads as play
 * (``.event-play``, the configured line for its option, #205), and the
 * engine's other lines as they stand, each with its spacing folded.
 *
 * @param {import('@playwright/test').Page} page
 * @returns {Promise<{decisions: string[], lines: string[]}>}
 */
async function turnOneLines(page) {
    const turnOne = page.locator('.turn-group[data-turn="1"]');
    await expect(turnOne).toBeVisible();
    const folded = (texts) => texts.map((line) => line.replace(/\s+/g, ' ').trim());
    return {
        decisions: folded(await turnOne.locator('.event-decision .event-play').allInnerTexts()),
        lines: folded(await turnOne.locator('.battle-event:not(.event-decision)').allTextContents()),
    };
}

/**
 * An option's cost line saying the weapon in hand is dropped, as the turn
 * panel words a cost ([turn_panel] costs around [turn_menu] dropped).
 *
 * @param {string} weapon
 * @returns {string}
 */
function droppedCost(weapon) {
    const { shared, panel } = menuWords();
    return filledSentence(panel.costs, { cost: filledSentence(shared.dropped, { weapon }) });
}

/** The battle log's line for a figure's decision, in the configured words. */
function decisionLine(option, name) {
    return filledSentence(rulingWords().battle_log.options[option], { name });
}

test.describe("Spencer's hand-to-hand rulings", () => {
    test('in hand-to-hand a kept Broadsword swings at range zero, and SHEATHE WEAPON is x',
        async ({ adminPage: page }) => {
            const laid = await startOn(page, 'HTH range zero', 'close');
            const other = laid.up === laid.first ? laid.second : laid.first;
            const { shared, tarmar } = menuWords();

            const attack = optionRow(page, OPTIONS.attack);
            await expect(attack.locator('.turn-option-letter')).toHaveText('j');
            await expect(attack.locator('.turn-option-plain')).toHaveText(menuLine(
                shared.with_odds,
                {
                    line: sentencePattern(tarmar.range_zero, {
                        line: sentencePattern(shared.attack, {
                            aimed: escaped(other),
                            weapon: escaped(filledSentence(shared.the_weapon, { weapon: laid.weapon })),
                        }),
                        penalty: escaped(laid.penalty),
                    }),
                    odds: tarmarOdds(),
                }
            ));

            const strike = optionRow(page, OPTIONS.closeStrike);
            await expect(strike.locator('.turn-option-letter')).toHaveText('t');
            await expect(strike.locator('.turn-option-cost'))
                .toHaveText(droppedCost(laid.weapon));

            const sheathe = optionRow(page, OPTIONS.sheathe);
            await expect(sheathe.locator('.turn-option-letter')).toHaveText('x');
            await expect(sheathe.locator('.turn-option-plain')).toHaveText(filledSentence(
                tarmar.sheathe,
                { weapon: filledSentence(shared.the_weapon, { weapon: laid.weapon }) }
            ));

            // The awaited figure swings; the other sheathes its own.
            await chooseOption(page, OPTIONS.attack);
            await awaited(page, laid.up);
            await chooseOption(page, OPTIONS.sheathe);

            const { decisions, lines } = await turnOneLines(page);
            expect(decisions).toContain(decisionLine(OPTIONS.attack, laid.up));
            expect(decisions).toContain(decisionLine(OPTIONS.sheathe, other));
            expect(lines.some((line) => line.startsWith(`${laid.up} attacks ${other}`)
                && line.includes(`at ${laid.rangeZero} (`))).toBe(true);
        });

    test('engaged, SHEATHE WEAPON is w and the log says the weapon is sheathed',
        async ({ adminPage: page }) => {
            const laid = await startOn(page, 'HTH sheathe', 'engaged');
            const { shared, tarmar } = menuWords();

            const sheathe = optionRow(page, OPTIONS.sheathe);
            await expect(sheathe.locator('.turn-option-letter')).toHaveText('w');
            await expect(sheathe.locator('.turn-option-plain')).toHaveText(filledSentence(
                tarmar.sheathe,
                { weapon: filledSentence(shared.the_weapon, { weapon: laid.weapon }) }
            ));
            await chooseOption(page, OPTIONS.sheathe);
            const other = await awaited(page, laid.up);
            await chooseOption(page, 'DEFEND');

            const { decisions, lines } = await turnOneLines(page);
            expect(decisions).toContain(decisionLine(OPTIONS.sheathe, laid.up));
            expect(decisions).toContain(decisionLine('DEFEND', other));
            expect(lines).toContain(`${laid.up} sheathes the ${laid.weapon}`);
        });

    test('CHARGE ATTACK into hand-to-hand reads as b and drops the Broadsword',
        async ({ adminPage: page }) => {
            const laid = await startOn(page, 'HTH charge', 'apart');
            // The slower figure, if the turn asks it first, holds its ground.
            if (laid.up === laid.second) {
                await secondFigureHolds(page, '');
                await awaited(page, laid.second);
            }
            const { shared, tarmar } = menuWords();

            const charge = optionRow(page, OPTIONS.charge);
            await expect(charge.locator('.turn-option-letter')).toHaveText('b');
            await expect(charge.locator('.turn-option-plain')).toHaveText(menuLine(
                shared.with_odds,
                {
                    line: sentencePattern(tarmar.charge_close, {
                        aimed: escaped(laid.second),
                        weapon: escaped(shared.bare_hands),
                    }),
                    odds: tarmarOdds(),
                }
            ));
            await expect(charge.locator('.turn-option-cost'))
                .toHaveText(droppedCost(laid.weapon));
            await chooseOption(page, OPTIONS.charge);
            // The slower figure, asked after the charge has brought the
            // first beside it, holds its ground (DEFEND, now engaged).
            if (laid.up === laid.first) {
                await secondFigureHolds(page, laid.first);
            }

            const { decisions, lines } = await turnOneLines(page);
            expect(decisions).toContain(decisionLine(OPTIONS.charge, laid.first));
            expect(lines).toContain(`${laid.first} drops the ${laid.weapon} to fight in close`);
        });
});
