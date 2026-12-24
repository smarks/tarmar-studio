/**
 * A Game Master's rulings' words, read from the running settings (#867, #37).
 *
 * The words are configuration (config/battle-rulings.toml, loaded into
 * settings.BATTLE_RULINGS_WORDING at startup): Spencer edits them with no
 * Python and no spec, so the specs read them, and have the server build the
 * log lines it would write, rather than typing a sentence here. The pattern
 * is e2e/gate-hint.spec.js's.
 */

const { readDjangoJson, readDjangoJsonOnce } = require('./django');
const { filledSentence, fixedParts, sentenceIn } = require('./sentences');

/** The module whose ``words()`` the rulings' words are loaded through. */
const RULING_WORDS_MODULE = 'battle.wording';

/**
 * Every table of the rulings' words: ``{common, hth_agreement, magic_bounds}``.
 * Read through the Django shell on a worker's first call only
 * (readDjangoJsonOnce): the settings load the words once at startup, so they
 * cannot change under a running suite, and a shell per read cost seconds
 * apiece on a loaded machine (#156).
 * @returns {Object<string, Object<string, string>>}
 */
function rulingWords() {
    return readDjangoJsonOnce(`
import dataclasses, json
from ${RULING_WORDS_MODULE} import words
print('RULING_WORDS', json.dumps(dataclasses.asdict(words())))
`, 'RULING_WORDS');
}

/**
 * One configured battle sentence (config/battle-rulings.toml), filled the
 * way the server and the page fill it, so a spec never types the wording.
 * @param {string} table The sentence's table, e.g. ``battle_list``.
 * @param {string} key The sentence's key in it.
 * @param {Object<string, string|number>} [fields] What fills its ``{names}``.
 * @returns {string}
 */
function battleWord(table, key, fields = {}) {
    return filledSentence(sentenceIn(rulingWords(), table, key), fields);
}

/**
 * The log line the server writes when a Game Master marks or lifts the
 * whole battle hand-to-hand by agreement.
 * @param {{agreed: boolean, username: string}} change
 * @returns {string}
 */
function hthWholeBattleLogLine({ agreed, username }) {
    return readDjangoJson(`
import json
from battle.agreement import change_message
from battle.wording import game_master_name
print('HTH_LOG_LINE', json.dumps(change_message(whole_battle=${agreed ? 'True' : 'False'}, pair=None, agreed=${agreed ? 'True' : 'False'}, names={}, by=game_master_name(${JSON.stringify(username)}))))
`, 'HTH_LOG_LINE');
}

/**
 * The log line the server writes when a Game Master lifts, or holds again,
 * bounds for a figure.
 * @param {{bounds: string[], name: string, lifted: boolean, username: string}} change
 * @returns {string}
 */
function magicBoundsLogLine({ bounds, name, lifted, username }) {
    return readDjangoJson(`
import json
from battle.magic_bounds import change_message
from battle.wording import game_master_name
print('BOUNDS_LOG_LINE', json.dumps(change_message(bounds=${JSON.stringify(bounds)}, lifted=${lifted ? 'True' : 'False'}, name=${JSON.stringify(name)}, by=game_master_name(${JSON.stringify(username)}))))
`, 'BOUNDS_LOG_LINE');
}

/**
 * What battle.magic_bounds declares, read in one shell on a worker's first
 * call only (#447, readDjangoJsonOnce): the bounds the loaded canon offers,
 * the keys of the two a spec picks between, the endpoint's field names, and
 * the words for going past each liftable bound alone. All of it is fixed when the server starts, and
 * a spec that read each through a shell of its own spent its timeout on them
 * on a loaded machine, as #156 and #319 found for other reads.
 * @returns {{offered: string[], keys: Object<string, string>,
 *     fields: {combatant: string, bounds: string, lifted: string},
 *     pastAlone: Object<string, {menu: string, log: string}>}}
 */
function magicBoundsFacts() {
    return readDjangoJsonOnce(`
import json
from django.utils.text import capfirst
from battle import magic_bounds
keys = {name: getattr(magic_bounds, name) for name in ("CHANNEL", "PUSH_CAP")}
offered = list(magic_bounds.offered_bounds())
past_alone = {}
for bound in {*offered, *keys.values()}:
    past = magic_bounds.past_by_ruling([bound])
    past_alone[bound] = {"menu": past, "log": capfirst(past)}
print('MAGIC_BOUNDS_FACTS', json.dumps({
    "offered": offered,
    "keys": keys,
    "fields": {
        "combatant": magic_bounds.COMBATANT_FIELD,
        "bounds": magic_bounds.BOUNDS_FIELD,
        "lifted": magic_bounds.LIFTED_FIELD,
    },
    "pastAlone": past_alone,
}))
`, 'MAGIC_BOUNDS_FACTS');
}

