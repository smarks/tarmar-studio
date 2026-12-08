/**
 * The turn menu's words, read from the running settings (#90).
 *
 * The menu's sentences are configuration (config/battle-rulings.toml's
 * [turn_menu], [tarmar_menu] and [classic_menu] tables, and the cast stage's
 * rows in [cast_stage] (#145), loaded into
 * settings.BATTLE_RULINGS_WORDING at startup): Spencer edits them with no
 * Python and no spec, so the specs read them rather than typing a sentence
 * here. A spec matches a line as a pattern built from the sentences the menu
 * fills: each sentence's own words literally, and each {name} in it by the
 * pattern the spec gives for that name (an escaped figure's name, or another
 * sentence's pattern), or by anything when it gives none. The pattern is
 * e2e/rulings.js's.
 */

const { escaped } = require('./fixtures');
const { rulingWords } = require('./rulings');
const { fieldName, sentencePieces } = require('./sentences');

/** The menu's tables once read, for every later call in this process. */
let readWords = null;

/**
 * The menu's tables: the words both profiles use, a Tarmar figure's own, a
 * classic figure's own, the turn panel's own around them (#94), and the cast
 * stage's rows (#145). Read through the Django shell on the first call
 * only: the settings load the words once at startup, so they cannot change
 * under a running suite.
 * @returns {{shared: Object<string, string>, tarmar: Object<string, string>, classic: Object<string, string>, panel: Object<string, string>, stage: Object<string, string>}}
 */
function menuWords() {
    if (readWords === null) {
        const {
            turn_menu: shared, tarmar_menu: tarmar, classic_menu: classic, turn_panel: panel,
            cast_stage: stage,
        } = rulingWords();
        readWords = { shared, tarmar, classic, panel, stage };
    }
    return readWords;
}

/**
 * A regular expression's source matching ``sentence`` filled. The loader
 * admits a sentence only bare {name} fields and the {{ and }} escapes
 * (battle/wording.py), so those are the only shapes read here.
 * @param {string} sentence - a configured sentence, e.g. "Charge {aimed}: ..."
 * @param {Object<string, string>} [fills] - a pattern's source for each name
 * @returns {string}
 */
function sentencePattern(sentence, fills = {}) {
    return sentencePieces(sentence).map((part) => {
        if (part === '{{') {
            return '\\{';
        }
        if (part === '}}') {
            return '\\}';
        }
        const name = fieldName(part);
        if (name !== null) {
            return fillFor(fills, name);
        }
        return escaped(part);
    }).join('');
}

/**
 * The pattern given for ``name``, or one matching anything.
 * @param {Object<string, string>} fills
 * @param {string} name
 * @returns {string}
 */
function fillFor(fills, name) {
    return Object.hasOwn(fills, name) ? fills[name] : '.+';
}

/**
 * A whole line: ``sentence`` filled, and nothing else.
 * @param {string} sentence
 * @param {Object<string, string>} [fills]
 * @returns {RegExp}
 */
function menuLine(sentence, fills = {}) {
    return new RegExp(`^${sentencePattern(sentence, fills)}$`);
}

/**
 * A line of the page that is ``sentence`` filled, each named field by the
 * text given for it, escaped, and any other by anything. For the exact
 * string, with every field required, use sentences.js' filledSentence.
 * @param {string} sentence - a configured sentence
 * @param {Object<string, string|number>} fills - the text, not a pattern
 * @returns {RegExp}
 */
function filledSentencePattern(sentence, fills) {
    const patterns = Object.fromEntries(
        Object.entries(fills).map(([name, value]) => [name, escaped(String(value))])
    );
    return new RegExp(sentencePattern(sentence, patterns));
}

/**
 * The key a Tarmar blow's odds sentences are filed under in [tarmar_menu]:
 * ``odds`` itself and every key that begins with it and an underscore (with
 * armour to name, and for a blow only a natural 20 hurts, issue #307).
 */
const TARMAR_ODDS_KEY = 'odds';

/**
 * The same for a classic blow's in [classic_menu]. The table's own ``odds``
 * is the to-hit roll those sentences are filled with, not one of them.
 */
const CLASSIC_ODDS_KEY = 'odds_damage';

/**
 * A pattern's source matching any of a table's odds sentences, read from
 * the table's own keys, so a spec that reads "its odds" goes on matching
 * when the menu gains a sentence for another kind of blow.
 * @param {Object<string, string>} table - one profile's menu words
 * @param {string} key - the key its odds sentences are filed under
 * @param {Object<string, string>} fills - as sentencePattern takes them
 * @returns {string}
 */
function anyOdds(table, key, fills) {
    const sentences = Object.keys(table)
        .filter((name) => name === key || name.startsWith(`${key}_`))
        .map((name) => sentencePattern(table[name], fills));
    if (!sentences.length) {
        throw new Error(`the menu's words hold no "${key}" sentence`);
    }
    return `(?:${sentences.join('|')})`;
}

/**
 * Any of a Tarmar blow's odds: "2 in 20 to hit, 1d6-1 less 1 armour (about
 * 2 a hit)", with or without armour, or only on a natural 20.
 * @param {Object<string, string>} [fills]
 * @returns {string} a pattern's source
 */
function tarmarOdds(fills = {}) {
    return anyOdds(menuWords().tarmar, TARMAR_ODDS_KEY, fills);
}

/**
 * Any of a classic blow's odds: "10 or less on 3d6 to hit (about 50%), 2d6
 * less 2 armour (about 5 a hit)", with or without armour, or only on double
 * or triple damage.
 * @param {Object<string, string>} [fills] - ``odds`` for the to-hit roll
 * @returns {string} a pattern's source
 */
function classicOdds(fills = {}) {
    return anyOdds(menuWords().classic, CLASSIC_ODDS_KEY, fills);
}

module.exports = { menuWords, sentencePattern, menuLine, filledSentencePattern, tarmarOdds, classicOdds };
