/* The top bar's menu on the adventure dashboard (tarmar-studio #526).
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
 * - A press anywhere outside it.
 * - The focus going anywhere outside it.
 *
 * It stays open, whichever of those happens, while it shows something the
 * Game Master has yet to deal with: a save it refused (autosave.js marks the
 * box's field `error` and writes the reason under it) or a question it asked
 * (notify.js draws End's and Delete's beside their buttons). And a refusal
 * that comes back after the menu was shut opens it again, so the reason is
 * in view: the name is saved as its box is left, and a press outside is what
 * leaves it. Its own button shuts it at any time.
 *
 * Nothing here posts, and nothing decides what may be pressed.
 */
(function (root) {
  const MENU = 'details[data-expedition-menu]';
  /** What the menu holds that the Game Master has yet to deal with: a field
   *  whose save was refused (autosave.js), a question asked (notify.js). */
  const AWAITED = '[data-field].error, .notice-confirm';
  const ESCAPE = 'Escape';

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
   * Whether an event began inside the menu. Read from the path the event
   * took, which was fixed as it set out: a question's own buttons are taken
   * off the page by the press that answers it (notify.js), before the press
   * is heard here, and are then inside nothing.
   * @param {HTMLDetailsElement} details
   * @param {Event} event
   * @returns {boolean}
   */
  function beganInside(details, event) {
    const path = typeof event.composedPath === 'function' ? event.composedPath() : [];
    return path.includes(details) || isInside(details, event.target);
  }

  /**
   * Shut the menu when a press or the focus lands outside it, unless it
   * shows something yet to be dealt with.
   * @param {Event} event - A click or a focusin heard on the document.
   */
  function onElsewhere(event) {
    const details = menu();
    if (!details || !details.open || beganInside(details, event)) return;
    if (staysOpen(details)) return;
    details.open = false;
  }

  /**
   * Shut the menu on Escape, the focus put on its button first when it was
   * inside, so the box it was in is left as any other is.
   * @param {KeyboardEvent} event
   */
  function onKeydown(event) {
    if (event.key !== ESCAPE) return;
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
    root.document.addEventListener('click', onElsewhere);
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
