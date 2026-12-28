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
 *   only by the answer to its own form, or by one that draws it for another
 *   fighter, pair, roll or turn (`data-expedition-typed-for`).
 * - A panel drawn again leaves each disclosure as it was, open or shut
 *   (`data-expedition-details`), but for one a refusal is written in, which
 *   is opened so it is read, and gives the keyboard focus back: to the
 *   same control (`data-focus-key`) if it is still there; if not, to the row
 *   beside its own (`data-expedition-row`), the row itself and no control in
 *   it, or, the last of the rows gone, to what they name
 *   (`data-expedition-focus-after`); to
 *   the card it was on (`data-expedition-card`: a member's, a monster's), to the next
 *   card when that one is gone, or to its panel's search box a result was
 *   added from. What the change did, the log line it wrote
 *   (`said`), goes into the page's live status, so it is heard as well.
 * - Every answer is drawn as soon as it comes, so what stands under the
 *   pointer, or holds the keyboard's focus, may be another control by the
 *   second half of a double press. That half does nothing (onPress), whatever
 *   it lands on, the same control and no control at all included. A press
 *   elsewhere works at once, and so does a control marked
 *   `data-expedition-press-again`, pressed again. For a control marked
 *   `data-expedition-no-undo` (Next turn, End turn) the half second is counted
 *   from when an answer was last drawn as well, so that an answer slow to
 *   come cannot put it under a second press made for what stood there.
 * - Two answers may come in another order than the server read them in. What
 *   a panel shows is never drawn over with what was read before it
 *   (`read_at`).
 * - Each line that leads to the survival saves is put into the element of its
 *   place (`saves_waiting`, `data-expedition-saves-waiting="<place>"`).
 * - Every post says which survival saves the page is showing, and the live
 *   status says after the change's own line whose are new, in the server's
 *   words (`saves_due`).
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

 * postJson, uiConfirm, filledWords, elementByFocusKey and ESCAPE_KEY come from api.js, which base.html
 * loads in <head>; under Jest it is required here so the globals exist.
 * initAutosave and AUTOSAVE_FIELD are autosave.js's, which the page loads
 * before this file; under Jest it is required here for AUTOSAVE_FIELD (the
 * tests stand in for initAutosave themselves).
 */
