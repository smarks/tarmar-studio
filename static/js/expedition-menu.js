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
 * - Escape, wherever the focus is. Pressed in the menu, or with the focus on
 *   nothing, it cancels a name typed and not saved, or refused, as it does
 *   where a figure is renamed: the last saved name is back in its box, nothing
 *   is sent, and the focus goes to the menu's button if it was inside.
 * - A press anywhere outside it, heard as the press begins (`pointerdown`)
 *   and not as a `click`: a tablet's browser sends no click to the document
 *   for a tap on words that nothing is bound to, and most of the page under
 *   the menu is such words. The box the focus was in is left first, which is
 *   what saves it (autosave.js), so a name half typed is sent and not hidden
 *   in a shut menu: a tap on such words moves no focus.
 * - The focus going anywhere outside it.
 *
 * Otherwise it stays open, whichever of those happens, while it shows
 * something the Game Master has yet to deal with: a save it refused
 * (autosave.js marks the box's field `error` and writes the reason under it)
 * or a question it asked (notify.js draws Delete's beside its button). A
 * refusal that comes back after the menu was shut opens it again, so the
 * reason is in view: the name is saved as its box is left, and a press
 * outside is what leaves it. Its own button shuts it at any time.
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

  /** The boxes in it that save themselves as they are left (autosave.js). */
  const SAVED_BOX = `${root.AUTOSAVE_FIELD} .autosave`;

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
   * Shut the menu on Escape, what was typed in it and not saved cancelled,
   * and the focus put on its button when it was inside. An Escape pressed
   * somewhere else on the page is not about what was typed here, and leaves a
   * refusal standing.
   * @param {KeyboardEvent} event
   */
  function onKeydown(event) {
    if (event.key !== root.ESCAPE_KEY) return;
    const details = menu();
    if (!details || !details.open) return;
    const focused = root.document.activeElement;
    const inside = isInside(details, focused);
    if (inside || !focused || focused === root.document.body) {
      details.querySelectorAll(SAVED_BOX).forEach((box) => {
        box.dispatchEvent(new root.Event(root.AUTOSAVE_PUT_BACK_EVENT, { bubbles: true }));
      });
    }
    if (staysOpen(details)) return;
    const button = details.querySelector('summary');
    if (button && inside) button.focus();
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
    // Heard before any other listener (the capture phase), so a question
    // that Escape answers is still asked when the key arrives here.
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
