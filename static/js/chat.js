/* Chat JS — handles SSE streaming, message display, markdown rendering. */

// postWithCsrf/csrfToken/uiNotify/uiConfirm come from api.js, which base.html loads in
// <head> — ahead of this file's <script> tag in gm/chat.html. Node/Jest has no
// shared script scope, so require api.js there; either way the names end up on
// the global object.
if (typeof module !== 'undefined' && module.exports) {
  require('./api.js');
  // autosave.js declares initAutosave at script scope — a global when a
  // <script> tag loads it, but not under CommonJS. Publish it so the call
  // below is the same line in both places.
  globalThis.initAutosave = require('./autosave.js').initAutosave;
}

// Endpoints, CSRF token and the active session id, from the #chat-config
// json_script block gm/chat.html renders (issue #63). These five names were
// declared by an inline <script> before that; nothing else about their use
// changed, so sessionId is still the mutable one — /save on an unsaved
// session assigns it the id the server hands back.
const CHAT_CONFIG = JSON.parse(document.getElementById('chat-config').textContent);
const STREAM_URL = CHAT_CONFIG.streamUrl;
const SAVE_URL = CHAT_CONFIG.saveUrl;
const DELETE_URL = CHAT_CONFIG.deleteUrl;
let sessionId = CHAT_CONFIG.sessionId;
// The mode the page is showing (issue #372). It only ever travels on the turn
// that creates a session: once a session exists the server reads the mode off
// its own row and ignores this. Sending it is safe because a mode says how the
// GM behaves, never what the person may do — authority stays with the account.
// The mode control changes it in place (issue #89).
let sessionMode = CHAT_CONFIG.mode;
// Where the conversation is asked for as stored, from a turn on (issue #89).
const HISTORY_URL_TEMPLATE = CHAT_CONFIG.historyUrlTemplate;
// A started turn runs to the end on the server whether or not this page is
// still listening (issue #515). These say where to ask after one, and which
// one was still running when the page loaded.
const TURN_URL_TEMPLATE = CHAT_CONFIG.turnUrlTemplate;
const RUNNING_TURN = CHAT_CONFIG.runningTurn || null;
const TURN_POLL_MS = typeof CHAT_CONFIG.turnPollMs === 'number' ? CHAT_CONFIG.turnPollMs : 2000;

// The sidebar's session rail and the small screen's session menu
// (gm/_session_rail_rows.html, gm/_session_menu_options.html), each the rows
// of a session picker (issue #864), and a session's entry in the rail.
const SESSION_LIST_ID = 'session-list';
const SESSION_MENU_ID = 'mobile-session-select';
const SESSION_ITEM_CLASS = 'session-item';
/** The session's name row, which the phone's tools fold, and the lines that
 * say what the session is, which stay (issue #206). */
const SESSION_HEADER_ID = 'gm-session-header';
const SESSION_INFO_ID = 'gm-session-info';

// Assistant message content comes from the Ollama model, which is
// influenceable via prompt injection in user-supplied text (issue #141).
// marked.parse() passes raw HTML straight through, so every marked.parse()
// result must go through DOMPurify before it reaches innerHTML. This
// allowlist covers the tags/attributes markdown (GFM) actually produces —
// nothing script- or event-handler-capable is on it.
const MARKDOWN_SANITIZE_CONFIG = {
  ALLOWED_TAGS: [
    'p', 'br', 'hr',
    'strong', 'em', 'b', 'i', 'u', 's', 'del',
    'code', 'pre', 'blockquote',
    'ul', 'ol', 'li',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    // No 'img' (issue #177): a reply's image is fetched by the reader's
    // browser from wherever its author pointed it, which hands that server
    // the reader's address. A link stays, but only to this site (the hook
    // below); the page's CSP (img-src 'self') is the second wall.
    'a',
    'table', 'thead', 'tbody', 'tr', 'th', 'td',
    'span',
    // GFM task lists (marked emits <input disabled type="checkbox"> for
    // "- [ ]"/"- [x]" list items) — issue #168. The afterSanitizeAttributes
    // hook below is what actually keeps this safe: it removes any <input>
    // that isn't type=checkbox and forces disabled on every survivor, so
    // this tag can't become a form-injection vector.
    'input',
  ],
  ALLOWED_ATTR: [
    'href', 'title', 'class', 'target', 'rel',
    // GFM table column alignment (issue #168).
    'align',
    // GFM task-list checkboxes — locked down in the hook below.
    'type', 'checked', 'disabled',
  ],
};

// The class base.css gives a sideways scroller to draw its edge cue (issue
// #63). A reply's tables and code blocks scroll sideways when they are wider
// than the bubble, and nothing but this hook writes their markup. Nothing in
// them can take the focus, so each takes it itself, as a region that scrolls,
// or the arrow keys never reach it (tarmar-studio #380); base.css draws the
// ring.
const SCROLL_CUE_CLASS = 'scroll-cue';
const SCROLL_REGION_CLASS = 'scroll-region';
const SCROLLING_TAGS = ['TABLE', 'PRE'];

/**
 * Whether a link's href stays on this site: a relative path, or an absolute
 * address with this page's origin. Anything that does not parse is not a
 * link to anywhere this page should send a reader.
 * @param {string} href
 * @returns {boolean}
 */
function linksToThisSite(href) {
  try {
    return new URL(href, window.location.href).origin === window.location.origin;
  } catch (error) {
    return false;
  }
}

if (typeof DOMPurify !== 'undefined') {
  DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    if (SCROLLING_TAGS.includes(node.nodeName)) {
      node.classList.add(SCROLL_CUE_CLASS, SCROLL_REGION_CLASS);
      node.setAttribute('tabindex', '0');
    }

    // If a link DOMPurify lets through opens in a new tab, don't hand that
    // tab a window.opener reference back into this session.
    if (node.hasAttribute('target')) {
      node.setAttribute('rel', 'noopener noreferrer');
    }

    // A link leads only to this site (issue #177): the model's reply is
    // influenceable by text a player wrote, and a link to a host of that
    // author's choosing would carry the reader there. The text stays; the
    // href goes.
    if (node.nodeName === 'A' && node.hasAttribute('href')
        && !linksToThisSite(node.getAttribute('href'))) {
      node.removeAttribute('href');
    }

    // 'input' is only on the allowlist for GFM task-list checkboxes. Every
    // other DOMPurify-permitted attribute (onclick etc. are already
    // rejected by ALLOWED_ATTR) still leaves room for a model-authored
    // <input type="text"> or an enabled checkbox to act as a form-injection
    // vector, so enforce the checkbox-and-disabled shape directly: strip
    // any <input> that isn't type=checkbox, and force disabled on every one
    // that survives (issue #168).
    if (node.nodeName === 'INPUT') {
      if (node.getAttribute('type') !== 'checkbox') {
        node.remove();
        return;
      }
      node.setAttribute('disabled', 'disabled');
    }
  });
}

/**
 * Render markdown to sanitized HTML. Every marked.parse() → innerHTML sink
 * in this file must go through here — never assign marked.parse() output to
 * innerHTML directly.
 * @param {string} text - raw markdown (possibly LLM-authored, untrusted)
 * @returns {string} sanitized HTML safe to assign to innerHTML
 */
function renderMarkdown(text) {
  return DOMPurify.sanitize(marked.parse(text), MARKDOWN_SANITIZE_CONFIG);
}

const messagesEl = document.getElementById('messages');
const inputEl = document.getElementById('user-input');
const sendBtn = document.getElementById('send-btn');

let isStreaming = false;

/** A history entry the app wrote, not the Game Master (the template's `notice`). */
const NOTICE_ENTRY = '.message.notice';

/**
 * The reply that still holds an open question: the last history entry that
 * is not a notice, when it is the Game Master's reply (issue #342). Read
 * before the replies are rendered away, so its raw markdown is still there.
 * A notice is the app speaking, so one filed after the reply (a narration
 * cut at its length limit, tarmar-studio #251) leaves the question open;
 * nothing is open when the player spoke last.
 *
 * @param {Element[]} entries - history entries, oldest first
 * @returns {{entry: Element, markdown: string}|null} the reply's wrapper and
 *   its raw markdown, or null when no reply holds an open question
 */
function openReply(entries) {
  const spoken = entries.filter((entry) => !entry.matches(NOTICE_ENTRY));
  const last = spoken[spoken.length - 1];
  const content = last && last.matches('.message.assistant')
    ? last.querySelector(':scope > .message-content[data-markdown]') : null;
  return content ? { entry: last, markdown: content.textContent } : null;
}

// Read before the loop below renders the replies, so a reloaded session can
// get its choice bar back.
const lastHistoryReply = openReply(Array.from(messagesEl.querySelectorAll('.message')));

// Render markdown in all existing assistant messages on page load
document.querySelectorAll('[data-markdown]').forEach(el => {
  el.innerHTML = renderMarkdown(el.textContent);
});

/** Where scrollToBottom last put the transcript, to tell its scroll events
 * from the reader's. */
let endScrolledTo = null;
/**
 * Whether the reader is at the latest turn: set by every scroll of the
 * reader's own and by every scroll to the end, the page's sends among them,
 * so a reader who scrolled up and then sent is at the end again.
 */
let readerAtEnd = true;

function scrollToBottom() {
  messagesEl.scrollTop = messagesEl.scrollHeight;
  endScrolledTo = messagesEl.scrollTop;
  readerAtEnd = true;
}

/** How near the end, in pixels, still counts as reading the latest turn. */
const TRANSCRIPT_END_SLACK_PX = 2;

/** Whether the transcript is scrolled to its latest turn now. */
function transcriptAtEnd() {
  return Boolean(messagesEl)
    && messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight
      <= TRANSCRIPT_END_SLACK_PX;
}

// A reader at the latest turn stays there when the transcript's box changes
// size under them (issue #206): the page lands at the end while it is still
// loading, and the footer parsed after this script, a phone's keyboard or the
// session's tools opening each shrink the box afterwards, which left the
// latest turn below the fold. A reader who scrolled up is left where they are.
// A scroll event of scrollToBottom's own can arrive after the box has shrunk,
// when the transcript no longer reads as at its end, so it is not the
// reader's say: the browser sends scroll events before it reports a resize.
if (messagesEl) {
  messagesEl.addEventListener('scroll', () => {
    if (messagesEl.scrollTop === endScrolledTo) return;
    endScrolledTo = null;
    readerAtEnd = transcriptAtEnd();
  });
  if (typeof ResizeObserver === 'function') {
    new ResizeObserver(() => { if (readerAtEnd) scrollToBottom(); }).observe(messagesEl);
  }
}

