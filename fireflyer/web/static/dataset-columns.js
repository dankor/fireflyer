// A dataset's columns, in four modes — as the dashboard editor has its own —
// and its permissions:
//   view     the columns: each one's key (its type icon: what its formula
//            gives, from the built data) and name, its description under
//            them, formula, example values and the dashboards using it
//   edit     a form: each column a key and a formula over the uploaded
//            columns, and under them a line with its name and description —
//            rename, drop (✕) or add (＋) columns, and the uploads
//            to keep (the clock); under them, a query dataset's connection
//            and SQL (read-only for a non-admin)
//   code     the same as YAML, in a code editor
//   compare  two versions of the mapping side by side (or one against yours);
//            the left one can be restored — loaded as an unsaved edit, which
//            saving builds as the next version (history only grows)
//   access   the roles that may read the dataset — all of it (Full, the column
//            picker's first entry), or the rows their filters let through
//            (the chart builder's filter rows) —
//            from the server (GET …/access); a role not listed may not. Save
//            posts them with the mapping's
//   explore  ask about the data, answered with charts (dataset-explore.js) —
//            while the AI assistant is on
//
// The mapping's YAML is the one source of truth: the form writes it as you go,
// the code editor edits it directly, and leaving the code editor has the server
// read it back (POST …/mapping/check) so the form shows what it says. Save
// posts it as the next version, which the server builds in the background; this
// page shows "building", polls, and reloads on the new version — or shows why
// it failed, keeping your edit to fix.
//
// Editor chrome (a dev tool), loaded only on a dataset's page.

import {EditorState} from '@codemirror/state';
import {
  EditorView, keymap, lineNumbers, highlightActiveLine, highlightActiveLineGutter, drawSelection,
} from '@codemirror/view';
import {defaultKeymap, history, historyKeymap, indentWithTab} from '@codemirror/commands';
import {syntaxHighlighting, indentUnit, bracketMatching} from '@codemirror/language';
import {yaml} from '@codemirror/lang-yaml';
import {MergeView} from '@codemirror/merge';
import {yamlStyle, scalarColours, editorTheme} from 'fireflyer/yaml-look';
import {stepPair} from 'fireflyer/diff-view';
import {sqlEditor as sqlCodeEditor} from 'fireflyer/sql-editor';
import {ColumnList, svg, esc, AUTO, KIND_ICONS} from 'fireflyer/dataset-view';
import {Explore} from 'fireflyer/dataset-explore';

const data = JSON.parse(document.getElementById('ds-data').textContent);
const panel = document.getElementById('ds-columns');
const modes = document.getElementById('ds-modes');
const saveBtn = document.getElementById('ds-save');
const discardBtn = document.getElementById('ds-discard');
const statusEl = document.getElementById('ds-status');
const toastEl = document.getElementById('ds-toast');
const base = data.url;
// The filter rows' requests (/filter/fields, /filter/values) aren't under the
// dataset's address: they say which group they're in, as the editor's say which
// dashboard (`X-FF-Group`).
const pageFetch = window.fetch;
window.fetch = (url, options) => {
  if (new URL(url, location.href).origin !== location.origin) return pageFetch(url, options);
  const headers = new Headers((options && options.headers) || {});
  headers.set('X-FF-Group', encodeURIComponent(data.group));
  return pageFetch(url, Object.assign({}, options, {headers}));
};
const look = [yaml(), syntaxHighlighting(yamlStyle), scalarColours, editorTheme];

let rules = [];                    // the columns being edited (`withUid`), set below
let source = data.source && {...data.source};   // a query dataset's {connection, query}
let keep = data.history || 0;      // `history:` — uploads kept before the one in use
let isDict = data.dictionary != null;                    // `type: dictionary`
let rowLimit = data.dictionary ?? data.defaultRowLimit;  // its `row_limit:`, kept while switched off
let text = data.mapping;           // the YAML being edited
let codeStale = false;             // edited as YAML since the form last read it
let mode = 'view';
let teardown = () => {};
const dirty = () => text !== data.mapping;

// --- modes -----------------------------------------------------------------------

modes.addEventListener('click', e => {
  const b = e.target.closest('button[data-mode]');
  if (b && b.dataset.mode !== mode) setMode(b.dataset.mode);
});

async function setMode(next, opts = {}) {
  if (mode === 'code' && next !== 'code' && codeStale && !(await reread())) return;
  teardown();
  teardown = () => {};
  mode = next;
  for (const b of modes.querySelectorAll('button')) b.classList.toggle('active', b.dataset.mode === mode);
  panel.dataset.mode = mode;
  paintType();
  ({view: showView, edit: showEdit, code: showCode, compare: showCompare, access: showAccess, explore: showExplore})[mode](opts);
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) node.setAttribute(k, v === true ? '' : v);
  }
  node.append(...children.filter(c => c != null));
  return node;
}

// --- view ------------------------------------------------------------------------

// The server draws view mode (dataset_view.html): the list and an inspector
// each. With an unsaved edit it draws it again for that mapping (POST …/view);
// the list's picking, search and filters are dataset-view.js's, kept across modes.
const initialView = panel.innerHTML;
const list = new ColumnList(panel, {
  onSelect: () => { if (mode === 'edit') paintForm(); },
  onEdit: () => setMode('edit'),
  kindWords: Object.fromEntries(Object.entries(data.columnKinds || {}).map(([, [k, w]]) => [k, w])),
  toUrl: key => (mode === 'edit' ? (ruleOf(key) || {}).name || '' : key),
});

async function showView() {
  // In edit mode an item is a rule's uid: back to its key.
  const picked = ruleOf(list.selected);
  if (picked) list.selected = picked.removed ? '' : picked.name;
  if (!dirty()) {
    panel.innerHTML = initialView;
  } else {
    const res = await fetch(`${base}/view`, {method: 'POST', body: new URLSearchParams({mapping: text, column: list.selected})});
    if (mode !== 'view') return;
    panel.innerHTML = res.ok ? await res.text() : initialView;
  }
  list.attach();
}

// Explore: the published columns' list (what the charts read — not an
// unsaved edit), and the thread in the inspector's place.
const exploreData = document.getElementById('dx-data');
const explore = exploreData && new Explore(panel, JSON.parse(exploreData.textContent));

function showExplore() {
  panel.innerHTML = initialView;
  list.attach();
  explore.show();
  teardown = () => explore.hide();
}

// A click on an example (a version built before profiles shows a column's
// first values) shows its whole value — the label may cut it short — in a
// small popover as plain text, to select. A click elsewhere or Esc closes it.
let valuePop = null;
panel.addEventListener('click', e => {
  const label = e.target.closest('.col-example');
  if (!label) return;
  closeValue();
  const rect = label.getBoundingClientRect();
  valuePop = el('div', {class: 'ds-value-pop', role: 'tooltip'},
    el('span', {class: 'ds-value-text'}, label.dataset.value ?? label.textContent));
  document.body.append(valuePop);
  valuePop.style.left = `${Math.min(rect.left + scrollX, scrollX + innerWidth - valuePop.offsetWidth - 12)}px`;
  valuePop.style.top = `${rect.bottom + scrollY + 6}px`;
  e.stopPropagation();
});
document.addEventListener('mousedown', e => {
  if (valuePop && !valuePop.contains(e.target) && !e.target.closest('.col-example')) closeValue();
});
document.addEventListener('keydown', e => { if (e.key === 'Escape' && valuePop) closeValue(); });
function closeValue() {
  if (valuePop) { valuePop.remove(); valuePop = null; }
}

// --- edit ------------------------------------------------------------------------

