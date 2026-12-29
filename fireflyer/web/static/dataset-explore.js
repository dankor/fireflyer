// Explore mode of a dataset's page: ask about the data, and the assistant
// answers with charts (POST /chat, with the dataset — web/explore.md).
//
// A thread is one dashboard: its YAML holds every card, and each answer adds a
// chart in a row of its own. So a card is a live dashboard cell — its filter
// button, tooltips and clicks work as on a dashboard, and a click on one
// filters every card (`/dashboard` draws the thread again).
//
// The messages sit beside the dashboard's own markup, which stays whole for
// htmx: the dashboard is `display: contents` (dataset-explore.css), so its rows
// are items of the thread's flex column, and each row's `order` puts it after
// the answer that made it (`place`).
//
// The thread stays in the browser (localStorage, `ff-explore:<group>/<name>`)
// for seven days after its last message, as the editor's chat does.
//
// The writer's page (dataset-columns.js) runs it as one of its modes; someone
// else's dataset has a view | explore switch, wired at the end of this file.
// Editor chrome, like the rest of the page's script.

const TTL_MS = 7 * 24 * 3600 * 1000;

const ICON = {
  send: '<path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/>',
  chart: '<path d="M3 13V8M8 13V3M13 13V6"/>',
  code: '<path d="M5.5 4 2 8l3.5 4M10.5 4 14 8l-3.5 4"/>',
  fresh: '<path d="M8 3v10M3 8h10"/>',
  dashboard: '<rect x="2" y="2" width="5" height="5" rx="1"/><rect x="9" y="2" width="5" height="5" rx="1"/>'
    + '<rect x="2" y="9" width="5" height="5" rx="1"/><path d="M11.5 9v5M9 11.5h5"/>',
  // A shield: what the assistant may see.
  shield: '<path d="M8 1.8 13 3.6v4c0 3.1-2.1 5.4-5 6.6-2.9-1.2-5-3.5-5-6.6v-4z"/>',
};

function icon(name, size = 15) {
  return `<svg class="ds-ic" width="${size}" height="${size}" viewBox="0 0 16 16" aria-hidden="true">${ICON[name]}</svg>`;
}

function esc(text) {
  return String(text).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
}

// An answer's text: paragraphs, `code` and **bold** — nothing else.
function prose(text) {
  return String(text || '').split(/\n{2,}/).map(p => '<p>' + esc(p.trim())
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/\n/g, '<br>') + '</p>').join('');
}

function browserZone() {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (e) { return ''; }
}

export class Explore {
  // `data`: {group, name, saveTo} — portal.explore_data.
  constructor(panel, data) {
    this.panel = panel;
    this.data = data;
    this.store = `ff-explore:${data.group}/${data.name}`;
    this.thread = this.load();
    this.picked = [];
    this.busy = false;
    this.root = null;
    // A column of the list goes into the question; the list's own click (pick
    // the column) is for view mode.
    panel.addEventListener('click', e => this.pickColumn(e), true);
    // The thread's cells and filter clicks are htmx: they say whose data, as
    // the page's fetches do.
    document.addEventListener('htmx:configRequest', e => {
      if (!e.detail.elt.closest || !e.detail.elt.closest('#dx')) return;
      Object.assign(e.detail.headers, this.headers());
    });
    document.addEventListener('htmx:afterSettle', () => this.place());
    this.wrapFetch();
  }

  headers() {
    return {'X-FF-Group': encodeURIComponent(this.data.group), 'X-FF-Browser-Zone': browserZone()};
  }

  // The filter panel's rows (filter-builder.js) post with `fetch`: on someone
  // else's dataset nothing else says the group.
  wrapFetch() {
    const pageFetch = window.fetch;
    window.fetch = (url, options = {}) => {
      if (new URL(url, location.href).origin !== location.origin) return pageFetch(url, options);
      const headers = new Headers(options.headers || {});
      for (const [k, v] of Object.entries(this.headers())) if (!headers.has(k)) headers.set(k, v);
      return pageFetch(url, {...options, headers});
    };
  }

  // --- the thread, kept -----------------------------------------------------------

  blank() {
    return {at: Date.now(), yaml: `name: ${JSON.stringify('Explore ' + this.data.name)}\ncharts: {}\nlayout: []\n`, turns: []};
  }

