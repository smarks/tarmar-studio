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
 */
(function (root) {
  const WORKBENCH_FORM = 'form[data-workbench-form]';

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

  function init() {
    root.document.addEventListener('change', onChange);
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { init, onChange, WORKBENCH_FORM };
  } else if (root.document.readyState === 'loading') {
    root.document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
