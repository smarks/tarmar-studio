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
 * The form that sets a blow's damage by hand (`data-damage-set`) is this
 * file's too, for one thing: neither of its boxes is ever left empty. A box
 * that was emptied goes to 0 when it is left, and one still empty when the
 * form is sent, by Enter in the box, is sent as 0: a blow that takes nothing
 * from a pool takes 0 from it.
 */
(function (root) {
  const WORKBENCH_FORM = 'form[data-workbench-form]';
  const DAMAGE_SET_FORM = 'form[data-damage-set]';
  const SET_BOXES = 'input[type="number"]';
  /** What an emptied box means. */
  const NOTHING = '0';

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
   * Write 0 in a box that holds nothing. One holding what is no number (the
   * browser reads it as empty) is left as typed, for the browser to refuse.
   * @param {HTMLInputElement} box
   */
  function fillEmpty(box) {
    if (box.value === '' && !box.validity.badInput) box.value = NOTHING;
  }

  /**
   * A box of the damage form left.
   * @param {FocusEvent} event
   */
  function onFocusOut(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    if (box && box.matches(`${DAMAGE_SET_FORM} ${SET_BOXES}`)) fillEmpty(box);
  }

  /**
   * The damage form sent: heard on the way down, before expedition.js reads
   * the form's boxes.
   * @param {SubmitEvent} event
   */
  function onSubmit(event) {
    const form = event.target instanceof root.Element ? event.target : null;
    if (form && form.matches(DAMAGE_SET_FORM)) {
      form.querySelectorAll(SET_BOXES).forEach(fillEmpty);
    }
  }

  function init() {
    root.document.addEventListener('change', onChange);
    root.document.addEventListener('focusout', onFocusOut);
    root.document.addEventListener('submit', onSubmit, true);
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { init, onChange };
  } else if (root.document.readyState === 'loading') {
    root.document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
