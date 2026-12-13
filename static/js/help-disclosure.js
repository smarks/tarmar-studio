/**
 * The (?) help disclosures a redraw must not close (tarmar-studio #333, #335).
 *
 * Every page's help is a <details class="help" data-help="key"> drawn from
 * templates/_help_disclosure.html, and it stays open until its reader closes
 * it (the house rule: nothing on screen goes away by itself). A script that
 * swaps a block's markup for the server's fresh rendering -- the battle page's
 * ruling panels (battle.js repaintRulings), the GM chat's Battle tab
 * (gm-panel-battle.js) and the sheet's injury thresholds (character-edit.js)
 * -- would otherwise close every open help in it and drop the keyboard focus
 * from its button. Each of them carries the helps across the swap with
 * ``keepOpenHelps``: what was open opens again on the help of the same key,
 * and a focused (?) button gets the focus back.
 *
 * A help is known by its ``data-help`` key and, where one block holds several
 * of the same key (a roster entry's team help), by its place among them.
 *
 * base.html loads this in <head>; Node/Jest has no shared script scope, so a
 * script that uses it requires it there, and either way ``helpDisclosure``
 * ends up on the global object.
 */
(function (root) {
  /** The selector every help disclosure answers to. */
  const HELP_SELECTOR = 'details.help[data-help]';

  /**
   * One help's place in ``scope``: its key and which of that key it is.
   * @param {Element} scope
   * @param {Element} help - a details.help inside ``scope``.
   * @returns {{key: string, nth: number}}
   */
  function placeOf(scope, help) {
    const key = help.dataset.help;
    const same = helpsIn(scope).filter((each) => each.dataset.help === key);
    return { key, nth: same.indexOf(help) };
  }

  /** Every help in ``scope``, ``scope`` itself included when it is one. */
  function helpsIn(scope) {
    const found = Array.from(scope.querySelectorAll(HELP_SELECTOR));
    return scope.matches && scope.matches(HELP_SELECTOR) ? [scope, ...found] : found;
  }

  /** The help in ``scope`` at ``place``, or null when it is gone. */
  function helpAt(scope, place) {
    const same = helpsIn(scope).filter((each) => each.dataset.help === place.key);
    return same[place.nth] || null;
  }

  /**
   * What is open in ``scope`` before a redraw, and whether the focus is on a
   * help's button or inside its opened text.
   * @param {Element} scope
   * @returns {{open: Array<{key: string, nth: number}>, focused: {key: string, nth: number}|null}}
   */
  function readHelps(scope) {
    const open = helpsIn(scope).filter((help) => help.open).map((help) => placeOf(scope, help));
    const active = root.document.activeElement;
    const focusedHelp = active && active.closest && active.closest(HELP_SELECTOR);
    const focused = focusedHelp && scope.contains(focusedHelp) ? placeOf(scope, focusedHelp) : null;
    return { open, focused };
  }

  /**
   * Open again, in the redrawn ``scope``, the helps ``carried`` says were
   * open, and put the focus back on the button of the one that had it.
   * @param {Element} scope
   * @param {{open: Array, focused: object|null}} carried - from readHelps.
   */
  function restoreHelps(scope, carried) {
    carried.open.forEach((place) => {
      const help = helpAt(scope, place);
      if (help) help.open = true;
    });
    if (!carried.focused) return;
    const help = helpAt(scope, carried.focused);
    const summary = help && help.querySelector(':scope > summary');
    if (summary) summary.focus({ preventScroll: true });
  }

  /**
   * Run ``swap``, which replaces ``before``'s markup, and carry its open helps
   * and the focus onto what ``swap`` returns (or ``before`` itself, when the
   * swap redraws it in place).
   * @param {Element} before - the block about to be redrawn.
   * @param {function(): (Element|void)} swap - does the redraw.
   * @returns {Element|void} What ``swap`` returned.
   */
  function keepOpenHelps(before, swap) {
    const carried = readHelps(before);
    const after = swap();
    restoreHelps(after || before, carried);
    return after;
  }

  const api = { readHelps, restoreHelps, keepOpenHelps };
  root.helpDisclosure = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
