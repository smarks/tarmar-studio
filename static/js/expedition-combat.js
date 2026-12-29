/* The combat workbench of the adventure dashboard (tarmar-studio #427).
 *
 * The workbench is expeditions/templates/expeditions/_workbench.html, inside
 * the combat panel. Every control of its form (`data-workbench-form`) sends
 * the whole form as soon as it changes: a fighter chosen, an option, a
 * response, the arc, the range or the modifier. The form is an ordinary
 * dashboard action (`data-expedition-action`), so expedition.js posts it and
 * puts the panel the server draws in reply in place; this file only says
 * when. Nothing here works out a number or decides what may be chosen: a
 * control that cannot be used is not drawn by the server, which says in its
 * place what is wanting.
 *
 * Under the choices is the Action Resolution panel (_action_panel.html,
 * `data-action-form`): the action's dice, already thrown. A number typed in one
 * of its boxes (`data-action-box`) is sent when the box is left or Enter is
 * pressed, and the server's answer says what it comes to. A number the dice
 * cannot show is not sent: the server's words for it (`data-action-wrong`)
 * stand in place of the result, and Accept is off, with why under it, until
 * it is corrected.
 *
 * Both forms send one thing at a time, in the order they were asked for. What
 * is pressed, typed or chosen while another is on its way waits for that
 * answer and is then done in the panel as it is drawn: a press by its own
 * button, a number in its own box and only for the throw it was typed over, a
 * choice in its own list. A press carries which action it was pressed for, and
 * Accept the result that was shown, so the server refuses in words what no
 * longer stands. After a refusal the presses still waiting are let go: they
 * were meant for what is no longer shown. A number is still sent; one that was
 * refused, or could not be sent, says beside its box that it is not saved. A
 * choice the workbench no longer offers is said not to be made.
 *
 * A roll's box for initiative or a survival save (`data-empty-is-zero`,
 * expedition-roll.js) is this file's too, for one thing: emptied, it goes to 0
 * when it is left, and no dice show that, so it cannot be accepted.
 */
