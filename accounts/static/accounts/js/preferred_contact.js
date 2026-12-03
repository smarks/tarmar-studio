/**
 * Updates the preferred contact dropdown based on filled contact fields.
 * - Shows only options for filled contact methods
 * - Auto-selects if only one contact method is filled
 * - Disables dropdown if 0 or 1 contact methods filled
 *
 * This only paints; it never saves (issue #238). The server stores the
 * preference settled by the same rule whenever a contact field is saved
 * (accounts.models.User.save), so neither opening a profile nor typing in a
 * contact field has a preference to post. It used to post one: on load, so
 * an Admin who only looked at an account changed it, and on each keystroke,
 * a choice the server then stored otherwise, under an audit line naming it.
 * The preference is posted only when the person picks one in the select,
 * by autosave.js's own change listener.
 *
 * @param {function(string, string): void} [onRepaint] - told the choice the
 *   typing moved the select to (the profile passes autosave.js's
 *   updateOriginalValue), so a pick is compared against what the page shows
 *   and what the server will settle, not against the choice it loaded with
 */
function initPreferredContact(onRepaint) {
    const emailInput = document.getElementById('id_email');
    const phoneInput = document.getElementById('id_phone');
    const discordInput = document.getElementById('id_discord');
    const preferredSelect = document.getElementById('id_preferred_contact');

    if (!emailInput || !phoneInput || !discordInput || !preferredSelect) {
        return;
    }

    /**
     * @param {boolean} typed - whether typing in a contact field called it
     */
    function updatePreferredContact(typed) {
        const contacts = [];

        if (emailInput.value.trim()) contacts.push('email');
        if (phoneInput.value.trim()) contacts.push('phone');
        if (discordInput.value.trim()) contacts.push('discord');

        const options = preferredSelect.querySelectorAll('option');
        options.forEach(opt => {
            if (opt.value === '') {
                opt.style.display = '';
            } else {
                opt.style.display = contacts.includes(opt.value) ? '' : 'none';
            }
        });

        const oldValue = preferredSelect.value;
        if (contacts.length === 0) {
            preferredSelect.disabled = true;
            preferredSelect.value = '';
        } else if (contacts.length === 1) {
            preferredSelect.disabled = true;
            preferredSelect.value = contacts[0];
        } else {
            preferredSelect.disabled = false;
            if (!contacts.includes(preferredSelect.value)) {
                preferredSelect.value = '';
            }
        }

        if (typed && oldValue !== preferredSelect.value && onRepaint) {
            onRepaint(preferredSelect.name, preferredSelect.value);
        }
    }

    const updateAfterTyping = () => updatePreferredContact(true);
    emailInput.addEventListener('input', updateAfterTyping);
    phoneInput.addEventListener('input', updateAfterTyping);
    discordInput.addEventListener('input', updateAfterTyping);

    // A disabled field is left out of a form submission, so the contact this
    // chose for a player with only one method never reached the server and
    // registration saved none (issue #339, item 31). Re-enable it as the form
    // posts; the profile page saves on change and has no such submit.
    if (preferredSelect.form) {
        preferredSelect.form.addEventListener('submit', () => {
            preferredSelect.disabled = false;
        });
    }

    updatePreferredContact(false);
}

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { initPreferredContact };
}