// The same list, drawn here from the rules being edited, beside a form for the
// one picked: its key, name, description, tags and formula. The dataset's
// own entry holds the settings: a dictionary's row limit, the uploads to keep,
// a query's SQL. An item is a rule's `uid`, which a rename doesn't change.
// Each rule remembers what it was (`was`): a changed, a new and a removed one
// are marked in the list; a removed one can come back until Save.
let nextUid = 0;
const withUid = (r, was = r) => ({tags: [], label: '', description: '', service: false, ...r,
  uid: 'r' + (nextUid++), was: was && {...was, tags: [...(was.tags || [])]}});
const errors = new Map();          // uid -> why its formula doesn't build
const previews = new Map();        // uid -> what its formula gives (POST …/column/check)
let sqlView = null;                // the settings' SQL editor, while it's shown

const ruleOf = uid => rules.find(r => r.uid === uid);
const shownName = r => r.label || r.name || 'New column';
const isChanged = r => r.was && ['name', 'formula', 'label', 'description', 'service']
  .some(k => (r[k] || '') !== (r.was[k] || '')) || (r.was && r.tags.join(' ') !== r.was.tags.join(' '));
const usedBy = r => (data.usedIn[(r.was || {}).name] || []);
const kindOf = r => {
  const p = previews.get(r.uid);
  if (p) return [p.kind, p.word];
  return (data.columnKinds || {})[r.name] || (data.columnKinds || {})[(r.was || {}).name] || ['other', 'other'];
};
const autoOf = r => [!r.description && 'nodesc', !usedBy(r).length && 'notused',
  data.empties.includes((r.was || {}).name) && 'empty'].filter(Boolean);

function showEdit() {
  // From view mode, an item is a key: to its rule's uid.
  const byKey = rules.find(r => r.name === list.selected && !r.removed);
  if (byKey) list.selected = byKey.uid;
  else if (!ruleOf(list.selected)) list.selected = '';
  const add = el('button', {type: 'button', class: 'ds-btn is-primary', title: 'Add a column', 'aria-label': 'Add a column',
    onclick: addColumn});
  add.innerHTML = svg('plus');
  const search = el('label', {class: 'ds-search'});
  search.innerHTML = svg('search', 14) + '<input id="ds-q" type="search" placeholder="Search" aria-label="Search columns"'
    + ' spellcheck="false" autocomplete="off"><kbd>/</kbd>';
  const filter = el('button', {type: 'button', class: 'ds-btn', id: 'ds-filter', title: 'Filter and sort',
    'aria-label': 'Filter and sort', 'aria-haspopup': 'menu', 'aria-expanded': 'false'});
  filter.innerHTML = svg('filter');
  const pane = el('aside', {class: 'ds-pane', 'aria-label': 'Columns'},
    el('div', {class: 'ds-pane-head'}, search, filter, add),
    el('div', {class: 'ds-chips', id: 'ds-chips', hidden: true}),
    el('ul', {class: 'ds-list', id: 'ds-list'}));
  panel.replaceChildren(el('div', {class: 'ds-split', id: 'ds-split'}, pane, el('div', {class: 'ds-insp', id: 'ds-insp'})));
  teardown = dropSqlView;
  paintList();
  paintForm();
}

// The list: the dataset's entry, then each rule — with what a dataset-view.js
// filter reads, and a mark for what changed.
function paintList() {
  const ul = panel.querySelector('#ds-list');
  if (!ul) return;
  const set = el('a', {class: 'ds-item ds-item-set', href: base, 'data-key': ''},
    el('span', {class: 'ds-tbox ds-tbox-set'}), el('span', {class: 'ds-item-text'},
      el('span', {class: 'ds-item-name'}, data.name), el('span', {class: 'ds-item-sub'}, 'Settings')));
  set.firstChild.innerHTML = isDict ? data.dictionaryIcon : svg('table');
  const items = rules.map((r, i) => {
    const [kind, word] = kindOf(r);
    const marks = el('span', {class: 'ds-flags'});
    const mark = (cls, title, name) => marks.insertAdjacentHTML('beforeend',
      `<span class="ds-flag ${cls}" title="${esc(title)}">${svg(name, 13)}</span>`);
    if (errors.has(r.uid)) mark('is-error', errors.get(r.uid), 'error');
    if (r.removed) {
      const back = el('button', {type: 'button', class: 'ds-btn', title: 'Keep the column', 'aria-label': `Keep ${shownName(r)}`,
        style: 'min-width:24px;height:24px;border:0', onclick: e => { e.stopPropagation(); r.removed = false; changed(); paintList(); paintForm(); }});
      back.innerHTML = svg('undo', 13);
      marks.append(back);
    } else if (!r.was) mark('is-new', 'New', 'plus');
    else if (isChanged(r)) mark('is-changed', 'Changed', 'changed');
    if (r.service) mark('', 'Hidden', 'hidden');
    if (!r.description && !r.removed) mark('', 'No description', 'nodesc');
    if (usedBy(r).length) marks.insertAdjacentHTML('beforeend',
      `<span class="ds-used" title="Read by ${usedBy(r).length} dashboard(s)">${svg('dashboards', 12)}${usedBy(r).length}</span>`);
    const sub = el('span', {class: 'ds-item-sub'});
    if (r.label && r.name) sub.append(el('span', {class: 'ds-key'}, r.name));
    for (const t of r.tags) sub.append(el('span', {class: 'ds-tag is-mini'}, t));
    const box = el('span', {class: 'ds-tbox', title: word});
    box.innerHTML = KIND_ICONS[kind] || KIND_ICONS.other || '';
    const item = el('a', {
      class: 'ds-item' + (r.removed ? ' is-removed' : ''), href: '#', 'data-key': r.uid, 'data-kind': kind, 'data-order': i,
      'data-tags': [...r.tags, r.service ? 'hidden' : ''].join(' ').trim(), 'data-auto': autoOf(r).join(' '),
      'data-name': shownName(r).toLowerCase(), 'data-search': `${r.name} ${r.label}`.toLowerCase(),
      ...(r.was ? {} : {'data-new': ''}),
    }, box, el('span', {class: 'ds-item-text'}, el('span', {class: 'ds-item-name'}, shownName(r)),
      sub.childNodes.length ? sub : null), marks);
    return el('li', {}, item);
  });
  ul.replaceChildren(el('li', {}, set), el('li', {class: 'ds-list-rule', role: 'separator'}), ...items);
  list.attach();
  dragging();
  paintErrors();
}

// Moving a column: only in the dataset's order with nothing filtered — in
// another order a place in the list says nothing of its place in the dataset.
function dragging() {
  const on = list.state.sort === 'order' && !list.filtered();
  for (const a of panel.querySelectorAll('#ds-list .ds-item[data-order]')) {
    a.draggable = on;
    if (on && !a.querySelector('.ds-drag')) a.insertAdjacentHTML('afterbegin', `<span class="ds-drag" title="Drag to move">${svg('drag', 14)}</span>`);
  }
}
let dragged = null;
panel.addEventListener('dragstart', e => {
  const a = e.target.closest('.ds-item[data-order]');
  if (!a || mode !== 'edit') return;
  dragged = a.dataset.key;
  a.classList.add('is-dragging');
  e.dataTransfer.effectAllowed = 'move';
  e.dataTransfer.setData('text/plain', dragged);
});
panel.addEventListener('dragover', e => {
  const a = e.target.closest('.ds-item[data-order]');
  if (!dragged || !a) return;
  e.preventDefault();
  const after = e.offsetY > a.offsetHeight / 2;
  for (const x of panel.querySelectorAll('.is-drop-before, .is-drop-after')) x.classList.remove('is-drop-before', 'is-drop-after');
  a.classList.add(after ? 'is-drop-after' : 'is-drop-before');
});
panel.addEventListener('drop', e => {
  const a = e.target.closest('.ds-item[data-order]');
  if (!dragged || !a) return;
  e.preventDefault();
  const moved = ruleOf(dragged);
  const target = ruleOf(a.dataset.key);
  if (moved && target && moved !== target) {
    rules.splice(rules.indexOf(moved), 1);
    rules.splice(rules.indexOf(target) + (a.classList.contains('is-drop-after') ? 1 : 0), 0, moved);
    changed();
  }
  dragged = null;
  paintList();
});
panel.addEventListener('dragend', () => { dragged = null; paintList(); });

