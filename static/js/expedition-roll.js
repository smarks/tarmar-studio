/* A roll the adventure dashboard asks for (tarmar-studio #561), already
 * thrown and waiting to be accepted: expeditions/templates/expeditions/_roll.html.
 *
 * As the number in its box changes, the line beneath says what that number
 * comes to, and Accept and Accept all are on only for a number the dice can
 * show. No rule of the game is here: the server sends what every number comes
 * to (`data-bands`, each a lowest, a highest and words) and what to say of any
 * other (`data-cannot-show`), and this file looks the number up. Roll, Accept
 * and Accept all are ordinary dashboard forms, which expedition.js posts.
 */
(function (root) {
  const ROLL = '[data-roll]';
  const TOTAL = 'input[name="total"]';
  const VERDICT = '[data-roll-verdict]';
  const ACCEPTS = 'button[data-roll-accept]';
  /** A whole number as typed: no point, no exponent, no sign but a minus. */
  const WHOLE = /^-?\d+$/;

  /**
   * What the number in a roll's box comes to, in the server's words.
   * @param {HTMLElement} roll
   * @returns {string|null} Null for anything the dice cannot show.
   */
  function verdictOf(roll) {
    const written = roll.querySelector(TOTAL).value.trim();
    if (!WHOLE.test(written)) return null;
    const total = Number(written);
    const band = JSON.parse(roll.dataset.bands)
      .find(([lowest, highest]) => total >= lowest && total <= highest);
    return band ? band[2] : null;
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
    const said = verdict === null ? roll.dataset.cannotShow : verdict;
    if (line.textContent !== said) line.textContent = said;
    roll.querySelectorAll(ACCEPTS).forEach((button) => {
      button.disabled = verdict === null;
    });
  }

  /**
   * Work out again every roll inside `scope`: when the page is drawn, and
   * when a panel is drawn again with what was typed put back in its box.
   * @param {ParentNode} scope
   */
  function refresh(scope) {
    scope.querySelectorAll(ROLL).forEach(refreshRoll);
  }

  /**
   * A roll's box typed in.
   * @param {Event} event
   */
  function onInput(event) {
    const box = event.target instanceof root.Element ? event.target : null;
    const roll = box && box.matches(TOTAL) ? box.closest(ROLL) : null;
    if (roll) refreshRoll(roll);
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