// --- The session's tools on a phone (issue #206) ----------------------------
// The session search, the mode's description, the session's name and the
// command bar fold behind the mode strip's "Session tools" control, so the
// conversation takes most of a phone's screen. They fold from the first
// paint: base.html marks a page whose scripts run, and chat.css folds on that
// mark on a small screen unless the page's data-session-tools says open, so on
// a desktop this changes nothing anyone sees and without JavaScript nothing
// folds. Here the control opens and closes them, and they stay open, or open,
// while anything in them shows an error, which folded would go unseen; the
// control's label says so then, from configured words, so a press that does
// not fold them is not a dead one. It is wired here, ahead of the rest of the
// page, so a failure further down this file cannot leave a phone with the
// tools folded and a control that does nothing.

/** The page element that carries the state, and the control. */
const SESSION_TOOLS_PAGE_SELECTOR = '.chat-page';
const SESSION_TOOLS_TOGGLE_ID = 'gm-tools-toggle';
const SESSION_TOOLS_ATTRIBUTE = 'data-session-tools';
const SESSION_TOOLS_OPEN = 'open';
const SESSION_TOOLS_CLOSED = 'closed';
/** The control's label while an error holds the tools open (config/gm-refusals.toml). */
const SESSION_TOOLS_HELD_LABEL = CHAT_CONFIG.sessionToolsHeldOpen
  ? filledWords(CHAT_CONFIG.sessionToolsHeldOpen)
  : '';
/** The control's own label, as the page rendered it; set when it is wired. */
let sessionToolsLabel = '';
/**
 * An error inside the tools: a field's failed save (autosave.js marks its
 * container and api.js writes the message), or a session search that did not
 * reach the server (picker.js marks its status line, on a page that has it).
 */
const SESSION_TOOLS_ERROR_SELECTOR = [
  '[data-field].error',
  '.autosave-error',
  ...(window.picker ? [`[${window.picker.FAILED_ATTRIBUTE}]`] : []),
].join(', ');
/** The elements the control folds: the ones its aria-controls names. */
function sessionToolsRegions(toggle) {
  return (toggle.getAttribute('aria-controls') || '')
    .split(/\s+/)
    .map((id) => id && document.getElementById(id))
    .filter(Boolean);
}

/** Whether anything the control folds is showing an error. */
function sessionToolsShowError(toggle) {
  return sessionToolsRegions(toggle).some((region) =>
    region.matches(SESSION_TOOLS_ERROR_SELECTOR)
    || Boolean(region.querySelector(SESSION_TOOLS_ERROR_SELECTOR)));
}

/**
 * Open or close the session's tools, keeping the latest turn in view when the
 * reader was at it (the transcript's height changes under them). They do not
 * close while something in them shows an error, and the control's label says
 * why for as long as it shows.
 * @param {boolean} open
 * @returns {boolean} Whether the page has the control at all.
 */
function setSessionToolsOpen(open) {
  const page = document.querySelector(SESSION_TOOLS_PAGE_SELECTOR);
  const toggle = document.getElementById(SESSION_TOOLS_TOGGLE_ID);
  if (!page || !toggle) return false;
  const held = sessionToolsShowError(toggle);
  const opened = open || held;
  const atEnd = transcriptAtEnd();
  page.setAttribute(SESSION_TOOLS_ATTRIBUTE, opened ? SESSION_TOOLS_OPEN : SESSION_TOOLS_CLOSED);
  toggle.setAttribute('aria-expanded', opened ? 'true' : 'false');
  const label = held && SESSION_TOOLS_HELD_LABEL ? SESSION_TOOLS_HELD_LABEL : sessionToolsLabel;
  if (label && toggle.textContent !== label) toggle.textContent = label;
  if (atEnd) scrollToBottom();
  return true;
}

/** Whether the session's tools are open now. */
function sessionToolsOpen() {
  const page = document.querySelector(SESSION_TOOLS_PAGE_SELECTOR);
  return Boolean(page) && page.getAttribute(SESSION_TOOLS_ATTRIBUTE) !== SESSION_TOOLS_CLOSED;
}

/**
 * Fold the tools, let the control open and close them, and open them when an
 * error appears in them while they are folded.
 */
function wireSessionTools() {
  const toggle = document.getElementById(SESSION_TOOLS_TOGGLE_ID);
  if (toggle) sessionToolsLabel = toggle.textContent;
  if (!setSessionToolsOpen(false)) return;
  toggle.addEventListener('click', () => setSessionToolsOpen(!sessionToolsOpen()));
  // An error appearing opens them; one appearing or clearing while they are
  // open changes only the control's label.
  const observer = new MutationObserver(() => setSessionToolsOpen(sessionToolsOpen()));
  sessionToolsRegions(toggle).forEach((region) => observer.observe(region, {
    subtree: true, childList: true, attributes: true,
  }));
}

wireSessionTools();

function setStreaming(active) {
  isStreaming = active;
  sendBtn.disabled = active;
  // The box stays open while the GM works (issue #398): the player can write
  // their next move, and handleSubmit holds it until the turn ends.
  setWorkingStatus(active ? '' : null);
  if (!active) inputEl.focus();
}

/**
 * Say what the GM is doing, for as long as the turn lasts (issue #398).
 *
 * A turn that runs procedures can go a minute or more without new text, and
 * a greyed-out box with nothing else on screen read as frozen. The line is
 * part of the page and is emptied when the turn ends, never on a timer.
 *
 * The phrase may be one the server sent mid-turn (issue #569), so it is
 * always written as text: whatever it says, this line never renders markup.
 *
 * @param {string|null} activity - what the GM is doing now, '' for no
 *   detail, or null when the turn is over.
 */
function setWorkingStatus(activity) {
  if (activity === null) {
    showStatusLine(null);
    return;
  }
  showStatusLine(activity
    ? `The ${roleName('ai', 'formal')} is working: ${activity}`
    : `The ${roleName('ai', 'formal')} is working`);
}

/**
 * Put a whole line on the status line, or take it down.
 *
 * A turn waiting behind other tables' turns is told so in the server's own
 * words (issue #64), which replace "The Game Master is working" rather than
 * follow it. Written as text, never markup, like every status line.
 *
 * @param {string|null} line - the line to show, or null when the turn is over
 */
function showStatusLine(line) {
  const status = document.getElementById('gm-status');
  if (!status) return;
  if (line === null) {
    status.textContent = '';
    status.hidden = true;
    return;
  }
  status.textContent = line;
  status.hidden = false;
}

function addMessage(role, content, opts = {}) {
  // Clear empty state if present
  const empty = messagesEl.querySelector('.empty-state');
  if (empty) empty.remove();

  // A choice bar only makes sense under the last message; whatever is being
  // added now — the player's pick, a typed action, a command's echo, an
  // error — supersedes it (issue #342).
  clearChoiceBar();

  const msgDiv = document.createElement('div');
  msgDiv.className = `message ${role}`;

  const roleDiv = document.createElement('div');
  roleDiv.className = 'message-role';
  roleDiv.textContent = role === 'user' ? 'You' : roleName('ai', 'informal');

  const contentDiv = document.createElement('div');
  contentDiv.className = 'message-content';

  if (opts.isMarkdown && content) {
    contentDiv.innerHTML = renderMarkdown(content);
  } else {
    contentDiv.textContent = content;
  }

  msgDiv.appendChild(roleDiv);
  msgDiv.appendChild(contentDiv);
  messagesEl.appendChild(msgDiv);
  scrollToBottom();

  return contentDiv;
}

/**
 * Send one player turn: show it, remember it, stream the reply.
 *
 * Every path that speaks for the player goes through here (issue #339,
 * item 11) so that a failed turn has something to hand back. `restoreText`
 * is what would have to be typed to make this turn again — for a slash
 * command that is the command line itself, which handleSubmit re-parses
 * exactly as it did the first time.
 *
 * @param {string} displayText - the line to show in the transcript
 * @param {object} body - the stream endpoint's request body
 * @param {string} [restoreText] - what to put back in the input on failure;
 *   defaults to the displayed line
 */
function sendUserTurn(displayText, body, restoreText) {
  const contentDiv = addMessage('user', displayText);
  inFlightUserMessage = {
    text: restoreText === undefined ? displayText : restoreText,
    displayText,
    body,
    div: contentDiv,
    restore: true,
  };
  streamMessage(body);
}

function addThinking() {
  const empty = messagesEl.querySelector('.empty-state');
  if (empty) empty.remove();

  const div = document.createElement('div');
  div.className = 'thinking-indicator';
  div.id = 'thinking';
  div.textContent = 'Thinking';
  messagesEl.appendChild(div);
  scrollToBottom();
}

function removeThinking() {
  const el = document.getElementById('thinking');
  if (el) el.remove();
}

// ---------- GM choice prompts (issue #342) ----------
//
// A GM reply that ends in a numbered list is offered back to the player as
// buttons, plus a "Something else…" button that hands focus back to the text
// input. The parser is deliberately conservative: a false negative costs the
// player one typed digit, a false positive dresses a recap or a rules list
// up as a menu.

// Whitespace in a choice line, spelled out character for character as the
// server's _LINE_SPACE (gm/turn_engine/narration.py), because Python's `\s`
// and JavaScript's are not the same set (issue #357). These are
// JavaScript's own, the ones `trim` strips; CHOICE_SPACE adds the line feed.
const CHOICE_LINE_SPACE = String.raw`\t\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff`;
const CHOICE_SPACE = `\\n${CHOICE_LINE_SPACE}`;

// `N. text` or `N) text`, any indentation, trailing whitespace ignored, and
// the number in bold or not (`**N.**`, `**N**.`), as the server's
// NUMBERED_ITEM (gm/turn_engine/narration.py) reads one. The
// text runs from its first to its last non-space character, so the whitespace
// after it is read once, by the last class: with a lazy `.*?` in front of it,
// a line of many spaces inside the text was read again from each of them, and
// a model reply of 20,000 spaces froze the tab for 3 s (issue #44).
const CHOICE_LINE = new RegExp(
  `^[${CHOICE_SPACE}]*(?:\\*\\*)?(\\d+)(?:\\*\\*)?([.)])(?:\\*\\*)?[${CHOICE_SPACE}]+`
  + `([^${CHOICE_SPACE}](?:.*[^${CHOICE_SPACE}])?)[${CHOICE_SPACE}]*$`,
);
const CHOICE_LABEL_MAX_LENGTH = 80;
const CHOICE_OTHER_LABEL = 'Something else…';
// A last numbered item that only offers "something else" (issue #384). The
// model writes one about one reply in five instead of saying choices are not
// exhaustive; the bar's own "Something else…" button already is that item,
// so it is not also offered as a numbered option. The server drops it too
// before it counts the choices (_ESCAPE_ITEM in gm/turn_engine/narration.py,
// issue #357).
const CHOICE_ESCAPE_ITEM = new RegExp(
  `^(?:or[${CHOICE_SPACE}]+)?(?:do[${CHOICE_SPACE}]+)?(?:something|anything)[${CHOICE_SPACE}]+else\\b`
  + `|^other(?:[${CHOICE_SPACE}]+action)?\\W*$`
  + `|^describe[${CHOICE_SPACE}]+(?:your[${CHOICE_SPACE}]+own|another|any[${CHOICE_SPACE}]+other)\\b`,
  'i',
);

