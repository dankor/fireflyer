const codeEl = document.getElementById('code');
const outEl = document.getElementById('output');
const outPane = document.getElementById('output-pane');
const refreshBtn = document.getElementById('refresh');
const toastEl = document.getElementById('ff-toast');

// Transient error toast — replaces the old topbar status line for the rare
// config-edit failure messages. Auto-hides after a few seconds.
let toastTimer = null;
function flash(msg, ms) {
  toastEl.textContent = msg;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(function() { toastEl.hidden = true; }, ms || 3000);
}

// Theme switch — a 3-segment Auto / Light / Dark control. Sets `data-ff-theme`
// on <html>, which themes the editor chrome, the dashboard preview, and every
// chart inside it (their CSS keys off this attribute on any ancestor). "auto"
// leaves it off so the OS preference wins. The choice persists across reloads.
const themeSwitch = document.getElementById('theme-switch');
const THEME_MODES = ['auto', 'light', 'dark'];
let themeMode = localStorage.getItem('ffTheme') || 'auto';
if (THEME_MODES.indexOf(themeMode) < 0) themeMode = 'auto';
function applyTheme() {
  if (themeMode === 'auto') delete document.documentElement.dataset.ffTheme;
  else document.documentElement.dataset.ffTheme = themeMode;
  themeSwitch.querySelectorAll('button').forEach(function(b) {
    b.classList.toggle('active', b.dataset.mode === themeMode);
  });
  localStorage.setItem('ffTheme', themeMode);
}
themeSwitch.querySelectorAll('button').forEach(function(b) {
  b.addEventListener('click', function() { themeMode = b.dataset.mode; applyTheme(); });
});
applyTheme();

// Which dashboard tab is showing. Threaded to /execute so an edit re-renders
// the same tab, and re-synced from the rendered hidden input after every swap
// (the server clamps it, and a dissolve drops back to a flat, tab-less render).
// Null until the first render: then the URL after `#` (the open tabs, by name)
// chooses it.
let activeTab = null;
function syncActiveTab() {
  const inp = outEl.querySelector('#fireflyer-dashboard input[name="active_tab"]');
  activeTab = inp ? (parseInt(inp.value, 10) || 0) : 0;
}
// The open tabs, of the dashboard and each switch: the URL after `#`.
function setOpenTabs(open) {
  if (location.hash === open || (!open && !location.hash)) return;
  history.replaceState(history.state, '', location.pathname + location.search + open);
}

async function run() {
  outPane.classList.remove('stale');  // re-rendering now: clear the stale overlay
  refreshBtn.disabled = true;
  try {
    // The filters in play live in the address bar (`f`, written by the
    // /dashboard route as you filter), so every render — first load, a shared
    // link, a YAML edit — starts from them instead of dropping them. A link
    // with no `f` opens with the dashboard's defaults (`filters:`), and so
    // does edit mode, where the global filters *are* the defaults.
    const params = new URLSearchParams(location.search);
    const state = currentMode === 'edit' || !params.has('f') ? null : params.get('f');
    // What the tree tables have open (`t`, written as you open them) likewise.
    const trees = new URLSearchParams(location.search).get('t') || '';
    const asView = currentMode === 'view';
    // The chart in full screen and its rows or bars a page (`full`, `per`,
    // written by /dashboard/cell): view mode only, the one mode that has it.
    const full = asView ? (params.get('full') || '') : '';
    const per = full ? (params.get('per') || '') : '';
    const tab = activeTab === null ? '' : 'active_tab=' + activeTab + '&';
    const res = await fetch('/execute?' + tab + (state === null ? '' : 'f=' + encodeURIComponent(state) + '&')
      + 't=' + encodeURIComponent(trees)
      + '&open=' + encodeURIComponent(location.hash)
      + '&role=' + encodeURIComponent(asView ? viewRole : '')
      + '&user=' + encodeURIComponent(asView ? viewUser : '')
      + '&full=' + encodeURIComponent(full) + '&per=' + encodeURIComponent(per), {
      method: 'POST',
      headers: {'Content-Type': 'application/yaml'},
      body: codeEl.value,
    });
    const data = await res.json();
    outEl.innerHTML = data.html;
    if ('description' in data) setDashDescription(data.description);
    if ('open' in data) setOpenTabs(data.open);
    // htmx doesn't auto-wire nodes inserted via innerHTML; wire them now.
    if (window.htmx) window.htmx.process(outEl);
    syncActiveTab();
  } catch (e) {
    outEl.innerHTML = '<pre class="error">' + e + '</pre>';
  } finally {
    refreshBtn.disabled = false;
    // Every path that rewrites the YAML — a chart modal, the calcs manager,
    // chat — sets `codeEl.value` and calls run(). Setting `.value` fires no
    // `input` event, so this is where the topbar has to catch up.
    updateSaveState();
    syncNameFromYaml();
  }
}

// --- unsaved-changes (Save) + editable title ------------------------------
// Two independent "dirty" notions: the preview is *stale* vs the last render
// (drives Refresh), and the YAML is *unsaved* vs what's stored (drives Save).
const saveBtn = document.getElementById('ff-save');       // portal only
const discardBtn = document.getElementById('ff-discard'); // beside it
const nameEl = document.getElementById('ff-dash-name');   // the title (see the card below)
let savedYaml = codeEl.value;

function markStale() { outPane.classList.add('stale'); }
function updateSaveState() {
  const clean = codeEl.value === savedYaml;
  if (saveBtn) saveBtn.hidden = clean;
  if (discardBtn) discardBtn.hidden = clean;
  keepDraft();
}

// Discard: back to the last save — the YAML, the preview, the kept draft.
if (discardBtn) {
  discardBtn.addEventListener('click', () => {
    if (!confirm('Discard your unsaved changes?')) return;
    logActivity('discard');
    codeEl.value = savedYaml;
    run();
  });
}

// --- the unsaved draft, kept in the browser ---------------------------------
// What's in the editor and not saved survives closing the window: it's kept in
// localStorage per dashboard (a viewer's own working state, never shared) on
// every change, dropped once saved or undone, and restored when the page opens.
// Storage may be off (a private window); then nothing is kept, nothing breaks.
// `let`: a portal dashboard's name is its id, so a save that renames it moves
// it (`moveTo`).
let dashId = document.body.dataset.dashId || '';          // `<group>/<name>`
let dashUrl = document.body.dataset.dashUrl || '';        // its address
// Someone who may only look: the page holds no YAML — every render is of the
// stored dashboard (the server reads it by the header below) — and the only
// mode is view.
const viewOnly = document.body.dataset.viewOnly === '1';
let DRAFT_KEY = 'ff-draft:' + (dashId || location.pathname);

