/**
 * Unit tests for accounts/js/preferred_contact.js, the preferred-contact
 * select on the sign-up page and the profile.
 *
 * Issue #238: the script posted the preference itself, on load (so opening a
 * profile wrote to the account) and on each keystroke in a contact field (a
 * choice the server then stored otherwise). It only paints now: the server
 * settles the preference when a contact field saves, and the preference is
 * posted only when the person picks one in the select. These run the script
 * beside autosave.js as the profile does, and read what reaches fetch.
 */

const { initAutosave } = require('../autosave.js');
const { initPreferredContact } = require('../../../accounts/static/accounts/js/preferred_contact.js');

const UPDATE_URL = '/update-field/';
const PREFERRED = 'preferred_contact';
const EMAIL_METHOD = 'email';
const PHONE_METHOD = 'phone';
const PHONE = '555-0100';

/**
 * Draw the contact fields as the profile renders them for a manager.
 * @param {{email?: string, phone?: string, discord?: string, stored?: string}} account
 */
function mountProfile({ email = '', phone = '', discord = '', stored = '' } = {}) {
    const option = (value, label) => (
        `<option value="${value}"${value === stored ? ' selected' : ''}>${label}</option>`
    );
    document.body.innerHTML = `
        <div data-field="email"><input type="email" id="id_email" value="${email}"></div>
        <div data-field="phone"><input type="tel" id="id_phone" class="autosave" value="${phone}"></div>
        <div data-field="discord"><input type="text" id="id_discord" class="autosave" value="${discord}"></div>
        <div data-field="${PREFERRED}">
            <select name="${PREFERRED}" id="id_preferred_contact" class="autosave" disabled>
                ${option('', '---')}${option(EMAIL_METHOD, 'Email')}${option(PHONE_METHOD, 'Phone')}${option('discord', 'Discord')}
            </select>
        </div>
    `;
    return {
        phone: document.getElementById('id_phone'),
        select: document.getElementById('id_preferred_contact'),
    };
}

/** Start the scripts the way profile.html does. */
function startProfile() {
    const { updateOriginalValue } = initAutosave({ updateUrl: UPDATE_URL });
    initPreferredContact(updateOriginalValue);
}

/** Type ``value`` into ``input`` as a person would: the value, then the event. */
function typeInto(input, value) {
    input.value = value;
    input.dispatchEvent(new Event('input'));
}

/** Leave ``input``, which saves it, and let the save settle. */
async function leave(input) {
    input.dispatchEvent(new Event('blur'));
    await new Promise((resolve) => setTimeout(resolve, 0));
}

/** Pick ``value`` in the select, as a person would, and let the save settle. */
async function pick(select, value) {
    select.value = value;
    select.dispatchEvent(new Event('change'));
    await new Promise((resolve) => setTimeout(resolve, 0));
}

/** Every body posted so far, parsed. */
function posted() {
    return fetch.mock.calls.map(([, options]) => JSON.parse(options.body));
}

beforeEach(() => {
    fetch.mockClear();
    fetch.mockResolvedValue({ ok: true, json: () => Promise.resolve({ success: true }) });
});

test('opening a page whose stored choice disagrees paints the one method and posts nothing', () => {
    // A row the server has not settled: one method, no choice stored.
    const { select } = mountProfile({ email: 'one@example.test', stored: '' });

    startProfile();

    expect(select.value).toBe(EMAIL_METHOD);
    expect(select.disabled).toBe(true);
    expect(fetch).not.toHaveBeenCalled();
});

test('opening a page with a choice among several methods posts nothing', () => {
    const { select } = mountProfile({ email: 'two@example.test', phone: PHONE, stored: PHONE_METHOD });

    startProfile();

    expect(select.value).toBe(PHONE_METHOD);
    expect(select.disabled).toBe(false);
    expect(fetch).not.toHaveBeenCalled();
});

test('typing the first method posts no preference, only the field when it is left', async () => {
    const { phone, select } = mountProfile();
    startProfile();

    typeInto(phone, '5');
    expect(select.value).toBe(PHONE_METHOD);
    expect(fetch).not.toHaveBeenCalled();

    typeInto(phone, PHONE);
    await leave(phone);
    expect(posted()).toEqual([{ field: PHONE_METHOD, value: PHONE }]);
});

