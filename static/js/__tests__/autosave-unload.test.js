/**
 * Leaving a page with a save still waiting its turn (issue #241).
 *
 * One queue for the page means a save can wait, unsent, behind another
 * field's. Leaving then would drop it, so the browser is asked to confirm.
 * The beforeunload listener is there only while a save waits: a page that
 * has one is not put in the back-forward cache. This lives in its own file so
 * no other test's listeners or spies are on window.
 */

const { initAutosave } = require('../autosave.js');

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

/** Dispatch beforeunload and say whether anything asked to stay. */
function leavingIsQuestioned() {
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
}

/** How many times a beforeunload listener was added and removed so far. */
function unloadListenerCalls(added, removed) {
    const named = (spy) => spy.mock.calls.filter(([type]) => type === 'beforeunload').length;
    return { added: named(added), removed: named(removed) };
}

test('only a save still waiting its turn makes the browser ask, and only then is it listened for', async () => {
    document.body.innerHTML = `
        <div data-field="discord"><input class="autosave" type="text" value=""></div>
        <div data-field="phone"><input class="autosave" type="text" value=""></div>
    `;
    const answers = [];
    fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
    const added = jest.spyOn(window, 'addEventListener');
    const removed = jest.spyOn(window, 'removeEventListener');
    initAutosave({ updateUrl: '/update/' });
    const discord = document.querySelector('[data-field="discord"] input');
    const phone = document.querySelector('[data-field="phone"] input');

    expect(unloadListenerCalls(added, removed)).toEqual({ added: 0, removed: 0 });
    expect(leavingIsQuestioned()).toBe(false);

    // One save sent: its request has gone, so nothing is held.
    discord.value = 'quickpicker';
    discord.dispatchEvent(new Event('blur'));
    expect(unloadListenerCalls(added, removed)).toEqual({ added: 0, removed: 0 });
    expect(leavingIsQuestioned()).toBe(false);

    // A second waits behind it, unsent.
    phone.value = '555-0100';
    phone.dispatchEvent(new Event('blur'));
    expect(unloadListenerCalls(added, removed)).toEqual({ added: 1, removed: 0 });
    expect(leavingIsQuestioned()).toBe(true);

    // Sent once the first is answered; the listener goes with it.
    answers[0]({ ok: true, json: () => Promise.resolve({ success: true }) });
    await settle();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(unloadListenerCalls(added, removed)).toEqual({ added: 1, removed: 1 });
    expect(leavingIsQuestioned()).toBe(false);

    added.mockRestore();
    removed.mockRestore();
});

test('a post waiting its turn behind a save makes the browser ask too (issue #255)', async () => {
    document.body.innerHTML = `
        <div data-field="intelligence"><input class="autosave" type="number" value="10"></div>
    `;
    const answers = [];
    fetch.mockReset();
    fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
    const { enqueue } = initAutosave({ updateUrl: '/update/' });
    const intelligence = document.querySelector('[data-field="intelligence"] input');

    intelligence.value = '14';
    intelligence.dispatchEvent(new Event('blur'));
    enqueue(() => postJson('/roll-literacy/', {}));
    expect(leavingIsQuestioned()).toBe(true);

    answers[0]({ ok: true, json: () => Promise.resolve({ success: true }) });
    await settle();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(leavingIsQuestioned()).toBe(false);
});
