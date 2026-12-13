/**
 * The home page's guide to the site, as the specs find its rows.
 *
 * A row carries its key as data-guide, and the keys are declared once, in
 * accounts/home_guide.py. A spec that singles a row out reads its key from
 * there through the Django shell, as gate-hint.spec.js reads the gate's
 * settings, so no key is typed a second time here. The keys do not change
 * under a running server, so the shell runs once a worker (readDjangoJsonOnce,
 * issue #319).
 */

const { readDjangoJsonOnce } = require('./django');

/** The guide's rows on the home page. */
const GUIDE_ROWS = '.guide-list li';

/**
 * The guide's keys as the server in hand declares them.
 * @returns {{keys: string[], playKey: string, commentKey: string}} every
 *     row's key in the page's order, and the keys of the row for playing and
 *     of the row that leaves the site to take a comment
 */
function readHomeGuide() {
    return readDjangoJsonOnce(`
import json
from accounts.home_guide import COMMENT_KEY, GUIDE_ENTRIES, PLAY_KEY
print('HOME_GUIDE', json.dumps({
    'keys': [entry.key for entry in GUIDE_ENTRIES],
    'playKey': PLAY_KEY,
    'commentKey': COMMENT_KEY,
}))
`, 'HOME_GUIDE');
}

/**
 * The selector of one row of the guide.
 * @param {string} key - one of readHomeGuide()'s keys
 * @returns {string}
 */
function guideRow(key) {
    return `${GUIDE_ROWS}[data-guide="${key}"]`;
}

module.exports = { GUIDE_ROWS, readHomeGuide, guideRow };