function addColumn() {
  const r = withUid({name: '', formula: ''}, null);
  rules.push(r);
  changed();
  list.state.q = '';
  list.state.tags.clear();
  list.state.kinds.clear();
  paintList();
  list.select(r.uid);
  panel.querySelector('.ds-card [data-field="name"]')?.focus();
}

// The inspector: the picked rule's form, or the dataset's settings.
function paintForm() {
  const insp = panel.querySelector('#ds-insp');
  if (!insp) return;
  dropSqlView();
  const r = ruleOf(list.selected);
  insp.replaceChildren(r ? columnForm(r) : settingsForm());
  list.positions();
}

function field(label, input, {wide = false, after = null} = {}) {
  return el('label', {class: 'ds-field' + (wide ? ' is-wide' : '')}, label, input, after);
}

function columnForm(r) {
  const [kind, word] = kindOf(r);
  const head = el('header', {class: 'ds-card-head'});
  const box = el('span', {class: 'ds-tbox is-big', title: word});
  box.innerHTML = KIND_ICONS[kind] || '';
  const title = el('h2', {}, shownName(r));
  const autos = el('div', {class: 'ds-tags'});
  const paintAutos = () => {
    autos.innerHTML = autoOf(r).map(a => `<span class="ds-tag is-auto" title="${esc(AUTO[a][2])}">${svg(AUTO[a][0], 11)}${esc(AUTO[a][1])}</span>`).join('');
  };
  paintAutos();
  const nav = el('div', {class: 'ds-nav'}, el('span', {class: 'ds-pos'}));
  nav.insertAdjacentHTML('beforeend', `<button type="button" class="ds-btn ds-prev" title="The column before (⌥↑)" aria-label="The column before">${svg('prev')}</button>`
    + `<button type="button" class="ds-btn ds-next" title="The next column (⌥↓)" aria-label="The next column">${svg('next')}</button>`);
  head.append(box, el('div', {class: 'ds-card-title'}, title, autos), nav);
  const card = el('section', {class: 'ds-card', 'data-key': r.uid}, head);
  if (r.removed) {
    const back = el('button', {type: 'button', class: 'ds-btn', onclick: () => { r.removed = false; changed(); paintList(); paintForm(); }});
    back.innerHTML = svg('undo') + '<span>Keep the column</span>';
    card.append(el('p', {class: 'ds-lead'}, 'Removed: Save drops it.'), back);
    return card;
  }
  const relist = () => { title.textContent = shownName(r); paintAutos(); paintList(); };

  const key = el('input', {class: 'ds-input mono', value: r.name, 'data-field': 'name', spellcheck: 'false',
    autocomplete: 'off', 'aria-label': 'Key'});
  const keyNote = el('span', {class: 'ds-note', hidden: true});
  const paintKeyNote = () => {
    const was = (r.was || {}).name;
    const n = usedBy(r).length;
    keyNote.hidden = !was || was === r.name;
    keyNote.innerHTML = keyNote.hidden ? '' : `${svg('checks', 13)}Was <span class="ds-key">${esc(was)}</span>`
      + (n ? ` · ${n} dashboard${n > 1 ? 's' : ''} follow${n > 1 ? '' : 's'}` : '');
  };
  key.addEventListener('input', () => {
    const before = r.name;
    r.name = key.value.trim();
    if (before && r.name && before !== r.name) renamePart(before, r.name);
    label.placeholder = r.name;
    paintKeyNote();
    changed();
    relist();
    checkSoon(r);
  });
  paintKeyNote();
  const label = el('input', {class: 'ds-input', value: r.label, 'data-field': 'label', placeholder: r.name,
    maxlength: data.nameLimit, spellcheck: 'false', 'aria-label': 'Name',
    oninput: e => { r.label = e.target.value.trim(); changed(); relist(); }});
  const about = el('textarea', {class: 'ds-input', 'data-field': 'description', maxlength: data.descriptionLimit,
    rows: 2, placeholder: 'What the column holds', 'aria-label': 'Description'});
  about.value = r.description;
  const count = el('span', {class: 'ds-count'}, `${r.description.length} / ${data.descriptionLimit}`);
  about.addEventListener('input', () => {
    r.description = about.value.trim();
    count.textContent = `${about.value.length} / ${data.descriptionLimit}`;
    changed();
    relist();
  });
  const formula = formulaField(r);
  const foot = el('div', {class: 'ds-form-foot'});
  const n = usedBy(r).length;
  const remove = el('button', {type: 'button', class: 'ds-btn is-danger ds-badge-wrap',
    title: n ? `Remove the column: ${n} dashboard(s) read it` : 'Remove the column', 'aria-label': 'Remove the column',
    onclick: () => { r.removed = true; changed(); paintList(); paintForm(); }});
  remove.innerHTML = svg('trash') + (n ? `<span class="ds-badge">${n}</span>` : '');
  foot.append(remove);
  foot.insertAdjacentHTML('beforeend', '<span class="ds-keys"><span><kbd>⌥</kbd><kbd>↓</kbd>next, the cursor stays in its field</span></span>');
  card.append(el('div', {class: 'ds-form'},
    field('Key', key, {after: keyNote}),
    field('Name', label),
    field('Description', about, {wide: true, after: count}),
    field('Tags', tagField(r, relist), {wide: true}),
    formula), foot);
  if (r.was && !errors.has(r.uid) && previews.has(r.uid)) paintCheck(r, card);
  return card;
}

// --- the formula: Read as, and what it gives --------------------------------------

// The functions that read text as a type, by type: Read as wraps the column the
// formula reads in one (the type isn't chosen — the formula gives it).
const READ_AS = [
  ['text', 'text', c => c],
  ['number', 'number', c => `to_number(${c})`],
  ['date', 'date / time', c => `str2dt(${c}, YYYY-MM-DD)`],
  ['boolean', 'yes / no', c => `to_bool(${c})`],
  ['list', 'list', c => `to_list(${c}, ;)`],
];
const WRAPPED = /^\s*(?:to_number|to_bool|str2dt|to_list)\(\s*([\p{L}_][\p{L}\p{N}_]*)\s*[,)]/u;
const BARE = /^\s*([\p{L}_][\p{L}\p{N}_]*)\s*$/u;