// The activity log (portal): the editor's routes take YAML, not an id, so each
// request says which dashboard it's about — fetch and htmx alike. Encoded, as
// a header is Latin-1 and a name needn't be.
const DASH_HEADER = 'X-FF-Dashboard';
// The viewer's time zone (`fireflyer/when.py`): every date on the dashboard is
// shown in it, and "today" in a filter is its day. The link's `z` when it has
// one, else the dashboard's `zone:`, else the browser's — the server picks;
// this sends what only the page knows. Only a script can read the browser's
// zone: no request says it.
const BROWSER_ZONE = (Intl.DateTimeFormat().resolvedOptions().timeZone) || 'UTC';
function zoneHeaders(set) {
  set('X-FF-Zone', new URLSearchParams(location.search).get('z') || '');
  set('X-FF-Browser-Zone', BROWSER_ZONE);
}
const pageFetch = fetch;
window.fetch = function(url, options) {
  if (new URL(url, location.href).origin !== location.origin) return pageFetch(url, options);
  const headers = new Headers((options && options.headers) || {});
  if (dashId) headers.set(DASH_HEADER, encodeURIComponent(dashId));
  zoneHeaders((k, v) => headers.set(k, v));
  return pageFetch(url, Object.assign({}, options, {headers}));
};
document.addEventListener('htmx:configRequest', e => {
  if (dashId) e.detail.headers[DASH_HEADER] = encodeURIComponent(dashId);
  zoneHeaders((k, v) => { e.detail.headers[k] = v; });
  // Edit mode: a filter typed in a panel is a default of the dashboard, so
  // the server writes it into the YAML (`filters:`) and says so (`ff-defaults`).
  if (currentMode === 'edit') e.detail.parameters['edit_defaults'] = '1';
});
// Edit mode: a filter typed, changed or removed in a panel changed the
// dashboard's defaults. The answer is drawn from the new YAML, which its
// hidden `yaml_text` holds: that is now the editor's.
document.body.addEventListener('ff-defaults', () => {
  const sent = outEl.querySelector('#fireflyer-dashboard input[name=yaml_text]');
  if (!sent || sent.value === codeEl.value) return;
  codeEl.value = sent.value;
  updateSaveState();
});
// What happens here with no request of its own (discard, a mode, view as).
function logActivity(action, detail) {
  try {
    const body = new URLSearchParams(Object.assign({action, dashboard: dashId}, detail));
    navigator.sendBeacon('/activity', body);
  } catch (e) { /* no beacon here: not logged */ }
}
function keepDraft() {
  try {
    if (codeEl.value === savedYaml) localStorage.removeItem(DRAFT_KEY);
    else localStorage.setItem(DRAFT_KEY, JSON.stringify({yaml: codeEl.value, base: savedYaml, at: Date.now()}));
  } catch (e) { /* not kept */ }
}
// Every time the editor shows, one shape in the viewer's own zone:
// `2026-10-16 14:52:07`. Server-rendered times come as <time datetime> in UTC
// (the server doesn't know the zone) and are rewritten here as they arrive.
function stamp(when) {
  const d = new Date(when);
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    + ` ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
function localizeTimes(root) {
  for (const t of root.querySelectorAll('time[datetime]')) {
    const at = Date.parse(t.getAttribute('datetime'));
    // Only on a change: this write is itself a mutation the observer sees.
    if (!isNaN(at) && t.textContent !== stamp(at)) t.textContent = stamp(at);
  }
}
if (typeof MutationObserver !== 'undefined') {
  new MutationObserver(() => localizeTimes(outEl)).observe(outEl, {childList: true, subtree: true});
}

(function restoreDraft() {
  if (viewOnly) return;
  let draft = null;
  try { draft = JSON.parse(localStorage.getItem(DRAFT_KEY) || 'null'); } catch (e) { return; }
  if (!draft || typeof draft.yaml !== 'string' || draft.yaml === codeEl.value) return;
  codeEl.value = draft.yaml;               // savedYaml stays the server's: it's unsaved
  const when = stamp(draft.at);
  // Someone saved since the draft was started: say so, and point at the diff.
  const moved = draft.base !== savedYaml;
  flash(moved
    ? `Restored your unsaved changes from ${when}. The saved dashboard has changed since — compare versions to see how.`
    : `Restored your unsaved changes from ${when}.`, moved ? 9000 : 5000);
})();

// For other modules (the compare view): the text, the last-saved text, which
// dashboard, and a way to set the text — as an outside edit would, unsaved.
window.ffEditor = {
  get dashId() { return dashId; },
  get dashUrl() { return dashUrl; },
  viewOnly,
  get yaml() { return codeEl.value; },
  get savedYaml() { return savedYaml; },
  setYaml(text) { codeEl.value = text; run(); },
  flash,
  stamp,
  setMode,
  onModeChange(hook) { modeHooks.push(hook); },
};

// Title <-> YAML `name:` key (two-way). Read/rewrite the top-level line.
// A one-line YAML value and the comment after it: `"X" # note` -> ['"X"', ' # note'].
// A comment starts at a `#` after whitespace, outside quotes (YAML's rule — so
// `C#` stays a name).
function splitComment(raw) {
  const v = raw.trim();
  let end;
  if (v.startsWith('"')) {
    for (end = 1; end < v.length && v[end] !== '"'; end++) if (v[end] === '\\') end++;
    end++;
  } else if (v.startsWith("'")) {
    for (end = 1; end < v.length; end++) {
      if (v[end] === "'" && v[end + 1] === "'") end++;
      else if (v[end] === "'") break;
    }
    end++;
  } else {
    const m = v.match(/(^|\s)#/);
    end = m ? m.index : v.length;
  }
  return [v.slice(0, end).trim(), v.slice(end)];
}
function yamlName(text) {
  const m = text.match(/^name:[ \t]*(.*)$/m);
  if (!m) return '';
  const v = splitComment(m[1])[0];
  if (v.startsWith('"')) { try { return JSON.parse(v); } catch (e) { return v.slice(1, -1); } }
  if (v.startsWith("'") && v.endsWith("'")) return v.slice(1, -1).replace(/''/g, "'");
  return v;
}
// Rewrites the value, keeping a comment after it.
function setYamlName(text, name) {
  return text.replace(/^name:[ \t]*(.*)$/m, (_, raw) => {
    const comment = splitComment(raw)[1];
    return 'name: ' + JSON.stringify(name) + (comment ? ' ' + comment.trim() : '');
  });
}
// The name and description: the topbar shows both (the description's first
// line, small, under the name), and a click opens a card beneath them with a
// field for each — the name rewrites `name:`, the description `description:`.
// While you type the topbar follows; clicking away or Cmd/Ctrl+Enter keeps the
// change, Esc puts both back. In view mode, which is for reading, the card is
// read-only and opens only when there's a description to read.
const titleEl = document.querySelector('.ff-dash-title');
const headEl = document.getElementById('ff-dash-head');
const subEl = document.getElementById('ff-dash-sub');
const aboutEl = document.getElementById('ff-dash-about');
const aboutName = document.getElementById('ff-dash-name-input');
const aboutText = document.getElementById('ff-dash-about-text');
let before = null;                               // {name, desc} while the card is open

// Rewrites `description:` where it is — with the indented lines under it,
// should it be a `|` / `>` block — keeping a comment after it; an empty `desc`
// drops the key (and its comment with it). With no key yet, it's written right
// after `name:`. JSON.stringify gives a double-quoted YAML string, newlines
// escaped. Self-contained: the tests run it on its own.
function setYamlDescription(text, desc) {
  const entry = /^description:([^\n]*)((?:\n(?![ \t]*#)[ \t]+[^\n]*)*)(\n)?/m;
  const found = text.match(entry);
  if (found) {
    if (!desc) return text.replace(entry, '');
    // A comment: a `#` after whitespace, outside quotes.
    const raw = found[1];
    let quote = '', at = -1;
    for (let i = 0; i < raw.length && at < 0; i++) {
      const ch = raw[i];
      if (quote) { if (ch === quote) quote = ''; }
      else if (ch === '"' || ch === "'") quote = ch;
      else if (ch === '#' && (i === 0 || /\s/.test(raw[i - 1]))) at = i;
    }
    const comment = at < 0 ? '' : ' ' + raw.slice(at).trim();
    return text.replace(entry, (m, r, more, nl) => 'description: ' + JSON.stringify(desc) + comment + (nl || ''));
  }
  if (!desc) return text;
  const line = 'description: ' + JSON.stringify(desc);
  if (!/^name:.*$/m.test(text)) return line + '\n' + text;
  return text.replace(/^name:.*$/m, m => m + '\n' + line);
}

const readOnlyTitle = () => currentMode === 'view';

function showHead(name, desc) {
  nameEl.textContent = name;
  subEl.textContent = desc;
  subEl.hidden = !desc;
  headEl.title = desc;
}

function openCard() {
  if (!aboutEl || before) return;
  const desc = nameEl.dataset.description || '';
  if (readOnlyTitle() && !desc) return;
  before = {name: yamlName(codeEl.value), desc};
  aboutName.value = before.name;
  aboutText.value = desc;
  aboutEl.hidden = false;
  headEl.classList.add('is-open');
  headEl.setAttribute('aria-expanded', 'true');
  if (!readOnlyTitle()) { aboutName.focus(); aboutName.select(); }
}

// keep: write what's in the fields to the YAML; otherwise put the topbar back.
function closeCard(keep) {
  if (!before) return;
  const was = before;
  before = null;
  aboutEl.hidden = true;
  headEl.classList.remove('is-open');
  headEl.setAttribute('aria-expanded', 'false');
  const name = aboutName.value.trim() || was.name;   // a name can't be empty
  const desc = aboutText.value.trim();
  if (!keep || readOnlyTitle()) { showHead(was.name, was.desc); return; }
  let text = codeEl.value;
  if (name !== was.name) text = setYamlName(text, name);
  if (desc !== was.desc) text = setYamlDescription(text, desc);
  if (text !== codeEl.value) {
    codeEl.value = text;
    nameEl.dataset.description = desc;
    updateSaveState();          // an unsaved change, not a preview change
  }
  showHead(name, desc);
}

if (headEl && aboutEl) {
  headEl.addEventListener('click', () => (before ? closeCard(true) : openCard()));
  headEl.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); before ? closeCard(true) : openCard(); }
  });
  // The topbar follows the fields as you type.
  aboutName.addEventListener('input', () => { nameEl.textContent = aboutName.value.trim() || before.name; });
  aboutText.addEventListener('input', () => {
    const desc = aboutText.value.trim();
    subEl.textContent = desc;
    subEl.hidden = !desc;
  });
  aboutEl.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeCard(false); headEl.focus(); }
    else if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); closeCard(true); headEl.focus(); }
    // Enter in the name moves on to the description, as a form's next field.
    else if (e.key === 'Enter' && e.target === aboutName) { e.preventDefault(); aboutText.focus(); }
  });
  // A click anywhere else keeps the change, as leaving a field does.
  document.addEventListener('mousedown', e => {
    if (before && !titleEl.contains(e.target)) closeCard(true);
  });
}

// The YAML's `description:`, kept on the name. Filled from /execute's answer,
// so any YAML form of the text works.
function setDashDescription(text) {
  if (!nameEl) return;
  nameEl.dataset.description = text;
  if (!before) showHead(nameEl.textContent, text);
  syncTitleEditable();
}

// View mode reads: the head is a button only when there's something to read.
function syncTitleEditable() {
  if (!headEl) return;
  closeCard(true);                               // a mode switch mid-edit keeps it
  const view = readOnlyTitle();
  const desc = nameEl.dataset.description || '';
  const inert = view && !desc;
  aboutEl.classList.toggle('is-readonly', view);
  aboutName.readOnly = aboutText.readOnly = view;
  headEl.classList.toggle('is-inert', inert);
  if (inert) headEl.removeAttribute('tabindex'); else headEl.setAttribute('tabindex', '0');
  headEl.setAttribute('aria-label', view ? 'Dashboard description' : 'Rename or describe the dashboard');
}
function syncNameFromYaml() {
  if (nameEl && !before && !viewOnly) nameEl.textContent = yamlName(codeEl.value);
}

// A manual YAML edit greys out the (now stale) preview and reveals the refresh
// button; it may also change the name or dirty state. Programmatic edits (chat,
// config-edit) call run() directly, which refreshes Save on its own.
codeEl.addEventListener('input', function() { markStale(); updateSaveState(); syncNameFromYaml(); });

// Save is an icon: dimmed while saving, a check for a moment once saved (the
// floppy comes back), and a failure said in the toast.
const SAVED_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7"/></svg>';
async function doSave() {
  if (!saveBtn || saveBtn.hidden) return;   // nothing to save
  const icon = saveBtn.innerHTML;
  saveBtn.disabled = true;
  let saved = false;
  try {
    const res = await fetch(saveBtn.dataset.saveUrl, {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: new URLSearchParams({yaml_text: codeEl.value}),
    });
    const data = await res.json();
    saved = !!data.ok;
    if (saved) {
      savedYaml = codeEl.value; keepDraft(); saveBtn.innerHTML = SAVED_ICON;
      if (data.id && data.id !== dashId) moveTo(data.id, data.url);
    }
    else flash('Save failed: ' + (data.error || 'unknown error'), 8000);
  } catch (e) { flash('Save failed: ' + e, 8000); }
  finally {
    saveBtn.disabled = false;
    if (discardBtn && saved) discardBtn.hidden = true;
    setTimeout(function() { saveBtn.innerHTML = icon; updateSaveState(); }, saved ? 1000 : 0);
  }
}

// A save renamed the dashboard: it lives at its new name now — the address,
// the save URL, and the conversation kept under it follow (the draft was just
// dropped by the save).
function moveTo(id, url) {
  const oldChat = CHAT_KEY;
  dashId = id;
  dashUrl = url;
  DRAFT_KEY = 'ff-draft:' + id;
  CHAT_KEY = 'ff-chat:' + id;
  try {
    const kept = localStorage.getItem(oldChat);
    if (kept !== null) { localStorage.setItem(CHAT_KEY, kept); localStorage.removeItem(oldChat); }
  } catch (e) { /* storage off: nothing kept to move */ }
  saveBtn.dataset.saveUrl = url + '/save';
  window.history.replaceState(window.history.state, '', url + location.search + location.hash);
}

if (saveBtn) {
  saveBtn.addEventListener('click', doSave);
  window.addEventListener('keydown', function(e) {
    if ((e.metaKey || e.ctrlKey) && (e.key === 's' || e.key === 'S')) { e.preventDefault(); doSave(); }
  });
  // Guard against losing unsaved edits by navigating away (logo / ☰ / reload).
  window.addEventListener('beforeunload', function(e) {
    if (!saveBtn.hidden) { e.preventDefault(); e.returnValue = ''; }
  });
}

// A crossfilter click or deployed tab button swaps #fireflyer-dashboard via
// htmx (not through run()); keep the JS tab state in sync afterwards. During a
// cross-tab chart move the destination tab's cells load one by one (each an
// htmx swap) and only carry data-cid once loaded, so rebuild the drop zones as
// they arrive.
outEl.addEventListener('htmx:afterSwap', () => {
  syncActiveTab();
  const dash = dashboardEl();
  if (moveCid !== null && dash && dash.classList.contains('ff-move-mode')) {
    const overlay = dash.querySelector('.ff-move-overlay');
    if (overlay) overlay.remove();
    buildMoveZones();
  }
});

// Render the default example immediately so the page isn't empty.
window.addEventListener('DOMContentLoaded', run);
refreshBtn.addEventListener('click', run);
codeEl.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); run(); }
});

// Each panel's ✕ returns to the dashboard; the mode switch opens them. See
// `setMode`, which owns every show/hide.

// Calcs manager overlay: lists a dashboard's calcs per dataset and
// add/edit/deletes them. Server-rendered (like docs); each mutation swaps the
// editor YAML and re-runs, then reloads the list.
const calcsBody = document.getElementById('ff-calcs-body');

async function loadCalcs() {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  const res = await fetch('/calcs/manager', { method: 'POST', body: fd });
  calcsBody.innerHTML = await res.text();
}

async function openCalcForm(dataset, key) {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  fd.append('dataset', dataset);
  fd.append('key', key || '');
  const res = await fetch('/calcs/form', { method: 'POST', body: fd });
  calcsBody.innerHTML = await res.text();
}

// Overlay clicks: add / edit / delete, plus the filter builder rows.
calcsBody.addEventListener('click', async e => {
  const add = e.target.closest('.ff-calcs-add');
  if (add) { openCalcForm(add.dataset.dataset, ''); return; }
  const edit = e.target.closest('.ff-calcs-edit');
  if (edit) { openCalcForm(edit.dataset.dataset, edit.dataset.key); return; }
  const del = e.target.closest('.ff-calcs-del');
  if (del) {
    const fd = new FormData();
    fd.append('yaml_text', codeEl.value);
    fd.append('dataset', del.dataset.dataset);
    fd.append('key', del.dataset.key);
    const res = await fetch('/calcs/delete', { method: 'POST', body: fd });
    const data = await res.json();
    if (!data.ok) { flash(data.error || 'Could not delete.'); return; }
    codeEl.value = data.yaml; run(); loadCalcs();
    return;
  }
  if (e.target.closest('.ff-calcs-cancel')) { loadCalcs(); return; }
  // A filter row's + and × are filter-builder.js's.
});

