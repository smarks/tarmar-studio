/**
 * Unit tests for api.js — the page's CSRF token, the two POSTs that carry it,
 * and the notify/confirm pair (issues #111 and #338).
 *
 * These three functions were previously hand-copied across
 * character-management.js, chat.js, autosave.js and two templates, so the
 * request they build is now the single shape every POST on the site sends:
 * these tests pin it down header-for-header.
 */

const {
    csrfToken, SCRIPT_CALLER_HEADERS, POST_ANSWERED_EVENT, postWithCsrf, postJson, postForSuccess, bindCommitKeys, formatSigned,
    readCaret, putCaret, elementByFocusKey, filledWords, filledWithRoleNames, appendFilledWords,
    uiNotify, uiConfirm, uiPrompt,
    showFieldError, clearFieldError, FIELD_NETWORK_ERROR, roleName,
    EarlierSaveNotKept, whyNotSent, registerPageSaveQueue, answerSaysKept,
    sendAfterPageSaves, sendChangeAfterPageSaves, sendAfterKeptSaves, sendPickAfterKeptSaves
} = require('../api.js');
const { jsonResponse } = require('./test-helpers');

describe('csrfToken', () => {
    // jest.setup.js installs the <meta name="csrf-token"> tag every page
    // that extends base.html carries, so each test here starts from a real
    // page's arrangement and then takes pieces away.
    afterEach(() => {
        document.body.innerHTML = '';
    });

    test('reads the token base.html puts in the head', () => {
        expect(csrfToken()).toBe('test-token');
    });

    test('falls back to a rendered form field when there is no meta tag', () => {
        document.querySelector('meta[name="csrf-token"]').remove();
        document.body.innerHTML =
            '<input type="hidden" name="csrfmiddlewaretoken" value="form-token">';

        expect(csrfToken()).toBe('form-token');
    });

    test('prefers the meta tag over a form field when both are present', () => {
        document.body.innerHTML =
            '<input type="hidden" name="csrfmiddlewaretoken" value="form-token">';

        expect(csrfToken()).toBe('test-token');
    });

    test('answers with the empty string when the page carries neither', () => {
        document.querySelector('meta[name="csrf-token"]').remove();

        expect(csrfToken()).toBe('');
    });
});

describe('postWithCsrf announces each answer', () => {
    // The framed sheet hears its saves by this (issue #427,
    // expedition-edit-panel.js): every post a page makes comes through here.
    let heard;
    beforeEach(() => {
        fetch.mockClear();
        heard = jest.fn();
        document.addEventListener(POST_ANSWERED_EVENT, heard);
    });
    afterEach(() => {
        document.removeEventListener(POST_ANSWERED_EVENT, heard);
    });

    test.each([[true], [false]])('an answer whose ok is %s, after it came', async (ok) => {
        let answer;
        fetch.mockReturnValue(new Promise((resolve) => { answer = resolve; }));

        const posted = postWithCsrf('/test-url/', 'test-token', { value: 1 });
        await Promise.resolve();
        expect(heard).not.toHaveBeenCalled();
        answer({ ok });
        await posted;

        expect(heard).toHaveBeenCalledTimes(1);
        expect(heard.mock.calls[0][0].detail).toEqual({ ok, url: '/test-url/' });
    });

    test('a post that got no answer is not announced', async () => {
        fetch.mockRejectedValue(new TypeError('Failed to fetch'));

        await expect(postWithCsrf('/test-url/', 'test-token')).rejects.toThrow('Failed to fetch');

        expect(heard).not.toHaveBeenCalled();
    });
});

