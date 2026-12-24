/**
 * Configured sentences filled the way the server fills them.
 *
 * The app's words (config/*-refusals.toml, config/battle-rulings.toml) are
 * loaded once at startup, and their loaders admit only bare {name} fields and
 * the {{ and }} escapes (common/message_templates.py), so a spec can read a
 * table once and fill its sentences here, as Python's str.format would. The
 * helpers used to ask a Django shell for every sentence, a new interpreter
 * and a Django load apiece, seconds each on a loaded machine; a test reading
 * a handful ran out of its time (issue #156).
 */

/** A sentence's pieces: its escapes, its {name} fields and the text between. */
const SENTENCE_PIECES = /(\{\{|\}\}|\{\w+\})/;

/**
 * The pieces of ``sentence``, refusing a shape the loaders do not admit, so
 * a sentence this cannot fill as the server would fails loudly.
 * @param {string} sentence
 * @returns {string[]}
 */
function sentencePieces(sentence) {
    const pieces = sentence.split(SENTENCE_PIECES);
    for (const piece of pieces) {
        if (!/^(\{\{|\}\}|\{\w+\})$/.test(piece) && /[{}]/.test(piece)) {
            throw new Error(`a sentence with more than bare {name} fields: ${JSON.stringify(sentence)}`);
        }
    }
    return pieces;
}

/**
 * The field named by ``piece``, or null when it is text or an escape.
 * @param {string} piece
 * @returns {string|null}
 */
function fieldName(piece) {
    const field = piece.match(/^\{(\w+)\}$/);
    return field ? field[1] : null;
}

/**
 * ``sentence`` with each {name} filled from ``fields``, as str.format does.
 * @param {string} sentence
 * @param {Object<string, string|number>} fields
 * @returns {string}
 */
function filledSentence(sentence, fields) {
    return sentencePieces(sentence).map((piece) => {
        if (piece === '{{') {
            return '{';
        }
        if (piece === '}}') {
            return '}';
        }
        const name = fieldName(piece);
        if (name === null) {
            return piece;
        }
        if (!Object.hasOwn(fields, name)) {
            throw new Error(`nothing to fill {${name}} in ${JSON.stringify(sentence)}`);
        }
        return String(fields[name]);
    }).join('');
}

/**
 * The runs of ``sentence`` that stay the same whatever fills its {names},
 * stripped, and the empty ones left out: string.Formatter().parse's literal
 * texts, which end at each field and after each escape.
 * @param {string} sentence
 * @returns {string[]}
 */
function fixedParts(sentence) {
    const runs = [''];
    for (const piece of sentencePieces(sentence)) {
        if (piece === '{{' || piece === '}}') {
            runs[runs.length - 1] += piece[0];
            runs.push('');
        } else if (fieldName(piece) !== null) {
            runs.push('');
        } else {
            runs[runs.length - 1] += piece;
        }
    }
    return runs.map((run) => run.trim()).filter((run) => run !== '');
}

/**
 * One sentence of a words table read by ``readTables``.
 * @param {Object<string, Object<string, string>>} tables
 * @param {string} table
 * @param {string} key
 * @returns {string}
 */
function sentenceIn(tables, table, key) {
    const sentence = tables[table]?.[key];
    if (typeof sentence !== 'string') {
        throw new Error(`no sentence [${table}] ${key} in the configured words`);
    }
    return sentence;
}

module.exports = {
    sentencePieces, fieldName, filledSentence, fixedParts, sentenceIn,
};