// Kind dropdown flips the form between aggregate (agg + filters shown) and a
// bare formula (neither) — whether that formula reads as a derived value or a
// calculated column is inferred from what it references.
calcsBody.addEventListener('change', e => {
  if (e.target.name !== 'kind') return;
  e.target.closest('.ff-calcs-form').dataset.kind = e.target.value;
});

// Save the add/edit form: swap the YAML, re-run, and return to the list.
calcsBody.addEventListener('submit', async e => {
  e.preventDefault();
  const form = e.target;
  const fd = new FormData(form);
  fd.append('yaml_text', codeEl.value);
  const res = await fetch('/calcs/save', { method: 'POST', body: fd });
  const data = await res.json();
  if (!data.ok) {
    const err = form.querySelector('.ff-modal-error');
    err.textContent = data.error || 'Could not save.'; err.hidden = false;
    return;
  }
  codeEl.value = data.yaml; run(); loadCalcs();
});

const layoutEl = document.getElementById('layout');
// --- Mode switch -----------------------------------------------------------
// One segmented control drives the whole editor. Exactly one mode is active, so
// the lit icon always says what the screen is showing:
//
//   view   the dashboard, nothing else
//   edit   the same dashboard, plus on-canvas editing — no panel, so nothing
//          covers what you are rearranging
//   code / chat / docs / calcs
//                          a panel *beside* the dashboard — every one of them
//                          is used while looking at it, so none overlap
//
// The dashboard itself is full width in every mode; a panel floats over it
// rather than halving it. Mode is a class on `.layout`, so the CSS can hide the
// editing affordances without the JS touching each one.
// `diff` has no side panel: comparing two YAMLs wants the whole width, so
// diff-view.js shows its own full-width view while the mode is on.
// --- view as a role ------------------------------------------------------------
// View mode's role picker (`portal.role_picker`): the dashboard rendered as a
// role sees it — its datasets narrowed by the role's filters, the rest locked —
// or as a user does, through their roles. The pick rides in the URL
// (`?role=<name>` or `?user=<name>`), so a reload or a link keeps it, and
// it holds only in view mode: every other mode is for building the dashboard,
// which wants all of it. `var`: run() reads them before this line runs.
var viewRole = '';
var viewUser = '';
const rolePick = document.getElementById('ff-role');

function picked(b) {
  return b.dataset.user !== undefined
    ? !!viewUser && b.dataset.user === viewUser
    : !!viewRole && b.dataset.role === viewRole;
}

// Roles | users (`ff-role-kinds`, with users only): one list at a time, which
// the search narrows. Enter picks its first match; Esc closes.
function showKind(kind) {
  for (const b of rolePick.querySelectorAll('.ff-role-kinds button')) b.classList.toggle('active', b.dataset.kind === kind);
  for (const l of rolePick.querySelectorAll('.ff-role-list')) l.hidden = l.dataset.kind !== kind;
  narrowRoles();
}

function roleMatches() {
  const list = rolePick.querySelector('.ff-role-list:not([hidden])');
  return list ? [...list.querySelectorAll('button')].filter(b => !b.hidden) : [];
}

function narrowRoles() {
  const q = rolePick.querySelector('.ff-role-search').value.trim().toLowerCase();
  const list = rolePick.querySelector('.ff-role-list:not([hidden])');
  for (const b of list.querySelectorAll('button')) b.hidden = !!q && !b.textContent.toLowerCase().includes(q);
  rolePick.querySelector('.ff-role-none').hidden = roleMatches().length > 0;
}

function paintRole() {
  if (!rolePick) return;
  let name = '';
  for (const b of rolePick.querySelectorAll('button[data-role], button[data-user]')) {
    const on = picked(b);
    b.classList.toggle('active', on);
    if (on) name = b.textContent;
  }
  if (!name) viewRole = viewUser = '';                // one since removed
  document.getElementById('ff-role-name').textContent = name;
  rolePick.classList.toggle('is-on', !!name);
  rolePick.dataset.as = viewUser ? 'user' : viewRole ? 'role' : '';
  rolePick.querySelector('summary').title = name ? 'Viewing as ' + name + ' (pick again to stop)' : 'View as';
}

if (rolePick) {
  const params = new URLSearchParams(location.search);
  viewUser = params.get('user') || '';
  viewRole = viewUser ? '' : (params.get('role') || '');
  // Opened on the kind being viewed as, the search empty and ready to type in.
  const search = rolePick.querySelector('.ff-role-search');
  rolePick.addEventListener('toggle', () => {
    if (!rolePick.open) return;
    search.value = '';
    showKind(viewUser ? 'user' : 'role');
    search.focus();
  });
  search.addEventListener('input', narrowRoles);
  search.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      e.preventDefault();
      const first = roleMatches()[0];
      if (first) first.click();
    } else if (e.key === 'Escape') {
      rolePick.open = false;
    }
  });
  rolePick.addEventListener('click', e => {
    const kind = e.target.closest('.ff-role-kinds button');
    if (kind) { showKind(kind.dataset.kind); search.focus(); return; }
    const b = e.target.closest('button[data-role], button[data-user]');
    if (!b) return;
    rolePick.open = false;
    // The active one again: back to all of it.
    const again = picked(b);
    viewRole = !again && b.dataset.role !== undefined ? b.dataset.role : '';
    viewUser = !again && b.dataset.user !== undefined ? b.dataset.user : '';
    const url = new URL(location.href);
    url.searchParams.delete('role');
    url.searchParams.delete('user');
    if (viewRole) url.searchParams.set('role', viewRole);
    if (viewUser) url.searchParams.set('user', viewUser);
    window.history.replaceState(null, '', url);
    logActivity('view_as', {role: viewRole, user: viewUser});
    paintRole();
    run();
  });
  paintRole();
}

const MODES = { view: null, edit: null, code: 'ff-yaml', diff: null, chat: 'ff-chat', docs: 'ff-docs', calcs: 'ff-calcs' };
const modeSwitch = document.getElementById('ff-modes');
let currentMode = 'view';

const modeHooks = [];

function setMode(mode) {
  if (!(mode in MODES)) return;
  if (mode !== currentMode) logActivity('mode', {mode, from: currentMode});
  const wasView = currentMode === 'view';
  const wasEdit = currentMode === 'edit';
  // Full screen is view mode's: another mode closes it (its button's request
  // also drops `full` from the URL).
  if (wasView && mode !== 'view') closeFullScreen();
  currentMode = mode;
  // Edit mode shows what a new viewer sees — the dashboard's defaults — not
  // the filters of this link, which it drops (`run` sends no `f` here).
  if (mode === 'edit' && !wasEdit) {
    const url = new URL(location.href);
    if (url.searchParams.has('f')) {
      url.searchParams.delete('f');
      history.replaceState(history.state, '', url);
      run();
    }
  }
  // A role only holds in view mode: crossing in or out of it re-renders.
  if (rolePick) {
    rolePick.hidden = mode !== 'view';
    if ((viewRole || viewUser) && wasView !== (mode === 'view')) run();
  }
  // The server always renders the editor chrome; the mode class decides whether
  // it is shown, so switching costs no re-render.
  // Derived from MODES, not a written-out list: `code` was added to the switch
  // and missed here, so leaving code mode left `.mode-code` behind and the
  // dashboard stayed pinned in a column beside an empty one.
  for (const name of Object.keys(MODES)) layoutEl.classList.remove('mode-' + name);
  layoutEl.classList.add('mode-' + mode);
  layoutEl.classList.toggle('panel-open', MODES[mode] !== null);
  for (const [name, panelId] of Object.entries(MODES)) {
    if (!panelId) continue;
    document.getElementById(panelId).hidden = name !== mode;
  }
  for (const b of modeSwitch.querySelectorAll('button')) {
    b.classList.toggle('active', b.dataset.mode === mode);
  }
  syncTitleEditable();
  if (mode === 'calcs') loadCalcs();
  if (mode === 'code') codeEl.focus();
  // Other modules (the compare view, the code editor's line links) follow the
  // mode through ffEditor.onModeChange.
  for (const hook of modeHooks) hook(mode);
  if (mode === 'chat') {
    const t = document.getElementById('chat-text');
    if (t) t.focus();
  }
}

modeSwitch.addEventListener('click', e => {
  const btn = e.target.closest('button');
  // Clicking the active mode again drops its panel and goes back to the
  // dashboard — the same "click it off" the old toggles had.
  if (btn) setMode(btn.dataset.mode === currentMode && currentMode !== 'view' ? 'view' : btn.dataset.mode);
});

// A chart in full screen (`.is-full`, view mode) closes through its own button,
// so the server draws the cell back in its slot and the page's state follows.
function closeFullScreen() {
  const btn = outEl.querySelector('.fireflyer-dashboard-cell.is-full > .fireflyer-full-btn');
  if (btn) btn.click();
  return !!btn;
}
document.addEventListener('keydown', e => {
  if (e.defaultPrevented || e.key !== 'Escape' || currentMode !== 'view') return;
  // An open filter panel closes first: a second Esc leaves full screen.
  const panel = outEl.querySelector('.is-full .fireflyer-filter-indicator[open]');
  if (panel) panel.removeAttribute('open');
  else if (!closeFullScreen()) return;
  e.preventDefault();
});

// Esc leaves any panel. Move mode and the modal handle their own Esc first.
document.addEventListener('keydown', e => {
  // Not when something used it already — the YAML editor's Esc closes its
  // search bar or completion list first, and only a free Esc leaves the panel.
  if (e.defaultPrevented) return;
  if (e.key === 'Escape' && currentMode !== 'view' && !inMove()) setMode('view');
});

// --- panel width -----------------------------------------------------------
// Drag the divider to resize the panel; the width is remembered across
// sessions, because how much room you want for YAML or the assistant is a
// preference, not a per-visit decision. It lives in localStorage (per browser,
// per origin) rather than in the dashboard, which is shared.
const PANEL_WIDTH_KEY = 'ff-panel-width';
const splitEl = document.getElementById('ff-split');

function setPanelWidth(px, remember) {
  // Both panes stay usable: the panel can't collapse to nothing, and it can't
  // squeeze the dashboard out of the window.
  const width = Math.round(Math.max(240, Math.min(window.innerWidth - 320, px)));
  layoutEl.style.setProperty('--panel-w', width + 'px');
  if (remember) {
    try { localStorage.setItem(PANEL_WIDTH_KEY, String(width)); } catch (err) {}
  }
}

// Restore before first paint of a panel. A blocked or empty store just leaves
// the CSS default in place.
try {
  const saved = parseInt(localStorage.getItem(PANEL_WIDTH_KEY), 10);
  if (saved > 0) setPanelWidth(saved, false);
} catch (err) {}

let splitDragging = false;
splitEl.addEventListener('mousedown', e => {
  e.preventDefault();                  // no text selection while dragging
  splitDragging = true;
  splitEl.classList.add('dragging');
  document.body.style.userSelect = 'none';
});
window.addEventListener('mousemove', e => {
  if (splitDragging) setPanelWidth(e.clientX - layoutEl.getBoundingClientRect().left, false);
});
window.addEventListener('mouseup', () => {
  if (!splitDragging) return;
  splitDragging = false;
  splitEl.classList.remove('dragging');
  document.body.style.userSelect = '';
  // Store once, on release, rather than on every mousemove.
  const current = parseInt(layoutEl.style.getPropertyValue('--panel-w'), 10);
  if (current > 0) setPanelWidth(current, true);
});

// The dashboard, full width, is what you land on. Run it so the switch lights
// its segment rather than starting with none of them active.
setMode('view');