if (typeof module !== 'undefined' && module.exports) {
  require('./api.js');
  require('./autosave.js');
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
  const STATUS = '[data-expedition-status]';
  const DETAILS = 'details[data-expedition-details]';
  /** A card a panel lists: a party member's, or a monster's. Its value
   *  names it across a redraw ("member-7", "figure-12"). */
  const CARD = '[data-expedition-card]';
  /** A box whose value the reader may have typed and not yet sent. It has a
   *  focus key, which names it across a redraw. */
  const TYPED = 'input[data-focus-key], select[data-focus-key], textarea[data-focus-key]';
  /** What the boxes inside it are typed for, where their keys do not say. */
  const TYPED_FOR = '[data-expedition-typed-for]';
  /** One of several like rows a press may take away (a roll of a set). Its
   *  value is its own focus key, and begins that of each control in it. */
  const ROW = '[data-expedition-row]';
  /** A control the keyboard is given back to, by its key. */
  const KEYED = '[data-focus-key]';
  /** Which roll a row is, where another may come to stand in its place. */
  const ROW_OF = 'data-expedition-row-of';
  /** What holds such rows, or the one roll the workbench asks for, and names the focus key of what the keyboard goes
   *  to once none is left. */
  const ROWS = '[data-expedition-focus-after]';
  /** How long after one press another is still the second half of a double
   *  press, in milliseconds: what desktop systems allow unless told otherwise. */
  const DOUBLE_PRESS_MS = 500;
  /** How far apart two presses may fall and still be of one place on the
   *  screen, in pixels: a finger's width, as the page's touch targets are. */
  const FINGER_PX = 44;
  /** Marks a control meant to be pressed again quickly. */
  const PRESS_AGAIN = 'data-expedition-press-again';
  /** Marks a control whose press cannot be undone (one that begins a turn),
   *  and which an answer may draw where another was pressed: for it a second
   *  press is counted from when the page last drew an answer, too. */
  const NO_UNDO = 'data-expedition-no-undo';
  /** Which survival saves the page is showing, as the server wrote it. */
  const SAVES_SHOWN = '[data-saves-shown]';
  /** A form that sends the fields of others with its own, as a list by the
   *  name it carries, and each of those, which stand beside it. */
  const GATHERS = 'data-expedition-gathers';
  const GATHERED = 'form[data-expedition-gathered]';
  /** The form each of whose controls sends it as it changes
   *  (expedition-combat.js), so that it has no button to send it by. */
  const SENDS_ITSELF = 'form[data-workbench-form]';
  /** What a press works. */
  const PRESSED = 'button, a[href], input, select, textarea, summary, label';
  /** What a press may have a second half after: whatever can change the page or
   *  move it, so a link and a fold as well as every button, whichever script
   *  hears it, and a choice that sends itself. Pressing any other field or
   *  list moves nothing. */
  const PRESSED_ONCE = 'button, input[type="submit"], input[type="button"], a[href], summary, '
    + `${SENDS_ITSELF} input[type="radio"]`;
  /** Where Enter or Space held down writes, over and over. */
  const WRITES_ENTER = 'textarea';
  const WRITES_SPACE = 'textarea, input:not([type="radio"], [type="checkbox"], [type="submit"], [type="button"])';
  const SHEET_CONTROL = '[data-expedition-sheet]';
  /** A searchable picker and its search box (picker.js). */
  const PICKER = '[data-picker]';
  const PICKER_SEARCH = '[data-picker-search]';
  /** The autosave field that holds the expedition's name. */
  const NAME_FIELD = 'name';
  /** Each place on the page that shows the name, and the breadcrumb's. */
  const NAME_PLACES = '[data-expedition-name]';
  const BREADCRUMB_HERE = '.breadcrumb [aria-current="page"]';
  /** A self-saving box (autosave.js). What names its field is autosave.js's
   *  AUTOSAVE_FIELD, read from the global object. */
  const SAVED_BOX = '.autosave';
  /** What the edit panel fires on the document when a member's sheet was
   *  saved (expedition-edit-panel.js reads it from the api below). */
  const CHARACTER_SAVED_EVENT = 'expedition:character-saved';
  /** A member's card and the address it is drawn again from. */
  const REPAINTED_CARD = '[data-expedition-repaint]';
  /** The sheet drawer's id (expedition-menu.js reads it from the api below,
   *  so Escape with the drawer open closes the drawer and not the menu). */
  const DRAWER_ID = 'expedition-sheet-drawer';
  const DRAWER_BODY = '[data-expedition-drawer-body]';
  const DRAWER_CLOSE = '[data-expedition-drawer-close]';
  /** Where a form says, beside its controls, that pressing it changed
   *  nothing (an answer marked `unchanged`). */
  const UNCHANGED = '[data-expedition-unchanged]';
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

  /* The initiative total set by hand (#553): its box holds the total of the
   * fighter its list shows, so what is typed is typed over what they have.
   * The server draws it so for the first of them; each option carries its
   * fighter's (_combat_panel.html). */
  const INITIATIVE_FIGHTER = 'select[data-expedition-initiative-fighter]';

  /**
   * Fill the total's box for the fighter chosen in its list; any other
   * control is let be. The total is written as the box's drawn value too, so
   * a redraw does not take it for something typed and put back a total the
   * fighter no longer has.
   * @param {Element} control
   */
  function fillInitiativeTotal(control) {
    if (!control.matches(INITIATIVE_FIGHTER)) return;
    const box = control.form.elements.namedItem('total');
    const [chosen] = control.selectedOptions;
    box.defaultValue = chosen.dataset.total;
    box.value = chosen.dataset.total;
  }

  /**
   * A list chosen from.
   * @param {Event} event
   */
  function onInitiativeFighterChanged(event) {
    if (event.target instanceof root.Element) fillInitiativeTotal(event.target);
  }

  /** What the page says when a request got no answer it could read. */
  function requestFailedWords() {
    const page = dashboard();
    return page ? page.dataset.requestFailed || '' : '';
  }

  /**
   * A form's fields as the JSON body its endpoint reads, with the fields of
   * each form it gathers as they stand now. The forms carry no token field:
   * postJson sends the page's token in the request's header.
   * @param {HTMLFormElement} form
   * @returns {object}
   */
  function bodyOf(form) {
    const body = {};
    new FormData(form).forEach((value, name) => {
      body[name] = value;
    });
    const gathered = form.getAttribute(GATHERS);
    if (gathered) {
      body[gathered] = Array.from(form.parentElement.querySelectorAll(GATHERED)).map(bodyOf);
    }
    return body;
  }

  /**
   * Post to one of the dashboard's addresses, saying which survival saves the
   * page is showing, so that the answer can say whose are new.
   * @param {string} address
   * @param {object} [body]
   */
  function send(address, body = {}) {
    const page = dashboard();
    const saves = page ? page.querySelector(SAVES_SHOWN) : null;
    return postJson(address, saves ? { ...body, saves_shown: saves.dataset.savesShown } : body);
  }

  /** The last press of any of PRESSED_ONCE: where on the screen, unless by the keyboard,
   *  when, and whether it may be pressed again quickly. */
  let lastPress = null;
  /** Whether the reader has typed, moved the focus or pressed elsewhere since:
   *  any key but Enter and Space, or the mouse. */
  let movedSince = false;
  /** The box whose label was pressed, until the browser's own click on it. */
  let labelled = null;

  /** When an answer was last drawn. */
  let lastDrawn = -Infinity;

  /** Whether a press at a time may still be one half of a double press with
   *  the last of any of PRESSED_ONCE, for a control marked NO_UNDO or any
   *  other. */
  function pressedLately(now = root.performance.now(), noUndo = false) {
    if (lastPress === null) return false;
    const since = noUndo ? Math.max(lastPress.at, lastDrawn) : lastPress.at;
    return now - since <= DOUBLE_PRESS_MS;
  }

  /**
   * Whether a press is the second half of a double one: at the same place on
   * the screen, or, by the keyboard, with nothing done between, wherever a
   * script has put the focus. A control meant to be pressed again is let
   * through after itself or its like, and not after any other.
   * @param {MouseEvent} event - A click by the keyboard has no `detail`.
   * @param {boolean} again - Whether what it came to may be pressed again.
   * @param {boolean} noUndo - Whether what it came to cannot be undone.
   */
  function isSecondHalf(event, again, noUndo) {
    if (!pressedLately(event.timeStamp, noUndo) || (again && lastPress.again)) return false;
    if (event.detail === 0) {
      return !movedSince && root.document.activeElement !== root.document.body;
    }
    return Math.hypot(event.clientX - lastPress.x, event.clientY - lastPress.y) <= FINGER_PX;
  }

  /**
   * Every press on the page, before anything else hears of it: stopped when it
   * is a double press's second half, and noted otherwise if it may have one.
   * The wait for quiet begins again with each one stopped. The mouse going
   * down is stopped too, since that alone moves the focus and opens a list.
   * On words or an empty part of the page it is stopped all the same: the page
   * may have moved under the pointer to show a question, and the focus would
   * leave it.
   * @param {MouseEvent} event
   */
  function onPress(event) {
    const control = event.target instanceof root.Element ? event.target.closest(PRESSED) : null;
    if (event.type === 'click' && control && labelled === control) {
      labelled = null;
      return;
    }
    const again = control !== null && control.hasAttribute(PRESS_AGAIN);
    const noUndo = control !== null && control.hasAttribute(NO_UNDO);
    if (isSecondHalf(event, again, noUndo)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      lastPress.at = event.timeStamp;
      return;
    }
    if (event.type !== 'click') {
      movedSince = true;
      return;
    }
    labelled = control && control.matches('label') ? control.control : null;
    const pressed = labelled || control;
    if (!pressed || !pressed.matches(PRESSED_ONCE)) return;
    const byPointer = event.detail !== 0;
    lastPress = {
      x: byPointer ? event.clientX : NaN,
      y: byPointer ? event.clientY : NaN,
      at: event.timeStamp,
      again,
    };
    movedSince = false;
  }

  /**
   * Enter or Space held down is one press, however long: what it repeats is
   * stopped, except where it writes.
   * @param {KeyboardEvent} event
   */
  function onHeldKey(event) {
    if (!event.repeat || !['Enter', ' '].includes(event.key)) return;
    const target = event.target instanceof root.Element ? event.target : null;
    if (target && target.matches(event.key === ' ' ? WRITES_SPACE : WRITES_ENTER)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }

  /** A key that is no press, or a character typed where the key says neither
   *  (a phone's keyboard, a space in a box). */
  function onReaderMoved(event) {
    if (event.type === 'keydown' ? !['Enter', ' '].includes(event.key) : event instanceof root.InputEvent) {
      movedSince = true;
    }
  }

  /**
   * What now stands for a control on the page: itself, or, its panel or card
   * drawn again since, the form with the same control in it, or else its
   * card, or else the page.
   * @param {Element} control
   * @returns {Element}
   */
  function standingFor(control) {
    if (control.isConnected) return control;
    const page = dashboard();
    const keyed = control.matches(KEYED) ? control : control.querySelector(KEYED);
    const again = page && keyed ? elementByFocusKey(page, keyed.dataset.focusKey) : null;
    if (again) return again.closest('form') || again;
    const card = control.closest(CARD);
    const drawn = page && card
      ? page.querySelector(`[data-expedition-card="${card.dataset.expeditionCard}"]`)
      : null;
    return drawn || page || control;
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
   * Write a refusal where the control that was refused is, as it now stands
   * on the page, and bring it into view. It stays until its button puts it away or its panel is drawn again.
   * @param {Element} control - The form or button the refusal answers.
   * @param {string} message
   */
  function showError(control, message) {
    const element = errorElementFor(standingFor(control));
    if (!element) return;
    const text = element.querySelector(ERROR_TEXT) || element;
    text.textContent = message;
    element.hidden = false;
    // Never written where it cannot be read: a fold it is in, shut while the
    // answer was awaited, is opened.
    for (let fold = element.closest('details'); fold; fold = fold.parentElement.closest('details')) {
      fold.open = true;
    }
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
    if (scope) (firstFocusable(scope) || scope).focus();
  }

  /** The first control in ``scope`` a reader can reach and see. */
  function firstFocusable(scope) {
    return Array.from(scope.querySelectorAll(FOCUSABLE))
      .find((element) => !element.closest('[hidden]')) || null;
  }

  /**
   * Where the focus was, in the terms a panel drawn again can answer: the
   * control's own key, the roll it stood in and which one that was, the keys of the rows after its own and then those
   * before, nearest first, what its rows name for when none is left, the member whose card it was on and the members beside
   * that one, whether it was in the search, and the key of the first
   * control of the form it was in.
   * @returns {{key: string, row: string, rowOf: string|null, rowKeys: string[], focusAfter: string, card: string,
   *     neighbours: string[], inSearch: boolean, panel: string, formStart: string}}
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
    const key = within && within.dataset ? within.dataset.focusKey || '' : '';
    const row = within ? within.closest(ROW) : null;
    const rows = within ? within.closest(ROWS) : null;
    return {
      element: within,
      key,
      row: row ? row.dataset.expeditionRow : '',
      rowOf: row ? row.getAttribute(ROW_OF) : null,
      rowKeys: row && rows ? rowsBeside(row, rows) : [],
      focusAfter: rows ? rows.dataset.expeditionFocusAfter : '',
      card: card ? card.dataset.expeditionCard : '',
      neighbours,
      inSearch: Boolean(within && within.closest(PICKER)),
      panel: panel ? panel.dataset.expeditionPanel : '',
      formStart: start && start.dataset ? start.dataset.focusKey || '' : '',
    };
  }

  /**
   * The focus keys of the other rows: those after this one, then those
   * before, nearest first.
   * @param {HTMLElement} row
   * @param {HTMLElement} rows - what holds them all
   * @returns {string[]}
   */
  function rowsBeside(row, rows) {
    const names = Array.from(rows.querySelectorAll(ROW)).map((one) => one.dataset.expeditionRow);
    const at = names.indexOf(row.dataset.expeditionRow);
    return [...names.slice(at + 1), ...names.slice(0, at).reverse()];
  }

  /**
   * Give the focus back after a panel was drawn again: where another roll now
   * stands in the place of the one it was in, that roll itself, since the
   * same control there would accept it; or the same control; or,
   * its row gone, the row beside it, and no control in it, which a second
   * press of the same key would work; or, the last row gone, what its
   * rows name; or the card it was on (a member's, a monster's); or, that card gone, the one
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
    const keyed = (key) => (key ? elementByFocusKey(page, key) : null);
    const anotherRoll = () => {
      const row = keyed(before.row);
      return row && row.getAttribute(ROW_OF) !== before.rowOf ? row : null;
    };
    const candidates = [
      anotherRoll,
      () => usable(keyed(before.key)),
      () => usable(keyed(before.formStart)),
      () => before.rowKeys.map(keyed).find(Boolean) || null,
      () => usable(keyed(before.focusAfter)),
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
   * What a box's value is typed for, where its focus key alone does not say:
   * the key stays the same from one roll, pair or turn to the next, so the
   * focus passes on, and this does not, so what was typed does not.
   * @param {Element} control
   * @returns {string}
   */
  function typedFor(control) {
    const named = control.closest(TYPED_FOR);
    return named ? named.dataset.expeditionTypedFor : '';
  }

  /**
   * What the reader has typed and not sent: each named box whose value is no
   * longer the one the server drew. The form whose change was taken is left
   * out, since its answer is what is about to be drawn. The fighter an initiative total
   * was typed for goes with it, even the one the list was drawn on: drawn
   * again, the list may begin with another.
   * @param {HTMLElement} page
   * @param {HTMLFormElement} [sent] - The form whose change was taken.
   * @returns {Map<string, {value: string, typedFor: string}>} Each such
   *     box's value and what it was typed for, by its focus key.
   */
  function typedAndNotSent(page, sent) {
    const typed = new Map();
    const changed = (control) => control.value !== drawnValue(control);
    page.querySelectorAll(TYPED).forEach((control) => {
      if (sent && sent.contains(control)) return;
      const choosesFor = control.matches(INITIATIVE_FIGHTER)
        && Array.from(control.form.querySelectorAll(TYPED)).some(changed);
      if (choosesFor || changed(control)) {
        typed.set(control.dataset.focusKey, { value: control.value, typedFor: typedFor(control) });
      }
    });
    return typed;
  }

  /**
   * Put what was typed and not sent back in the boxes drawn again, each only
   * where the box is still for what it was typed for (typedFor). Where a
   * list no longer offers what was chosen in it (a fighter fallen since),
   * its whole form is left as it was drawn: what was typed beside the choice
   * was meant for it, not for whichever the list shows now.
   * @param {HTMLElement} page
   * @param {Map<string, {value: string, typedFor: string}>} typed - As
   *     typedAndNotSent gives it, in the order the page holds the boxes.
   * @param {HTMLFormElement} [sent] - The form whose change was taken.
   */
  function putBack(page, typed, sent) {
    const boxes = Array.from(typed)
      .map(([key, was]) => ({ ...was, control: elementByFocusKey(page, key) }))
      .filter(({ control, typedFor: meant }) => control && !control.disabled
        && !(sent && sent.contains(control)) && typedFor(control) === meant);
    const left = new Set(boxes
      .filter(({ control, value }) => control.tagName === 'SELECT'
        && !Array.from(control.options).some((option) => option.value === value))
      .map(({ control }) => control.form || control));
    boxes.forEach(({ control, value }) => {
      if (left.has(control.form || control)) return;
      control.value = value;
      fillInitiativeTotal(control);
    });
  }

  /** When the server read what each panel, card and line drawn from an answer
   *  shows (`read_at`), by its element. */
  const readAt = new WeakMap();

  /**
   * Whether an element, or the panel it is in, already shows what the server
   * read later than an answer. An answer is read after its own change is on
   * the record, so what was read later has that change in it.
   * @param {Element} element
   * @param {{read_at?: number}} answer
   */
  function isNewer(element, answer) {
    return [element, element.closest(PANEL)].some((one) => readAt.get(one) > answer.read_at);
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
   *     saves_waiting?: Object<string, string>, said?: string,
   *     saves_due?: string, unchanged?: boolean}} answer - Markup by panel
   *     name, by card name and by the place of each line that leads to the
   *     survival saves, the line the change wrote, who
   *     owes a survival save the page was not showing, in words, and whether
   *     the press changed nothing.
   * @param {HTMLFormElement} [sent] - The form whose change was taken. A
   *     refusal gives none: what was typed there was not taken, and is kept
   *     as in any other form.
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
      if (!element || isNewer(element, answer)) return;
      element.innerHTML = markup;
      readAt.set(element, answer.read_at);
      drawn.push(element);
    });
    Object.entries(answer.cards || {}).forEach(([name, markup]) => {
      const card = page.querySelector(`[data-expedition-card="${name}"]`);
      if (!card || isNewer(card, answer)) return;
      card.outerHTML = markup;
      const again = page.querySelector(`[data-expedition-card="${name}"]`);
      if (!again) return;
      readAt.set(again, answer.read_at);
      drawn.push(again);
    });
    Object.entries(answer.saves_waiting || {}).forEach(([place, markup]) => {
      const line = page.querySelector(`[data-expedition-saves-waiting="${place}"]`);
      if (!line || isNewer(line, answer)) return;
      line.innerHTML = markup;
      readAt.set(line, answer.read_at);
    });
    drawn.forEach((element) => {
      if (root.picker) root.picker.initPickers(element);
      if (root.applyLocalTimes) root.applyLocalTimes(element);
    });
    page.querySelectorAll(DETAILS).forEach((details) => {
      const name = details.dataset.expeditionDetails;
      if (left.has(name)) details.open = left.get(name);
    });
    putBack(page, typed, sent);
    refreshDaysControls(page);
    refreshEncounterAdds(page);
    if (root.expeditionRoll) root.expeditionRoll.refresh(page);
    restoreFocus(page, before);
    lastDrawn = root.performance.now();
    if (answer.unchanged) sayUnchanged(sent, answer.said);
    say(page, answer.said && answer.saves_due
      ? filledWords(page.dataset.saidWithSaves, { said: answer.said, saves: answer.saves_due })
      : answer.said || answer.saves_due);
  }

  /**
   * Say beside a form's controls that pressing it changed nothing: no log
   * line and no figure moved, so nothing else in view would show the press
   * was heard. The form is found again by its id, its panel having been
   * drawn anew, and the words stay until it is drawn again.
   * @param {HTMLFormElement} [sent] - The form as it was when it was sent.
   * @param {string} said
   */
  function sayUnchanged(sent, said) {
    const form = sent && sent.id ? root.document.getElementById(sent.id) : null;
    const place = form ? form.querySelector(UNCHANGED) : null;
    if (!place) return;
    place.textContent = said;
    place.hidden = false;
  }

  /**
   * Say what a change did, in the page's live status. The line is emptied
   * first and written a moment later, so a change that says the same words
   * as the one before it (the same pools set twice) is still heard: a live
   * region announces what changes, and the same text set again is no change.
   * @param {HTMLElement} page
   * @param {string} [said] - The log line the change wrote, and who newly
   *     owes a survival save.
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
   * @param {HTMLButtonElement} [pressed] - The button that sent it: one with
   *     an address of its own (formaction) posts there.
   * @returns {Promise<boolean>} Whether the change was recorded.
   */
  async function submitAction(form, pressed) {
    if (form.dataset.expeditionPending === 'yes') return false;
    const question = form.dataset.expeditionConfirm;
    if (question) {
      const confirmed = await uiConfirm(question, {
        confirmLabel: form.dataset.expeditionConfirmLabel || undefined,
        anchor: form,
      });
      // The question took the focus, and took it away with it: it goes back to
      // the form's own button, so that a No leaves the reader where they were
      // and the panel drawn after a Yes knows which card it was on. A No given
      // by going on to something else leaves the focus there.
      const button = form.querySelector('button[type="submit"]');
      const focusLost = root.document.activeElement === root.document.body;
      if (button && (confirmed || focusLost)) button.focus();
      if (!confirmed) return false;
    }
    const address = (pressed && pressed.getAttribute('formaction')) || form.action;
    form.dataset.expeditionPending = 'yes';
    let answer;
    try {
      answer = await send(address, bodyOf(form));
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
        // said on the panel the form was on, which is drawn anew. What was
        // typed in the form was not taken, so it is kept like anything else
        // typed; but not where each control sends itself as it changes: a
        // choice put back there would look chosen, with nothing to send it.
        const panel = form.closest(PANEL);
        const name = panel ? panel.dataset.expeditionPanel : null;
        paint(answer.data, form.matches(SENDS_ITSELF) ? form : undefined);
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
    if (!panel || panel.hidden) return;
    if (event.key === root.ESCAPE_KEY) {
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
          answer = await send(card.dataset.expeditionRepaint);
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
    if (data.panels) paint(data);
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
      const holder = box.closest(root.AUTOSAVE_FIELD);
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

  function init() {
    const page = dashboard();
    if (!page) return;
    initFields(page);
    refreshDaysControls(page);
    page.addEventListener('input', onDaysControlChanged);
    page.addEventListener('change', onDaysControlChanged);
    refreshEncounterAdds(page);
    page.addEventListener('input', onEncounterAddChanged);
    page.addEventListener('change', onEncounterAddChanged);
    page.addEventListener('change', onInitiativeFighterChanged);
    // The whole page's, the site's own menu and notices with it.
    ['mousedown', 'click'].forEach((type) => root.document.addEventListener(type, onPress, true));
    root.document.addEventListener('keydown', onHeldKey, true);
    ['keydown', 'input'].forEach((type) => root.document.addEventListener(type, onReaderMoved, true));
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
      submitAction(form, event.submitter);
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
      const dismiss = target.closest(ERROR_DISMISS);
      if (dismiss) {
        dismissError(dismiss);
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
    init, submitAction, chooseParty, paint, openSheet, closeSheet, bodyOf, showError,
    dismissError, pressedLately, onDocumentKeydown, onFieldSaved, fieldBody, paintName,
    CHARACTER_SAVED_EVENT, DRAWER_ID, repaintMember,
    whyCountIsOff, whyTerrainIsOff, refreshDaysControls, whyAddIsOff, refreshEncounterAdds,
  };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  root.expedition = api;
  if (root.document) init();
}(typeof window !== 'undefined' ? window : globalThis));