// What says a reply's choices are not the only ones (issue #341): the line the
// server adds after a play turn's choices and the phrases a reply may already
// say it in, lowercase, from config/gm-open-choices.toml. The server matches
// the same strings (gm.open_choices), so the two agree. gm/chat.html always
// sends them; without them only a list that closes the reply is a prompt.
const OPEN_CHOICES_PHRASES = CHAT_CONFIG.openChoices || [];

/**
 * Whether one line of a reply says the choices above it are open, read as
 * gm.open_choices.OpenChoices.says_choices_are_open reads it: every emphasis
 * and code marker is dropped (gm.open_choices.plain_words), where a button's
 * own text keeps a `*` that is not emphasis (plainChoiceText).
 * @param {string} line - one line of the reply's markdown
 * @returns {boolean}
 */
function saysChoicesAreOpen(line) {
  const plain = line.replace(/\*|__|`/g, '').toLowerCase();
  return OPEN_CHOICES_PHRASES.some((phrase) => plain.includes(phrase));
}

/**
 * Extract the numbered choices a GM reply ends with.
 *
 * Accepts only a contiguous run of numbered lines that closes the message:
 * numbered 1..N in order, one marker style (`.` or `)`) throughout, at least
 * two options, and after the last one nothing but whitespace and lines that
 * say the choices are open (issue #341: the server adds such a line after a
 * play turn's choices, and the model often writes its own). A list followed
 * by other prose, a list starting anywhere but 1, a lone `1.` line, or blank
 * lines between items all return [] and the reply stays plain text.
 *
 * The server reads a closing list the same way (gm.turn_engine.narration,
 * which adds its open-choices line only after one, issue #357). The two
 * cannot share code, so both are held to one table of cases,
 * __tests__/fixtures/closing-list-cases.json, read by Jest and by pytest.
 * @param {string} markdown - the reply's final markdown (model output)
 * @returns {string[]} option texts in order; [] when this is not a choice prompt
 */
function parseChoicePrompt(markdown) {
  if (typeof markdown !== 'string') return [];
  // trimEnd, not /\s+$/: that pattern re-read every run of whitespace inside
  // the reply to its end (issue #44).
  const lines = markdown.trimEnd().split('\n');
  // Past the lines after the list that only say it is open. A numbered line
  // is never one of them, even one that mentions something else: it is an
  // option, and the escape item below is judged as one.
  let last = lines.length - 1;
  while (last >= 0 && !CHOICE_LINE.test(lines[last])
    && (!lines[last].trim() || saysChoicesAreOpen(lines[last]))) {
    last -= 1;
  }
  const options = [];
  let marker = null;
  for (let index = last; index >= 0; index -= 1) {
    const match = CHOICE_LINE.exec(lines[index]);
    if (!match) break;
    if (marker === null) marker = match[2];
    if (match[2] !== marker) return [];
    options.unshift({ number: Number(match[1]), text: match[3] });
  }
  if (options.length < 2) return [];
  const numberedInOrder = options.every(
    (option, position) => option.number === position + 1,
  );
  if (!numberedInOrder) return [];
  const texts = options.map((option) => option.text);
  if (CHOICE_ESCAPE_ITEM.test(plainChoiceText(texts[texts.length - 1]))) {
    texts.pop();
  }
  return texts.length >= 2 ? texts : [];
}

// `*text*` in italics: the pair hugs its text and stands clear of letters and
// digits outside it, so the stars of "2*3 and 4*5" or "5 * 2" are no pair.
const ITALIC_TEXT = new RegExp(
  `(^|[^\\p{L}\\p{N}*])\\*([^${CHOICE_SPACE}*](?:[^*]*[^${CHOICE_SPACE}*])?)\\*(?![\\p{L}\\p{N}*])`,
  'gu',
);

/**
 * The option text as plain words: bold, italic and code markers the model
 * likes to wrap options in are dropped so neither the button nor the
 * transcript line reads `**Bribe the guard**`. A `*` that is not emphasis
 * stays: "Roll 2*3 dice" is what the player sends.
 * @param {string} text - one option's markdown
 * @returns {string}
 */
function plainChoiceText(text) {
  return text.replace(/\*\*|__|`/g, '').replace(ITALIC_TEXT, '$1$2').trim();
}

/**
 * Button label for an option: the plain text, cut to ~80 characters.
 * @param {string} text - one option's markdown
 * @returns {string}
 */
function choiceLabel(text) {
  const plain = plainChoiceText(text);
  if (plain.length <= CHOICE_LABEL_MAX_LENGTH) return plain;
  return `${plain.slice(0, CHOICE_LABEL_MAX_LENGTH - 1).trimEnd()}…`;
}

function clearChoiceBar() {
  messagesEl.querySelectorAll('.choice-bar').forEach((bar) => bar.remove());
}

/**
 * Send one of the offered choices as the player's message. Number and text
 * both go, so the transcript reads "2. Bribe the guard" rather than "2".
 * @param {number} number - 1-based option number
 * @param {string} text - the option's markdown
 */
function sendChoice(number, text) {
  if (isStreaming) return;
  const message = `${number}. ${plainChoiceText(text)}`;
  sendUserTurn(message, { session_id: sessionId, message });
}

/**
 * Render the choice bar under a GM message when its reply ends in a numbered
 * list; otherwise leave the message as it is. Only one bar exists at a time.
 * Every label is set through textContent — option text is model output.
 * @param {Element} messageDiv - the `.message.assistant` wrapper
 * @param {string} markdown - the reply's final markdown
 */
function offerChoices(messageDiv, markdown) {
  clearChoiceBar();
  const options = parseChoicePrompt(markdown);
  if (options.length === 0) return;

  const bar = document.createElement('div');
  bar.className = 'choice-bar';
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', 'Choices');

  options.forEach((text, index) => {
    const number = index + 1;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'choice-btn';
    button.dataset.choice = String(number);

    const keyHint = document.createElement('span');
    keyHint.className = 'choice-key';
    keyHint.textContent = String(number);

    const label = document.createElement('span');
    label.className = 'choice-label';
    label.textContent = choiceLabel(text);

    const plain = plainChoiceText(text);
    if (label.textContent !== plain) button.title = plain;

    button.append(keyHint, label);
    button.addEventListener('click', () => sendChoice(number, text));
    bar.appendChild(button);
  });

  const other = document.createElement('button');
  other.type = 'button';
  other.className = 'choice-btn choice-btn-other';
  other.textContent = CHOICE_OTHER_LABEL;
  other.addEventListener('click', () => {
    clearChoiceBar();
    inputEl.focus();
  });
  bar.appendChild(other);

  messageDiv.appendChild(bar);
  scrollToBottom();
}

// Number keys 1..N pick that option while the input is empty. Typing into
// any other field (the session picker, a side panel) is left alone.
// The message box is a textarea, so a multi-paragraph action can be typed
// (#716, low finding). A textarea does not submit its form on Enter the way
// the single-line input did, so the two keys are bound here: Enter sends,
// Shift+Enter makes a new line. The box grows with what is in it, up to a
// cap, and shrinks back when it is emptied.
const MAX_INPUT_ROWS_IN_PIXELS = 160;

/**
 * Fit the message box to its contents, within a cap.
 * @param {HTMLTextAreaElement} box - The message box.
 */
function fitMessageBox(box) {
  box.style.height = 'auto';
  box.style.height = `${Math.min(box.scrollHeight, MAX_INPUT_ROWS_IN_PIXELS)}px`;
}

if (inputEl && inputEl.tagName === 'TEXTAREA') {
  inputEl.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    const form = inputEl.closest('form');
    if (form) form.requestSubmit();
  });
  inputEl.addEventListener('input', () => fitMessageBox(inputEl));
  fitMessageBox(inputEl);
}

document.addEventListener('keydown', (event) => {
  if (isStreaming || event.altKey || event.ctrlKey || event.metaKey) return;
  if (!/^[1-9]$/.test(event.key)) return;
  const target = event.target;
  const inAnotherField =
    target !== inputEl
    && target instanceof Element
    && target.closest('input, textarea, select, [contenteditable="true"]') !== null;
  if (inAnotherField || inputEl.value !== '') return;
  const button = messagesEl.querySelector(
    `.choice-bar .choice-btn[data-choice="${event.key}"]`,
  );
  if (!button) return;
  event.preventDefault();
  button.click();
});

// ---------- when a turn fails (issue #339, item 11) ----------
//
// Three things used to go wrong together when the model was slow, down, or
// answered with something that was not JSON. The player's message was gone:
// handleSubmit clears the input, the send failed, and nothing was persisted
// server-side, so what they had written existed nowhere. The failure arrived
// dressed as a GM bubble, which put words in the Game Master's mouth and
// left them in the transcript. And a non-JSON body (a proxy's HTML error
// page, an empty 502) made `resp.json()` throw inside the handler, so the
// player read "Unexpected token < in JSON" instead of what happened.
//
// Now: the reason is a persistent notice, not a GM turn; the message goes
// back in the box exactly as typed, ready to send again; and the body is
// only parsed as JSON if it parses.

/** The user message this turn is carrying, so a failure can hand it back. */
let inFlightUserMessage = null;

/**
 * Read a failed response's reason without assuming it is JSON.
 * @param {Response} resp
 * @returns {Promise<string>} the server's message, or a plain description
 */
async function failureReason(resp) {
  try {
    const data = await resp.json();
    if (data && data.error) return data.error;
  } catch {
    // Not JSON: a gateway's HTML error page, or an empty body. The status
    // is the honest thing to say, and it is what the player can act on.
  }
  return resp.statusText
    ? `The ${roleName('ai', 'formal')} could not answer (${resp.status} ${resp.statusText}).`
    : `The ${roleName('ai', 'formal')} could not answer (${resp.status}).`;
}

/**
 * Take on the session id the server named, and keep it in the address bar.
 *
 * @param {number} id - the session this page's turns now belong to
 * @param {{name?: string, rowHtml?: string, optionHtml?: string}} [details] -
 *   what the server calls it and its row in the rail and option in the
 *   small-screen menu, written by their own templates, so both can show it at
 *   once (#704)
 */