function formulaField(r) {
  const input = el('input', {value: r.formula, 'data-field': 'formula', spellcheck: 'false', autocomplete: 'off',
    'aria-label': 'Formula', placeholder: r.name || 'e.g. to_number(qty)'});
  const wrap = el('div', {class: 'ds-input ds-formula-box' + (errors.has(r.uid) ? ' is-error' : '')}, input);
  const column = () => (WRAPPED.exec(r.formula || '') || BARE.exec(r.formula || r.name || '') || [])[1];
  {
    const read = el('button', {type: 'button', class: 'ds-btn ds-read-as', title: 'Read as: writes the formula',
      'aria-label': 'Read as', hidden: column() === undefined});
    read.innerHTML = (KIND_ICONS[kindOf(r)[0]] || '') + svg('chev', 11);
    read.addEventListener('click', () => {
      if (wrap.querySelector('.ds-menu')) { wrap.querySelector('.ds-menu').remove(); return; }
      const menu = el('div', {class: 'ds-menu', role: 'menu'});
      for (const [kind, word, make] of READ_AS) {
        const b = el('button', {type: 'button', class: 'ds-mi', onclick: () => {
          const c = column() || r.name;
          r.formula = input.value = make(c);
          menu.remove();
          changed();
          checkSoon(r, 0);
        }});
        b.innerHTML = `<span class="ds-kind">${KIND_ICONS[kind] || ''}</span><span>${esc(word)}</span>`;
        menu.append(b);
      }
      wrap.append(menu);
    });
    wrap.append(read);
  }
  wrap.style.position = 'relative';
  input.addEventListener('input', () => {
    r.formula = input.value.trim();
    wrap.querySelector('.ds-read-as').hidden = column() === undefined;
    changed();
    checkSoon(r);
  });
  const note = el('span', {class: 'ds-note ds-check-note'});
  if (errors.has(r.uid)) { note.classList.add('is-error'); note.innerHTML = svg('error', 13) + esc(errors.get(r.uid)); }
  return field('Formula', wrap, {wide: true, after: note});
}

// What the formula gives, asked a moment after the last key — over the
// upload's first rows (POST …/column/check): its type and a few values, or why
// it doesn't build. The error stays with its column until fixed.
let checkTimer = 0;
function checkSoon(r, wait = 450) {
  clearTimeout(checkTimer);
  checkTimer = setTimeout(() => check(r), wait);
}

async function check(r) {
  if (!r.name) return;
  const asked = text;
  const res = await fetch(`${base}/column/check`, {method: 'POST', body: new URLSearchParams({mapping: text, column: r.name})});
  const body = await res.json().catch(() => ({}));
  if (asked !== text) return;                    // edited again meanwhile
  if (res.ok) {
    errors.delete(r.uid);
    previews.set(r.uid, body);
  } else {
    const named = rules.find(x => x.name === body.column && !x.removed) || r;
    if (named !== r) errors.delete(r.uid);
    errors.set(named.uid, body.error || 'This formula does not build');
    previews.delete(named.uid);
  }
  paintList();
  const card = panel.querySelector(`.ds-card[data-key="${r.uid}"]`);
  if (card) paintCheck(r, card);
}

function paintCheck(r, card) {
  const note = card.querySelector('.ds-check-note');
  const box = card.querySelector('.ds-formula-box');
  if (!note) return;
  box?.classList.toggle('is-error', errors.has(r.uid));
  note.classList.toggle('is-error', errors.has(r.uid));
  note.classList.toggle('is-ok', !errors.has(r.uid));
  if (errors.has(r.uid)) { note.innerHTML = svg('error', 13) + esc(errors.get(r.uid)); return; }
  const p = previews.get(r.uid);
  if (!p) { note.innerHTML = ''; return; }
  const parts = [p.word, `${p.distinct.toLocaleString('en-US')} values`];
  if (p.empty) parts.push(`${p.empty.toLocaleString('en-US')} empty`);
  if (p.min != null) parts.push(`${p.min} to ${p.max}`);
  else if (p.top && p.top.length) parts.push(p.top.map(([v]) => v).join(', '));
  note.innerHTML = svg('check', 13) + esc(parts.join(' · '));
  const big = card.querySelector('.ds-tbox.is-big');
  if (big) big.innerHTML = KIND_ICONS[p.kind] || '';
  const read = card.querySelector('.ds-read-as');
  if (read) read.innerHTML = (KIND_ICONS[p.kind] || '') + svg('chev', 11);
}

// The count of the columns with an error, beside Save: a click picks the first.
const errorsBtn = document.getElementById('ds-errors');
function paintErrors() {
  if (!errorsBtn) return;
  const live = [...errors.keys()].filter(uid => ruleOf(uid) && !ruleOf(uid).removed);
  errorsBtn.hidden = !live.length;
  errorsBtn.innerHTML = svg('error', 14) + live.length;
  errorsBtn.title = `${live.length} column${live.length > 1 ? 's have' : ' has'} an error: click to see`;
}
errorsBtn?.addEventListener('click', () => {
  const first = [...errors.keys()].find(uid => ruleOf(uid) && !ruleOf(uid).removed);
  if (!first) return;
  if (mode !== 'edit') setMode('edit');
  list.select(first, {keepUrl: true});
});

// --- tags -------------------------------------------------------------------------

// A column's tags: its own labels, and `hidden` (a service column — built and
// kept, never read by a chart). The field offers `hidden` first, then the
// group's tags; Enter or a comma makes a new one.
const TAG = /^[a-z0-9][a-z0-9-]*$/;
function tagField(r, relist) {
  const box = el('div', {class: 'ds-input ds-tag-box'});
  const input = el('input', {'data-field': 'tags', spellcheck: 'false', autocomplete: 'off', 'aria-label': 'Add a tag',
    placeholder: 'Add a tag'});
  let menu = null;
  const paint = () => {
    for (const c of box.querySelectorAll('.ds-tag')) c.remove();
    const chips = [...(r.service ? ['hidden'] : []), ...r.tags].map(t => {
      const chip = el('span', {class: 'ds-tag', title: t === 'hidden' ? 'Hidden: built and kept, but no chart reads it' : ''});
      chip.innerHTML = (t === 'hidden' ? svg('hidden', 11) : '') + esc(t);
      const x = el('button', {type: 'button', class: 'ds-x', 'aria-label': `Remove the tag ${t}`, onclick: () => drop(t)});
      x.innerHTML = svg('x', 10);
      chip.append(x);
      return chip;
    });
    box.prepend(...chips);
  };
  const add = t => {
    t = t.trim().toLowerCase();
    if (!t) return;
    if (t === 'hidden' && isDict) { toast('A dictionary has no hidden columns'); return; }
    if (t === 'hidden') r.service = true;
    else if (!TAG.test(t) || t.length > data.tagLimit) { toast(`A tag is lower-case letters, digits and -, at most ${data.tagLimit} characters`); return; }
    else if (!r.tags.includes(t)) r.tags.push(t);
    input.value = '';
    changed();
    paint();
    relist();
    offer();
  };
  const drop = t => {
    if (t === 'hidden') r.service = false; else r.tags = r.tags.filter(x => x !== t);
    changed();
    paint();
    relist();
  };
  const close = () => { menu?.remove(); menu = null; };
  const offer = () => {
    close();
    const q = input.value.trim().toLowerCase();
    const known = {...data.tags};
    for (const x of rules) for (const t of x.tags) known[t] = known[t] || 1;
    const have = new Set([...(r.service ? ['hidden'] : []), ...r.tags]);
    // A dictionary has no service columns: no `hidden` there.
    const offers = [...(isDict ? [] : [['hidden', 'built, no chart reads it']]), ...Object.keys(known).sort().map(t => [t, String(known[t])])]
      .filter(([t]) => !have.has(t) && t.startsWith(q));
    menu = el('div', {class: 'ds-menu', role: 'listbox'});
    for (const [t, sub] of offers.slice(0, 12)) {
      const b = el('button', {type: 'button', class: 'ds-mi', onmousedown: e => { e.preventDefault(); add(t); }});
      b.innerHTML = `<span class="ds-tag">${t === 'hidden' ? svg('hidden', 11) : ''}${esc(t)}</span><span class="ds-n">${esc(sub)}</span>`;
      menu.append(b);
    }
    if (q && !offers.some(([t]) => t === q)) {
      menu.insertAdjacentHTML('beforeend', `<div class="ds-mi" style="cursor:default;color:var(--muted)">Enter: make the tag <span class="ds-tag">${esc(q)}</span></div>`);
    }
    if (menu.childNodes.length) box.append(menu); else menu = null;
  };
  input.addEventListener('focus', offer);
  input.addEventListener('input', offer);
  input.addEventListener('blur', () => setTimeout(close, 100));
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add(input.value); }
    else if (e.key === 'Backspace' && !input.value) {
      const last = r.tags.length ? r.tags[r.tags.length - 1] : (r.service ? 'hidden' : null);
      if (last) drop(last);
    } else if (e.key === 'Escape' && menu) { e.stopPropagation(); close(); }
  });
  box.append(input);
  paint();
  return box;
}

