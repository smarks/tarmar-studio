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
const { filledWithRoles, fixedParts, sentenceIn, withRolesFilled } = require('./sentences');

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
/** Each role placeholder's configured name, read with the first app's words. */
let readRolePlaceholders = null;

/**
 * Every table of an app's refusal words. Read through the Django shell on
 * the app's first call only: the settings load the words once at startup, so
 * they cannot change under a running suite, and a shell per sentence cost
 * seconds apiece on a loaded machine (#156). The same call reads the role
 * names a sentence's {game_master}, {dm} and {ai_game_master} take
 * (common.roles.ROLE_PLACEHOLDER_VALUES), as fixed for the run as the words.
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app
 * @returns {Object<string, Object<string, string>>}
 */
function refusalWords(app) {
    if (!readRefusalWords.has(app)) {
        if (!Object.hasOwn(REFUSAL_WORDS_MODULES, app)) {
            throw new Error(`no refusal words for the app ${JSON.stringify(app)}`);
        }
        const { words, roles } = readDjangoJson(`
import dataclasses, json
from common.roles import ROLE_PLACEHOLDER_VALUES
from ${REFUSAL_WORDS_MODULES[app]} import refusal_words
print('REFUSAL_WORDS', json.dumps({"words": dataclasses.asdict(refusal_words()), "roles": ROLE_PLACEHOLDER_VALUES}))
`, 'REFUSAL_WORDS');
        readRefusalWords.set(app, words);
        readRolePlaceholders = roles;
    }
    return readRefusalWords.get(app);
}

/**
 * One refusal sentence, with the role names read alongside its app's words.
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app
 * @param {string} table
 * @param {string} key
 * @returns {{sentence: string, roles: Object<string, string>}}
 */
function refusalSentence(app, table, key) {
    const sentence = sentenceIn(refusalWords(app), table, key);
    return { sentence, roles: readRolePlaceholders };
}

/**
 * One refusal, as the server would say it. A role a sentence names
 * ({game_master}, {dm}, {ai_game_master}) is filled with the configured role
 * name, as common.roles.with_role_names fills it, and a field given under a
 * role's name is refused (TypeError) as it is there, so the spec fails
 * (e2e/sentences.js's filledWithRoles; e2e/sentences.spec.js holds the two
 * fillings together).
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app The app whose file holds it.
 * @param {string} table The file's table (one per module).
 * @param {string} key The sentence's key in that table.
 * @param {Object<string, string|number>} [fields] What fills its other {names}.
 * @returns {string}
 */
function refusal(app, table, key, fields = {}) {
    const { sentence, roles } = refusalSentence(app, table, key);
    return filledWithRoles(sentence, fields, roles);
}

/**
 * The words of a refusal that stay the same whatever fills its {names}, for a
 * page that shows the sentence filled with values the spec cannot know. A
 * role the sentence names is filled first, with the configured role name
 * (common.roles.with_role_names), since the page shows it filled.
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app
 * @param {string} table
 * @param {string} key
 * @returns {string[]} The non-empty runs of text between its {names}.
 */
function refusalFixedParts(app, table, key) {
    const { sentence, roles } = refusalSentence(app, table, key);
    return fixedParts(withRolesFilled(sentence, roles));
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
