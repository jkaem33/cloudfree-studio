// Start, error and first-run page of the desktop shell.
// Every text comes from the shell (command `get_view`), in the current Studio language; this page
// has no dictionary of its own and loads nothing from the network.
(function () {
  'use strict';

  function invoke(cmd, args) {
    var internals = window.__TAURI_INTERNALS__;
    if (!internals || typeof internals.invoke !== 'function') {
      return Promise.reject(new Error('IPC not available'));
    }
    return internals.invoke(cmd, args || {});
  }

  var el = {
    title: document.getElementById('title'),
    detail: document.getElementById('detail'),
    progress: document.getElementById('progress'),
    retry: document.getElementById('retry'),
    choose: document.getElementById('choose'),
    openLog: document.getElementById('open-log'),
    logBox: document.getElementById('log-box'),
    logLabel: document.getElementById('log-label'),
    log: document.getElementById('log')
  };

  var lastKey = '';
  var lastState = '';

  function button(node, spec) {
    var show = !!(spec && spec.show);
    node.hidden = !show;
    if (spec && typeof spec.text === 'string') node.textContent = spec.text;
  }

  function render(view) {
    if (!view || typeof view !== 'object') return;
    var key = JSON.stringify(view);
    if (key === lastKey) return;
    lastKey = key;

    document.documentElement.lang = view.lang === 'de' ? 'de' : 'en';
    document.title = view.title ? view.title : 'Cloudfree Studio';
    el.title.textContent = view.title || 'Cloudfree Studio';
    el.detail.textContent = view.detail || '';
    el.progress.hidden = !view.busy;
    // No aria-busy here: it would hold back the role=status announcements in #detail.
    // The bar is decorative (aria-hidden); #detail says what is happening.

    var buttons = view.buttons || {};
    button(el.retry, buttons.retry);
    button(el.choose, buttons.choose);
    button(el.openLog, buttons.openLog);

    var hasLog = typeof view.log === 'string' && view.log.length > 0;
    el.logBox.hidden = !hasLog;
    el.logLabel.textContent = view.logLabel || '';
    el.log.textContent = hasLog ? view.log : '';

    // A new failure or question takes the focus, so screen readers announce it and Tab
    // continues with its buttons.
    if (view.state !== lastState) {
      lastState = view.state;
      if (view.state === 'failed' || view.state === 'choose') {
        el.title.focus();
      }
    }
  }

  function refresh() {
    return invoke('get_view').then(render, function () { /* keep what is shown */ });
  }

  // The shell calls this right after a state or language change; polling covers the rest.
  window.cfRefresh = refresh;

  el.retry.addEventListener('click', function () {
    invoke('retry').then(refresh, function () {});
  });
  el.choose.addEventListener('click', function () {
    invoke('choose_repo').then(refresh, function () {});
  });
  el.openLog.addEventListener('click', function () {
    invoke('open_log').catch(function () {});
  });

  refresh();
  window.setInterval(refresh, 700);
})();
