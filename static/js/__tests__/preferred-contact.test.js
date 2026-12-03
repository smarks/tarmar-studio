/**
 * Unit tests for accounts/js/preferred_contact.js, the preferred-contact
 * select on the sign-up page and the profile.
 *
 * Issue #238: the first run, as the page loads, used to save the choice it
 * painted, so opening a profile wrote to the account. It paints only; typing
 * in a contact field still saves a choice the typing changed.
 */

const { initPreferredContact } = require('../../../accounts/static/accounts/js/preferred_contact.js');

const PREFERRED = 'preferred_contact';

/**
 * Draw the four fields as the profile renders them.
 * @param {{email?: string, phone?: string, discord?: string, stored?: string}} account
 */
function mountContactFields({ email = '', phone = '', discord = '', stored = '' } = {}) {
    const option = (value, label) => (
        `<option value="${value}"${value === stored ? ' selected' : ''}>${label}</option>`
    );
    document.body.innerHTML = `
        <input type="email" id="id_email" value="${email}">
        <input type="tel" id="id_phone" value="${phone}">
        <input type="text" id="id_discord" value="${discord}">
        <select id="id_preferred_contact" disabled>
            ${option('', '---')}${option('email', 'Email')}${option('phone', 'Phone')}${option('discord', 'Discord')}
        </select>
    `;
    return {
        phone: document.getElementById('id_phone'),
        select: document.getElementById('id_preferred_contact'),
    };
}

/** Type ``value`` into ``input`` as a person would: the value, then the event. */
function typeInto(input, value) {
    input.value = value;
    input.dispatchEvent(new Event('input'));
}

test('opening a page whose stored choice disagrees paints the one method and saves nothing', () => {
    // A row the server has not settled: one method, no choice stored.
    const { select } = mountContactFields({ email: 'one@example.test', stored: '' });
    const save = jest.fn();

    initPreferredContact(save);

    expect(select.value).toBe('email');
    expect(select.disabled).toBe(true);
    expect(save).not.toHaveBeenCalled();
});

test('opening a page with a stored choice among several methods saves nothing', () => {
    const { select } = mountContactFields({
        email: 'two@example.test', phone: '555-0100', stored: 'phone',
    });
    const save = jest.fn();

    initPreferredContact(save);

    expect(select.value).toBe('phone');
    expect(select.disabled).toBe(false);
    expect(save).not.toHaveBeenCalled();
});

test('clearing the second method saves the one left as the choice', () => {
    const { phone, select } = mountContactFields({
        email: 'two@example.test', phone: '555-0100', stored: 'phone',
    });
    const save = jest.fn();
    initPreferredContact(save);

    typeInto(phone, '');

    expect(select.value).toBe('email');
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledWith(PREFERRED, 'email');
});

test('adding a second method keeps the choice and saves nothing', () => {
    const { phone, select } = mountContactFields({ email: 'one@example.test', stored: 'email' });
    const save = jest.fn();
    initPreferredContact(save);

    typeInto(phone, '555-0100');

    expect(select.value).toBe('email');
    expect(select.disabled).toBe(false);
    expect(save).not.toHaveBeenCalled();
});

test('the sign-up page, which passes no callback, paints without one', () => {
    const { phone, select } = mountContactFields();

    initPreferredContact();
    typeInto(phone, '555-0100');

    expect(select.value).toBe('phone');
});
