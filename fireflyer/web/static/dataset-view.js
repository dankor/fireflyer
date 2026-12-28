// A dataset's column list: pick a column (its inspector shows), search,
// filter by tag and type, sort A–Z or in the dataset's order, step with the
// keys. The list is the server's in view mode (dataset_view.html) and
// dataset-columns.js's in edit mode: both give each item the same data —
// data-key, -kind, -tags, -auto, -order, -search, -name. One list per page; its
// state (what is picked, the search, the filters) stays when the list is
// drawn again.
//
// Someone else's dataset loads only this; the writer's page imports it.
// Editor chrome, like the rest of the page's script.

export class ColumnList {
  // `toUrl`: an item's key as the link's `?column=` names it (edit mode's
  // items are rules, which a rename doesn't change).
  constructor(panel, {onSelect = () => {}, onEdit = null, kindWords = {}, toUrl = key => key} = {}) {
    this.panel = panel;
    this.toUrl = toUrl;
    this.onSelect = onSelect;
    this.onEdit = onEdit;
    this.kindWords = {...(data.kindWords || {}), ...kindWords};   // type -> the word for it, for the menu
    this.state = {q: '', sort: 'az', tags: new Set(), kinds: new Set()};
    this.selected = new URLSearchParams(location.search).get('column') || '';
    this.menu = null;
    panel.addEventListener('click', e => this.click(e));
    panel.addEventListener('input', e => {
      if (e.target.id !== 'ds-q') return;
      this.state.q = e.target.value.trim().toLowerCase();
      this.apply();
    });
    document.addEventListener('keydown', e => this.key(e));
    document.addEventListener('mousedown', e => {
      if (this.menu && !this.menu.contains(e.target) && !e.target.closest('#ds-filter')) this.closeMenu();
    });
  }

  get list() { return this.panel.querySelector('#ds-list'); }
  items() { return [...this.panel.querySelectorAll('#ds-list .ds-item')]; }
  columnItems() { return this.items().filter(a => a.dataset.key !== '' || a.dataset.new != null); }

  // After the list is drawn again: the search box, the order, the filters and
  // the pick as they were.
  attach() {
    const q = this.panel.querySelector('#ds-q');
    if (q) q.value = this.state.q;
    this.apply();
    this.mark();
  }

  // --- filtering and sorting ----------------------------------------------------

  shown(a) {
    if (a.classList.contains('ds-item-set')) return true;
    const {q, tags, kinds} = this.state;
    if (q && !(a.dataset.search || '').includes(q)) return false;
    const have = new Set([...(a.dataset.tags || '').split(' '), ...(a.dataset.auto || '').split(' ').map(t => 'auto:' + t)]);
    for (const t of tags) if (!have.has(t)) return false;
    return !kinds.size || kinds.has(a.dataset.kind);
  }

  apply() {
    const list = this.list;
    if (!list) return;
    const items = this.columnItems();
    const by = this.state.sort === 'order'
      ? (a, b) => Number(a.dataset.order) - Number(b.dataset.order)
      : (a, b) => (a.dataset.name || '').localeCompare(b.dataset.name || '') || a.dataset.key.localeCompare(b.dataset.key);
    for (const a of items.sort(by)) list.append(a.parentElement);
    for (const a of this.columnItems()) a.parentElement.hidden = !this.shown(a);
    this.chips();
    this.positions();
  }

  // The filters that aren't the default, as chips: a click drops one.
  chips() {
    const box = this.panel.querySelector('#ds-chips');
    if (!box) return;
    const {sort, tags, kinds} = this.state;
    const chips = [];
    if (sort === 'order') chips.push(this.chip('sort', 'Dataset order', 'order', false));
    for (const t of tags) {
      const auto = t.startsWith('auto:') ? t.slice(5) : null;
      const words = auto ? AUTO[auto] : null;
      chips.push(this.chip('tag:' + t, words ? words[1] : t, words ? words[0] : (t === 'hidden' ? 'hidden' : null), !!auto));
    }
    for (const k of kinds) chips.push(this.chip('kind:' + k, this.kindWords[k] || k, null, false));
    box.replaceChildren(...chips);
    box.hidden = !chips.length;
  }