function adoptSessionId(id, details) {
  if (!id || id === sessionId) return;
  sessionId = id;
  // The turn has a session now, so the server can find it for any page
  // showing that session; this tab no longer has to hold it (issue #650).
  forgetOwnTurn();
  const url = new URL(window.location);
  url.searchParams.set('session', sessionId);
  history.replaceState(null, '', url);
  showNewSessionInRail(id, details);
  pinSessionInPickers(id);
}

/**
 * The session pickers on the page: the rail, and the small screen's menu.
 * @returns {HTMLElement[]} their `[data-picker]` elements
 */
function sessionPickers() {
  return [SESSION_LIST_ID, SESSION_MENU_ID]
    .map((elementId) => document.getElementById(elementId))
    .map((rows) => rows && rows.closest('[data-picker]'))
    .filter(Boolean);
}

/**
 * Name the open session in each session picker's address (gm/pickers.py's
 * ``active``), so every page a picker asks for keeps it listed and marked
 * open. The server names it when it renders the page; a session this page's
 * first message made is named here, or a search of the rail, or the
 * refetch after a delete (issue #15), would leave it out.
 * @param {number} id - the open session
 */
function pinSessionInPickers(id) {
  sessionPickers().forEach((picker) => {
    const url = new URL(picker.dataset.pickerUrl, document.baseURI);
    url.searchParams.set('active', String(id));
    picker.dataset.pickerUrl = `${url.pathname}${url.search}`;
  });
}

/**
 * Put a session the current turn just created into the rail, and swap the
 * "a new session takes its name from your first message" line for the
 * session-name field (issue #704).
 *
 * Both were left at their pre-send state until the next full page load: the
 * rail showed only "+ New" though a session existed, and the panel went on
 * describing something that had already happened. Nothing here is transient
 * -- the entry is the session, and it stays.
 *
 * The row is the server's, as it writes every other row of the rail
 * (gm/_session_rail_row.html): its ids, its labels, its message count and its
 * date are not rebuilt here, so they cannot drift from the page's own (#62).
 *
 * @param {number} id - The new session's id.
 * @param {{name?: string, rowHtml?: string, optionHtml?: string}} [details] -
 *   The server's name for it, its row and its small-screen menu option.
 */
function showNewSessionInRail(id, details) {
  const list = document.getElementById(SESSION_LIST_ID);
  if (!list || list.querySelector(`[data-id="${id}"]`)) return;
  const name = (details && details.name) || 'New Session';

  if (details && details.rowHtml) {
    list.insertAdjacentHTML('afterbegin', details.rowHtml);
    // local-time.js writes a timestamp in the viewer's zone; this one arrived
    // after load, so it is asked for explicitly.
    if (typeof window.applyLocalTimes === 'function') {
      window.applyLocalTimes(list.firstElementChild);
    }
  }
  // The small screen's menu has its own entry, which nothing else adds: the
  // session was missing from it until a reload. It goes after the menu's
  // "Sessions…" prompt, where the open session is listed.
  const menu = document.getElementById(SESSION_MENU_ID);
  if (menu && details && details.optionHtml
      && !menu.querySelector(`option[value="${id}"]`)) {
    const prompt = menu.querySelector('option[value=""]');
    if (prompt) prompt.insertAdjacentHTML('afterend', details.optionHtml);
    else menu.insertAdjacentHTML('afterbegin', details.optionHtml);
    localiseSessionOptions(menu);
  }

  const placeholder = document.querySelector('.session-name-none');
  if (placeholder) {
    const field = document.createElement('div');
    field.className = 'session-name-field';
    field.dataset.field = 'name';
    const label = document.createElement('label');
    label.className = 'session-name-label';
    label.setAttribute('for', 'session-name');
    label.textContent = 'Session';
    const input = document.createElement('input');
    input.type = 'text';
    input.id = 'session-name';
    input.className = 'autosave session-name-input';
    input.value = name;
    input.autocomplete = 'off';
    input.dataset.sessionId = String(id);
    field.append(input);
    // The field goes into the header the tools fold (issue #206); the line it
    // replaces sat apart from them, and its box goes with it once empty.
    const header = document.getElementById(SESSION_HEADER_ID);
    if (header) header.append(label, field);
    else placeholder.before(label, field);
    removeSessionInfoLine(placeholder);
  }
}

/** Take a line from the session's info, and the box with it once empty. */
function removeSessionInfoLine(line) {
  const info = line.parentElement;
  line.remove();
  if (info && info.id === SESSION_INFO_ID && !info.children.length) info.remove();
}

/**
 * Send a failed turn again (issue #410).
 *
 * It goes to the session the page knows now, which a procedure or roll may
 * have created before the connection went, and says it is a retry, so the
 * server carries on from what it had already run instead of running it twice.
 *
 * @param {object} pending - the in-flight turn failTurn was handed
 * @returns {boolean} true when the turn was sent
 */
function retryTurn(pending) {
  if (isStreaming) {
    uiNotify(`Wait for the ${roleName('ai', 'formal')} to finish this turn, then retry.`);
    return false;
  }
  if (inputEl.value === pending.text) inputEl.value = '';
  sendUserTurn(pending.displayText,
               { ...pending.body, session_id: sessionId, retry: true },
               pending.text);
  return true;
}

/**
 * Say why a turn failed, with a Retry button when it can be sent again.
 *
 * The notice stays until Retry or its dismiss button is used; nothing takes
 * it away on a timer.
 *
 * @param {string} message - what went wrong, in the player's words
 * @param {Function|null} retry - sends the turn again; returns true if it did
 */
function showFailure(message, retry) {
  if (!retry || typeof window.showNotice !== 'function') {
    uiNotify(message);
    return;
  }
  const notice = window.showNotice(message, 'error');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'notice-retry';
  button.textContent = 'Retry';
  button.addEventListener('click', () => {
    if (retry()) notice.remove();
  });
  notice.insertBefore(button, notice.querySelector('.notice-dismiss'));
}

/**
 * Write the server's notices for a turn into the chat (issues #374, #553).
 *
 * The server is speaking here, not the Game Master, so each notice is its own
 * block rather than a GM bubble (issue #339, item 11), and it stays put:
 * nothing dismisses it on a timer. Text, never markup — a notice can quote
 * what the model or the player wrote.
 *
 * @param {Element|null} where - the element the notices are appended to
 * @param {Array<string>|undefined} notices - what the server has to say
 */
function showNotices(where, notices) {
  if (!where || !Array.isArray(notices)) return;
  for (const notice of notices) {
    if (!notice) continue;
    const warning = document.createElement('div');
    warning.className = 'grounding-notice';
    warning.setAttribute('role', 'status');
    warning.textContent = `⚠️ ${notice}`;
    where.appendChild(warning);
  }
}

/**
 * End a turn that failed: say why, and give the player their message back.
 *
 * @param {string} reason - what went wrong, in the player's words
 * @param {boolean} recoverable - true when nothing of the reply had arrived,
 *   so the typed message can be restored and its bubble withdrawn. A turn
 *   that failed part-way keeps what streamed: the words are on screen and
 *   deleting them would be a second loss.
 */
function failTurn(reason, recoverable) {
  removeThinking();
  const pending = inFlightUserMessage;
  inFlightUserMessage = null;
  const retry = pending && pending.body ? () => retryTurn(pending) : null;
  if (recoverable && pending && pending.restore) {
    if (pending.div && pending.div.parentElement) {
      pending.div.parentElement.remove();
    }
    if (inputEl.value.trim()) {
      // The player already wrote their next move while the GM worked
      // (issue #398); putting the failed one back would erase it.
      showFailure(`${reason} Your message was: ${pending.text}`, retry);
    } else {
      inputEl.value = pending.text;
      showFailure(`${reason} Your message is back in the box — send it again.`, retry);
    }
  } else {
    showFailure(reason, retry);
  }
  setStreaming(false);
  if (recoverable && pending && pending.restore) { inputEl.focus(); }
}

/**
 * Say that a turn is still running on the server, or clear the line (issue #515).
 *
 * Part of the page, like the working line: it stays until the reply lands or
 * the turn fails, never on a timer.
 *
 * @param {string|null} text - what to say, or null to clear it
 */
function setTurnRunning(text) {
  const line = document.getElementById('gm-turn-running');
  if (!line) return;
  line.textContent = text || '';
  line.hidden = !text;
}

// ---------- the conversation as stored (issue #89) ----------
//
// Each entry the server renders carries the number of its turn
// (gm/_history_entries.html's data-history-turn). The page holds the latest
// turns, the earlier pages the reader loaded above them, and whatever it has
// written live since. To show the conversation as the server holds it now
// -- after a turn the page lost sight of, or a fight that wrote into the
// chat -- it asks for every turn from the last one it holds as rendered, and
// puts them in place of that turn and of everything written after it. A
// reload did this before, and threw away the earlier pages.

/** The attribute naming an entry's turn, as `dataset` reads it. */
const HISTORY_TURN_KEY = 'historyTurn';
/** The entries the server rendered, which carry it. */
const RENDERED_ENTRIES = ':scope > [data-history-turn]';
/** A "Show earlier" control (gm-history.js), which the page keeps. */
const EARLIER_CONTROL = '[data-earlier]';

/**
 * Whether ``child`` of the message list stays when the turns from ``since``
 * are put in place: a "Show earlier" control, or an entry of a turn before.
 * @param {Element} child
 * @param {number} since
 * @returns {boolean}
 */
function heldBeforeTurn(child, since) {
  if (child.matches(EARLIER_CONTROL)) return true;
  const turn = child.dataset[HISTORY_TURN_KEY];
  return turn !== undefined && Number(turn) < since;
}

/**
 * Show this session's conversation as the server holds it, in place.
 *
 * What the page wrote after it asked (a turn sent meanwhile) stays below
 * what comes back. The last reply gets its choice bar back, as on a load.
 * @returns {Promise<boolean>} whether the conversation was put in place.
 * @throws {Error} when it could not be fetched; the page is left as it was.
 */
