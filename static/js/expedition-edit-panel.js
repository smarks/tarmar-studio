/* The adventure dashboard's edit panel (tarmar-studio #427).
 *
 * The name of a party member, or of a person among the monsters (#576), opens
 * their sheet in a panel on the dashboard, so the Game Master changes it
 * without leaving the page. (Below, a member is either.) The name is a link to
 * the sheet, so with no script it leads there, and a press that asks for
 * another tab or window (a modifier key held) is the browser's. The
 * sheet is the character editor itself, framed: the same page, the same
 * endpoints and the same rights, drawn without the site's header (its address
 * carries the embed flag, characters/embedding.py). This file runs on both
 * pages, and each half talks to the other by postMessage only:
 *
 * - On the dashboard (the host, expeditions/templates/expeditions/
 *   _edit_panel.html) it opens the panel, frames the sheet and closes the
 *   panel again: by its Close button, or by Escape, pressed on the panel or
 *   on the sheet. One panel at a time: it is a modal dialog, so another
 *   member's name can be pressed only once it is closed. The focus goes back
 *   to the name that opened it, drawn again or not.
 * - On the sheet (the guest, loaded by character_edit.html only with the embed
 *   flag) it tells the panel each time a change was saved, and when Escape was
 *   pressed and not taken by the sheet itself, and answers the panel's
 *   Close once every change made on the sheet has been saved. Every way off
 *   the sheet to another page (a link, a form, a script going to an address)
 *   goes in the whole window, never in the panel: those pages refuse to be
 *   framed and the panel would show nothing. The sheet has no link back to
 *   the list here (the panel's Close is the way back), and its delete stays
 *   in the panel (its form names the frame itself), answered by a page the
 *   panel may frame (characters.views.characters.delete_character).
 *
 * Each message is sent to this site's own origin only, never '*'. Each side
 * reads a message only when it came from this site's origin and from the
 * other side's own window (the panel's frame, or the page framing the sheet),
 * and only when it has the shape below and names the character the panel
 * opened. Anything else is ignored.
 *
 * Whether the sheet is in the panel at all, the panel reads off the frame's
 * page itself, which is this site's own: the sheet marks its root element
 * with the character's id while it is there (SHEET_MARK) and takes the mark
 * off as it goes. Each time the frame loads a page that is not the sheet (the
 * page a delete answers with, or anything else), the panel closes itself and
 * draws the member's card again from the records.
 *
 * A save tells the dashboard by the event expedition.js listens for
 * (expedition.CHARACTER_SAVED_EVENT, with {characterId}), and expedition.js
 * draws the member's card and the combat panel again from the records. A
 * save is every post the sheet makes to its own character's addresses that
 * the server accepted: each of those writes the character (a field, a roll,
 * the equipment, a spell), and which of them feed a number the dashboard
 * shows is the combat rules' business, so the sheet does not keep a second
 * list of them. A post to anywhere else (the Play button's, say) changes
 * nothing of the character's and is not announced.
 *
 * Nothing made on the sheet is dropped by closing: Close asks the sheet first,
 * and the sheet leaves the box being typed in (which saves it) and waits for
 * every save sent or waiting (api.js's page save queue). Only when all were
 * kept does the panel close. Otherwise it stays open and says why, in words
 * that stay until the next Close; a second Close then closes it.
 */
