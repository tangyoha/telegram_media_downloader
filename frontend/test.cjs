const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const readline = require('node:readline');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const { chromium } = require('playwright-core');
const { AxeBuilder } = require('@axe-core/playwright');

const cwd = path.resolve(__dirname, '..');
async function test() {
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
    const { url, config } = JSON.parse(line);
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
    await page.addInitScript(() => {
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
      if (addr.origin !== url) {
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
    const unlock = async (password = 'local-only-secret') => {
      await field('Web 管理密码').fill(password);
      await btn('解锁');
    };
    const read = () => fs.readFileSync(config, 'utf8');
    const original = read();
    const badResponse = async (path, json = {}) =>
      page.route('**/api/' + path, (route) => route.fulfill({ status: 200, json }), { times: 1 });
    const retryHint = () => text('无法处理请求，请检查服务状态。');
    await badResponse('session');
    await page.goto(url);
    await retryHint();
    await btn('重新连接');
    await get('button', '解锁').waitFor();
    await title('解锁下载器');
    await snap('01-unlock');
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
    await btn('保存');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    assert.match(read(), /port: 12345/);
    await btn('设置应用凭证');
    await title('账号与通用');
    await field('API ID').fill('42');
    await field('API Hash').fill('a'.repeat(32));
    await btn('保存更改');
    await text('已与 config.yaml 同步');
    assert.match(read(), /api_id: 42/);
    assert.doesNotMatch(read(), /max_download|media_types|file_formats|save_path|language:/);
    await btn('查看 YAML');
    const shown = await page.locator('dialog pre').textContent();
    assert.ok(!shown.includes('local-only-secret') && !shown.includes('a'.repeat(32)));
    await page.keyboard.press('Escape');
    await btn('返回登录');
    await title('通过二维码登录 Telegram');
    await badResponse('login');
    await btn('获取登录二维码');
    await retryHint();
    await title('通过二维码登录 Telegram');
    await btn('获取登录二维码');
    await page.locator('.qr-code svg').waitFor();
    await snap('04-qr');
    await mobile();
    await snap('05-mobile-qr');
    py.stdin.write('scan\n');
    await title('两步验证');
    await btn('取消登录');
    await title('通过二维码登录 Telegram');
    await btn('使用手机号登录');
    await field('手机号码').fill('2025550199');
    await get('combobox', '国家或地区').click();
    await page.locator('.choices input').fill('United States');
    await get('option', /美国/).first().click();
    await snap('06-mobile-phone');
    await btn('发送验证码');
    await title('输入验证码');
    await btn('重新发送验证码');
    await get('button', '重新发送验证码').waitFor();
    await field('验证码').fill('00000');
    await btn('下一步');
    await text('验证码不正确，请重新输入。');
    await field('验证码').fill('12345');
    await btn('下一步');
    await title('两步验证');
    await field('两步验证密码').fill('wrong');
    await btn('登录');
    await text('两步验证密码不正确，请重试。');
    await snap('07-mobile-2fa');
    await field('两步验证密码').fill('test-only');
    await btn('登录');
    await title('全部任务');
    await desktop();
    await text('channel_archive · #30');
    await btn('新建任务');
    await field('消息链接或频道').fill('https://t.me/minios_news/354');
    await btn('创建任务');
    await text('minios-test.iso');
    await btn(/暂停 · minios-test/);
    await get('button', /继续 · minios-test/).waitFor();
    await btn(/继续 · minios-test/);
    await get('button', /暂停 · minios-test/).waitFor();
    await btn('暂停下载队列');
    await btn('恢复下载队列');
    await btn('新建任务');
    await get('combobox', '任务类型').click();
    await get('option', '监听转发').click();
    await field('监听频道').fill('minios_news');
    await field('目标频道').fill('archive');
    await btn('核对转发');
    await btn('开启监听');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    await text('等待新消息');
    await snap('08-tasks');
    await btn(/任务详情 · minios-test/);
    await snap('09-details');
    await page.keyboard.press('Escape');
    await btn(/^下载\s*2$/);
    await title('下载任务');
    await mobile();
    await snap('10-mobile-tasks');
    await btn('设置');
    await title('账号与通用');
    await snap('11-mobile-settings');
    await desktop();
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
      await btn(name);
      await title(name);
      assert.ok(await page.locator('.settings-main').isVisible());
    }
    await btn('下载与筛选');
    await snap('12-settings');
    await field('视频格式').fill('mp4, ');
    await btn('保存更改');
    await text('已与 config.yaml 同步');
    assert.match(read(), /mp4/);
    assert.doesNotMatch(read(), /max_download|media_types|audio:|document:|save_path|language:/);
    assert.match(read(), /# kept/);
    await field('视频格式').fill('avi');
    fs.appendFileSync(config, '# updated\n');
    await btn('保存更改');
    await btn('放弃编辑并重新载入');
    await text('已与 config.yaml 同步');
    assert.match(read(), /# updated/);
    assert.doesNotMatch(read(), /avi/);
    await btn('锁定管理页');
    await btn('锁定');
    await title('解锁下载器');
    await unlock();
    await title('全部任务');
    await btn('设置');
    await title('账号与通用');
    await btn('网络代理');
    await title('网络代理');
    await page.goBack();
    await title('账号与通用');
    await page.goBack();
    await title('全部任务');
    await page.route('**/api/tasks', (route) =>
      route.fulfill({ status: 200, contentType: 'text/html', body: '<html></html>' }),
    );
    await text('暂时无法连接下载器，正在重试…');
    await title('全部任务');
    await page.unroute('**/api/tasks');
    await page.locator('.network-notice').waitFor({ state: 'hidden' });
    const oldHash = new URL(page.url()).hash;
    await badResponse('settings', { revision: '1', settings: {} });
    const failedRefresh = page.waitForResponse((r) => r.url().endsWith('/api/settings'));
    await page.evaluate(() => {
      location.hash = '#settings/account';
    });
    await failedRefresh;
    await page.waitForFunction((hash) => location.hash === hash, oldHash);
    await title('全部任务');
    await btn('新建任务');
    await context.clearCookies();
    await title('解锁下载器');
    await get('button', '解锁').waitFor();
    assert.notEqual(await page.evaluate(() => document.body.style.overflow), 'hidden');
    await unlock();
    await title('全部任务');
    await page.reload();
    await title('全部任务');
    await text('minios-test.iso');
    assert.equal(await page.locator('select').count(), 0);
    assert.deepEqual(
      await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]),
      [0, 0, ''],
    );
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