async function showConversationAsStored() {
  if (!sessionId || !HISTORY_URL_TEMPLATE) return false;
  const marked = messagesEl.querySelectorAll(RENDERED_ENTRIES);
  const since = marked.length
    ? Number(marked[marked.length - 1].dataset[HISTORY_TURN_KEY]) : 0;
  // What the page held when it asked: only that is the answer's to replace.
  const heldWhenAsked = new Set(messagesEl.children);
  const url = `${HISTORY_URL_TEMPLATE.replace('{session_id}', String(sessionId))}?since=${since}`;
  const resp = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'text/html' } });
  if (!resp.ok) throw new Error(resp.statusText || `status ${resp.status}`);
  const holder = document.createElement('template');
  holder.innerHTML = (await resp.text()).trim();
  const fragment = holder.content;
  if (!fragment.children.length) return false;
  // Read before the replies are rendered away, as the page's load does.
  const lastReply = openReply(Array.from(fragment.children));
  fragment.querySelectorAll('[data-markdown]').forEach((element) => {
    element.innerHTML = renderMarkdown(element.textContent);
  });
  // Gone: what the page held then, from the turn asked for on. Anything it
  // wrote since (a turn sent meanwhile) stays, below what comes back; an
  // earlier page loaded meanwhile is held, above it.
  Array.from(messagesEl.children)
    .filter((child) => heldWhenAsked.has(child) && !heldBeforeTurn(child, since))
    .forEach((child) => child.remove());
  const below = Array.from(messagesEl.children)
    .find((child) => !heldWhenAsked.has(child) && !heldBeforeTurn(child, since)) || null;
  messagesEl.insertBefore(fragment, below);
  if (lastReply) offerChoices(lastReply.entry, lastReply.markdown);
  scrollToBottom();
  return true;
}

/**
 * Show a turn the page lost sight of, once the server has finished it.
 *
 * On the page of the session it saved into it is shown in place (issue #89):
 * the conversation as stored, the session's name and count, and the same
 * `gm-stream-done` a streamed turn ends with, so the side panel follows it.
 * A turn that saved into another session -- the first of a session this
 * page had not got yet -- is shown by going to it: a page with no session
 * has no loaded pages to lose.
 * @param {{session_id: (number|null), session_name: (string|undefined),
 *   message_count: (number|undefined), message_count_label: (string|undefined)}} finished
 *   - the turn's state, as gm:turn answers it
 */
async function showFinishedTurn(finished) {
  const target = finished.session_id || sessionId;
  if (!target || target !== sessionId) {
    pageNavigation.go(target
      ? `${window.location.pathname}?session=${encodeURIComponent(target)}`
      : window.location.pathname);
    return;
  }
  removeThinking();
  inFlightUserMessage = null;
  try {
    await showConversationAsStored();
  } catch (err) {
    setStreaming(false);
    showFailure(`Your turn finished, but its reply could not be shown: ${err.message}.`,
                () => { showFinishedTurn(finished); return true; });
    return;
  }
  refreshSessionAfterTurn(
    target, finished.session_name, finished.message_count, finished.message_count_label,
  );
  setStreaming(false);
  document.dispatchEvent(new CustomEvent('gm-stream-done', { detail: finished }));
}

// Where this tab remembers a turn it started before there was a session to
// pin it to (issue #650).
//
// A turn sent from a blank page keeps `session_id = NULL` for the whole of
// its run, so the server cannot tell which page started it. It used to hand
// every blank page whatever session-less turn the player had running: a
// second tab opened to start a different game was read-only until the first
// tab's turn landed, and was then navigated into the first tab's session.
// sessionStorage belongs to one tab, so the page that sent the turn is the
// only one that waits for it, and a blank tab is free to start a new game —
// which is what the server already allowed, since claim_turn never refuses a
// session-less turn. Once the session exists the server owns the resume
// again: a session's turn belongs to the session, whichever page shows it.
const OWN_TURN_KEY = 'gmOwnSessionlessTurn';

/** This tab's session-less turn, or null. Storage may be barred; say so. */
function ownTurn() {
  try {
    const held = window.sessionStorage.getItem(OWN_TURN_KEY);
    return held ? JSON.parse(held) : null;
  } catch (err) {
    console.warn(`Could not read this tab's running GM turn: ${err.message}`);
    return null;
  }
}

/**
 * Remember a turn this tab started before its session existed (issue #650).
 *
 * @param {number|string} turnId - the turn the server named in X-GM-Turn
 * @param {string} message - what was sent, to say what is being waited for
 */
function rememberOwnTurn(turnId, message) {
  try {
    window.sessionStorage.setItem(OWN_TURN_KEY, JSON.stringify({ id: turnId, message }));
  } catch (err) {
    // Only the resume after a reload is lost; the turn itself is the
    // server's and runs to the end regardless.
    console.warn(`Could not remember this tab's running GM turn: ${err.message}`);
  }
}

/** Forget it: it has landed, failed, or has a session of its own now. */
function forgetOwnTurn() {
  try {
    window.sessionStorage.removeItem(OWN_TURN_KEY);
  } catch (err) {
    console.warn(`Could not forget this tab's running GM turn: ${err.message}`);
  }
}

/**
 * Ask the server where a turn stands (issue #515).
 *
 * @param {number|string} turnId - the turn to ask about
 * @returns {Promise<object>} the server's `{state, session_id, error}`
 * @throws {Error} carrying `status` when the server answered with one
 */
async function fetchTurnState(turnId) {
  const url = TURN_URL_TEMPLATE.replace('{turn_id}', String(turnId));
  const resp = await fetch(url, { credentials: 'same-origin' });
  if (!resp.ok) {
    const failure = new Error(`status ${resp.status}`);
    failure.status = resp.status;
    throw failure;
  }
  return resp.json();
}

// Set by stopWaitingForTurns, which nothing on the page calls: a wait ends
// when its turn lands, or with the page. The Jest suites outlive the page.
// They load chat.js afresh for each test into one jsdom, and a wait left
// running there asks after its turn with the next test's fetch mock, and can
// do that test's work for it (#25).
let turnWaitsStopped = false;
// The pauses waits are in before they next ask, so stopping can end them at
// once rather than leave timers behind. A page can hold more than one wait:
// resumeOwnTurn asks after its turn before anything sets isStreaming, so a
// turn sent meanwhile can be lost from view and waited on alongside it.
const turnWaitPauses = new Set();

/** End every wait for a running turn on this page, now or at its next step. */
function stopWaitingForTurns() {
  turnWaitsStopped = true;
  for (const pause of turnWaitPauses) {
    clearTimeout(pause.timer);
    pause.wake();
  }
  turnWaitPauses.clear();
}

/**
 * Wait for a turn the server is running without this page (issue #515).
 *
 * The turn was started and runs to the end whether or not anyone listens, so
 * the page asks after it until it lands, then shows the session with the
 * reply in it. A turn that failed on the server takes the usual failed-turn
 * path: the reason, and the player's message handed back.
 *
 * @param {number|string} turnId - the running turn
 * @param {object|null} pending - the turn as sendUserTurn remembered it
 */
async function awaitRunningTurn(turnId, pending) {
  isStreaming = true;
  sendBtn.disabled = true;
  setWorkingStatus(null);
  while (true) {
    await new Promise((resolve) => {
      const pause = { wake: resolve };
      pause.timer = setTimeout(() => { turnWaitPauses.delete(pause); resolve(); }, TURN_POLL_MS);
      turnWaitPauses.add(pause);
    });
    if (turnWaitsStopped) return;
    let data;
    try {
      data = await fetchTurnState(turnId);
    } catch (err) {
      if (turnWaitsStopped) return;
      if (err.status === 404) {
        // There is no such turn to wait for. Going on asking would leave
        // the page locked for good, with Send disabled and nothing coming
        // (issue #650).
        forgetOwnTurn();
        setTurnRunning(null);
        inFlightUserMessage = pending;
        failTurn('That turn is no longer on the server.', true);
        return;
      }
      // The network the stream was lost on may still be down; the turn is
      // safe on the server either way, so the page keeps asking.
      console.warn(`Could not ask after GM turn ${turnId}: ${err.message}`);
      continue;
    }
    if (turnWaitsStopped) return;
    if (data.state === 'running') continue;
    forgetOwnTurn();
    setTurnRunning(null);
    if (data.state === 'finished') {
      showFinishedTurn(data);
      return;
    }
    inFlightUserMessage = pending;
    failTurn(`That turn did not finish: ${data.error || 'the server gave no reason'}.`, true);
    return;
  }
}

/**
 * Pick up the session-less turn this tab started, if it is still running.
 *
 * Asked before the page locks itself, so a tab that comes back to a turn
 * that finished, failed or was cleaned up while it was away is usable
 * straight away rather than waiting on something that will never arrive
 * (issue #650).
 *
 * @param {object} remembered - `{id, message}` as rememberOwnTurn stored it
 */
async function resumeOwnTurn(remembered) {
  let data;
  try {
    data = await fetchTurnState(remembered.id);
  } catch (err) {
    if (turnWaitsStopped) return;
    if (err.status === 404) {
      // The record is gone -- cleaned up, or never this player's. There is
      // nothing to come back for, so the page is simply usable.
      forgetOwnTurn();
      return;
    }
    // Something else is wrong, and the turn may well still be running. The
    // page stays usable and keeps the turn, so a later load can try again.
    console.warn(`Could not ask after GM turn ${remembered.id}: ${err.message}`);
    return;
  }
  if (turnWaitsStopped) return;
  if (data.state === 'finished') {
    forgetOwnTurn();
    showFinishedTurn(data);
    return;
  }
  if (data.state !== 'running') {
    forgetOwnTurn();
    showFailure(`That turn did not finish: ${data.error || 'the server gave no reason'}.`, null);
    return;
  }
  setTurnRunning(`The ${roleName('ai', 'formal')} is still working on your last message ("${remembered.message}"). ` +
                 'The reply will appear here when it is ready.');
  awaitRunningTurn(remembered.id, {
    text: remembered.message,
    displayText: remembered.message,
    body: { session_id: null, message: remembered.message },
    div: null,
    restore: true,
  });
}

/**
 * The page lost a stream the server had already started (issue #515).
 *
 * Not a failure: the turn carries on without the page. The words so far stay
 * on screen, and the reply appears when the turn is saved.
 *
 * @param {number|string} turnId - the turn the lost stream belonged to
 */
function turnLostFromView(turnId) {
  removeThinking();
  const pending = inFlightUserMessage;
  inFlightUserMessage = null;
  setTurnRunning(`The connection to the ${roleName('ai', 'formal')} dropped, but your turn is still ` +
                 'running. The reply will appear here when it is ready.');
  awaitRunningTurn(turnId, pending);
}