// --- Resize -----------------------------------------------------------------
// Handles render in the output whatever the mode; the CSS shows them only in
// `edit`, and these handlers bail elsewhere — there is nothing to edit into.
//   Rows: drag the bottom edge to change height. 1 unit = 8px, matching
//   HEIGHT_UNIT_PX in dashboard.py.
//   Columns: drag an interior boundary of the (union) column grid to rebalance
//   the two adjacent fine columns; snaps to 10% steps. On release the server
//   (`config_edit.resize_columns`) recomputes each cell's width from the fine
//   columns it spans — so every row those columns belong to is updated (even a
//   drag started on an inherited/lower row) and spanning cells stay bare.
const HEIGHT_UNIT_PX = 8;
const COL_STEP = 10;   // column widths snap to 10% increments while dragging
let resize = null;

function gcd(a, b) { a = Math.abs(a); b = Math.abs(b); while (b) { [a, b] = [b, a % b]; } return a || 1; }
// Reduce a width vector to its smallest whole-number ratio: [80,20] -> [4,1].
function reduceRatio(nums) {
  const g = nums.reduce((acc, n) => gcd(acc, n), 0) || 1;
  return nums.map(n => Math.round(n / g));
}

const editingDisabled = () => currentMode !== 'edit';

// Rewrite the Nth @<height> token in the `layout:` section. `@<n>` is the
// row-height indicator and rows carry exactly one each in order, so the Nth
// token is row `ordinal`'s height. Rewriting the token directly works for any
// YAML style (flow `["@30", ...]` or block `- "@30"`) — an earlier bracket-only
// version silently no-op'd on block-style rows, so drags snapped back.
function setRowUnits(ordinal, units) {
  const text = codeEl.value;
  const dashIdx = text.search(/^layout:/m);
  const re = /@(\d+(?:\.\d+)?)/g;
  re.lastIndex = dashIdx === -1 ? 0 : dashIdx;
  let m, n = 0;
  while ((m = re.exec(text)) !== null) {
    if (n === ordinal) {
      codeEl.value = text.slice(0, m.index) + '@' + units
        + text.slice(m.index + m[0].length);
      return;
    }
    n++;
  }
}

outEl.addEventListener('mousedown', e => {
  if (editingDisabled()) return;
  const rowHandle = e.target.closest('.fireflyer-resize-handle');
  const colHandle = e.target.closest('.fireflyer-resize-col-handle');
  const handle = rowHandle || colHandle;
  if (!handle) return;
  e.preventDefault();
  const row = handle.closest('.fireflyer-dashboard-row');

  if (rowHandle) {
    const track = parseInt(handle.dataset.track, 10);          // 1-based grid row
    const tracks = row.style.gridTemplateRows.split(/\s+/);    // e.g. ["320px","240px"]
    resize = {
      axis: 'row', handle, row, tracks,
      index: track - 1,
      ordinal: parseInt(handle.dataset.rowOrdinal, 10),
      startY: e.clientY,
      startPx: parseFloat(tracks[track - 1]) || 0,
      px: parseFloat(tracks[track - 1]) || 0,
    };
  } else {
    const left = parseInt(handle.dataset.leftCol, 10);          // 0-based
    const cols = row.style.gridTemplateColumns.split(/\s+/);    // e.g. ["3fr","2fr"]
    // Work in row-relative percentages so the drag is independent of the units
    // stored in the YAML (which are arbitrary proportions like 3:2 or 60:40).
    const nums = cols.map(c => parseFloat(c) || 0);
    const total = nums.reduce((a, b) => a + b, 0) || 1;
    const pcts = nums.map(n => n / total * 100);
    resize = {
      axis: 'col', handle, row, left,
      ordinals: handle.dataset.ordinals.split(',').map(Number),
      startX: e.clientX,
      rowWidth: row.clientWidth,
      pcts,
      leftStart: pcts[left],
      pairPct: pcts[left] + pcts[left + 1],
    };
  }
  handle.classList.add('is-dragging');
  document.body.classList.add('fireflyer-resizing-' + resize.axis);
});

window.addEventListener('mousemove', e => {
  if (!resize) return;
  if (resize.axis === 'row') {
    resize.px = Math.max(HEIGHT_UNIT_PX, resize.startPx + (e.clientY - resize.startY));
    resize.tracks[resize.index] = resize.px + 'px';
    resize.row.style.gridTemplateRows = resize.tracks.join(' ');
  } else {
    const deltaPct = (e.clientX - resize.startX) / resize.rowWidth * 100;
    // Snap the boundary to COL_STEP increments, keeping the dragged pair's
    // combined share fixed so the other columns don't move.
    let lp = Math.round((resize.leftStart + deltaPct) / COL_STEP) * COL_STEP;
    lp = Math.max(COL_STEP, Math.min(resize.pairPct - COL_STEP, lp));
    resize.pcts[resize.left] = lp;
    resize.pcts[resize.left + 1] = resize.pairPct - lp;
    resize.row.style.gridTemplateColumns = resize.pcts.map(p => p + 'fr').join(' ');
  }
});

window.addEventListener('mouseup', () => {
  if (!resize) return;
  const r = resize;
  r.handle.classList.remove('is-dragging');
  document.body.classList.remove('fireflyer-resizing-' + r.axis);
  resize = null;
  if (r.axis === 'row') {
    setRowUnits(r.ordinal, Math.max(1, Math.round(r.px / HEIGHT_UNIT_PX)));
    run();  // re-render so the output reflects (and re-validates) the new YAML
  } else {
    // The dragged columns are the group's fine (union) grid, which may not map
    // 1:1 to YAML tokens (spans, bare cells). The server recomputes each cell's
    // width from the fine columns it covers, so every row the columns belong to
    // is updated and spans stay bare. Reduce to the smallest whole-number ratio
    // first, so a 50/50 drag becomes "1:1".
    commitColumnResize(r.ordinals, reduceRatio(r.pcts.map(p => Math.round(p))));
  }
});
async function commitColumnResize(ordinals, widths) {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  fd.append('ordinals', ordinals.join(','));
  fd.append('widths', widths.join(','));
  const res = await fetch('/chart/config/resize-columns', { method: 'POST', body: fd });
  const data = await res.json();
  if (data.ok) codeEl.value = data.yaml;
  run();
}

// --- AI assistant -----------------------------------------------------------
// Sends the message + current YAML + prior turns to /chat. The reply is shown
// in the log; if the assistant returns new YAML, it replaces the editor and
// re-renders through the same run() path as a manual edit.
// The assistant lives in a left-pane overlay toggled from the topbar, mirroring
// the docs/calcs overlays on the right. It stays available whether or not a
// key is configured (a disabled build shows a setup notice inside).

const chatForm = document.getElementById('chat-form');
const chatLog = document.getElementById('chat-log');
const chatText = document.getElementById('chat-text');
const chatSend = document.getElementById('chat-send');
const chatNew = document.getElementById('chat-new');
const chatHistory = [];  // plain {role, content} text turns sent each request

// The conversation is kept in the browser per dashboard — like the unsaved
// draft — with the time of its last message, for seven days: localStorage has
// no expiry of its own, so an older one is dropped when the page opens.
let CHAT_KEY = 'ff-chat:' + (dashId || location.pathname);
const CHAT_TTL_MS = 7 * 24 * 60 * 60 * 1000;
function keepChat() {
  try {
    if (!chatHistory.length) localStorage.removeItem(CHAT_KEY);
    else localStorage.setItem(CHAT_KEY, JSON.stringify({at: Date.now(), turns: chatHistory}));
  } catch (e) { /* storage off: the conversation lasts as long as the page */ }
  if (chatNew) chatNew.hidden = !chatHistory.length;
}
function restoreChat() {
  let kept = null;
  try { kept = JSON.parse(localStorage.getItem(CHAT_KEY) || 'null'); } catch (e) { return; }
  if (!kept || !Array.isArray(kept.turns)) return;
  if (Date.now() - kept.at > CHAT_TTL_MS) {   // expired
    try { localStorage.removeItem(CHAT_KEY); } catch (e) { /* nothing kept */ }
    return;
  }
  for (const turn of kept.turns) {
    chatHistory.push(turn);
    addChatMsg(turn.role, turn.content);
  }
  if (chatNew) chatNew.hidden = !chatHistory.length;
}

function addChatMsg(role, text) {
  const el = document.createElement('div');
  el.className = 'chat-msg ' + role;
  el.textContent = text;
  chatLog.appendChild(el);
  chatLog.scrollTop = chatLog.scrollHeight;
  return el;
}

async function sendChat(message) {
  addChatMsg('user', message);
  chatSend.disabled = true;
  const pending = addChatMsg('assistant', '…');
  try {
    const res = await fetch('/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message, yaml: codeEl.value, history: chatHistory}),
    });
    const data = await res.json();
    pending.remove();
    if (!data.ok) {
      addChatMsg('error', data.reply || 'Something went wrong.');
      return;
    }
    addChatMsg('assistant', data.reply);
    chatHistory.push({role: 'user', content: message});
    chatHistory.push({role: 'assistant', content: data.reply});
    keepChat();
    if (data.yaml) {
      codeEl.value = data.yaml;
      run();  // reflect the assistant's change in the output panel
    }
  } catch (e) {
    pending.remove();
    addChatMsg('error', String(e));
  } finally {
    chatSend.disabled = false;
  }
}

if (chatForm) {
  chatForm.addEventListener('submit', e => {
    e.preventDefault();
    const msg = chatText.value.trim();
    if (!msg) return;
    chatText.value = '';
    sendChat(msg);
  });
  // Enter sends; Shift+Enter inserts a newline.
  chatText.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); chatForm.requestSubmit(); }
  });
  // A new conversation: the log, what's sent, what's kept — all cleared.
  chatNew.addEventListener('click', () => {
    chatHistory.length = 0;
    chatLog.replaceChildren();
    keepChat();
    chatText.focus();
  });
  restoreChat();
}

// --- Edit-chart modal -------------------------------------------------------
// The pencil on each chart opens a form built server-side from that chart's
// PARAMS. Save posts the fields back; the server rewrites just that chart's
// YAML block and returns the whole document, which we swap in and re-run.
const modalOverlay = document.getElementById('ff-modal-overlay');
const modalBox = document.getElementById('ff-modal');
let editingCid = null;   // chart being edited, or null when adding a new one
let addTarget = null;    // {mode, index} placement while adding

function closeModal() {
  modalOverlay.classList.remove('open');
  modalBox.innerHTML = '';
  editingCid = null;
  addTarget = null;
  clearTimeout(previewTimer);
  previewSent = '';
  previewGrain = '';
}

// The preview beside the form (`.ff-modal-preview`): the chart as its fields
// would draw it — /chart/config/preview takes what Save (or Add) would post and
// saves nothing. Any change to the fields asks again after a pause: typing, a
// pick, and the filter builder's rows, which change by script (hence watching
// the fields, not just their events). A form identical to the last one sent
// isn't sent again, and an answer overtaken by a newer one is dropped.
const PREVIEW_PAUSE_MS = 300;
const PREVIEW_HEIGHT = 320;        // a new chart's, or one not on screen
let previewTimer = null;
let previewSeq = 0;
let previewSent = '';
let previewHeight = PREVIEW_HEIGHT;
let previewGrain = '';             // a time grain picked in the preview, kept while it's open

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(refreshPreview, PREVIEW_PAUSE_MS);
}

async function refreshPreview() {
  const form = modalBox.querySelector('#ff-modal-form');
  const pane = modalBox.querySelector('.ff-modal-preview');
  if (!form || !pane) return;
  const fd = new FormData(form);
  fd.append('yaml_text', codeEl.value);
  if (editingCid !== null) fd.append('cid', editingCid);
  if (previewGrain) fd.append('set_grain', previewGrain);
  const sent = new URLSearchParams(fd).toString();
  if (sent === previewSent) return;
  previewSent = sent;
  const seq = ++previewSeq;
  pane.classList.add('is-loading');
  const res = await fetch('/chart/config/preview', { method: 'POST', body: fd });
  const html = await res.text();
  if (seq !== previewSeq || !pane.isConnected) return;
  pane.innerHTML = html;
  pane.classList.remove('is-loading');
}

