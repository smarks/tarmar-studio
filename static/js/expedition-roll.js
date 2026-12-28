/* A roll the adventure dashboard asks for (tarmar-studio #561), already
 * thrown and waiting to be accepted: expeditions/templates/expeditions/_roll.html.
 *
 * As the number in its box changes, the line beneath says what that number
 * comes to, and Accept and Accept all are there only for a number the dice can
 * show; the room they take is kept (tarmar-studio #582, expedition.css). No
 * rule of the game is here: the server sends what every number comes to
 * (`data-bands`, each a lowest, a highest, words and whether a fighter dies of
 * it) and what to say of any other (`data-cannot-show`), and this file looks
 * the number up. Roll, Accept and Accept all are ordinary dashboard forms, which
 * expedition.js posts.
 *
 * A roll that is not thrown yet, since something is still to be chosen for its
 * attack, is marked `data-roll-waiting`: its controls are off as the server
 * drew them, and nothing here switches them on.
 *
 * Several rolls may wait together as one set
 * (expeditions/templates/expeditions/_roll_set.html), with one Accept all for
 * them: it is hidden, the server's reason (`data-why-not`) written under it,
 * while the number in any of their boxes is none its dice can show.
 */
(function (root) {
  /** A roll thrown; one that waits for a choice is off until it is drawn again. */
  const ROLL = '[data-roll]:not([data-roll-waiting])';
  const TOTAL = 'input[name="total"]';
  const VERDICT = '[data-roll-verdict]';
  const ACCEPTS = 'button[data-roll-accept]';
  /** Marks a roll whose box holds a number its dice cannot show. */
  const IMPOSSIBLE = 'data-roll-impossible';
  /** Marks a roll whose box holds a number a fighter dies of. */
  const GRAVE = 'data-roll-grave';
  /** Several rolls waiting together, their one Accept all and why it is off. */
  const SET = '[data-roll-set]';
  const SET_ACCEPT = 'button[data-roll-set-accept]';
  const SET_WHY_NOT = '[data-roll-set-why-not]';
  /** A whole number as typed: no point, no exponent, no sign but a minus. */
  const WHOLE = /^-?\d+$/;

  /**
   * Bring a button or take it away. Away it is disabled as well as hidden, so
   * that Enter in the box beside it sends nothing.
   * @param {HTMLButtonElement} button
   * @param {boolean} off
   */
  function takeAway(button, off) {
    button.hidden = off;
    button.disabled = off;
  }

  /**
   * What the number in a roll's box comes to, in the server's words.
   * @param {HTMLElement} roll
   * @returns {{words: string, grave: boolean}|null} Null for anything the
   *     dice cannot show; grave when a fighter dies of it.
   */
  function verdictOf(roll) {
    const written = roll.querySelector(TOTAL).value.trim();
    if (!WHOLE.test(written)) return null;
    const total = Number(written);
    const band = JSON.parse(roll.dataset.bands)
      .find(([lowest, highest]) => total >= lowest && total <= highest);
    return band ? { words: band[2], grave: Boolean(band[3]) } : null;
  }

  /**
   * Say what the number in a roll's box comes to, and switch what accepts it.
   * The line is written only when its words change, so a screen reader hears
   * a verdict once.
   * @param {HTMLElement} roll
   */
  function refreshRoll(roll) {
    const verdict = verdictOf(roll);
    const line = roll.querySelector(VERDICT);
    const said = verdict === null ? roll.dataset.cannotShow : verdict.words;
    if (line.textContent !== said) line.textContent = said;
    roll.toggleAttribute(IMPOSSIBLE, verdict === null);
    roll.toggleAttribute(GRAVE, verdict !== null && verdict.grave);
    roll.querySelector(TOTAL).setAttribute('aria-invalid', String(verdict === null));
    roll.querySelectorAll(ACCEPTS).forEach((button) => {
      takeAway(button, verdict === null);
    });
  }

  /**
   * Switch a set's one Accept all, and write or put away why it is off, by
   * the rolls in it as they were last worked out. The words are there only
   * while it is off: they describe the button, and a description is read out
   * even from a line that is hidden.
   * @param {HTMLElement} set
   */
  function refreshSet(set) {
    const off = Boolean(set.querySelector(`[${IMPOSSIBLE}]`));
    takeAway(set.querySelector(SET_ACCEPT), off);
    const line = set.querySelector(SET_WHY_NOT);
    const said = off ? set.dataset.whyNot : '';
    if (line.textContent !== said) line.textContent = said;
    line.hidden = !off;
  }

  /**
   * Work out again every roll and every set inside `scope`: when the page is
   * drawn, and when a panel is drawn again with what was typed put back in
   * its box.
   * @param {ParentNode} scope
   */
  function refresh(scope) {
    scope.querySelectorAll(ROLL).forEach(refreshRoll);
    scope.querySelectorAll(SET).forEach(refreshSet);
  }

  /**
   * A roll's box typed in.
   * @param {Event} event
   */
  function onInput(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    const roll = box && box.matches(TOTAL) ? box.closest(ROLL) : null;
    if (!roll) return;
    refreshRoll(roll);
    const set = roll.closest(SET);
    if (set) refreshSet(set);
  }

  function init() {
    refresh(root.document);
    root.document.addEventListener('input', onInput);
  }

  const api = { init, refresh };
  root.expeditionRoll = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else if (root.document.readyState === 'loading') {
    root.document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(typeof window !== 'undefined' ? window : globalThis);
