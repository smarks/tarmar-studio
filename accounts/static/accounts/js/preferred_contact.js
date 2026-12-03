/**
 * Updates the preferred contact dropdown based on filled contact fields.
 * - Shows only options for filled contact methods
 * - Auto-selects if only one contact method is filled
 * - Disables dropdown if 0 or 1 contact methods filled
 *
 * The first run, as the page loads, only paints. The server stores the
 * preference settled by the same rule whenever a contact field is saved
 * (accounts.models.User.save), so there is nothing to save, and opening a
 * profile must write nothing to it (issue #238): it used to save here, so an
 * Admin who only looked at an account changed it and left an audit line.
 * Typing in a contact field saves a choice the typing changed.
 *
 * @param {Function} onChangeCallback - Optional callback when value changes (for auto-save)
 */
function initPreferredContact(onChangeCallback) {
    const emailInput = document.getElementById('id_email');
    const phoneInput = document.getElementById('id_phone');
    const discordInput = document.getElementById('id_discord');
    const preferredSelect = document.getElementById('id_preferred_contact');

    if (!emailInput || !phoneInput || !discordInput || !preferredSelect) {
        return;
    }

    /**
     * @param {boolean} saveChange - whether a choice this changes is saved
     */
    function updatePreferredContact(saveChange) {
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

        if (saveChange && oldValue !== preferredSelect.value && onChangeCallback) {
            onChangeCallback('preferred_contact', preferredSelect.value);
        }
    }

    const updateAndSave = () => updatePreferredContact(true);
    emailInput.addEventListener('input', updateAndSave);
    phoneInput.addEventListener('input', updateAndSave);
    discordInput.addEventListener('input', updateAndSave);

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
