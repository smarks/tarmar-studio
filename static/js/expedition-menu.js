/* The top bar's menu on the adventure dashboard (tarmar-studio #526): the
 * expedition's name and Delete. New expedition and End (or Reopen) stand
 * beside it in the bar and are no business of this file's (#548): to the
 * menu a press on either is a press elsewhere, which shuts it.
 *
 * The menu is a disclosure (`details[data-expedition-menu]` in
 * expeditions/templates/expeditions/dashboard.html): its button opens and
 * shuts it with no script at all. Open, it is drawn over the page under it,
 * so this file shuts it the other ways a menu is shut:
 *
 * - Escape, wherever the focus is. The focus goes to the menu's button first
 *   if it was inside: leaving the name's box is what saves the name
 *   (autosave.js), so a name half typed is sent and not hidden in a shut
 *   menu. While the sheet drawer is open Escape is the drawer's
 *   (expedition.js) and the menu is left as it is.
 * - A press anywhere outside it, heard as the press begins (`pointerdown`)
 *   and not as a `click`: a tablet's browser sends no click to the document
 *   for a tap on words that nothing is bound to, and most of the page under
 *   the menu is such words. The box the focus was in is left first, as on
 *   Escape: a tap on such words moves no focus either.
 * - The focus going anywhere outside it.
 *
 * It stays open, whichever of those happens, while it shows something the
 * Game Master has yet to deal with: a save it refused (autosave.js marks the
 * box's field `error` and writes the reason under it) or a question it asked
 * (notify.js draws Delete's beside its button). And a refusal
 * that comes back after the menu was shut opens it again, so the reason is
 * in view: the name is saved as its box is left, and a press outside is what
 * leaves it. Its own button shuts it at any time.
 *
 * Nothing here posts, and nothing decides what may be pressed.
 *
 * How a refused field is marked is autosave.js's to say, the class of a
 * question notify.js's, and the Escape key api.js's: each is read from the
 * global object, where its owner puts it. The page loads all three before
 * this file; under Jest they are required here so the names exist.
 */
if (typeof module !== 'undefined' && module.exports) {
  require('./api.js');
  require('./autosave.js');
  require('./notify.js');
}

(function (root) {
  const MENU = 'details[data-expedition-menu]';
  /** What the menu holds that the Game Master has yet to deal with: a field
   *  whose save was refused (autosave.js), a question asked (notify.js). */
  const AWAITED = `${root.AUTOSAVE_REFUSED_FIELD}, .${root.NOTICE_CONFIRM_CLASS}`;

  /** @returns {HTMLDetailsElement|null} The page's menu, if it has one. */
  function menu() {
    return root.document.querySelector(MENU);
  }

  /**
   * Whether the menu shows a refusal or a question, and so stays open.
   * @param {HTMLDetailsElement} details
   * @returns {boolean}
   */
  function staysOpen(details) {
    return details.querySelector(AWAITED) !== null;
  }

  /** Whether the sheet drawer is open: Escape is the drawer's while it is. */
  function sheetIsOpen() {
    const id = root.expedition && root.expedition.DRAWER_ID;
    const drawer = id ? root.document.getElementById(id) : null;
    return drawer !== null && !drawer.hidden;
  }

  /**
   * Whether something is inside the menu.
   * @param {HTMLDetailsElement} details
   * @param {EventTarget|null} target
   * @returns {boolean}
   */
  function isInside(details, target) {
    return target instanceof root.Node && details.contains(target);
  }

  /**
   * Shut the menu when a press or the focus lands outside it, unless it
   * shows something yet to be dealt with. A press inside it, its own button
   * among them, is not outside: the button shuts it itself. A box in it that
   * still has the focus is left first, which is what saves it: a press on
   * words that nothing is bound to does not always move the focus.
   * @param {Event} event - A pointerdown or a focusin heard on the document.
   */
  function onElsewhere(event) {
    const details = menu();
    if (!details || !details.open || isInside(details, event.target)) return;
    if (staysOpen(details)) return;
    const focused = root.document.activeElement;
    if (isInside(details, focused)) focused.blur();
    details.open = false;
  }

  /**
   * Shut the menu on Escape, the focus put on its button first when it was
   * inside, so the box it was in is left as any other is.
   * @param {KeyboardEvent} event
   */
  function onKeydown(event) {
    if (event.key !== root.ESCAPE_KEY) return;
    const details = menu();
    if (!details || !details.open || sheetIsOpen() || staysOpen(details)) return;
    const button = details.querySelector('summary');
    if (button && isInside(details, root.document.activeElement)) button.focus();
    details.open = false;
  }

  /**
   * Open the menu again when a refusal is written in it while it is shut.
   * @param {HTMLDetailsElement} details
   */
  function showWhatIsAwaited(details) {
    if (!details.open && staysOpen(details)) details.open = true;
  }

  function init() {
    const details = menu();
    if (!details) return;
    // Heard before the document's other listeners (the capture phase), so
    // the drawer is still open when its own Escape arrives here.
    root.document.addEventListener('keydown', onKeydown, true);
    // The beginning of a press, a finger's as a mouse's, and not the click
    // it may end in (see the top of this file).
    root.document.addEventListener('pointerdown', onElsewhere);
    root.document.addEventListener('focusin', onElsewhere);
    new root.MutationObserver(() => showWhatIsAwaited(details)).observe(details, {
      subtree: true, attributes: true, attributeFilter: ['class'],
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      init, onKeydown, onElsewhere, showWhatIsAwaited, staysOpen, MENU,
    };
  } else if (root.document.readyState === 'loading') {
    root.document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
