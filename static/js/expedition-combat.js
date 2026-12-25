/* The combat workbench of the adventure dashboard (tarmar-studio #427).
 *
 * The workbench is expeditions/templates/expeditions/_workbench.html, inside
 * the combat panel. Every control of its form (`data-workbench-form`) sends
 * the whole form as soon as it changes: a fighter chosen, an option, a
 * response, the arc, the range or the modifier. The form is an ordinary
 * dashboard action (`data-expedition-action`), so expedition.js posts it and
 * puts the panel the server draws in reply in place; this file only says
 * when. Nothing here works out a number or decides what may be chosen: a
 * control that cannot be used is drawn disabled by the server, with its
 * reason beside it.
 *
 * One repaint is this file's: the form that sets a blow's damage by hand
 * (`data-damage-set`) is drawn with Set off, its reason beside it, while
 * both boxes hold the loss the blow takes now (`data-fatigue`,
 * `data-body`). Set is worked out again as the boxes are typed in, and
 * after every redraw of the dashboard (expedition.js's PAINTED_EVENT),
 * which puts back what was typed without firing an input: on once either
 * box differs, off again, the reason back, when both match once more. A
 * form missing either number or either box keeps Set off, with the reason
 * it carries for that (`data-unreadable`), or the one already shown.
 */
(function (root) {
  const WORKBENCH_FORM = 'form[data-workbench-form]';
  const DAMAGE_SET_FORM = 'form[data-damage-set]';
  const UNCHANGED = '[data-damage-set-unchanged]';
  /** The damage form's two boxes, each named as its number on the form. */
  const SET_BOXES = ['fatigue', 'body'];

  /**
   * Send the workbench's form when one of its controls changes.
   * @param {Event} event
   */
  function onChange(event) {
    const control = event.target instanceof root.Element ? event.target : null;
    if (!control) return;
    const form = control.closest(WORKBENCH_FORM);
    if (!form) return;
    form.requestSubmit();
  }

  /**
   * Work out the damage form's Set: on while a box differs from the loss
   * the blow takes now; off, its reason shown, while neither does, and off
   * with the form's own reason when it lacks a number or a box to read.
   * @param {HTMLFormElement} form
   */
  function paintSet(form) {
    const button = form.querySelector('button[type="submit"]');
    if (!button) return;
    const reason = form.querySelector(UNCHANGED);
    const boxes = SET_BOXES.map((name) => form.elements.namedItem(name));
    const readable = boxes.every((box) => box instanceof root.HTMLInputElement)
      && SET_BOXES.every((name) => name in form.dataset);
    const unchanged = readable
      && SET_BOXES.every((name, index) => boxes[index].value === form.dataset[name]);
    button.disabled = !readable || unchanged;
    if (!reason) return;
    if (!readable && reason.dataset.unreadable) reason.textContent = reason.dataset.unreadable;
    reason.hidden = readable && !unchanged;
    if (reason.hidden) {
      button.removeAttribute('aria-describedby');
    } else {
      button.setAttribute('aria-describedby', reason.id);
    }
  }

  /**
   * Work out Set again as a box of the damage form is typed in.
   * @param {Event} event
   */
  function onInput(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    const form = box ? box.closest(DAMAGE_SET_FORM) : null;
    if (form) paintSet(form);
  }

  /** Work out Set again on every damage form the page holds. */
  function paintAll() {
    root.document.querySelectorAll(DAMAGE_SET_FORM).forEach(paintSet);
  }

  function init() {
    root.document.addEventListener('change', onChange);
    root.document.addEventListener('input', onInput);
    const painted = root.expedition && root.expedition.PAINTED_EVENT;
    if (painted) {
      root.document.addEventListener(painted, paintAll);
    } else {
      // Loaded without expedition.js before it: Set is not worked out again
      // after a redraw puts typed values back.
      root.console.error('expedition-combat.js: expedition.PAINTED_EVENT is not available');
    }
    paintAll();
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      init, onChange, onInput, paintSet, paintAll, WORKBENCH_FORM, DAMAGE_SET_FORM,
    };
  } else if (root.document.readyState === 'loading') {
    root.document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
