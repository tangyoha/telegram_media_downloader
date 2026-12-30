const path = require('node:path');
const { test, expect } = require('@playwright/test');
const { sample, samples } = require('./queue.cjs');

const origin = 'https://tmd.invalid';
const app = path.resolve(__dirname, '../../module/static/app');
const phone = { width: 390, height: 844 };

// These responses never come from a real instance. test.cjs covers the Flask contract.
const settings = {
  proxy: { scheme: 'direct', hostname: '', port: '', auth: false },
  appId: '42', hasApiHash: true, chats: [], dir: [], name: ['file_name'],
  types: ['photo', 'video', 'document'], formats: { video: 'all', document: 'all' },
  autoSchedule: true, prefetchLimit: 1, connectionLimit: 8, save: 'downloads', lang: 'EN', interval: '10',
};
const states = {
  connected: { phase: 'connected', account: { name: 'Demo' } },
  qr: { phase: 'qr', attempt: 'fixture', step: 1, token: 'not-a-real-login', expires: 60, serverTime: 0 },
  code: { phase: 'code', attempt: 'fixture', step: 2, channel: 'app', length: 5 },
  password: { phase: 'password', attempt: 'fixture', step: 3, error: 'wrong_password' },
};

async function open(page, hash, { lang = 'zh', state = 'connected', size } = {}) {
  if (size) await page.setViewportSize(size);
  await page.clock.setFixedTime(new Date('2025-01-01T12:00:00Z'));
  await page.addInitScript((code) => localStorage.setItem('tmd.web.lang', code), lang);
  const api = {
    session: { authenticated: !['locked', 'setup'].includes(state), setup: state === 'setup', csrf: 'fixture' },
    state: states[state],
    settings: { revision: 'one', settings },
    tasks: { jobs: sample, samples, paused: false },
  };
  await page.route('**/*', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin || url.search) throw Error('Unexpected visual test request');
    const file = url.pathname;
    if (req.method() === 'GET') {
      if (file === '/') return route.fulfill({ path: path.join(app, 'index.html') });
      if (file.startsWith('/assets/'))
        return route.fulfill({ path: path.join(app, file.slice('/assets/'.length)) });
      if (file.startsWith('/api/') && Object.hasOwn(api, file.slice(5)))
        return route.fulfill({ json: api[file.slice(5)] });
    }
    if (file === '/api/login' && req.method() === 'POST' && req.postDataJSON().action === 'cancel') {
      api.state = { phase: 'required' };
      return route.fulfill({ json: api.state });
    }
    throw Error('Unexpected visual test request ' + file);
  });
  await page.goto(origin + '/#' + hash);
  await expect(page.locator('html')).toHaveAttribute('lang', lang === 'zh' ? 'zh-CN' : lang);
}

async function capture(page, name, ready) {
  await expect(page.locator(ready).first()).toBeVisible();
  await page.mouse.move(1, 1);
  // Soft, so one run reports every changed picture and not only the first in each test.
  await expect.soft(page).toHaveScreenshot(name + '.png');
}

test('management lock and language menu', async ({ page }) => {
  await open(page, 'login', { state: 'locked', lang: 'en' });
  await capture(page, 'unlock', '.auth-unlock input:enabled');
  await page.locator('.language-switch .combo-open').click();
  await capture(page, 'language', '.choices [role=option]');
});

test('Windows first launch', async ({ page }) => {
  await open(page, 'login', { state: 'setup' });
  await capture(page, 'set-password', '.auth-create-password input:enabled');
});

test('Windows password help', async ({ page }) => {
  await open(page, 'login', { state: 'locked', size: phone });
  await page.locator('.password-help summary').click();
  await capture(page, 'password-help', '.password-help[open] code');
});

test('QR and proxy editor', async ({ page }) => {
  await open(page, 'login', { state: 'qr' });
  await capture(page, 'qr', '.qr-code svg');
  await page.locator('.proxy-link').click();
  await capture(page, 'proxy', 'dialog[open] .combo-open');
});

test('switch from QR to phone', async ({ page }) => {
  await open(page, 'login', { state: 'qr', lang: 'en', size: phone });
  await page.locator('.auth-qr .auth-switch').click();
  await capture(page, 'phone', '.auth-phone input');
});

for (const [state, lang] of [['code', 'uk'], ['password', 'ru']]) {
  test('mobile ' + state, async ({ page }) => {
    await open(page, 'login', { state, lang, size: phone });
    await capture(page, state, '.auth-' + state + ' input');
  });
}

test('desktop queue and create dialog', async ({ page }) => {
  await open(page, 'tasks/all');
  await capture(page, 'queue', '.speed-block .wave');
  await page.locator('.create-button').click();
  await capture(page, 'create', 'dialog[open] .modal-content');
  await page.getByRole('button', { name: '下载过滤器', exact: true }).click();
  await page.getByRole('dialog').last().getByRole('button', { name: '常用模板' }).click();
  await page.getByRole('button', { name: /图片和视频/ }).click();
  await capture(page, 'download-filter', '.df-dialog .df-add');
});

for (const width of [1440, 880, 879, 390]) {
  test('file details at ' + width, async ({ page }) => {
    const size = { width, height: width === 390 ? 844 : width === 1440 ? 900 : 600 };
    await open(page, 'tasks/all', { lang: width === 1440 ? 'en' : 'zh', size });
    await page.locator('[data-row-id="iso"] .transfer-body').click();
    await capture(page, 'detail-' + width, (width >= 880 ? '.inspector' : '.job-sheet') + ' .details');
  });
}

test('settings on desktop and mobile', async ({ page }) => {
  await open(page, 'settings/download');
  await capture(page, 'settings', '.settings-main .types-grid');
  await page.setViewportSize(phone);
  await capture(page, 'settings-mobile', '.settings-main .types-grid');
});

test('pointer feedback, focus return and reduced motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await open(page, 'tasks/all');
  const create = page.locator('.create-button');
  await expect(create).toBeEnabled();
  await create.hover();
  await page.mouse.down();
  await expect(create).toHaveCSS('transform', 'matrix(0.97, 0, 0, 0.97, 0, 0)');
  await page.mouse.up();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(create).toBeFocused();
  // Only Tab draws the focus ring. A click followed by Escape must not.
  await expect(create).toHaveCSS('outline-style', 'none');
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  await expect(create).toBeFocused();
  await expect(create).toHaveCSS('outline-style', 'solid');
  await expect(create).toHaveCSS('transition-duration', '0s');

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await create.hover();
  await page.mouse.down();
  await expect(create).toHaveCSS('transform', 'none');
  await expect(create).toHaveCSS('opacity', '0.75');
  await page.mouse.up();
});
