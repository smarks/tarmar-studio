/**
 * Spencer's hand-to-hand rulings (tarmar-engine #116), in a real browser.
 *
 * Hand-to-hand takes free hands or a dagger. A figure holding a Broadsword
 * may still grapple, strike in close or CHARGE ATTACK into hand-to-hand, and
 * the menu says the Broadsword is dropped; kept in close, it swings at range
 * zero, and the menu says so with the engine's penalty; SHEATHE WEAPON is
 * offered engaged (w) and in hand-to-hand (x). A weapon's length decides
 * what it does there (tarmar-studio #369): a Great Sword is too long to
 * strike with, a Dagger strikes, and STEP INSIDE (y) gets a figure in past
 * one free attack. Each board is two duelists played by hand, laid out once
 * through the Django shell before the first turn, each holding a Broadsword
 * unless the test says otherwise.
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
    stepInside: 'STEP INSIDE',
};

/** What each figure holds unless a test says otherwise, by catalog id. */
const BOTH_BROADSWORDS = { first: 'broadsword', second: 'broadsword' };

/**
 * Lay the battle's two figures out for one board, and read what the spec
 * checks against: the figures' names, their weapons' names as the menu names
 * them, the range-zero penalty and the hand-to-hand bonus as the menu writes
 * them, and the words the engine's attack line uses for range zero.
 *
 * ``close``: side by side, facing, in hand-to-hand. ``engaged``: side by
 * side, facing, not in hand-to-hand. ``apart``: four hexes apart, the second
 * figure the slower, so the first may CHARGE ATTACK into hand-to-hand with it
 * (hand-to-hand-and-grappling.md: an enemy with the lower movement modifier
 * may be entered upon).
 *
 * @param {number} battleId
 * @param {'close'|'engaged'|'apart'} board
 * @param {{first: string, second: string}} held - each one's weapon, by id
 * @returns {{first: string, second: string, weapon: string, theirWeapon: string,
 *     penalty: string, bonus: string, rangeZero: string}}
 */
function layOut(battleId, board, held) {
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
held = json.loads(${JSON.stringify(JSON.stringify(held))})
for figure, weapon in ((first, held["first"]), (second, held["second"])):
    figure.weapon = _catalog_weapon(weapon)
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
    "theirWeapon": second.weapon.name,
    "penalty": signed(hexes.RANGE_ZERO_TO_HIT),
    "bonus": signed(hexes.HTH_TO_HIT_BONUS),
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
 * @param {{first: string, second: string}} [held] - each one's weapon, by id
 * @returns {Promise<{first: string, second: string, weapon: string, theirWeapon: string,
 *     penalty: string, bonus: string, rangeZero: string, up: string}>}
 */
async function startOn(page, label, board, held = BOTH_BROADSWORDS) {
    await createBattleViaSetup(page, {
        name: uniqueName(`E2E ${label}`),
        fighters: ['unarmoured duelist', 'unarmoured duelist'],
        seed: 42,
        controlMode: 'manual',
    });
    const laid = layOut(battleIdFromUrl(page), board, held);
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

    test('in hand-to-hand a Great Sword is too long to strike with, and a Dagger strikes',
        async ({ adminPage: page }) => {
            const laid = await startOn(
                page, 'HTH lengths', 'close', { first: 'great_sword', second: 'dagger' }
            );
            const { shared, tarmar, panel } = menuWords();
            const strikeLine = (aimed, weapon) => menuLine(shared.with_odds, {
                line: sentencePattern(tarmar.close_strike, {
                    aimed: escaped(aimed), weapon: escaped(weapon), bonus: escaped(laid.bonus),
                }),
                odds: tarmarOdds(),
            });
            const strike = optionRow(page, OPTIONS.closeStrike);
            const checks = {
                // No swing of it is offered, and the strike that drops it
                // says why.
                [laid.first]: async () => {
                    await expect(strike.locator('.turn-option-plain'))
                        .toHaveText(strikeLine(laid.second, shared.bare_hands));
                    await expect(strike.locator('.turn-option-cost')).toHaveText(
                        filledSentence(panel.costs, {
                            cost: filledSentence(tarmar.dropped_too_long, {
                                dropped: filledSentence(shared.dropped, { weapon: laid.weapon }),
                            }),
                        })
                    );
                },
                [laid.second]: async () => {
                    await expect(strike.locator('.turn-option-plain')).toHaveText(strikeLine(
                        laid.first,
                        filledSentence(shared.the_weapon, { weapon: laid.theirWeapon })
                    ));
                    await expect(strike.locator('.turn-option-cost'))
                        .toHaveText(panel.costs_nothing);
                },
            };
            await checks[laid.up]();
            await expect(optionRow(page, OPTIONS.attack)).toHaveCount(0);
            await chooseOption(page, OPTIONS.sheathe);
            const other = await awaited(page, laid.up);
            await checks[other]();
            await expect(optionRow(page, OPTIONS.attack)).toHaveCount(0);
        });

    test('STEP INSIDE is y, says what it risks, and the log marks what it came to',
        async ({ adminPage: page }) => {
            const laid = await startOn(
                page, 'HTH step inside', 'engaged', { first: 'dagger', second: 'great_sword' }
            );
            const { tarmar, panel } = menuWords();
            const step = optionRow(page, OPTIONS.stepInside);
            const turns = {
                [laid.first]: async () => {
                    await expect(step.locator('.turn-option-letter')).toHaveText('y');
                    await expect(step.locator('.turn-option-plain')).toHaveText(
                        filledSentence(tarmar.step_inside, {
                            aimed: laid.second,
                            weapon: laid.theirWeapon,
                            theirs: tarmar.theirs_too_long,
                            yours: filledSentence(tarmar.yours_strikes, { bonus: laid.bonus }),
                        })
                    );
                    await expect(step.locator('.turn-option-cost')).toHaveText(
                        filledSentence(panel.costs, {
                            cost: filledSentence(tarmar.free_attack, { aimed: laid.second }),
                        })
                    );
                    await chooseOption(page, OPTIONS.stepInside);
                },
                [laid.second]: async () => {
                    // Nobody steps inside a shorter weapon than theirs.
                    await expect(step).toHaveCount(0);
                    await chooseOption(page, 'DEFEND');
                },
            };
            await turns[laid.up]();
            await turns[await awaited(page, laid.up)]();

            const { decisions, lines } = await turnOneLines(page);
            expect(decisions).toContain(filledSentence(
                rulingWords().battle_log.options[OPTIONS.stepInside],
                { name: laid.first, target: laid.second }
            ));
            expect(lines).toContain(
                `${laid.second} gets a free attack as ${laid.first} steps in`
            );
            const outcome = page.locator('.turn-group[data-turn="1"] .battle-event', {
                hasText: new RegExp(`${escaped(laid.first)} (steps inside|is stopped)`),
            }).locator('.event-outcome');
            const gotIn = await outcome.innerText() === 'steps inside';
            await expect(outcome).toHaveClass(gotIn ? /is-won/ : /is-lost/);
        });
});