describe('postJson', () => {
    beforeEach(() => {
        fetch.mockClear();
    });

    test('posts the body with the page token and returns the parsed answer', async () => {
        fetch.mockResolvedValue({
            ok: true,
            status: 200,
            statusText: 'OK',
            json: () => Promise.resolve({ success: true, level: 3 })
        });

        const result = await postJson('/update/', { field: 'name' });

        expect(fetch).toHaveBeenCalledWith('/update/', {
            method: 'POST',
            headers: {
                'X-CSRFToken': 'test-token',
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ field: 'name' })
        });
        expect(result).toEqual({
            ok: true,
            status: 200,
            statusText: 'OK',
            data: { success: true, level: 3 },
            parseError: null
        });
    });

    test('reports a refusal along with whatever the server explained', async () => {
        fetch.mockResolvedValue({
            ok: false,
            status: 400,
            statusText: 'Bad Request',
            json: () => Promise.resolve({ error: 'Cause of death is required' })
        });

        const { ok, status, data } = await postJson('/mark-dead/', {});

        expect(ok).toBe(false);
        expect(status).toBe(400);
        expect(data.error).toBe('Cause of death is required');
    });

    test('gives an empty object when the body will not parse as JSON', async () => {
        // A 500 that returns an HTML error page, or a bodyless 204. Callers
        // read data.error without guarding, so this must not throw.
        fetch.mockResolvedValue({
            ok: false,
            status: 500,
            statusText: 'Server Error',
            json: () => Promise.reject(new Error('Unexpected token <'))
        });

        const { ok, data, parseError } = await postJson('/act/', {});

        expect(ok).toBe(false);
        expect(data).toEqual({});
        expect(parseError.message).toBe('Unexpected token <');
    });

    test('says the body was unreadable even when the status was a success', async () => {
        fetch.mockResolvedValue({
            ok: true,
            status: 200,
            statusText: 'OK',
            json: () => Promise.reject(new Error('Unexpected end of JSON input'))
        });

        const { ok, data, parseError } = await postJson('/act/', {});

        expect(ok).toBe(true);
        expect(data).toEqual({});
        expect(parseError.message).toBe('Unexpected end of JSON input');
    });

    test('propagates a network failure, as fetch does', async () => {
        fetch.mockRejectedValue(new Error('Network error'));

        await expect(postJson('/act/', {})).rejects.toThrow('Network error');
    });
});

describe('postForSuccess', () => {
    beforeEach(() => {
        fetch.mockClear();
    });

    test('posts with the page token and trusts the server\'s success flag', async () => {
        fetch.mockResolvedValue({
            ok: true,
            json: () => Promise.resolve({ success: true, name: 'Kestra' })
        });

        const result = await postForSuccess('/rename/', { name: 'Kestra' });

        expect(fetch).toHaveBeenCalledWith('/rename/', {
            method: 'POST',
            headers: {
                'X-CSRFToken': 'test-token',
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ name: 'Kestra' })
        });
        expect(result).toEqual({ succeeded: true, data: { success: true, name: 'Kestra' } });
    });

    test('a false flag is a refusal even on a 200', async () => {
        fetch.mockResolvedValue({
            ok: true,
            json: () => Promise.resolve({ success: false, error: 'Taken' })
        });

        const { succeeded, data } = await postForSuccess('/rename/', {});

        expect(succeeded).toBe(false);
        expect(data.error).toBe('Taken');
    });

    test('without a flag the status decides', async () => {
        fetch.mockResolvedValueOnce({ ok: true, json: () => Promise.resolve({}) });
        fetch.mockResolvedValueOnce({ ok: false, json: () => Promise.resolve({}) });

        expect((await postForSuccess('/save/', {})).succeeded).toBe(true);
        expect((await postForSuccess('/save/', {})).succeeded).toBe(false);
    });

    test('an unreadable reply rejects, as a network failure does', async () => {
        fetch.mockResolvedValueOnce({
            ok: false,
            json: () => Promise.reject(new Error('Unexpected token <'))
        });
        await expect(postForSuccess('/save/', {})).rejects.toThrow('Unexpected token <');

        fetch.mockRejectedValueOnce(new Error('offline'));
        await expect(postForSuccess('/save/', {})).rejects.toThrow('offline');
    });
});

describe('formatSigned', () => {
    test('signs a modifier the way the sheet renders it', () => {
        expect(formatSigned(3)).toBe('+3');
        expect(formatSigned(0)).toBe('+0');
        expect(formatSigned(-2)).toBe('-2');
    });

    test('a missing value reads as zero', () => {
        expect(formatSigned(undefined)).toBe('+0');
        expect(formatSigned(null)).toBe('+0');
    });
});

