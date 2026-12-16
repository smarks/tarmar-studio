/**
 * A failing local test keeps a recording that opens, and a passing one leaves
 * nothing (issue #376, e2e/traces.js). The recorder is driven here with a
 * stand-in for the test it records for, because the real one would have to
 * fail.
 */

const fs = require('fs');
const os = require('os');
const path = require('path');
const { chromium } = require('@playwright/test');
const { test, expect } = require('./fixtures');
const { testTraces } = require('./traces');

// The last record of a complete zip. The recordings Playwright's own option
// left under Node 26 had none, and no viewer opened them.
const END_OF_ZIP = Buffer.from('504b0506', 'hex');
// More than the 64 KB past which that happened.
const LONG_PAGE = `<p>${'The gate is shut. '.repeat(8000)}</p>`;

/** What the recorder reads of a test, writing into ``directory``. */
function standIn(directory, status) {
    return {
        title: 'a stand-in',
        status,
        expectedStatus: 'passed',
        attachments: [],
        outputPath: (name) => path.join(directory, name),
    };
}

/** Somewhere to keep recordings that no run's output folder has to hold. */
const keptDirectory = () => fs.mkdtempSync(path.join(os.tmpdir(), 'tarmar-e2e-kept-'));

test.describe('The recordings of a local run', () => {
    // A browser of its own: the suite's is already recorded by the fixture.
    let browser;
    test.beforeAll(async () => { browser = await chromium.launch(); });
    test.afterAll(async () => { await browser.close(); });

    async function recordTwoContexts(testInfo, failing) {
        const traces = testTraces(testInfo);
        const closedEarly = await browser.newContext();
        await traces.record(closedEarly);
        await (await closedEarly.newPage()).setContent(LONG_PAGE);
        await closedEarly.close();
        const leftOpen = await browser.newContext();
        await traces.record(leftOpen);
        await (await leftOpen.newPage()).setContent(LONG_PAGE);
        await traces.settle(failing);
        await leftOpen.close();
    }

    for (const { named, status, failing } of [
        { named: 'a test that failed', status: 'failed', failing: false },
        { named: 'a test that ran out of time', status: 'timedOut', failing: false },
        { named: 'a test its fixture is about to fail', status: 'passed', failing: true },
    ]) {
        test(`${named} keeps one for each context, and each is whole`, async () => {
            const directory = keptDirectory();
            const recorded = standIn(directory, status);

            await recordTwoContexts(recorded, failing);

            expect(recorded.attachments.map(({ name, path: file }) => [name, path.basename(file)]))
                .toEqual([['trace', 'trace-1.zip'], ['trace', 'trace-2.zip']]);
            for (const { path: file } of recorded.attachments) {
                expect(fs.readFileSync(file).includes(END_OF_ZIP), file).toBe(true);
            }
            fs.rmSync(directory, { recursive: true });
        });
    }

    test('a test that passed leaves nothing', async () => {
        const directory = keptDirectory();
        const recorded = standIn(directory, 'passed');

        await recordTwoContexts(recorded, false);

        expect(recorded.attachments).toEqual([]);
        expect(fs.readdirSync(directory)).toEqual([]);
        fs.rmSync(directory, { recursive: true });
    });
});