  chip(id, text, iconName, auto) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'ds-tag' + (auto ? ' is-auto' : '');
    b.dataset.drop = id;
    b.title = 'Remove this filter';
    b.innerHTML = (iconName ? svg(iconName, 11) : '') + esc(text) + `<span class="ds-x">${svg('x', 10)}</span>`;
    return b;
  }

  dropChip(id) {
    if (id === 'sort') this.state.sort = 'az';
    else if (id.startsWith('tag:')) this.state.tags.delete(id.slice(4));
    else if (id.startsWith('kind:')) this.state.kinds.delete(id.slice(5));
    this.apply();
  }

  // The menu: the order, then every tag there is — Fireflyer's, then the
  // people's — and every type, each with how many columns have it.
  toggleMenu(anchor) {
    if (this.menu) { this.closeMenu(); return; }
    const items = this.columnItems();
    const count = test => items.filter(test).length;
    const has = (a, t) => (a.dataset.tags || '').split(' ').includes(t);
    const hasAuto = (a, t) => (a.dataset.auto || '').split(' ').includes(t);
    const own = [...new Set(items.flatMap(a => (a.dataset.tags || '').split(' ').filter(Boolean)))]
      .filter(t => t !== 'hidden').sort();
    const kinds = [...new Set(items.map(a => a.dataset.kind))].sort();
    const rows = [
      this.mi('sort:az', svg('az', 14), 'A–Z', '', this.state.sort === 'az'),
      this.mi('sort:order', svg('order', 14), 'Dataset order', '', this.state.sort === 'order'),
      'sep',
      ...Object.entries(AUTO).map(([k, [ic, word]]) =>
        this.mi('tag:auto:' + k, '', `<span class="ds-tag is-auto">${svg(ic, 11)}${esc(word)}</span>`,
          count(a => hasAuto(a, k)), this.state.tags.has('auto:' + k))),
      ...own.map(t => this.mi('tag:' + t, '', `<span class="ds-tag">${esc(t)}</span>`, count(a => has(a, t)),
        this.state.tags.has(t))),
      this.mi('tag:hidden', '', `<span class="ds-tag">${svg('hidden', 11)}hidden</span>`, count(a => has(a, 'hidden')),
        this.state.tags.has('hidden')),
      'sep',
      ...kinds.map(k => this.mi('kind:' + k, `<span class="ds-kind">${KIND_ICONS[k] || ''}</span>`,
        esc(this.kindWords[k] || k), count(a => a.dataset.kind === k), this.state.kinds.has(k))),
    ];
    const menu = document.createElement('div');
    menu.className = 'ds-menu';
    menu.setAttribute('role', 'menu');
    for (const r of rows) {
      if (r === 'sep') { menu.insertAdjacentHTML('beforeend', '<div class="ds-menu-sep"></div>'); continue; }
      menu.append(r);
    }
    anchor.parentElement.append(menu);
    anchor.classList.add('is-on');
    anchor.setAttribute('aria-expanded', 'true');
    this.menu = menu;
  }

  mi(id, iconHtml, label, n, on) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'ds-mi';
    b.dataset.pick = id;
    b.setAttribute('role', 'menuitemcheckbox');
    b.setAttribute('aria-checked', on ? 'true' : 'false');
    b.innerHTML = `<span class="ds-tick">${on ? svg('check', 14) : ''}</span>${iconHtml}`
      + `<span>${label}</span><span class="ds-n">${n === '' ? '' : n}</span>`;
    return b;
  }

  pick(id) {
    if (id.startsWith('sort:')) this.state.sort = id.slice(5);
    else {
      const [set, value] = id.startsWith('tag:') ? [this.state.tags, id.slice(4)] : [this.state.kinds, id.slice(5)];
      set.has(value) ? set.delete(value) : set.add(value);
    }
    const anchor = this.panel.querySelector('#ds-filter');
    this.closeMenu();
    this.apply();
    this.toggleMenu(anchor);           // stays open: pick another
  }

  closeMenu() {
    if (!this.menu) return;
    this.menu.remove();
    this.menu = null;
    const anchor = this.panel.querySelector('#ds-filter');
    if (anchor) {
      anchor.setAttribute('aria-expanded', 'false');
      anchor.classList.toggle('is-on', this.filtering());
    }
  }

  filtering() {
    const {q, sort, tags, kinds} = this.state;
    return !!(q || sort !== 'az' || tags.size || kinds.size);
  }

  // Only the columns' filters: the search is its own field.
  filtered() {
    const {q, tags, kinds} = this.state;
    return !!(q || tags.size || kinds.size);
  }

  // --- picking -----------------------------------------------------------------

  visible() {
    return this.items().filter(a => !a.parentElement.hidden);
  }

  select(key, {focus = false, keepUrl = false} = {}) {
    this.selected = key;
    this.mark();
    if (!keepUrl) {
      const url = new URL(location.href);
      const column = this.toUrl(key);
      if (column) url.searchParams.set('column', column); else url.searchParams.delete('column');
      history.replaceState(history.state, '', url);
    }
    this.onSelect(key);
    const item = this.items().find(a => a.dataset.key === key);
    if (item) {
      item.scrollIntoView({block: 'nearest'});
      if (focus) item.focus();
    }
  }

  mark() {
    for (const a of this.items()) {
      const on = a.dataset.key === this.selected;
      a.classList.toggle('is-sel', on);
      if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
    }
    for (const card of this.panel.querySelectorAll('.ds-card[data-key]')) {
      card.hidden = card.dataset.key !== this.selected;
    }
    this.positions();
  }

  // Each inspector's "4 / 12": its place among the columns in the list.
  positions() {
    const keys = this.visible().map(a => a.dataset.key).filter(k => k !== '');
    for (const card of this.panel.querySelectorAll('.ds-card')) {
      const pos = card.querySelector('.ds-pos');
      if (!pos) continue;
      const i = keys.indexOf(card.dataset.key ?? this.selected);
      pos.textContent = i < 0 ? '' : `${i + 1} / ${keys.length}`;
    }
  }

  // The next (`delta` 1) or the one before (-1) in the list as it shows.
  step(delta, opts = {}) {
    const keys = this.visible().map(a => a.dataset.key);
    const at = keys.indexOf(this.selected);
    const next = keys[Math.min(keys.length - 1, Math.max(0, (at < 0 ? 0 : at) + delta))];
    if (next !== undefined && next !== this.selected) this.select(next, opts);
  }

  // --- events ------------------------------------------------------------------

  click(e) {
    const item = e.target.closest('.ds-item');
    if (item && !e.target.closest('button') && !(e.metaKey || e.ctrlKey || e.shiftKey)) {
      e.preventDefault();
      this.select(item.dataset.key);
      return;
    }
    const filter = e.target.closest('#ds-filter');
    if (filter) { this.toggleMenu(filter); return; }
    const pick = e.target.closest('.ds-mi[data-pick]');
    if (pick) { this.pick(pick.dataset.pick); return; }
    const drop = e.target.closest('#ds-chips [data-drop]');
    if (drop) { this.dropChip(drop.dataset.drop); return; }
    const check = e.target.closest('.ds-check[data-auto]');
    if (check) {
      this.state.tags = new Set(['auto:' + check.dataset.auto]);
      this.state.kinds.clear();
      this.apply();
      const first = this.visible().find(a => a.dataset.key !== '');
      if (first) this.select(first.dataset.key);
      return;
    }
    if (e.target.closest('.ds-prev')) { this.step(-1); return; }
    if (e.target.closest('.ds-next')) { this.step(1); return; }
    if (e.target.closest('.ds-edit') && this.onEdit) { this.onEdit(); return; }
    const copy = e.target.closest('.ds-copy[data-copy]');
    if (copy) copyText(copy, copy.dataset.copy);
  }

  key(e) {
    const typing = e.target.closest('input, textarea, select, [contenteditable], .cm-editor');
    if (!this.list || !this.list.offsetParent) return;      // another mode shows
    if (e.key === 'Escape' && this.menu) { e.preventDefault(); this.closeMenu(); return; }
    if (e.target.id === 'ds-q') {
      if (e.key === 'Escape') { e.target.value = ''; this.state.q = ''; this.apply(); e.target.blur(); }
      if (e.key === 'ArrowDown') { e.preventDefault(); this.step(1, {focus: true}); }
      if (e.key === 'Enter') {
        e.preventDefault();
        const first = this.visible().find(a => a.dataset.key !== '');
        if (first) this.select(first.dataset.key);
      }
      return;
    }
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === '/') { e.preventDefault(); this.panel.querySelector('#ds-q')?.focus(); return; }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      this.step(e.key === 'ArrowDown' ? 1 : -1, {focus: e.target.closest('.ds-item') != null});
      return;
    }
    if ((e.key === 'e' || e.key === 'E') && this.onEdit && this.selected) { e.preventDefault(); this.onEdit(); }
  }
}

