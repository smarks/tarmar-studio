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
 * `data-body`). As the boxes are typed in, Set is turned on once either
 * differs, and off again, the reason back, when both match once more.
 */
(function (root) {
  const WORKBENCH_FORM = 'form[data-workbench-form]';
  const DAMAGE_SET_FORM = 'form[data-damage-set]';
  const UNCHANGED = '[data-damage-set-unchanged]';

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
   * Turn the damage form's Set on while a box differs from the loss the
   * blow takes now, and off, its reason shown, while neither does.
   * @param {Event} event
   */
  function onInput(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    if (!box) return;
    const form = box.closest(DAMAGE_SET_FORM);
    if (!form) return;
    const button = form.querySelector('button[type="submit"]');
    const reason = form.querySelector(UNCHANGED);
    if (!button || !reason) return;
    const unchanged = ['fatigue', 'body'].every(
      (name) => form.elements[name].value === form.dataset[name],
    );
    button.disabled = unchanged;
    reason.hidden = !unchanged;
    if (unchanged) {
      button.setAttribute('aria-describedby', reason.id);
    } else {
      button.removeAttribute('aria-describedby');
    }
  }

  function init() {
    root.document.addEventListener('change', onChange);
    root.document.addEventListener('input', onInput);
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { init, onChange, onInput, WORKBENCH_FORM, DAMAGE_SET_FORM };
  } else if (root.document.readyState === 'loading') {
    root.document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
