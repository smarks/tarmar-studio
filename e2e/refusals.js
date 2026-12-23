/**
 * The words the app refuses a request in, read from the running settings (#97).
 *
 * The refusals are configuration (config/battle-refusals.toml,
 * config/gm-refusals.toml, config/characters-refusals.toml,
 * config/parties-refusals.toml and config/common-refusals.toml, loaded into
 * settings.BATTLE_REFUSAL_WORDS, GM_REFUSAL_WORDS, CHARACTERS_REFUSAL_WORDS,
 * PARTIES_REFUSAL_WORDS and COMMON_REFUSAL_WORDS at startup): Spencer edits them with no Python and
 * no spec, so the specs read them rather than typing a sentence here, and
 * fill a sentence's {names} as the server does (e2e/sentences.js). The
 * pattern is e2e/rulings.js's.
 */

const { readDjangoJson } = require('./django');
const { filledSentence, fixedParts, sentenceIn } = require('./sentences');

/** The settings each app's refusal words are loaded into, by app. */
const REFUSAL_WORDS_MODULES = {
    battle: 'battle.refusal_words',
    gm: 'gm.refusal_words',
    characters: 'characters.refusal_words',
    common: 'common.refusal_words',
    parties: 'parties.refusal_words',
};

/** Each app's refusal words once read, for every later call in this process. */
const readRefusalWords = new Map();

/**
 * Every table of an app's refusal words. Read through the Django shell on
 * the app's first call only: the settings load the words once at startup, so
 * they cannot change under a running suite, and a shell per sentence cost
 * seconds apiece on a loaded machine (#156). A role a sentence names was
 * filled as the words loaded (common.wording.load_wording, #321).
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app
 * @returns {Object<string, Object<string, string>>}
 */
function refusalWords(app) {
    if (!readRefusalWords.has(app)) {
        if (!Object.hasOwn(REFUSAL_WORDS_MODULES, app)) {
            throw new Error(`no refusal words for the app ${JSON.stringify(app)}`);
        }
        readRefusalWords.set(app, readDjangoJson(`
import dataclasses, json
from ${REFUSAL_WORDS_MODULES[app]} import refusal_words
print('REFUSAL_WORDS', json.dumps(dataclasses.asdict(refusal_words())))
`, 'REFUSAL_WORDS'));
    }
    return readRefusalWords.get(app);
}

/**
 * One refusal, as the server would say it: its roles already filled, and
 * its other {names} from ``fields``.
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app The app whose file holds it.
 * @param {string} table The file's table (one per module).
 * @param {string} key The sentence's key in that table.
 * @param {Object<string, string|number>} [fields] What fills its other {names}.
 * @returns {string}
 */
function refusal(app, table, key, fields = {}) {
    return filledSentence(sentenceIn(refusalWords(app), table, key), fields);
}

/**
 * The words of a refusal that stay the same whatever fills its {names}, for a
 * page that shows the sentence filled with values the spec cannot know. Its
 * roles were filled as the words loaded, as the page shows them.
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app
 * @param {string} table
 * @param {string} key
 * @returns {string[]} The non-empty runs of text between its {names}.
 */
function refusalFixedParts(app, table, key) {
    return fixedParts(sentenceIn(refusalWords(app), table, key));
}

/**
 * What a check's line ends with when a Game Master called it past the rules,
 * as the server words it (characters.refusal_words.game_master_call_note):
 * the sheet's script appends the note the server sends (#85).
 * @param {string} call What the Game Master called the check past.
 * @returns {string}
 */
function gameMasterCallNote(call) {
    return readDjangoJson(`
import json
from characters.refusal_words import game_master_call_note
print('CALL_NOTE', json.dumps(game_master_call_note(${JSON.stringify(call)})))
`, 'CALL_NOTE');
}

/**
 * The configured reason a rolled Origin is final, which a player's sheet
 * prints beside it and a refused change answers with (#970, #85).
 * @returns {string}
 */
function rolledOriginFixed() {
    return refusal('characters', 'services', 'roll_fixed_origin');
}

module.exports = {
    REFUSAL_WORDS_MODULES, refusal, refusalFixedParts, gameMasterCallNote, rolledOriginFixed,
};
