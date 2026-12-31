const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const readline = require('node:readline');
const { execFileSync, spawn } = require('node:child_process');
const { once } = require('node:events');
const { chromium } = require('playwright-core');
const { AxeBuilder } = require('@axe-core/playwright');

const cwd = path.resolve(__dirname, '..');
async function test() {
  // Both npm test and the Python CI runner enter here.
  const units = fs.readdirSync(path.join(__dirname, 'src'))
    .filter((file) => file.endsWith('.test.mjs')).sort().map((file) => path.join('src', file));
  assert.ok(units.length, 'No Web unit tests found');
  execFileSync(process.execPath, ['--test', ...units], { cwd: __dirname, stdio: 'inherit' });
  const notices = fs.readFileSync(path.join(cwd, 'module/static/app/notices.txt'), 'utf8').split('\n');
  for (const name of ['@base-ui/react','@base-ui/utils','@floating-ui/react-dom','@floating-ui/core','@floating-ui/dom','@floating-ui/utils'])
    assert.ok(notices.includes(name), 'Missing notice for ' + name);
  const py = spawn(process.env.PYTHON || 'python', ['-u', '-B', '-m', 'tests.web_fixture'], {
    cwd,
    stdio: ['pipe', 'pipe', 'inherit'],
  });
  const closed = once(py, 'exit');
  const first = once(readline.createInterface({ input: py.stdout }), 'line');
  let browser, page;
  const problems = [],
    violations = [];
  const urlReport = process.env.TMD_UI_REPORT;
  const snap = async (name) => {
    await page.evaluate(() => document.fonts.ready);
    // Look at the settled page. Text that is still fading in would count as low contrast.
    await page.evaluate(() => new Promise((next) => requestAnimationFrame(() => requestAnimationFrame(next))));
    await page.waitForFunction(() =>
      document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getComputedTiming().endTime === Infinity),
    );
    if (urlReport) {
      fs.mkdirSync(urlReport, { recursive: true });
      await page.screenshot({
        path: path.join(urlReport, name + '.png'),
        animations: 'disabled',
        fullPage: true,
      });
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    assert.ok(overflow <= 1, name + ' overflows viewport by ' + overflow);
    const scan = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      .analyze();
    for (const v of scan.violations)
      violations.push([name, v.id, ...v.nodes.slice(0, 3).map((n) => n.target)]);
    console.log('checked', name);
  };
  try {
    const [line] = await Promise.race([
      first,
      closed.then(() => {
        throw Error('HTTP fixture failed');
      }),
    ]);
    const { url, config, desktop: setupUrl } = JSON.parse(line);
    browser = await chromium.launch({
      executablePath: process.env.Q_BROWSER || undefined,
      headless: true,
      args: ['--disable-background-networking'],
    });
    const context = await browser.newContext({
      locale: 'zh-CN',
      viewport: { width: 1400, height: 900 },
      reducedMotion: 'reduce',
    });
    page = await context.newPage();
    page.setDefaultTimeout(12000);
    await context.addInitScript(() => {
      // Exercise task creation with the same API availability as plain LAN HTTP.
      Object.defineProperty(crypto, 'randomUUID', { value: undefined });
      const clock = Date.now;
      Date.now = () => clock() + 120000;
    });
    page.on('pageerror', (e) => {
      problems.push(e.message);
      console.error(e.message);
    });
    page.on('console', (m) => {
      if (m.type() === 'error' && !/Failed to load resource/.test(m.text()))
        problems.push(m.text().slice(0, 160));
    });
    await context.route('**/*', (route) => {
      const addr = new URL(route.request().url());
      if (addr.origin !== url && addr.origin !== setupUrl) {
        problems.push('External request');
        return route.abort();
      }
      assert.ok(!addr.search);
      return route.continue();
    });
    const get = (role, name) => page.getByRole(role, { name, exact: typeof name === 'string' });
    const btn = (name) => get('button', name).click();
    const field = (name) => page.getByLabel(name, { exact: true }).filter({ visible: true }).first();
    const text = (value) => page.getByText(value, { exact: true }).first().waitFor();
    const title = (name) => get('heading', name).first().waitFor();
    const desktop = () => page.setViewportSize({ width: 1400, height: 900 });
    const mobile = () => page.setViewportSize({ width: 390, height: 844 });
    const prefs = page.locator('dialog.prefs[open]');
    const closeSettings = async () => {
      await prefs.locator('.prefs-head').getByRole('button', { name: '关闭', exact: true }).click();
      await prefs.waitFor({ state: 'detached' });
    };
    const unlock = async (password = 'local-only-secret') => {
      await field('Web 管理密码').fill(password);
      await btn('解锁');
    };
    const read = () => fs.readFileSync(config, 'utf8');
    const original = read();
    const launch = setupUrl + '/#setup/' + 'a'.repeat(43);
    await page.goto(setupUrl);
    await text(require('./src/locales/zh.json')['setup.pending']);
    await page.goto('about:blank');
    await page.goto(launch);
    await title('设置管理密码');
    await get('button', '保存并继续').waitFor();
    await page.locator('.auth-create-password input:enabled').first().waitFor();
    assert.equal(page.url(), setupUrl + '/');
    await snap('00-set-password');
    await page.reload();
    await title('设置管理密码');
    await mobile();
    await snap('00-set-password-mobile');
    const newPassword = field('新管理密码');
    const second = field('确认管理密码');
    assert.equal(await newPassword.getAttribute('autocomplete'), 'new-password');
    await newPassword.fill('123456🔐');
    await second.fill('123456🔐');
    await btn('保存并继续');
    await text('新管理密码至少 8 个字符。');
    await newPassword.fill('1234567🔐');
    await text('两次输入的密码不一致。');
    await second.fill('1234567🔐');
    // Saving can succeed even when the first authenticated read is lost.
    await page.route('**/api/settings', (route) => route.abort(), { times: 1 });
    await second.press('Enter');
    await get('button', '重新连接').waitFor();
    assert.ok(await newPassword.isDisabled());
    assert.equal(await newPassword.inputValue(), '');
    assert.equal(await second.inputValue(), '');
    await btn('重新连接');
    await title('连接 Telegram');
    assert.deepEqual(await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]), [0, 0, '']);
    await context.clearCookies();
    await page.goto('about:blank');
    await page.goto(launch);
    await title('解锁下载器');
    await text(require('./src/locales/zh.json')['error.setup_expired']);
    await unlock('1234567🔐');
    await title('连接 Telegram');
    await desktop();
    const languages = require('./test-languages.cjs')({ page, context, url, read, snap, title, text, field });
    await languages.defaults();
    const badResponse = async (path, json = {}) =>
      page.route('**/api/' + path, (route) => route.fulfill({ status: 200, json }), { times: 1 });
    const retryHint = () => text('无法处理请求，请检查服务状态。');
    await badResponse('session');
    await page.goto(url);
    await retryHint();
    assert.ok(await field('Web 管理密码').isDisabled());
    await btn('重新连接');
    await get('button', '解锁').waitFor();
    await title('解锁下载器');
    await snap('01-unlock');
    assert.equal(await field('Web 管理密码').getAttribute('autocomplete'), 'current-password');
    await page.locator('.password-help summary').click();
    await text('config.yaml');
    await text('web_login_secret');
    await text('tdl.exe');
    await snap('01-password-help');
    await page.locator('.password-help summary').click();
    await page.evaluate(() => {
      location.hash = '#settings/account';
    });
    await page.waitForFunction(() => !location.hash.startsWith('#settings'));
    await title('解锁下载器');
    assert.equal(new URL(page.url()).hash, '#login');
    await badResponse('unlock');
    await unlock();
    await retryHint();
    await unlock('incorrect');
    await text('管理密码不正确，请重试。');
    await languages.unlock();
    await badResponse('settings', { revision: 'invalid', settings: {} });
    await unlock();
    await retryHint();
    await btn('重新连接');
    await get('button', '设置应用凭证').waitFor();
    await snap('02-setup');
    assert.equal(original, read());
    await btn(/^代理设置/);
    await get('combobox', '代理类型').click();
    await get('option', /SOCKS5/).click();
    await field('服务器地址').fill('127.0.0.1');
    await field('端口').fill('12345');
    await get('switch', /使用身份验证/).click();
    await field('代理用户名').fill('temporary');
    await field('代理密码').fill('private-read-test');
    await get('switch', /使用身份验证/).click();
    await snap('03-proxy');
    await languages.proxy();
    let refuse;
    const refused = new Promise((resolve) => (refuse = resolve));
    await page.route(
      '**/api/settings',
      async (route) => {
        await refused;
        await route.fulfill({ status: 500, json: { error: 'request_failed' } });
      },
      { times: 1 },
    );
    await btn('保存');
    await page.locator('.proxy-fields:disabled').waitFor();
    // Browsers close a dialog by themselves when a second Escape follows a refused one.
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    for (const name of ['全部设置', '取消'])
      assert.ok(await page.getByRole('button', { name, exact: true }).isDisabled());
    refuse();
    await text('无法处理请求，请检查服务状态。');
    assert.equal(await field('服务器地址').inputValue(), '127.0.0.1');
    assert.equal(await field('端口').inputValue(), '12345');
    assert.equal(await page.evaluate(() => document.activeElement?.closest('dialog')?.className), 'modal quick-proxy');
    assert.ok(await field('服务器地址').isEnabled());
    await btn('保存');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    assert.match(read(), /port: 12345/);
    await btn('设置应用凭证');
    await title('账号与通用');
    await closeSettings();
    await btn('锁定管理页');
    await btn('锁定');
    await title('解锁下载器');
    assert.equal(await page.locator('.settings-main,.account-menu').count(), 0);
    await unlock();
    await btn('设置应用凭证');
    await title('账号与通用');
    await field('API ID').fill('42');
    await field('API Hash').fill('a'.repeat(32));
    await languages.draft();
    await btn('保存更改');
    await text('已与 config.yaml 同步');
    assert.match(read(), /api_id: 42/);
    assert.doesNotMatch(read(), /max_download|media_types|file_formats|save_path|language:/);
    await btn('查看 YAML');
    const shown = await page.locator('dialog pre').textContent();
    assert.ok(!shown.includes('local-only-secret') && !shown.includes('a'.repeat(32)));
    await page.keyboard.press('Escape');
    await page.locator('dialog pre').waitFor({ state: 'detached' });
    assert.ok(await prefs.isVisible(), 'Escape closes only the YAML window');
    let starts = 0, phones = 0, resends = 0, cancels = 0;
    context.on('request', (request) => {
      if (!request.url().endsWith('/api/login') || request.method() !== 'POST') return;
      const data = request.postDataJSON();
      if (data.action === 'start' && data.method === 'qr') starts++;
      if (data.action === 'start' && data.method === 'phone') phones++;
      if (data.action === 'resend') resends++;
      if (data.action === 'cancel') cancels++;
    });
    const qr = page.locator('.qr-code svg[aria-label="Telegram 登录二维码"]');
    const manual = () => btn('重新获取二维码');
    const sample = () => qr.locator('path').last().getAttribute('d');
    const simulate = (name) => py.stdin.write(name + '\n');
    const visible = (value) => page.evaluate((show) => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: !show });
      document.dispatchEvent(new Event('visibilitychange'));
    }, value);
    await btn('去登录');
    await prefs.waitFor({ state: 'detached' });
    await title('通过二维码登录 Telegram');
    await qr.waitFor();
    assert.equal(starts, 1);
    await snap('04-qr');
    await page.reload();
    await qr.waitFor();
    assert.equal(starts, 1, 'reload must reuse the current QR');
    const beforeQr = await sample();
    simulate('expire');
    await text('正在刷新二维码…');
    assert.equal(await qr.count(), 0);
    await page.getByText(/等待时间较长/).waitFor({ timeout: 20000 });
    assert.equal(starts, 1, 'a slow refresh must not create another attempt');
    simulate('rotate');
    await qr.waitFor();
    assert.notEqual(await sample(), beforeQr);
    assert.equal(starts, 1, 'rotation may not start a new worker');
    await mobile();
    await snap('05-mobile-qr');

    // A second tab shares the administrator session and must reuse its attempt.
    const sibling = await context.newPage();
    await sibling.goto(url);
    await sibling.locator('.qr-code svg[aria-label]').waitFor();
    await languages.qr(sibling);
    await sibling.waitForFunction(() => document.documentElement.lang === 'zh-CN');
    assert.equal(starts, 1);
    await btn('取消扫码');
    await get('button', '重新获取二维码').waitFor();
    await sibling.getByRole('button', { name: '重新获取二维码' }).waitFor();
    await visible(false);
    await visible(true);
    await page.waitForTimeout(1250);
    assert.equal(starts, 1, 'cancellation must survive visibility changes');
    await sibling.close();
    await desktop();
    await btn('设置');
    await closeSettings();
    await get('button', '重新获取二维码').waitFor();
    await btn(/^代理设置/);
    await page.getByRole('dialog').waitFor();
    await page.keyboard.press('Escape');
    await page.reload();
    await get('button', '重新获取二维码').waitFor();
    await page.waitForTimeout(1250);
    assert.equal(starts, 1, 'settings, proxy and reload must respect cancellation');
    await badResponse('login');
    await manual();
    await retryHint();
    await manual();
    await qr.waitFor();
    await btn(/^代理设置/);
    await page.getByRole('dialog').waitFor();
    const count = starts;
    const duringEdit = await context.newPage();
    await duringEdit.goto(url);
    await duringEdit.getByText('另一个页面正在修改设置').waitFor();
    await duringEdit.getByRole('button', { name: /^代理设置/ }).click();
    await duringEdit.getByRole('dialog').waitFor();
    await duringEdit.keyboard.press('Escape');
    await duringEdit.getByText('另一个页面正在修改设置').waitFor();
    const observer = await context.newPage();
    await observer.goto(url);
    await observer.getByText('另一个页面正在修改设置').waitFor();
    await page.waitForTimeout(1200);
    assert.equal(starts, count, 'closing a second editor must not clear the first one');
    await observer.close();
    await page.keyboard.press('Escape');
    await qr.waitFor();
    await duringEdit.locator('.qr-code svg[aria-label]').waitFor();
    assert.equal(starts, count + 1, 'simultaneous startup must share one attempt');
    await duringEdit.close();
    await badResponse('state', { phase: 'cancelling' });
    await text('正在取消…');
    simulate('reap');
    await text('上次扫码已结束');
    await btn(/^代理设置/);
    await page.getByRole('dialog').waitFor();
    await page.keyboard.press('Escape');
    await text('上次扫码已结束');
    assert.equal(starts, count + 1, 'unsaved proxy settings must not restart a reaped attempt');
    for (const [event, message] of [
      ['qr_expired', '二维码已失效，请重新获取。'],
      ['login_timeout', '登录已超时，请重新发起。'],
    ]) {
      await manual();
      await qr.waitFor();
      const total = starts;
      simulate(event);
      await text(message);
      await page.waitForTimeout(1250);
      assert.equal(starts, total, 'terminal errors require manual retry');
    }
    await manual();
    await qr.waitFor();
    simulate('throttle');
    await get('button', '重新获取二维码').waitFor();
    const limited = starts;
    await page.waitForFunction(() => !document.querySelector('.qr-message button')?.disabled);
    await page.waitForTimeout(1200);
    assert.equal(starts, limited);
    await manual();
    await qr.waitFor();
    await btn('使用手机号登录');
    await field('手机号码').waitFor();
    await page.waitForTimeout(1200);
    assert.equal(starts, limited + 1);
    await btn('使用二维码登录');
    await qr.waitFor();
    // Deliver a pre-scan response after the reactivated tab has entered 2FA.
    async function delaySnapshot() {
      let caught, release;
      const pending = new Promise((resolve) => { caught = resolve; });
      const hold = new Promise((resolve) => { release = resolve; });
      await page.route('**/api/state', async (route) => {
        const response = await route.fetch();
        caught();
        await hold;
        await route.fulfill({ response });
      }, { times: 1 });
      await pending;
      return release;
    }
    const release = await delaySnapshot();
    await visible(false);
    await qr.waitFor({ state: 'detached' });
    const scanned = starts;
    simulate('scan');
    await visible(true);
    await title('两步验证');
    release();
    await page.waitForTimeout(300);
    await title('两步验证');
    assert.equal(await qr.count(), 0);
    assert.equal(starts, scanned);
    await btn('取消登录');
    await manual();
    await qr.waitFor();
    // The server has accepted a scan while this tab is still rendering QR.
    const accepted = starts, beforeCancel = cancels;
    const finish = await delaySnapshot();
    simulate('scan');
    await page.waitForFunction(async () =>
      (await (await fetch('/api/state', { cache: 'no-store' })).json()).phase === 'password');
    await btn(/^代理设置/);
    await title('两步验证');
    finish();
    assert.equal(cancels, beforeCancel, 'never cancel an unseen 2FA challenge');
    assert.equal(await page.getByRole('dialog').count(), 0);
    assert.deepEqual([phones, resends], [0, 0]);
    await btn('取消登录');
    await title('通过二维码登录 Telegram');
    await btn('使用手机号登录');
    await mobile();
    await field('手机号码').fill('2025550199');
    await get('combobox', '国家或地区').click();
    await page.locator('.choices input').fill('United States');
    await get('option', /美国/).first().click();
    await snap('06-mobile-phone');
    await languages.phone();
    await btn('发送验证码');
    await title('输入验证码');
    // A resend replaces the keyed input. The old button may still be visible
    // while the previous step is being retired.
    const previousCode = await field('验证码').elementHandle();
    await btn('重新发送验证码');
    await page.waitForFunction((input) => !input.isConnected, previousCode);
    await previousCode.dispose();
    await get('button', '重新发送验证码').waitFor();
    await field('验证码').fill('00000');
    await btn('下一步');
    await text('验证码不正确，请重新输入。');
    await languages.code();
    await field('验证码').fill('12345');
    await btn('下一步');
    await title('两步验证');
    await field('两步验证密码').fill('wrong');
    await btn('登录');
    await text('两步验证密码不正确，请重试。');
    await snap('07-mobile-2fa');
    await languages.password();
    await field('两步验证密码').fill('test-only');
    await btn('登录');
    await title('任务队列');
    assert.equal(starts, accepted, 'no QR while entering SMS, password or connected');
    assert.deepEqual([phones, resends], [1, 1], 'phone and resend require explicit actions');
    await desktop();
    await page.getByRole('button', { name: '任务详情 · channel_archive' }).waitFor();
    const submissions = [];
    await page.route('**/api/tasks', (route) => {
      const req = route.request();
      if (req.method() !== 'POST') return route.continue();
      submissions.push(req.postDataJSON().key);
      if (submissions.length <= 2)
        return route.fulfill({ status: 410, json: { error: 'task_expired' } });
      return route.continue();
    });
    await btn('新建任务');
    await field('消息链接或频道').fill('https://t.me/minios_news/354');
    for (let i = 0; i < 2; i++) {
      const response = page.waitForResponse((r) => r.url().endsWith('/api/tasks') && r.status() === 410);
      await btn('创建任务');
      await response;
      await text('任务记录已移除，本次没有重新执行。请先核对结果。');
    }
    assert.ok(submissions[0] && submissions[0] === submissions[1]);
    await snap('07b-expired-task');
    await btn('取消');
    await btn('新建任务');
    await field('消息链接或频道').fill('https://t.me/minios_news/354');
    await btn('创建任务');
    await get('button', /任务详情 · minios-test/).waitFor();
    await page.unroute('**/api/tasks');
    assert.equal(submissions.length, 3);
    assert.notEqual(submissions[0], submissions[2]);
    await btn(/暂停 · minios-test/);
    await get('button', /继续 · minios-test/).waitFor();
    assert.equal(await page.getByText('继续后核验', { exact: true }).count(), 0);
    await btn(/继续 · minios-test/);
    await get('button', /暂停 · minios-test/).waitFor();
    await btn('转发');
    await btn('新建任务');
    await get('combobox','任务类型').click();
    await get('option','下载').click();
    await field('消息链接或频道').fill('https://t.me/minios_news/354');
    await btn('创建任务');
    await title('下载任务');
    await text('这条任务已在队列中');
    await page.locator('.details h3').filter({hasText:'minios-test.iso'}).waitFor();
    assert.equal(await page.locator('.transfer-body').filter({hasText:'minios-test.iso'}).count(),1);
    await btn('关闭详情');
    await btn('全部任务');
    await btn('暂停下载队列');
    await btn('恢复下载队列');
    await btn('新建任务');
    await get('combobox', '任务类型').click();
    await get('option', '监听转发').click();
    await field('监听频道').fill('minios_news');
    await field('目标频道').fill('archive');
    await btn('核对转发');
    await btn('开启监听');
    // The question stays, with its progress, until the server has answered.
    await page.locator('dialog.confirm').waitFor({ state: 'detached' });
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    await text('等待新消息');
    await snap('08-tasks');
    await btn(/任务详情 · minios-test/);
    await snap('09-details');
    await languages.details();
    await page.keyboard.press('Escape');
    await btn('下载');
    await title('下载任务');
    await mobile();
    await snap('10-mobile-tasks');
    await languages.compact();
    await btn('设置');
    await title('设置');
    await snap('11-mobile-settings');
    await prefs.getByRole('button', { name: /^账号与通用/ }).click();
    await title('账号与通用');
    await snap('11a-mobile-settings-page');
    await btn('返回');
    await title('设置');
    await closeSettings();
    await desktop();
    await btn('设置');
    await title('账号与通用');
    for (const name of [
      '账号与通用',
      '网络代理',
      '频道任务',
      '下载与筛选',
      '目录与命名',
      'Bot 与转发',
      '网盘上传',
      'Web 管理',
    ]) {
      await prefs.getByRole('navigation').getByRole('button', { name, exact: true }).click();
      await title(name);
      if (name === '网盘上传') {
        await text('未安装 Aligo。安装 aligo 后重启，或使用 Rclone。');
        await snap('11b-cloud');
      }
      if (name === 'Bot 与转发') {
        await text('同一条消息发往同一目标时，改用另一种方式可能触发防重复投递保护。请先核对目标中的消息。');
        await languages.forwarding();
      }
      assert.ok(await prefs.locator('.settings-main').isVisible());
    }
    await btn('下载与筛选');
    await snap('12-settings');
    await languages.limits();
    await field('视频格式').fill('mp4, ');
    await btn('保存更改');
    await text('已与 config.yaml 同步');
    assert.match(read(), /mp4/);
    assert.doesNotMatch(read(), /max_download|media_types|audio:|document:|save_path|language:/);
    assert.match(read(), /# kept/);
    // Typing goes on while a slow save runs. What the save did not include stays unsaved.
    const folder = await field('下载保存目录').inputValue();
    const typeDuring = async (press, format, value) => {
      let release;
      const held = new Promise((next) => (release = next));
      await page.route('**/api/settings', async (route) => {
        const response = await route.fetch();
        await held;
        await route.fulfill({ response });
      }, { times: 1 });
      await field('视频格式').fill(format);
      await press();
      await field('下载保存目录').fill(value);
      release();
      await text('1 项更改未保存');
      assert.equal(await field('下载保存目录').inputValue(), value);
      assert.match(read(), new RegExp(format));
      await btn('保存更改');
      await text('已与 config.yaml 同步');
    };
    await typeDuring(() => btn('保存更改'), 'webm', folder + '-new');
    assert.ok(read().includes(folder + '-new'));
    await typeDuring(async () => {
      await page.keyboard.press('Escape');
      await btn('保存并关闭');
    }, 'flv', folder);
    await field('视频格式').fill('avi');
    fs.appendFileSync(config, '# updated\n');
    await btn('保存更改');
    await btn('放弃编辑并重新载入');
    await text('已与 config.yaml 同步');
    assert.match(read(), /# updated/);
    assert.doesNotMatch(read(), /avi/);
    // Unsaved edits are kept until the user decides.
    await field('视频格式').fill('avi');
    await page.keyboard.press('Escape');
    await text('保存本次更改？');
    // Editing on withdraws the question.
    await field('视频格式').fill('mkv');
    await page.getByText('保存本次更改？', { exact: true }).waitFor({ state: 'detached' });
    await page.keyboard.press('Escape');
    await text('保存本次更改？');
    await btn('继续编辑');
    assert.equal(await field('视频格式').inputValue(), 'mkv');
    await page.goBack();
    await text('保存本次更改？');
    await btn('放弃并关闭');
    await prefs.waitFor({ state: 'detached' });
    assert.doesNotMatch(read(), /mkv/);
    await btn('设置');
    await title('下载与筛选');
    await field('视频格式').fill('mov');
    await page.keyboard.press('Escape');
    await btn('保存并关闭');
    await prefs.waitFor({ state: 'detached' });
    assert.match(read(), /mov/);
    // Another page can save while the settings open. A dialog follows its channel, not the row.
    const [one, two] = ['channel_one', 'channel_two'].map((id) => ({ id, from: 0, to: 0, limit: 0, filter: '', dest: '' }));
    const serve = (chats, held) =>
      page.route('**/api/settings', async (route) => {
        const body = await (await route.fetch()).json();
        await held;
        await route.fulfill({ json: { ...body, settings: { ...body.settings, chats } } });
      }, { times: 1 });
    await serve([one, two]);
    await btn('设置');
    await btn('频道任务');
    await text('channel_two');
    await closeSettings();
    let answer;
    await serve([two], new Promise((next) => (answer = next)));
    await btn('设置');
    await btn('移除 channel_two');
    answer();
    await prefs.getByText('channel_one', { exact: true }).waitFor({ state: 'detached' });
    await text('从自动下载列表移除 channel_two？已下载的文件会保留。');
    await btn('取消');
    await closeSettings();
    await btn('账号菜单');
    await get('menuitem', '锁定管理页').click();
    await btn('锁定');
    await title('解锁下载器');
    await unlock();
    await title('任务队列');
    await btn('设置');
    await btn('账号与通用');
    await title('账号与通用');
    await prefs.getByRole('navigation').getByRole('button', { name: '网络代理', exact: true }).click();
    await title('网络代理');
    // Categories are not separate pages, so one step back returns to the queue.
    await page.goBack();
    await prefs.waitFor({ state: 'detached' });
    await title('任务队列');
    await languages.legacyLimits();
    await page.route('**/api/tasks', (route) =>
      route.fulfill({ status: 200, contentType: 'text/html', body: '<html></html>' }),
    );
    await text('暂时无法连接下载器，正在重试…');
    await title('任务队列');
    await page.unroute('**/api/tasks');
    await page.locator('.network-notice').waitFor({ state: 'hidden' });
    await badResponse('settings', { revision: '1', settings: {} });
    const failedRefresh = page.waitForResponse((r) => r.url().endsWith('/api/settings'));
    await page.evaluate(() => {
      location.hash = '#settings/account';
    });
    await failedRefresh;
    // The window opens from the settings already loaded. An unusable refresh must not replace them.
    await title('账号与通用');
    await btn('下载与筛选');
    assert.match(await field('视频格式').inputValue(), /mov/);
    await closeSettings();
    await title('任务队列');
    await btn('新建任务');
    await context.clearCookies();
    await title('解锁下载器');
    await get('button', '解锁').waitFor();
    assert.notEqual(await page.evaluate(() => document.body.style.overflow), 'hidden');
    await unlock();
    await title('任务队列');
    await page.reload();
    await title('任务队列');
    await get('button', /任务详情 · minios-test/).waitFor();
    simulate('feedback');
    await text('继续后核验');
    assert.equal(await page.locator('.progress-cell').getByText('继续后核验').count(), 2);
    await btn('任务详情 · 消息 #1');
    const details = page.locator('.details');
    await details.getByText('继续后核验', { exact: true }).waitFor();
    assert.doesNotMatch(await details.innerText(), /0\.0 MiB/);
    await page.keyboard.press('Escape');
    await btn(/任务详情 · sent_before/);
    await text('这条消息与已有投递记录冲突，本次未再次发送。请核对目标和原投递方式，勿清空投递记录。');
    await details.getByText('重新上传', { exact: true }).waitFor();
    await page.keyboard.press('Escape');
    await btn(/任务详情 · check_delivery/);
    for (const locale of ['en', 'ru', 'uk', 'auto']) {
      await languages.select(locale);
      const messages = require('./src/locales/' + (locale === 'auto' ? 'zh' : locale) + '.json');
      await details.getByText(messages['error.send_review'], { exact: true }).waitFor();
    }
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('select').count(), 0);
    assert.deepEqual(
      await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]),
      [0, 0, ''],
    );
    // A one-off filter goes through the live Flask API and SQLite. Selecting a
    // template must neither download the excluded audio nor edit config.yaml.
    const beforeFilter = read();
    await btn('新建任务');
    await field('消息链接或频道').fill('https://t.me/minios_news/355');
    await btn('下载过滤器');
    // Leaving a field without an edit keeps the undo entry and the text.
    const written = "id>=2 and file_extension=='mp3'";
    await btn('表达式');
    await page.locator('dialog.df-dialog .df-advanced textarea').fill(written);
    await btn('可视化');
    await btn('添加条件');
    await btn('扩展名');
    await btn('撤销');
    await field('第 2 条的值').press('Tab');
    await btn('表达式');
    assert.equal(await page.locator('dialog.df-dialog .df-advanced textarea').inputValue(), written);
    await btn('可视化');
    await page.getByRole('dialog').last().getByRole('button', { name: '常用模板' }).click();
    await btn(/图片和视频/);
    await snap('15-download-filter');
    await btn('应用到本次下载');
    await btn('创建任务');
    const filtered = page.locator('.details [data-result=filtered]');
    await filtered.filter({ hasText: '1' }).click();
    await text('sample.mp3');
    await text('媒体类型不符');
    await snap('16-filtered-messages');
    const [csv] = await Promise.all([page.waitForEvent('download'), btn('导出 CSV')]);
    assert.match(fs.readFileSync(await csv.path(), 'utf8'), /sample\.mp3/);
    await btn('查看原文 #355');
    await text('Fixture audio description');
    assert.equal(read(), beforeFilter);
    await page.reload();
    await title('任务队列');
    await btn('新建任务');
    // Private peer IDs use Telegram's numeric offset regardless of the length of the link.
    await page.route('**/api/tasks/topics', (route) =>
      route.fulfill({ json: { forum: true, chatId: -1000000123456, topics: [{ id: 9, name: 'Topic_42' }] } }), { times: 1 });
    const lookup = page.waitForResponse((res) => res.url().endsWith('/api/tasks/topics'));
    await field('消息链接或频道').fill('https://t.me/c/123456/9/13');
    assert.equal((await lookup).request().postDataJSON().peer, '-1000000123456');
    await page.locator('.tp-readonly').filter({ hasText: 'Topic_42' }).waitFor();
    await page.locator('.tp-item').last().click();
    await page.locator('.arc-editor .switch-row').click();
    await get('combobox', '话题目录命名').click();
    await get('option', /仅话题名称/).click();
    assert.equal(await page.locator('.arc-branch b').innerText(), 'Topic_42 (9)');
    await page.keyboard.press('Escape');
    await btn('整个频道或群组');
    assert.equal(await page.locator('dialog input').first().inputValue(), '-1000000123456');
    await btn('单条消息');
    await field('消息链接或频道').fill('https://t.me/c/12345678901/14');
    await btn('整个频道或群组');
    assert.equal(await page.locator('dialog input').first().inputValue(), '-1012345678901');
    // A message link also says where to begin. A plain chat link starts at the first message.
    assert.equal(await field('起始消息 ID').inputValue(), '14');
    await field('来源频道或群组').fill('https://t.me/c/12345678901');
    assert.equal(await field('起始消息 ID').inputValue(), '');
    // The topic catalog was loaded before the username moved to another forum.
    // The real create endpoint must reject the stale selection and keep the form open.
    const applyDialog = () => page.locator('dialog').last().locator('.modal-foot .primary').click();
    await page.route('**/api/tasks/topics', (route) =>
      route.fulfill({ json: { forum: true, chatId: -1009999, topics: [{ id: 42, name: 'Old topic' }] } }),
      { times: 1 });
    await page.locator('dialog input').first().fill('@nature_archive');
    await page.getByText('下载话题', { exact: true }).click();
    await page.locator('.tp-row').filter({ hasText: 'Old topic' }).locator('input').check();
    await applyDialog();
    await btn('创建任务');
    const rejected = page.waitForResponse(
      (res) => res.request().method() === 'POST' && res.url().endsWith('/api/tasks'),
    );
    await btn('开始下载');
    assert.equal((await rejected).status(), 409);
    await text('话题来源已更改。请重新输入来源并重新选择话题。');
    await page.locator('.tp-item').filter({ hasText: 'Old topic' }).waitFor();
    // Retyping the same username must invalidate the first lookup immediately,
    // including its selected ID even if the new forum has that same ID.
    const sourceInput = page.locator('dialog input').first();
    await sourceInput.fill('');
    await sourceInput.fill('@nature_archive');
    assert.equal(await page.locator('.tp-compose').count(), 0);
    await page.getByText('下载话题', { exact: true }).waitFor();
    // Clearing a stale visual selection and resetting the raw draft must
    // not silently carry the old forum's IDs into the new forum.
    await btn('编辑条件');
    await page.locator('.df-logic').getByRole('button', { name: '清空', exact: true }).click();
    await btn('表达式');
    await btn('恢复原文');
    const resetApply = page.locator('dialog.df-dialog .modal-foot .primary');
    assert.ok(await resetApply.isDisabled());
    await page.locator('dialog.df-dialog .tick').filter({ hasText: '-1003344' }).click();
    assert.ok(await resetApply.isEnabled());
    await page.keyboard.press('Escape');
    await page.getByText('下载话题', { exact: true }).click();
    const reassigned = page.locator('.tp-row').filter({ hasText: '风光摄影' }).locator('input');
    await reassigned.waitFor();
    assert.equal(await reassigned.isChecked(), false);
    assert.ok(await page.locator('dialog').last().locator('.modal-foot .primary').isDisabled());
    await reassigned.check();
    await applyDialog();
    // The visual editor cannot rewrite nested expressions. Require a
    // separate confirmation tied to both the current draft and the forum.
    await btn('编辑条件');
    await btn('表达式');
    const nestedRule = 'topic_id == 42 && (id == 101 || id == 102)';
    const rawRule = page.locator('dialog.df-dialog .df-advanced textarea');
    await rawRule.fill(nestedRule);
    await applyDialog();
    await page.route('**/api/tasks/topics', (route) =>
      route.fulfill({ json: { forum: true, chatId: -1008888, topics: [{ id: 42, name: 'Other' }] } }),
      { times: 1 });
    await sourceInput.fill('@another_forum');
    await page.getByText('下载话题', { exact: true }).click();
    const reviewRule = page.locator('dialog.df-dialog .tick').filter({ hasText: '-1008888' });
    const applyRule = page.locator('dialog.df-dialog .modal-foot .primary');
    await reviewRule.waitFor();
    assert.equal(await rawRule.inputValue(), nestedRule);
    assert.ok(await applyRule.isDisabled());
    await reviewRule.click();
    assert.ok(await applyRule.isEnabled());
    await rawRule.fill(nestedRule + ' ');
    assert.ok(await applyRule.isDisabled());
    await btn('恢复原文');
    assert.ok(await applyRule.isDisabled());
    await rawRule.fill("caption == 'topic_id'");
    assert.ok(await applyRule.isEnabled());
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    await btn('新建任务');
    await btn('整个频道或群组');
    // A manual rule is allowed while discovery is offline. Switching peers
    // must require review even before the first successful lookup.
    await page.route('**/api/tasks/topics', (route) =>
      route.fulfill({ status: 503, json: { error: 'not_ready' } }), { times: 3 });
    const retryTopics = page.locator('.df-create .note .link-btn');
    async function addManualRule() {
      await sourceInput.fill('@manual_forum');
      await retryTopics.waitFor();
      await btn('添加过滤器');
      await btn('表达式');
      await rawRule.fill('topic_id == 42');
      await applyDialog();
    }
    async function assertTopicReviewRequired() {
      await text('来源已更改，请核对过滤器中的话题 ID。');
      await btn('创建任务');
      assert.equal(await page.locator('dialog.confirm').count(), 0);
    }
    // Editing non-topic conditions or undoing a removal must keep the
    // original forum, including when it only has a username so far.
    async function checkRuleOrigin() {
      await btn('常用模板');
      await page.locator('.df-presets button').filter({ hasText: '不限类型' }).click();
      await assertTopicReviewRequired();
      await btn('撤销');
      await assertTopicReviewRequired();
      await btn('移除过滤器');
      await btn('撤销');
      await assertTopicReviewRequired();
    }
    await addManualRule();
    await btn('创建任务');
    await get('button', '开始下载').waitFor();
    await page.keyboard.press('Escape');
    await sourceInput.fill('@other_forum');
    await retryTopics.waitFor();
    await btn('创建任务');
    assert.equal(await page.locator('dialog.confirm').count(), 0);
    await checkRuleOrigin();
    await page.route('**/api/tasks/topics', (route) =>
      route.fulfill({ json: { forum: true, chatId: -222, topics: [{ id: 42, name: 'Politics' }] } }),
      { times: 1 });
    await retryTopics.click();
    await page.getByText('下载话题', { exact: true }).waitFor();
    await checkRuleOrigin();
    await sourceInput.fill('@manual_forum');
    await retryTopics.waitFor();
    // The undo copy predates the first verified catalog. Removing the @
    // starts another lookup for the same alias without clearing undo.
    async function checkDelayedUndo(removed) {
      if (removed) await btn('移除过滤器');
      else {
        await btn('常用模板');
        await page.locator('.df-presets button').filter({ hasText: '不限类型' }).click();
      }
      await page.route('**/api/tasks/topics', (route) =>
        route.fulfill({ json: { forum: true, chatId: -111, topics: [{ id: 42, name: 'Nature' }] } }),
        { times: 1 });
      await retryTopics.click();
      await page.getByText('下载话题', { exact: true }).waitFor();
      if (!removed) await page.locator('.tp-item').filter({ hasText: 'Nature' }).waitFor();
      await page.route('**/api/tasks/topics', (route) =>
        route.fulfill({ json: { forum: true, chatId: -222, topics: [{ id: 42, name: 'Politics' }] } }),
        { times: 1 });
      await sourceInput.fill('manual_forum');
      await page.getByText('下载话题', { exact: true }).waitFor();
      await btn('撤销');
      await assertTopicReviewRequired();
    }
    await checkDelayedUndo(false);
    await checkRuleOrigin();
    // Even a removed rule, with no active topic filter, learns the first ID.
    await btn('移除过滤器');
    await page.route('**/api/tasks/topics', (route) =>
      route.fulfill({ status: 503, json: { error: 'not_ready' } }), { times: 1 });
    await addManualRule();
    await checkDelayedUndo(true);
    await page.getByText('下载话题', { exact: true }).click();
    const politics = page.locator('.tp-row').filter({ hasText: 'Politics' }).locator('input');
    assert.equal(await politics.isChecked(), false);
    await politics.check();
    await applyDialog();
    await btn('创建任务');
    await get('button', '开始下载').waitFor();
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    await btn('新建任务');
    await btn('整个频道或群组');
    // Real forum detection, filter producer and SQLite archive over HTTP.
    await page.locator('dialog input').first().fill('nature_archive');
    await page.getByText('下载话题', { exact: true }).click();
    await page.locator('.tp-row').filter({ hasText: '风光摄影' }).locator('input').check();
    // Simulate an expired page cursor. Retry must keep the checked topic.
    await page.route('**/api/tasks/topics', (route) =>
      route.fulfill({ status: 400, json: { error: 'invalid_offset' } }), { times: 1 });
    await btn('加载更多话题');
    await page.locator('dialog').last().getByRole('button', { name: '重试' }).click();
    await btn('加载更多话题');
    await page.locator('.tp-row').filter({ hasText: '航拍与延时' }).waitFor();
    assert.ok(await page.locator('.tp-row').filter({ hasText: '风光摄影' }).locator('input').isChecked());
    await snap('17-topic-picker');
    // A leading # switches from name-or-ID search to a strict ID lookup.
    const topicSearch = page.locator('.tp-search input');
    for (const query of ['42', '#42']) {
      const response = page.waitForResponse((res) => res.url().endsWith('/api/tasks/topics'));
      await topicSearch.fill(query);
      const search = (await response).request().postDataJSON();
      assert.equal(search.query, query);
      assert.equal(search.peer, -1003344);
      await page.locator('.tp-row').filter({ hasText: '风光摄影' }).waitFor();
      assert.ok(await page.locator('.tp-row input').isChecked());
    }
    await applyDialog();
    await page.locator('.tp-item').last().click();
    await page.locator('.arc-editor .switch-row').click();
    await page.locator('.arc-branch').first().waitFor();
    await snap('18-topic-archive');
    await applyDialog();
    await btn('创建任务');
    const submission = page.waitForRequest((req) => req.method() === 'POST' && req.url().endsWith('/api/tasks'));
    await btn('开始下载');
    const payload = (await submission).postDataJSON();
    assert.equal(payload.peer, 'nature_archive');
    assert.equal(payload.topicSource, -1003344);
    const topicRow = page.locator('.details [data-topic="18"]');
    await topicRow.waitFor();
    const dotColors = (locator) => page.locator(locator).evaluateAll(
      (nodes) => nodes.map((el) => getComputedStyle(el).backgroundColor),
    );
    const legend = await dotColors('.details .tr-topic .tr-dot');
    assert.equal(new Set(legend).size, 2);
    assert.deepEqual(await dotColors('.details .tr-share i'), legend);
    await snap('19-topic-results');
    await topicRow.click();
    await page.locator('.rec-row').filter({ hasText: '日落延时.mp4' }).waitFor();
    assert.equal(await page.locator('.rec-row').count(), 1);
    const topicColor = await topicRow.locator('.tr-dot').evaluate((el) => getComputedStyle(el).backgroundColor);
    assert.deepEqual(await dotColors('.rec-row .tr-dot'), [topicColor]);
    await page.keyboard.press('Escape');
    assert.equal(read(), beforeFilter);
    await page.reload();
    await title('任务队列');
    await require('./test-tasks.cjs')({ page, visible, snap, languages });
    assert.deepEqual(problems, []);
    assert.deepEqual(violations, []);
    console.log('HTTP, React, mobile, QR, phone, 2FA, tasks, lock, YAML and accessibility passed');
  } catch (err) {
    if (page && !page.isClosed()) {
      console.log((await page.locator('body').innerText()).slice(-430));
      if (urlReport) await page.screenshot({ path: path.join(urlReport, 'error.png') });
    }
    if (violations.length) console.log(JSON.stringify(violations).slice(0, 1200));
    throw err;
  } finally {
    if (browser) await browser.close();
    if (py.exitCode === null) py.stdin.end('close\n');
    const watchdog = setTimeout(() => py.kill(), 5500);
    const [code] = await closed;
    clearTimeout(watchdog);
    if (code !== 0) process.exitCode = 1;
  }
}
test().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
