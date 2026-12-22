'use strict';

// node clients/windows/tests/panel.cjs <generated-panel.html> [output-directory]
// Requires Playwright with Chromium, or CHROME_PATH pointing to a local browser.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');

// Model WebView2 messages in memory. Never contact a provider, use the system
// clipboard, or grant desktop access during a browser test.
function mockDesktop() {
  const state = {
    event: 'state',
    model: 'fake:demo',
    private: '',
    speak: false,
    shortcut: 'Ctrl+Space',
    providers: [
      { id: 'fake', label: 'Demo', models: ['demo'], needsKey: false },
      { id: 'openai', label: 'OpenAI', models: ['gpt-5'], needsKey: true },
      { id: 'ollama', label: 'Ollama', models: ['qwen2.5vl:7b'], needsKey: false },
    ],
  };
  window.requests = [];
  Object.defineProperty(navigator, 'clipboard', {
    value: { async writeText(text) { window.copied = text; } },
  });
  let dispatch;
  window.chrome.webview = {
    addEventListener(name, handler) {
      if (name === 'message') dispatch = (data) => handler({ data: structuredClone(data) });
    },
    postMessage(message) {
      window.requests.push(message);
      switch (message.type) {
        case 'ready':
          dispatch(state);
          break;
        case 'save':
          state.model = message.model;
          state.private = message.private;
          state.speak = message.speak;
          dispatch({ ...state, saved: true });
          break;
        case 'ask':
          dispatch({ event: 'accepted', text: message.text });
          dispatch({ event: 'say', text: 'I will click the center of the sample screen.' });
          dispatch({ event: 'line', text: 'Demo · click 640 360' });
          dispatch({ event: 'line', text: 'Done: demo' });
          dispatch({ event: 'idle' });
          break;
      }
    },
  };
}

async function checkPanel(page, file, output) {
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route(/^https?:/, (route) => {
    errors.push('Unexpected network request');
    return route.abort();
  });
  await page.addInitScript(mockDesktop);
  await page.goto(pathToFileURL(path.resolve(file)).href);
  await page.evaluate(() => document.fonts.ready);
  page.setDefaultTimeout(5000);
  const el = (selector) => page.locator(selector);
  const requests = (type) => page.evaluate((t) => window.requests.filter((r) => r.type === t), type);
  async function exportComponent(variant, selector) {
    if (!output) return;
    const markup = await el(selector).evaluate((node) => node.outerHTML);
    await fs.writeFile(path.join(output, variant + '.html'), markup);
  }
  async function checkView(name) {
    // Narrow settings can scroll vertically. Horizontal clipping is a regression.
    const widths = await page.evaluate(() =>
      [...document.querySelectorAll('body, main > section:not([hidden])')].map((node) => ({
        client: node.clientWidth, content: node.scrollWidth,
      })),
    );
    assert.equal(widths.length, 2, name + ' should have one active tab');
    for (const { client, content } of widths) {
      assert.ok(content <= client + 1, name + ' exceeds the available width');
    }
    assert.doesNotMatch(await el('body').innerText(), /\p{Script=Cyrillic}/u);
    if (output) await page.screenshot({ path: path.join(output, name + '.png') });
  }

  assert.equal(await el('html').getAttribute('lang'), 'en');
  assert.equal(await el('#language').count(), 0);
  assert.equal(await el('[data-mode="dry-run"]').getAttribute('aria-pressed'), 'true');
  await checkView('home');
  await exportComponent('buttons-send-message-v11', '.sl-component');

  const prompt = 'Click the center of the sample screen.';
  await el('#ask').fill(prompt);
  await el('[data-action]').click();
  await el('#messages .done').waitFor();
  assert.equal((await requests('ask')).length, 1);
  assert.equal(await el('#messages .ask').innerText(), prompt);
  assert.match(await el('#messages .info').innerText(), /click/i);
  assert.equal(await el('#ask').inputValue(), '');
  await checkView('result');
  await el('#historyBtn').click();
  assert.equal(await el('#transcript .ask').innerText(), prompt);
  await checkView('history');
  await exportComponent('copy', '#copyArea');
  await el('#copy-button').click();
  await page.waitForFunction((text) => window.copied?.includes(text), prompt);
  await el('#clear').click();
  assert.equal(await el('#transcript .entry').count(), 0);
  assert.ok(await el('#copyArea').isHidden());
  await el('#history .back').click();

  // Demo must route Drive selection to settings without posting a mode change.
  await el('[data-mode="drive"]').click();
  assert.ok(await el('#settings').isVisible());
  assert.deepEqual(await requests('mode'), []);
  await el('#vendor').selectOption('openai');
  await checkView('settings');
  await exportComponent('password-input', '#password-field');
  await exportComponent('sound-toggle', '#sound-toggle');
  const password = el('#demo-password');
  assert.equal(await password.getAttribute('type'), 'password');
  await password.fill('test-only');
  await el('.sl-field__reveal').click();
  assert.equal(await password.getAttribute('type'), 'text');
  await el('#vendor').selectOption('ollama');
  assert.equal(await password.inputValue(), '');
  assert.equal(await password.getAttribute('type'), 'password');
  assert.ok(await el('#api').isHidden());
  assert.equal(await el('#demo-sound').isChecked(), false);
  await el('.sl-toggle__label').click();
  assert.equal(await el('#demo-sound').isChecked(), true);
  await el('#save').click();
  const [saved] = await requests('save');
  assert.equal(saved.speak, true);
  assert.equal(saved.key, '');
  assert.equal(saved.model, 'ollama:qwen2.5vl:7b');
  await el('[data-mode="drive"]').click();
  assert.equal((await requests('mode')).at(-1).mode, 'drive');
  assert.equal(await el('[data-mode="drive"]').getAttribute('aria-pressed'), 'true');
  assert.match(await el('#hint').innerText(), /Esc/i);
  await checkView('drive');

  await page.setViewportSize({ width: 346, height: 432 });
  await checkView('narrow');
  await el('#settingsBtn').click();
  assert.equal(await el('#demo-sound').isChecked(), true);
  await el('#vendor').selectOption('openai');
  await checkView('narrow-settings');
  assert.deepEqual(errors, []);
}

async function main() {
  const [file, output] = process.argv.slice(2);
  if (!file) throw new Error('Provide the generated panel.html path and an optional output directory.');
  if (output) await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || undefined,
    headless: true,
    args: ['--disable-background-networking', '--no-first-run'],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 578, height: 670 }, reducedMotion: 'reduce' });
    await checkPanel(page, file, output);
    console.log('Windows desktop panel checks passed.');
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
