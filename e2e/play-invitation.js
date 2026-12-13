/**
 * The way from the home page into the compendium, and the invitation to
 * play, as the specs find them (issue #312).
 *
 * The home page's first path opens the Introduction, and the reference spec
 * reaches that page by it, as a visitor does. One partial
 * (accounts/partials/play_invitation.html) draws the invitation wherever a
 * page extends it to a visitor who is not signed in: on the home page's
 * second path, and in a box at the foot of every reference page. The page's
 * words are configuration, so the path is found by its id and the
 * invitation's two buttons by their classes, each named here once for both
 * pages' specs.
 */

/** The home page's first path, for the curious. */
const CURIOUS_PATH = '#path-curious';
/** Its button, which opens the Introduction. */
const CURIOUS_BUTTON = `${CURIOUS_PATH} .button`;
/** The invitation's Log in button. */
const LOG_IN_BUTTON = '.invitation-log-in';
/** Its Create an account button. */
const CREATE_ACCOUNT_BUTTON = '.invitation-create-account';

module.exports = {
    CURIOUS_PATH,
    CURIOUS_BUTTON,
    LOG_IN_BUTTON,
    CREATE_ACCOUNT_BUTTON,
};