// ⌥↓ / ⌥↑: the next / previous column, the cursor in the same field — to
// write the descriptions of a filtered list one after another.
document.addEventListener('keydown', e => {
  if (mode !== 'edit' || !e.altKey || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp')) return;
  e.preventDefault();
  const fieldName = document.activeElement?.dataset?.field;
  list.step(e.key === 'ArrowDown' ? 1 : -1);
  if (fieldName) panel.querySelector(`.ds-card [data-field="${fieldName}"]`)?.focus();
});

// --- the dataset's settings ---------------------------------------------------------

function settingsForm() {
  const head = el('header', {class: 'ds-card-head'});
  const box = el('span', {class: 'ds-tbox is-big ds-tbox-set'});
  box.innerHTML = isDict ? data.dictionaryIcon : svg('table');
  head.append(box, el('div', {class: 'ds-card-title'}, el('h2', {}, data.name)));
  const settings = el('div', {class: 'ds-settings'},
    isDict ? rowLimitField() : null,
    keepField(),
    source ? sqlEditor() : null);
  return el('section', {class: 'ds-card', 'data-key': ''}, head, settings);
}

// A period names two columns of the mapping, its parts: `to_period(check_in,
// check_out)`. A part renamed is renamed in the period too.
const PERIOD = /^\s*to_period\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)\s*$/;
function renamePart(old, now) {
  for (const r of rules) {
    const m = PERIOD.exec(r.formula || '');
    if (!m || (m[1] !== old && m[2] !== old)) continue;
    const [start, end] = [m[1], m[2]].map(p => p === old ? now : p);
    r.formula = `to_period(${start}, ${end})`;
  }
}

// The mapping's `type:` — a regular dataset or a dictionary (an `id`, a `name`
// and its levels, all text) — is the icon before the name: it shows the type
// being edited, and in edit mode a click switches it. A dictionary's
// `row_limit:` is a field over the columns. Save checks the columns; a
// dictionary that a dataset uses stays one.
const typeMark = document.getElementById('ds-type-mark');

function paintType() {
  if (!typeMark) return;
  const editing = mode === 'edit';
  const title = isDict
    ? 'Dictionary' + (editing ? ' — click to make it a regular dataset' : '')
    : 'Regular dataset' + (editing ? ' — click to make it a dictionary (an id and a name column, all text)' : '');
  typeMark.innerHTML = isDict ? data.dictionaryIcon : data.regularIcon;
  typeMark.classList.toggle('ds-dictionary', isDict);
  typeMark.disabled = !editing;
  typeMark.title = title;
  typeMark.setAttribute('aria-label', title);
}

typeMark?.addEventListener('click', () => {
  if (mode !== 'edit') return;
  isDict = !isDict;
  changed();
  paintType();
  showEdit();
});

// A whole number, 1 or more; empty is the default. Typing writes the YAML at
// once, as the column fields do; a value that isn't one is marked and not kept.
// The arrows (buttons and ↑ ↓ keys) go by tens: ×10 up, ÷10 down — a limit is
// an order of size, not an exact count.
function rowLimitField() {
  const title = 'Row limit — the most rows the dictionary may have';
  const field = el('input', {
    type: 'number', min: '1', step: '1', class: 'ds-row-limit', value: String(rowLimit),
    placeholder: String(data.defaultRowLimit), title, 'aria-label': title,
    oninput: () => take(field.value),
    onkeydown: e => {
      if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); scale(e.key === 'ArrowUp'); }
    },
  });
  function take(text) {
    const raw = text.trim();
    const n = raw === '' ? data.defaultRowLimit : Number(raw);
    const ok = Number.isInteger(n) && n >= 1;
    field.classList.toggle('is-invalid', !ok);
    if (ok && n !== rowLimit) { rowLimit = n; changed(); }
  }
  function scale(up) {
    const n = up ? rowLimit * 10 : Math.max(1, Math.round(rowLimit / 10));
    field.value = String(n);
    take(field.value);
  }
  const step = (up, label) => el('button', {
    type: 'button', tabindex: '-1', title: label, 'aria-label': label,
    onclick: () => { scale(up); field.focus(); },
  }, up ? '▴' : '▾');
  const arrows = el('span', {class: 'ds-row-limit-steps'}, step(true, '×10'), step(false, '÷10'));
  return el('label', {class: 'ds-field', title}, 'Row limit',
    el('span', {class: 'ds-row-limit-wrap'}, el('span', {class: 'ds-row-limit-box'}, field, arrows)));
}

// The mapping's `history:` — how many uploads before the one in use to keep
// (0: only that one).
function keepField() {
  const input = el('input', {type: 'number', min: '0', step: '1', value: String(keep), class: 'ds-input ds-num',
    'data-field': 'keep', 'aria-label': 'Uploads to keep before the one in use'});
  input.addEventListener('change', () => {
    const n = Number(input.value);
    if (Number.isInteger(n) && n >= 0 && n !== keep) { keep = n; changed(); }
    else input.value = String(keep);
  });
  return el('label', {class: 'ds-field'}, 'Uploads to keep before the one in use', input);
}

// A query dataset's source: the connection and the SQL. A changed query runs
// on Save — the database checks it — and is the next major.
function sqlEditor() {
  const may = Array.isArray(data.connections);
  const names = may ? data.connections : [source.connection];
  const pick = el('select', {
    'aria-label': 'Connection', title: 'Connection', disabled: !may,
    onchange: e => { source.connection = e.target.value; changed(); },
  }, ...(names.includes(source.connection) ? names : [source.connection, ...names])
    .map(n => el('option', {value: n, selected: n === source.connection}, n)));
  const db = el('span', {class: 'ds-sql-icon', title: 'From a database query'});
  db.innerHTML = data.databaseIcon;
  const sql = el('div', {class: 'ff-sql', 'aria-label': 'Query'});
  sqlView = sqlCodeEditor({
    parent: sql, doc: source.query, readOnly: !may, onSave: save,
    onChange: query => { source.query = query; changed(); },
  });
  return el('div', {class: 'ds-box ds-sql'}, el('div', {class: 'ds-sql-head'}, db, pick), sql);
}

function dropSqlView() {
  sqlView?.destroy();
  sqlView = null;
}

function changed() {
  text = dump(rules);
  updateSave();
}

// The YAML the server writes (column_map.dump): a dictionary's `type:` and
// `row_limit:` first; each column's formula on a line of its own, then its
// name, description and tags. A column still without a key is left out until
// it has one; a removed one is left out.
function dump(found) {
  const lines = found.filter(r => r.name && !r.removed)
    .map(r => `  ${scalar(r.name)}:\n    formula: ${scalar(r.formula || r.name)}`
      + (r.label ? `\n    name: ${scalar(r.label)}` : '')
      + (r.description ? '\n' + textLines('description', r.description) : '')
      + (r.tags.length ? `\n    tags: [${r.tags.map(scalar).join(', ')}]` : '')
      + (r.service ? '\n    service: true' : ''));
  return typeBlock() + sourceBlock() + (keep ? `history: ${keep}\n` : '')
    + 'columns:\n' + lines.join('\n') + '\n' + topBlock(text, 'permissions');
}

