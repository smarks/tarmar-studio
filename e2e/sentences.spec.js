/**
 * e2e/sentences.js fills a configured sentence as Python's str.format would,
 * and finds its fixed parts as string.Formatter().parse would (#156).
 *
 * The specs stopped asking a Django shell for each sentence and fill them in
 * JS instead, so nothing but this test holds the two fillings together. One
 * shell call returns, for every sentence the specs read (the rulings' words
 * and each app's refusals), what Python makes of it, along with a few
 * sentences that use the {{ and }} escapes; each is then filled here and
 * compared. Each is also filled with the role names, as
 * common.roles.with_role_names fills it, and split with only its roles
 * filled, as e2e/refusals.js does for a refusal.
 *
 * No browser: the plain `test`, as e2e/django-shell.spec.js has it.
 */

const { test, expect } = require('@playwright/test');
const { readDjangoJson } = require('./django');
const { RULING_WORDS_MODULE } = require('./rulings');
const { REFUSAL_WORDS_MODULES } = require('./refusals');
const {
    fieldName, filledSentence, filledWithRoles, fixedParts, sentencePieces, withRolesFilled,
} = require('./sentences');

/** The loaders' {{ and }} escapes, which no configured sentence may use yet. */
const ESCAPED_SENTENCES = ['a {{b}} {x} c', '{{x}}', 'x {{ y {z}}}', '{x}{y}', ' {x} '];

/**
 * Every configured sentence and the escaped ones, each with Python's filling
 * (every {name} given as "<name>"), its fixed parts, its filling with the
 * role names (with_role_names, every other {name} as "<name>") and the fixed
 * parts of it with only its roles filled; and the role names; from one
 * shell call.
 * @returns {{roles: Object<string, string>, sentences: {where: string,
 *   sentence: string, filled: string, parts: string[], withRoles: string,
 *   roleParts: string[]}[]}}
 */
function pythonsSentences() {
    const sources = { rulings: RULING_WORDS_MODULE };
    for (const [app, module] of Object.entries(REFUSAL_WORDS_MODULES)) {
        sources[`${app} refusals`] = module;
    }
    return readDjangoJson(`
import dataclasses, importlib, json, string
from common.roles import ROLE_PLACEHOLDER_VALUES, with_role_names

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

def escaped(text):
    return text.replace("{", "{{").replace("}", "}}")

def roles_only(parsed):
    """The sentence again, with only its role fields filled."""
    return "".join(
        escaped(text)
        + (
            ""
            if name is None
            else escaped(ROLE_PLACEHOLDER_VALUES[name])
            if name in ROLE_PLACEHOLDER_VALUES
            else "{" + name + "}"
        )
        for text, name, _spec, _conversion in parsed
    )

def python_filling(where, sentence):
    parsed = list(string.Formatter().parse(sentence))
    names = {name for _text, name, _spec, _conversion in parsed if name is not None}
    others = names - set(ROLE_PLACEHOLDER_VALUES)
    with_roles_parsed = string.Formatter().parse(roles_only(parsed))
    return {
        "where": where,
        "sentence": sentence,
        "filled": sentence.format(**{name: f"<{name}>" for name in names}),
        "parts": [text.strip() for text, *_rest in parsed if text.strip()],
        "withRoles": with_role_names(sentence, **{name: f"<{name}>" for name in others}),
        "roleParts": [text.strip() for text, *_rest in with_roles_parsed if text.strip()],
    }

found = []
for source, module in json.loads(${JSON.stringify(JSON.stringify(sources))}).items():
    found.extend(sentences_in(read_words(module), source))
for index, sentence in enumerate(json.loads(${JSON.stringify(JSON.stringify(ESCAPED_SENTENCES))})):
    found.append((f"escaped[{index}]", sentence))
print("PYTHON_SENTENCES", json.dumps({
    "roles": ROLE_PLACEHOLDER_VALUES,
    "sentences": [python_filling(*each) for each in found],
}))
`, 'PYTHON_SENTENCES');
}

test.describe('Configured sentences filled in JS', () => {
    test('fill and split every sentence as Python does', () => {
        const { roles, sentences: pythons } = pythonsSentences();
        const sources = new Set(pythons.map(({ where }) => where.split('.')[0]));

        expect([...sources].sort()).toEqual([
            'battle refusals', 'characters refusals', 'common refusals', 'gm refusals',
            'parties refusals', 'rulings',
            ...ESCAPED_SENTENCES.map((_sentence, index) => `escaped[${index}]`),
        ].sort());
        const ours = pythons.map(({ where, sentence }) => {
            const names = sentencePieces(sentence).map(fieldName).filter((name) => name !== null);
            const fields = Object.fromEntries(names.map((name) => [name, `<${name}>`]));
            const others = Object.fromEntries(
                Object.entries(fields).filter(([name]) => !Object.hasOwn(roles, name)),
            );
            return {
                where,
                sentence,
                filled: filledSentence(sentence, fields),
                parts: fixedParts(sentence),
                withRoles: filledWithRoles(sentence, others, roles),
                roleParts: fixedParts(withRolesFilled(sentence, roles)),
            };
        });
        expect(ours).toEqual(pythons);
    });

    test('refuse a field given under a role\'s name, as with_role_names does', () => {
        const roles = { ai_game_master: 'A', dm: 'D', game_master: 'G' };
        for (const role of Object.keys(roles)) {
            expect(() => filledWithRoles(`{${role}}`, { [role]: 'someone' }, roles)).toThrow(TypeError);
        }
    });
});