// A freshly loaded form (opened, or rebuilt for a new type or dataset): the
// chart's size on the dashboard, the last preview kept until the next lands
// (no blank flash), and watch its fields.
const previewWatch = typeof MutationObserver !== 'undefined' ? new MutationObserver(schedulePreview) : null;
function formLoaded(lastPreview = '') {
  const form = modalBox.querySelector('#ff-modal-form');
  const pane = modalBox.querySelector('.ff-modal-preview');
  if (!form || !pane) return;
  if (window.ffListBuilder) window.ffListBuilder.refresh(form);   // a + with nothing to add hides
  pane.style.height = previewHeight + 'px';
  pane.innerHTML = lastPreview;
  previewSent = '';
  if (previewWatch) {
    previewWatch.disconnect();
    previewWatch.observe(form.querySelector('.ff-modal-body'), { childList: true, subtree: true });
  }
  refreshPreview();
}

// How tall the chart is where it sits, so the preview shows it at that size.
function chartHeight(cid) {
  const cell = cid && outEl.querySelector('.fireflyer-dashboard-cell[data-cid="' + CSS.escape(cid) + '"]');
  const height = cell ? cell.getBoundingClientRect().height : 0;
  return height > 0 ? Math.round(height) : PREVIEW_HEIGHT;
}

// The preview's chart is live: its filter button, descriptions and tooltips
// work as on the dashboard. Its own controls — a table's pages and search, a
// legend's pages, a bar's grain — ask /dashboard/cell, which draws the
// dashboard's chart from the YAML as it is; they're sent to the preview
// instead, with the form as it is now. What else it asks — a crossfilter, the
// filter panel's add — is the dashboard's state, not a look's: dropped.
document.body.addEventListener('htmx:configRequest', e => {
  const elt = e.detail.elt;
  if (!elt.closest || !elt.closest('.ff-modal-preview')) return;
  const form = modalBox.querySelector('#ff-modal-form');
  if (e.detail.path !== '/dashboard/cell' || !form) { e.preventDefault(); return; }
  const params = e.detail.parameters;
  const fields = new FormData(form);
  for (const key of new Set(fields.keys())) {
    const values = fields.getAll(key);
    params[key] = values.length > 1 ? values : values[0];
  }
  params.yaml_text = codeEl.value;
  params.part = 'cell';
  if (editingCid !== null) params.cid = editingCid; else delete params.cid;
  if (params.set_grain) previewGrain = params.set_grain;
  else if (previewGrain) params.set_grain = previewGrain;
  e.detail.path = '/chart/config/preview';
});

async function openChartEditor(cid) {
  editingCid = cid;
  addTarget = null;
  previewHeight = chartHeight(cid);
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  fd.append('cid', cid);
  const res = await fetch('/chart/config/form', { method: 'POST', body: fd });
  modalBox.innerHTML = await res.text();
  modalOverlay.classList.add('open');
  formLoaded();
}

// Open the same modal in "add" mode. `mode` is 'row' (new row) or 'cell' (add to
// an existing row); `index` is the insert-before ordinal / 'end', or the row
// ordinal for 'cell'.
async function openAddChart(mode, index) {
  editingCid = null;
  addTarget = { mode, index };
  previewHeight = PREVIEW_HEIGHT;
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  fd.append('add_type', 'table');
  fd.append('add_mode', mode);
  fd.append('add_index', index);
  const res = await fetch('/chart/config/add-form', { method: 'POST', body: fd });
  modalBox.innerHTML = await res.text();
  modalOverlay.classList.add('open');
  formLoaded();
}

// Show a confirm dialog before deleting a chart.
function openDeleteConfirm(cid) {
  editingCid = null;
  addTarget = null;
  modalBox.innerHTML =
    '<div class="ff-modal-head"><span class="ff-modal-title">Delete chart</span></div>' +
    '<div class="ff-modal-body"><p class="ff-confirm-text"></p></div>' +
    '<div class="ff-modal-error" hidden></div>' +
    '<div class="ff-modal-foot">' +
    '<button type="button" class="ff-btn ff-cancel">Cancel</button>' +
    '<button type="button" class="ff-btn ff-danger" data-delete-cid>Delete</button>' +
    '</div>';
  // textContent so the id can't inject markup.
  modalBox.querySelector('.ff-confirm-text').textContent =
    'Delete "' + cid + '"? It will be removed from the dashboard.';
  modalBox.querySelector('[data-delete-cid]').dataset.deleteCid = cid;
  modalOverlay.classList.add('open');
}

// Same confirm dialog for a header/separator, keyed by its layout-item index.
function openItemDeleteConfirm(index, kind) {
  editingCid = null;
  addTarget = null;
  modalBox.innerHTML =
    '<div class="ff-modal-head"><span class="ff-modal-title">Delete ' + kind + '</span></div>' +
    '<div class="ff-modal-body"><p class="ff-confirm-text"></p></div>' +
    '<div class="ff-modal-error" hidden></div>' +
    '<div class="ff-modal-foot">' +
    '<button type="button" class="ff-btn ff-cancel">Cancel</button>' +
    '<button type="button" class="ff-btn ff-danger" data-delete-item>Delete</button>' +
    '</div>';
  modalBox.querySelector('.ff-confirm-text').textContent =
    'Delete this ' + kind + '? It will be removed from the dashboard.';
  modalBox.querySelector('[data-delete-item]').dataset.deleteItem = index;
  modalOverlay.classList.add('open');
}

// Pencil edits, trash deletes, gutter "+" adds. All ignored while the pane is hidden.
outEl.addEventListener('click', e => {
  // Switching tabs is a view action (not an edit), so allow it even in Preview
  // where the editor pane is hidden. During a move the capture handler below
  // gets the click first, so this only fires when not moving.
  const tabSwitchNav = e.target.closest('.fireflyer-tab-switch');
  if (tabSwitchNav) { switchTab(parseInt(tabSwitchNav.dataset.tabIndex, 10)); return; }
  // An empty dashboard's big +: whatever the mode, on to adding its first chart.
  if (e.target.closest('.fireflyer-add-first')) {
    if (currentMode !== 'edit') setMode('edit');
    openAddChart('row', 'end');
    return;
  }
  if (editingDisabled()) return;
  // Charts carry data-cid; headers/separators carry data-item-index; tabs carry
  // data-tab-index. The move, edit and delete buttons are shared markup, so
  // branch on which identifier is present.
  const addSwitchTab = e.target.closest('.fireflyer-switch-add');
  if (addSwitchTab) { addTabToSwitch(addSwitchTab.dataset.switchItem); return; }
  const move = e.target.closest('.fireflyer-move-btn');
  if (move) {
    if (move.dataset.switchTab !== undefined) enterSwitchTabMove(move.dataset.switchItem, move.dataset.switchTab, move.closest('.fireflyer-switch-tab-wrap'));
    else if (move.dataset.cid) enterMove(move.dataset.cid);
    else if (move.dataset.tabIndex !== undefined) enterTabMove(move.dataset.tabIndex, move.closest('.fireflyer-tab-wrap'));
    else enterItemMove(move.dataset.itemIndex, move.closest('.fireflyer-dashboard-item'));
    return;
  }
  const edit = e.target.closest('.fireflyer-edit-btn');
  if (edit) {
    if (edit.dataset.switchTab !== undefined) startSwitchTabEdit(edit.closest('.fireflyer-switch-tab-wrap').querySelector('.fireflyer-switch-tab'));
    else if (edit.dataset.cid) openChartEditor(edit.dataset.cid);
    else if (edit.dataset.tabIndex !== undefined) startTabEdit(edit.closest('.fireflyer-tab-wrap').querySelector('.fireflyer-tab-switch'));
    else startHeaderEdit(edit.closest('.fireflyer-dashboard-item').querySelector('.fireflyer-dashboard-header'));
    return;
  }
  const del = e.target.closest('.fireflyer-delete-btn');
  if (del) {
    if (del.dataset.switchTab !== undefined) openSwitchTabDeleteConfirm(del.dataset.switchItem, del.dataset.switchTab);
    else if (del.dataset.cid) openDeleteConfirm(del.dataset.cid);
    else if (del.dataset.tabIndex !== undefined) openTabDeleteConfirm(del.dataset.tabIndex);
    else openItemDeleteConfirm(del.dataset.itemIndex, del.closest('.fireflyer-dashboard-item').dataset.kind);
    return;
  }
  const addCell = e.target.closest('.fireflyer-add-cell');
  if (addCell) { openAddChart('cell', addCell.dataset.row); return; }
  const addRow = e.target.closest('.fireflyer-add-row-btn');
  if (addRow) { showAddMenu(addRow, addRow.closest('.fireflyer-add-row').dataset.before); return; }
});

// Insert-row "+" opens a small menu: chart (modal), header, or separator.
const addMenu = document.getElementById('ff-addmenu');
let addMenuBefore = null;

function showAddMenu(btn, before) {
  addMenuBefore = before;
  const r = btn.getBoundingClientRect();
  addMenu.style.left = (r.right + 6) + 'px';
  addMenu.style.top = r.top + 'px';
  addMenu.hidden = false;
}
function hideAddMenu() { addMenu.hidden = true; addMenuBefore = null; }

async function insertLayoutItem(kind, before) {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  fd.append('kind', kind);
  fd.append('before', before);
  const res = await fetch('/chart/config/insert-item', { method: 'POST', body: fd });
  const data = await res.json();
  if (!data.ok) { flash(data.error || 'Could not insert.'); return; }
  codeEl.value = data.yaml;
  run();
}

addMenu.addEventListener('click', e => {
  const opt = e.target.closest('[data-add-kind]');
  if (!opt) return;
  const kind = opt.dataset.addKind;
  const before = addMenuBefore;
  hideAddMenu();
  if (kind === 'chart') openAddChart('row', before);
  else if (kind === 'tab') insertTab(before);
  else if (kind === 'switch') insertSwitch(before);
  else insertLayoutItem(kind, before);
});

