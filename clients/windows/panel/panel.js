(() => {
  'use strict';
  const $ = (s) => document.querySelector(s),
    all = (s) => [...document.querySelectorAll(s)];
  const host = window.chrome?.webview,
    post = (type, data = {}) => host?.postMessage({ type, ...data });
  let state,
    mode = 'dry-run',
    busy = false,
    acceptance = null,
    savedSound = false;
  let entries = [],
    clicked = false,
    done = false,
    recording = false;
  const demo = () => state?.model === 'fake:demo';
  const provider = () => state.providers.find((p) => p.id === $('#vendor').value);
  const visibleTab = () => $('main > section:not([hidden])').id;
  const status = (text) => ($('#status').textContent = text);
  const password = MattePasswordInput.mount($('#password-field'));
  const voice = MatteToggle.mount($('#sound-toggle'), {
    onChange(value) {
      savedSound = value;
    },
  });
  MatteCopy.mount($('#copy-button'), {
    getText: () => entries.map((x) => x.text).join('\n'),
    feedback: $('.copy-feedback'),
    writeText: async (text) => {
      if (navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(text);
          return;
        } catch {
          /* WebView2 can deny the asynchronous API. */
        }
      }
      // NavigateToString uses about:blank. Only a user click can reach this fallback.
      const area = document.createElement('textarea');
      area.value = text;
      area.style.cssText = 'position:fixed;left:-5000px';
      document.body.append(area);
      try {
        area.select();
        if (!document.execCommand('copy')) throw Error('Copy failed');
      } finally {
        area.remove();
        $('#copy-button').focus();
      }
    },
  });
  const send = SLComponent.mount($('.sl-component'), {
    onSend: ({ signal }) =>
      new Promise((resolve, reject) => {
        const text = $('#ask').value.trim();
        if (!state || busy || acceptance || !text || !host) {
          reject(Error('Not ready'));
          return;
        }
        acceptance = { resolve, reject };
        refresh();
        signal.addEventListener(
          'abort',
          () => {
            if (acceptance) post('stop');
            acceptance = null;
            refresh();
          },
          { once: true },
        );
        post('ask', { text });
      }),
  });
  function renderSettings() {
    $('#subtitle').textContent = demo()
      ? 'Try a sample task without sharing your screen.'
      : state.private
        ? 'Sharing only ' + state.private
        : 'Enter a task and choose how to run it.';
    $('#ask').placeholder = demo() ? 'Type anything to start the demo…' : 'Describe a task…';
    $('#ask').setAttribute('aria-label', 'Task');
    $('#model').textContent = demo() ? 'Offline demo' : state.model.split(':').slice(1).join(':');
    $('#modelBtn').title = state.model;
    $('.sl-toggle__title').textContent = 'Speak replies';
    const toggle = $('.sl-toggle__input');
    toggle.dataset.on = 'Windows voice';
    toggle.dataset.off = 'Off';
    voice.setChecked(savedSound);
    $('.sl-field__label').textContent = 'API key';
    $('#scope').textContent = 'Leave this blank to share your main display. Background uses one app.';
    $('#hotkey').textContent = state.shortcut
      ? 'Hold ' + state.shortcut + ' to talk. Press Esc twice to stop.'
      : 'Voice shortcut unavailable.';
    $('#demo-sound').setAttribute('aria-label', $('.sl-toggle__title').textContent);
    updateFormInfo();
    refresh();
  }
  function updateFormInfo() {
    const p = provider();
    if (!p) return;
    $('#api').hidden = !p.needsKey;
    $('#modelField').hidden = p.id === 'fake';
    $('#password-help').textContent =
      state.key && state.model.startsWith(p.id + ':')
        ? 'Saved in Windows. Leave blank to keep your key.'
        : 'Keys are stored in Windows Credential Manager.';
    $('#privacy').textContent =
      p.id === 'fake'
        ? 'Offline demo runs one scripted task on a sample frame. No key required.'
        : p.needsKey
          ? 'Freefall asks before sharing images and text with ' + p.label + '.'
          : 'Start a local server with a vision model.';
  }
  function fillProvider(useSaved) {
    const p = provider();
    password.setVisible(false);
    $('#demo-password').value = '';
    $('#modelId').value = useSaved ? state.model.slice(p.id.length + 1) : p.models[0];
    $('#models').replaceChildren(...p.models.map((x) => new Option(x, x)));
    $('#error').textContent = '';
    updateFormInfo();
  }
  function settings() {
    if (!state || busy) return;
    $('#vendor').replaceChildren(...state.providers.map((p) => new Option(p.label, p.id)));
    $('#vendor').value = state.model.split(':')[0];
    $('#private').value = state.private;
    savedSound = state.speak;
    voice.setChecked(savedSound);
    fillProvider(true);
    tab('settings');
  }
  function entry({ role, text }) {
    const p = document.createElement('p');
    p.className = 'entry ' + role;
    p.textContent = text;
    return p;
  }
  function append(role, text) {
    if (!text) return;
    entries.push({ role, text });
    if (entries.length > 240) entries.shift();
    const log = $('#messages');
    log.hidden = false;
    $('.hero').hidden = true;
    log.append(entry({ role, text }));
    if (log.childElementCount > 80) log.firstElementChild.remove();
    log.scrollTop = log.scrollHeight;
    if (visibleTab() === 'history') renderHistory();
  }
  function renderHistory() {
    $('#transcript').replaceChildren(...entries.map(entry));
    if (!entries.length) $('#transcript').textContent = 'Your requests and replies will appear here.';
    $('#copyArea').hidden = !entries.length;
    $('#clear').disabled = !entries.length || busy;
  }
  function tab(id) {
    if (id !== 'settings') {
      $('#demo-password').value = '';
      password.setVisible(false);
    }
    for (const s of all('main > section')) s.hidden = s.id !== id;
    if (id === 'history') renderHistory();
    if (id === 'home') {
      $('#messages').scrollTop = $('#messages').scrollHeight;
      if (!busy) $('#ask').focus();
    }
  }
  function refresh() {
    if (!state) return;
    const locked = busy || !!acceptance;
    $('#historyBtn').disabled = locked;
    $('#settingsBtn').disabled = locked;
    $('#modelBtn').disabled = locked;
    $('#ask').disabled = locked;
    $('#stop').hidden = !busy;
    $('.sl-component').hidden = busy;
    $('[data-action]').disabled = !$('#ask').value.trim() || locked;
    $('#talk').hidden = busy && !recording;
    $('#talk').classList.toggle('recording', recording);
    $('#talk').title = recording ? 'Send recording' : 'Voice request';
    $('#talk').setAttribute('aria-label', $('#talk').title);
    for (const b of all('[data-mode]')) {
      b.setAttribute('aria-pressed', String(mode === b.dataset.mode));
      b.disabled = locked;
    }
    const hints = {
      'dry-run': 'Preview the steps without clicking or typing.',
      guide: 'Points out the next step. You stay in control.',
      background: 'Acts in one application without moving the pointer.',
      drive: 'Controls your mouse and keyboard with permission. Double Esc to stop.',
    };
    $('#hint').textContent = busy ? 'Click Stop or press Esc twice.' : hints[mode];
    $('#clear').disabled = locked || !entries.length;
  }
  function helpVoice() {
    settings();
    $('#error').textContent = 'Choose OpenAI, Gemini or DeepSeek for voice input.';
  }
  function line(text) {
    if (demo() && /^Demo · click /.test(text)) clicked = true;
    if (text.startsWith('Done: ')) done = true;
    if (demo() && /^Demo · (say |done )/.test(text)) return;
    if (text.startsWith('Demo · ')) {
      const cmd = text.slice(7);
      const steps = {
        'move 640 360': 'Move the pointer to (640, 360)',
        'click 640 360': 'Click at (640, 360)',
        'type "hello from Freefall"': 'Type “hello from Freefall”',
      };
      return append('info', steps[cmd] || cmd);
    }
    if (text.startsWith('Done: ')) return append('done', demo() ? 'Done. Your apps stayed untouched.' : text);
    if (text.startsWith('Stopped')) return append('info', text);
    append('err', text);
  }
  function receive({ data: d }) {
    switch (d.event) {
      case 'state':
        state = d;
        mode = 'dry-run';
        savedSound = d.speak;
        $('#save').disabled = false;
        $('#vendor').replaceChildren(...state.providers.map((p) => new Option(p.label, p.id)));
        $('#vendor').value = d.model.split(':')[0];
        renderSettings();
        tab('home');
        status(d.saved ? 'Settings saved' : '');
        if (d.smoke) {
          $('#ask').value = 'Demo request';
          refresh();
          send.start();
        }
        break;
      case 'refused':
        $('#save').disabled = false;
        if (acceptance) {
          acceptance.reject(new DOMException('Canceled', 'AbortError'));
          acceptance = null;
        }
        const error = d.text;
        if (visibleTab() === 'settings') $('#error').textContent = error;
        else status(error || 'Canceled');
        refresh();
        break;
      case 'accepted':
        acceptance?.resolve();
        acceptance = null;
        busy = true;
        done = clicked = false;
        $('#ask').value = '';
        append('ask', d.text);
        status('Starting…');
        refresh();
        break;
      case 'status':
        recording = false;
        status(
          {
            'Starting the brain': 'Starting…',
            'Demo · offline': 'Offline demo',
            Transcribing: 'Transcribing…',
            Thinking: 'Thinking…',
          }[d.text] || d.text,
        );
        refresh();
        break;
      case 'line':
        line(d.text);
        break;
      case 'say':
        append('answer', demo() ? 'I’ll move the pointer, click and type on a sample screen.' : d.text);
        break;
      case 'voiceHelp':
        helpVoice();
        break;
      case 'listening':
        busy = recording = true;
        tab('home');
        append('ask', 'Voice request');
        status('Recording. Press the microphone to send.');
        refresh();
        break;
      case 'idle':
        busy = recording = false;
        status('');
        refresh();
        send.reset();
        if (visibleTab() === 'home') $('#ask').focus();
        if (state.smoke) post('smokeDone', { ok: clicked && done });
        break;
    }
  }
  $('#vendor').onchange = () => fillProvider(false);
  $('#modelBtn').onclick = $('#settingsBtn').onclick = settings;
  $('#talk').onclick = () => {
    if (!['openai', 'gemini', 'deepseek'].includes(state?.model.split(':')[0])) return helpVoice();
    post('talk');
  };
  $('#historyBtn').onclick = () => tab(visibleTab() === 'history' ? 'home' : 'history');
  for (const b of all('.back')) b.onclick = () => tab('home');
  $('#clear').onclick = () => {
    if (busy) return;
    entries = [];
    $('#messages').replaceChildren();
    $('.hero').hidden = false;
    $('#messages').hidden = true;
    renderHistory();
  };
  $('#save').onclick = () => {
    const p = provider(),
      model = $('#modelId').value.trim();
    if (!p || !model) {
      $('#error').textContent = 'Enter a model ID.';
      return;
    }
    $('#save').disabled = true;
    post('save', {
      model: p.id + ':' + model,
      private: $('#private').value.trim(),
      key: p.needsKey ? $('#demo-password').value : '',
      speak: savedSound,
    });
    $('#demo-password').value = '';
    password.setVisible(false);
  };
  $('#quit').onclick = () => post('quit');
  $('#stop').onclick = () => post('stop');
  $('#ask').oninput = () => {
    if (!busy) status('');
    refresh();
  };
  $('#ask').onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      if ($('#ask').value.trim() && !busy && !acceptance) send.start();
    }
  };
  for (const b of all('[data-mode]'))
    b.onclick = () => {
      if (demo() && b.dataset.mode !== 'dry-run') {
        settings();
        $('#error').textContent = 'Select a model to use this mode.';
        return;
      }
      mode = b.dataset.mode;
      post('mode', { mode });
      refresh();
    };
  let escapeTime = -Infinity;
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || e.repeat) return;
    if (visibleTab() !== 'home') tab('home');
    const now = performance.now();
    if (busy && now - escapeTime < 1000) post('stop');
    escapeTime = now;
  });
  if (host) {
    host.addEventListener('message', receive);
    post('ready');
  } else {
    $('#headline').textContent = 'Freefall';
    status('Launch freefall-app.exe');
    all('button,textarea').forEach((b) => (b.disabled = true));
  }
})();