async function streamMessage(body) {
  setTurnRunning(null);
  setStreaming(true);
  addThinking();

  let contentDiv = null;
  let fullText = '';
  // A GM roll (issue #363) closes the paragraph the model was writing and
  // opens a fresh one after the dice, so the transcript reads prose → dice →
  // prose. Once any have landed the DOM already holds the whole reply in
  // pieces, so the done frame must not re-render it as one block.
  let gmRollCount = 0;

  /**
   * Show server-computed chip lines, then continue the reply beneath them.
   *
   * @param {string[]} lines Chip text, already formatted by the server.
   * @returns {Element} The block the GM's narration carries on in.
   */
  function showServerChips(lines) {
    if (!contentDiv) {
      removeThinking();
      contentDiv = addMessage('assistant', '');
    }
    const parent = contentDiv.parentElement;
    for (const line of lines) {
      if (!line) continue;
      gmRollCount += 1;
      const chip = document.createElement('div');
      chip.className = 'dice-roll';
      chip.textContent = line;
      parent.appendChild(chip);
    }
    // The narration that follows belongs after the chips, so the GM carries
    // on in a new block rather than above the outcome it was handed.
    const nextDiv = document.createElement('div');
    nextDiv.className = 'message-content';
    parent.appendChild(nextDiv);
    fullText = '';
    scrollToBottom();
    return nextDiv;
  }

  // The turn the server started for this send, from the response header, so
  // a stream lost after that is known to be still running (issue #515).
  let turnId = null;

  // The largest elapsed count the server has sent this turn (issue #569), so
  // the seconds on the status line only ever climb.
  let elapsedShown = 0;

  // The server's last word for what the turn is doing, without its seconds.
  // A token puts it back on the line, over a step this page named itself;
  // the page has no word of its own for writing (tarmar-studio #251).
  let serverActivity = null;

  try {
    const resp = await postWithCsrf(STREAM_URL, csrfToken(),
                                    { ...body, mode: sessionMode });

    if (!resp.ok) {
      failTurn(await failureReason(resp), true);
      return;
    }
    if (resp.headers && typeof resp.headers.get === 'function') {
      turnId = resp.headers.get('X-GM-Turn');
      // A turn sent from a blank page has no session to be found by, so this
      // tab remembers it and nobody else does (issue #650).
      if (turnId && !sessionId) rememberOwnTurn(turnId, body.message || '');
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // Process complete SSE events
      const lines = buffer.split('\n');
      buffer = lines.pop(); // Keep incomplete line in buffer

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        const jsonStr = line.slice(6);
        let data;
        try {
          data = JSON.parse(jsonStr);
        } catch {
          continue;
        }

        // A procedure or roll can create the session mid-turn, and its frame
        // names it, so a turn that breaks after that retries into the same
        // session rather than a new one (issue #410).
        if (data.session_id) {
          adoptSessionId(data.session_id, {
            name: data.session_name,
            rowHtml: data.session_row_html,
            optionHtml: data.session_menu_option_html,
          });
        }

        // A frame carrying an `error` key is a failure however short the
        // reason is: an exception raised with no arguments used to stream
        // {"error": ""}, which `if (data.error)` read as no failure at all,
        // and the page waited for a done frame that never comes (#663).
        if ('error' in data) {
          // A turn the time budget cut short says what the server had
          // already worked out for it (issue #553): those dice fell and that
          // ledger stands, so the notice goes into the chat beside the chips
          // rather than vanishing with the failure banner. It is written
          // where the reply was being written when there is one, and at the
          // end of the chat when the turn was cut before a word arrived.
          showNotices(contentDiv ? contentDiv.parentElement : messagesEl, data.notices);
          failTurn(data.error || `The ${roleName('ai', 'formal')} stopped without saying why.`,
                   contentDiv === null);
          return;
        }

        // What the GM is doing when nothing is arriving to show (issue #569):
        // reading, deciding, running a step, or writing (issues #590, #251). The words are the
        // server's own and are shown as text, never as markup. A frame
        // carrying `elapsed` says how long the turn has been going, which is
        // how a slow plan shows it is alive. A frame carrying `busy` is a
        // turn waiting behind other tables' turns for the one model, and
        // that whole line, the server's, is shown instead (issue #64).
        if (data.status) serverActivity = data.status;
        if (data.busy) {
          showStatusLine(data.busy);
        } else if (data.status) {
          let working = data.status;
          const seconds = Math.floor(Number(data.elapsed));
          if (Number.isFinite(seconds) && seconds > 0) {
            if (seconds > elapsedShown) elapsedShown = seconds;
            working = `${working}, ${elapsedShown}s`;
          }
          setWorkingStatus(working);
        }

        if (data.token) {
          if (!contentDiv) {
            removeThinking();
            contentDiv = addMessage('assistant', '');
          }
          fullText += data.token;
          if (serverActivity) setWorkingStatus(serverActivity);
          contentDiv.innerHTML = renderMarkdown(fullText);
          scrollToBottom();
        }

        // The server rolled dice the GM asked for mid-reply (issue #363).
        // The line is built server-side and shown verbatim — textContent,
        // never innerHTML, and never a number this page worked out.
        if (data.gm_roll) {
          contentDiv = showServerChips([data.gm_roll.line || '']);
          setWorkingStatus('rolling dice');
        }

        // The server ran a rules procedure the GM asked for (issue #370):
        // a year of prior experience and its survival check. Same chips, same
        // rule — every line is built server-side and shown verbatim, so a
        // death is visible as dice, modifier, target and verdict rather than
        // arguable from the prose beside it.
        if (data.procedure) {
          contentDiv = showServerChips(data.procedure.lines || []);
          setWorkingStatus(data.procedure.label || 'running a rules procedure');
          // The step changed a character's record as it ran (issue #571), so
          // the side panel refetches it now rather than after the reply.
          document.dispatchEvent(new CustomEvent('gm-stream-procedure', { detail: data }));
        }

        if (data.done) {
          if (!contentDiv) {
            removeThinking();
            contentDiv = addMessage('assistant', '');
          }
          if (gmRollCount === 0) {
            // Final render with clean response
            contentDiv.innerHTML = renderMarkdown(data.full_response || fullText);
          } else {
            // The reply is already on screen in pieces around its dice; only
            // the block being written when the stream ended needs re-rendering.
            contentDiv.innerHTML = renderMarkdown(fullText);
          }

          // A /roll done frame carries the authoritative dice the server
          // rolled (issue #175) — show the actual faces ahead of the GM's
          // narration, which may mangle or omit them. textContent, never
          // innerHTML: the expression echoes user input.
          if (data.roll) {
            const rollDiv = document.createElement('div');
            rollDiv.className = 'dice-roll';
            // gm.messages.player_roll_line writes the same words for a
            // reload (issue #838).
            rollDiv.textContent =
              `🎲 ${data.roll.expression}: [${data.roll.rolls}] = ${data.roll.total}`;
            contentDiv.parentElement.insertBefore(rollDiv, contentDiv);
          }
          // A hidden grounding block the server could not build this turn
          // (issue #374). The turn survived without it — better than the 500
          // that used to end the session — but the reply was written with
          // less than the usual grounding, and only the player can judge what
          // that costs, so it is said plainly. The server is speaking here,
          // not the Game Master, so it is its own block rather than a GM
          // bubble (issue #339, item 11), and it stays put: nothing dismisses
          // it on a timer.
          showNotices(contentDiv.parentElement, data.notices);
          offerChoices(contentDiv.parentElement, data.full_response || fullText);
          scrollToBottom();

          if (data.session_id) {
            refreshSessionAfterTurn(
              data.session_id, data.session_name, data.message_count, data.message_count_label,
            );
          }

          // The side panel's tabs react to the finished reply — the Map tab
          // follows the `map` a done frame may carry (issue #343). One event
          // for all of them, after the URL holds the session id, so a
          // listener keying on the session sees the right one.
          document.dispatchEvent(new CustomEvent('gm-stream-done', { detail: data }));
        }
      }
    }
  } catch (err) {
    if (turnId) {
      // The server had started the turn, and it runs to the end without us
      // (issue #515): the page lost sight of it, nothing failed.
      turnLostFromView(turnId);
      return;
    }
    failTurn(`The connection to the ${roleName('ai', 'formal')} broke: ${err.message}.`,
             contentDiv === null);
    return;
  }

  inFlightUserMessage = null;
  setStreaming(false);
}

function handleSubmit(e) {
  e.preventDefault();
  // Saving the transcript never touches the GM, so it works mid-turn (issue #397).
  const typed = inputEl.value.trim();
  if (/^\/review(\s|$)/i.test(typed)) {
    inputEl.value = '';
    sendForReview(typed.slice('/review'.length).trim());
    return false;
  }
  if (inputEl.value.trim().toLowerCase() === '/transcript') {
    inputEl.value = '';
    downloadTranscript();
    return false;
  }
  if (isStreaming) return false;

  const message = inputEl.value.trim();
  if (!message) return false;

  inputEl.value = '';

  // Check for slash commands
  if (message.startsWith('/')) {
    const parts = message.split(/\s+/, 2);
    const cmd = parts[0].toLowerCase();
    const arg = message.slice(parts[0].length).trim();

    if (cmd === '/roll') {
      const expr = arg || '3d6';
      sendUserTurn(`/roll ${expr}`,
                   { session_id: sessionId, message: expr, command: 'roll' });
      return false;
    }
    if (cmd === '/state') {
      sendUserTurn('/state', { session_id: sessionId, command: 'state' });
      return false;
    }
    if (cmd === '/rules') {
      if (!arg) {
        // The app telling the player how to use a command is not the Game
        // Master speaking (issue #339, item 11): it is a notice, and it
        // does not go in the transcript.
        uiNotify('Usage: /rules <question>', 'info');
        inputEl.value = message;
        return false;
      }
      sendUserTurn(`/rules ${arg}`,
                   { session_id: sessionId, message: arg, command: 'rules' });
      return false;
    }
    // Rename is what the button is called (issue #339, item 10); /save is
    // kept for the hands that learned it (issue #830).
    if (cmd === '/rename' || cmd === '/save') {
      promptSave(arg);
      return false;
    }
    if (cmd === '/fight') {
      // The Battle tab owns the fight (gm-panel-battle.js, issue #345):
      // it posts, reports in the tab, and reloads on the session.
      window.gmPanelBattle.startFight(arg);
      return false;
    }
    if (cmd === '/help') {
      showHelp();
      return false;
    }
  }

  sendUserTurn(message, { session_id: sessionId, message });

  return false;
}

async function sendCommand(command, defaultArg) {
  // Saving the transcript never touches the GM, so it works mid-turn (issue #397).
  if (command === 'transcript') {
    downloadTranscript();
    return;
  }
  // Sending for review reads what the server stored, so it works mid-turn too.
  if (command === 'review') {
    promptReview();
    return;
  }
  if (isStreaming) return;

  if (command === 'roll') {
    // The dice expression is asked for in the page's own panel rather than
    // the browser's prompt() (issue #339, item 9).
    const expr = await uiPrompt('Dice expression:', {
      defaultValue: defaultArg || '3d6',
      confirmLabel: 'Roll',
      placeholder: '3d6, 2d6+3',
    });
    if (!expr) return;
    sendUserTurn(`/roll ${expr}`,
                 { session_id: sessionId, message: expr, command: 'roll' });
  } else if (command === 'state') {
    sendUserTurn('/state', { session_id: sessionId, command: 'state' });
  }
}

