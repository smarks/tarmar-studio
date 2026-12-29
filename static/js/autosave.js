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
 * It returns { saveField, updateOriginalValue, enqueue }. enqueue(task) puts
 * any other post the page makes on the same queue as its saves (issue #255),
 * so a roll is sent only once the saves made before it have landed:
 *   autosave.enqueue(() => postJson(url, body))
 * It resolves or rejects as the task does; the queue goes on either way. A
 * post that changes something passes { keptWhen }, which reads its answer,
 * and the queue records whether it was kept, as it does each field's save.
 * A roll or a pick passes { needsEarlierSaves: true } and is not sent at all
 * when a change queued before it was not kept; the page then gives
 * initAutosave an earlierSaveNotKeptMessage, the words its caller shows. A
 * pick passes keptWhen too, being a change; a roll does not. initAutosave
 * also registers enqueue with api.js, whose sendAfterPageSaves,
 * sendChangeAfterPageSaves, sendAfterKeptSaves and sendPickAfterKeptSaves
 * are how the page's scripts reach it.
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
 * A field's control may carry data-keeps-refused-text: a save that is refused
 * or does not get through then leaves what was typed in it, with the reason
 * beside it, where every other field is put back to what the server holds.
 * For text too long to type twice.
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

// A field, and how one whose save was refused is marked (markRefused below).
// Both selectors are put on the global object as api.js's names are: for a
// script that reads a field's name from the page (expedition.js), and for
// one that must know a refusal is showing (expedition-menu.js keeps its menu
// open while one is).
const AUTOSAVE_FIELD = '[data-field]';
const AUTOSAVE_REFUSED_CLASS = 'error';
const AUTOSAVE_REFUSED_FIELD = `${AUTOSAVE_FIELD}.${AUTOSAVE_REFUSED_CLASS}`;
window.AUTOSAVE_FIELD = AUTOSAVE_FIELD;
window.AUTOSAVE_REFUSED_FIELD = AUTOSAVE_REFUSED_FIELD;
// Sent to a text field by a script that cancels what was typed in it
// (expedition-menu.js, on Escape): the field shows the text last sent, or
// last saved where nothing is on its way, and so leaving it sends nothing new.
const AUTOSAVE_PUT_BACK_EVENT = 'autosave:put-back';
window.AUTOSAVE_PUT_BACK_EVENT = AUTOSAVE_PUT_BACK_EVENT;

// How long a post may go unanswered before the queue gives up on it. With one
// queue a hung request would hold back every later post on the page. The
// dashboard's edit panel waits longer than this for the sheet's saves
// (expedition-edit-panel.js's FLUSH_TIMEOUT_MS, held above it by its test).
const SAVE_TIMEOUT_MS = 30000;

/**
 * The controls whose value is what the server holds: every autosave field,
 * and any other control a page marks with data-holds-saved-value, on itself
 * or on a block around it (the character sheet's visibility box, the
 * literacy ruling, the pools, the equipment rows; issue #289).
 */
const SAVED_VALUE_FIELDS = [
    '.autosave',
    '[data-holds-saved-value]',
    '[data-holds-saved-value] input',
    '[data-holds-saved-value] select',
    '[data-holds-saved-value] textarea',
].join(', ');
/** What among those is a control that holds a value of its own. */
const VALUE_CONTROLS = 'input:not([type="hidden"]):not([type="button"]):not([type="submit"]), select, textarea';

/**
 * The page's controls that show a saved value, as SAVED_VALUE_FIELDS names them.
 *
 * @returns {Array<HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement>}
 */
function savedValueFields() {
    return Array.from(document.querySelectorAll(SAVED_VALUE_FIELDS))
        .filter(field => field.matches(VALUE_CONTROLS));
}

/**
 * Whether the control's value is its tick (a checkbox or a radio), not text.
 *
 * @param {HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement} input
 * @returns {boolean}
 */
function holdsTick(input) {
    return input.type === 'checkbox' || input.type === 'radio';
}

/**
 * The value a field showed as the server rendered it, whatever it holds
 * now: a checkbox's `checked` attribute, a textarea's text, an input's
 * `value` attribute as the browser cleans it for its type (a number
 * field shows "" for a value that is no number, a text field drops line
 * breaks), and a select's value as its options marked `selected` leave
 * it, picked the way the browser picks (renderedChoice, below).
 *
 * @param {HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement} input
 * @returns {boolean|string}
 */
function renderedValue(input) {
    if (holdsTick(input)) return input.defaultChecked;
    if (input.tagName === 'TEXTAREA') return input.defaultValue;
    if (input.tagName !== 'SELECT') {
        const probe = document.createElement('input');
        probe.type = input.type;
        probe.value = input.defaultValue;
        return probe.value;
    }
    return renderedChoice(input);
}

/**
 * A select's value as the server rendered it. A select's value is its
 * first selected option's. A list that lets several be picked
 * (`multiple`) keeps every option marked `selected`, so it is the first
 * of them. A one-line select keeps only the last marked, as the parser
 * leaves it, and with none marked shows its first option that is not
 * disabled, itself or by its group. A list box (`size` above 1) with
 * none marked shows none, and its value is "".
 *
 * @param {HTMLSelectElement} select
 * @returns {string}
 */
function renderedChoice(select) {
    const choices = Array.from(select.options);
    const marked = choices.filter(choice => choice.defaultSelected);
    const picked = select.multiple ? marked[0] : marked.pop();
    if (picked) return picked.value;
    if (select.multiple || select.size > 1) return '';
    const shown = choices.find(
        choice => !choice.disabled && !choice.matches('optgroup[disabled] > option'),
    );
    return shown ? shown.value : '';
}

/**
 * Put a value in a control the way a person's edit would reach its
 * listeners: `input` is sent, never `change`, which is what this module
 * saves on (issue #241). A control already showing the value is left alone
 * and sends nothing.
 *
 * @param {HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement} input
 * @param {boolean|string} value - A tick for a checkbox or radio, else text.
 */
function showValue(input, value) {
    const property = holdsTick(input) ? 'checked' : 'value';
    if (input[property] === value) return;
    input[property] = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
}

/**
 * Make what a control shows its rendered value too: its `defaultValue`,
 * `defaultChecked` or the `selected` marks on its options.
 *
 * @param {HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement} field
 */
function renderShownValue(field) {
    if (holdsTick(field)) {
        field.defaultChecked = field.checked;
    } else if (field.tagName === 'SELECT') {
        Array.from(field.options).forEach(choice => { choice.defaultSelected = choice.selected; });
    } else {
        field.defaultValue = field.value;
    }
}

/**
 * Whether the control is saved when the player leaves it, as text is, rather
 * than when it changes, as a tick or a pick is.
 *
 * @param {HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement} field
 * @returns {boolean}
 */
function savesOnBlur(field) {
    return !holdsTick(field) && field.tagName !== 'SELECT';
}

/**
 * Put every saved-value control back to what the server rendered. For a
 * page reached by a reload or through history, where what a control holds
 * as the scripts start may be the browser's, not the server's (issue #289).
 *
 * A text control the player is in is left alone: on a slow reload they can
 * be typing in it before this runs, and that is an edit made on this page,
 * which is sent when they leave the control, as any other.
 */
function showWhatTheServerRendered() {
    savedValueFields()
        .filter(field => !(savesOnBlur(field) && field === document.activeElement))
        .forEach(field => showValue(field, renderedValue(field)));
}

// The controls this page turned autocomplete off on as it was left, with
// what the attribute said before, so a return from the back-forward cache
// can put it back.
const autocompleteOffForLeaving = [];
let leavingIsWatched = false;

/**
 * Keep the browser from putting typed values back into saved-value controls
 * when the page is reloaded or returned to through history (issue #289).
 *
 * A browser remembers what a page's controls held as it is left and puts it
 * back when the page is opened again by a reload or a step through history.
 * Chromium does that after the page's scripts have run, so a control showed
 * a value the server did not hold, marked as nothing, and a checkbox or a
 * select put back that way was never saved. A control whose autocomplete is
 * "off" is not remembered. The attribute is set only as the page is left, so
 * the browser's autofill still serves the fields while the page is open.
 *
 * A browser that keeps the page whole in its back-forward cache shows it
 * again as it was, and the attribute comes off again then. The rules for
 * that return put an autocomplete-off control back to its rendered value,
 * which would be the value the page loaded with, not the last one saved; so
 * as the page is left each control's rendered value is made what it shows.
 *
 * Watched once per page, however many times initAutosave runs on it.
 */
function keepSavedValuesOutOfHistory() {
    if (leavingIsWatched) return;
    leavingIsWatched = true;
    window.addEventListener('pagehide', () => {
        savedValueFields().forEach(field => {
            renderShownValue(field);
            const previous = field.getAttribute('autocomplete');
            if (previous === 'off') return;
            autocompleteOffForLeaving.push({ field, previous });
            field.setAttribute('autocomplete', 'off');
        });
    });
    window.addEventListener('pageshow', (event) => {
        if (!event.persisted) return;
        autocompleteOffForLeaving.splice(0).forEach(({ field, previous }) => {
            if (previous === null) {
                field.removeAttribute('autocomplete');
            } else {
                field.setAttribute('autocomplete', previous);
            }
        });
    });
}

function initAutosave(options) {
    const { updateUrl, onSuccess, validate, earlierSaveNotKeptMessage } = options;
    const buildBody = options.buildBody || ((field, value) => ({ field, value }));
    const originalValues = {};

    /**
     * Whether this page was reached by navigating to it (a link, a typed
     * address, a form's redirect), not by a reload or a step through history,
     * where the browser may put back what the fields held before. False where
     * the browser does not say.
     *
     * @returns {boolean}
     */
    function reachedByNavigating() {
        const entries = typeof performance !== 'undefined' && performance.getEntriesByType
            ? performance.getEntriesByType('navigation')
            : [];
        return entries.length > 0 && entries[0].type === 'navigate';
    }

    // Each field starts from the value the server rendered, not from what it
    // holds when this runs (issue #282). A player can type, tick or pick
    // before the script has loaded; read from the field, that edit became
    // the "original", so leaving the field saw no change and nothing was
    // posted, and nothing said so.
    document.querySelectorAll('.autosave').forEach(input => {
        const container = input.closest(AUTOSAVE_FIELD);
        if (!container) return;
        originalValues[container.dataset.field] = renderedValue(input);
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
    //
    // The page's other posts can join it (enqueue, issue #255). A roll on the
    // character sheet is judged against fields the player may have saved a
    // moment before -- the literacy roll against INT and the Origin -- and a
    // roll is recorded once and cannot be made again, so sent beside the
    // save it could be made against the value the save was replacing.
    let queueTail = null;
    // The changes sent or waiting and not yet settled -- each field's saves
    // and every post that passed keptWhen -- each with whether it was kept
    // once that is known. A roll or a pick queued behind them goes only if
    // every one was (enqueue's needsEarlierSaves). A field stands for its
    // latest save alone: a refused value the player has since corrected is
    // not what the roll is made against. Any other change is its own entry,
    // keyed by its record.
    const unsettledChanges = new Map();
    // Saves asked of each field and not yet settled, so a field waiting its
    // turn can be marked without touching the mark of its own save in flight.
    const unsettledSaves = {};
    // The value each field's latest save was asked with.
    const lastAsked = {};
    // Posts queued behind another and not yet sent. Leaving the page would
    // drop them unsent, so while any wait the browser asks first.
    let waitingToSend = 0;

    // What a field says when its save got no answer in time. The server may
    // still have kept it, so the field keeps what the player typed.
    const SAVE_UNANSWERED_MESSAGE =
        'The save got no answer in time and may not have been kept. Leave the field again to send it once more.';

    // The browser's own question before leaving, asked only while a post
    // waits unsent: a post already sent is not held, its request has gone, as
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

    // Take a change off the unsettled list, unless a later save of its field
    // has already taken its place there.
    function forgetChange(changeKey, record) {
        if (unsettledChanges.get(changeKey) === record) unsettledChanges.delete(changeKey);
    }

    // The queue's turn for one post is over when the post settles, or once it
    // has gone SAVE_TIMEOUT_MS unanswered since it was sent: a save gives up on
    // its own request then (its abort signal, which starts as it is sent), and
    // a post enqueued from elsewhere is no longer waited for, though its
    // caller still is. A change given up on is recorded as not kept and
    // dropped: the rolls queued behind it are not made, and the ones made
    // later are not held back by an answer that may never come, which is
    // what a save does where the browser has no AbortSignal.timeout (Safari
    // before 16). The turn never rejects: a failure is its caller's to
    // handle, through the promise enqueue returned, and must not strand
    // every later post behind a rejected chain.
    function turnEnds(outcome, change) {
        let overdueTimer;
        const overdue = new Promise(resolve => {
            overdueTimer = setTimeout(() => {
                if (change) {
                    if (change.record.kept === null) change.record.kept = false;
                    forgetChange(change.key, change.record);
                }
                resolve();
            }, SAVE_TIMEOUT_MS);
        });
        const settled = outcome.then(() => undefined, () => undefined);
        return Promise.race([settled, overdue]).then(() => clearTimeout(overdueTimer));
    }

    // The task's promise, with whether the change was kept recorded before
    // it settles, so the post queued behind it reads the answer. A change
    // whose answer cannot be judged is recorded as not kept, and the reason
    // goes to its caller. An answer that comes after the change was given up
    // on does not alter the record (turnEnds).
    function recordWhetherKept(sent, record, keptWhen) {
        const writeKept = (kept) => {
            if (record.kept === null) record.kept = kept;
        };
        return sent.then(
            answer => Promise.resolve(answer).then(keptWhen).then(
                kept => { writeKept(kept === true); return answer; },
                error => { writeKept(false); throw error; },
            ),
            failure => { writeKept(false); throw failure; },
        );
    }

    /**
     * Put a post on the page's queue: it is sent once every post queued
     * before it has settled, at once on a page with nothing in flight.
     *
     * A post that changes something passes keptWhen, which reads the task's
     * answer and says whether the server kept the change; the queue records
     * it, as it does each field's save. A roll or a pick asks for
     * needsEarlierSaves: it is sent only if every change queued before it
     * was kept. A pick is a change and passes keptWhen too; a roll is not,
     * so a refused roll does not hold back the next one. The player made it after those changes and meant
     * it for the changed values; made against the old ones it would fix a
     * result they did not intend, which cannot be made again. Otherwise it is
     * not sent, and its promise rejects with an EarlierSaveNotKept carrying
     * the page's earlierSaveNotKeptMessage. A change is not held back this
     * way: one refused save does not stop the next.
     *
     * @param {() => Promise<*>} task - Sends the post; called on its turn.
     * @param {{needsEarlierSaves?: boolean,
     *          keptWhen?: function(*): (boolean|Promise<boolean>),
     *          changeKey?: string}} [postOptions] - changeKey is the field a
     *   save is of, so a later save of it stands in its place.
     * @returns {Promise<*>} Settles as the task's promise does, its result or
     *   its failure for the caller to handle.
     */
    function enqueue(task, { needsEarlierSaves = false, keptWhen = null, changeKey = null } = {}) {
        if (needsEarlierSaves && !earlierSaveNotKeptMessage) {
            throw new Error('A post that needs earlier saves needs initAutosave\'s earlierSaveNotKeptMessage.');
        }
        const earlierChanges = needsEarlierSaves ? Array.from(unsettledChanges.values()) : [];
        let change = null;
        if (keptWhen) {
            const record = { kept: null };
            change = { key: changeKey === null ? record : changeKey, record };
            unsettledChanges.set(change.key, record);
        }
        const queued = queueTail !== null;
        if (queued) countWaiting(1);
        const run = () => {
            if (queued) countWaiting(-1);
            // Not yet known counts as not kept: a change given up on as
            // overdue may not have been.
            if (earlierChanges.some(record => record.kept !== true)) {
                throw new EarlierSaveNotKept(earlierSaveNotKeptMessage);
            }
            return task();
        };
        // Called in this turn of the loop when nothing is in flight, as a
        // save always was; a task that throws there rejects its promise
        // rather than throwing out of enqueue.
        const sent = queued ? queueTail.then(run) : new Promise(resolve => resolve(run()));
        const outcome = change ? recordWhetherKept(sent, change.record, keptWhen) : sent;
        if (change) {
            const forget = () => forgetChange(change.key, change.record);
            outcome.then(forget, forget);
        }
        // The tail is dropped once its turn ends, so a page with nothing in
        // flight posts straight away rather than waiting a turn of the loop.
        // A queued post's time starts when it is sent, once the turn before
        // it ends, not when it was queued: behind a slow post it gets its own
        // SAVE_TIMEOUT_MS, as its abort signal does, so the queue never moves
        // past a post still within its time.
        const turn = queued
            ? queueTail.then(() => turnEnds(outcome, change))
            : turnEnds(outcome, change);
        queueTail = turn;
        turn.then(() => {
            if (queueTail === turn) queueTail = null;
        });
        return outcome;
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
        lastAsked[field] = value;

        const send = () => {
            container.classList.remove('saved', AUTOSAVE_REFUSED_CLASS);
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
        // A field marked data-keeps-refused-text is never put back: it holds
        // more than anyone should have to type twice (an expedition's notes,
        // tarmar-studio #427), so a refusal says why beside the text and
        // leaves the text where it is, to be copied or sent again.
        const refuse = (message) => {
            if (!keepsRefusedText(container) && fieldShows(container, value)) {
                revertField(container, field);
            }
            markRefused(container, message);
        };
        // The answer is handled inside the save's turn, so the next post is
        // sent only after this one's repaint (onSuccess) has run.
        // Whether it was kept is recorded inside the turn too (keptWhen), so
        // a roll queued behind it reads the answer, never a save still
        // unsettled; the field's latest save stands for it (changeKey).
        const attempt = enqueue(() => send().then((answer) => {
            const { succeeded, data } = answer;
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
            return answer;
        }), { keptWhen: answer => answer.succeeded, changeKey: field })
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
        // `attempt` never rejects -- the catch above is the last link.
        attempt.then(() => {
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
        container.classList.remove(AUTOSAVE_REFUSED_CLASS);
    }

    function fieldInput(container) {
        return container.querySelector('input, select, textarea');
    }

    // Whether a refused save leaves the field's text as typed (see refuse).
    function keepsRefusedText(container) {
        const input = fieldInput(container);
        return Boolean(input && input.hasAttribute('data-keeps-refused-text'));
    }

    // Whether the field still shows ``value``, as saveField was handed it.
    function fieldShows(container, value) {
        const input = fieldInput(container);
        if (!input) return false;
        return holdsTick(input) ? input.checked === value : input.value.trim() === value;
    }

    // Putting a value back tells the field's listeners, as typing would
    // (issue #241). It used to set the value silently, so anything painted
    // from the field kept the refused value: the profile's preferred-contact
    // select (accounts/js/preferred_contact.js) went on offering, or showing,
    // a Discord name the server had refused, until the next keystroke. Only
    // `input` is sent, never `change`, which is what this module saves on.
    function revertField(container, field) {
        const input = fieldInput(container);
        if (input) showValue(input, originalValues[field]);
    }

    // Cancel what was typed (AUTOSAVE_PUT_BACK_EVENT). A save still on its way
    // may yet be kept, so its text stands until its answer comes.
    function cancelTyping(input, container, field) {
        const kept = unsettledSaves[field] ? lastAsked[field] : originalValues[field];
        if (input.value !== kept) showValue(input, kept);
        clearError(container);
    }

    // Revert first, then mark: the `input` the revert sends is heard by this
    // module's own listener below, which clears the error, and the message
    // has to outlast it. It stays until the player comes back to the field.
    function markRefused(container, message) {
        container.classList.add(AUTOSAVE_REFUSED_CLASS);
        showError(container, message);
    }

    // Save what the field shows if it differs from what the server holds:
    // a checkbox's tick, a select's pick, a text field's trimmed value,
    // which is validated first.
    function commitChange(input, container, field) {
        if (input.type === 'checkbox') {
            if (input.checked !== originalValues[field]) saveField(field, input.checked);
            return;
        }
        if (input.tagName === 'SELECT') {
            if (input.value !== originalValues[field]) saveField(field, input.value);
            return;
        }
        const currentValue = input.value.trim();
        if (currentValue === originalValues[field]) return;
        const verdict = validate ? validate(field, currentValue, input) : true;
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

    // Attach event listeners
    document.querySelectorAll('.autosave').forEach(input => {
        const container = input.closest(AUTOSAVE_FIELD);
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
            input.addEventListener('change', () => commitChange(input, container, field));
        } else {
            // Text/number inputs save on blur
            input.addEventListener('blur', () => commitChange(input, container, field));
            input.addEventListener(
                AUTOSAVE_PUT_BACK_EVENT, () => cancelTyping(input, container, field),
            );

            // Save on Enter key -- except in a textarea, where Enter is a new
            // line (the party description, issue #339 item 17).
            bindCommitKeys(input);
        }
    });

    // An edit made before this ran has had no listener to hear it (issue
    // #282). A text field the player is still in is sent when they leave
    // it, as any other. A text field already left, and any tick or pick,
    // focused or not, would wait for an event that has come and gone (a
    // checkbox and a select save on `change`, which fired before there was
    // a listener), so it is sent now. Only a field that holds other than the
    // server rendered is sent: a page nobody has touched writes nothing as
    // it opens (issue #238), not even a value the server stored with spaces
    // around it, which a blur would send trimmed.
    //
    // Only on a page the player navigated to. On a reload or a return
    // through history a browser may put back what the fields held before,
    // and that is not an edit made on this page: it can be stale, and
    // sending it as the page opens would write over what the server now
    // holds. There every saved-value control is put back to what the server
    // rendered instead (issue #289), and nothing is sent, then or when the
    // player tabs through it. Firefox and Safari put values back as the page
    // is parsed, before this runs; Chromium does it after, and is kept from
    // doing it at all by keepSavedValuesOutOfHistory. A browser that cannot
    // say how the page was reached is treated the same way.
    keepSavedValuesOutOfHistory();
    if (!reachedByNavigating()) {
        showWhatTheServerRendered();
    } else {
        document.querySelectorAll('.autosave').forEach(input => {
            const container = input.closest(AUTOSAVE_FIELD);
            if (!container) return;
            if (savesOnBlur(input) && input === document.activeElement) return;
            const field = container.dataset.field;
            const shown = input.type === 'checkbox' ? input.checked : input.value;
            if (shown === originalValues[field]) return;
            commitChange(input, container, field);
        });
    }

    // The page's other posts reach the queue through api.js's
    // sendAfterPageSaves and sendAfterKeptSaves, so a script that is not this
    // page's own (mechanics.js, attack-panel.js, play-with-gm.js) waits on its
    // saves without knowing whether the page has any.
    registerPageSaveQueue(enqueue);

    // Return helpers for external use
    return {
        saveField,
        updateOriginalValue: (field, value) => { originalValues[field] = String(value); },
        enqueue,
    };
}

// Export for testing (Node.js environment)
if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
        initAutosave, SAVE_TIMEOUT_MS, AUTOSAVE_FIELD, AUTOSAVE_REFUSED_CLASS, AUTOSAVE_REFUSED_FIELD,
        AUTOSAVE_PUT_BACK_EVENT,
    };
}
