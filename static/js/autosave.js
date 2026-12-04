/**
 * Auto-save functionality for form fields.
 *
 * Usage:
 *   initAutosave({
 *     updateUrl: '/api/update/',
 *     onSuccess: (field, value, data) => { ... },  // optional callback
 *     validate: (field, value) => true | false | 'why', // optional validation;
 *                                                    // a string is shown as the error
 *     buildBody: (field, value) => ({ ... }),      // optional request body
 *   });
 *
 * buildBody exists because not every autosaving field posts to a generic
 * update-field endpoint (issue #339, item 10): the GM chat's session name
 * saves through gm_save, which is addressed by session id rather than by
 * field name. Rather than give the chat page a second, near-identical
 * autosave loop, the one loop lets a caller say what the body looks like.
 * The default is the {field, value} shape every existing caller sends.
 *
 * HTML structure:
 *   <div data-field="fieldname">
 *     <input class="autosave" ...>
 *   </div>
 *
 * postWithCsrf and csrfToken come from api.js, which base.html loads in
 * <head> — ahead of this file's <script> tag wherever a template places it.
 * Node/Jest has no shared script scope, so require api.js there; either way
 * the names end up on the global object.
 *
 * The token used to be an option every caller passed in, which made this the
 * fourth of five routes the CSRF token took to reach JavaScript (issue #338).
 * It comes from the page now, like everywhere else.
 *
 * The save goes through api.js's postForSuccess rather than postJson because
 * this saver draws a line postJson deliberately does not: a body that will
 * not parse as JSON is reported as a network error, not as the server
 * refusing the value. battle.js's roster rename draws the same line, and the
 * two share the helper (#338 item 1); Enter-to-commit is api.js's
 * bindCommitKeys, shared the same way (#338 item 2).
 */
if (typeof module !== 'undefined' && module.exports) {
    require('./api.js');
}