/**
 * Download the whole session as a text file, for debugging (issue #389).
 *
 * Nothing is sent to the GM and nothing enters the chat: the file comes
 * from what the server stored, hidden entries and turn records included,
 * which is the one version of the conversation a model cannot misquote.
 * The page fetches the file and hands it to the browser to save, so it
 * stays where it is and can say whether the download worked.
 */
/**
 * Ask what Claude should look at, then send the session (issue #402).
 */
async function promptReview() {
  const note = await uiPrompt('What should Claude look at?', {
    defaultValue: '',
    confirmLabel: 'Send to Claude',
    placeholder: 'the twins merged, the death went unnoticed…',
  });
  if (note === null || note === undefined) return;
  sendForReview(note);
}

/**
 * Send this session to Claude for review, frozen as it stands (issue #402).
 *
 * The server stores the whole session with the note; a reviewer on the
 * Mac Studio picks it up within a minute or so. The notice says where the
 * findings will appear, and stays until the player closes it.
 *
 * @param {string} note - what Claude should look at; may be empty.
 */
async function sendForReview(note) {
  if (!CHAT_CONFIG.reviewUrl) {
    uiNotify(filledWords(CHAT_CONFIG.reviewGameMasterOnly), 'info');
    return;
  }
  if (!sessionId) {
    uiNotify('There is nothing to send yet: this session has no messages.', 'info');
    return;
  }
  let response;
  try {
    response = await postWithCsrf(CHAT_CONFIG.reviewUrl, csrfToken(), { session_id: sessionId, note });
  } catch (err) {
    uiNotify(`The session could not be sent to Claude: ${err.message}.`);
    return;
  }
  if (!response.ok) {
    uiNotify(`The session could not be sent to Claude: ${await failureReason(response)}`);
    return;
  }
  const data = await response.json();
  uiNotify(
    `Sent to Claude as review #${data.review_id}. The findings will appear at ${data.url} once Claude has reviewed it.`,
    'info',
  );
}

/**
 * Where this session's transcript downloads from (issue #436).
 *
 * Filled in from the live session id rather than read from a URL fixed when
 * the page loaded, so a session this page started has one without a reload.
 *
 * @returns {string|null} the download URL, or null before any session exists
 */
function transcriptUrl() {
  if (!sessionId) return null;
  return CHAT_CONFIG.transcriptUrlTemplate.replace('{session_id}', String(sessionId));
}

async function downloadTranscript() {
  if (!transcriptUrl()) {
    uiNotify('There is nothing to download yet: this session has no messages.', 'info');
    return;
  }
  // Fetched and saved from the page (issue #397). Pointing the location at
  // the URL downloaded once and then did nothing in Safari, and the page
  // could never say whether it had worked; this way every press is a real
  // request whose outcome the player is told.
  let response;
  let blob;
  try {
    response = await fetch(transcriptUrl(), { credentials: 'same-origin' });
    if (!response.ok) {
      uiNotify(`The transcript could not be downloaded: the server answered ${response.status}.`);
      return;
    }
    blob = await response.blob();
  } catch (err) {
    uiNotify(`The transcript could not be downloaded: ${err.message}.`);
    return;
  }
  const disposition = response.headers.get('Content-Disposition') || '';
  const named = disposition.match(/filename="?([^";]+)"?/i);
  const filename = named ? named[1] : `gm-session-${sessionId}.txt`;
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.hidden = true;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Released once the browser has taken the file: revoking in the same tick
  // cancels the save in some browsers. Cleanup only, nothing on screen.
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  uiNotify(`Transcript saved as ${filename}.`, 'info');
}

// ---------- naming a session (issue #339, item 10) ----------
//
// The name lives in a field on the page and saves on blur like every other
// editable field in the studio. Everything below exists so the rest of the
// page agrees with it without a reload: the sidebar entry and the mobile
// picker are rendered from the same name, so they are updated in place when
// it changes. The old path renamed through prompt() and then called
// location.reload(), which threw away the confirmation it had just written
// and anything half-typed in the input.

const sessionNameField = document.getElementById('session-name');

/**
 * Show a session's new name everywhere the page already shows it.
 * textContent throughout: a session name is whatever its owner typed.
 * @param {number|string} id - the session's id
 * @param {string} name - the stored name, as the server confirmed it
 */
function applySessionName(id, name) {
  const key = String(id);
  const entry = document.querySelector(
    `.${SESSION_ITEM_CLASS}[data-id="${key}"] .session-name`,
  );
  if (entry) entry.textContent = name;
  const option = document.querySelector(
    `#${SESSION_MENU_ID} option[value="${key}"]`,
  );
  if (option) {
    option.dataset.name = name;
    option.textContent = mobileOptionLabel(option);
  }
  // Looked up now, not at load: a session created by this page's first
  // message has a field the page made after it loaded (issue #704).
  const field = document.getElementById('session-name');
  if (field && field.dataset.sessionId === key) {
    field.value = name;
  }
}

/**
 * The mobile picker's words for a session, as the server renders them:
 * "name — date (count)".
 * @param {HTMLOptionElement} option - the session's option
 * @returns {string}
 */
function mobileOptionLabel(option) {
  const railName = document.querySelector(
    `.${SESSION_ITEM_CLASS}[data-id="${option.value}"] .session-name`,
  );
  const name = option.dataset.name
    || (railName && railName.textContent)
    || option.textContent;
  const started = option.dataset.started;
  const count = option.dataset.messageCount;
  const dated = started ? `${name} \u2014 ${started}` : name;
  return count ? `${dated} (${count})` : dated;
}

/**
 * Write each mobile-picker option's date in the viewer's zone (issue #62).
 *
 * An <option> cannot hold a <time> element, so the server writes the UTC date
 * in its label and the instant in data-started-at, and this puts the words
 * local-time.js would have written back through the same label.
 * @param {ParentNode} [scope] - Defaults to the whole document.
 */
function localiseSessionOptions(scope) {
  if (typeof window.formatLocalTime !== 'function') return;
  (scope || document).querySelectorAll(`#${SESSION_MENU_ID} option[data-started-at]`)
    .forEach((option) => {
      const local = window.formatLocalTime(option.dataset.startedAt, 'date');
      if (!local) return;
      option.dataset.started = local;
      option.textContent = mobileOptionLabel(option);
    });
}

// chat.html loads this script before base.html's local-time.js, so on a page
// still loading the renderer does not exist yet: wait for the document.
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => localiseSessionOptions(document));
} else {
  localiseSessionOptions(document);
}
if (window.picker) {
  // A search or a page turn replaces the options with the server's own.
  document.addEventListener(window.picker.PAINTED_EVENT, (event) => {
    localiseSessionOptions(event.target);
  });
}

/**
 * After a turn, show the session as the server now holds it (issue #829):
 * the name its first reply gave it and how many messages it has. A session
 * made before its first message -- by attaching a character -- was left
 * reading "New Session" and "0 msgs" beside a finished reply until the page
 * was reloaded. The name field is left alone while someone is typing in it.
 * @param {number|string} id - the session's id
 * @param {string} [name] - its stored name, from the done frame
 * @param {number} [count] - its visible messages, from the done frame
 * @param {string} [countLabel] - the count as the server words it ("2 msgs"),
 *   so the page words none of its own (#62)
 */
function refreshSessionAfterTurn(id, name, count, countLabel) {
  const key = String(id);
  if (name) {
    const field = document.getElementById('session-name');
    const typing = field && field.dataset.sessionId === key
      && document.activeElement === field;
    if (!typing) applySessionName(key, name);
  }
  if (typeof count !== 'number') return;
  const counted = document.querySelector(
    `.${SESSION_ITEM_CLASS}[data-id="${key}"] .session-count`,
  );
  if (counted && countLabel) counted.textContent = countLabel;
  const option = document.querySelector(
    `#${SESSION_MENU_ID} option[value="${key}"]`,
  );
  if (option) {
    option.dataset.messageCount = String(count);
    option.textContent = mobileOptionLabel(option);
  }
}

/**
 * Rename the active session and show the result in place.
 * @param {string} name - the new name
 * @returns {Promise<boolean>} whether the rename stuck
 */