function typeBlock() {
  if (!isDict) return '';
  return 'type: dictionary\n' + (rowLimit !== data.defaultRowLimit ? `row_limit: ${rowLimit}\n` : '');
}

// `source:` as the server writes it (column_map.dump): the query as a block.
function sourceBlock() {
  if (!source) return '';
  const query = source.query.replace(/^\n+|\n+$/g, '').split('\n').map(l => ('    ' + l).trimEnd());
  return ['source:', `  connection: ${scalar(source.connection)}`, '  query: |-', ...query].join('\n') + '\n';
}

// A top-level block of the mapping as written — `permissions:`. The form above
// edits only the columns, so a column edit keeps it as it is.
function topBlock(yaml, key) {
  const lines = yaml.split('\n');
  const start = lines.findIndex(l => l.startsWith(key + ':'));
  if (start < 0) return '';
  let end = start + 1;
  while (end < lines.length && (lines[end] === '' || /^[\s#]/.test(lines[end]))) end++;
  return lines.slice(start, end).join('\n').replace(/\n*$/, '\n');
}

// `key: text` at a column's depth — a block (`|-`) for text of more than one
// line, as the server writes it.
function textLines(key, text) {
  if (!text.includes('\n')) return `    ${key}: ${scalar(text)}`;
  return [`    ${key}: |-`, ...text.split('\n').map(l => ('      ' + l).trimEnd())].join('\n');
}

function scalar(s) {
  // Letters of any script stay as they are — `Підрозділ` needs no quotes.
  const plain = /^[\p{L}_][\p{L}\p{N}_ .\/()*+-]*$/u.test(s) && !/\s$/.test(s)
    && !/^(true|false|yes|no|null|on|off|y|n)$/i.test(s);
  return plain ? s : JSON.stringify(s);   // a JSON string is a YAML string
}

// --- code ------------------------------------------------------------------------

function showCode() {
  const host = el('div', {class: 'ds-code'});
  panel.replaceChildren(host);
  const view = new EditorView({
    parent: host,
    state: EditorState.create({doc: text, extensions: [
      lineNumbers(), highlightActiveLineGutter(), highlightActiveLine(), history(), drawSelection(),
      bracketMatching(), indentUnit.of('  '), EditorState.tabSize.of(2), ...look,
      keymap.of([{key: 'Mod-s', run: () => { save(); return true; }},
        ...defaultKeymap, ...historyKeymap, indentWithTab]),
      EditorView.updateListener.of(u => {
        if (!u.docChanged) return;
        text = u.state.doc.toString();
        codeStale = true;
        updateSave();
      }),
    ]}),
  });
  view.focus();
  teardown = () => view.destroy();
}

// The server reads the YAML back into rules — the form shows what it says.
async function reread() {
  const res = await post('/mapping/check', text);
  if (!res.ok) { toast(res.error); return false; }
  rules = res.rules.map(r => withUid(r, data.rules.find(o => o.name === r.name) || null));
  errors.clear();
  previews.clear();
  source = res.source;
  keep = res.history || 0;
  isDict = res.dictionary != null;
  rowLimit = res.dictionary ?? data.defaultRowLimit;
  paintType();
  codeStale = false;
  return true;
}

// --- compare ---------------------------------------------------------------------

const texts = new Map();

// The mapping's revisions — one per minor (an upload that kept the mapping is
// the same revision) — newest first, each standing for its newest version.
function revisions() {
  const seen = new Set();
  return data.versions.filter(v => !seen.has(minorOf(v.version)) && seen.add(minorOf(v.version)));
}
const minorOf = label => String(label).split('.')[1];
// Any version -> the version standing for its revision in the pickers.
const revisionOf = label => (revisions().find(v => minorOf(v.version) === minorOf(label)) || {}).version;

function showCompare({left} = {}) {
  const options = revisions().map(v => ({value: v.version, label: describe(v)}));
  if (dirty()) options.unshift({value: 'now', label: 'Now · unsaved'});
  const pickA = el('select', {class: 'ff-diff-pick', 'aria-label': 'Left side'});
  const pickB = el('select', {class: 'ff-diff-pick', 'aria-label': 'Right side'});
  for (const pick of [pickA, pickB]) pick.append(...options.map(o => el('option', {value: o.value}, o.label)));
  const stats = el('span', {class: 'ff-diff-stats'});
  const swap = el('button', {type: 'button', class: 'ff-diff-icon', title: 'Swap sides', 'aria-label': 'Swap sides',
    onclick: () => { [pickA.value, pickB.value] = [pickB.value, pickA.value]; render(); }}, '⇄');
  const restore = el('button', {type: 'button', class: 'ff-diff-restore', hidden: true,
    onclick: () => restoreVersion(pickA.value)});
  // Step both sides through the revisions: one older, one newer. Oldest first,
  // "now" last — the order the steps walk.
  const chronology = () => [...pickA.options].map(o => o.value).reverse();
  const stepper = (delta, title, path) => {
    const b = el('button', {type: 'button', class: 'ff-diff-icon', title, 'aria-label': title, hidden: true,
      onclick: () => {
        const pair = stepPair(chronology(), pickA.value, pickB.value, delta);
        if (pair) { [pickA.value, pickB.value] = pair; render(); }
      }});
    b.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
    return b;
  };
  const older = stepper(-1, 'One revision older (both sides)', 'M6 9l6 6 6-6');
  const newer = stepper(+1, 'One revision newer (both sides)', 'M6 15l6-6 6 6');
  const body = el('div', {class: 'ff-diff-body'});
  panel.replaceChildren(el('div', {class: 'ff-diff-bar'}, pickA, swap, pickB, older, newer, stats, restore), body);

  // Yours against what's in use; or, nothing unsaved, the last change made.
  const current = revisionOf(data.version || (data.versions[0] || {}).version);
  const before = revisions().find(v => v.version !== current && v.status === 'ready');
  const right = dirty() ? 'now' : current;
  left = left && revisionOf(left);
  pickA.value = left || (dirty() ? current : (before || {}).version || current);
  pickB.value = left && left === right ? (before || {}).version || right : right;
  pickA.onchange = pickB.onchange = render;

  let merge = null;
  async function render() {
    const [a, b] = await Promise.all([textOf(pickA.value), textOf(pickB.value)]);
    if (merge) merge.destroy();
    const side = doc => ({doc, extensions: [lineNumbers(), ...look, EditorState.readOnly.of(true), EditorView.editable.of(false)]});
    merge = new MergeView({a: side(a), b: side(b), parent: body, gutter: true, highlightChanges: true});
    let added = 0, removed = 0;
    const lines = (doc, from, to) => (to > from ? doc.lineAt(Math.max(from, to - 1)).number - doc.lineAt(from).number + 1 : 0);
    for (const c of merge.chunks) {
      removed += lines(merge.a.state.doc, c.fromA, c.toA);
      added += lines(merge.b.state.doc, c.fromB, c.toB);
    }
    stats.textContent = added || removed ? `+${added} −${removed}` : 'No differences';
    stats.classList.toggle('is-same', !added && !removed);
    older.hidden = !stepPair(chronology(), pickA.value, pickB.value, -1);
    newer.hidden = !stepPair(chronology(), pickA.value, pickB.value, +1);
    // An older version can be brought back — never "now", nor what you have.
    const back = pickA.value !== 'now' ? await restoredOf(pickA.value) : null;
    restore.hidden = back === null || back === text;
    restore.replaceChildren(el('span', {class: 'ff-diff-restore-icon'}), `#${minorOf(pickA.value)}`);
    restore.title = `Restore #${minorOf(pickA.value)} — unsaved until you save, which builds it as the next version`;
    restore.setAttribute('aria-label', `Restore #${minorOf(pickA.value)}`);
  }
  render();
  teardown = () => { if (merge) merge.destroy(); };
}

// A version's mapping fitted to the latest upload — what restoring it loads.
const fitted = new Map();
async function restoredOf(label) {
  if (!fitted.has(label)) {
    const res = await fetch(`${base}/versions/${encodeURIComponent(label)}/restore`);
    fitted.set(label, res.ok ? (await res.json()).mapping : null);
  }
  return fitted.get(label);
}

// Load it as an unsaved edit, then show what saving it would change.
async function restoreVersion(label) {
  const mapping = await restoredOf(label);
  if (mapping === null) return;
  text = mapping;
  if (!(await reread())) return;
  updateSave();
  toast(`#${minorOf(label)} restored · unsaved`);
  setMode('compare');
}

async function textOf(value) {
  if (value === 'now') return text;
  if (!texts.has(value)) {
    const res = await fetch(`${base}/versions/${encodeURIComponent(value)}`);
    texts.set(value, res.ok ? (await res.json()).mapping : '');
  }
  return texts.get(value);
}

// `v3.4 · 2026-10-16 14:05:31 · dana` — local time; no author in local mode.
// `#3 · 2026-10-16 14:05:31 · dana · in use` — a mapping revision (the minor),
// local time; no author in local mode.
function describe(v) {
  const inUse = minorOf(v.version) === minorOf(data.version);
  return [`#${minorOf(v.version)}`, stamp(v.created_at * 1000), v.author, inUse ? 'in use' : '']
    .filter(Boolean).join(' · ');
}

function stamp(when) {
  const d = new Date(when);
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    + ` ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

// The history menu: a version opens the comparison with the one in use.
document.getElementById('ds-history').addEventListener('click', e => {
  const b = e.target.closest('.ds-ver');
  if (!b) return;
  e.currentTarget.open = false;
  setMode('compare', {left: b.dataset.version});
});

// --- permissions -----------------------------------------------------------------
// They're part of the mapping (`permissions:`), so versioned with it: the form
// is built by the server from the YAML being edited, and each change is written
// back into that YAML (POST …/access/yaml) — Save, Discard, compare and code
// mode all see it as one more edit of the mapping. The form is kept across
// modes and rebuilt only when the YAML changed elsewhere.

let accessForm = null;
let accessFor = null;          // the YAML the form was built from, or last wrote

// The form's roles and filters — not the draft rows, which hold a filter still
// being built.
function accessData() {
  const fd = new FormData();
  for (const el of accessForm.elements) {
    if (!el.name || el.closest('.ds-draft, template')) continue;
    if ((el.type === 'checkbox' || el.type === 'radio') && !el.checked) continue;
    fd.append(el.name, el.value);
  }
  return fd;
}

async function showAccess() {
  if (!accessForm || accessFor !== text) {
    const res = await fetch(`${base}/access/form`, {method: 'POST', body: new URLSearchParams({mapping: text})});
    const box = document.createElement('div');
    box.innerHTML = await res.text();
    if (mode !== 'access') return;           // switched away while it loaded
    const form = box.querySelector('form');
    if (!form) { accessForm = null; panel.replaceChildren(...box.childNodes); return; }  // no roles, or bad YAML
    accessForm = form;
    accessFor = text;
    wireAccess(form);
  }
  panel.replaceChildren(accessForm);
  if (window.htmx) window.htmx.process(accessForm);
}

// The form, into the YAML's `permissions:`. Ordered: each waits for the last,
// so the YAML never goes back to an older state.
let accessWrite = Promise.resolve();
function syncAccess() {
  accessWrite = accessWrite.then(async () => {
    const fd = accessData();
    fd.append('mapping', text);
    const res = await fetch(`${base}/access/yaml`, {method: 'POST', body: fd});
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      // Refused (a user would hold two roles here, say): back to the YAML's.
      toast(body.error || 'Could not apply');
      accessForm = null;
      if (mode === 'access') await showAccess();
      return;
    }
    text = accessFor = body.mapping;
    updateSave();
  });
}

// The filter rows are the chart builder's (`FilterListParam`), run by the same
// script, filter-builder.js: here it only needs telling that a row's data is
// this dataset's, with no dashboard behind it.
if (window.ffFilterBuilder) {
  window.ffFilterBuilder.context = () => ({yaml_text: '', filter_dataset: data.ref});
}

function wireAccess(form) {
  const roleTpl = form.querySelector('template.ds-access-row-tpl');
  const draftTpl = form.querySelector('template.ds-draft-tpl');
  const fullTpl = form.querySelector('template.ds-full-tpl');
  const menu = form.querySelector('.ds-access-add');
  const tbody = form.querySelector('.ds-access-table > tbody');

  // Full — all rows, no filter — is the draft's column picker's first entry: a
  // level, not a column, so it's added here, drawn apart from the columns.
  // Watched, since filter-builder.js re-renders the fields on its own.
  const addFull = scope => {
    for (const list of scope.querySelectorAll('.ds-draft .ff-colpick-list')) {
      if (!list.querySelector('.ds-full')) list.prepend(fullTpl.content.cloneNode(true));
    }
  };
  new MutationObserver(() => addFull(form)).observe(form, {childList: true, subtree: true});

  // A role with no filters is full: it shows Full where its filters would be.
  function paint(role) {
    const full = !role.querySelector('tr.ds-filter');
    role.classList.toggle('is-full', full);
    role.classList.toggle('is-filter', !full);
    recount(role);
  }
  // The Rows column: what the role's filters let through, counted again
  // whenever they change (only if they did — paint runs often).
  async function recount(role) {
    const fd = new FormData();
    for (const el of role.querySelectorAll('.ds-filter-table input[name]')) fd.append(el.name, el.value);
    const key = new URLSearchParams(fd).toString();
    const cell = role.querySelector('.ds-access-rows');
    if (cell.dataset.key === key) return;
    cell.dataset.key = key;
    const res = await fetch(`${base}/access/rows`, {method: 'POST', body: fd});
    const body = await res.json().catch(() => ({}));
    if (cell.dataset.key !== key) return;      // changed again meanwhile
    cell.textContent = body.rows == null ? '—' : body.rows.toLocaleString('en-US');
  }
  // The draft row, blank, open (the role's +) or closed.
  function resetDraft(role, open = false) {
    const editing = role.querySelector('tr.ds-filter.is-editing');
    if (editing) editing.classList.remove('is-editing');
    const draft = role.querySelector('.ds-draft');
    draft.replaceChildren(draftTpl.content.cloneNode(true));
    draft.classList.toggle('is-open', open);
    addFull(role);
    paint(role);
  }

  // ✓: the draft, read by the server into a filter, as a compact row — in
  // place of the one being edited, or added after the others.
  async function addFilter(role) {
    const draft = role.querySelector('.ds-draft');
    const fd = new FormData();
    for (const el of draft.querySelectorAll('[name]')) {
      if (el.type === 'checkbox' && !el.checked) continue;
      fd.append(el.name, el.value);
    }
    const res = await fetch(`${base}/access/filter`, {method: 'POST', body: fd});
    const html = await res.text();
    if (!res.ok) {
      const box = document.createElement('div');
      box.innerHTML = html;
      toast(box.textContent.trim() || 'Not a filter yet');
      return;
    }
    const holder = document.createElement('tbody');
    holder.innerHTML = html;
    const row = holder.firstElementChild;
    const editing = role.querySelector('tr.ds-filter.is-editing');
    if (editing) editing.replaceWith(row);
    else role.querySelector('.ds-filter-table tbody').appendChild(row);
    resetDraft(role);                          // closed again
    syncAccess();
  }

  // ✎: the filter back in the draft's fields, to change; ✓ puts it back.
  async function editFilter(role, row) {
    resetDraft(role, true);
    row.classList.add('is-editing');
    const fd = new FormData();
    fd.append('yaml_text', '');
    fd.append('filter_dataset', data.ref);
    for (const el of row.querySelectorAll('input[name]')) fd.append(el.name, el.value);
    const res = await fetch('/filter/fields', {method: 'POST', body: fd});
    if (!res.ok) return;
    role.querySelector('.ds-draft .ff-filter-fields').outerHTML = await res.text();
    if (window.htmx) window.htmx.process(role);
  }

  // Only roles with access are listed: the + menu offers the others.
  const syncMenu = () => {
    const listed = new Set([...tbody.querySelectorAll('tr[data-role]')].map(r => r.dataset.role));
    const offers = [...menu.querySelectorAll('button[data-role]')];
    for (const b of offers) b.hidden = listed.has(b.dataset.role);
  };
  // A new role, made here: created on the Access list's route, then given
  // access to this dataset like any other offered role.
  const newRole = menu.querySelector('.ds-access-new input');
  newRole.addEventListener('keydown', async e => {
    if (e.key === 'Escape') { newRole.value = ''; menu.open = false; return; }
    if (e.key !== 'Enter') return;
    e.preventDefault();
    const name = newRole.value.trim();
    if (!name) return;
    const res = await fetch('/access/new', {method: 'POST', body: new URLSearchParams({name})});
    if (!res.ok) {
      const box = document.createElement('div');
      box.innerHTML = await res.text();
      toast(box.textContent.trim() || 'Could not create the role');
      return;
    }
    const offer = document.createElement('button');
    offer.type = 'button';
    offer.dataset.role = name;
    offer.textContent = name;
    menu.querySelector('.ff-pathdd-menu').insertBefore(offer, newRole.closest('label'));
    newRole.value = '';
    giveAccess(offer);
    syncAccess();
  });
  function giveAccess(b) {
    const role = roleTpl.content.firstElementChild.cloneNode(true);
    role.dataset.role = b.dataset.role;
    role.querySelector('input[name=role]').value = b.dataset.role;
    role.querySelector('.name').textContent = b.dataset.role;
    tbody.appendChild(role);
    resetDraft(role);
    if (window.htmx) window.htmx.process(role);
    menu.open = false;
    syncMenu();
  }

  // Runs before filter-builder.js (this form, then the document), which does
  // the draft's fields; this does the rest.
  form.addEventListener('click', e => {
    const role = e.target.closest('.ds-access-row');
    const full = e.target.closest('.ds-full');
    if (full) {                                // all of it: drop every filter
      full.closest('.ff-colpick').open = false;
      for (const row of role.querySelectorAll('tr.ds-filter')) row.remove();
      resetDraft(role);
    }
    if (e.target.closest('.ds-tool-add, .ds-full-chip')) {
      resetDraft(role, true);
      // Straight to the columns — once this click is done, or the builder's
      // close-on-click-elsewhere would shut the list again at once.
      const pick = role.querySelector('.ds-draft .ff-colpick');
      setTimeout(() => { pick.open = true; });
    }
    if (e.target.closest('.ds-filter-ok')) addFilter(role);
    if (e.target.closest('.ds-filter-cancel')) resetDraft(role);
    const edit = e.target.closest('.ds-filter-edit');
    if (edit) editFilter(role, edit.closest('tr.ds-filter'));
    const remove = e.target.closest('.ds-filter-remove');
    if (remove) {
      const row = remove.closest('tr.ds-filter');
      if (row.classList.contains('is-editing')) resetDraft(role);
      row.remove();
      paint(role);
    }
    const offer = e.target.closest('.ds-access-add button[data-role]');
    if (offer) giveAccess(offer);
    const revoke = e.target.closest('.ds-tool-del');
    if (revoke) { role.remove(); syncMenu(); }
    if (full || remove || offer || revoke) syncAccess();
  });
  form.addEventListener('submit', e => e.preventDefault());

  addFull(form);
  for (const role of tbody.querySelectorAll('.ds-access-row')) {
    // Counted by the server already: remember for what, so paint won't ask.
    const fd = new FormData();
    for (const el of role.querySelectorAll('.ds-filter-table input[name]')) fd.append(el.name, el.value);
    role.querySelector('.ds-access-rows').dataset.key = new URLSearchParams(fd).toString();
    paint(role);
  }
}

// The + menu closes on a click anywhere else, as a native menu would.
document.addEventListener('click', e => {
  const open = document.querySelector('.ds-access-add[open]');
  if (open && !open.contains(e.target)) open.open = false;
});


// --- save, and the build it starts -----------------------------------------------

function updateSave() {
  saveBtn.hidden = discardBtn.hidden = !dirty();
}

// Discard: back to the mapping in use, in whatever mode you're in.
discardBtn.addEventListener('click', () => {
  if (!confirm('Discard your unsaved changes?')) return;
  text = data.mapping;
  rules = data.rules.map(r => withUid(r));
  errors.clear();
  previews.clear();
  source = data.source && {...data.source};
  keep = data.history || 0;
  isDict = data.dictionary != null;
  rowLimit = data.dictionary ?? data.defaultRowLimit;
  paintType();
  codeStale = false;
  accessForm = null;                         // re-read from the server
  updateSave();
  setMode(mode);
});

async function save() {
  if (!dirty()) return;
  if (mode === 'code' && codeStale && !(await reread())) return;
  saveBtn.disabled = true;
  const res = await post('/mapping', text);
  saveBtn.disabled = false;
  if (!res.ok) { toast(res.error); return; }
  showStatus('building', res.building);
  watch();
}

// Poll until the version is built: reload on it, or say why it failed.
async function watch() {
  const res = await fetch(`${base}/status`);
  const s = res.ok ? await res.json() : {};
  if (s.building) { setTimeout(watch, 1000); return; }
  if (s.error && s.version === data.version) {
    showStatus('error', s.error);
    toast(s.error);
    return;
  }
  data.mapping = text;                       // saved: leaving is safe now
  location.reload();
}

function showStatus(kind, message) {
  statusEl.hidden = false;
  statusEl.className = `ds-status is-${kind}`;
  statusEl.title = kind === 'building' ? `Building ${message}` : '';
  statusEl.replaceChildren(...(kind === 'building' ? [el('span', {class: 'ds-spin'})] : []), message);
}

async function post(path, mapping) {
  try {
    const res = await fetch(base + path, {method: 'POST', body: new URLSearchParams({mapping})});
    const body = await res.json();
    return res.ok ? {ok: true, ...body} : {ok: false, error: body.error || 'Could not save'};
  } catch (e) {
    return {ok: false, error: String(e)};
  }
}

let toastTimer = 0;
function toast(message) {
  toastEl.textContent = message;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 6000);
}

saveBtn.addEventListener('click', save);
window.addEventListener('keydown', e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); }
});
window.addEventListener('beforeunload', e => { if (dirty()) { e.preventDefault(); e.returnValue = ''; } });
if (data.building) watch();
rules = data.rules.map(r => withUid(r));
list.attach();                   // the server drew the view; this adds its filters