describe('bindCommitKeys', () => {
    function press(element, key) {
        const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
        element.dispatchEvent(event);
        return event;
    }

    test('Enter leaves an input, so its blur handler saves', () => {
        document.body.innerHTML = '<input type="text">';
        const input = document.querySelector('input');
        const blur = jest.spyOn(input, 'blur');
        bindCommitKeys(input);

        const event = press(input, 'Enter');

        expect(blur).toHaveBeenCalledTimes(1);
        expect(event.defaultPrevented).toBe(true);
    });

    test('Enter in a textarea is a new line, not a commit', () => {
        document.body.innerHTML = '<textarea></textarea>';
        const textarea = document.querySelector('textarea');
        const blur = jest.spyOn(textarea, 'blur');
        bindCommitKeys(textarea);

        const event = press(textarea, 'Enter');

        expect(blur).not.toHaveBeenCalled();
        expect(event.defaultPrevented).toBe(false);
    });

    test('Escape cancels first and then leaves the field', () => {
        document.body.innerHTML = '<input type="text">';
        const input = document.querySelector('input');
        const order = [];
        jest.spyOn(input, 'blur').mockImplementation(() => order.push('blur'));
        bindCommitKeys(input, { onCancel: () => order.push('cancel') });

        press(input, 'Escape');

        expect(order).toEqual(['cancel', 'blur']);
    });

    test('Escape does nothing where the caller cannot cancel', () => {
        document.body.innerHTML = '<input type="text">';
        const input = document.querySelector('input');
        const blur = jest.spyOn(input, 'blur');
        bindCommitKeys(input);

        press(input, 'Escape');

        expect(blur).not.toHaveBeenCalled();
    });
});

describe('postWithCsrf', () => {
    beforeEach(() => {
        fetch.mockClear();
        fetch.mockResolvedValue({ ok: true });
    });

    test('sends only the CSRF header when there is no body', async () => {
        await postWithCsrf('/test-url/', 'test-token');

        expect(fetch).toHaveBeenCalledWith('/test-url/', {
            method: 'POST',
            headers: {
                'X-CSRFToken': 'test-token'
            }
        });
    });

    test('adds the JSON content type and a serialized body when given an object', async () => {
        await postWithCsrf('/test-url/', 'test-token', { id: 123 });

        expect(fetch).toHaveBeenCalledWith('/test-url/', {
            method: 'POST',
            headers: {
                'X-CSRFToken': 'test-token',
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ id: 123 })
        });
    });

    test('serializes an empty object rather than treating it as "no body"', async () => {
        // Only an explicit null means "no body" — {} is a legitimate payload.
        await postWithCsrf('/test-url/', 'test-token', {});

        const [, options] = fetch.mock.calls[0];
        expect(options.body).toBe('{}');
        expect(options.headers['Content-Type']).toBe('application/json');
    });

    test('passes a FormData body through without a Content-Type', async () => {
        // The browser writes multipart/form-data plus the boundary itself;
        // setting a Content-Type here would corrupt the character import
        // upload (character_list.html).
        const formData = new FormData();
        formData.append('file', 'contents');

        await postWithCsrf('/import/', 'test-token', formData);

        expect(fetch).toHaveBeenCalledWith('/import/', {
            method: 'POST',
            headers: {
                'X-CSRFToken': 'test-token'
            },
            body: formData
        });
        const [, options] = fetch.mock.calls[0];
        expect(options.headers['Content-Type']).toBeUndefined();
        expect(options.body).toBe(formData);
    });

    test('marks a scripted post with the header the server reads (#139)', async () => {
        // common.helpers.wants_json answers a script in JSON when it sees
        // this header, a server failure included.
        expect(SCRIPT_CALLER_HEADERS).toEqual({ 'X-Requested-With': 'XMLHttpRequest' });

        await postWithCsrf('/test-url/', 'test-token', null, { scripted: true });

        expect(fetch).toHaveBeenCalledWith('/test-url/', {
            method: 'POST',
            headers: { 'X-CSRFToken': 'test-token', ...SCRIPT_CALLER_HEADERS }
        });
    });

    test('resolves to the raw Response, not parsed JSON', async () => {
        // Callers need the Response itself: deleteCharacter reads
        // response.redirected and chat.js's streamMessage reads response.body.
        const response = { ok: true, redirected: false, body: 'stream' };
        fetch.mockResolvedValue(response);

        await expect(postWithCsrf('/test-url/', 'test-token')).resolves.toBe(response);
    });

    test('propagates a network failure to the caller', async () => {
        fetch.mockRejectedValue(new Error('Network error'));

        await expect(postWithCsrf('/test-url/', 'test-token'))
            .rejects.toThrow('Network error');
    });
});