test('clearing the chosen method moves the select and posts only the cleared field', async () => {
    const { phone, select } = mountProfile({ email: 'two@example.test', phone: PHONE, stored: PHONE_METHOD });
    startProfile();

    typeInto(phone, '');
    expect(select.value).toBe(EMAIL_METHOD);
    expect(select.disabled).toBe(true);
    await leave(phone);

    expect(posted()).toEqual([{ field: PHONE_METHOD, value: '' }]);
});

test('a pick is compared against what the page shows, not what it loaded with', async () => {
    // Loaded preferring the phone; clearing it moved the choice to the email,
    // and the phone typed back leaves it there. Picking the phone again is a
    // change the server has to hear about.
    const { phone, select } = mountProfile({ email: 'two@example.test', phone: PHONE, stored: PHONE_METHOD });
    startProfile();
    typeInto(phone, '');
    await leave(phone);
    typeInto(phone, PHONE);
    await leave(phone);
    fetch.mockClear();

    await pick(select, PHONE_METHOD);

    expect(posted()).toEqual([{ field: PREFERRED, value: PHONE_METHOD }]);
});

test('the sign-up page, which passes no callback, paints without one', () => {
    const { phone, select } = mountProfile();

    initPreferredContact();
    typeInto(phone, PHONE);

    expect(select.value).toBe(PHONE_METHOD);
    expect(fetch).not.toHaveBeenCalled();
});

describe('the select and the contact saves it depends on (issue #241)', () => {
    const DISCORD_METHOD = 'discord';

    /** Hold every answer until the test lets it go. */
    function heldFetch() {
        const answers = [];
        fetch.mockImplementation(() => new Promise((resolve) => { answers.push(resolve); }));
        return answers;
    }

    test('a pick made while its method is saving is sent after that save', async () => {
        const answers = heldFetch();
        const { select } = mountProfile({ email: 'two@example.test', stored: EMAIL_METHOD });
        const discord = document.getElementById('id_discord');
        startProfile();

        typeInto(discord, 'quickpicker');
        expect(select.disabled).toBe(false);
        await leave(discord);
        await pick(select, DISCORD_METHOD);

        expect(posted()).toEqual([{ field: DISCORD_METHOD, value: 'quickpicker' }]);

        answers[0]({ ok: true, json: () => Promise.resolve({ success: true }) });
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(posted()).toEqual([
            { field: DISCORD_METHOD, value: 'quickpicker' },
            { field: PREFERRED, value: DISCORD_METHOD },
        ]);
    });

    test('a refused Discord name takes Discord back out of the select', async () => {
        // An account with no method: typing a Discord name sets the disabled
        // select to Discord. The refusal used to put the name back without a
        // word to the select, which went on showing Discord.
        fetch.mockResolvedValue({
            ok: false,
            json: () => Promise.resolve({ success: false, error: 'Not a Discord name' }),
        });
        const { select } = mountProfile();
        const discord = document.getElementById('id_discord');
        const discordOption = select.querySelector(`option[value="${DISCORD_METHOD}"]`);
        startProfile();

        typeInto(discord, 'x');
        expect(select.value).toBe(DISCORD_METHOD);
        await leave(discord);

        expect(discord.value).toBe('');
        expect(select.value).toBe('');
        expect(select.disabled).toBe(true);
        expect(discordOption.style.display).toBe('none');
        expect(document.querySelector('[data-field="discord"]').textContent).toContain('Not a Discord name');
    });

    test('a pick queued behind a refused Discord name is refused and lands on what is filled in', async () => {
        const answers = heldFetch();
        const { phone, select } = mountProfile({ phone: PHONE, stored: PHONE_METHOD });
        const discord = document.getElementById('id_discord');
        startProfile();

        typeInto(discord, 'x');
        await leave(discord);
        await pick(select, DISCORD_METHOD);
        answers[0]({ ok: false, json: () => Promise.resolve({ success: false, error: 'Not a Discord name' }) });
        await new Promise((resolve) => setTimeout(resolve, 0));

        // Discord went back to empty, so the select is back to the phone, the
        // one method left; the pick still goes, and the server refuses it.
        expect(select.value).toBe(PHONE_METHOD);
        expect(select.disabled).toBe(true);
        expect(posted()[1]).toEqual({ field: PREFERRED, value: DISCORD_METHOD });

        answers[1]({ ok: false, json: () => Promise.resolve({ success: false, error: 'Fill it in first' }) });
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(select.value).toBe(PHONE_METHOD);
        expect(document.querySelector(`[data-field="${PREFERRED}"]`).textContent).toContain('Fill it in first');
        expect(phone.value).toBe(PHONE);
    });
});