// Dismiss the menu on an outside click or Escape.
document.addEventListener('click', e => {
  if (!addMenu.hidden && !addMenu.contains(e.target) && !e.target.closest('.fireflyer-add-row-btn')) hideAddMenu();
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') hideAddMenu(); });

// Double-click a header (edit mode) to rename it inline. Enter/blur saves,
// Escape cancels; the save rewrites the header line and re-renders.
outEl.addEventListener('dblclick', e => {
  if (editingDisabled() || inMove()) return;
  const h = e.target.closest('.fireflyer-dashboard-header.fireflyer-editable');
  if (h) startHeaderEdit(h);
});

// Editing a header borrows move mode's focus feel: the rest of the dashboard dims
// and its hover affordances are suppressed (.ff-focus-mode), and the same topbar
// cancel button appears. `currentHeaderFinish` lets that button / Esc cancel the
// active edit. Enter (or blur) saves; Esc / cancel button restores the original.
// Inline rename shared by headers and tabs: `el` becomes contentEditable, the
// dashboard enters focus mode (dims the rest, shows the topbar cancel), and
// `saveFn(text)` runs on Enter/blur. `sourceEl` stays lit while editing.
// `onCancel` (optional) runs instead of restoring the text when the edit is
// cancelled — used to undo a just-added tab.
let currentHeaderFinish = null;
function beginInlineEdit(el, sourceEl, saveFn, onCancel) {
  const original = el.textContent;
  const dash = dashboardEl();
  el.contentEditable = 'true';
  el.classList.add('editing');
  if (dash) dash.classList.add('ff-focus-mode');
  if (sourceEl) sourceEl.classList.add('ff-edit-source');
  positionMoveDiscard();
  moveDiscard.hidden = false;
  el.focus();
  const range = document.createRange();
  range.selectNodeContents(el);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);

  let done = false;
  function finish(save) {
    if (done) return;
    done = true;
    currentHeaderFinish = null;
    el.contentEditable = 'false';
    el.classList.remove('editing');
    if (dash) dash.classList.remove('ff-focus-mode');
    if (sourceEl) sourceEl.classList.remove('ff-edit-source');
    moveDiscard.hidden = true;
    el.removeEventListener('keydown', onKey);
    el.removeEventListener('blur', onBlur);
    const text = el.textContent.trim();
    if (save && text && text !== original) saveFn(text);
    // With onCancel set (a just-added tab), anything short of a real new name —
    // Esc, blur, or keeping the default — undoes the add: name it or cancel.
    else if (onCancel) onCancel();
    else el.textContent = original;           // plain rename -> restore the text
  }
  currentHeaderFinish = finish;
  function onKey(ev) {
    if (ev.key === 'Enter') { ev.preventDefault(); finish(true); }
    else if (ev.key === 'Escape') { ev.preventDefault(); finish(false); }
  }
  function onBlur() { finish(true); }
  el.addEventListener('keydown', onKey);
  el.addEventListener('blur', onBlur);
}

function startHeaderEdit(h) {
  beginInlineEdit(h, h.closest('.fireflyer-dashboard-item'), text => saveHeader(h.dataset.headerIndex, text));
}
function startTabEdit(el) {
  if (!el) return;
  beginInlineEdit(el, el.closest('.fireflyer-tab-wrap'), text => saveTab(el.dataset.tabIndex, text));
}
// A freshly added tab: force a name. `revertYaml` is the pre-add document, so
// cancelling (Esc/✕/blur/keeping the default) removes the just-added tab.
function startTabEditForNew(el, revertYaml) {
  if (!el) { return; }
  beginInlineEdit(
    el, el.closest('.fireflyer-tab-wrap'),
    text => saveTab(el.dataset.tabIndex, text),
    () => { codeEl.value = revertYaml; run(); },
  );
}

async function saveHeader(index, text) {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  fd.append('index', index);
  fd.append('text', text);
  const res = await fetch('/chart/config/header', { method: 'POST', body: fd });
  const data = await res.json();
  if (!data.ok) { flash(data.error || 'Could not rename.'); return; }
  codeEl.value = data.yaml;
  run();
}

// --- Tabs -------------------------------------------------------------------
// The tab bar's editor gestures. Switching re-runs on the chosen tab (only its
// charts load). Add/rename/move/delete post to the tab config routes, swap the
// returned YAML in, and re-run — same pattern as the header/chart gestures.
async function postTab(url, params) {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  for (const [k, v] of Object.entries(params)) fd.append(k, v);
  const res = await fetch(url, { method: 'POST', body: fd });
  const data = await res.json();
  if (!data.ok) { flash(data.error || 'Tab action failed.'); return null; }
  codeEl.value = data.yaml;
  return data;
}

async function switchTab(index) {
  // A chart move OR a tab move can span tabs — keep whichever is active alive so
  // the target row can be found in another tab.
  const chartMove = moveCid;
  const tabMove = moveTabIndex;
  activeTab = index;
  await run();
  if (chartMove !== null) enterMove(chartMove);
  else if (tabMove !== null) enterTabMove(tabMove, outEl.querySelector('.fireflyer-tab-wrap[data-tab-index="' + tabMove + '"]'));
}

// "Tab" in the between-rows "+" menu. On a flat dashboard the first pick enables
// tabs by wrapping the whole layout in one tab; once tabbed, a pick splits the
// current tab at that gap. Either way the new tab opens for a forced rename —
// cancelling undoes the add (reverting to `prevYaml`).
async function insertTab(before) {
  const prevYaml = codeEl.value;
  if (!outEl.querySelector('.fireflyer-tabs')) {
    if (await postTab('/chart/config/tab-add-first', {})) {
      activeTab = 0;
      await run();
      startTabEditForNew(outEl.querySelector('.fireflyer-tab-switch[data-tab-index="0"]'), prevYaml);
    }
    return;
  }
  if (await postTab('/chart/config/tab-insert', { before })) {
    await run();
    // insert_tab names the new tab "New tab"; the forced rename keeps at most one
    // such tab around, so this reliably finds the one just added.
    startTabEditForNew(outEl.querySelector('.fireflyer-tab-switch[data-tab-name="New tab"]'), prevYaml);
  }
}

function saveTab(index, name) {
  postTab('/chart/config/tab-rename', { index, name }).then(d => { if (d) run(); });
}

// First tab dissolves every tab back to a flat list; any other merges into the
// previous. Read the tab names from the bar so the first-tab confirm can list
// what will be removed.
function openTabDeleteConfirm(index) {
  editingCid = null;
  addTarget = null;
  const names = [...outEl.querySelectorAll('.fireflyer-tab-switch')].map(t => t.textContent);
  const first = String(index) === '0';
  const msg = first
    ? 'Deleting the first tab removes all tabs and flattens the dashboard. Tabs removed: ' + names.join(', ') + '.'
    : 'Delete tab "' + (names[index] || '') + '"? Its charts merge into the previous tab.';
  modalBox.innerHTML =
    '<div class="ff-modal-head"><span class="ff-modal-title">Delete tab</span></div>' +
    '<div class="ff-modal-body"><p class="ff-confirm-text"></p></div>' +
    '<div class="ff-modal-error" hidden></div>' +
    '<div class="ff-modal-foot">' +
    '<button type="button" class="ff-btn ff-cancel">Cancel</button>' +
    '<button type="button" class="ff-btn ff-danger" data-delete-tab>Delete</button>' +
    '</div>';
  modalBox.querySelector('.ff-confirm-text').textContent = msg;
  modalBox.querySelector('[data-delete-tab]').dataset.deleteTab = index;
  modalOverlay.classList.add('open');
}

// --- Switches ---------------------------------------------------------------
// A switch's gestures, as the dashboard's tabs': its tabs switch by themselves
// (htmx, that switch only); add, rename, reorder and delete post to the switch
// config routes and re-run. A switch is named by its layout item
// (`data-switch-item`), a tab by its place.
const switchTabEl = (item, index) =>
  outEl.querySelector('.fireflyer-switch-tab[data-switch-item="' + item + '"][data-switch-tab="' + index + '"]');

// A tab being renamed is text to type in, not a tab to click.
document.addEventListener('htmx:confirm', e => {
  if (e.detail.elt.classList && e.detail.elt.classList.contains('editing')) e.preventDefault();
});

// "Switch" in the between-rows "+" menu: the items below the gap become its
// first tab, named at once — cancelling undoes the add.
async function insertSwitch(before) {
  const prevYaml = codeEl.value;
  if (!await postTab('/chart/config/switch-insert', { before })) return;
  await run();
  startSwitchTabEditForNew(outEl.querySelector('.fireflyer-switch-tab[data-tab-name="New tab"]'), prevYaml);
}
async function addTabToSwitch(item) {
  const prevYaml = codeEl.value;
  if (!await postTab('/chart/config/switch-tab-add', { item })) return;
  await run();
  const tabs = outEl.querySelectorAll('.fireflyer-switch-tab[data-switch-item="' + item + '"]');
  startSwitchTabEditForNew(tabs[tabs.length - 1], prevYaml);
}
function startSwitchTabEdit(el) {
  if (!el) return;
  beginInlineEdit(el, el.closest('.fireflyer-switch-tab-wrap'), text => saveSwitchTab(el, text));
}
function startSwitchTabEditForNew(el, revertYaml) {
  if (!el) return;
  beginInlineEdit(el, el.closest('.fireflyer-switch-tab-wrap'), text => saveSwitchTab(el, text),
    () => { codeEl.value = revertYaml; run(); });
}
function saveSwitchTab(el, name) {
  postTab('/chart/config/switch-tab-rename', {
    item: el.dataset.switchItem, index: el.dataset.switchTab, name,
  }).then(d => { if (d) run(); });
}
function openSwitchTabDeleteConfirm(item, index) {
  editingCid = null;
  addTarget = null;
  const el = switchTabEl(item, index);
  const count = outEl.querySelectorAll('.fireflyer-switch-tab[data-switch-item="' + item + '"]').length;
  const msg = count <= 2
    ? 'Delete tab "' + (el ? el.textContent : '') + '"? The switch goes, and its rows stay in its place.'
    : 'Delete tab "' + (el ? el.textContent : '') + '"? Its charts go to the tab ' + (String(index) === '0' ? 'after' : 'before') + ' it.';
  modalBox.innerHTML =
    '<div class="ff-modal-head"><span class="ff-modal-title">Delete tab</span></div>' +
    '<div class="ff-modal-body"><p class="ff-confirm-text"></p></div>' +
    '<div class="ff-modal-error" hidden></div>' +
    '<div class="ff-modal-foot">' +
    '<button type="button" class="ff-btn ff-cancel">Cancel</button>' +
    '<button type="button" class="ff-btn ff-danger" data-delete-switch-tab>Delete</button>' +
    '</div>';
  modalBox.querySelector('.ff-confirm-text').textContent = msg;
  const btn = modalBox.querySelector('[data-delete-switch-tab]');
  btn.dataset.item = item;
  btn.dataset.index = index;
  modalOverlay.classList.add('open');
}
// During a move, a click on a switch's tab opens it (the move stays, its drop
// zones drawn again), so a chart can go into another tab. Every tab is in the
// page: its radio shows it, and its `change` tells the server (htmx).
function openSwitchTabInMove(el) {
  const chart = moveCid;
  const radio = el.control;
  if (chart === null || !radio) return;
  exitMove();
  radio.checked = true;
  radio.dispatchEvent(new Event('change', { bubbles: true }));
  enterMove(chart);
}

// --- Move mode --------------------------------------------------------------
// Click a chart's "move" button to enter move mode: the picked chart stays lit,
// every other interaction (resize, edit, add, crossfilter) is turned off, and
// every valid spot lights up as a blue box — the column zones (place before/after
// a cell) plus the between-rows strips (into a new row). The hovered box goes
// solid as a placement preview. Click a box to commit (server rewrites the
// layout, we re-render); Esc/Cancel exits.
// A move is either a chart (moveCid set) or a header/separator (moveItemIndex
// set). A header/separator can only land between rows, so it uses just the
// between-row strips — no side/merge zones.
let moveCid = null;
let moveItemIndex = null;
let moveTabIndex = null;
let moveSwitchTab = null;         // {item, index}: a switch's tab, to reorder
const inMove = () => moveCid !== null || moveItemIndex !== null || moveTabIndex !== null || moveSwitchTab !== null;
const dashboardEl = () => outEl.querySelector('.fireflyer-dashboard');
const moveDiscard = document.getElementById('ff-move-cancel');
const outputPane = outEl.closest('.pane');

// Align the cancel button's left edge with the output pane so it covers exactly
// the right side, no matter where the pane split is dragged.
function positionMoveDiscard() {
  moveDiscard.style.left = outputPane.getBoundingClientRect().left + 'px';
}
new ResizeObserver(() => { if (inMove() || currentHeaderFinish) positionMoveDiscard(); }).observe(outputPane);

async function postMove(url, params) {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  for (const [k, v] of Object.entries(params)) fd.append(k, v);
  const res = await fetch(url, { method: 'POST', body: fd });
  const data = await res.json();
  if (!data.ok) { flash(data.error || 'Could not move.'); return; }
  codeEl.value = data.yaml;
  run();
}

// Build the drop zones for move mode, per the documented rules:
//  R1/R3/R4 — a SIDE zone on the left and right of every chart (except the
//    dragged one), at the chart's own height; a merged chart's cell is tall, so
//    its sides are full height and dropping there adopts its span.
//  R2 — common borders collapse to ONE drop (dedup), keeping the taller side.
//  R6 — no side zone on the dragged chart, nor on any border it shares.
//  R5 — a SINGLE merge bar, only for the dragged chart, only if a chart-row is
//    directly below it: a long bar down its centre into that row — drop to grow
//    it down one row (merge_down).
//  (between-rows: the whole-width add-row strips + internal-group gaps.)
function buildMoveZones() {
  const dash = dashboardEl();
  if (!dash) return;
  const overlay = document.createElement('div');
  overlay.className = 'ff-move-overlay';
  const base = dash.getBoundingClientRect();
  // A switch's other tabs are in the page too, hidden: no zones there.
  const cells = [...dash.querySelectorAll('.fireflyer-dashboard-cell[data-cid]')].filter(isShown);
  const breaks = [...dash.querySelectorAll('.fireflyer-dashboard-header, .fireflyer-dashboard-separator')]
    .filter(isShown).map(el => { const r = el.getBoundingClientRect(); return (r.top + r.bottom) / 2; });
  const srcCell = dash.querySelector('.fireflyer-dashboard-cell.ff-move-source');
  // A MERGED dragged chart keeps its shared borders (R3): each is a per-row
  // unmerge zone — dropping there puts it back single-row in that row. A plain
  // dragged chart suppresses them (R6).
  const srcMerged = srcCell && (srcCell.style.gridRow || '').includes('span');

  // Candidate side zones: both edges of every chart, grouped into visual rows.
  const bands = new Map();
  cells.forEach(c => {
    const k = Math.round(c.getBoundingClientRect().top);
    if (!bands.has(k)) bands.set(k, []);
    bands.get(k).push(c);
  });
  const cand = [];
  bands.forEach(band => {
    const sorted = band.sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
    sorted.forEach((cell, i) => {
      if (cell.dataset.cid === moveCid) return;                        // R6: not the dragged chart itself
      const r = cell.getBoundingClientRect();
      const merged = (cell.style.gridRow || '').includes('span');
      const leftMoved = !srcMerged && i > 0 && sorted[i - 1].dataset.cid === moveCid;    // R6 (R3 keeps them)
      const rightMoved = !srcMerged && i < sorted.length - 1 && sorted[i + 1].dataset.cid === moveCid;
      if (!leftMoved) cand.push({ x: r.left, top: r.top, bottom: r.bottom, h: r.height, dst: cell.dataset.cid, pos: 'before', merged });
      if (!rightMoved) cand.push({ x: r.right, top: r.top, bottom: r.bottom, h: r.height, dst: cell.dataset.cid, pos: 'after', merged });
    });
  });
  dedupBorders(cand).forEach(z => addZone(overlay, base, z.x, z.top, z.h, z.dst, z.pos));

  // R5: the one merge bar, for the dragged chart, if a chart-row sits below it.
  if (srcCell) {
    const r = srcCell.getBoundingClientRect();
    const belowBottom = rowBelow(cells, r, breaks);
    if (belowBottom !== null) addMergeZone(overlay, base, (r.left + r.right) / 2, r.top, belowBottom - r.top);
  }

  dash.querySelectorAll('.fireflyer-dashboard-row').forEach(row => {
    const rc = [...row.querySelectorAll('.fireflyer-dashboard-cell[data-cid]')].filter(isShown);
    if (rc.length) addInternalRowZones(overlay, base, row, rc);
  });
  dash.appendChild(overlay);
}
// On the screen: not in a switch's hidden tab (display: none has no boxes).
const isShown = el => el.getClientRects().length > 0;
// Collapse duplicate common borders (R2) — but only between NON-merged charts. A
// merged chart keeps its own full-height side zone (R5), so two zones on one
// border are dropped to one only when neither is merged; a merged chart's side
// always survives and sits next to the neighbour's.
function dedupBorders(zones) {
  const kept = [];
  zones.forEach(z => {
    const dup = !z.merged && kept.find(k =>
      !k.merged && Math.abs(k.x - z.x) < 14 && z.top < k.bottom - 4 && z.bottom > k.top + 4);
    if (!dup) kept.push(z);
  });
  return kept;
}
// Bottom y of the row directly below rect `r` — the nearest row of cells whose
// top sits below r, with no header/separator between. null if there's none.
function rowBelow(cells, r, breaks) {
  let nextTop = Infinity;
  cells.forEach(c => {
    const t = c.getBoundingClientRect().top;
    if (t > r.bottom - 4 && t < nextTop) nextTop = t;
  });
  if (!isFinite(nextTop)) return null;
  if (breaks.some(y => y > r.bottom && y < nextTop)) return null;
  // The row's own height is its SHORTEST cell — a cell that itself spans further
  // down (e.g. a 2-row pie) must not stretch the merge bar past one row.
  let bottom = null;
  cells.forEach(c => {
    const cr = c.getBoundingClientRect();
    if (Math.abs(cr.top - nextTop) < 4) bottom = Math.min(bottom === null ? cr.bottom : bottom, cr.bottom);
  });
  return bottom;
}
function addMergeZone(overlay, base, cx, top, height) {
  const z = document.createElement('div');
  z.className = 'ff-move-zone ff-move-zone-span';
  z.style.left = (cx - base.left) + 'px';
  z.style.top = (top - base.top) + 'px';
  z.style.height = height + 'px';
  z.dataset.mergeDown = '1';
  overlay.appendChild(z);
}
// A multi-row group renders as one grid; add a horizontal box at each boundary
// between its rows so a chart can be dropped into its own row between them.
function addInternalRowZones(overlay, base, row, cells) {
  const ordinals = (row.dataset.ordinals || '').split(',').filter(Boolean);
  if (ordinals.length < 2) return;
  const rr = row.getBoundingClientRect();
  const tops = [...new Set(cells.map(c => Math.round(c.getBoundingClientRect().top)))].sort((a, b) => a - b);
  for (let i = 1; i < tops.length && i < ordinals.length; i++) {
    const z = document.createElement('div');
    z.className = 'ff-move-zone-h';
    z.style.left = (rr.left - base.left) + 'px';
    z.style.top = (tops[i] - base.top) + 'px';
    z.style.width = rr.width + 'px';
    z.dataset.before = ordinals[i];   // new row before this YAML row
    overlay.appendChild(z);
  }
}
function addZone(overlay, base, x, top, height, dst, position) {
  const z = document.createElement('div');
  z.className = 'ff-move-zone';
  z.style.left = (x - base.left) + 'px';
  z.style.top = (top - base.top) + 'px';
  z.style.height = height + 'px';
  z.dataset.dst = dst;
  z.dataset.position = position;
  overlay.appendChild(z);
}

function enterMove(cid) {
  moveCid = cid;
  const dash = dashboardEl();
  if (dash) {
    dash.classList.add('ff-move-mode');
    const src = dash.querySelector('.fireflyer-dashboard-cell[data-cid="' + cid + '"]');
    if (src) src.classList.add('ff-move-source');
    buildMoveZones();
  }
  positionMoveDiscard();
  moveDiscard.hidden = false;
}
// Header/separator move: no drop-zone overlay — the between-row strips (already
// lit by ff-move-mode) are the only valid targets.
function enterItemMove(index, itemEl) {
  moveItemIndex = index;
  const dash = dashboardEl();
  if (dash) {
    dash.classList.add('ff-move-mode');
    if (itemEl) {
      itemEl.classList.add('ff-move-source');
      // The strips right above and below the item are no-ops (they'd drop it back
      // where it already is), so hide them — only real relocations stay lit.
      [itemEl.previousElementSibling, itemEl.nextElementSibling].forEach(el => {
        if (el && el.classList.contains('fireflyer-add-row')) el.classList.add('ff-move-hidden-strip');
      });
    }
  }
  positionMoveDiscard();
  moveDiscard.hidden = false;
}
// Tab move, two kinds of drop:
//   - a zone in the tab bar, between tabs: the tab swaps places there with all
//     its rows (/chart/config/tab-reorder). Not the two zones beside the tab
//     itself — dropping there changes nothing.
//   - a between-row strip (already lit by ff-move-mode): only the tab's key
//     line moves, reassigning the rows that then fall under it. Not for the
//     first tab, whose rows would be left with no tab: its strips are hidden.
function enterTabMove(index, wrapEl) {
  moveTabIndex = index;
  const dash = dashboardEl();
  if (dash) {
    dash.classList.add('ff-move-mode');
    if (wrapEl) wrapEl.classList.add('ff-move-source');
    addTabZones(dash, parseInt(index, 10));
    if (parseInt(index, 10) === 0) {
      dash.querySelectorAll('.fireflyer-add-row').forEach(s => s.classList.add('ff-move-hidden-strip'));
    }
  }
  positionMoveDiscard();
  moveDiscard.hidden = false;
}
function addTabZones(dash, index) {
  const bar = dash.querySelector('.fireflyer-tabs');
  if (!bar) return;
  const wraps = [...bar.querySelectorAll('.fireflyer-tab-wrap')];
  // Zone `to` sits before tab `to`; the last one after every tab.
  wraps.forEach((wrap, to) => {
    if (to !== index && to !== index + 1) wrap.before(tabZone(to));
  });
  if (wraps.length !== index + 1) bar.append(tabZone(wraps.length));
}
// A switch's tab moves in its own bar only: a zone between its tabs swaps it
// there, rows and all (/chart/config/switch-tab-reorder).
function enterSwitchTabMove(item, index, wrapEl) {
  moveSwitchTab = { item, index: parseInt(index, 10) };
  const dash = dashboardEl();
  if (dash) dash.classList.add('ff-move-mode');
  if (wrapEl) {
    wrapEl.classList.add('ff-move-source');
    const wraps = [...wrapEl.parentElement.querySelectorAll(':scope > .fireflyer-switch-tab-wrap')];
    const at = moveSwitchTab.index;
    wraps.forEach((wrap, to) => { if (to !== at && to !== at + 1) wrap.before(tabZone(to)); });
    if (wraps.length !== at + 1) wraps[wraps.length - 1].after(tabZone(wraps.length));
  }
  positionMoveDiscard();
  moveDiscard.hidden = false;
}
function tabZone(to) {
  const zone = document.createElement('div');
  zone.className = 'ff-tab-zone';
  zone.dataset.to = to;
  zone.title = 'Move the tab here';
  return zone;
}
function exitMove() {
  const dash = dashboardEl();
  if (dash) {
    dash.classList.remove('ff-move-mode');
    dash.querySelectorAll('.ff-move-source').forEach(el => el.classList.remove('ff-move-source'));
    dash.querySelectorAll('.ff-move-hidden-strip').forEach(el => el.classList.remove('ff-move-hidden-strip'));
    dash.querySelectorAll('.ff-tab-zone').forEach(el => el.remove());
    const overlay = dash.querySelector('.ff-move-overlay');
    if (overlay) overlay.remove();
  }
  moveDiscard.hidden = true;
  moveCid = null;
  moveItemIndex = null;
  moveTabIndex = null;
  moveSwitchTab = null;
}

// While moving, capture clicks: a blue box commits, anything else cancels — and
// the event is swallowed so nothing else (crossfilter, chart controls) fires.
outEl.addEventListener('click', e => {
  if (!inMove()) return;
  e.preventDefault();
  e.stopPropagation();
  // Switching tabs mid-move lets a chart or a tab boundary be dropped into
  // another tab: the move stays alive across the re-render (switchTab re-enters
  // it), so the target row can be found there. (A header/separator move stays in
  // the current view.)
  const tabSwitch = e.target.closest('.fireflyer-tab-switch');
  if (tabSwitch) {
    if (moveCid !== null || moveTabIndex !== null) switchTab(parseInt(tabSwitch.dataset.tabIndex, 10));
    return;
  }
  if (moveSwitchTab !== null) {
    const zoneEl = e.target.closest('.ff-tab-zone');
    if (zoneEl) {
      const { item, index } = moveSwitchTab;
      exitMove();
      postMove('/chart/config/switch-tab-reorder', { item, index, to: zoneEl.dataset.to });
    }
    return;
  }
  const switchTabNav = e.target.closest('.fireflyer-switch-tab');
  if (switchTabNav) { openSwitchTabInMove(switchTabNav); return; }
  const strip = e.target.closest('.fireflyer-add-row');
  // Tab move: only a between-row strip is valid — it repositions the tab's
  // boundary there (reordering the tab and reassigning the rows below it).
  if (moveTabIndex !== null) {
    const tabZoneEl = e.target.closest('.ff-tab-zone');
    if (tabZoneEl) {
      const index = moveTabIndex;
      exitMove();
      postMove('/chart/config/tab-reorder', { index, to: tabZoneEl.dataset.to });
    } else if (strip) {
      const index = moveTabIndex;
      exitMove();
      postMove('/chart/config/tab-move', { index, before: strip.dataset.before });
    }
    return;
  }
  // Header/separator: only a between-row strip is a valid drop; anything else
  // is a miss (move mode stays active until Esc/Cancel or an outside click).
  if (moveItemIndex !== null) {
    if (strip) {
      const index = moveItemIndex;
      exitMove();
      postMove('/chart/config/move-item', { index, before: strip.dataset.before });
    }
    return;
  }
  const zone = e.target.closest('.ff-move-zone, .ff-move-zone-h');
  const src = moveCid;
  if (zone && zone.dataset.mergeDown) {
    exitMove();
    postMove('/chart/config/merge-down', { cid: src });
  } else if (zone && zone.dataset.dst) {
    exitMove();
    postMove('/chart/config/move', { src, dst: zone.dataset.dst, position: zone.dataset.position });
  } else if (zone && zone.dataset.before !== undefined) {
    exitMove();
    postMove('/chart/config/new-row', { src, before: zone.dataset.before });
  } else if (strip) {
    exitMove();
    postMove('/chart/config/new-row', { src, before: strip.dataset.before });
  }
  // A miss inside the pane (a chart or blank space) does nothing — the click is
  // already swallowed, so move mode stays active. Only Esc/Cancel or a click
  // outside the pane exits.
}, true);

// Block every other pointer interaction (resize starts on mousedown) while moving.
outEl.addEventListener('mousedown', e => { if (inMove()) e.stopPropagation(); }, true);

// During a header edit, cancel on mousedown and preventDefault so the header
// keeps focus (a plain click would blur it first and save). Move mode uses click.
moveDiscard.addEventListener('mousedown', e => {
  if (currentHeaderFinish) { e.preventDefault(); currentHeaderFinish(false); }
});
moveDiscard.addEventListener('click', () => { if (inMove()) exitMove(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && inMove()) exitMove(); });
// A click anywhere outside the output pane (editor, topbar, blank space) cancels
// the move — clicks inside the pane are handled above (a zone commits, a miss
// cancels), and are stopped from reaching here.
document.addEventListener('click', e => {
  if (inMove() && !outEl.contains(e.target)) exitMove();
});

// Confirm-delete button inside the modal.
modalBox.addEventListener('click', async e => {
  const chartBtn = e.target.closest('[data-delete-cid]');
  const itemBtn = e.target.closest('[data-delete-item]');
  const tabBtn = e.target.closest('[data-delete-tab]');
  const switchTabBtn = e.target.closest('[data-delete-switch-tab]');
  if (!chartBtn && !itemBtn && !tabBtn && !switchTabBtn) return;
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  let url;
  if (switchTabBtn) {
    fd.append('item', switchTabBtn.dataset.item);
    fd.append('index', switchTabBtn.dataset.index);
    url = '/chart/config/switch-tab-delete';
  }
  else if (chartBtn) { fd.append('cid', chartBtn.dataset.deleteCid); url = '/chart/config/delete'; }
  else if (itemBtn) { fd.append('index', itemBtn.dataset.deleteItem); url = '/chart/config/delete-item'; }
  else { fd.append('index', tabBtn.dataset.deleteTab); url = '/chart/config/tab-delete'; }
  const res = await fetch(url, { method: 'POST', body: fd });
  const data = await res.json();
  if (!data.ok) {
    const err = modalBox.querySelector('.ff-modal-error');
    err.textContent = data.error || 'Could not delete.';
    err.hidden = false;
    return;
  }
  codeEl.value = data.yaml;
  closeModal();
  run();
});

// Backdrop / Cancel / Escape close.
modalOverlay.addEventListener('click', e => {
  if (e.target === modalOverlay || e.target.closest('.ff-cancel')) closeModal();
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && modalOverlay.classList.contains('open')) closeModal();
});