describe('uiNotify', () => {
    beforeEach(() => {
        alert.mockClear();
        delete window.showNotice;
    });

    afterEach(() => {
        delete window.showNotice;
    });

    test('routes through notify.js when showNotice is loaded', () => {
        window.showNotice = jest.fn();

        uiNotify('Saved', 'info');

        expect(window.showNotice).toHaveBeenCalledWith('Saved', 'info');
        expect(alert).not.toHaveBeenCalled();
    });

    test('defaults the notice type to error', () => {
        window.showNotice = jest.fn();

        uiNotify('Boom');

        expect(window.showNotice).toHaveBeenCalledWith('Boom', 'error');
    });

    test('falls back to alert when notify.js is absent', () => {
        uiNotify('Boom');

        expect(alert).toHaveBeenCalledWith('Boom');
    });
});

describe('uiConfirm', () => {
    beforeEach(() => {
        confirm.mockClear();
        confirm.mockReturnValue(true);
        delete window.confirmDialog;
    });

    afterEach(() => {
        delete window.confirmDialog;
    });

    test('routes through notify.js when confirmDialog is loaded', async () => {
        window.confirmDialog = jest.fn(() => Promise.resolve(false));

        const result = await uiConfirm('Delete?', { danger: true });

        expect(window.confirmDialog).toHaveBeenCalledWith('Delete?', { danger: true });
        expect(result).toBe(false);
        expect(confirm).not.toHaveBeenCalled();
    });

    test('falls back to a promise-wrapped confirm() when notify.js is absent', async () => {
        await expect(uiConfirm('Delete?')).resolves.toBe(true);
        expect(confirm).toHaveBeenCalledWith('Delete?');
    });

    test('reports a cancelled native confirm as false', async () => {
        confirm.mockReturnValue(false);

        await expect(uiConfirm('Delete?')).resolves.toBe(false);
    });
});

describe('uiPrompt', () => {
    // The in-page single-line prompt (issue #339, item 9). Same two answers
    // the browser's prompt() gives — the text, or null — so a call site
    // reads the same after the swap.
    afterEach(() => {
        delete window.promptDialog;
    });

    test('asks through notify.js when the page has it', async () => {
        window.promptDialog = jest.fn(() => Promise.resolve('Deep Wells'));

        await expect(uiPrompt('Name:', { defaultValue: 'x' }))
            .resolves.toBe('Deep Wells');
        expect(window.promptDialog).toHaveBeenCalledWith('Name:', { defaultValue: 'x' });
    });

    test('falls back to the native prompt where notify.js is absent', async () => {
        global.prompt = jest.fn(() => 'typed');

        await expect(uiPrompt('Name:', { defaultValue: '3d6' })).resolves.toBe('typed');
        expect(prompt).toHaveBeenCalledWith('Name:', '3d6');
    });

    test('reports a cancelled native prompt as null', async () => {
        global.prompt = jest.fn(() => null);

        await expect(uiPrompt('Name:')).resolves.toBeNull();
    });
});

