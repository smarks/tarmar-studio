/**
 * e2e/sentences.js fills a configured sentence as Python's str.format would,
 * and finds its fixed parts as string.Formatter().parse would (#156).
 *
 * The specs stopped asking a Django shell for each sentence and fill them in
 * JS instead, so nothing but this test holds the two fillings together. One
 * shell call returns, for every sentence the specs read (the rulings' words
 * and each app's refusals), what Python makes of it, along with a few
 * sentences that use the {{ and }} escapes; each is then filled here and
 * compared. Their roles were filled as the words loaded (#321), so no
 * sentence here names one.
 *
 * No browser: the plain `test`, as e2e/django-shell.spec.js has it.
 */

const { test, expect } = require('@playwright/test');
const { readDjangoJson } = require('./django');
const { RULING_WORDS_MODULE } = require('./rulings');
const { REFUSAL_WORDS_MODULES } = require('./refusals');
const {
    fieldName, filledSentence, fixedParts, sentencePieces,
} = require('./sentences');

/** The loaders' {{ and }} escapes, which no configured sentence may use yet. */
const ESCAPED_SENTENCES = ['a {{b}} {x} c', '{{x}}', 'x {{ y {z}}}', '{x}{y}', ' {x} '];

/**
 * Every configured sentence and the escaped ones, each with Python's filling
 * (every {name} given as "<name>") and its fixed parts, from one shell call.
 * @returns {{where: string, sentence: string, filled: string,
 *   parts: string[]}[]}
 */
function pythonsSentences() {
    const sources = { rulings: RULING_WORDS_MODULE };
    for (const [app, module] of Object.entries(REFUSAL_WORDS_MODULES)) {
        sources[`${app} refusals`] = module;
    }
    return readDjangoJson(`
import dataclasses, importlib, json, string

def sentences_in(value, where):
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from sentences_in(inner, f"{where}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, inner in enumerate(value):
            yield from sentences_in(inner, f"{where}[{index}]")

def read_words(module):
    loaded = importlib.import_module(module)
    reader = loaded.words if hasattr(loaded, "words") else loaded.refusal_words
    return dataclasses.asdict(reader())

def python_filling(where, sentence):
    parsed = list(string.Formatter().parse(sentence))
    names = {name for _text, name, _spec, _conversion in parsed if name is not None}
    return {
        "where": where,
        "sentence": sentence,
        "filled": sentence.format(**{name: f"<{name}>" for name in names}),
        "parts": [text.strip() for text, *_rest in parsed if text.strip()],
    }

found = []
for source, module in json.loads(${JSON.stringify(JSON.stringify(sources))}).items():
    found.extend(sentences_in(read_words(module), source))
for index, sentence in enumerate(json.loads(${JSON.stringify(JSON.stringify(ESCAPED_SENTENCES))})):
    found.append((f"escaped[{index}]", sentence))
print("PYTHON_SENTENCES", json.dumps([python_filling(*each) for each in found]))
`, 'PYTHON_SENTENCES');
}

test.describe('Configured sentences filled in JS', () => {
    test('fill and split every sentence as Python does', () => {
        const pythons = pythonsSentences();
        const sources = new Set(pythons.map(({ where }) => where.split('.')[0]));

        expect([...sources].sort()).toEqual([
            'battle refusals', 'characters refusals', 'common refusals', 'gm refusals',
            'parties refusals', 'rulings',
            ...ESCAPED_SENTENCES.map((_sentence, index) => `escaped[${index}]`),
        ].sort());
        const ours = pythons.map(({ where, sentence }) => {
            const names = sentencePieces(sentence).map(fieldName).filter((name) => name !== null);
            const fields = Object.fromEntries(names.map((name) => [name, `<${name}>`]));
            return {
                where,
                sentence,
                filled: filledSentence(sentence, fields),
                parts: fixedParts(sentence),
            };
        });
        expect(ours).toEqual(pythons);
    });
});