(function (root) {
  const WORKBENCH_FORM = 'form[data-workbench-form]';
  const ACTION_FORM = 'form[data-action-form]';
  const DASHBOARD = '#expedition-dashboard';
  /** A number of the Action Resolution panel. */
  const BOX = 'input[data-action-box]:not(:disabled)';
  /** What holds a number, or both of the points lost, with what is said of it;
   *  its value is the throw it is typed for (expedition.js TYPED_FOR). */
  const NUMBER = '[data-expedition-typed-for]';
  const VERDICT = '[data-action-verdict]';
  const WRONG = '[data-action-wrong]';
  const ACCEPT = 'button[data-action-accept]';
  const CORRECT = '[data-action-correct]';
  /** The workbench, with what it says of a choice it no longer offers. */
  const WORKBENCH = '[data-choice-not-made]';
  /** The panel while a choice is wanting: off, as the server drew it. */
  const WAITING = '[data-action-waiting]';
  /** What every press sends of what the page shows. */
  const SHOWN = ['seen', 'key', 'revision', 'result'];
  /** A whole number as typed. */
  const WHOLE = /^\d+$/;
  /** The boxes that go to 0 when they are left empty. */
  const ZERO_WHEN_EMPTY = 'input[data-empty-is-zero]';
  /** What an emptied box means. */
  const NOTHING = '0';

  /** What is still to be sent, in order: each sends itself, and says
   *  whether it was taken (null for nothing to send). */
  let waiting = [];
  let isSending = false;
  /** The number being typed, until its box is left or Enter is pressed. */
  let typing = null;

  /**
   * Send what waits, one at a time. The first is sent at once. What fails with
   * an error is written to the console, and the rest is still sent.
   * @returns {Promise<void>}
   */
  async function drain() {
    if (isSending) return;
    isSending = true;
    while (waiting.length) {
      const next = waiting.shift();
      let taken = false;
      try {
        taken = await next.carryOut();
      } catch (error) {
        root.console.error(error);
      }
      // An action accepted is over, and one refused may have moved on: what was
      // pressed for its dice since goes with it. A choice stands by itself, and
      // a number is for its own throw.
      if (taken === false || (taken && next.isLast)) waiting = waiting.filter((one) => !one.isPress);
    }
    isSending = false;
    refresh(root.document);
  }

  /** Have something sent after what is on its way. */
  function enqueue(one) {
    waiting.push(one);
    drain();
  }

  /** The control of a form with a focus key, if it is there and on. */
  function controlIn(form, key) {
    return Array.from(form.querySelectorAll('[data-focus-key]:not(:disabled)'))
      .find((control) => control.dataset.focusKey === key) || null;
  }

  /** What a form's hidden fields say the page shows. */
  function shownBy(form) {
    return Object.fromEntries(SHOWN.map((name) => [name, form.elements.namedItem(name).value]));
  }

  /**
   * A button of the Action Resolution panel pressed: sent by the same button
   * as the panel then stands, for the action it was pressed for.
   * @param {HTMLFormElement} form
   * @param {HTMLButtonElement} button
   */
  function press(form, button) {
    const { key, result } = shownBy(form);
    const isAccept = button.matches(ACCEPT);
    enqueue({
      isPress: true,
      isLast: isAccept,
      carryOut: () => {
        const now = root.document.querySelector(ACTION_FORM);
        const again = now ? controlIn(now, button.dataset.focusKey) : null;
        if (!again) return null;
        // Accept takes the numbers as they stand; any other press leaves one
        // typed and not sent in its box.
        const body = isAccept
          ? { ...root.expedition.bodyOf(now), key, result }
          : { ...shownBy(now), key };
        if (again.name) body[again.name] = again.value;
        return root.expedition.submitAction(now, again, body);
      },
    });
  }

  /**
   * A number typed in the Action Resolution panel, its box left or Enter
   * pressed: sent alone, every other box as it was drawn, unless it is what the
   * box then holds already or no number the dice can show.
   * @param {HTMLInputElement} box
   */
  function sendNumber(box) {
    typing = null;
    if (isWrong(box)) return;
    const { value } = box;
    const { key } = shownBy(box.form);
    const throwOf = (one) => one.closest(NUMBER).dataset.expeditionTypedFor;
    const typedFor = throwOf(box);
    enqueue({
      carryOut: () => {
        const now = root.document.querySelector(ACTION_FORM);
        const again = now ? controlIn(now, box.dataset.focusKey) : null;
        if (!again || again.defaultValue === value || throwOf(again) !== typedFor) return null;
        const drawn = Array.from(now.querySelectorAll(BOX)).map((one) => [one.name, one.defaultValue]);
        return root.expedition.submitAction(now, null, {
          ...shownBy(now), ...Object.fromEntries(drawn), [again.name]: value, key,
        });
      },
    });
  }

  /** The words an option goes by: its letter may name another once the side
   *  or the range has changed. */
  function wordsOf(control) {
    const name = root.document.getElementById(control.getAttribute('aria-labelledby') || '');
    return name ? name.textContent.trim() : '';
  }

  /** Who a workbench's form is about: the actor and the target in its lists. */
  function pairIn(form) {
    return ['actor', 'target'].map((name) => {
      const list = form.elements.namedItem(name);
      return list ? list.value : '';
    });
  }

  /**
   * Make a choice again in the workbench's form as it now stands.
   * @param {HTMLFormElement} form
   * @param {{name: string, value: string, words: string, pair: string[]}} chosen
   * @returns {boolean} Whether it is offered there, to the same fighters.
   */
  function chooseAgain(form, chosen) {
    const [actor, target] = pairIn(form);
    const [actorThen, targetThen] = chosen.pair;
    if (chosen.name !== 'actor' && actor !== actorThen) return false;
    if (!['actor', 'target'].includes(chosen.name) && target !== targetThen) return false;
    const controls = Array.from(form.elements).filter((one) => one.name === chosen.name && one.type !== 'hidden');
    if (controls.some((one) => one.type === 'radio')) {
      const same = controls.find((one) => (chosen.name === 'letter'
        ? wordsOf(one) === chosen.words
        : one.value === chosen.value));
      if (same) same.checked = true;
      return Boolean(same);
    }
    const [control] = controls;
    if (!control) return false;
    if (control.tagName === 'SELECT' && !Array.from(control.options).some((one) => one.value === chosen.value)) {
      return false;
    }
    control.value = chosen.value;
    return true;
  }

  /**
   * Send the workbench's form when one of its controls changes.
   * @param {Event} event
   */
  function onChange(event) {
    const control = event.target instanceof root.Element ? event.target : null;
    const form = control ? control.closest(WORKBENCH_FORM) : null;
    if (!form || !form.reportValidity()) return;
    const chosen = {
      name: control.name, value: control.value, words: wordsOf(control), pair: pairIn(form),
    };
    enqueue({
      carryOut: () => {
        const now = form.isConnected ? form : root.document.querySelector(WORKBENCH_FORM);
        if (now && (now === form || chooseAgain(now, chosen))) return root.expedition.submitAction(now);
        const workbench = root.document.querySelector(WORKBENCH);
        if (workbench) root.expedition.showError(workbench, workbench.dataset.choiceNotMade);
        return null;
      },
    });
  }

  /** Whether a box holds what cannot be sent: no whole number, or one its dice
   *  cannot show. One drawn empty, its die not thrown yet, is only empty. */
  function isWrong(box) {
    const written = box.value.trim();
    if (written === '' && box.defaultValue === '' && !box.validity.badInput) return false;
    if (!WHOLE.test(written)) return true;
    const total = Number(written);
    return total < Number(box.min) || (box.max !== '' && total > Number(box.max));
  }

  /**
   * Say of each number in the Action Resolution panel whether it can be sent,
   * and switch Accept. A result is not shown beside a number it is not for,
   * and a number typed that the server does not have, with nothing on its way,
   * says so.
   * @param {ParentNode} scope
   */
  function refresh(scope) {
    const form = scope.querySelector(ACTION_FORM);
    if (!form || form.closest(WAITING)) return;
    form.querySelectorAll(NUMBER).forEach((number) => {
      const boxes = Array.from(number.querySelectorAll(BOX));
      const wrong = boxes.filter(isWrong);
      boxes.forEach((box) => box.setAttribute('aria-invalid', String(wrong.includes(box))));
      const unsaved = boxes.filter((box) => box.value !== box.defaultValue);
      const line = number.querySelector(WRONG);
      let said = '';
      if (wrong.length) said = line.dataset.actionWrong;
      else if (!isSending && unsaved.some((box) => box !== typing)) said = form.dataset.notSaved;
      line.textContent = said;
      line.hidden = !said;
      const verdict = number.querySelector(VERDICT);
      if (!verdict) return;
      verdict.hidden = said !== '';
      verdict.toggleAttribute('data-action-old', unsaved.length > 0);
    });
    const accept = form.querySelector(ACCEPT);
    if (!accept) return;
    const isOff = Array.from(form.querySelectorAll(BOX)).some(isWrong);
    accept.disabled = isOff;
    const why = form.querySelector(CORRECT);
    why.textContent = isOff ? form.dataset.correctFirst : '';
    why.hidden = !isOff;
  }

  /** A number of the Action Resolution panel typed in. */
  function onInput(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    if (!box || !box.matches(BOX)) return;
    typing = box;
    refresh(root.document);
  }

  /** Enter in a number sends it, and not the form's first button. */
  function onKeyDown(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    if (event.key !== 'Enter' || !box || !box.matches(BOX)) return;
    event.preventDefault();
    sendNumber(box);
  }

  /**
   * A number of the Action Resolution panel left. One taken off the page by
   * an answer was not left: what it holds is put back in the box drawn.
   * @param {HTMLInputElement} box
   */
  function leaveNumber(box) {
    root.queueMicrotask(() => {
      if (!box.isConnected) return;
      if (isWrong(box)) {
        root.expedition.say(root.document.querySelector(DASHBOARD), box.closest(NUMBER).querySelector(WRONG).textContent);
      } else {
        sendNumber(box);
      }
    });
  }

  /**
   * Write 0 in a box that holds nothing. One holding what is no number (the
   * browser reads it as empty) is left as typed, for the browser to refuse.
   * Whatever follows the box hears it as typed.
   * @param {HTMLInputElement} box
   */
  function fillEmpty(box) {
    if (box.value !== '' || box.validity.badInput) return;
    box.value = NOTHING;
    box.dispatchEvent(new root.Event('input', { bubbles: true }));
  }

  /**
   * A box left.
   * @param {FocusEvent} event
   */
  function onFocusOut(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    if (box && box.matches(ZERO_WHEN_EMPTY)) fillEmpty(box);
    if (box && box.matches(BOX)) leaveNumber(box);
  }

  /**
   * A form sent, heard on the way down, before expedition.js: a press in
   * the Action Resolution panel takes its place among what is to be sent.
   * @param {SubmitEvent} event
   */
  function onSubmit(event) {
    const form = event.target instanceof root.Element ? event.target : null;
    if (!form || !form.matches(ACTION_FORM)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.submitter) press(form, event.submitter);
  }

  function init() {
    refresh(root.document);
    root.document.addEventListener('change', onChange);
    root.document.addEventListener('input', onInput);
    root.document.addEventListener('keydown', onKeyDown);
    root.document.addEventListener('focusout', onFocusOut);
    root.document.addEventListener('submit', onSubmit, true);
  }

  const api = { init, onChange, refresh };
  root.expeditionCombat = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else if (root.document.readyState === 'loading') {
    root.document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
