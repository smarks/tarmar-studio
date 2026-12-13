/**
 * How long the fake Ollama (e2e/fake-ollama.js) holds each kind of reply, read
 * here once so the fake and the specs that wait on it agree (tarmar-studio
 * #251). Each is overridable from the environment, which Playwright hands to
 * the fake's process and to the specs alike.
 */

// How long a reply that says "slowly" pauses after its first words.
const SLOW_PAUSE_MS = Number(process.env.FAKE_OLLAMA_SLOW_PAUSE_MS || 6000);
// How long a "dice step" plan takes, which is how long the page has to show
// that the turn is planning (issue #569); a "weigh it up" plan pauses this
// long before its first token and again after it (tarmar-studio #251).
const MARKER_PAUSE_MS = Number(process.env.FAKE_OLLAMA_MARKER_PAUSE_MS || 4000);
// How long a request "behind another table" is held before anything is sent,
// not even headers, as Ollama holds one queued behind another turn (issue
// #64). Past the server's 10 s keep-alive, so the page is told it waits.
const QUEUE_PAUSE_MS = Number(process.env.FAKE_OLLAMA_QUEUE_PAUSE_MS || 12000);

// Not a pause of the fake's: what a loaded machine may add to them before the
// page shows the next thing, the dev server's own work around each model call.
// Kept here so every wait on the fake is built from this one file.
const SERVER_SLACK_MS = 20000;

module.exports = { SLOW_PAUSE_MS, MARKER_PAUSE_MS, QUEUE_PAUSE_MS, SERVER_SLACK_MS };
