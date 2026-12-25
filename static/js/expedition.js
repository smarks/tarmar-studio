/* The adventure dashboard (tarmar-studio #427).
 *
 * The page is expeditions/templates/expeditions/dashboard.html. Everything on
 * it is drawn by the server from the records; this file only carries a
 * control's request there and puts the answer in place:
 *
 * - A form marked `data-expedition-action` is posted as JSON to its own
 *   action. The answer holds what the change touched, re-rendered: panels
 *   (`panels`, by name), each put into the element marked
 *   `data-expedition-panel="<name>"`, and single cards (`cards`, by name),
 *   each put in place of the element marked `data-expedition-card="<name>"`.
 *   So what is on screen is what the server drew, never a figure worked out
 *   here, and what the change did not touch is not drawn again. A form that
 *   also carries `data-expedition-confirm` asks first.
 * - What the reader has typed and not sent stays typed: a box is drawn over
 *   only by the answer to its own form.
 * - A panel drawn again leaves each disclosure as it was, open or shut
 *   (`data-expedition-details`), and gives the keyboard focus back: to the
 *   same control (`data-focus-key`) if it is still there; if not, to the card
 *   it was on (`data-expedition-card`: a member's, a monster's), to the next
 *   card when that one is gone, or to its panel's search box a result was
 *   added from. What the change did, the log line it wrote
 *   (`said`), goes into the page's live status, so it is heard as well.
 * - A refusal is written where its control is: in the nearest
 *   `data-expedition-error-scope` (a member's card, the Add a character part,
 *   the panel), brought into view, and it stays until its own button puts it
 *   away or the panel is next drawn. Nothing here dismisses itself.
 * - Adding a character is a list and a search both (picker.js): those who
 *   may be added are listed, a few in view, before anything is typed, and
 *   typing narrows that list.
 * - A box marked `autosave` (the expedition's name, the notes) saves itself
 *   when it is left, through autosave.js, to the address the page names in
 *   `data-update-url`. Each save says what its box started from, so a page
 *   gone stale is refused and cannot write over newer text; the notes keep
 *   what was typed when a save is refused (`data-keeps-refused-text`). A saved name is written into each place marked
 *   `data-expedition-name`, the breadcrumb and the page's title, and the log
 *   line the rename wrote is drawn in. The boxes sit outside the panels a
 *   change draws again, so what is being typed is never drawn over.
 * - A control marked `data-expedition-sheet` opens that member's whole sheet
 *   in the drawer, which stays until it is closed. While it is open Escape
 *   closes it from anywhere. Where it covers the whole screen (a phone) the
 *   page behind it is inert and Tab stays inside it; beside the page, on a
 *   wide screen, the page is still in reach and Tab is the browser's own.
 *
 * - When a member's sheet is saved in the edit panel, or leaves it
 *   (expedition-edit-panel.js fires CHARACTER_SAVED_EVENT, with {characterId}),
 *   the address the card names (`data-expedition-repaint`) is told so, by a
 *   post, and the member's card and the combat panel it answers with are drawn
 *   as a change's answer is. Saves that come while one is being sent are drawn
 *   by one more post after it.
 *
 * - The form marked `data-expedition-choose-party` asks first, naming the
 *   party chosen in its list, and is sent as an ordinary form on a yes.
 * - On the combat panel a fighter's name is a button (`data-expedition-pick`).
 *   One press chooses an attacker; a second, on another fighter, sets the
 *   first against them, and on the same one lets go, as Escape does. With a
 *   mouse or a pen the same pairing is made by dragging from one fighter to
 *   another. Either way the hidden form `#expedition-pair-form` is what is
 *   sent, like any other action. An arrow is drawn from each attacker's card
 *   to its target's, from the list of pairings the server drew under the
 *   cards (`.expedition-exchange`): the arrows show nothing that list does
 *   not say, and are not drawn where the stylesheet hides them (a phone).
 *
 * postJson, uiConfirm, filledWords and elementByFocusKey come from api.js, which base.html
 * loads in <head>; under Jest it is required here so the globals exist.
 * initAutosave is autosave.js's, which the page loads before this file.
 */
if (typeof module !== 'undefined' && module.exports) {
  require('./api.js');
}

