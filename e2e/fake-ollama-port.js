/**
 * Where the fake Ollama (e2e/fake-ollama.js) listens: the app's E2E_PORT plus
 * 1000, so two worktrees' runs each have their own (issue #515). Read here once
 * so playwright.config.js, which starts it, and a spec that asks it what it
 * answered (tarmar-studio #408) agree.
 */

const FAKE_OLLAMA_PORT_OFFSET = 1000;

const fakeOllamaPort = String(Number(process.env.E2E_PORT || '8000') + FAKE_OLLAMA_PORT_OFFSET);
const fakeOllamaOrigin = `http://127.0.0.1:${fakeOllamaPort}`;

module.exports = { fakeOllamaPort, fakeOllamaOrigin };