// Swapping the chart type re-fetches the form so its fields match the new
// type's params (overlapping values carry over from the saved config).
// A new dataset does the same, adding or editing: the calc and column fields
// then list that dataset's (the typed title carries over when adding). A pick
// from the dataset field's list (a `<datalist>`) counts at once; a typed name
// once the field is left.
async function refetchChartForm(form, type) {
  const fd = new FormData();
  fd.append('yaml_text', codeEl.value);
  const dataset = form.elements.dataset ? form.elements.dataset.value : '';
  let endpoint;
  if (editingCid === null) {           // add mode: rebuild the create form
    fd.append('add_type', type);
    fd.append('add_mode', addTarget.mode);
    fd.append('add_index', addTarget.index);
    fd.append('dataset', dataset);
    fd.append('title', form.elements.title ? form.elements.title.value : '');
    endpoint = '/chart/config/add-form';
  } else {                            // edit mode: rebuild for the new type / dataset
    fd.append('cid', editingCid);
    fd.append('type_override', type);
    fd.append('dataset', dataset);
    endpoint = '/chart/config/form';
  }
  form.dataset.loadedFor = dataset;
  const lastPreview = (modalBox.querySelector('.ff-modal-preview') || {}).innerHTML || '';
  const res = await fetch(endpoint, { method: 'POST', body: fd });
  modalBox.innerHTML = await res.text();
  const fresh = modalBox.querySelector('form');
  if (fresh) fresh.dataset.loadedFor = dataset;
  formLoaded(lastPreview);
}
modalBox.addEventListener('change', e => {
  const form = e.target.closest('form');
  if (!form || !form.elements.type) return;
  if (e.target.closest('[data-type-select]')) refetchChartForm(form, e.target.value);
  else if (e.target.name === 'dataset' && e.target.value !== (form.dataset.loadedFor || '')) {
    refetchChartForm(form, form.elements.type.value);
  }
});
// The dataset field's search (`params.DatasetParam`): typing narrows the list
// under it; a click, or ↑ ↓ and Enter, picks one — which rebuilds the form for
// that dataset at once. Esc or a click elsewhere closes it.
function comboOf(el) { return el && el.closest('.ff-combo'); }
function comboShow(combo, open) {
  combo.querySelector('.ff-combo-list').hidden = !open;
  combo.querySelector('input').setAttribute('aria-expanded', String(open));
}
// Portal mode: a pick of group beside it (`.ff-combo-group`) — the list shows
// that group's datasets, each named as the dashboard writes it (`sales:orders`
// for another group's).
function comboFilter(combo) {
  const q = combo.querySelector('input').value.trim().toLowerCase();
  const group = combo.querySelector('.ff-combo-group');
  let first = null;
  for (const item of combo.querySelectorAll('.ff-combo-item')) {
    const mine = !group || item.dataset.group === group.value;
    const hit = mine && (!q || item.textContent.toLowerCase().includes(q));
    item.hidden = !hit;
    item.classList.remove('is-active');
    if (hit && !first) first = item;
  }
  if (first && q) first.classList.add('is-active');
  comboShow(combo, !!first);
}
function comboPick(combo, item) {
  const input = combo.querySelector('input');
  input.value = item.dataset.value;
  comboShow(combo, false);
  const form = combo.closest('form');
  if (form && input.value !== (form.dataset.loadedFor || '')) refetchChartForm(form, form.elements.type.value);
}
modalBox.addEventListener('focusin', e => {
  const c = comboOf(e.target);
  if (c && !e.target.classList.contains('ff-combo-group')) comboFilter(c);
});
modalBox.addEventListener('change', e => {
  if (!e.target.classList.contains('ff-combo-group')) return;
  const c = comboOf(e.target);
  const input = c.querySelector('input');
  input.value = '';
  input.focus();                                 // the group's datasets, listed
});
modalBox.addEventListener('input', e => { const c = comboOf(e.target); if (c) comboFilter(c); });
// Typing and picks re-preview — not the dataset search (its pick rebuilds the
// form, which previews) or a filter's value search (it only narrows a list).
for (const kind of ['input', 'change']) {
  modalBox.addEventListener(kind, e => {
    if (!e.target.closest('.ff-modal-body') || comboOf(e.target) || e.target.name === 'filter_q') return;
    schedulePreview();
  });
}
modalBox.addEventListener('mousedown', e => {
  const item = e.target.closest('.ff-combo-item');
  if (item) { e.preventDefault(); comboPick(comboOf(item), item); }   // before the input blurs
});
modalBox.addEventListener('keydown', e => {
  const combo = comboOf(e.target);
  if (!combo || combo.querySelector('.ff-combo-list').hidden) return;
  const items = [...combo.querySelectorAll('.ff-combo-item:not([hidden])')];
  const at = items.findIndex(i => i.classList.contains('is-active'));
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    const next = items[(at + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length];
    items.forEach(i => i.classList.toggle('is-active', i === next));
    next.scrollIntoView({block: 'nearest'});
  } else if (e.key === 'Enter' && at >= 0) {
    e.preventDefault();
    comboPick(combo, items[at]);
  } else if (e.key === 'Escape') {
    e.stopPropagation();                       // close the list, not the modal
    comboShow(combo, false);
  }
});
modalBox.addEventListener('focusout', e => {
  const c = comboOf(e.target);
  if (c && !c.contains(e.relatedTarget)) comboShow(c, false);
});