(function (root) {
  const DASHBOARD_ID = 'expedition-dashboard';
  const ACTION_FORM = 'form[data-expedition-action]';
  /** The form that takes a party for an expedition that has none. */
  const CHOOSE_PARTY = 'form[data-expedition-choose-party]';
  const PANEL = '[data-expedition-panel]';
  const ERROR_SCOPE = '[data-expedition-error-scope]';
  const ERROR = '[data-expedition-error]';
  const ERROR_TEXT = '[data-expedition-error-text]';
  const ERROR_DISMISS = '[data-expedition-error-dismiss]';
  /** Where a press's outcome is shown, by the name the answer gives it. */
  const OUTCOME_ATTRIBUTE = 'data-expedition-outcome';
  const OUTCOME = `[${OUTCOME_ATTRIBUTE}]`;
  const OUTCOME_TEXT = '[data-expedition-outcome-text]';
  const OUTCOME_DISMISS = '[data-expedition-outcome-dismiss]';
  const STATUS = '[data-expedition-status]';
  const DETAILS = 'details[data-expedition-details]';
  /** A card a panel lists: a party member's, or a monster's. Its value
   *  names it across a redraw ("member-7", "figure-12"). */
  const CARD = '[data-expedition-card]';
  /** A box whose value the reader may have typed and not yet sent. It has a
   *  focus key, which names it across a redraw. */
  const TYPED = 'input[data-focus-key], select[data-focus-key], textarea[data-focus-key]';
  const SHEET_CONTROL = '[data-expedition-sheet]';
  /** A searchable picker and its search box (picker.js). */
  const PICKER = '[data-picker]';
  const PICKER_SEARCH = '[data-picker-search]';
  /** The autosave field that holds the expedition's name. */
  const NAME_FIELD = 'name';
  /** Each place on the page that shows the name, and the breadcrumb's. */
  const NAME_PLACES = '[data-expedition-name]';
  const BREADCRUMB_HERE = '.breadcrumb [aria-current="page"]';
  /** A self-saving box (autosave.js) and what names its field. */
  const SAVED_BOX = '.autosave';
  const SAVED_FIELD = '[data-field]';
  /** What the edit panel fires on the document when a member's sheet was
   *  saved (expedition-edit-panel.js reads it from the api below). */
  const CHARACTER_SAVED_EVENT = 'expedition:character-saved';
  /** What paint fires on the document once a change's answer is drawn and
   *  what was typed is put back (expedition-combat.js reads it from the api
   *  below, to work out again what a box's value decides). */
  const PAINTED_EVENT = 'expedition:painted';
  /** A member's card and the address it is drawn again from. */
  const REPAINTED_CARD = '[data-expedition-repaint]';
  const DRAWER_ID = 'expedition-sheet-drawer';
  const DRAWER_BODY = '[data-expedition-drawer-body]';
  const DRAWER_CLOSE = '[data-expedition-drawer-close]';
  /** What Tab moves between. A hidden input is a value a form carries,
   *  not a control. */
  const FOCUSABLE = [
    'a[href]', 'button:not([disabled])', 'input:not([disabled]):not([type="hidden"])',
    'select:not([disabled])', 'textarea:not([disabled])', 'summary',
    '[tabindex]:not([tabindex="-1"])',
  ].join(', ');

  function dashboard() {
    return root.document.getElementById(DASHBOARD_ID);
  }

  /* The days panel's controls (#490). No control is on unless pressing it is
   * a valid choice, and one that is off says why in the line its
   * aria-describedby names. The server draws each control so; these work the
   * count's "Set" and "Set terrain" out again as the box is typed in or the
   * list chosen from, from the reasons the form carries (expeditions/days.py
   * days_controls). Kept to themselves so a change elsewhere in this file
   * does not meet them. */
  const DAYS_COUNT_FORM = 'form[data-expedition-days-count]';
  const DAYS_TERRAIN_FORM = 'form[data-expedition-days-terrain]';
  const DAYS_SWITCHED_FORMS = `${DAYS_COUNT_FORM}, ${DAYS_TERRAIN_FORM}`;
  /** A count as the box must hold it to be set: digits and nothing else. */
  const WHOLE_COUNT = /^[0-9]+$/;

  /**
   * The first of `reasons` that says something, so a control whose form
   * carries no words for why it is off is still off, never on for want of a
   * reason: failing those, the page's own line for a control off without
   * one (data-off-without-reason on the dashboard), and a blank one only
   * when even that is missing.
   * @param {...(string|undefined)} reasons
   * @returns {string}
   */
  function closedFor(...reasons) {
    const page = dashboard();
    const fallback = page ? page.dataset.offWithoutReason : '';
    return reasons.find((reason) => reason) || fallback || ' ';
  }

  /**
   * Why the count's "Set" is off for what its box holds, or '' while it may
   * be pressed: a count the box takes (a whole number, no more than its
   * most), other than the count, no higher one on an expedition with no
   * terrain (the terrain the form shows, which the server holds the press
   * to, is empty), and, where days added are checked, no more above the
   * count than may each be checked at once. A box with no most, or a form
   * missing the count or the terrain it shows, or carrying one that is not
   * a whole number, is off: the page cannot tell.
   * @param {HTMLFormElement} form
   * @returns {string}
   */
  function whyCountIsOff(form) {
    const box = form.querySelector('input[name="days"]');
    const seenDays = form.querySelector('input[name="seen_days"]');
    const seenTerrain = form.querySelector('input[name="seen_terrain"]');
    if (!box || !seenDays || !seenTerrain || !WHOLE_COUNT.test(box.max)
        || !WHOLE_COUNT.test(seenDays.value)) {
      return closedFor();
    }
    const typed = box.value.trim();
    if (!WHOLE_COUNT.test(typed) || Number(typed) > Number(box.max)) {
      return closedFor(form.dataset.whyInvalid);
    }
    const count = Number(typed);
    const shown = Number(seenDays.value);
    if (count === shown) return closedFor(form.dataset.whySame);
    if (count > shown && !seenTerrain.value) {
      return closedFor(form.dataset.whyNoTerrain);
    }
    // No data-most-added means days added here are not checked, so any
    // count may be set at once: no such check, by design (days.py).
    if (form.dataset.mostAdded && count - shown > Number(form.dataset.mostAdded)) {
      return closedFor(form.dataset.whyTooMany);
    }
    return '';
  }

  /**
   * Why "Set terrain" is off for what its list shows, or '' while it may be
   * pressed: a terrain, and not the one set. A form missing its list or the
   * terrain it shows is off: the page cannot tell.
   * @param {HTMLFormElement} form
   * @returns {string}
   */
  function whyTerrainIsOff(form) {
    const list = form.querySelector('select[name="terrain"]');
    const seenTerrain = form.querySelector('input[name="seen_terrain"]');
    if (!list || !seenTerrain) return closedFor();
    const chosen = list.value;
    if (!chosen) return closedFor(form.dataset.whyChoose);
    if (chosen === seenTerrain.value) {
      return closedFor(form.dataset.whySame);
    }
    return '';
  }

  /**
   * Switch a form's button by what `reasonOf` says of it. A form the page
   * cannot read (`reasonOf` throws) is switched off with the page's line and
   * the fault logged, so one broken form neither switches on nor stops the
   * rest of the page's controls being worked out.
   * @param {HTMLFormElement} form
   * @param {function(HTMLFormElement): string} reasonOf
   */
  function switchByReason(form, reasonOf) {
    let why;
    try {
      why = reasonOf(form);
    } catch (error) {
      root.console.error(error);
      why = closedFor();
    }
    switchControl(form, why);
  }

  /**
   * Switch a form's button off with its reason beside it, or on with the
   * reason put away. The days panel's forms and the encounters panel's adds
   * both use it.
   * @param {HTMLFormElement} form
   * @param {string} why
   */
  function switchControl(form, why) {
    const button = form.querySelector('button[type="submit"]');
    if (!button) return;
    button.disabled = Boolean(why);
    const line = root.document.getElementById(button.getAttribute('aria-describedby'));
    if (!line) return;
    line.textContent = why;
    line.hidden = !why;
  }

  /**
   * Work out again whether one of the days panel's forms may be sent.
   * @param {HTMLFormElement} form
   */
  function refreshDaysForm(form) {
    switchByReason(form, form.matches(DAYS_COUNT_FORM) ? whyCountIsOff : whyTerrainIsOff);
  }

  /**
   * Work out again every one of the days panel's forms inside `scope`: when
   * the page is drawn, and when a panel is drawn again with what was typed
   * put back in its box.
   * @param {ParentNode} scope
   */
  function refreshDaysControls(scope) {
    scope.querySelectorAll(DAYS_SWITCHED_FORMS).forEach(refreshDaysForm);
  }

  /**
   * A box typed in or a list chosen from: its form's button follows it.
   * @param {Event} event
   */
  function onDaysControlChanged(event) {
    const target = event.target instanceof root.Element ? event.target : null;
    const form = target ? target.closest(DAYS_SWITCHED_FORMS) : null;
    if (form) refreshDaysForm(form);
  }

  /* The encounters panel's adds by hand (#490, #493), under the same rule:
   * each Add is on only while its form names something the panel can add,
   * and a count it takes. The server draws them so; these work each out again
   * as its boxes are typed in, from what the form carries
   * (_encounters_panel.html): the server's own refusals, the names and slugs
   * of the bestiary's beasts, the kinds and difficulties it has a beast for,
   * and the address of the check that asks whether a person can be built.
   * What the page cannot read (a count box's limit missing or not a whole
   * number, a name box it has no way to check) leaves the Add off. */
  const ENCOUNTER_ADD_FORM = 'form[data-expedition-add]';
  /** How long the person box waits after a key before it asks the server. */
  const PERSON_CHECK_DELAY_MS = 250;
  /** The server's answer for each person asked about: its refusal, or ''. */
  const personAnswers = new Map();
  /** The persons whose check got no answer the page could read. */
  const personChecksFailed = new Set();
  /** The check waiting for the typing to stop, if one is. */
  let personCheckTimer = null;

  /**
   * A person as the server reads what is written: its runs of space made one.
   * @param {string} written
   * @returns {string}
   */
  function personAsked(written) {
    return written.trim().split(/\s+/).join(' ');
  }

  /**
   * Whether a name is one of the beasts the box suggests: by its name in any
   * case, or by its slug as written, as the server takes either.
   * @param {HTMLInputElement} named
   * @param {string} written
   * @returns {boolean}
   */
  function isKnownBeast(named, written) {
    const asked = written.toLowerCase();
    return Array.from(named.list.options).some((option) => (
      option.value.toLowerCase() === asked || option.dataset.slug === written
    ));
  }

  /**
   * Why a person's Add is off for who is written, or '' once the server has
   * said it can build them: off with the server's refusal, off while the
   * answer is awaited, and off, saying a request failed, when the check got
   * no answer.
   * @param {HTMLFormElement} form
   * @param {string} written
   * @returns {string}
   */
  function whyPersonIsOff(form, written) {
    const asked = personAsked(written);
    if (personAnswers.has(asked)) return personAnswers.get(asked);
    if (personChecksFailed.has(asked)) return closedFor(requestFailedWords());
    return closedFor(form.dataset.whyChecking);
  }

  /**
   * The kinds and difficulties the bestiary has a beast for, as the form
   * carries them, or null when they cannot be read.
   * @param {HTMLFormElement} form
   * @returns {Array<Array<string>>|null}
   */
  function picksOf(form) {
    try {
      const picks = JSON.parse(form.dataset.randomPicks);
      return Array.isArray(picks) ? picks : null;
    } catch (error) {
      return null;
    }
  }

  /**
   * Why "Add at random" is off for the kind and difficulty picked, or '':
   * off for a pair no beast is, and off, saying so, when the page cannot
   * read which pairs some beast is.
   * @param {HTMLFormElement} form
   * @returns {string}
   */
  function whyPickIsOff(form) {
    const picks = picksOf(form);
    if (!picks) return closedFor(form.dataset.whyUnreadable);
    const kind = form.elements.category ? form.elements.category.value : '';
    const difficulty = form.elements.difficulty ? form.elements.difficulty.value : '';
    const found = picks.some((pick) => pick[0] === kind && pick[1] === difficulty);
    return found ? '' : closedFor(form.dataset.whyNoBeast);
  }

  /**
   * Why an Add is off for what its boxes hold, or '' while it may be
   * pressed: something written in its name box, where it has one; a name
   * from the box's own list, where the form asks for one; a person the
   * server says it can build, where the form checks; a kind and a
   * difficulty some beast is both, where the form picks at random; and a
   * whole count within the box's limits. A name box the page has no way to
   * check, and a count box with either limit missing or not a whole number,
   * are off: the page cannot tell, and a control is never on for want of a
   * check.
   * @param {HTMLFormElement} form
   * @returns {string}
   */
  function whyAddIsOff(form) {
    const named = form.querySelector('input[data-expedition-add-name]');
    if (named) {
      const written = named.value.trim();
      if (!written) return closedFor(form.dataset.whyEmpty);
      if (form.dataset.listOnly !== undefined) {
        if (!(named.list && isKnownBeast(named, written))) {
          return closedFor((form.dataset.whyUnknown || '').replace('{name}', written));
        }
      } else if (form.dataset.personCheck) {
        const why = whyPersonIsOff(form, written);
        if (why) return why;
      } else {
        // A name box the page knows no way to check: off, never on.
        return closedFor();
      }
    }
    // No data-random-picks means the form picks nothing at random: no such
    // check, by design. (data-person-check, read above, is the same for a
    // form that adds no person.)
    if (form.dataset.randomPicks !== undefined) {
      const why = whyPickIsOff(form);
      if (why) return why;
    }
    const box = form.querySelector('input[name="count"]');
    if (!box || !WHOLE_COUNT.test(box.min) || !WHOLE_COUNT.test(box.max)) return closedFor();
    const typed = box.value.trim();
    const count = Number(typed);
    if (!WHOLE_COUNT.test(typed) || count < Number(box.min) || count > Number(box.max)) {
      return closedFor(form.dataset.whyCount);
    }
    return '';
  }

  /** Work out again the person's Add on the page as it is now drawn. */
  function refreshPersonAdd() {
    const page = dashboard();
    const form = page ? page.querySelector('form[data-person-check]') : null;
    if (form) switchByReason(form, whyAddIsOff);
  }

  /**
   * Ask the server whether it can build a person, and keep its answer. The
   * answer is kept for the person asked about, so one that comes back after
   * the box has changed switches nothing but that person's Add.
   * @param {string} address - the check's address
   * @param {string} asked - the person, as the server reads it
   */
  async function checkPerson(address, asked) {
    personChecksFailed.delete(asked);
    try {
      const query = new URLSearchParams({ person: asked });
      const response = await fetch(`${address}?${query}`, {
        credentials: 'same-origin',
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) throw new Error(response.statusText);
      const answer = await response.json();
      if (typeof answer.refusal !== 'string') throw new Error('no refusal in the answer');
      personAnswers.set(asked, answer.refusal);
    } catch (error) {
      personChecksFailed.add(asked);
    }
    refreshPersonAdd();
  }

  /**
   * Ask about who is written in a person's box once the typing stops, unless
   * the server has already answered for them.
   * @param {HTMLFormElement} form
   */
  function schedulePersonCheck(form) {
    root.clearTimeout(personCheckTimer);
    personCheckTimer = null;
    const named = form.querySelector('input[data-expedition-add-name]');
    const asked = named ? personAsked(named.value) : '';
    if (!asked || personAnswers.has(asked)) return;
    const address = form.dataset.personCheck;
    personCheckTimer = root.setTimeout(() => {
      personCheckTimer = null;
      checkPerson(address, asked);
    }, PERSON_CHECK_DELAY_MS);
  }

  /**
   * Work out again every Add of the encounters panel inside `scope`: when
   * the page is drawn, and when the panel is drawn again.
   * @param {ParentNode} scope
   */
  function refreshEncounterAdds(scope) {
    scope.querySelectorAll(ENCOUNTER_ADD_FORM).forEach((form) => {
      switchByReason(form, whyAddIsOff);
      if (form.dataset.personCheck) schedulePersonCheck(form);
    });
  }

  /**
   * A box of an Add typed in: its button follows it.
   * @param {Event} event
   */
  function onEncounterAddChanged(event) {
    const target = event.target instanceof root.Element ? event.target : null;
    const form = target ? target.closest(ENCOUNTER_ADD_FORM) : null;
    if (!form) return;
    switchByReason(form, whyAddIsOff);
    if (form.dataset.personCheck) schedulePersonCheck(form);
  }

  /** What the page says when a request got no answer it could read. */
  function requestFailedWords() {
    const page = dashboard();
    return page ? page.dataset.requestFailed || '' : '';
  }

  /**
   * A form's fields as the JSON body its endpoint reads. The forms carry no
   * token field: postJson sends the page's token in the request's header.
   * @param {HTMLFormElement} form
   * @returns {object}
   */
  function bodyOf(form) {
    const body = {};
    new FormData(form).forEach((value, name) => {
      body[name] = value;
    });
    return body;
  }

  /**
   * The refusal element of the scope a control sits in: its card, its part
   * of the panel, or the panel. A scope's own element is the first one that
   * belongs to no scope nested inside it.
   * @param {Element} control
   * @returns {HTMLElement|null}
   */
  function errorElementFor(control) {
    let scope = control.closest(ERROR_SCOPE);
    while (scope) {
      const within = scope;
      const own = Array.from(within.querySelectorAll(ERROR))
        .find((element) => element.closest(ERROR_SCOPE) === within);
      if (own) return own;
      scope = within.parentElement ? within.parentElement.closest(ERROR_SCOPE) : null;
    }
    const page = dashboard();
    return page ? page.querySelector(ERROR) : null;
  }

  /**
   * Write a refusal where the control that was refused is, and bring it into
   * view. It stays until its button puts it away or its panel is drawn again.
   * What an earlier press of the panel did is put away, so the refusal is not
   * read beside an outcome it has overtaken.
   * @param {Element} control - The form or button the refusal answers.
   * @param {string} message
   */
  function showError(control, message) {
    const element = errorElementFor(control);
    if (!element) return;
    const text = element.querySelector(ERROR_TEXT) || element;
    text.textContent = message;
    element.hidden = false;
    const panel = element.closest(PANEL);
    if (panel) panel.querySelectorAll(OUTCOME).forEach(hideOutcome);
    if (element.scrollIntoView) element.scrollIntoView({ block: 'nearest' });
  }

  /**
   * Put a refusal away, and leave the focus on the card it was on.
   * @param {Element} button - The refusal's own dismiss button.
   */
  function dismissError(button) {
    const element = button.closest(ERROR);
    if (!element) return;
    const text = element.querySelector(ERROR_TEXT);
    if (text) text.textContent = '';
    element.hidden = true;
    const scope = element.closest(ERROR_SCOPE);
    const next = scope ? firstFocusable(scope) : null;
    if (next) next.focus();
  }

  /**
   * Show what a press did, each line in the element its name names, where
   * it stays until its button puts it away or its panel is drawn again.
   * @param {HTMLElement} page
   * @param {Object<string, string>} [outcomes] - Lines by element name.
   */
  function showOutcomes(page, outcomes) {
    Object.entries(outcomes || {}).forEach(([name, line]) => {
      const element = Array.from(page.querySelectorAll(OUTCOME))
        .find((candidate) => candidate.getAttribute(OUTCOME_ATTRIBUTE) === name);
      if (!element) return;
      element.querySelector(OUTCOME_TEXT).textContent = line;
      element.hidden = false;
    });
  }

  /**
   * Hide an outcome and empty it.
   * @param {Element} element - A ``data-expedition-outcome`` element.
   */
  function hideOutcome(element) {
    element.querySelector(OUTCOME_TEXT).textContent = '';
    element.hidden = true;
  }

  /**
   * Put an outcome away, and leave the focus on the panel's first control.
   * @param {Element} button - The outcome's own dismiss button.
   */
  function dismissOutcome(button) {
    const element = button.closest(OUTCOME);
    if (!element) return;
    hideOutcome(element);
    const panel = element.closest(PANEL);
    const next = panel ? firstFocusable(panel) : null;
    if (next) next.focus();
  }

  /** The first control in ``scope`` a reader can reach and see. */
  function firstFocusable(scope) {
    return Array.from(scope.querySelectorAll(FOCUSABLE))
      .find((element) => !element.closest('[hidden]')) || null;
  }

  /**
   * Where the focus was, in the terms a panel drawn again can answer: the
   * control's own key, the member whose card it was on and the members beside
   * that one, whether it was in the search, and the key of the first
   * control of the form it was in.
   * @returns {{key: string, member: string, neighbours: string[], inSearch: boolean, formStart: string}}
   */
  function focusBeforePaint() {
    const focused = root.document.activeElement;
    const within = focused && focused.closest ? focused : null;
    const card = within ? within.closest(CARD) : null;
    const form = within ? within.closest('form') : null;
    const start = form ? firstFocusable(form) : null;
    const neighbours = [];
    if (card) {
      [card.nextElementSibling, card.previousElementSibling].forEach((beside) => {
        if (beside && beside.matches(CARD)) neighbours.push(beside.dataset.expeditionCard);
      });
    }
    const panel = within ? within.closest(PANEL) : null;
    return {
      element: within,
      key: within && within.dataset ? within.dataset.focusKey || '' : '',
      card: card ? card.dataset.expeditionCard : '',
      neighbours,
      inSearch: Boolean(within && within.closest(PICKER)),
      panel: panel ? panel.dataset.expeditionPanel : '',
      formStart: start && start.dataset ? start.dataset.focusKey || '' : '',
    };
  }

  /**
   * Give the focus back after a panel was drawn again: the same control; or
   * the card it was on (a member's, a monster's); or, that card gone, the one
   * that was beside it; or its own panel's search box, where a result was
   * added from; or, with none of those left, that panel itself. A control that came back switched off (a day more, at
   * the most the count holds) cannot hold the focus, so the first control of
   * its own form takes it (an Add, its name box emptied for the next), and
   * where that is the control itself, the first control of its panel. A focus that was nowhere in a panel that was drawn again is still
   * where it was, and is left alone.
   * @param {HTMLElement} page
   * @param {ReturnType<typeof focusBeforePaint>} before
   */
  function restoreFocus(page, before) {
    if (before.element && before.element.isConnected) return;
    const card = (name) => page.querySelector(`[data-expedition-card="${name}"]`);
    const usable = (element) => (element && !element.disabled ? element : null);
    const drawn = before.panel
      ? page.querySelector(`[data-expedition-panel="${before.panel}"]`)
      : null;
    const fromACard = before.inSearch || before.card;
    const candidates = [
      () => usable(before.key ? elementByFocusKey(page, before.key) : null),
      () => usable(before.formStart ? elementByFocusKey(page, before.formStart) : null),
      () => (before.card && card(before.card) ? firstFocusable(card(before.card)) : null),
      () => before.neighbours.map(card).filter(Boolean).map(firstFocusable).find(Boolean) || null,
      () => (fromACard && drawn ? drawn.querySelector(PICKER_SEARCH) : null),
      () => (fromACard ? drawn : null),
      () => (drawn ? firstFocusable(drawn) || drawn : null),
    ];
    for (const find of candidates) {
      const target = find();
      if (target) {
        target.focus();
        return;
      }
    }
  }

  /**
   * Put each re-rendered panel in place, wire what it holds, open what was
   * open, give the keyboard focus back and say what the change did.
   * @param {Object<string, string>} panels - Markup by panel name.
   * @param {string} [said] - The log line the change wrote.
   */
  function paintPanels(panels, said) {
    paint({ panels, said });
  }

  /**
   * What a box holds as the server drew it: for a list, the choice drawn
   * chosen (or its first); for any other box, its drawn value.
   * @param {HTMLInputElement|HTMLSelectElement|HTMLTextAreaElement} control
   * @returns {string}
   */
  function drawnValue(control) {
    if (control.tagName !== 'SELECT') return control.defaultValue;
    const options = Array.from(control.options);
    const chosen = options.find((option) => option.defaultSelected) || options[0];
    return chosen ? chosen.value : '';
  }

  /**
   * What the reader has typed and not sent: each named box whose value is no
   * longer the one the server drew. The form just sent is left out, since
   * its answer is what is about to be drawn.
   * @param {HTMLElement} page
   * @param {HTMLFormElement} [sent]
   * @returns {Map<string, string>} Each such box's value, by its focus key.
   */
  function typedAndNotSent(page, sent) {
    const typed = new Map();
    page.querySelectorAll(TYPED).forEach((control) => {
      if (sent && sent.contains(control)) return;
      if (control.value !== drawnValue(control)) typed.set(control.dataset.focusKey, control.value);
    });
    return typed;
  }

  /**
   * Draw a change's answer: each panel it carries and each card, in place.
   * Then leave everything else as the reader had it: each disclosure open or
   * shut, what was typed and not sent still in its box, the keyboard focus
   * where it was; and say what the change did.
   *
   * An answer carries only what the change touched (its panel and the log,
   * or one card and the log), so most of what is being typed is never drawn
   * over at all. What is typed inside a panel that is drawn again (a figure
   * on one card when another member is removed) is put back afterwards.
   *
   * @param {{panels?: Object<string, string>, cards?: Object<string, string>,
   *     said?: string, outcomes?: Object<string, string>}} answer - Markup by
   *     panel name and by card name, the line the change wrote, and lines to
   *     show by the name of the element each goes in.
   * @param {HTMLFormElement} [sent] - The form whose answer this is.
   */
  function paint(answer, sent) {
    const page = dashboard();
    if (!page) return;
    const before = focusBeforePaint();
    // Each disclosure as the reader left it: some are drawn open (an
    // encounter) and some shut (a card's controls), so both are kept.
    const left = new Map(Array.from(page.querySelectorAll(DETAILS))
      .map((details) => [details.dataset.expeditionDetails, details.open]));
    const typed = typedAndNotSent(page, sent);
    const drawn = [];
    Object.entries(answer.panels || {}).forEach(([name, markup]) => {
      const element = page.querySelector(`[data-expedition-panel="${name}"]`);
      if (!element) return;
      element.innerHTML = markup;
      drawn.push(element);
    });
    Object.entries(answer.cards || {}).forEach(([name, markup]) => {
      const card = page.querySelector(`[data-expedition-card="${name}"]`);
      if (!card) return;
      card.outerHTML = markup;
      const again = page.querySelector(`[data-expedition-card="${name}"]`);
      if (again) drawn.push(again);
    });
    drawn.forEach((element) => {
      if (root.picker) root.picker.initPickers(element);
      if (root.applyLocalTimes) root.applyLocalTimes(element);
    });
    page.querySelectorAll(DETAILS).forEach((details) => {
      const name = details.dataset.expeditionDetails;
      if (left.has(name)) details.open = left.get(name);
    });
    typed.forEach((value, key) => {
      const control = elementByFocusKey(page, key);
      if (control && !control.disabled && !(sent && sent.contains(control))) control.value = value;
    });
    refreshDaysControls(page);
    refreshEncounterAdds(page);
    restoreFocus(page, before);
    markPicked(page);
    drawArrows(page);
    showOutcomes(page, answer.outcomes);
    say(page, answer.said);
    root.document.dispatchEvent(new root.CustomEvent(PAINTED_EVENT));
  }

  /**
   * Say what a change did, in the page's live status. The line is emptied
   * first and written a moment later, so a change that says the same words
   * as the one before it (the same pools set twice) is still heard: a live
   * region announces what changes, and the same text set again is no change.
   * @param {HTMLElement} page
   * @param {string} [said] - The log line the change wrote.
   */
  function say(page, said) {
    const status = page.querySelector(STATUS);
    if (!status || !said) return;
    status.textContent = '';
    root.setTimeout(() => { status.textContent = said; }, 0);
  }

  /**
   * Post an action form and show what the server answered.
   * @param {HTMLFormElement} form
   * @returns {Promise<boolean>} Whether the change was recorded.
   */
  async function submitAction(form) {
    if (form.dataset.expeditionPending === 'yes') return false;
    const question = form.dataset.expeditionConfirm;
    if (question) {
      const confirmed = await uiConfirm(question, {
        confirmLabel: form.dataset.expeditionConfirmLabel || undefined,
        anchor: form,
      });
      if (!confirmed) return false;
      // The question took the focus; the answer finds it back on the form's
      // own button, so the panel drawn next knows which card it was on.
      const pressed = form.querySelector('button[type="submit"]');
      if (pressed) pressed.focus();
    }
    form.dataset.expeditionPending = 'yes';
    let answer;
    try {
      answer = await postJson(form.action, bodyOf(form));
    } catch (error) {
      showError(form, requestFailedWords());
      return false;
    } finally {
      delete form.dataset.expeditionPending;
    }
    if (!answer.ok || answer.data.success !== true) {
      const message = answer.data.error || requestFailedWords();
      if (!answer.ok && answer.data.panels) {
        // A refusal that carries the record as it now stands (a count gone
        // stale): the panels are drawn again from it, and the refusal is
        // said on the panel the form was on, which is drawn anew.
        const panel = form.closest(PANEL);
        const name = panel ? panel.dataset.expeditionPanel : null;
        paint({ panels: answer.data.panels }, form);
        const page = dashboard();
        const again = name && page
          ? page.querySelector(`[data-expedition-panel="${name}"]`)
          : null;
        showError(again || form, message);
      } else {
        showError(form, message);
      }
      return false;
    }
    paint(answer.data, form);
    return true;
  }

  function drawer() {
    return root.document.getElementById(DRAWER_ID);
  }

  /** What each self-saving box held as the server drew it or last stored
   *  it, by field: the text its next save says it started from. */
  const startedFrom = {};

  /** The key of the control whose sheet the drawer shows, for the way back. */
  let sheetOpener = null;
  /** What was made inert while the drawer covers the screen. */
  let madeInert = [];
  /** Whether the open drawer covers the screen, so the keyboard stays in it. */
  let drawerCovers = false;

  /** Whether the drawer takes the whole width of the screen, as on a phone. */
  function drawerCoversThePage(panel) {
    const width = panel.getBoundingClientRect().width;
    return width > 0 && width >= root.document.documentElement.clientWidth;
  }

  /**
   * Make everything but the drawer inert: every sibling of the drawer and of
   * each of its ancestors, up to the body.
   * @param {HTMLElement} panel - The drawer.
   */
  function makeTheRestInert(panel) {
    let node = panel;
    while (node && node !== root.document.body) {
      Array.from(node.parentElement ? node.parentElement.children : []).forEach((sibling) => {
        if (sibling !== node && !sibling.inert) {
          sibling.inert = true;
          madeInert.push(sibling);
        }
      });
      node = node.parentElement;
    }
  }

  function releaseTheRest() {
    madeInert.forEach((element) => { element.inert = false; });
    madeInert = [];
    drawerCovers = false;
  }

  /**
   * Fetch a member's sheet and show it in the drawer.
   * @param {HTMLElement} control - The control carrying the sheet's address.
   * @returns {Promise<boolean>} Whether the sheet was shown.
   */
  async function openSheet(control) {
    const panel = drawer();
    if (!panel) return false;
    let markup;
    try {
      const response = await fetch(control.dataset.expeditionSheet, {
        credentials: 'same-origin',
      });
      if (!response.ok) throw new Error(response.statusText);
      markup = await response.text();
    } catch (error) {
      showError(control, requestFailedWords());
      return false;
    }
    const body = panel.querySelector(DRAWER_BODY);
    body.innerHTML = markup;
    panel.hidden = false;
    sheetOpener = control.dataset.focusKey || null;
    releaseTheRest();
    if (drawerCoversThePage(panel)) {
      drawerCovers = true;
      makeTheRestInert(panel);
    }
    panel.querySelector(DRAWER_CLOSE).focus();
    return true;
  }

  /** Close the drawer and give the focus back to the name that opened it. */
  function closeSheet() {
    const panel = drawer();
    if (!panel || panel.hidden) return;
    panel.hidden = true;
    panel.querySelector(DRAWER_BODY).innerHTML = '';
    releaseTheRest();
    const page = dashboard();
    const opener = sheetOpener && page ? elementByFocusKey(page, sheetOpener) : null;
    sheetOpener = null;
    if (opener) opener.focus();
  }

  /**
   * Keep Tab inside a drawer that covers the screen: past its last control
   * it comes round to its first, and back past the first to the last.
   * @param {KeyboardEvent} event
   * @param {HTMLElement} panel - The open drawer.
   */
  function keepTabInside(event, panel) {
    const stops = Array.from(panel.querySelectorAll(FOCUSABLE));
    if (!stops.length) return;
    const first = stops[0];
    const last = stops[stops.length - 1];
    const focused = root.document.activeElement;
    const outside = !panel.contains(focused);
    if (event.shiftKey && (focused === first || outside)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (focused === last || outside)) {
      event.preventDefault();
      first.focus();
    }
  }

  /** The open drawer's keys, heard wherever the focus is. */
  function onDocumentKeydown(event) {
    const panel = drawer();
    if (!panel || panel.hidden) {
      // With no drawer open, Escape lets go of an attacker chosen and not
      // yet set against anyone.
      const page = dashboard();
      if (event.key === 'Escape' && picked !== null && page) letGo(page);
      return;
    }
    if (event.key === 'Escape') {
      closeSheet();
    } else if (event.key === 'Tab' && drawerCovers) {
      // Beside the page the drawer leaves it in reach, so Tab goes where
      // the browser takes it; only a drawer over everything holds it.
      keepTabInside(event, panel);
    }
  }

  /** Members whose card is being fetched: true when another save came in
   *  meanwhile, so it is fetched once more after. */
  const repainting = new Map();

  /**
   * Draw a member's card and the combat panel again after the member's sheet
   * was saved in the edit panel, or left it. The address the card names is
   * told so (a post): a pairing holding dice with the member in it is marked
   * as changed under them, and the answer is the card and the panel.
   * @param {number} characterId
   * @returns {Promise<void>}
   */
  async function repaintMember(characterId) {
    if (repainting.has(characterId)) {
      repainting.set(characterId, true);
      return;
    }
    const page = dashboard();
    const cardOf = () => (page
      ? Array.from(page.querySelectorAll(REPAINTED_CARD))
        .find((card) => Number(card.dataset.characterId) === characterId) || null
      : null);
    repainting.set(characterId, false);
    try {
      let card = cardOf();
      while (card) {
        repainting.set(characterId, false);
        let answer;
        try {
          answer = await postJson(card.dataset.expeditionRepaint);
        } catch (error) {
          showError(card, requestFailedWords());
          return;
        }
        if (!answer.ok || answer.data.success !== true) {
          showError(card, answer.data.error || requestFailedWords());
          return;
        }
        paint(answer.data);
        card = repainting.get(characterId) ? cardOf() : null;
      }
    } finally {
      repainting.delete(characterId);
    }
  }

  /**
   * Write a saved name wherever the page shows it: each marked place, the
   * breadcrumb's last step and the title. Not api.js's paintNameChrome,
   * whose mark (`data-name-chrome`) a character's sheet in the drawer uses
   * for the character's own name.
   * @param {string} name - The name as the server stored it.
   */
  function paintName(name) {
    root.document.querySelectorAll(NAME_PLACES).forEach((element) => {
      element.textContent = name;
    });
    const step = root.document.querySelector(BREADCRUMB_HERE);
    if (step) step.textContent = name;
    root.document.title = name;
  }

  /**
   * What autosave.js calls when a box's value was stored.
   * @param {string} field - The field's name.
   * @param {string} value - What was typed.
   * @param {{value: string, said?: string, panels?: Object<string, string>}} data
   *     The server's answer: the stored value, and for a rename the log line
   *     it wrote and the log drawn again.
   */
  function onFieldSaved(field, value, data) {
    startedFrom[field] = data.value;
    if (field === NAME_FIELD) paintName(data.value);
    if (data.panels) paintPanels(data.panels, data.said);
  }

  /**
   * What a save of a self-saving box sends: the field, its new text, and the
   * text the box started from (`was`), so the server can refuse a page that
   * no longer shows what the record holds: another tab, or another Game
   * Master, has changed it since, and this page's old text with one change
   * must not be written over theirs.
   * @param {string} field
   * @param {string} value
   * @returns {{field: string, value: string, was: string}}
   */
  function fieldBody(field, value) {
    return { field, value, was: startedFrom[field] === undefined ? '' : startedFrom[field] };
  }

  /** Hand the page's self-saving boxes to autosave.js, if it has any. */
  function initFields(page) {
    const updateUrl = page.dataset.updateUrl;
    if (!updateUrl || typeof root.initAutosave !== 'function') return;
    page.querySelectorAll(SAVED_BOX).forEach((box) => {
      const holder = box.closest(SAVED_FIELD);
      if (holder) startedFrom[holder.dataset.field] = box.defaultValue;
    });
    root.initAutosave({ updateUrl, onSuccess: onFieldSaved, buildBody: fieldBody });
  }

  /**
   * Ask before a party is taken for an expedition that has none, naming the
   * party chosen in the list, and send the form only on a yes. One press
   * would tie the expedition to a real party, another group's perhaps, and
   * the dashboard has no way back from it.
   * @param {HTMLFormElement} form - The choose-a-party form.
   * @returns {Promise<boolean>} Whether the form was sent.
   */
  async function chooseParty(form) {
    const list = form.querySelector('select');
    const chosen = list && list.selectedOptions ? list.selectedOptions[0] : null;
    const party = chosen ? chosen.textContent.trim() : '';
    const confirmed = await uiConfirm(
      filledWords(form.dataset.expeditionConfirmSentence, { party }),
      { confirmLabel: form.dataset.expeditionConfirmLabel || undefined, anchor: form },
    );
    if (!confirmed) return false;
    // The form's own submit(), which sends it without asking again.
    root.HTMLFormElement.prototype.submit.call(form);
    return true;
  }

  // --- The combat panel: who is set against whom ---------------------------

  const PICK = '[data-expedition-pick]';
  const COMBAT = '[data-expedition-combat]';
  const FIGHTER = '[data-fighter]';
  const PAIR_FORM_ID = 'expedition-pair-form';
  const EXCHANGE = '.expedition-exchange[data-attacker][data-target]';
  const ARROWS = '[data-expedition-arrows]';
  const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';
  /** How far a press must travel before it is a drag and not a press. */
  const DRAG_THRESHOLD = 8;
  /** How far an arrow sits to the right of the straight line between two
   *  cards, so the arrow back the other way does not lie on top of it. */
  const ARROW_OFFSET = 6;
  /** How long and how wide an arrow's head is. */
  const ARROW_HEAD = { length: 10, width: 8 };

  /** The attacker chosen and not yet set against anyone, by reference. */
  let picked = null;
  /** Where a press on a fighter's name began, while it is held. */
  let dragFrom = null;

  /**
   * Show which fighter is the attacker chosen: its button pressed, every
   * other not.
   * @param {HTMLElement} page - The dashboard.
   */
  function markPicked(page) {
    page.querySelectorAll(PICK).forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.expeditionPick === picked));
    });
  }

  /** Let go of the attacker chosen. */
  function release(page) {
    picked = null;
    markPicked(page);
  }

  /**
   * Let go of the attacker chosen because the Game Master said to (Escape,
   * or a second press on the same fighter), and say so in the live status:
   * the button's pressed state alone tells nobody who cannot see it.
   * @param {HTMLElement} page - The dashboard.
   */
  function letGo(page) {
    const button = Array.from(page.querySelectorAll(PICK))
      .find((candidate) => candidate.dataset.expeditionPick === picked);
    release(page);
    const combat = button ? button.closest(COMBAT) : null;
    if (!button || !combat) return;
    say(page, filledWords(combat.dataset.letGoWords || '', { name: button.dataset.fighterName }));
  }

  /**
   * Set one fighter against another: fill the panel's hidden form and send
   * it as any action is sent.
   * @param {string} attacker - The attacker's reference.
   * @param {string} target - The target's.
   * @returns {Promise<boolean>} Whether the pairing was made.
   */
  function pair(attacker, target) {
    const form = root.document.getElementById(PAIR_FORM_ID);
    if (!form) return Promise.resolve(false);
    form.elements.attacker.value = attacker;
    form.elements.target.value = target;
    return submitAction(form);
  }

  /**
   * A press on a fighter's name: the first chooses an attacker, a second on
   * another fighter sets the first against them, and a second on the same
   * one lets go.
   * @param {HTMLElement} page - The dashboard.
   * @param {HTMLElement} button - The fighter's button.
   * @returns {Promise<boolean>} Whether a pairing was made.
   */
  function pick(page, button) {
    const ref = button.dataset.expeditionPick;
    if (picked === null) {
      picked = ref;
      markPicked(page);
      const combat = button.closest(COMBAT);
      say(page, filledWords(combat ? combat.dataset.pickedWords : '', { name: button.dataset.fighterName }));
      return Promise.resolve(false);
    }
    if (picked === ref) {
      letGo(page);
      return Promise.resolve(false);
    }
    const attacker = picked;
    release(page);
    return pair(attacker, ref);
  }

  /**
   * The end of a drag begun on a fighter's name: dropped on another
   * fighter's card, it sets the first against them. A press that hardly
   * moved is left to be the click it is.
   * @param {HTMLElement} page - The dashboard.
   * @param {{clientX: number, clientY: number}} event - Where it ended.
   * @returns {Promise<boolean>} Whether a pairing was made.
   */
  function endDrag(page, event) {
    const from = dragFrom;
    dragFrom = null;
    if (!from) return Promise.resolve(false);
    if (Math.hypot(event.clientX - from.x, event.clientY - from.y) < DRAG_THRESHOLD) {
      return Promise.resolve(false);
    }
    const under = root.document.elementFromPoint(event.clientX, event.clientY);
    const card = under ? under.closest(FIGHTER) : null;
    const target = card ? card.querySelector(PICK) : null;
    if (!target || target.dataset.expeditionPick === from.ref) return Promise.resolve(false);
    release(page);
    return pair(from.ref, target.dataset.expeditionPick);
  }

  /**
   * Where a line from a box's centre towards a point leaves the box.
   * @param {{left: number, top: number, width: number, height: number}} box
   * @param {{x: number, y: number}} towards
   * @returns {{x: number, y: number}}
   */
  function edgePoint(box, towards) {
    const centre = { x: box.left + box.width / 2, y: box.top + box.height / 2 };
    const across = towards.x - centre.x;
    const down = towards.y - centre.y;
    if (across === 0 && down === 0) return centre;
    const scale = Math.min(
      across === 0 ? Infinity : (box.width / 2) / Math.abs(across),
      down === 0 ? Infinity : (box.height / 2) / Math.abs(down),
    );
    return { x: centre.x + across * scale, y: centre.y + down * scale };
  }

  /**
   * The arrow from one card to another: from the edge of the first to the
   * edge of the second along the line between their centres, moved `offset`
   * to the right of that line as the arrow flies.
   * @param {{left: number, top: number, width: number, height: number}} from
   * @param {{left: number, top: number, width: number, height: number}} to
   * @param {number} [offset]
   * @returns {{x1: number, y1: number, x2: number, y2: number}}
   */
  function arrowGeometry(from, to, offset = 0) {
    const start = edgePoint(from, { x: to.left + to.width / 2, y: to.top + to.height / 2 });
    const end = edgePoint(to, { x: from.left + from.width / 2, y: from.top + from.height / 2 });
    const length = Math.hypot(end.x - start.x, end.y - start.y) || 1;
    // A quarter turn clockwise from the arrow's own direction, on a screen
    // whose y grows downwards.
    const right = { x: -(end.y - start.y) / length, y: (end.x - start.x) / length };
    return {
      x1: start.x + right.x * offset,
      y1: start.y + right.y * offset,
      x2: end.x + right.x * offset,
      y2: end.y + right.y * offset,
    };
  }

  /**
   * The three corners of an arrow's head, its point at the arrow's end.
   * @param {{x1: number, y1: number, x2: number, y2: number}} arrow
   * @returns {string} An SVG path.
   */
  function arrowHeadPath(arrow) {
    const length = Math.hypot(arrow.x2 - arrow.x1, arrow.y2 - arrow.y1) || 1;
    const along = { x: (arrow.x2 - arrow.x1) / length, y: (arrow.y2 - arrow.y1) / length };
    const back = { x: arrow.x2 - along.x * ARROW_HEAD.length, y: arrow.y2 - along.y * ARROW_HEAD.length };
    const half = ARROW_HEAD.width / 2;
    const one = { x: back.x - along.y * half, y: back.y + along.x * half };
    const other = { x: back.x + along.y * half, y: back.y - along.x * half };
    return `M ${arrow.x2} ${arrow.y2} L ${one.x} ${one.y} L ${other.x} ${other.y} Z`;
  }

  /**
   * Draw an arrow for each pairing the server listed, from the attacker's
   * card to the target's. Nothing is drawn where the stylesheet hides the
   * arrows, or for a pairing one of whose cards is not on the panel.
   * @param {HTMLElement} page - The dashboard.
   */
  function drawArrows(page) {
    const combat = page.querySelector(COMBAT);
    const drawing = combat ? combat.querySelector(ARROWS) : null;
    if (!drawing) return;
    while (drawing.firstChild) drawing.removeChild(drawing.firstChild);
    if (root.getComputedStyle(drawing).display === 'none') return;
    const frame = combat.getBoundingClientRect();
    const within = (element) => {
      const box = element.getBoundingClientRect();
      return { left: box.left - frame.left, top: box.top - frame.top, width: box.width, height: box.height };
    };
    page.querySelectorAll(EXCHANGE).forEach((exchange) => {
      const from = combat.querySelector(`[data-fighter="${exchange.dataset.attacker}"]`);
      const to = combat.querySelector(`[data-fighter="${exchange.dataset.target}"]`);
      if (!from || !to) return;
      const arrow = arrowGeometry(within(from), within(to), ARROW_OFFSET);
      const line = root.document.createElementNS(SVG_NAMESPACE, 'line');
      ['x1', 'y1', 'x2', 'y2'].forEach((name) => line.setAttribute(name, String(arrow[name])));
      line.setAttribute('data-arrow', exchange.dataset.pairingId || '');
      const head = root.document.createElementNS(SVG_NAMESPACE, 'path');
      head.setAttribute('d', arrowHeadPath(arrow));
      drawing.appendChild(line);
      drawing.appendChild(head);
    });
  }

  /** The combat panel's own listeners: the drag, and what moves the cards. */
  function initCombat(page) {
    page.addEventListener('pointerdown', (event) => {
      const target = event.target instanceof root.Element ? event.target : null;
      const button = target ? target.closest(PICK) : null;
      // A touch drag scrolls the page; a mouse's or a pen's sets a pairing.
      dragFrom = button && event.pointerType !== 'touch'
        ? { ref: button.dataset.expeditionPick, x: event.clientX, y: event.clientY }
        : null;
    });
    page.addEventListener('pointerup', (event) => { endDrag(page, event); });
    page.addEventListener('pointercancel', () => { dragFrom = null; });
    // A disclosure opened or shut moves the cards under it.
    page.addEventListener('toggle', () => drawArrows(page), true);
    root.addEventListener('resize', () => drawArrows(page));
    drawArrows(page);
  }

  function init() {
    const page = dashboard();
    if (!page) return;
    initFields(page);
    initCombat(page);
    refreshDaysControls(page);
    page.addEventListener('input', onDaysControlChanged);
    page.addEventListener('change', onDaysControlChanged);
    refreshEncounterAdds(page);
    page.addEventListener('input', onEncounterAddChanged);
    page.addEventListener('change', onEncounterAddChanged);
    page.addEventListener('submit', (event) => {
      const submitted = event.target instanceof root.HTMLFormElement ? event.target : null;
      if (submitted && submitted.matches(CHOOSE_PARTY)) {
        event.preventDefault();
        chooseParty(submitted);
        return;
      }
      const form = submitted ? submitted.closest(ACTION_FORM) : null;
      if (!form) return;
      event.preventDefault();
      submitAction(form);
    });
    page.addEventListener('click', (event) => {
      const target = event.target instanceof root.Element ? event.target : null;
      if (!target) return;
      const sheet = target.closest(SHEET_CONTROL);
      if (sheet) {
        event.preventDefault();
        openSheet(sheet);
        return;
      }
      const putAway = target.closest(OUTCOME_DISMISS);
      if (putAway) {
        dismissOutcome(putAway);
        return;
      }
      const dismiss = target.closest(ERROR_DISMISS);
      if (dismiss) {
        dismissError(dismiss);
        return;
      }
      const fighter = target.closest(PICK);
      if (fighter) {
        pick(page, fighter);
        return;
      }
      if (target.closest(DRAWER_CLOSE)) closeSheet();
    });
    root.document.addEventListener('keydown', onDocumentKeydown);
    root.document.addEventListener(CHARACTER_SAVED_EVENT, (event) => {
      const characterId = event.detail ? Number(event.detail.characterId) : NaN;
      if (Number.isInteger(characterId)) repaintMember(characterId);
    });
  }

  const api = {
    init, submitAction, chooseParty, paint, paintPanels, openSheet, closeSheet, bodyOf, showError,
    dismissError, showOutcomes, dismissOutcome, onDocumentKeydown, onFieldSaved, fieldBody, paintName,
    pick, pair, endDrag, drawArrows, arrowGeometry, arrowHeadPath, edgePoint,
    CHARACTER_SAVED_EVENT, PAINTED_EVENT, repaintMember,
    whyCountIsOff, whyTerrainIsOff, refreshDaysControls, whyAddIsOff, refreshEncounterAdds,
  };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  root.expedition = api;
  if (root.document) init();
}(typeof window !== 'undefined' ? window : globalThis));