(function (root) {
  /** What every message of this panel carries, so another's is not read. */
  const MESSAGE_SOURCE = 'tarmar-edit-panel';
  /** What a message says. The sheet sends the first three; the panel, flush. */
  const MESSAGE = Object.freeze({
    SAVED: 'saved',
    ESCAPE: 'escape',
    SETTLED: 'settled',
    FLUSH: 'flush',
  });
  const PANEL_ID = 'expedition-edit-panel';
  /** A member's name: the sheet's framed address, and the member's name. */
  const OPEN_CONTROL = '[data-expedition-edit-panel]';
  /** The card a name sits on, which names the character. */
  const CHARACTER_CARD = '[data-character-id]';
  const CLOSE_CONTROL = '[data-edit-panel-close]';
  const HEADING = '[data-edit-panel-heading]';
  const STATUS = '[data-edit-panel-status]';
  const BODY = '[data-edit-panel-body]';
  const FRAME_CLASS = 'expedition-edit-panel-frame';
  /** The sheet's mark on its root element while it is in the panel: the
   *  character's id (dataset.editPanelSheet, data-edit-panel-sheet). */
  const SHEET_MARK = 'editPanelSheet';
  /** A frame's page before the panel's own address has loaded in it. */
  const BLANK_PAGE = 'about:blank';
  /** What a link or a form going to another page is sent to: the whole
   *  window, never the panel's frame. */
  const WHOLE_WINDOW = '_top';
  /** Where Escape belongs to the sheet: a dialog the sheet opened. A control
   *  that answers Escape itself takes the key (preventDefault), and is left
   *  to it too. A box being typed in has no Escape of its own (autosave.js
   *  binds none), so there Escape asks the panel to close, which saves it. */
  const SHEETS_OWN_ESCAPE = 'dialog[open]';
  // The key's own name is api.js's ESCAPE_KEY, read from the global object as
  // POST_ANSWERED_EVENT is: both pages load api.js in their <head>.
  /** How long Close waits for the sheet to say its saves have finished:
   *  longer than a save waits for its own answer (autosave.js's
   *  SAVE_TIMEOUT_MS, which the test holds this above), so a slow save is
   *  waited for, not given up on here. */
  const FLUSH_TIMEOUT_MS = 35000;

  /**
   * Whether ``data`` is one of this panel's messages about ``characterId``.
   * @param {*} data - What a message carried.
   * @param {number} characterId
   * @param {Set<string>} types - The kinds the reader takes.
   * @returns {boolean}
   */
  function isMessageAbout(data, characterId, types) {
    return Boolean(data) && typeof data === 'object'
      && data.source === MESSAGE_SOURCE
      && types.has(data.type)
      && data.characterId === characterId;
  }

  /** The kinds of message the panel reads from the sheet. */
  const FROM_SHEET = new Set([MESSAGE.SAVED, MESSAGE.ESCAPE, MESSAGE.SETTLED]);
  /** The kind of message the sheet reads from the panel. */
  const FROM_PANEL = new Set([MESSAGE.FLUSH]);

  /**
   * The panel's half, on the dashboard.
   * @param {HTMLDialogElement} panel - The panel (#expedition-edit-panel).
   * @returns {{open: function(HTMLElement): boolean, requestClose: function(): Promise<boolean>,
   *     onMessage: function(MessageEvent): void, frame: function(): (HTMLIFrameElement|null)}}
   */
  function startHost(panel) {
    const status = panel.querySelector(STATUS);
    let frame = null;
    let characterId = null;
    let openerKey = null;
    /** Whether the panel has said a change was not saved: the next Close
     *  closes it at once, without asking the sheet again. */
    let warned = false;
    let closing = null;
    /** Settles the Close waiting on the sheet's answer, with that answer. */
    let flushAnswered = null;

    /**
     * Whether the frame holds the open member's sheet, there to answer a
     * Close: the sheet's own mark on the frame's page. A page that is not
     * this site's reads as no page at all.
     * @returns {boolean}
     */
    function sheetIsThere() {
      const page = frame && frame.contentDocument;
      return Boolean(page && page.documentElement
        && page.documentElement.dataset[SHEET_MARK] === String(characterId));
    }

    /**
     * Each page the frame loads: one that is not the sheet means the sheet
     * has gone from the panel (deleted, or left some way), so the panel closes
     * and the member's card is drawn again.
     */
    function onFrameLoad() {
      const page = frame && frame.contentDocument;
      if (page && page.URL === BLANK_PAGE) return;
      if (sheetIsThere()) return;
      const gone = characterId;
      finishClose();
      announceSaved(gone);
    }

    /**
     * Open a member's sheet in the panel.
     * @param {HTMLElement} control - The member's name.
     * @returns {boolean} Whether it opened: not while it is open already.
     */
    function open(control) {
      if (panel.open) return false;
      const card = control.closest(CHARACTER_CARD);
      if (!card) return false;
      characterId = Number(card.dataset.characterId);
      openerKey = control.dataset.focusKey || null;
      const name = control.dataset.expeditionEditPanelName || '';
      panel.querySelector(HEADING).textContent = root.filledWords(panel.dataset.heading, { name });
      status.textContent = '';
      warned = false;
      frame = root.document.createElement('iframe');
      frame.className = FRAME_CLASS;
      frame.title = root.filledWords(panel.dataset.frameTitle, { name });
      frame.addEventListener('load', onFrameLoad);
      frame.src = control.dataset.expeditionEditPanel;
      panel.querySelector(BODY).replaceChildren(frame);
      panel.showModal();
      panel.querySelector(CLOSE_CONTROL).focus();
      return true;
    }

    /** Close the panel and give the focus back to the name that opened it. */
    function finishClose() {
      // A Close still waiting on the sheet is answered: there is no sheet.
      if (flushAnswered) flushAnswered(null);
      if (panel.open) panel.close();
      panel.querySelector(BODY).replaceChildren();
      status.textContent = '';
      frame = null;
      characterId = null;
      const opener = openerKey ? root.elementByFocusKey(root.document, openerKey) : null;
      openerKey = null;
      if (opener) opener.focus();
    }

    /**
     * Ask the sheet to save what is being typed and wait for every save.
     * @returns {Promise<boolean|null>} Whether every save was kept; null when
     *   the sheet did not answer in time.
     */
    function flush() {
      return new Promise((resolve) => {
        const timer = root.setTimeout(() => {
          flushAnswered = null;
          resolve(null);
        }, FLUSH_TIMEOUT_MS);
        flushAnswered = (answer) => {
          root.clearTimeout(timer);
          flushAnswered = null;
          resolve(answer);
        };
        frame.contentWindow.postMessage(
          { source: MESSAGE_SOURCE, type: MESSAGE.FLUSH, characterId },
          root.location.origin,
        );
      });
    }

    /**
     * The one Close: done at once, or once the sheet has answered.
     * @returns {Promise<boolean>} Whether the panel closed.
     */
    async function closeOnceSaved() {
      // Asked again after the panel said a change was not kept: closed as
      // asked. A frame not holding the sheet (still loading, or a page that
      // is not the sheet) has nothing it could be saving.
      if (warned || !sheetIsThere()) {
        finishClose();
        return true;
      }
      status.textContent = panel.dataset.waiting;
      const kept = await flush();
      // Closed meanwhile, the sheet having left the panel.
      if (!panel.open) return true;
      if (kept === true) {
        finishClose();
        return true;
      }
      status.textContent = kept === false ? panel.dataset.notKept : panel.dataset.noAnswer;
      warned = true;
      return false;
    }

    /**
     * Close the panel once every change made on the sheet is saved. While a
     * Close is waiting, another is the same one.
     *
     * The wait is let go from outside the attempt, once it has settled: a
     * Close that finishes at once (no await) would otherwise clear
     * ``closing`` before it was set, leave it holding the settled attempt,
     * and every later Close would return that and do nothing.
     * @returns {Promise<boolean>} Whether the panel closed.
     */
    function requestClose() {
      if (!panel.open) return Promise.resolve(false);
      if (closing) return closing;
      const attempt = closeOnceSaved();
      closing = attempt;
      // Only this attempt can be held here: no other starts while it is.
      const letGo = () => {
        closing = null;
      };
      attempt.then(letGo, letGo);
      return attempt;
    }

    /**
     * Tell the dashboard a member's sheet was saved, or left the panel.
     * @param {number} member - The member's character.
     */
    function announceSaved(member) {
      const savedEvent = root.expedition && root.expedition.CHARACTER_SAVED_EVENT;
      if (!savedEvent) return;
      root.document.dispatchEvent(
        new root.CustomEvent(savedEvent, { detail: { characterId: member } }),
      );
    }

    /**
     * Read a message from the framed sheet: only from this origin, from the
     * panel's own frame, and with this panel's shape for the open member.
     * @param {MessageEvent} event
     */
    function onMessage(event) {
      if (!frame || event.origin !== root.location.origin) return;
      if (event.source !== frame.contentWindow) return;
      if (!isMessageAbout(event.data, characterId, FROM_SHEET)) return;
      switch (event.data.type) {
        case MESSAGE.SAVED:
          announceSaved(characterId);
          break;
        case MESSAGE.ESCAPE:
          requestClose();
          break;
        case MESSAGE.SETTLED:
          if (flushAnswered) flushAnswered(event.data.kept === true);
          break;
        default:
          break;
      }
    }

    root.addEventListener('message', onMessage);
    root.document.addEventListener('click', (event) => {
      const target = event.target instanceof root.Element ? event.target : null;
      if (!target) return;
      const control = target.closest(OPEN_CONTROL);
      if (control) {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        open(control);
        return;
      }
      if (target.closest(CLOSE_CONTROL) && panel.contains(target)) requestClose();
    });
    // Escape on the panel's own bar: the dialog would close itself at once,
    // saved or not, so the key is taken here and goes through Close.
    panel.addEventListener('keydown', (event) => {
      if (event.key !== root.ESCAPE_KEY) return;
      event.preventDefault();
      requestClose();
    });
    panel.addEventListener('cancel', (event) => {
      event.preventDefault();
      requestClose();
    });

    return {
      open, requestClose, onMessage, onFrameLoad, frame: () => frame,
    };
  }

  /**
   * Whether every change made on the sheet was saved: the box being typed in
   * is left first, which saves it, then every save sent or waiting is waited
   * for (api.js's sendAfterKeptSaves, which fails when one was not kept).
   * @returns {Promise<boolean>}
   */
  async function savesKept() {
    const typing = root.document.activeElement;
    // Pressing the panel's Close has already taken the focus off the sheet,
    // and the box left saved itself then; only a key pressed on the sheet
    // leaves the focus here.
    if (root.document.hasFocus() && typing && typing !== root.document.body
        && typeof typing.blur === 'function') {
      typing.blur();
    }
    try {
      await root.sendAfterKeptSaves(() => Promise.resolve());
      return true;
    } catch (error) {
      if (error instanceof root.EarlierSaveNotKept) return false;
      throw error;
    }
  }

  /**
   * Whether ``address`` is a page other than the one ``page`` shows: its
   * address differs from the page's but for the part after #.
   * @param {string} address
   * @param {Location} page
   * @returns {boolean}
   */
  function leavesPage(address, page) {
    const to = new URL(address, page.href);
    const here = new URL(page.href);
    return to.origin !== here.origin || to.pathname !== here.pathname
      || to.search !== here.search;
  }

  /**
   * Send ``control`` (a link or a form) to the whole window, unless it names
   * where it goes itself (the delete's form names the frame).
   * @param {HTMLAnchorElement|HTMLFormElement} control
   */
  function toWholeWindow(control) {
    if (!control.hasAttribute('target')) control.target = WHOLE_WINDOW;
  }

  /**
   * The sheet's half, in the panel's frame.
   * @param {{characterId: number, parent: Window, top: Window}} sheet - The
   *     character the sheet is, the page framing it, and the whole window.
   * @returns {{onMessage: function(MessageEvent): Promise<void>, send: function(string, object=): void}}
   */
  function startGuest({ characterId, parent, top }) {
    const origin = root.location.origin;
    const sheetPath = root.location.pathname;

    function send(type, extra) {
      parent.postMessage({ source: MESSAGE_SOURCE, type, characterId, ...extra }, origin);
    }

    async function onMessage(event) {
      if (event.origin !== origin || event.source !== parent) return;
      if (!isMessageAbout(event.data, characterId, FROM_PANEL)) return;
      send(MESSAGE.SETTLED, { kept: await savesKept() });
    }

    /** Whether a post went to one of this sheet's own character's addresses. */
    function toTheCharacter(address) {
      return typeof address === 'string'
        && new URL(address, root.location.href).pathname.startsWith(sheetPath);
    }

    root.document.addEventListener(root.POST_ANSWERED_EVENT, (event) => {
      if (event.detail && event.detail.ok && toTheCharacter(event.detail.url)) {
        send(MESSAGE.SAVED);
      }
    });
    root.addEventListener('keydown', (event) => {
      if (event.key !== root.ESCAPE_KEY || event.defaultPrevented) return;
      const target = event.target instanceof root.Element ? event.target : null;
      if (target && target.closest(SHEETS_OWN_ESCAPE)) return;
      send(MESSAGE.ESCAPE);
    });
    // Off the sheet, in the whole window: a link to another page as it is
    // followed (so a link drawn later goes the same way), each form, and a
    // script's way to another address (api.js's pageNavigation).
    root.document.addEventListener('click', (event) => {
      const target = event.target instanceof root.Element ? event.target : null;
      const link = target && target.closest('a[href]');
      if (link && leavesPage(link.href, root.location)) toWholeWindow(link);
    }, true);
    root.document.addEventListener('submit', (event) => {
      if (event.target instanceof root.HTMLFormElement) toWholeWindow(event.target);
    }, true);
    root.document.querySelectorAll('form').forEach(toWholeWindow);
    if (root.pageNavigation) {
      root.pageNavigation.go = (address) => {
        top.location.assign(new URL(address, root.location.href).href);
      };
    }
    root.addEventListener('message', onMessage);
    const mark = root.document.documentElement.dataset;
    mark[SHEET_MARK] = String(characterId);
    root.addEventListener('pagehide', () => { delete mark[SHEET_MARK]; });
    return { onMessage, send };
  }

  const api = {
    MESSAGE_SOURCE,
    MESSAGE,
    SHEET_MARK,
    FLUSH_TIMEOUT_MS,
    startHost,
    startGuest,
    savesKept,
    isMessageAbout,
    leavesPage,
  };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
    return;
  }
  const script = root.document.currentScript;
  if (script && script.dataset.characterId && root.parent !== root) {
    startGuest({
      characterId: Number(script.dataset.characterId), parent: root.parent, top: root.top,
    });
    return;
  }
  const panel = root.document.getElementById(PANEL_ID);
  if (panel) startHost(panel);
}(typeof window !== 'undefined' ? window : globalThis));
