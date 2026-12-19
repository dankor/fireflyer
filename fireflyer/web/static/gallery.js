// The theme: Auto / Light / Dark, one choice for every page (the editor reads
// the same `ffTheme`). Applied now, from <head>, so the page never paints in the
// wrong one; the switch in the topbar is wired once the page has loaded.
(function () {
  var MODES = ['auto', 'light', 'dark'];
  var mode = 'auto';
  try { mode = localStorage.getItem('ffTheme') || 'auto'; } catch (e) { /* storage off: auto */ }
  if (MODES.indexOf(mode) < 0) mode = 'auto';
  function apply() {
    if (mode === 'auto') delete document.documentElement.dataset.ffTheme;
    else document.documentElement.dataset.ffTheme = mode;
    document.querySelectorAll('#theme-switch button').forEach(function (b) {
      b.classList.toggle('active', b.dataset.mode === mode);
    });
    try { localStorage.setItem('ffTheme', mode); } catch (e) { /* not kept */ }
  }
  apply();
  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('#theme-switch button').forEach(function (b) {
      b.addEventListener('click', function () { mode = b.dataset.mode; apply(); });
    });
    apply();
  });
})();

// Gallery chrome (dashboards + datasets lists) — a dev tool, exempt from the
// no-JS rule. Native <dialog>s; each opener fills its dialog from the clicked
// row's data-* attributes.
function openAdd(){ document.getElementById('add-dialog').showModal(); }
function openClone(btn){
  var d = document.getElementById('clone-dialog');
  document.getElementById('clone-form').action = btn.dataset.url + '/clone';
  var input = document.getElementById('clone-name');
  input.value = btn.dataset.name + ' (copy)';
  d.showModal(); input.select();
}
function openRename(btn){
  var d = document.getElementById('rename-dialog');
  document.getElementById('rename-form').action = btn.dataset.action
    || '/access/' + encodeURIComponent(btn.dataset.name) + '/rename';
  var input = document.getElementById('rename-form-name');
  input.value = btn.dataset.name;
  var about = document.querySelector('#rename-form textarea[name=description]');
  if (about) about.value = btn.dataset.description || '';
  d.showModal(); input.select();
}
// The user dialog, new (no row) or for a row's user: its name, the optional
// first name, surname and email, and its roles. A user holds at most one role per dataset, so a ticked role turns
// off every role that would read one of the same datasets.
function openUser(btn){
  var d = document.getElementById('user-dialog');
  var form = document.getElementById('user-form');
  var held = btn ? JSON.parse(btn.dataset.roles || '[]') : [];
  form.action = btn ? '/users/' + encodeURIComponent(btn.dataset.name) + '/edit' : '/users/new';
  form.querySelector('h3').textContent = btn ? 'Edit user' : 'New user';
  document.getElementById('user-form-name').value = btn ? btn.dataset.name : '';
  form.elements.first_name.value = btn ? btn.dataset.firstName : '';
  form.elements.last_name.value = btn ? btn.dataset.lastName : '';
  form.elements.email.value = btn ? btn.dataset.email : '';
  userPassword(form, btn ? 'hasPassword' in btn.dataset : false);
  userSource(form, btn ? btn.dataset.source || '' : '');
  // A name never changes once made: their group, `_<name>`, carries it.
  form.elements.name.readOnly = !!btn;
  form.querySelectorAll('input[name=role]').forEach(function (box) {
    box.checked = held.indexOf(box.dataset.name) >= 0;
  });
  userClashes(form);
  window.ffMulti.paint(form.querySelector('.ff-multi'));
  d.showModal(); document.getElementById('user-form-name').select();
}
// The password: never filled in — there's nothing to show back, only a hash.
// An edit of a user who has one says empty keeps it, and offers the trash to
// remove it (pressed again, it's kept after all).
function userPassword(form, has){
  var input = form.elements.password;
  input.value = '';
  input.type = 'password';
  input.disabled = false;
  input.placeholder = has ? 'New password (empty keeps it)' : 'Password (optional)';
  form.elements.clear_password.value = '';
  var clear = form.querySelector('.ff-password-clear');
  clear.hidden = !has;
  clear.classList.remove('active');
}
document.addEventListener('click', function (e) {
  var show = e.target.closest && e.target.closest('#user-form .ff-password-show');
  var clear = e.target.closest && e.target.closest('#user-form .ff-password-clear');
  if (!show && !clear) return;
  var form = e.target.closest('form'), input = form.elements.password;
  if (show) {
    var hidden = input.type === 'password';
    input.type = hidden ? 'text' : 'password';
    show.title = show.ariaLabel = hidden ? 'Hide password' : 'Show password';
    show.classList.toggle('active', hidden);
  } else {
    var removing = !form.elements.clear_password.value;
    form.elements.clear_password.value = removing ? '1' : '';
    input.value = '';
    input.disabled = removing;
    input.placeholder = removing ? 'No password — can\'t sign in' : 'New password (empty keeps it)';
    clear.classList.toggle('active', removing);
  }
});
// A user from another system (SSO, LDAP…): it owns the name and the
// credentials, so the name is read-only and there's no password — only who
// they sign in through. The roles are still managed here.
function userSource(form, source){
  form.querySelector('.ff-password').hidden = !!source;
  var external = form.querySelector('.ff-external');
  external.hidden = !source;
  external.querySelector('span').textContent = source ? 'Signs in through ' + source : '';
}
function userClashes(form){
  var boxes = Array.prototype.slice.call(form.querySelectorAll('input[name=role]'));
  var reads = function (box) { return JSON.parse(box.dataset.reads || '[]'); };
  boxes.forEach(function (box) {
    var clash = null, mine = reads(box);
    boxes.forEach(function (other) {
      if (clash || other === box || !other.checked) return;
      var shared = reads(other).filter(function (ds) { return mine.indexOf(ds) >= 0; });
      if (shared.length) clash = other.dataset.name + ' — both read ' + shared[0];
    });
    box.disabled = !box.checked && !!clash;
    var item = box.closest('label');
    if (!('about' in item.dataset)) item.dataset.about = item.title;   // the role's description
    item.title = box.disabled ? 'Clashes with ' + clash : item.dataset.about;
  });
}
document.addEventListener('change', function (e) {
  if (e.target.matches && e.target.matches('#user-form input[name=role]')) userClashes(e.target.form);
});
function openUpload(){
  var d = document.getElementById('upload-dialog'), f = d.querySelector('form');
  if (f.dataset.sql) dsKind(f, 'csv');
  if (f.elements.type) dsType(f, 'regular');
  d.showModal(); f.elements.name.focus();
}
// A new dataset from a CSV file or a SQL query: the switch shows one kind's
// fields, turns off the other's (a disabled field is neither required nor
// sent) and sets where the form posts.
function dsKind(f, kind){
  f.action = f.dataset[kind];
  f.querySelectorAll('.ds-kind').forEach(function(box){
    var on = box.dataset.kind === kind;
    box.hidden = !on;
    box.querySelectorAll('input, select, textarea').forEach(function(el){ el.disabled = !on; });
  });
  f.querySelectorAll('.ds-kinds button').forEach(function(b){ b.classList.toggle('active', b.dataset.kind === kind); });
}
// Its type: regular or a dictionary, posted as `type`.
function dsType(f, type){
  f.elements.type.value = type;
  f.querySelectorAll('.ds-new-type button').forEach(function(b){ b.classList.toggle('active', b.dataset.type === type); });
}
document.addEventListener('click', function(e){
  var b = e.target.closest('.ds-kinds button');
  if (b) dsKind(b.closest('form'), b.dataset.kind);
  var t = e.target.closest('.ds-new-type button');
  if (t) dsType(t.closest('form'), t.dataset.type);
});

