// Start, recovery and first-run page of the desktop shell.
// Every text comes from the shell (commands `get_view`, `run_diagnostics`), in the current Studio
// language; this page has no dictionary of its own and loads nothing from the network.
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
    diagnose: document.getElementById('diagnose'),
    copy: document.getElementById('copy'),
    logBox: document.getElementById('log-box'),
    logHeading: document.getElementById('log-heading'),
    log: document.getElementById('log'),
    diagBox: document.getElementById('diag-box'),
    diagHeading: document.getElementById('diag-heading'),
    diagSource: document.getElementById('diag-source'),
    diagList: document.getElementById('diag-list'),
    note: document.getElementById('note'),
    detailsBox: document.getElementById('details-box'),
    detailsLabel: document.getElementById('details-label'),
    details: document.getElementById('details')
  };

  var lastKey = '';
  var lastState = '';
  var texts = {};
  var diagnosing = false;

  function button(node, spec) {
    var show = !!(spec && spec.show);
    node.hidden = !show;
    if (spec && typeof spec.text === 'string') node.textContent = spec.text;
  }

  function setNote(text) {
    // Emptied first, so the same text is announced again by screen readers.
    el.note.textContent = '';
    if (text) {
      window.setTimeout(function () { el.note.textContent = text; }, 30);
    }
  }

  // Diagnostics and notes belong to one failure: a new state clears them.
  function clearRecovery() {
    el.diagBox.hidden = true;
    el.diagList.textContent = '';
    el.diagSource.textContent = '';
    el.detailsBox.hidden = true;
    el.details.value = '';
    setNote('');
  }

  function render(view) {
    if (!view || typeof view !== 'object') return;
    var key = JSON.stringify(view);
    if (key === lastKey) return;
    lastKey = key;

    texts = view.texts || {};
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
    button(el.diagnose, buttons.diagnose);
    button(el.copy, buttons.copy);
    el.diagnose.disabled = diagnosing;

    var tail = typeof view.log_tail === 'string' ? view.log_tail : (view.log || '');
    var failed = view.state === 'failed';
    var hasLog = tail.length > 0 || (failed && !!view.logEmpty);
    el.logBox.hidden = !hasLog;
    el.logHeading.textContent = view.logHeading || view.logLabel || '';
    el.log.setAttribute('aria-label', view.logLabel || '');
    el.log.textContent = tail.length > 0 ? tail : (view.logEmpty || '');
    el.diagHeading.textContent = texts.diagnosticsTitle || '';
    el.detailsLabel.textContent = texts.detailsLabel || '';

    // A new failure or question takes the focus, so screen readers announce it and Tab
    // continues with the log and the buttons.
    if (view.state !== lastState) {
      lastState = view.state;
      clearRecovery();
      if (failed || view.state === 'choose') {
        el.title.focus();
        el.log.scrollTop = el.log.scrollHeight;
      }
    }
  }

  function refresh() {
    return invoke('get_view').then(render, function () { /* keep what is shown */ });
  }

  function showReport(report) {
    el.diagList.textContent = '';
    el.diagSource.textContent = report.heading || '';
    (report.checks || []).forEach(function (check) {
      var li = document.createElement('li');
      li.className = check.ok ? 'ok' : 'problem';
      var mark = document.createElement('span');
      mark.className = 'mark-word';
      // The word says the result; the symbol and color only repeat it.
      mark.textContent = (check.ok ? '✓ ' : '✗ ') + (check.ok ? report.ok : report.problem);
      var text = document.createElement('span');
      text.textContent = check.detail ? check.label + ': ' + check.detail : check.label;
      li.appendChild(mark);
      li.appendChild(document.createTextNode(' '));
      li.appendChild(text);
      el.diagList.appendChild(li);
    });
    el.diagBox.hidden = false;
    setNote(report.summary || '');
  }

  function runDiagnostics() {
    if (diagnosing) return Promise.resolve();
    diagnosing = true;
    el.diagnose.disabled = true;
    setNote(texts.running || '');
    return invoke('run_diagnostics').then(function (report) {
      diagnosing = false;
      el.diagnose.disabled = false;
      if (report && typeof report === 'object') showReport(report);
    }, function () {
      diagnosing = false;
      el.diagnose.disabled = false;
      setNote('');
    });
  }

  function copyWithTextarea(text) {
    var area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(area);
    return ok;
  }

  function copyText(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      return navigator.clipboard.writeText(text).then(function () { return true; }, function () {
        return copyWithTextarea(text);
      });
    }
    return Promise.resolve(copyWithTextarea(text));
  }

  function copyDetails() {
    el.copy.disabled = true;
    invoke('copy_details').then(function (text) {
      return copyText(String(text)).then(function (ok) {
        el.copy.disabled = false;
        if (ok) {
          el.detailsBox.hidden = true;
          setNote(texts.copied || '');
        } else {
          // Copying is not allowed here: show the text so it can be selected by hand.
          el.details.value = String(text);
          el.detailsBox.hidden = false;
          setNote(texts.copyFailed || '');
          el.details.focus();
          el.details.select();
        }
      });
    }, function () {
      el.copy.disabled = false;
    });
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
    invoke('open_log_folder').catch(function () {});
  });
  el.diagnose.addEventListener('click', function () {
    runDiagnostics();
  });
  el.copy.addEventListener('click', copyDetails);

  // Return anywhere outside a button or text field means Try Again, like the default button in
  // the Mac app.
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    var tag = (e.target && e.target.tagName) || '';
    if (tag === 'BUTTON' || tag === 'TEXTAREA' || tag === 'INPUT') return;
    if (!el.retry.hidden) {
      e.preventDefault();
      el.retry.click();
    }
  });

  refresh();
  window.setInterval(refresh, 700);
})();