describe('showFieldError / clearFieldError', () => {
    let container;

    beforeEach(() => {
        document.body.innerHTML = '<div class="field"><input></div>';
        container = document.querySelector('.field');
    });

    test('hangs one persistent, announced error inside the field', () => {
        showFieldError(container, 'Name is required');

        const error = container.querySelector('.autosave-error');
        expect(error.textContent).toBe('Name is required');
        expect(error.getAttribute('role')).toBe('alert');
    });

    test('replaces the message rather than stacking a second span', () => {
        showFieldError(container, 'First');
        showFieldError(container, 'Second');

        expect(container.querySelectorAll('.autosave-error')).toHaveLength(1);
        expect(container.querySelector('.autosave-error').textContent).toBe('Second');
    });

    test('renders a hostile server message as text, never as markup', () => {
        showFieldError(container, '<img src=x onerror=alert(1)>');

        expect(container.querySelector('img')).toBeNull();
        expect(container.querySelector('.autosave-error').textContent)
            .toBe('<img src=x onerror=alert(1)>');
    });

    test('does not auto-dismiss — it stands until it is cleared', async () => {
        jest.useFakeTimers();
        showFieldError(container, 'Still here');
        jest.advanceTimersByTime(60000);
        expect(container.querySelector('.autosave-error')).not.toBeNull();
        jest.useRealTimers();
    });

    test('clearing takes it away, and clearing nothing is harmless', () => {
        showFieldError(container, 'Gone in a moment');
        clearFieldError(container);
        expect(container.querySelector('.autosave-error')).toBeNull();

        expect(() => clearFieldError(container)).not.toThrow();
    });

    test('one sentence for a request that never reached the server', () => {
        expect(FIELD_NETWORK_ERROR).toBe('Network error — try again');
    });
});

describe('global publication', () => {
    test('publishes the helpers on the global object for classic script tags', () => {
        // Consumer files (character-management.js, chat.js, autosave.js) and
        // inline template scripts call these as bare globals — base.html loads
        // api.js in <head> so the names exist before any of them parse.
        //
        // Every load of api.js republishes the globals, and the pageNavigation
        // test below loads it again in isolation, so the functions imported at
        // the top of this file are the globals only when this test happens to
        // run first. Load it here and compare with that load's own exports, so
        // the answer does not depend on the order the tests run in.
        let loaded;
        jest.isolateModules(() => {
            loaded = require('../api.js');
        });
        // Every export, so one added later is pinned too.
        const exported = Object.keys(loaded);
        expect(exported).toEqual(expect.arrayContaining([
            'sendChangeAfterPageSaves', 'sendPickAfterKeptSaves', 'answerSaysKept', 'filledWithRoleNames',
            'FIELD_NETWORK_ERROR', 'SCRIPT_CALLER_HEADERS', 'pageNavigation',
        ]));
        for (const name of exported) {
            expect([name, globalThis[name]]).toEqual([name, loaded[name]]);
        }
    });
});

describe('paintNameChrome (issue #792)', () => {
    test('writes the name into every marked place, the breadcrumb step and the title', () => {
        const { paintNameChrome } = require('../api.js');
        document.body.innerHTML = `
            <nav class="breadcrumb"><a href="/parties/4/">Old</a></nav>
            <h1>Edit <span data-name-chrome>Old</span></h1>
            <a>Back to <span data-name-chrome>Old</span></a>`;
        paintNameChrome('New Band', { title: 'Edit New Band', breadcrumb: '.breadcrumb a[href="/parties/4/"]' });
        expect([...document.querySelectorAll('[data-name-chrome]')].map((el) => el.textContent))
            .toEqual(['New Band', 'New Band']);
        expect(document.querySelector('.breadcrumb a').textContent).toBe('New Band');
        expect(document.title).toBe('Edit New Band');
    });

    test('leaves the title alone when none is given, and tolerates a missing breadcrumb', () => {
        const { paintNameChrome } = require('../api.js');
        document.title = 'Kept';
        document.body.innerHTML = '<span data-name-chrome>Old</span>';
        paintNameChrome('New', { breadcrumb: '.breadcrumb a' });
        expect(document.title).toBe('Kept');
        expect(document.querySelector('[data-name-chrome]').textContent).toBe('New');
    });
});

describe('pageNavigation', () => {
    // Every other test runs against jest.setup.js's mocks; this one loads
    // api.js with none in place, so the real go() runs. jsdom implements only
    // a fragment change, which is enough to see it move the page.
    test('go moves the real page when no test has replaced it', () => {
        const mocks = global.pageNavigation;
        delete global.pageNavigation;
        try {
            jest.isolateModules(() => {
                require('../api.js').pageNavigation.go('#moved');
            });
            expect(window.location.hash).toBe('#moved');
        } finally {
            global.pageNavigation = mocks;
            window.history.replaceState(null, '', window.location.pathname);
        }
    });
});