  load() {
    try {
      const kept = JSON.parse(localStorage.getItem(this.store) || 'null');
      if (kept && Date.now() - kept.at < TTL_MS) return kept;
    } catch (e) { /* none kept */ }
    localStorage.removeItem(this.store);
    return this.blank();
  }

  keep() {
    this.thread.at = Date.now();
    try { localStorage.setItem(this.store, JSON.stringify(this.thread)); } catch (e) { /* full */ }
  }

  get turns() { return this.thread.turns; }
  get charts() { return this.turns.reduce((n, t) => n + (t.charts || []).length, 0); }

  // --- show and hide --------------------------------------------------------------

  show() {
    this.active = true;
    // What another tab of this page kept since — unless an answer is due.
    if (!this.busy) this.thread = this.load();
    const split = this.panel.querySelector('#ds-split');
    const insp = this.panel.querySelector('#ds-insp');
    if (insp) insp.style.display = 'none';
    this.root = document.createElement('section');
    this.root.className = 'dx';
    this.root.id = 'dx';
    this.root.setAttribute('aria-label', 'Explore');
    this.root.innerHTML = `
      <div class="dx-thread" id="dx-thread"><div class="dx-dash" id="dx-dash"></div></div>
      <form class="dx-ask" id="dx-ask">
        <div class="dx-chips" id="dx-chips" hidden></div>
        <textarea id="dx-q" rows="2" placeholder="Ask about ${esc(this.data.name)}" aria-label="Ask about ${esc(this.data.name)}"></textarea>
        <div class="dx-foot">
          <span class="dx-note" title="The assistant reads the columns, never the rows. The charts read the rows, as your access lets you.">${icon('shield', 14)}</span>
          <span class="dx-gap"></span>
          <button type="button" class="ds-btn" id="dx-fresh" title="New thread" aria-label="New thread">${icon('fresh')}</button>
          ${this.data.saveTo ? `<button type="button" class="ds-btn" id="dx-save" title="Make a dashboard of the thread" aria-label="Make a dashboard of the thread">${icon('dashboard')}</button>` : ''}
          <button type="submit" class="ds-btn is-primary" id="dx-send" title="Send (Enter)" aria-label="Send">${icon('send')}</button>
        </div>
      </form>`;
    split.append(this.root);
    this.wire();
    this.wrapContext();
    this.paint();
    this.paintChips();
    this.render();
    this.root.querySelector('#dx-q').focus();
  }

  hide() {
    this.active = false;
    if (this.root) this.root.remove();
    this.root = null;
    const insp = this.panel.querySelector('#ds-insp');
    if (insp) insp.style.display = '';
    for (const a of this.panel.querySelectorAll('.ds-item.is-picked')) a.classList.remove('is-picked');
  }

