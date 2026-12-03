/**
 * The two roles' names, read from config/role-names.toml (issue #198), so a
 * spec asserts whatever the site is configured to call them and never spells
 * one itself. ROLE_NAMES_FILE names another file, read against the repository
 * root as the server reads it (common.role_names).
 *
 * The file is flat: [human] holds four names, [ai] the prefix that makes them
 * the AI's. This reads exactly that shape and throws on anything else, so a
 * file the server would refuse fails here too rather than being half read.
 */

const fs = require('fs');
const path = require('path');

function readRoleNames(file) {
    const tables = {};
    let table = null;
    for (const raw of fs.readFileSync(file, 'utf8').split('\n')) {
        const line = raw.trim();
        if (!line || line.startsWith('#')) continue;
        const heading = line.match(/^\[(\w+)\]$/);
        if (heading) {
            table = heading[1];
            tables[table] = {};
            continue;
        }
        const pair = line.match(/^(\w+)\s*=\s*"([^"\\]*)"$/);
        if (!pair || !table) throw new Error(`${file}: cannot read the line ${JSON.stringify(raw)}`);
        tables[table][pair[1]] = pair[2];
    }
    const { human, ai } = tables;
    if (!human || !ai || !ai.prefix) throw new Error(`${file}: needs [human] and [ai] with a prefix`);
    const prefixed = Object.fromEntries(Object.entries(human).map(([form, name]) => [form, `${ai.prefix}${name}`]));
    return { human, ai: prefixed };
}

const ROLE_NAMES = readRoleNames(
    path.resolve(__dirname, '..', process.env.ROLE_NAMES_FILE || 'config/role-names.toml'),
);

module.exports = { ROLE_NAMES };
