// Enterprise, every frame, before any script of the page: copying, cutting, dragging, dropping, printing, sharing and
// the context menu are off, and a short text at the top of the window says why nothing happened. The counterpart of
// mac-app/Sources/BlockedHint.swift. The app wraps this function in a call with the texts:
// { en: { copy: "...", ... }, de: { ... } }.
// It also tells the app how long nobody has used the page (`watch_idle` in shell.rs).
(function (texts) {
  'use strict';
  var REPEAT = 10000; // ms: the same text comes back after ten seconds at the earliest
  var SHOWN = 6000; // ms
  var shown = {};
  var box = null;
  var timer = 0;

  function top() {
    // The pages of Studio have no frames of another origin; one that has shows its hints itself.
    try { return window.top.document ? window.top : window; } catch (e) { return window; }
  }

  function dark() {
    var set = document.documentElement.getAttribute('data-theme');
    return set ? set === 'dark' : false; // the pages of the app are light unless Studio says otherwise
  }

  function hide() {
    window.clearTimeout(timer);
    if (box) box.style.display = 'none';
  }

  // Set through the style object: it needs no inline style in the markup and works under any CSP.
  function show(text) {
    var now = Date.now();
    if (!text || !document.body || now - (shown[text] || -REPEAT) < REPEAT) return;
    shown[text] = now;
    if (!box || !box.isConnected) {
      box = document.createElement('div');
      box.setAttribute('role', 'status');
      box.setAttribute('aria-live', 'assertive');
      document.body.appendChild(box);
    }
    var night = dark();
    var style = {
      display: 'block', position: 'fixed', top: '16px', left: '50%', transform: 'translateX(-50%)',
      boxSizing: 'border-box', width: 'max-content', maxWidth: 'min(460px, calc(100vw - 32px))',
      margin: '0', padding: '10px 16px', borderRadius: '8px', textAlign: 'center',
      font: '14px/1.45 system-ui, "Segoe UI", sans-serif', overflowWrap: 'anywhere',
      color: night ? '#ffffff' : '#1c1c1e', background: night ? '#222327' : '#ffffff',
      border: '1px solid ' + (night ? '#9699a4' : '#7c7c7c'), boxShadow: '0 8px 24px rgba(0, 0, 0, 0.18)',
      pointerEvents: 'none', zIndex: '2147483647'
    };
    Object.keys(style).forEach(function (key) { box.style[key] = style[key]; });
    // Filled a moment later: screen readers announce a change of a region they know.
    box.textContent = '';
    window.setTimeout(function () { box.textContent = text; }, 30);
    window.clearTimeout(timer);
    timer = window.setTimeout(hide, SHOWN);
  }

  function blocked(name) {
    var lang = document.documentElement.lang === 'de' ? 'de' : 'en';
    var target = top();
    var hint = target.__cfHint || show;
    hint(texts[lang][name] || '');
  }

  // The app shows its own short texts the same way, for example where a download went.
  Object.defineProperty(window, '__cfHint', { value: show });

  ['copy', 'cut', 'drop', 'dragover', 'dragstart', 'contextmenu'].forEach(function (name) {
    window.addEventListener(name, function (e) {
      e.stopImmediatePropagation();
      e.preventDefault();
      if (e.isTrusted && name !== 'dragover') blocked(name === 'cut' ? 'copy' : name);
    }, true);
  });

  window.addEventListener('keydown', function (e) {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || String(e.key).toLowerCase() !== 'p') return;
    e.stopImmediatePropagation();
    e.preventDefault();
    blocked('print');
  }, true);
  window.print = function () { blocked('print'); };

  // Seconds since the last input of a person in this page, or null if there was none yet: loading a page is no input.
  // The same events as web/src/components/IdleLock.tsx, which counts down first; this also works in the app's own
  // pages. Only the page at the top counts. A preview of Studio is a frame without scripts of any kind, so nothing in
  // here sees the input inside it, except the moment the focus goes into the frame. navigator.userActivation would
  // show clicks in there, but WebKitGTK also sets it for scripts that the app runs, and those must not count.
  if (window === window.top) {
    var last = null;
    var spot = null;
    var used = function () { last = Date.now(); };
    ['pointermove', 'pointerdown', 'keydown', 'wheel', 'touchstart'].forEach(function (name) {
      window.addEventListener(name, function (e) {
        if (!e.isTrusted) return;
        if (name === 'pointermove') {
          // A web view also reports a move when the page changes below a pointer that stands still.
          var before = spot;
          spot = e.screenX + ',' + e.screenY;
          if (before === null || before === spot) return;
        }
        used();
      }, { capture: true, passive: true });
    });
    window.addEventListener('blur', function (e) {
      if (!e.isTrusted) return;
      window.setTimeout(function () {
        if (document.activeElement && document.activeElement.tagName === 'IFRAME') used();
      }, 0);
    });
    Object.defineProperty(window, '__cfIdle', {
      // A clock that was set back gives 0, never a negative number.
      value: function () { return last === null ? null : Math.max(0, (Date.now() - last) / 1000); }
    });
  }

  ['share', 'canShare', 'clipboard'].forEach(function (name) {
    try { Object.defineProperty(navigator, name, { value: undefined }); } catch (e) { /* not there */ }
  });
})