// A connection's dialog: new (no button) or edit (the row's pencil, its
// fields in data-*). Fields or YAML — each written from the other on a
// switch; only the one shown is posted. The password is a variable's name.
function openConnection(btn){
  var d = document.getElementById('conn-dialog'), f = document.getElementById('conn-form');
  var edit = !!btn;
  f.action = edit ? '/connections/' + encodeURIComponent(btn.dataset.name) + '/edit' : '/connections/new';
  document.getElementById('conn-title').textContent = edit ? 'Edit connection' : 'New connection';
  ['name', 'description', 'url', 'zone'].forEach(function(k){ f.elements[k].value = edit ? (btn.dataset[k] || '') : ''; });
  connPassword(f, edit ? (btn.dataset.passwordEnv || '') : '');
  connMode(f, 'form');
  d.showModal(); f.elements.name.focus();
}
function connMode(f, mode){
  var yaml = f.elements.yaml, fields = f.querySelector('.conn-fields'), code = mode === 'code';
  if (code) yaml.value = connYaml(f);
  else if (!yaml.hidden) connFields(f, yaml.value);
  yaml.hidden = yaml.disabled = !code;
  fields.hidden = code;
  fields.querySelectorAll('input, textarea').forEach(function(el){ el.disabled = code; });
  f.querySelectorAll('.conn-modes button').forEach(function(b){ b.classList.toggle('active', b.dataset.mode === mode); });
  (code ? yaml : f.elements.name).focus();
}
// A JSON string is a YAML string: values quoted only when they must be.
function connScalar(v){ return /^[\w.\/:@?=&%+-]*$/.test(v) && !/^(true|false|null|yes|no)$/i.test(v) ? v : JSON.stringify(v); }
function connYaml(f){
  var out = ['name', 'description', 'url'].map(function(k){ return k + ': ' + connScalar(f.elements[k].value); });
  if (f.elements.password_env.value) out.push('password_env: ' + f.elements.password_env.value);
  if (f.elements.zone.value) out.push('zone: ' + connScalar(f.elements.zone.value));
  return out.join('\n') + '\n';
}
function connFields(f, text){
  text.split('\n').forEach(function(line){
    var m = /^(name|description|url|password_env|zone):\s*(.*)$/.exec(line);
    if (!m) return;
    var v = m[2].trim();
    try { if (/^["']/.test(v)) v = JSON.parse(v.replace(/^'(.*)'$/, '"$1"')); } catch (e) {}
    if (m[1] === 'password_env') connPassword(f, v);
    else f.elements[m[1]].value = v;
  });
}
// The password variable: one the list doesn't offer (no longer allowed, or
// typed in the YAML) is added for this edit, so it isn't changed unseen —
// saving it says why it's refused.
function connPassword(f, name){
  var select = f.elements.password_env;
  select.querySelectorAll('option.is-other').forEach(function(o){ o.remove(); });
  if (name && ![].some.call(select.options, function(o){ return o.value === name; })) {
    var o = new Option(name, name);
    o.className = 'is-other';
    select.add(o);
  }
  select.value = name;
}
document.addEventListener('click', function(e){
  var b = e.target.closest('.conn-modes button');
  if (b) connMode(b.closest('form'), b.dataset.mode);
});
// Test: the database answers, or says why not — its own words.
// The button shows it: a spinner, then a check or a cross; the error goes under
// the connection's URL.
function testConnection(btn){
  var error = btn.closest('tr').querySelector('.conn-error');
  btn.classList.remove('is-ok', 'is-fail');
  btn.classList.add('is-busy');
  btn.disabled = true;
  error.hidden = true;
  function done(ok, message){
    btn.classList.remove('is-busy');
    btn.classList.add(ok ? 'is-ok' : 'is-fail');
    btn.disabled = false;
    btn.title = ok ? 'Connected — test again' : 'Failed — test again';
    error.textContent = message || '';
    error.hidden = ok;
  }
  fetch(btn.dataset.url, {method: 'POST'})
    .then(function(r){ return r.json(); })
    .then(function(j){ done(j.ok, j.error); }, function(e){ done(false, String(e)); });
}

// A dataset's name and description, as a dashboard's in the editor: the
// topbar shows both (the description's first line, small, under the name), and
// a click opens a card beneath them with a field for each. The topbar follows
// as you type; clicking away or Cmd/Ctrl+Enter saves through the rename route
// — which also rewrites every dashboard using the dataset — and the page
// reloads at the new name. Esc puts both back. A refusal (the name is taken,
// say) shows in the card instead of leaving the page.
// Wired once the page has loaded: this file is linked from <head>, so at
// parse time the title it wires doesn't exist yet.
document.addEventListener('DOMContentLoaded', function dsTitle() {
  var title = document.getElementById('ds-title');
  // A dataset of a group you only read: its title is just a title.
  if (!title || title.dataset.readonly) return;
  var head = document.getElementById('ds-title-head');
  var name = document.getElementById('ds-title-name');
  var sub = document.getElementById('ds-title-sub');
  var about = document.getElementById('ds-title-about');
  var nameInput = document.getElementById('ds-title-name-input');
  var text = document.getElementById('ds-title-about-text');
  var error = document.getElementById('ds-title-error');
  var oldName = name.dataset.name;
  var oldDesc = name.dataset.description || '';
  var saving = false;

  function show(n, d) {
    name.textContent = n;
    sub.textContent = d;
    sub.hidden = !d;
  }
  function open() {
    if (!about.hidden) return;
    nameInput.value = oldName;
    text.value = oldDesc;
    error.hidden = true;
    about.hidden = false;
    head.classList.add('is-open');
    nameInput.focus();
    nameInput.select();
  }
  function close() {
    about.hidden = true;
    head.classList.remove('is-open');
  }
  function revert() {
    show(oldName, oldDesc);
    close();
    head.focus();
  }
  function save() {
    if (about.hidden || saving) return;
    var newName = nameInput.value.trim() || oldName;
    var newDesc = text.value.trim();
    if (newName === oldName && newDesc === oldDesc) { show(oldName, oldDesc); close(); return; }
    saving = true;
    var form = new FormData();
    form.append('name', newName);
    form.append('description', newDesc);
    form.append('next', 'detail');
    fetch(name.dataset.action, { method: 'POST', body: form }).then(function (res) {
      if (res.ok) { window.location.href = res.url; return; }
      return res.text().then(function (html) {
        saving = false;
        var box = document.createElement('div');
        box.innerHTML = html;
        error.textContent = (box.textContent || 'Could not save.').trim();
        error.hidden = false;
        nameInput.focus();
      });
    });
  }

  head.addEventListener('click', function () { about.hidden ? open() : save(); });
  head.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); about.hidden ? open() : save(); }
  });
  // The topbar follows the fields as you type.
  nameInput.addEventListener('input', function () { name.textContent = nameInput.value.trim() || oldName; });
  text.addEventListener('input', function () { var d = text.value.trim(); sub.textContent = d; sub.hidden = !d; });
  about.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { e.preventDefault(); revert(); }
    else if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); save(); }
    // Enter in the name moves on to the description, as a form's next field.
    else if (e.key === 'Enter' && e.target === nameInput) { e.preventDefault(); text.focus(); }
  });
  // A click anywhere else saves, as leaving a field does.
  document.addEventListener('mousedown', function (e) {
    if (!about.hidden && !title.contains(e.target)) save();
  });
});

// Times arrive as <time datetime> in UTC — the server doesn't know the viewer's
// zone; show them in it, in the editor's one shape: 2026-10-16 14:52:07.
document.addEventListener('DOMContentLoaded', function(){
  function pad(n){ return String(n).padStart(2, '0'); }
  document.querySelectorAll('time[datetime]').forEach(function(t){
    var d = new Date(t.getAttribute('datetime'));
    if (isNaN(d)) return;
    t.textContent = d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
      + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  });
});

// The topbar's dropdowns — path, profile, a dataset's versions — are native
// <details>, which stay open until their own summary is clicked again. Close
// one on a click anywhere outside it, or on Esc, so opening anything else (the
// title card, another dropdown) never leaves two open at once.
(function () {
  var MENUS = 'details.ff-pathdd[open], details.ff-profile[open], details.ds-history[open]';
  document.addEventListener('mousedown', function (e) {
    document.querySelectorAll(MENUS).forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') document.querySelectorAll(MENUS).forEach(function (d) { d.open = false; });
  });
})();
