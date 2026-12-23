/**
 * Shared helper for the Playwright hooks that talk to Django.
 *
 * The setup and teardown hooks operate on the same dev database that
 * `./run dev` serves, so they need the same DEBUG=true environment. Without it
 * settings.py refuses to boot ("SECRET_KEY must be set in the environment when
 * DEBUG=False") and globalSetup kills the entire suite before a single test
 * runs.
 *
 * The two shell helpers pass their script as one argv element, never through a
 * shell (issue #664). They used to interpolate it into a double-quoted `sh`
 * word, where `"` ends the argument and `$name`, `$(...)` and a backtick are
 * all live; six callers were relying on an unenforced safe subset, and the
 * first seeded string carrying a quote, a price or a regex fragment would have
 * seeded something other than what the spec wrote. Callers may now put any
 * string in a script — `JSON.stringify(value)` is a Python literal too.
 */

const { execFileSync, execSync } = require('child_process');

// What Django needs to boot against the dev database (see above).
const djangoEnvironment = () => ({ ...process.env, DEBUG: 'true' });

/**
 * Run `manage.py <args>`, with args as a literal command line.
 *
 * This one still goes through a shell, so its argument must be written out in
 * the call (`'migrate --noinput'`) and never built from a value. Anything
 * carrying a value belongs in runDjangoShell / readDjangoShell below.
 * @param {string} args
 */
function runDjangoCommand(args) {
    execSync(`uv run python manage.py ${args}`, {
        stdio: 'inherit',
        cwd: process.cwd(),
        env: djangoEnvironment()
    });
}

/**
 * Run a Python script in the Django shell, with its output on this process's
 * stdout (several callers read the seeding output in a failed run's log).
 * @param {string} script
 */
function runDjangoShell(script) {
    execFileSync('uv', ['run', 'python', 'manage.py', 'shell', '-c', script], {
        stdio: 'inherit',
        cwd: process.cwd(),
        env: djangoEnvironment(),
    });
}

/**
 * Run a Django shell script and return what it printed, for a spec that has
 * to read a value back out of the database (issue #339, item 31).
 * @param {string} script
 * @returns {string}
 */
function readDjangoShell(script) {
    return execFileSync('uv', ['run', 'python', 'manage.py', 'shell', '-c', script], {
        cwd: process.cwd(),
        encoding: 'utf8',
        env: djangoEnvironment(),
    });
}

/**
 * Run ``parts`` one after another in a single Django shell and return what it
 * printed, as readDjangoShell does. Several reads or seeds share one shell so
 * a spec pays one boot for them all (issue #462); when the shell fails, the
 * error names the part whose line raised, which Python's own traceback, all
 * of it ``File "<string>"``, does not.
 * @param {{label: string, script: string}[]} parts
 * @returns {string}
 */
function readDjangoShellParts(parts) {
    try {
        return readDjangoShell(parts.map((part) => part.script).join('\n'));
    } catch (error) {
        const traceback = String(error.stderr || error.message);
        // The last traceback is the error that ended the script (a chained
        // cause is printed before it), and its first "<string>" frame is the
        // script's own top level: the line of the part that was running, even
        // when it called into a function another part defined.
        const blocks = traceback.split('Traceback (most recent call last):');
        const first = blocks[blocks.length - 1].match(/File "<string>", line (\d+)/);
        const failedLine = first ? Number(first[1]) : null;
        let firstLine = 1;
        const failed = parts.find((part) => {
            const lastLine = firstLine + part.script.split('\n').length - 1;
            const holds = failedLine !== null && failedLine <= lastLine;
            firstLine = lastLine + 1;
            return holds;
        });
        const where = failed ? failed.label : 'a part the traceback does not name';
        throw new Error(`${where} failed in the Django shell:\n${traceback}`, { cause: error });
    }
}

/**
 * Run a Django shell script that prints one line, ``<tag> <json>``, and return
 * the parsed JSON: how a spec reads the loaded canon's rules, or values the
 * server computes, without typing them.
 * @param {string} script - prints ``tag + " " + json.dumps(...)`` once
 * @param {string} tag - the line's first word
 * @returns {any}
 */
function readDjangoJson(script, tag) {
    return taggedJson(readDjangoShell(script), tag);
}

/**
 * The JSON on ``output``'s line that starts with ``tag``.
 * @param {string} output - what a Django shell printed
 * @param {string} tag - the line's first word
 * @returns {any}
 */
function taggedJson(output, tag) {
    const prefix = `${tag} `;
    const line = output.split('\n').find((text) => text.startsWith(prefix));
    if (line === undefined) {
        throw new Error(`no ${tag} line in the shell's output:\n${output}`);
    }
    return JSON.parse(line.slice(prefix.length));
}

/** Each run-fixed read's answer, by its tag and script, for this worker. */
const answersReadOnce = new Map();

