// The dashboard's one script, inline once in a page (`dashboard.py` `_JS`).
// Charts have none; this only helps a switch whose tabs do not fit:
//  - it marks such a bar `is-overflow`, and the CSS then shows < > and "…";
//  - < and > scroll the tabs;
//  - a bar seen for the first time scrolls its open tab into view.
// The tabs themselves, and the "…" menu, are htmx and HTML: they work with no
// script, and the tabs then scroll with the wheel or a touchpad.
(function () {
  if (window.ffDashboard) { window.ffDashboard.fit(); return; }

  var seen = new WeakSet();

  function fit() {
    document.querySelectorAll('.fireflyer-switch-bar').forEach(function (bar) {
      var tabs = bar.querySelector('.fireflyer-switch-tabs');
      if (!tabs) return;
      var over = tabs.scrollWidth > tabs.clientWidth + 1;
      bar.classList.toggle('is-overflow', over);
      if (!over || seen.has(tabs)) return;
      seen.add(tabs);
      var open = tabs.querySelector('.fireflyer-switch-tab.is-active');
      if (open) tabs.scrollLeft = open.offsetLeft - (tabs.clientWidth - open.offsetWidth) / 2;
    });
  }

  // Cells load one by one and a switch swaps alone: check again after each
  // change of the page, once a frame at most.
  var queued = false;
  function later() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; fit(); });
  }

  document.addEventListener('click', function (e) {
    var step = e.target.closest && e.target.closest('.fireflyer-switch-step');
    if (!step) return;
    var tabs = step.closest('.fireflyer-switch-bar').querySelector('.fireflyer-switch-tabs');
    tabs.scrollBy({ left: Number(step.dataset.step) * tabs.clientWidth * 0.8, behavior: 'smooth' });
  });
  window.addEventListener('resize', later);
  new MutationObserver(later).observe(document.body, { childList: true, subtree: true });

  window.ffDashboard = { fit: fit };
  fit();
})();