describe('readCaret / putCaret (issue #16)', () => {
    afterEach(() => {
        document.body.innerHTML = '';
    });

    test('a caret taken from one field is put on the field drawn in its place', () => {
        document.body.innerHTML = '<input id="old" value="Kestra the Grey"><input id="new" value="Kestra the Grey">';
        const old = document.getElementById('old');
        old.setSelectionRange(2, 6, 'backward');
        const caret = readCaret(old);
        expect(caret).toEqual({ start: 2, end: 6, direction: 'backward' });

        const fresh = document.getElementById('new');
        putCaret(fresh, caret);
        expect([fresh.selectionStart, fresh.selectionEnd, fresh.selectionDirection]).toEqual([2, 6, 'backward']);
    });

    test('a control with no caret gives none, and none puts nothing back', () => {
        document.body.innerHTML = '<button id="b">x</button><input id="i" value="abc">';
        expect(readCaret(document.getElementById('b'))).toBeNull();
        const input = document.getElementById('i');
        input.setSelectionRange(1, 1);
        putCaret(input, null);
        expect(input.selectionStart).toBe(1);
    });
});

describe('elementByFocusKey (issue #16)', () => {
    test('finds the control named by data-focus-key within the scope only', () => {
        document.body.innerHTML = `
            <div id="inside"><button data-focus-key="retire-ruling-3">Retire</button></div>
            <button data-focus-key="elsewhere">x</button>`;
        const scope = document.getElementById('inside');
        expect(elementByFocusKey(scope, 'retire-ruling-3').textContent).toBe('Retire');
        expect(elementByFocusKey(scope, 'elsewhere')).toBeNull();
        document.body.innerHTML = '';
    });
});

describe('filledWords', () => {
    test('fills each {name} and reads {{ and }} as braces, as the server does', () => {
        expect(filledWords('Counter {caster}: {mana} mana {{x}}', { caster: 'Bram', mana: 2 }))
            .toBe('Counter Bram: 2 mana {x}');
        expect(filledWords('Costs nothing.')).toBe('Costs nothing.');
    });

    test('a name with no value is a page bug, not a brace for a player', () => {
        expect(() => filledWords('Costs {cost}.', {})).toThrow('no value for {cost}');
    });
});

describe('appendFilledWords', () => {
    test('places an element value as itself and the rest as text', () => {
        const line = document.createElement('p');
        const who = document.createElement('strong');
        who.textContent = 'Bram';
        appendFilledWords(line, 'Waiting for {name}, {player}.', { name: who, player: 'sam' });
        expect(line.innerHTML).toBe('Waiting for <strong>Bram</strong>, sam.');
    });
});

// Issue #198: a script names a role only through roleName, which reads the
// role-names block base.html writes from config/role-names.toml. jest.setup.js
// installs that block with TEST_ROLE_NAMES, made-up names no script spells.
describe('roleName', () => {
    test('reads each form of both roles from the page block', () => {
        expect(roleName('human', 'formal')).toBe(TEST_ROLE_NAMES.human.formal);
        expect(roleName('human', 'informal_plural')).toBe(TEST_ROLE_NAMES.human.informal_plural);
        expect(roleName('ai', 'formal')).toBe(TEST_ROLE_NAMES.ai.formal);
        expect(roleName('ai', 'informal')).toBe(TEST_ROLE_NAMES.ai.informal);
    });

    test('a name changed in the block is the name the next call reads', () => {
        const block = document.getElementById('role-names');
        block.textContent = JSON.stringify({ ...TEST_ROLE_NAMES, ai: { ...TEST_ROLE_NAMES.ai, formal: 'Other' } });
        expect(roleName('ai', 'formal')).toBe('Other');
    });

    test('an unknown role or form throws rather than printing nothing', () => {
        expect(() => roleName('robot', 'formal')).toThrow('No role name robot.formal');
        expect(() => roleName('ai', 'nickname')).toThrow('No role name ai.nickname');
    });

    test('a page without the block throws', () => {
        document.getElementById('role-names').remove();
        expect(() => roleName('ai', 'formal')).toThrow('The page has no role-names block');
    });
});