async function renameSession(name) {
  try {
    const resp = await postWithCsrf(SAVE_URL, csrfToken(), {
      session_id: sessionId,
      name,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
      uiNotify(`Rename failed: ${data.error || resp.statusText}`);
      return false;
    }
    applySessionName(sessionId, data.name);
    return true;
  } catch (err) {
    uiNotify(`Rename failed: ${err.message}`);
    return false;
  }
}

/**
 * The Rename button, and `/save [name]`.
 *
 * With a name, it renames. Without one it sends the player to the name
 * field, which is the control that does this now — rather than opening a
 * dialog that duplicates it.
 * @param {string} [name] - the new name, when the command carried one
 */
async function promptSave(name) {
  if (!sessionId) {
    uiNotify(
      'There is no session yet — send a message first, and it will be named '
      + 'after what you said.',
      'info',
    );
    return;
  }
  if (name) {
    if (await renameSession(name)) {
      uiNotify(`Session renamed to "${name}".`, 'success');
    }
    return;
  }
  if (sessionNameField) {
    // On a phone the field may be folded behind Tools (issue #206).
    setSessionToolsOpen(true);
    sessionNameField.focus();
    sessionNameField.select();
    return;
  }
  // A session created during this page load has no field yet (it renders on
  // the next load); ask for the name in the page's own panel meanwhile.
  const typed = await uiPrompt('Session name:', { confirmLabel: 'Rename' });
  if (!typed) return;
  if (await renameSession(typed)) {
    uiNotify(`Session renamed to "${typed}".`, 'success');
  }
}

// The name field autosaves through the shared loop (autosave.js), so its
// saving/saved/error states are the studio's, not a second set invented
// here. gm_save is addressed by session id, which is what buildBody says.
if (sessionNameField && typeof initAutosave === 'function') {
  initAutosave({
    updateUrl: SAVE_URL,
    buildBody: (field, value) => ({ session_id: sessionId, [field]: value }),
    onSuccess: (field, value, data) => applySessionName(sessionId, data.name || value),
  });
}

// ---------- the mode control (issues #353, #372, #89) ----------
//
// The select posts its form and paints the page from the mode the server
// stored, in place: a form post answered with a redirect threw away the
// earlier turns the reader had loaded. Each option carries the words its
// mode puts on the page (gm/chat.html, from gm.models), so nothing here
// words a mode.

const modeSelect = document.getElementById('gm-mode-select');

/**
 * Paint the page in ``mode``: the indicator's name and line, the select,
 * the message box's invitation and the empty chat's opening line, from the
 * option's own words. A page with no session yet keeps the mode in its
 * address, as the server's redirect did, so a reload shows it too.
 * @param {string} mode - the mode the server stored
 * @returns {boolean} false when the control offers no such mode
 */
function paintMode(mode) {
  const option = modeSelect
    && Array.from(modeSelect.options).find((candidate) => candidate.value === mode);
  if (!option) return false;
  modeSelect.value = mode;
  sessionMode = mode;
  const indicator = document.getElementById('gm-mode-indicator');
  const name = indicator && indicator.querySelector('.gm-mode-name');
  if (name) name.textContent = option.textContent;
  const note = indicator && indicator.querySelector('.gm-mode-note');
  if (note) note.textContent = option.dataset.description;
  inputEl.placeholder = option.dataset.placeholder;
  const opening = document.getElementById('gm-mode-opening');
  if (opening) opening.textContent = option.dataset.opening;
  if (!sessionId) {
    const url = new URL(window.location);
    url.searchParams.set('mode', mode);
    history.replaceState(null, '', url);
  }
  return true;
}

/**
 * Change the session's mode to the one the select names, and paint it.
 *
 * The session is the one the page knows now, which its first message may
 * have made after the form was rendered without one. A refusal is said in a
 * notice and the select goes back to the mode in force.
 * @returns {Promise<boolean>} whether the mode was changed
 */
async function switchMode() {
  const form = modeSelect.form;
  const inForce = sessionMode;
  const body = new FormData(form);
  if (sessionId) body.set('session_id', String(sessionId));
  modeSelect.disabled = true;
  try {
    const resp = await fetch(form.action, {
      method: 'POST',
      body,
      credentials: 'same-origin',
      headers: { 'X-CSRFToken': csrfToken(), ...SCRIPT_CALLER_HEADERS },
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
      paintMode(inForce);
      uiNotify(`The mode could not be changed: ${data.error || resp.statusText}`);
      return false;
    }
    return paintMode(data.mode);
  } catch (err) {
    paintMode(inForce);
    uiNotify(`The mode could not be changed: ${err.message}`);
    return false;
  } finally {
    modeSelect.disabled = false;
  }
}

if (modeSelect) modeSelect.addEventListener('change', switchMode);

function newSession() {
  pageNavigation.go(window.location.pathname);
}

/**
 * Delete a GM session (issue #115: the gm_delete endpoint had no UI caller).
 *
 * The confirmation names the date as well as the name (issue #705). A session
 * is named after its first message, so two games opened with the same opening
 * line produced two identical questions and which one was about to go was a
 * guess.
 *
 * @param {number} id - Session id (GMSession pk)
 * @param {string} name - Session name, for the confirmation prompt
 * @param {string} [started] - The session's date, as the rail shows it
 */
async function deleteSession(id, name, started) {
  const named = name ? `"${name}"` : 'this session';
  const label = started ? `${named}, started ${started}` : named;
  const confirmed = await uiConfirm(`Delete ${label}? This can't be undone.`, {
    danger: true,
    confirmLabel: 'Delete',
  });
  if (!confirmed) return;

  try {
    const resp = await postWithCsrf(DELETE_URL, csrfToken(), { session_id: id });
    const data = await resp.json();
    if (!resp.ok || !data.ok) {
      uiNotify(`Delete failed: ${(data && data.error) || resp.statusText}`);
      return;
    }
    if (id === sessionId) {
      // Deleted the active session — drop back to a blank chat.
      pageNavigation.go(window.location.pathname);
    } else {
      removeDeletedSession(id);
    }
  } catch (err) {
    uiNotify(`Delete failed: ${err.message}`);
  }
}

/**
 * Take another session the reader deleted off the page, which otherwise
 * stays as it is (issue #15): a reload threw away every earlier page of the
 * chat and of the resolved threads the reader had loaded.
 *
 * Its entry leaves the rail and the menu at once, and each picker then asks
 * the server again for the page it shows, so the page fills back up and its
 * count is the server's. The line saying this session continues the deleted
 * one goes, as the server no longer renders it (continued_from is cleared).
 * The offer to continue a campaign is the one place the server chose the
 * session, so an offer of the deleted one is asked for again by reloading;
 * it is shown only on a page with no history, so nothing loaded is lost.
 * @param {number} id - the deleted session
 */
function removeDeletedSession(id) {
  const key = String(id);
  const offered = document.querySelector('#gm-campaign-continue input[name="session_id"]');
  if (offered && offered.value === key) {
    pageNavigation.reload();
    return;
  }
  const continued = document.getElementById('gm-session-continued');
  if (continued && continued.dataset.continuedFrom === key) removeSessionInfoLine(continued);
  document.querySelectorAll(
    `.${SESSION_ITEM_CLASS}[data-id="${key}"], #${SESSION_MENU_ID} option[value="${key}"]`,
  ).forEach((element) => element.remove());
  if (!window.picker) return;
  sessionPickers().forEach((picker) => {
    window.picker.loadPage(picker, window.picker.shownPage(picker));
  });
}

/**
 * The /help table, for the account reading it (issue #830).
 *
 * Built from what this page offers: /review only where the page carries the
 * review endpoint, which the server sets for a Game Master alone, so a
 * player is not offered a command that would refuse them. The rename row
 * names the command after the button, Rename.
 * @returns {string} markdown
 */
function helpTable() {
  const rows = [
    ['`/roll NdN`', 'Roll dice (e.g., /roll 3d6, /roll 2d6+3)'],
    ['`/state`', `Ask the ${roleName('ai', 'formal')} to summarize current game state`],
    ['`/transcript`', 'Download this whole session as a text file, for debugging'],
  ];
  if (CHAT_CONFIG.reviewUrl) {
    rows.push(['`/review <what to look at>`', 'Send this session to Claude for review']);
  }
  rows.push(
    ['`/rules <question>`', 'Precise rules lookup (slower)'],
    ['`/fight [foes]`', `Take the fight to the hex board (name the foes, or let the ${roleName('ai', 'formal')})`],
    ['`/rename <name>` (or `/save`)', 'Rename this session'],
    ['`/help`', 'Show this help'],
  );
  const lines = rows.map(([command, what]) => `| ${command} | ${what} |`);
  return ['**Commands**', '', '| Command | Description |', '|---------|-------------|', ...lines]
    .join('\n');
}

function showHelp() {
  const help = helpTable();

  addMessage('assistant', help, { isMarkdown: true });
}

// A reloaded session whose last message is a GM choice prompt gets its bar
// back (issue #342). Runs here, after every definition it depends on.
if (lastHistoryReply) {
  offerChoices(lastHistoryReply.entry, lastHistoryReply.markdown);
}

// A turn this session was still running when the page loaded (issue #515):
// the page was reloaded, or came back after losing the stream. Its reply is
// saved on the server whether or not the page watches; the page says so and
// shows it when it lands.
if (RUNNING_TURN) {
  setTurnRunning(`The ${roleName('ai', 'formal')} is still working on your last message ("${RUNNING_TURN.message}"). ` +
                 'The reply will appear here when it is ready.');
  awaitRunningTurn(RUNNING_TURN.id, {
    text: RUNNING_TURN.message,
    displayText: RUNNING_TURN.message,
    body: { session_id: sessionId, message: RUNNING_TURN.message },
    div: null,
    restore: true,
  });
} else if (!sessionId) {
  // A blank page waits only for a turn it started itself (issue #650). The
  // server offers no running turn here, because a session-less turn names no
  // session and so cannot be told from another tab's.
  const remembered = ownTurn();
  if (remembered) resumeOwnTurn(remembered);
}

// Scroll to bottom on load
scrollToBottom();

// --- The page's controls, wired here rather than by inline handlers --------
// The page runs under a Content-Security-Policy whose script-src admits no
// inline script (issue #178), so no control in gm/chat.html or its partials
// carries an onclick, onchange or onsubmit. Each kind of control names what
// it does in a data attribute, and one listener per event reads it; the
// session rail and the small screen's menu are re-rendered by picker.js, so
// their listeners sit on the document and survive the re-render.

/** What a ``data-action`` control does, by its name. */
const PAGE_ACTIONS = {
  'new-session': () => newSession(),
  'rename-session': () => promptSave(),
};
const COMMAND_CONTROL_SELECTOR = '[data-command]';
const ACTION_CONTROL_SELECTOR = '[data-action]';
const DELETE_SESSION_CONTROL_SELECTOR = '[data-delete-session]';

/**
 * The text of the rail's ``session-<part>-<id>`` element, or ''.
 * @param {string} part - 'name' or 'date'
 * @param {number} id
 */
function railText(part, id) {
  const element = document.getElementById(`session-${part}-${id}`);
  return element ? element.textContent.trim() : '';
}

function wirePageControls() {
  const chatForm = document.getElementById('chat-form');
  if (chatForm) chatForm.addEventListener('submit', handleSubmit);

  document.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const command = target.closest(COMMAND_CONTROL_SELECTOR);
    if (command) {
      sendCommand(command.dataset.command, command.dataset.commandArg);
      return;
    }
    const action = target.closest(ACTION_CONTROL_SELECTOR);
    if (action && PAGE_ACTIONS[action.dataset.action]) {
      PAGE_ACTIONS[action.dataset.action]();
      return;
    }
    const remove = target.closest(DELETE_SESSION_CONTROL_SELECTOR);
    if (remove) {
      const id = Number(remove.dataset.deleteSession);
      deleteSession(id, railText('name', id), railText('date', id));
    }
  });

  // The small screen's session menu opens the session it chooses.
  document.addEventListener('change', (event) => {
    const menu = event.target;
    if (menu instanceof HTMLSelectElement && menu.id === SESSION_MENU_ID && menu.value) {
      pageNavigation.go('?session=' + encodeURIComponent(menu.value));
    }
  });
}

wirePageControls();

// Export for testing (Node.js environment)
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    renderMarkdown,
    MARKDOWN_SANITIZE_CONFIG,
    deleteSession,
    localiseSessionOptions,
    showNewSessionInRail,
    streamMessage,
    stopWaitingForTurns,
    parseChoicePrompt,
    CHOICE_LABEL_MAX_LENGTH,
    CHOICE_OTHER_LABEL,
    sendCommand,
    downloadTranscript,
    sendForReview,
    promptReview,
    handleSubmit,
    promptSave,
    renameSession,
    applySessionName,
    refreshSessionAfterTurn,
    failureReason,
    showConversationAsStored,
    showFinishedTurn,
    switchMode,
    paintMode,
    linksToThisSite,
    PAGE_ACTIONS,
    setSessionToolsOpen,
    sessionToolsOpen,
    wireSessionTools,
    // sessionId is module-scoped now that it comes from #chat-config rather
    // than an inline <script>'s global, so read it through a getter — a
    // snapshot would miss the reassignment a /save or a first message makes.
    get sessionId() { return sessionId; },
  };
}
