/**
 * The words the app refuses a request in, read from the running settings (#97).
 *
 * The refusals are configuration (config/battle-refusals.toml,
 * config/gm-refusals.toml, config/characters-refusals.toml,
 * config/parties-refusals.toml and config/common-refusals.toml, loaded into
 * settings.BATTLE_REFUSAL_WORDS, GM_REFUSAL_WORDS, CHARACTERS_REFUSAL_WORDS,
 * PARTIES_REFUSAL_WORDS and COMMON_REFUSAL_WORDS at startup): Spencer edits them with no Python and
 * no spec, so the specs read them, and have the server fill a sentence's
 * {names}, rather than typing a sentence here. The pattern is e2e/rulings.js's.
 */

const { readDjangoJson } = require('./django');

/** The settings each app's refusal words are loaded into, by app. */
const REFUSAL_WORDS_MODULES = {
    battle: 'battle.refusal_words',
    gm: 'gm.refusal_words',
    characters: 'characters.refusal_words',
    common: 'common.refusal_words',
    parties: 'parties.refusal_words',
};

/**
 * One refusal, as the server would say it. A role a sentence names
 * ({game_master}, {dm}, {ai_game_master}) is filled with the configured role
 * names by common.roles.with_role_names, the server's own filling, so a field
 * given under a role's name is refused there (TypeError) as it is on the
 * server, and the spec fails.
 * @param {'battle'|'gm'|'characters'|'parties'|'common'} app The app whose file holds it.
 * @param {string} table The file's table (one per module).
 * @param {string} key The sentence's key in that table.
 * @param {Object<string, string|number>} [fields] What fills its other {names}.
 * @returns {string}
 */
function refusal(app, table, key, fields = {}) {
    return readDjangoJson(`
import json
from common.roles import with_role_names
from ${REFUSAL_WORDS_MODULES[app]} import refusal_words
sentence = getattr(getattr(refusal_words(), ${JSON.stringify(table)}), ${JSON.stringify(key)})
print('REFUSAL', json.dumps(with_role_names(sentence, **json.loads(${JSON.stringify(JSON.stringify(fields))}))))
`, 'REFUSAL');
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
    return readDjangoJson(`
import json, string
from common.role_names import ROLE_PLACEHOLDERS
from common.roles import with_role_names
from ${REFUSAL_WORDS_MODULES[app]} import refusal_words
sentence = getattr(getattr(refusal_words(), ${JSON.stringify(table)}), ${JSON.stringify(key)})
# The roles first, as the page shows them; every other name is put back as
# itself, so the runs split only at what the spec cannot know.
others = {name for _text, name, _spec, _conversion in string.Formatter().parse(sentence) if name and name not in ROLE_PLACEHOLDERS}
sentence = with_role_names(sentence, **{name: '{' + name + '}' for name in others})
parts = [text.strip() for text, _name, _spec, _conversion in string.Formatter().parse(sentence)]
print('REFUSAL_PARTS', json.dumps([part for part in parts if part]))
`, 'REFUSAL_PARTS');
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

module.exports = { refusal, refusalFixedParts, gameMasterCallNote, rolledOriginFixed };