/**
 * The bounds the loaded canon imposes, which a Game Master may lift, in the
 * order the page offers them (battle.magic_bounds.offered_bounds).
 * @returns {string[]}
 */
function offeredBounds() {
    return magicBoundsFacts().offered;
}

/**
 * The engine's key for the liftable bounds a spec picks between, by the
 * constant's name in battle.magic_bounds: ``{CHANNEL, PUSH_CAP}``.
 * @returns {Object<string, string>}
 */
function boundKeys() {
    return magicBoundsFacts().keys;
}

/**
 * The magic-bounds endpoint's field names, as battle.magic_bounds declares
 * them: ``{combatant, bounds, lifted}``.
 * @returns {{combatant: string, bounds: string, lifted: string}}
 */
function magicBoundsFields() {
    return magicBoundsFacts().fields;
}

/**
 * The words for going past these lifted bounds, as the menu's cost line
 * carries them and as the battle log prints them beneath the line. One bound
 * alone is read with the rest of magicBoundsFacts; several are put together
 * by the server in a shell of their own.
 * @param {string[]} bounds
 * @returns {{menu: string, log: string}}
 */
function pastByRuling(bounds) {
    const alone = magicBoundsFacts().pastAlone;
    if (bounds.length === 1 && Object.hasOwn(alone, bounds[0])) {
        return alone[bounds[0]];
    }
    return readDjangoJson(`
import json
from django.utils.text import capfirst
from battle.magic_bounds import past_by_ruling
past = past_by_ruling(${JSON.stringify(bounds)})
print('PAST_BY_RULING', json.dumps({'menu': past, 'log': capfirst(past)}))
`, 'PAST_BY_RULING');
}

/**
 * What the magic-bounds panel's (?) says under the loaded canon
 * (tarmar-studio #335): the configured help, naming the bounds it offers and
 * its Hold again button, filled as the page fills it.
 * @returns {string}
 */
function magicBoundsHelp() {
    return readDjangoJson(`
import json
from battle import magic_bounds
from battle.wording import words
bounds_words = words().magic_bounds
text = bounds_words.help.format(
    bounds=magic_bounds.bound_words(magic_bounds.offered_bounds()),
    hold_again=bounds_words.hold_again,
)
print('BOUNDS_HELP', json.dumps(text))
`, 'BOUNDS_HELP');
}

/**
 * One of the battle's own lines (config/battle-rulings.toml, issue #136), as
 * the server would write it.
 * @param {string} table The file's table ("services", "control").
 * @param {string} key The sentence's key in that table.
 * @param {Object<string, string|number>} [fields] What fills its {names}.
 * @returns {string}
 */
function battleLine(table, key, fields = {}) {
    return battleWord(table, key, fields);
}

/**
 * The runs of one of the battle's lines that stay the same whatever fills its
 * {names}, for a line the spec cannot fill in full.
 * @param {string} table
 * @param {string} key
 * @returns {string[]}
 */
function battleLineParts(table, key) {
    return fixedParts(sentenceIn(rulingWords(), table, key));
}

/**
 * How the battle log credits a player's choice (``[services] chosen_by``), up to
 * the option's own line: "chosen by alice —" for an owner, or the words before
 * the owner's name without one (issue #136).
 * @param {string} [owner]
 * @returns {string}
 */
function chosenBy(owner) {
    const cut = '\u0000';
    const filled = battleLine('services', 'chosen_by', {
        owner: owner === undefined ? cut : owner,
        rationale: cut,
    });
    return filled.split(cut)[0].trim();
}

/**
 * The roster card's line for the viewer's own manual figure.
 * @returns {string}
 */
function ownManualLine() {
    return battleLine('control', 'manual_line', { owner: battleLine('control', 'you') });
}

module.exports = {
    battleLine,
    chosenBy,
    ownManualLine,
    battleLineParts,
    RULING_WORDS_MODULE, rulingWords, battleWord, hthWholeBattleLogLine, magicBoundsLogLine, offeredBounds, boundKeys,
    magicBoundsFacts, magicBoundsFields, pastByRuling, magicBoundsHelp,
};