/**
 * As readDjangoJson, for a read of what cannot change under a running server
 * (the loaded canon and its catalogs): the shell runs on this worker's first
 * call only, and every later call gets that answer. A shell blocks the worker
 * for about a second on a quiet machine and for four to nine under heavy load,
 * and a spec that read the same canon once a test spent its timeout on it
 * (issue #319, as #156). The answer is shared, so a caller must not change it.
 * @param {string} script - prints ``tag + " " + json.dumps(...)`` once
 * @param {string} tag - the line's first word
 * @returns {any}
 */
function readDjangoJsonOnce(script, tag) {
    return readDjangoJsonOnceTogether([{ script, tag }])[0];
}

/**
 * As readDjangoJsonOnce for several run-fixed reads, in one shell: those this
 * worker has not read yet run one after another in a single Django shell, so
 * a spec that needs them all pays one shell's boot, not one each (issue
 * #462). Each script must define every name it reads, since they share the
 * shell's namespace, and each must print its own tag: two reads of one tag
 * are refused, since the shell's output could not tell their lines apart.
 * @param {{script: string, tag: string}[]} reads
 * @returns {any[]} each read's answer, in the order given
 */
function readDjangoJsonOnceTogether(reads) {
    const tags = reads.map((read) => read.tag);
    const repeated = tags.filter((tag, index) => tags.indexOf(tag) !== index);
    if (repeated.length > 0) {
        throw new Error(`reads in one shell need tags of their own; repeated: ${[...new Set(repeated)].join(', ')}`);
    }
    const readKey = ({ script, tag }) => `${tag}\n${script}`;
    const unread = reads.filter((read) => !answersReadOnce.has(readKey(read)));
    if (unread.length > 0) {
        const output = readDjangoShellParts(unread.map((read) => ({ label: `the ${read.tag} read`, script: read.script })));
        for (const read of unread) {
            answersReadOnce.set(readKey(read), taggedJson(output, read.tag));
        }
    }
    return reads.map((read) => answersReadOnce.get(readKey(read)));
}

/**
 * The address every Playwright worker reaches the dev server from, and so the
 * one the per-address limiters key on, unless a spec arrives from an address
 * of its own (specClientAddress below). Declared once here, as
 * common/test_helpers.py declares it once for the Python tests.
 */
const TEST_CLIENT_ADDRESS = '127.0.0.1';

/**
 * The header the dev server takes a client's address from when its peer is
 * loopback: nginx's, which common.helpers.client_ip reads first.
 * playwright.config.js turns that trust on for the dev server, as production
 * has it behind nginx.
 */
const CLIENT_ADDRESS_HEADER = 'X-Real-IP';

/** The /24s the per-worker spec addresses come from (RFC 5737 TEST-NET-2, -3). */
const SPEC_CLIENT_NETWORK = '198.51.100';
const OTHER_SPEC_CLIENT_NETWORK = '203.0.113';

/**
 * A client address of this worker's own, for a spec that reads, spends or
 * releases a per-address limiter's counter.
 *
 * Every other request reaches the server from TEST_CLIENT_ADDRESS, so a
 * counter keyed on it is charged and refunded by every sign-in in every
 * worker (the login limiter charges before the password is checked and
 * refunds a genuine sign-in). A spec reading that counter as a before and
 * after, or deleting its row, races them all: a sign-in charged when the
 * "before" was read and refunded later makes the "after" one short. A
 * context that sends this address is a client of its own, whose counter no
 * other spec touches. One address per worker, from a documentation range
 * (TEST-NET-2, RFC 5737): only one test runs in a worker at a time.
 * @param {{parallelIndex: number}} testInfo
 * @returns {string}
 */
function specClientAddress(testInfo) {
    return workerAddress(SPEC_CLIENT_NETWORK, testInfo);
}

/**
 * A second address of this worker's own, from another documentation range
 * (TEST-NET-3), for a test that needs a client besides specClientAddress's,
 * such as one whose counter must survive a reset of the first.
 * @param {{parallelIndex: number}} testInfo
 * @returns {string}
 */
function otherSpecClientAddress(testInfo) {
    return workerAddress(OTHER_SPEC_CLIENT_NETWORK, testInfo);
}

/**
 * This worker's host in the /24 `network`: parallelIndex is never shared by
 * two tests running at once.
 * @param {string} network - the first three octets
 * @param {{parallelIndex: number}} testInfo
 * @returns {string}
 */
function workerAddress(network, testInfo) {
    const host = testInfo.parallelIndex + 1;
    if (host > 254) {
        throw new Error(`no address in ${network} for worker ${testInfo.parallelIndex}`);
    }
    return `${network}.${host}`;
}

/**
 * The headers a browser context sends to arrive from `address`.
 * @param {string} address
 * @returns {Record<string, string>}
 */
function clientAddressHeaders(address) {
    return { [CLIENT_ADDRESS_HEADER]: address };
}

module.exports = {
    runDjangoCommand,
    runDjangoShell,
    readDjangoShell,
    readDjangoShellParts,
    readDjangoJson,
    taggedJson,
    readDjangoJsonOnce,
    readDjangoJsonOnceTogether,
    TEST_CLIENT_ADDRESS,
    specClientAddress,
    otherSpecClientAddress,
    clientAddressHeaders,
};