// The filter builder's rows (chart modal, calcs manager) are filter-builder.js,
// shared with a dataset's permissions; it asks here which dashboard and dataset
// a row belongs to — its form's `dataset` field.
if (window.ffFilterBuilder) {
  window.ffFilterBuilder.context = row => {
    const form = row.closest('form');
    return {yaml_text: codeEl.value, filter_dataset: form && form.elements.dataset ? form.elements.dataset.value : ''};
  };
}

// The date-range picker is htmx (the same control the dashboard's filter panel
// uses), but htmx only wires markup it swapped in itself — not the modal's and
// the calcs manager's, which this script inserts. Watching both covers every
// path that fills them; `process` skips what it has already wired.
if (typeof MutationObserver !== 'undefined') {
  const wireHtmx = new MutationObserver(records => {
    if (!window.htmx) return;
    for (const r of records) window.htmx.process(r.target);
  });
  for (const el of [modalBox, calcsBody]) wireHtmx.observe(el, { childList: true, subtree: true });
}

// Save/Add: submit fields + current YAML; on success swap the editor and re-run.
// Edit posts to /save (needs cid); add posts to /create (placement is in the
// form's hidden inputs).
modalBox.addEventListener('submit', async e => {
  e.preventDefault();
  const form = e.target;
  if (form.id !== 'ff-modal-form') return;      // a form in the preview's chart isn't the chart's
  const fd = new FormData(form);
  fd.append('yaml_text', codeEl.value);
  let endpoint;
  if (editingCid === null) {
    endpoint = '/chart/config/create';
  } else {
    fd.append('cid', editingCid);
    endpoint = '/chart/config/save';
  }
  const res = await fetch(endpoint, { method: 'POST', body: fd });
  const data = await res.json();
  if (!data.ok) {
    const err = form.querySelector('.ff-modal-error');
    err.textContent = data.error || 'Could not save.';
    err.hidden = false;
    return;
  }
  codeEl.value = data.yaml;
  closeModal();
  run();
});

// The topbar's dropdowns (path, profile) are native <details>, which stay open
// until their own summary is clicked again: close one on a click outside it or
// on Esc, so opening anything else never leaves two open at once.
const TOPBAR_MENUS = 'details.ff-pathdd[open], details.ff-profile[open]';
document.addEventListener('mousedown', e => {
  for (const d of document.querySelectorAll(TOPBAR_MENUS)) if (!d.contains(e.target)) d.open = false;
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') for (const d of document.querySelectorAll(TOPBAR_MENUS)) d.open = false;
});
