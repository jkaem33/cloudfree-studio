// One dialog of the mode supervisor. The shell (`src-tauri/src/dialog.rs`) decides what it says and what counts as an
// answer; this page draws it and hands the answer over. It has no texts of its own, stores nothing and loads nothing
// from the network. A passphrase goes from the field into one `dialog_answer` call, and the field is emptied.
(function () {
  'use strict';

  function invoke(cmd, args) {
    var internals = window.__TAURI_INTERNALS__;
    if (!internals || typeof internals.invoke !== 'function') {
      return Promise.reject(new Error('IPC not available'));
    }
    return internals.invoke(cmd, args || {});
  }

  function byId(id) { return document.getElementById(id); }

  function make(tag, props) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (key) { node[key] = props[key]; });
    return node;
  }

  var form = byId('form');
  var fields = byId('fields');
  var actions = byId('actions');
  var title = byId('title');
  var detail = byId('detail');
  var live = byId('live');
  var view = null;
  var primary = null;
  var sent = false;
  var answer = null; // what the default button hands over, or null while there is nothing to hand over

  function announce(text) {
    live.textContent = '';
    window.setTimeout(function () { live.textContent = text; }, 30);
  }

  function setBusy(busy) {
    sent = busy;
    Array.prototype.forEach.call(form.querySelectorAll('button, input'), function (node) { node.disabled = busy; });
  }

  function send(value) {
    if (sent) return;
    setBusy(true);
    Array.prototype.forEach.call(form.querySelectorAll('input[type="password"]'), function (node) { node.value = ''; });
    invoke('dialog_answer', { answer: value }).catch(function () {
      setBusy(false); // the shell refused it: the dialog stays open
      update();
    });
  }

  function cancel() {
    if (sent || !view || !view.cancel) return;
    setBusy(true);
    invoke('dialog_cancel').catch(function () { setBusy(false); update(); });
  }

  function pick() {
    if (!sent) invoke('dialog_pick').catch(function () {});
  }

  // Whether the default button can be used; replaced by the kinds with fields.
  var update = function () {};

  function field(id, label) {
    var input = make('input', { type: 'password', id: id, autocomplete: 'off', spellcheck: false });
    input.setAttribute('autocapitalize', 'off');
    input.setAttribute('autocorrect', 'off');
    fields.appendChild(make('label', { htmlFor: id, textContent: label }));
    fields.appendChild(input);
    return input;
  }

  function unlock(spec) {
    var input = field('passphrase', spec.label);
    if (spec.wrong) {
      input.setAttribute('aria-invalid', 'true');
      input.setAttribute('aria-describedby', 'detail');
    }
    answer = function () { return input.value; };
    update = function () { primary.disabled = !input.value; };
    input.addEventListener('input', update);
    return input;
  }

  function create(spec) {
    var first = field('passphrase', spec.label);
    var second = field('repeat', spec.repeat);
    var hint = make('p', { id: 'hint', className: 'hint' });
    var last = '';
    fields.appendChild(hint);
    first.setAttribute('aria-describedby', 'hint');
    second.setAttribute('aria-describedby', 'hint');
    answer = function () { return first.value; };
    update = function () {
      // Characters, not UTF-16 units, as the shell counts them
      var count = Array.from(first.value).length;
      var state = count < spec.shortest ? 'short'
        : !second.value ? 'again'
        : first.value !== second.value ? 'mismatch' : 'ready';
      hint.textContent = spec[state].replace('{count}', String(count));
      hint.classList.toggle('ready', state === 'ready');
      primary.disabled = state !== 'ready';
      if (last && state !== last) announce(hint.textContent);
      last = state;
    };
    first.addEventListener('input', update);
    second.addEventListener('input', update);
    return first;
  }

  function wait(spec) {
    var end = Date.now() + spec.seconds * 1000;
    var timer = 0;
    var over = false;
    detail.setAttribute('role', 'timer');
    update = function () {
      var left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
      primary.disabled = left > 0;
      if (left > 0) {
        var rest = String(left % 60);
        detail.textContent = spec.left.replace('{time}', Math.floor(left / 60) + ':' + (rest.length < 2 ? '0' : '') + rest);
      } else if (!over) {
        over = true;
        window.clearInterval(timer);
        detail.textContent = spec.over;
        announce(spec.over);
        primary.focus();
      }
    };
    timer = window.setInterval(function () { if (!sent) update(); }, 250);
    return title; // the default button is off, and Return on the other one would quit
  }

  function choose(spec) {
    var group = make('fieldset');
    var checked = null;
    group.appendChild(make('legend', { textContent: spec.label }));
    spec.options.forEach(function (option, index) {
      var label = make('label', { className: 'option' });
      var input = make('input', { type: 'radio', name: 'mode', value: option.value, checked: index === 0 });
      if (index === 0) checked = input;
      label.appendChild(input);
      label.appendChild(make('span', { textContent: option.text }));
      group.appendChild(label);
    });
    fields.appendChild(group);
    answer = function () {
      var on = group.querySelector('input:checked');
      return on ? on.value : '';
    };
    return checked;
  }

  function addButtons() {
    if (view.cancel) {
      var quit = make('button', { type: 'button', textContent: view.cancel });
      quit.addEventListener('click', cancel);
      actions.appendChild(quit);
    }
    // The default button stands last, at the right.
    view.buttons.slice(1).forEach(function (spec) {
      var button = make('button', { type: 'button', textContent: spec.text });
      button.addEventListener('click', function () { send(spec.value); });
      actions.appendChild(button);
    });
    primary = make('button', { type: 'submit', className: 'primary', textContent: view.buttons[0].text });
    actions.appendChild(primary);
  }

  function render(data) {
    view = data;
    document.documentElement.lang = view.lang === 'de' ? 'de' : 'en';
    title.textContent = view.title;
    detail.textContent = view.detail;
    if (view.tone === 'warning' || view.tone === 'error') {
      var badge = byId('badge');
      badge.className = 'badge ' + view.tone;
      badge.textContent = '!';
      badge.hidden = false;
      byId('dialog').setAttribute('role', 'alertdialog');
    }
    addButtons();
    var kinds = { unlock: unlock, create: create, wait: wait, choose: choose };
    var spec = view.form || {};
    var focus = null;
    if (kinds[spec.type]) focus = kinds[spec.type](spec);
    fields.hidden = !fields.hasChildNodes();
    update();
    (focus || primary).focus();
    // The window is still hidden, so no frame is drawn; reading the height makes the layout final.
    invoke('dialog_ready', { height: Math.ceil(byId('dialog').getBoundingClientRect().height) }).catch(function () {});
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (!view || sent || primary.disabled) return;
    if (view.form && view.form.type === 'pick') return pick();
    var value = answer ? answer() : view.buttons[0].value;
    if (value) send(value);
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !e.isComposing) {
      e.preventDefault();
      cancel();
    }
  });

  invoke('dialog_view').then(render, function () { /* the shell shows the window after a while; it can be closed */ });
})();
