const assert = require('node:assert/strict');
const en = require('./src/locales/en.json');
const ru = require('./src/locales/ru.json');
const uk = require('./src/locales/uk.json');
const zh = require('./src/locales/zh.json');

const stored = 'tmd.web.lang';
const ready = (tab, locale) =>
  tab.waitForFunction((expected) => document.documentElement.lang === expected, locale);
async function select(tab, code, expected = code === 'auto' ? 'zh-CN' : code) {
  await tab.locator('.language-switch .combo-open').click();
  const option =
    code === 'auto'
      ? tab.locator('.choices .choice').first()
      : tab.locator('.choices .choice[lang="' + code + '"]');
  await option.click();
  await ready(tab, expected);
  await tab.locator('.choices').waitFor({ state: 'hidden' });
  await tab.mouse.move(1, 1);
}

// A browser preference must not start a login or turn into a server setting.
module.exports = ({ page, context, url, read, snap, title, text, field }) => {
  let requests = 0;
  context.on('request', (req) => {
    if (req.method() === 'POST' || req.url().endsWith('/api/settings')) requests++;
  });
  async function inspect(fn) {
    const before = { requests, config: read(), url: page.url() };
    await fn();
    await select(page, 'auto');
    assert.equal(await page.evaluate((key) => localStorage.getItem(key), stored), null);
    assert.deepEqual({ requests, config: read(), url: page.url() }, before);
  }
  // The settings window covers the language menu. Change the preference from a second tab.
  async function behind(fn) {
    const other = await context.newPage();
    other.setDefaultTimeout(6000);
    try {
      await other.goto(url);
      // The unlock page shows first and has a language menu too. Wait for the page that replaces it.
      await other.getByRole('button', { name: zh['nav.settings'], exact: true }).waitFor();
      const before = { requests, config: read(), url: page.url() };
      await fn(async (code) => {
        await select(other, code);
        await ready(page, code);
      });
      await select(other, 'auto');
      await ready(page, 'zh-CN');
      assert.deepEqual({ requests, config: read(), url: page.url() }, before);
    } finally {
      await other.close();
    }
  }
  return {
    select: (code) => select(page, code),
    async defaults() {
      const tab = await context.newPage();
      tab.setDefaultTimeout(6000);
      try {
        await tab.addInitScript((key) => {
          if (window.name === 'blocked') {
            Object.defineProperty(window, 'localStorage', {
              get() {
                throw new Error('unavailable');
              },
            });
          } else {
            localStorage.setItem(key, 'constructor');
          }
          Object.defineProperty(navigator, 'languages', { configurable: true, value: ['fr', 'uk-UA'] });
        }, stored);
        await tab.goto(url);
        await tab.getByRole('heading', { name: uk['unlock.title'] }).waitFor();
        await ready(tab, 'uk');
        const change = async (languages, expected, fallback = 'de-DE') => {
          await tab.evaluate(
            ([value, fallback]) => {
              Object.defineProperty(navigator, 'languages', { configurable: true, value });
              Object.defineProperty(navigator, 'language', { configurable: true, value: fallback });
              window.dispatchEvent(new Event('languagechange'));
            },
            [languages, fallback],
          );
          await ready(tab, expected);
        };
        await change(['ja-JP'], 'en', 'zh-CN');
        await change([], 'ru', 'ru-RU');
        await select(tab, 'zh-CN');
        assert.equal(await tab.evaluate((key) => localStorage.getItem(key), stored), 'zh');
        await change(['en-US'], 'zh-CN');
        await select(tab, 'auto', 'en');
        await change(['UA'], 'uk');
        await change(['zh-Hant-TW'], 'zh-CN');
        await change(['ru-RU', 'en-US'], 'ru');
        await tab.evaluate(() => {
          window.name = 'blocked';
        });
        await tab.reload();
        await tab.getByText(uk['unlock.title']).waitFor();
        await select(tab, 'en');
        await tab.getByText(en['unlock.title']).waitFor();
        await select(tab, 'auto', 'uk');
        assert.equal(
          await tab.evaluate(() => {
            try {
              return !!window.localStorage;
            } catch {
              return false;
            }
          }),
          false,
        );
      } finally {
        await tab.close();
      }
    },
    async unlock() {
      await select(page, 'en');
      await text(en['error.wrong_secret']);
      await title(en['unlock.title']);
      assert.ok((await page.title()).startsWith(en['nav.console']));
      assert.equal(await page.evaluate((key) => localStorage.getItem(key), stored), 'en');
      await page.reload();
      await title(en['unlock.title']);
      await field(en['unlock.password']).fill('no-submit');
      await page.locator('.language-switch .combo-open').focus();
      await page.keyboard.press('Enter');
      await page.getByRole('option', { name: 'English', selected: true }).waitFor();
      await snap('01b-language-menu');
      await page.keyboard.press('End');
      await page.keyboard.press('Enter');
      await ready(page, 'uk');
      assert.equal(await field(uk['unlock.password']).inputValue(), 'no-submit');
      await select(page, 'auto');
      await title(zh['unlock.title']);
    },
    async confirmation() {
      const dialog = page.getByRole('dialog');
      const other = await context.newPage();
      try {
        await other.goto(url);
        await other.locator('.task-tabs').waitFor();
        const before = requests;
        await select(other, 'en');
        await dialog
          .getByRole('heading', { name: en['details.confirmStopListener'], exact: true })
          .waitFor();
        await dialog.getByRole('button', { name: en['details.stopListener'], exact: true }).waitFor();
        await text(en['details.keepSent']);
        await snap('13b-confirm-en');
        await select(other, 'auto');
        await dialog.getByRole('heading', { name: zh['details.confirmStopListener'] }).waitFor();
        assert.equal(requests, before);
      } finally {
        await other.close();
      }
    },
    paused: () =>
      inspect(async () => {
        await select(page, 'en');
        await page.getByRole('button', { name: en['nav.resume'] }).waitFor();
        await page
          .locator('.notice.shown [role="status"]')
          .filter({ hasText: 'Paused · Downloads · MiniOS' })
          .waitFor();
      }),
    async legacyLimits() {
      await page.route(
        '**/api/settings',
        async (route) => {
          const response = await route.fetch();
          const json = await response.json();
          delete json.settings.prefetchLimit;
          delete json.settings.connectionLimit;
          await route.fulfill({ response, json });
        },
        { times: 1 },
      );
      await page.getByRole('button', { name: zh['nav.settings'], exact: true }).click();
      await page.getByRole('button', { name: zh['page.download'], exact: true }).click();
      await title(zh['page.download']);
      await behind(async (change) => {
        await change('en');
        await text(en['download.limitFallback']);
      });
      await page.getByRole('button', { name: zh['common.close'], exact: true }).click();
      await title(zh['tasks.title']);
    },
    async proxy() {
      // An open modal blocks its own header. Change the preference from a second tab.
      const other = await context.newPage();
      other.setDefaultTimeout(6000);
      try {
        await other.goto(url);
        await other.getByRole('heading', { name: zh['login.setup'] }).waitFor();
        const before = requests;
        await select(other, 'en');
        await ready(page, 'en');
        await page.getByRole('dialog', { name: en['proxy.title'] }).waitFor();
        assert.equal(await field(en['proxy.port']).inputValue(), '12345');
        await snap('03b-proxy-en');
        await select(other, 'auto');
        await ready(page, 'zh-CN');
        assert.equal(requests, before);
      } finally {
        await other.close();
      }
    },
    // Local files always stay after an upload, so there is a sentence and no switch.
    forwarding: () =>
      behind(async (change) => {
        for (const [code, messages] of Object.entries({ en, ru, uk, 'zh-CN': zh })) {
          await change(code);
          const section = page.locator('.settings-section').filter({ hasText: messages['bot.kept'] });
          await section.waitFor();
          assert.equal(await section.getByRole('switch').count(), 0);
        }
      }),
    draft: () =>
      behind(async (change) => {
        await change('en');
        await text(en['account.messageHint']);
        await text(en['prefs.changes'].replace('{n}', '2'));
        assert.equal(await field('API ID').inputValue(), '42');
        assert.equal(await field('API Hash').inputValue(), 'a'.repeat(32));
        await change('ru');
        await text(ru['prefs.changes'].replace('{n}', '2'));
      }),
    qr: (other) =>
      inspect(async () => {
        const svg = page.locator('.qr-code svg[aria-label]');
        const before = await svg.locator('path').last().getAttribute('d');
        await select(page, 'en');
        await ready(other, 'en');
        await title(en['login.qrTitle']);
        assert.equal(await svg.getAttribute('aria-label'), en['qr.label']);
        assert.equal(await svg.locator('path').last().getAttribute('d'), before);
        await snap('05b-mobile-qr-en');
      }),
    phone: () =>
      inspect(async () => {
        await select(page, 'en');
        assert.equal(await field(en['login.phone']).inputValue(), '2025550199');
        assert.match(await field(en['login.country']).innerText(), /United States/);
        await snap('06b-mobile-phone-en');
        await field(en['login.country']).click();
        const search = page.locator('.choices input');
        for (const query of ['Germany', 'DE', '+49']) {
          await search.fill(query);
          await page.getByRole('option', { name: /Germany/ }).waitFor();
        }
        await page.keyboard.press('Escape');
      }),
    code: () =>
      inspect(async () => {
        await select(page, 'uk');
        await text(uk['error.wrong_code']);
        await snap('06c-mobile-code-uk');
      }),
    password: () =>
      inspect(async () => {
        await select(page, 'ru');
        await text(ru['error.wrong_password']);
        await title(ru['login.twoStep']);
        await snap('07c-mobile-2fa-ru');
      }),
    legacyDetails: () =>
      inspect(async () => {
        await select(page, 'en');
        await title(en['details.title']);
        assert.equal(await page.locator('.details .rec-index').count(), 0);
      }),
    async details() {
      await page.locator('.notice.shown').waitFor({ state: 'hidden' });
      await title(zh['records.title']);
      await inspect(async () => {
        await select(page, 'en');
        await title(en['tasks.title']);
        await title(en['records.title']);
        await title(en['records.results']);
        await page.locator('.details h3').filter({ hasText: 'minios-test.iso' }).waitFor();
        assert.doesNotMatch(await page.locator('body').innerText(), /\p{Script=Han}/u);
        await snap('09b-details-en');
      });
    },
    compact: () =>
      inspect(async () => {
        await page.setViewportSize({ width: 320, height: 720 });
        await select(page, 'uk');
        await snap('10b-narrow-uk');
        const boxes = await page.locator('.task-tabs button').evaluateAll((buttons) =>
          buttons.map((b) => {
            const { left, right } = b.getBoundingClientRect();
            return { left, right, fits: b.scrollWidth <= b.clientWidth + 1 };
          }),
        );
        assert.equal(boxes.length, 4);
        boxes.forEach((b, i) => assert.ok(b.fits && (!i || b.left >= boxes[i - 1].right)));
        await page.setViewportSize({ width: 390, height: 844 });
      }),
    limits: () =>
      behind(async (change) => {
        await change('en');
        await text(en['download.limits'].replace('{prefetch}', '4').replace('{connections}', '8'));
        await snap('12b-settings-en');
      }),
  };
};
