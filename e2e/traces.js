/**
 * A failing test keeps a recording of each browser context it used (issue
 * #376), so a failure seen once can be looked into afterwards. CI records
 * this way too: nothing is retried there any more, so Playwright's
 * 'on-first-retry' would record nothing (issue #393).
 *
 * Playwright's own ``trace: 'retain-on-failure'`` does this by writing one
 * recording per context and reading them back to merge them. Under Node 26,
 * which the Mac's gate runs on, the zip reader Playwright 1.57 bundles never
 * finishes an entry of more than about 64 KB: the test then hangs until its
 * timeout and leaves a recording that cannot be opened. Writing one works, so
 * each context's recording is kept as it is, unmerged.
 *
 * The recording holds the page as it stood at each step, the requests and the
 * console. The film strip of screenshots is left out for its cost. A context
 * is recorded from the moment it opens, because which test will fail is known
 * only afterwards; a passing test's recordings are deleted.
 */

const fs = require('fs');
const os = require('os');
const path = require('path');

// The name Playwright gives its own, which scripts/playwright_report.py reads.
const TRACE_ATTACHMENT = 'trace';

/**
 * The recordings of one test's contexts.
 * @param {import('@playwright/test').TestInfo} testInfo
 */
function testTraces(testInfo) {
    const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'tarmar-e2e-trace-'));
    const written = [];
    const recording = new Map();
    let recorded = 0;

    /** Stop a context's recording and write it, before the context goes. */
    async function write(context) {
        if (!recording.has(context)) return;
        const file = path.join(directory, `trace-${recording.get(context)}.zip`);
        recording.delete(context);
        try {
            await context.tracing.stop({ path: file });
            written.push(file);
        } catch (error) {
            // A browser that has gone takes its recording with it. The test
            // has its own failure to report, which this must not replace.
            console.warn(`no trace kept for ${testInfo.title}: ${error.message}`);
        }
    }

    return {
        /**
         * Record a context until it closes.
         * @param {import('@playwright/test').BrowserContext} context
         */
        async record(context) {
            recorded += 1;
            recording.set(context, recorded);
            await context.tracing.start({ snapshots: true, sources: true });
            const close = context.close.bind(context);
            context.close = async (...options) => {
                await write(context);
                await close(...options);
            };
        },

        /**
         * Keep the recordings of a test that failed; delete any other's.
         * @param {boolean} [failing] - the caller is about to fail the test,
         *   which its status cannot say yet
         */
        async settle(failing = false) {
            for (const context of [...recording.keys()]) {
                await write(context);
            }
            if (failing || testInfo.status !== testInfo.expectedStatus) {
                for (const file of written) {
                    const kept = testInfo.outputPath(path.basename(file));
                    fs.copyFileSync(file, kept);
                    testInfo.attachments.push({
                        name: TRACE_ATTACHMENT, path: kept, contentType: 'application/zip',
                    });
                }
            }
            fs.rmSync(directory, { recursive: true, force: true });
        },
    };
}

module.exports = { testTraces };