  wire() {
    const form = this.root.querySelector('#dx-ask');
    const q = this.root.querySelector('#dx-q');
    form.addEventListener('submit', e => { e.preventDefault(); this.ask(q.value); });
    q.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); this.ask(q.value); }
    });
    this.root.querySelector('#dx-fresh').addEventListener('click', () => this.fresh());
    this.root.querySelector('#dx-save')?.addEventListener('click', () => this.save());
    this.root.addEventListener('click', e => {
      const ask = e.target.closest('[data-ask]');
      if (ask) { this.ask(ask.dataset.ask); return; }
      const drop = e.target.closest('[data-drop]');
      if (drop) { this.toggle(drop.dataset.drop); return; }
      const view = e.target.closest('[data-view]');
      if (view) {
        const turn = this.turns[Number(view.dataset.turn)];
        turn.code = view.dataset.view === 'code';
        this.keep();
        this.paint();
        this.place();
      }
    });
  }

  // A filter row in the thread (a cell's filter panel) reads the thread's YAML,
  // as one in the editor reads the editor's.
  wrapContext() {
    const builder = window.ffFilterBuilder;
    if (!builder || builder.context.dx) return;
    const page = builder.context;
    const context = row => (row.closest('#dx') ? {yaml_text: this.thread.yaml, filter_dataset: ''} : page(row));
    context.dx = true;
    builder.context = context;
  }

  // --- the columns picked ---------------------------------------------------------

  pickColumn(e) {
    if (!this.active) return;
    const item = e.target.closest('#ds-list .ds-item');
    if (!item || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    e.stopPropagation();
    if (item.dataset.key) this.toggle(item.dataset.key);
  }

  toggle(key) {
    this.picked = this.picked.includes(key) ? this.picked.filter(k => k !== key) : [...this.picked, key];
    this.paintChips();
    this.root?.querySelector('#dx-q').focus();
  }

  shownName(key) {
    const item = this.panel.querySelector(`#ds-list .ds-item[data-key="${CSS.escape(key)}"]`);
    return item ? item.querySelector('.ds-item-name').textContent : key;
  }

  paintChips() {
    for (const a of this.panel.querySelectorAll('#ds-list .ds-item')) {
      a.classList.toggle('is-picked', this.picked.includes(a.dataset.key));
    }
    const chips = this.root && this.root.querySelector('#dx-chips');
    if (!chips) return;
    chips.hidden = !this.picked.length;
    chips.innerHTML = this.picked.map(k => `<button type="button" class="dx-chip" data-drop="${esc(k)}"
      title="Remove" aria-label="Remove ${esc(this.shownName(k))}">${esc(this.shownName(k))}<span aria-hidden="true">✕</span></button>`).join('');
  }

  // --- drawing --------------------------------------------------------------------

  // The first questions: the server's, from the columns (`dataset_view.starters`).
  starters() {
    try { return JSON.parse(this.panel.querySelector('#ds-split').dataset.starters || '[]'); } catch (e) { return []; }
  }

  paint() {
    const thread = this.root && this.root.querySelector('#dx-thread');
    if (!thread) return;
    for (const node of [...thread.children]) if (node.id !== 'dx-dash') node.remove();
    const nodes = [];
    if (!this.turns.length) {
      const start = document.createElement('div');
      start.className = 'dx-start';
      start.innerHTML = this.starters().map(s => `<button type="button" class="ds-btn" data-ask="${esc(s)}">${esc(s)}</button>`).join('');
      nodes.push(start);
    }
    this.turns.forEach((t, i) => nodes.push(this.message(t, i)));
    if (this.busy) {
      const wait = document.createElement('div');
      wait.className = 'dx-msg is-bot';
      wait.innerHTML = '<span class="ds-spin" role="status" aria-label="Thinking"></span>';
      wait.style.order = 2 * this.turns.length + 2;
      nodes.push(wait);
    }
    thread.prepend(...nodes);
    this.root.querySelector('#dx-save')?.toggleAttribute('disabled', !this.charts);
  }

  message(turn, i) {
    const node = document.createElement('div');
    node.style.order = 2 * i;
    if (turn.role === 'user') {
      node.className = 'dx-msg is-user';
      const cols = (turn.columns || []).map(k => `<span class="dx-chip is-mini">${esc(this.shownName(k))}</span>`).join('');
      node.innerHTML = esc(turn.text) + (cols ? `<span class="dx-msg-cols">${cols}</span>` : '');
      return node;
    }
    node.className = 'dx-msg is-bot' + (turn.error ? ' is-error' : '');
    node.innerHTML = prose(turn.text);
    if ((turn.charts || []).length) {
      node.insertAdjacentHTML('beforeend', `<div class="dx-seg" role="group" aria-label="Show">
        <button type="button" data-turn="${i}" data-view="chart" class="${turn.code ? '' : 'is-on'}" title="Chart" aria-label="Chart" aria-pressed="${!turn.code}">${icon('chart', 13)}</button>
        <button type="button" data-turn="${i}" data-view="code" class="${turn.code ? 'is-on' : ''}" title="YAML" aria-label="YAML" aria-pressed="${!!turn.code}">${icon('code', 13)}</button></div>`);
      if (turn.code) {
        const code = turn.charts.map(c => (turn.snippets || {})[c] || '').join('\n');
        node.insertAdjacentHTML('beforeend', `<pre class="dx-code">${esc(code)}</pre>`);
      }
    }
    return node;
  }

  // The thread's dashboard, drawn for viewing: no editor controls. The page's
  // `f` (what a click on a card filtered, written by `/dashboard`) is kept.
  async render() {
    const dash = this.root && this.root.querySelector('#dx-dash');
    if (!dash) return;
    const params = new URLSearchParams({editing: '0'});
    const f = new URLSearchParams(location.search).get('f');
    if (f) params.set('f', f);
    const res = await fetch('/execute?' + params, {method: 'POST', body: this.thread.yaml, headers: this.headers()});
    const out = res.ok ? await res.json() : {ok: false, html: ''};
    if (!this.root) return;
    dash.innerHTML = out.html || '';
    this.place();
    if (window.htmx) window.htmx.process(dash);
  }

  // Each row after the answer that made it: a row is known by the charts in
  // it, read once from its cells' placeholders (`hx-vals`) — a loaded cell no
  // longer says. A row no answer made (none should be) goes last.
  place() {
    const board = this.root && this.root.querySelector('#dx-dash .fireflyer-dashboard');
    if (!board) return;
    const owner = {};
    this.turns.forEach((t, i) => (t.charts || []).forEach(c => { owner[c] = i; }));
    for (const item of board.children) {
      if (item.matches('input, span, style, script')) continue;
      if (item.dataset.dxCharts == null) item.dataset.dxCharts = chartsIn(item).join(' ');
      const turn = item.dataset.dxCharts.split(' ').map(c => owner[c]).find(i => i != null);
      item.style.order = turn == null ? 2 * this.turns.length + 1 : 2 * turn + 1;
      item.classList.toggle('dx-off', turn != null && !!this.turns[turn].code);
    }
  }

  // --- asking ---------------------------------------------------------------------

  async ask(text) {
    text = (text || '').trim();
    if (!text || this.busy) return;
    const columns = this.picked;
    const history = this.turns.map(t => ({role: t.role, content: t.text}));
    this.turns.push({role: 'user', text, columns});
    this.picked = [];
    this.root.querySelector('#dx-q').value = '';
    this.busy = true;
    this.keep();
    this.paintChips();
    this.paint();
    this.scrollToEnd();
    let out;
    try {
      const res = await fetch('/chat', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', ...this.headers()},
        body: JSON.stringify({message: text, yaml: this.thread.yaml, history, dataset: this.data.name, columns}),
      });
      out = await res.json();
    } catch (e) {
      out = {ok: false, reply: String(e)};
    }
    this.busy = false;
    this.turns.push({role: 'assistant', text: out.reply || '', error: !out.ok, charts: out.added || [], snippets: out.snippets || {}});
    if (out.yaml) this.thread.yaml = out.yaml;
    this.keep();
    if (!this.root) return;
    this.paint();
    if (out.yaml) await this.render();
    this.scrollToEnd();
  }

  scrollToEnd() {
    const last = [...this.root.querySelectorAll('#dx-thread > .dx-msg')].pop();
    if (last) last.scrollIntoView({block: 'start', behavior: 'smooth'});
  }

  fresh() {
    if (this.turns.length && !confirm('Start a new thread? This one goes.')) return;
    this.thread = this.blank();
    localStorage.removeItem(this.store);
    const url = new URL(location.href);
    url.searchParams.delete('f');
    history.replaceState(history.state, '', url);
    this.paint();
    this.render();
  }

  // The thread as a dashboard of its own: its YAML, under a name you give.
  async save() {
    const name = prompt('Name of the dashboard', `Explore ${this.data.name}`);
    if (!name || !name.trim()) return;
    const body = new URLSearchParams({name: name.trim(), yaml_text: this.thread.yaml, source: this.data.group});
    const res = await fetch(this.data.saveTo, {method: 'POST', body});
    if (res.redirected) { location.href = res.url; return; }
    const why = (await res.text()).replace(/<[^>]+>/g, ' ').trim();
    this.turns.push({role: 'assistant', text: why || 'The dashboard was not made.', error: true});
    this.paint();
  }
}

function chartsIn(row) {
  return [...row.querySelectorAll('[hx-vals]')].map(el => {
    try { return JSON.parse(el.getAttribute('hx-vals')).cid; } catch (e) { return null; }
  }).filter(Boolean);
}

// Someone else's dataset: view | explore.
const readOnly = document.querySelector('#ds-columns[data-readonly]');
const exploreData = document.getElementById('dx-data');
const modes = document.getElementById('ds-modes');
if (readOnly && exploreData && modes) {
  const explore = new Explore(readOnly, JSON.parse(exploreData.textContent));
  modes.addEventListener('click', e => {
    const b = e.target.closest('button[data-mode]');
    if (!b || b.classList.contains('active')) return;
    for (const m of modes.querySelectorAll('button')) m.classList.toggle('active', m === b);
    readOnly.dataset.mode = b.dataset.mode;
    if (b.dataset.mode === 'explore') explore.show();
    else explore.hide();
  });
}
