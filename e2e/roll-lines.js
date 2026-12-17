/**
 * The battle log's dice lines (tarmar-studio #410), found by what the roll was
 * for and read through the configured words they are built from, so no spec
 * types a word of them (config/battle-rulings.toml's [battle_log]).
 */

const { battleWord, rulingWords } = require('./rulings');
const { sentencePattern } = require('./turn-menu');

/**
 * The lines of the rolls made for ``purpose``, the engine's name for it.
 * @param {import('@playwright/test').Page|import('@playwright/test').Locator} scope
 * @param {string} purpose - "attack", "casting", "control"...
 * @returns {import('@playwright/test').Locator}
 */
function rollLines(scope, purpose) {
    return scope.locator(`.event-roll[data-purpose="${purpose}"]`);
}

/**
 * The end of a dice sentence, which adds to the {line} before it, as a pattern.
 * @param {string} key - the sentence's key in [battle_log]
 * @param {Object<string, string>} patterns - a pattern for each named field
 * @returns {RegExp}
 */
function ending(key, patterns) {
    return new RegExp(sentencePattern(rulingWords().battle_log[key], { line: '', ...patterns }));
}

/** What one die's line says of its face. */
function dieCameUp() {
    return new RegExp(sentencePattern(rulingWords().battle_log.one_die, { face: '\\d+' }));
}

/**
 * What several dice say they came up, their count and sides as words.
 * @param {string} count - "two"
 * @param {string} sides - "ten"
 * @returns {RegExp}
 */
function diceCameUp(count, sides) {
    return new RegExp(sentencePattern(
        rulingWords().battle_log.several_dice, { count, sides, faces: '\\d+' }
    ));
}

/** What a roll against a Target Number says it needed. */
function neededOrMore() {
    return ending('needed_or_more', { needed: '\\d+' });
}

/**
 * What a roll at or under ``attribute`` says it needed, the number captured.
 * @param {string} attribute - "INT", "WIS"
 * @returns {RegExp}
 */
function neededOn(attribute) {
    return ending('needed_or_less_on', { needed: '(\\d+)', attribute });
}

/** The total several dice with nothing added made, captured. */
function diceTotal() {
    return ending('dice_total', { total: '(\\d+)' });
}

/**
 * The text that says several dice with nothing added made ``total``.
 * @param {number} total
 * @returns {string}
 */
function madeTotal(total) {
    return battleWord('battle_log', 'dice_total', { line: '', total });
}

module.exports = {
    rollLines, dieCameUp, diceCameUp, neededOrMore, neededOn, diceTotal, madeTotal,
};