function initAutosave(options) {
    const { updateUrl, onSuccess, validate } = options;
    const buildBody = options.buildBody || ((field, value) => ({ field, value }));
    const originalValues = {};

    // Store original values
    document.querySelectorAll('.autosave').forEach(input => {
        const container = input.closest('[data-field]');
        if (!container) return;
        const field = container.dataset.field;
        if (input.type === 'checkbox') {
            originalValues[field] = input.checked;
        } else {
            originalValues[field] = input.value;
        }
    });

    // Every save this page makes is sent one at a time, in the order the
    // player made them: the next waits for the one before it to settle.
    //
    // It began per field (issue #660). Nothing serialised two saves of one
    // field, and the success callback was the only writer of originalValues,
    // so a player who blurred, refocused and blurred again quickly had two
    // POSTs outstanding; if the first answered last, originalValues ended up
    // holding the older value. The next blur then re-posted an unchanged
    // value, and a refusal reverted the input to a value the server did not
    // have -- exactly the state the "saved"/"error" marking exists to rule out.
    //
    // It is one queue for the page now (issue #241), because some fields are
    // judged against what other fields have saved. The profile refuses a
    // preferred contact that names a method the account has not filled in
    // (#238), so a player who typed a Discord name and picked Discord at once
    // sent the pick while the Discord save was still out; read first, the
    // pick was refused. On the character sheet each answer repaints the
    // derived rows (onSuccess), so two fields' answers crossing could leave
    // the older one painted. Serialising settles both: the writes land in the
    // order the player made them, and the answers come back in that order.
    let queueTail = null;
    // Saves asked of each field and not yet settled, so a field waiting its
    // turn can be marked without touching the mark of its own save in flight.
    const unsettledSaves = {};
    // Saves queued behind another and not yet sent. Leaving the page would
    // drop them unsent, so while any wait the browser asks first.
    let waitingToSend = 0;

    // How long a save may go unanswered before the queue gives up on it. With
    // one queue a hung request would hold back every later save on the page.
    const SAVE_TIMEOUT_MS = 30000;
    // What a field says when its save got no answer in time. The server may
    // still have kept it, so the field keeps what the player typed.
    const SAVE_UNANSWERED_MESSAGE =
        'The save got no answer in time and may not have been kept. Leave the field again to send it once more.';

    // The browser's own question before leaving, asked only while a save
    // waits unsent: a save already sent is not held, its request has gone, as
    // it had before the queue was one. The listener is there only while
    // something waits, so the page stays eligible for the back-forward cache.
    function askBeforeLeaving(event) {
        event.preventDefault();
        event.returnValue = '';
    }

    function countWaiting(change) {
        const before = waitingToSend;
        waitingToSend += change;
        if (before === 0 && waitingToSend > 0) {
            window.addEventListener('beforeunload', askBeforeLeaving);
        } else if (before > 0 && waitingToSend === 0) {
            window.removeEventListener('beforeunload', askBeforeLeaving);
        }
    }

    function saveField(field, value) {
        const container = document.querySelector(`[data-field="${field}"]`);
        if (!container) return;

        // A save sent at once is marked as it goes. One that waits behind
        // another field's save is marked now, so the field does not look
        // settled while its save waits. Behind a save of its own it is left
        // to that save's mark, which a waiting save must not clear.
        const queued = queueTail !== null;
        if (queued && !unsettledSaves[field]) {
            container.classList.remove('saved');
            container.classList.add('saving');
        }
        unsettledSaves[field] = (unsettledSaves[field] || 0) + 1;
        if (queued) countWaiting(1);

        const send = () => {
            if (queued) countWaiting(-1);
            container.classList.remove('saved', 'error');
            container.classList.add('saving');
            clearError(container);
            // Safari before 16 has no AbortSignal.timeout; there the save
            // goes without a limit rather than not at all.
            const signal = typeof AbortSignal.timeout === 'function'
                ? AbortSignal.timeout(SAVE_TIMEOUT_MS)
                : undefined;
            return postForSuccess(updateUrl, buildBody(field, value), { signal });
        };
        // A refused or failed save puts back what the server holds, but only
        // while the field still shows the value this save sent: the player
        // may have typed since, a correction or a value with a save of its own.
        const refuse = (message) => {
            if (fieldShows(container, value)) revertField(container, field);
            markRefused(container, message);
        };
        const attempt = (queued ? queueTail.then(send) : send())
        .then(({ succeeded, data }) => {
            container.classList.remove('saving');
            // data.success is the primary signal, the status the fallback for
            // endpoints that don't set it (postForSuccess decides). Either
            // failure path renders the inline error message — the user
            // shouldn't have to guess why the value didn't stick.
            if (succeeded) {
                container.classList.add('saved');
                originalValues[field] = value;

                if (onSuccess) {
                    onSuccess(field, value, data);
                }
                // No auto-dismiss: the "saved" state persists (state-driven) until
                // the field is edited again, when saveField() clears it.
            } else {
                refuse(data && data.error ? data.error : 'Save failed');
            }
        })
        .catch((error) => {
            container.classList.remove('saving');
            if (error && error.name === 'TimeoutError') {
                // Given up on, not refused: the server may yet keep it (a
                // worker can outlast the timeout), so putting the old value
                // back could leave the page disagreeing with the row. The
                // field keeps what was typed and originalValues is left
                // alone, so the next blur sends it again.
                markRefused(container, SAVE_UNANSWERED_MESSAGE);
                return;
            }
            refuse(FIELD_NETWORK_ERROR);
        });
        // `attempt` never rejects -- the catch above is the last link -- so a
        // failed save does not strand the next one behind a rejected chain.
        // The tail is dropped once it settles, so a page with nothing in
        // flight posts straight away rather than waiting a turn of the loop.
        queueTail = attempt;
        attempt.then(() => {
            if (queueTail === attempt) queueTail = null;
            unsettledSaves[field] -= 1;
            if (unsettledSaves[field] === 0) delete unsettledSaves[field];
        });
        return attempt;
    }

    // The inline error itself is api.js's showFieldError/clearFieldError --
    // battle.js's click-to-rename had written the same span, the same class
    // and the same role (issue #338 item 2). Clearing it here also drops the
    // container's `error` class, which is this module's own state and not
    // part of the shared idiom.
    const showError = showFieldError;

    // What a refused value says when its validator gives no reason of its own.
    const INVALID_VALUE_MESSAGE = 'That value cannot be saved.';

    function clearError(container) {
        clearFieldError(container);
        container.classList.remove('error');
    }

    function fieldInput(container) {
        return container.querySelector('input, select, textarea');
    }

    // Whether the field still shows ``value``, as saveField was handed it.
    function fieldShows(container, value) {
        const input = fieldInput(container);
        if (!input) return false;
        return input.type === 'checkbox' ? input.checked === value : input.value.trim() === value;
    }

    // Putting a value back tells the field's listeners, as typing would
    // (issue #241). It used to set the value silently, so anything painted
    // from the field kept the refused value: the profile's preferred-contact
    // select (accounts/js/preferred_contact.js) went on offering, or showing,
    // a Discord name the server had refused, until the next keystroke. Only
    // `input` is sent, never `change`, which is what this module saves on.
    function revertField(container, field) {
        const input = fieldInput(container);
        if (!input) return;
        const property = input.type === 'checkbox' ? 'checked' : 'value';
        if (input[property] === originalValues[field]) return;
        input[property] = originalValues[field];
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    // Revert first, then mark: the `input` the revert sends is heard by this
    // module's own listener below, which clears the error, and the message
    // has to outlast it. It stays until the player comes back to the field.
    function markRefused(container, message) {
        container.classList.add('error');
        showError(container, message);
    }

    // Attach event listeners
    document.querySelectorAll('.autosave').forEach(input => {
        const container = input.closest('[data-field]');
        if (!container) return;
        const field = container.dataset.field;
        const isSelect = input.tagName === 'SELECT';

        // Clear stale error when the user re-engages the field to fix it.
        input.addEventListener('focus', () => clearError(container));
        input.addEventListener('input', () => clearError(container));

        if (input.type === 'checkbox') {
            input.addEventListener('change', function() {
                saveField(field, this.checked);
            });
        } else if (isSelect) {
            // Select elements save on change
            input.addEventListener('change', function() {
                const currentValue = this.value;
                if (currentValue !== originalValues[field]) {
                    saveField(field, currentValue);
                }
            });
        } else {
            // Text/number inputs save on blur
            input.addEventListener('blur', function() {
                const currentValue = this.value.trim();
                if (currentValue !== originalValues[field]) {
                    const verdict = validate ? validate(field, currentValue, this) : true;
                    if (verdict !== true) {
                        // Refused before saving: put the value back and say why,
                        // in the field's own error slot (issue #339, item 23). It
                        // used to revert with no word at all.
                        revertField(container, field);
                        markRefused(
                            container,
                            typeof verdict === 'string' && verdict ? verdict : INVALID_VALUE_MESSAGE,
                        );
                    } else {
                        saveField(field, currentValue);
                    }
                }
            });

            // Save on Enter key -- except in a textarea, where Enter is a new
            // line (the party description, issue #339 item 17).
            bindCommitKeys(input);
        }
    });

    // Return helpers for external use
    return {
        saveField,
        updateOriginalValue: (field, value) => { originalValues[field] = String(value); }
    };
}

// Export for testing (Node.js environment)
if (typeof module !== 'undefined' && module.exports) {
    module.exports = { initAutosave };
}