// A configured sentence's role placeholders are filled from the
// role-placeholders block, as the server's with_role_names fills them (#247
// review); jest.setup.js installs it with TEST_ROLE_PLACEHOLDERS.
describe('filledWithRoleNames', () => {
    test('fills each role placeholder with the name the block gives it', () => {
        expect(filledWithRoleNames('{game_master}|{dm}|{ai_game_master}')).toBe(
            `${TEST_ROLE_NAMES.human.formal}|${TEST_ROLE_NAMES.human.informal}|${TEST_ROLE_NAMES.ai.formal}`,
        );
    });

    test("fills the sentence's other names from the values given", () => {
        expect(filledWithRoleNames('{name} waits for the {dm}.', { name: 'Wren' }))
            .toBe(`Wren waits for the ${TEST_ROLE_NAMES.human.informal}.`);
    });

    test.each(['game_master', 'dm', 'ai_game_master'])('refuses a value given as {%s}, as the server does', (role) => {
        expect(() => filledWithRoleNames(`{${role}}`, { [role]: 'someone' })).toThrow(TypeError);
    });

    test('a page without the block throws', () => {
        document.getElementById('role-placeholders').remove();
        expect(() => filledWithRoleNames('{dm}')).toThrow('The page has no role-placeholders block');
    });
});

describe("posts that wait on the page's saves (issue #255)", () => {
    afterEach(() => registerPageSaveQueue(null));

    test('with no autosave queue on the page, either kind is sent at once', async () => {
        const send = jest.fn(() => Promise.resolve('answered'));

        await expect(sendAfterPageSaves(send)).resolves.toBe('answered');
        await expect(sendChangeAfterPageSaves(send)).resolves.toBe('answered');
        await expect(sendAfterKeptSaves(send)).resolves.toBe('answered');
        await expect(sendPickAfterKeptSaves(send)).resolves.toBe('answered');
        expect(send).toHaveBeenCalledTimes(4);
    });

    test('with one, a plain post only waits, a change is recorded, a roll asks for kept changes, and a pick does both', () => {
        const queue = jest.fn(() => Promise.resolve());
        registerPageSaveQueue(queue);
        const send = () => Promise.resolve();

        sendAfterPageSaves(send);
        sendChangeAfterPageSaves(send);
        sendAfterKeptSaves(send);
        sendPickAfterKeptSaves(send);

        expect(queue.mock.calls).toEqual([
            [send],
            [send, { keptWhen: answerSaysKept }],
            [send, { needsEarlierSaves: true }],
            [send, { needsEarlierSaves: true, keptWhen: answerSaysKept }],
        ]);
    });

    test.each([
        ['kept', { ok: true, data: { success: true } }, true],
        ['refused with a 400', { ok: false, data: { success: false, error: 'No' } }, false],
        ['refused with a 200', { ok: true, data: { success: false, error: 'No' } }, false],
        ['answered with no flag', { ok: true, data: {} }, false],
        ['answered with a body that would not parse', { ok: false, data: {} }, false],
    ])("answerSaysKept reads postJson's answer: %s", async (_how, answer, kept) => {
        await expect(answerSaysKept(answer)).resolves.toBe(kept);
    });

    test.each([
        ['kept', jsonResponse({ success: true }), true],
        ['refused with a 400', jsonResponse({ success: false, error: 'No' }, { ok: false }), false],
        ['refused with a 200', jsonResponse({ success: false, error: 'No' }), false],
    ])("answerSaysKept reads a Response's clone, leaving its body to the caller: %s", async (_how, response, kept) => {
        const read = jest.spyOn(response, 'json');

        await expect(answerSaysKept(response)).resolves.toBe(kept);
        expect(read).not.toHaveBeenCalled();
    });

    test("answerSaysKept rejects when a Response's body is not JSON", async () => {
        const unreadable = new SyntaxError('Unexpected token < in JSON');
        const response = { ok: false, clone: () => ({ json: () => Promise.reject(unreadable) }) };

        await expect(answerSaysKept(response)).rejects.toBe(unreadable);
    });

    test('whyNotSent gives the words of a post held back, and nothing for any other failure', () => {
        expect(whyNotSent(new EarlierSaveNotKept('Not sent (test words).'))).toBe('Not sent (test words).');
        expect(whyNotSent(new TypeError('Failed to fetch'))).toBe('');
        expect(whyNotSent(undefined)).toBe('');
    });
});