// --- shared bits -------------------------------------------------------------------

const ICON_DATA = document.getElementById('ds-icons');
const data = ICON_DATA ? JSON.parse(ICON_DATA.textContent) : {};
export const ICONS = data.icons || {};
export const AUTO = data.autoTags || {};
export const KIND_ICONS = data.kindIcons || {};

export function svg(name, size = 16) {
  return `<svg class="ds-ic" width="${size}" height="${size}" viewBox="0 0 16 16" aria-hidden="true">${ICONS[name] || ''}</svg>`;
}

export function esc(text) {
  return String(text).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
}

// Copy a key: a check on the button for a moment; where the clipboard is
// refused (not https), nothing breaks — the key is on the page to select.
async function copyText(button, text) {
  try {
    await navigator.clipboard.writeText(text);
    const was = button.innerHTML;
    button.innerHTML = `<span class="ds-key">${esc(text)}</span>${svg('check', 12)}`;
    setTimeout(() => { button.innerHTML = was; }, 1200);
  } catch (err) { /* no clipboard here */ }
}

// Someone else's dataset: the list alone, nothing to edit.
const readOnly = document.querySelector('#ds-columns[data-readonly]');
if (readOnly) new ColumnList(readOnly, {kindWords: data.kindWords || {}}).attach();
