// Deterministic races on a fixture-only browser page. The main test separately
// exercises real Flask GET/POST handlers, login, settings, CSRF and storage.
const assert = require('node:assert/strict');

module.exports = async function taskEdges({ page, visible, snap, languages }) {
  const btn = (name) => page.getByRole('button', { name, exact: typeof name === 'string' });
  const ui = (selector) => page.locator(selector);
  const { active } = require('./visual/queue.cjs');
  const listener = {
    ...active,
    id: 'live',
    kind: 'listen',
    name: '',
    channel: 'News',
    msg: 0,
    end: 0,
    done: 0,
    total: 0,
    rate: 0,
    dest: 'Archive',
    cursor: 0,
    mode: 'copy',
    error: 'listener_retry',
    actions: [],
  };
  let file = { ...active };
  let tasks = { paused: false, samples: [], jobs: [file, listener] };
  const writes = [];
  let block, reject, failRead, retryId, failOnce;
  await page.route(/\/api\/tasks(\/control)?$/, async (route) => {
    const req = route.request();
    if (req.method() === 'GET') {
      if (block) await block;
      if (failRead) return route.fulfill({ status: 503, json: { error: 'service_busy' } });
      return route.fulfill({ json: tasks });
    }
    const data = req.postDataJSON();
    writes.push(data);
    if (reject) {
      if (data.id === listener.id) listener.version++;
      return route.fulfill({ status: 409, json: { error: 'task_changed' } });
    }
    if (failOnce) {
      failOnce = false;
      failRead = true;
    }
    if (data.kind === 'download') return route.fulfill({ json: { id: file.id } });
    if (data.action === 'pause_downloads' || data.action === 'resume_downloads')
      tasks.paused = data.action === 'pause_downloads';
    if (data.action === 'retry') {
      tasks.jobs[0] = file = { ...active, id: 'replacement', name: 'again.iso' };
      return route.fulfill({ json: { id: retryId || file.id } });
    }
    if (data.action === 'pause' || data.action === 'resume') {
      const paused = data.action === 'pause';
      Object.assign(file, {
        version: file.version + 2,
        state: paused ? 'paused' : 'active',
        actions: [paused ? 'resume' : 'pause', 'stop'],
      });
    }
    return route.fulfill({ json: { ok: true } });
  });
  const synced = async () => ui('.create-button:enabled').waitFor();
  const sync = async () => {
    await visible(false);
    await ui('.create-button:disabled').waitFor();
    await visible(true);
    await synced();
  };
  const hold = () => {
    let done;
    block = new Promise((resolve) => {
      done = resolve;
    });
    return () => {
      block = null;
      done();
    };
  };
  // The user has saved new defaults but the worker still runs the old config.
  const savedOrder = ['chat_title', 'topic', 'media_datetime'];
  await page.route('**/api/settings', async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    Object.assign(json.settings, { dir: savedOrder, topicMode: 'id' });
    await route.fulfill({ response, json: { ...json, restart: true } });
  }, { times: 1 });
  let release = hold();
  await page.reload();
  await ui('.create-button:disabled').waitFor();
  assert.ok(await btn('暂停下载队列').isDisabled());
  release();
  await synced();
  await ui('.empty-chart').waitFor();
  const original = tasks;
  await require('./test-layout.cjs')({
    page, languages, snap,
    render: async (snapshot) => {
      tasks = snapshot;
      await sync();
    },
  });
  assert.equal(writes.length, 0);
  tasks = original;
  await sync();
  await page.keyboard.press('/');
  await ui('.finder input:focus').waitFor();
  await page.keyboard.press('Escape');
  Object.assign(listener, { state: 'waiting', cursor: null, error: null });
  await sync();
  assert.match(await ui('.transfer.listen').innerText(), /正在初始化监听/);
  Object.assign(listener, { state: 'active', cursor: 0, error: 'listener_retry' });

  const slider = page.getByRole('slider');
  tasks.samples = [[100, 0]];
  await sync();
  assert.equal(await slider.getAttribute('aria-valuenow'), '0');
  assert.equal(await ui('.wave circle').count(), 1);
  assert.doesNotMatch(await ui('.wave').innerHTML(), /NaN|Infinity/);
  tasks.samples = [
    [105, 3],
    [102, 10],
    [44, 89],
    [102, 2],
    null,
    [100, 0],
    [101, 1],
    [104, -5],
    [106, 'x'],
  ];
  await sync();
  assert.equal(await slider.getAttribute('aria-valuemax'), '3');
  assert.equal(await ui('.wave g').count(), 1);
  assert.equal(await ui('.wave circle').count(), 1);
  await slider.press('Home');
  assert.match(await slider.getAttribute('aria-valuetext'), /5 秒前.+0\.0 MiB\/s/);
  await slider.press('ArrowRight');
  await slider.press('ArrowRight');
  assert.match(await slider.getAttribute('aria-valuetext'), /3 秒前.+2\.0 MiB\/s/);
  await slider.press('Escape');
  await btn(/任务详情 · News/).click();
  await ui('.details')
    .getByText(/暂时无法读取频道/)
    .waitFor();
  await ui('.details').getByText('#0', { exact: true }).waitFor();
  await languages.legacyDetails();
  assert.equal(await ui('.details .primary, .details .destructive, .details .link-btn').count(), 0);
  assert.doesNotMatch(await ui('.transfer.listen').innerText(), /#0|可重试/);
  Object.assign(listener, {
    state: 'failure',
    actions: ['stop'],
    error: 'listener_blocked',
    version: 11,
  });
  await sync();
  await btn('停止监听').click();
  await languages.confirmation();
  Object.assign(listener, { state: 'stopped', actions: ['remove'], version: 12 });
  await sync();
  const dialog = page.getByRole('dialog');
  await dialog.getByText(/任务状态已改变/).waitFor();
  assert.ok(await dialog.getByRole('button', { name: '停止监听', exact: true }).isDisabled());
  assert.equal(writes.length, 0);
  await dialog.getByText('取消', { exact: true }).click();
  reject = true;
  await btn('移除记录').click();
  await dialog.getByRole('button', { name: '移除记录' }).click();
  await dialog.getByText(/任务状态已改变，请关闭后重新确认/).waitFor();
  assert.ok(await dialog.getByRole('button', { name: '移除记录', exact: true }).isDisabled());
  await dialog.getByText('取消', { exact: true }).click();
  reject = false;
  await btn('关闭详情').click();
  assert.deepEqual(writes.pop(), { id: 'live', version: 12, action: 'remove' });
  tasks.paused = true;
  await sync();
  // Pause and resume answer in the row itself, before the server does.
  release = hold();
  await btn('暂停 · image.iso').click();
  await btn('继续 · image.iso').waitFor();
  assert.equal(await ui('.notice.shown').count(), 0, 'the row itself is the answer');
  release();
  await synced();
  await ui('.paused-alert')
    .getByText(/下载队列已暂停/)
    .waitFor();
  await btn('继续 · image.iso').click();
  await synced();
  await page.getByText('任务已恢复，下载队列仍暂停', { exact: true }).last().waitFor();
  await btn('任务详情 · image.iso').click();
  await ui('.details')
    .getByText(/下载队列已暂停/)
    .waitFor();
  await btn('关闭详情').click();
  assert.deepEqual(writes.splice(0), [
    { id: 'file', version: 10, action: 'pause' },
    { id: 'file', version: 12, action: 'resume' },
  ]);
  await btn('暂停 · image.iso').click();
  await btn('继续 · image.iso').waitFor();
  file.version += 4; // Another tab resumed and paused the same row.
  await sync();
  await btn('继续 · image.iso').click();
  await synced();
  await btn('暂停 · image.iso').waitFor();
  assert.equal(writes.at(-1).version, 20);
  release = hold();
  await visible(false);
  await visible(true);
  await ui('.create-button:disabled').waitFor();
  assert.ok(await btn('暂停 · image.iso').isDisabled());
  assert.ok(await btn('恢复下载队列').isDisabled());
  release();
  await synced();
  // A refusal puts the row back, says why beside it and offers to try again.
  reject = true;
  await btn('暂停 · image.iso').click();
  await ui('[data-row-id="file"]').getByText(/任务状态已改变/).waitFor();
  reject = false;
  await ui('[data-row-id="file"]').getByRole('button', { name: /^再试一次/ }).click();
  await btn('继续 · image.iso').waitFor();
  await sync();
  assert.equal(file.state, 'paused');
  await btn('继续 · image.iso').click();
  await btn('暂停 · image.iso').waitFor();
  await sync();
  tasks.paused = false;
  await sync();
  const before = writes.length;
  let abortOnCommit = true;
  page.on('request', (request) => {
    if (abortOnCommit && request.url().endsWith('/tasks/control')) failRead = true;
  });
  await btn('暂停 · image.iso').click();
  await ui('.network-notice').filter({ hasText: '操作已确认，等待同步' }).waitFor();
  // The server has agreed, so the row keeps the result while the list catches up.
  await btn('继续 · image.iso').waitFor();
  abortOnCommit = failRead = false;
  await synced();
  await ui('.network-notice').waitFor({ state: 'detached' });
  assert.equal(writes.length, before + 1, 'a confirmed action is never repeated');
  await btn('继续 · image.iso').click();
  await btn('暂停 · image.iso').waitFor();
  await sync();
  Object.assign(file, {
    version: 32,
    state: 'failure',
    error: 'operation_payload_mismatch',
    actions: ['retry', 'remove'],
  });
  await sync();
  await btn('任务详情 · image.iso').click();
  assert.equal(await btn('检查代理设置').count(), 0);
  failOnce = true;
  await btn('重试').click();
  await ui('.network-notice').filter({ hasText: '操作已确认，等待同步' }).waitFor();
  failRead = false;
  await synced();
  await ui('.details h3').filter({ hasText: 'again.iso' }).waitFor();
  const longName = '318040 - photo_1234567890123456789.jpg';
  file.name = longName;
  await sync();
  const heading = ui('.detail-id h3');
  await heading.filter({ hasText: longName }).waitFor();
  assert.equal(await heading.textContent(), longName);
  const suffix = heading.locator('.wrap-filename > span');
  assert.equal(await suffix.textContent(), '56789.jpg');
  assert.equal(await suffix.evaluate((el) => el.getClientRects().length), 1);
  assert.ok(await heading.evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
  file.name = 'again.iso';
  assert.deepEqual(writes.at(-1), { id: 'file', version: 32, action: 'retry' });
  Object.assign(file, {
    version: 34,
    state: 'failure',
    error: 'proxy_auth',
    actions: ['retry', 'remove'],
  });
  retryId = 'evicted';
  await sync();
  await btn('检查代理设置').waitFor();
  await btn('重试').click();
  await page.getByText(/但此任务已不在队列中/).last().waitFor();
  await ui('.details').waitFor({ state: 'detached' });
  Object.assign(file, { name: '', msg: 0, end: 0, actions: [], total: 0, done: 0, rate: 0, from: 'bot' });
  await sync();
  await btn('任务详情 · 频道任务').click();
  assert.doesNotMatch(await ui('.details').innerText(), /NaN|Infinity|#0|名额已满|校验通过/);
  assert.equal(await ui('.details .primary, .details .destructive').count(), 0);
  const beforeDeferred = { ...file };
  Object.assign(file, { state: 'failure', error: 'configured_peer_changed', pendingRetry: 3, pendingIds: [8, 9, 12], from: 'config' });
  await sync();
  await ui('.transfer .progress-cell').filter({ hasText: '待重试 3 条' }).waitFor();
  const blocked = ui(`[data-row-id="${file.id}"] .fail-info .inline-value`);
  assert.equal(await blocked.textContent(), '请核对来源和目标');
  await ui('.details .detail-error').filter({ hasText: '用户名已指向其他聊天' }).waitFor();
  assert.equal(await ui('.details .rec-deferred').textContent(), '待重试 3 条');
  Object.assign(file, { error: 'album_incomplete', missingAlbumIds: [42, 71, 105] });
  await sync();
  const message = '相册消息 #42, #71, #105 暂时读不到，其余已处理。';
  await ui('.details .detail-error').filter({ hasText: message }).waitFor();
  assert.equal(await blocked.textContent(), message);
  delete file.missingAlbumIds;
  await sync();
  await ui('.details .detail-error').filter({ hasText: '相册有消息暂时读不到，其余已处理。' }).waitFor();
  assert.doesNotMatch(await blocked.textContent(), /\{ids\}/);
  // Codes read as sentences. One without its own message stays in the text for reports.
  for (const [error, message] of [
    ['no_channel', '找不到这个频道或群组。请检查链接或编号，并确认当前账号已加入。'],
    ['some_new_code', '操作未完成，请重试。如果一直失败，反馈时请附上错误代码：some_new_code'],
  ]) {
    file.error = error;
    await sync();
    await ui('.details .detail-error').filter({ hasText: message }).waitFor();
  }
  file.error = 'configured_peer_changed';
  await sync();
  await ui('.details .detail-error').filter({ hasText: '用户名已指向其他聊天' }).waitFor();
  assert.equal(await ui('.details .rec-deferred').textContent(), '待重试 3 条');
  Object.assign(file, { state: 'done', error: null, pendingRetry: 2, completed: 0, from: 'config' });
  await sync();
  await ui('.transfer .progress-cell').filter({ hasText: '待重试 2 条' }).waitFor();
  await ui('.details .rec-deferred').filter({ hasText: '下次运行此配置时会重新读取' }).waitFor();
  Object.assign(file, { pendingRetry: 0, skipped: 1 });
  await sync();
  assert.equal(await ui('.transfer.download .progress-cell').textContent(), '已跳过 1 条');
  assert.equal(await ui('.details .detail-numbers').textContent(), '已跳过 1 条');
  await btn('关闭详情').click();
  Object.assign(file, beforeDeferred, { pendingRetry: 0 });
  await sync();
  await ui('.create-button').click();
  await page.getByLabel('消息链接或频道', { exact: true }).fill('https://t.me/minios_news/354');
  failOnce = true;
  await btn('创建任务').click();
  await ui('.network-notice').filter({ hasText: '操作已确认，等待同步' }).waitFor();
  failRead = false;
  await ui('.details').waitFor();
  assert.equal(writes.filter((d) => d.kind === 'download').length, 1);
  assert.deepEqual(writes.find((d) => d.kind === 'download').archive, { order: savedOrder, mode: 'id' });
  assert.equal(writes.filter((d) => d.action === 'retry').length, 2);
  await btn('关闭详情').click();
  await page.setViewportSize({ width: 360, height: 740 });
  await btn('按状态筛选').click();
  const sheet = ui('.info-sheet');
  const globalPause = sheet.getByRole('button', { name: '暂停下载队列' });
  reject = true;
  await globalPause.click();
  await sheet.getByRole('alert').filter({ hasText: '任务状态已改变' }).waitFor();
  await snap('14a-mobile-refused');
  await btn('关闭概览').click();
  await sheet.waitFor({ state: 'detached' });
  // Nothing was dealt with yet, so the list takes the message over.
  await ui('.queue-messages .task-error').waitFor();
  await btn('按状态筛选').click();
  reject = false;
  await sheet.locator('.task-error').getByRole('button', { name: '重试' }).click();
  await sheet.getByRole('button', { name: '恢复下载队列' }).waitFor();
  await ui('.task-error').waitFor({ state: 'detached' });
  assert.ok(await ui('.notice.shown').isHidden());
  // The button answers at once. Cut the connection only after the server has agreed and the list is current.
  const resumed = page.waitForResponse((r) => r.url().endsWith('/api/tasks/control'));
  await sheet.getByRole('button', { name: '恢复下载队列' }).click();
  await globalPause.waitFor();
  await resumed;
  await sync();
  failRead = true;
  await sheet.getByRole('alert').filter({ hasText: '暂时无法连接下载器' }).waitFor();
  assert.ok(await globalPause.isDisabled());
  await snap('14-mobile-offline');
  failRead = false;
  await sheet.locator('.pause-global:enabled').waitFor();
  await page.keyboard.press('Escape');
  await sheet.waitFor({ state: 'detached' });
  Object.assign(file, { actions: ['pause'], version: 41 });
  await sync();
  await btn('任务详情 · 频道任务').click();
  await ui('.job-sheet').getByRole('button', { name: '暂停', exact: true }).click();
  await ui('.job-sheet').getByRole('button', { name: '继续', exact: true }).waitFor();
  await page.keyboard.press('Escape');
  await ui('.job-sheet').waitFor({ state: 'detached' });
  await btn(/任务详情 · News/).click();
  await ui('.job-sheet .details').waitFor();
  await btn('移除记录').click();
  await ui('dialog[open]').waitFor();
  await snap('13-mobile-confirm');
  await page.keyboard.press('Escape');
  await ui('dialog[open]').waitFor({ state: 'detached' });
  assert.ok(await ui('.job-sheet').isVisible());
  await btn('移除记录').click();
  await ui('dialog[open]').waitFor();
  await page.context().clearCookies();
  await page.getByRole('heading', { name: '解锁下载器' }).waitFor();
  assert.equal(
    await ui('.details,.bottom-dialog,dialog,.notice-wrap,.transfer,.account-menu').count(),
    0,
  );
  await page.waitForFunction(
    () => ![document.body, document.documentElement].some((el) => el.style.overflow === 'hidden'),
  );
  assert.equal(await page.evaluate(() => getComputedStyle(document.body).overflowY === 'hidden'), false);
  console.log(
    'Task snapshot version, refresh, capabilities, timing, confirmation and lock checks passed',
  );
};
