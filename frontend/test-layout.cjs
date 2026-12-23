// Use the same queue snapshot API as the race tests. No account or live media is needed.
const assert = require('node:assert/strict');

module.exports = async function layout({ page, active, render, languages, snap }) {
  const ui = (s) => page.locator(s);
  const row = (id) => ui('[data-row-id="' + id + '"] .transfer-body');
  const list = ui('.all-batches');
  const detail = ui('.inspector .detail-scroll');
  const top = (el) => el.evaluate((node) => node.scrollTop);
  const settle = () =>
    page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  async function size(width, height) {
    await page.setViewportSize({ width, height });
    await settle();
  }
  async function checkViewport() {
    const errors = await page.evaluate(() => {
      const errors = [];
      const doc = document.scrollingElement;
      if (doc.scrollTop || doc.scrollHeight > innerHeight + 1 || doc.scrollWidth > innerWidth + 1)
        errors.push(['document', doc.scrollTop, doc.scrollHeight, doc.scrollWidth]);
      const main = document.querySelector('.workspace-main').getBoundingClientRect();
      if (main.width < innerWidth * 0.9 - 1) errors.push('unfilled workspace');
      for (const el of document.querySelectorAll(
        '.masthead,.list-head,.create-button,.queue-foot,.all-batches,.inspect-rail,.inspector .detail-actions',
      )) {
        const rect = el.getBoundingClientRect();
        if (
          rect.top < -1 ||
          rect.bottom > innerHeight + 1 ||
          !rect.height ||
          el.scrollWidth > el.clientWidth + 1
        )
          errors.push([el.className, rect.top, rect.bottom, el.scrollWidth, el.clientWidth]);
      }
      return errors;
    });
    assert.deepEqual(errors, [], JSON.stringify([page.viewportSize(), errors]));
  }

  const file = {
    ...active,
    id: 'iso',
    name: 'minios-noble-xfce-amd64.iso',
    channel: 'MiniOS News',
    total: 1130.8,
    done: 428,
    verified: 416,
    rate: 12.8,
  };
  const waiting = (id, name, channel, msg, total) => ({
    ...active,
    id,
    name,
    channel,
    msg,
    end: msg,
    total,
    state: 'waiting',
    done: 0,
    verified: 0,
    rate: 0,
    actions: ['pause', 'stop'],
  });
  const sample = [
    file,
    {
      ...active,
      id: 'watch',
      name: '',
      kind: 'listen',
      channel: 'Release Notes',
      dest: 'Archive',
      from: 'bot',
      mode: 'copy',
      cursor: 206,
      last: 60,
      msg: 0,
      total: 0,
      done: 12,
      rate: 0,
    },
    { ...waiting('film', 'studio-tour.mp4', 'Field Notes', 81, 362.4), from: 'bot' },
    { ...waiting('audio', 'evening-session.flac', 'Live Sessions', 24, 58.3), from: 'config' },
    {
      ...waiting('archive', 'sample-images.zip', 'Photo Library', 63, 720),
      state: 'paused',
      done: 156,
      verified: 156,
      actions: ['resume', 'stop'],
    },
    {
      ...waiting('guide', 'quick-start.pdf', 'MiniOS News', 353, 8.5),
      state: 'done',
      completed: 1,
      done: 8.5,
      verified: 8.5,
      actions: ['remove'],
    },
  ];
  const show = (jobs, paused = false) =>
    render({
      jobs,
      paused,
      samples: [7.8, 9.9, 11, 10.2, 11.9, 13.4, 12.8].map((v, i) => [100 + i, v]),
    });
  await size(1440, 900);
  await show(sample);
  await row('iso').click();
  await ui('.diagnostic summary').click();
  await page.mouse.move(1, 1);
  await checkViewport();
  await snap('15-queue-zh');
  await languages.select('en');
  await snap('15b-queue-en');
  await ui('.details header button').click();

  const saved = {
    ...waiting('saved', 'movie.mp4', 'Field Notes', 83, 1250),
    state: 'paused',
    done: 312.5,
    restoredProgress: true,
    actions: ['resume', 'stop'],
  };
  await show([saved]);
  await row('saved').click();
  const resumed = { ...saved, state: 'active', actions: ['pause', 'stop'] };
  for (const state of ['paused', 'waiting', 'active']) {
    if (state !== 'paused') await show([{ ...resumed, state }]);
    const note = state === 'paused' ? 'Verify on resume' : 'Awaiting verification';
    for (const view of [row('saved'), detail]) {
      const text = await view.innerText();
      assert.match(text, /312\.5 \/ 1250\.0 MiB/);
      assert.match(text, /25%/);
      assert.equal(await view.getByRole('progressbar').getAttribute('aria-valuenow'), '25');
      assert.ok(text.includes('Saved progress · ' + note), text);
      assert.doesNotMatch(text, /MiB\/s/);
    }
    assert.match(await detail.innerText(), /Unverified/);
  }
  // The first worker report can correct the saved byte count downwards.
  await show([{ ...resumed, restoredProgress: false, done: 300, verified: 296, rate: 5 }]);
  for (const view of [row('saved'), detail]) {
    const text = await view.innerText();
    assert.match(text, /300\.0 \/ 1250\.0 MiB/);
    assert.equal(await view.getByRole('progressbar').getAttribute('aria-valuenow'), '24');
    assert.match(text, /5\.0 MiB\/s/);
    assert.doesNotMatch(text, /Saved progress|Unverified/);
  }
  assert.match(await detail.innerText(), /296\.0 MiB/);
  await ui('.details header button').click();
  await show([saved]);
  for (const lang of ['ru', 'uk', 'zh', 'en']) {
    await size(320, 568);
    await languages.select(lang === 'zh' ? 'zh-CN' : lang);
    const label = require('./src/locales/' + lang + '.json')['tasks.restoredProgress'];
    const note = row('saved').getByText(label, { exact: true });
    await note.waitFor();
    for (const [width, height] of [[320, 568], [880, 540]]) {
      await size(width, height);
      await checkViewport();
      assert.ok(await note.evaluate((el) =>
        el.scrollWidth <= el.clientWidth + 1 &&
        el.scrollHeight <= 2 * parseFloat(getComputedStyle(el).lineHeight) + 1,
      ), 'Progress note should fit in two lines at ' + width + 'px in ' + lang);
    }
  }

  const long = Array.from({ length: 70 }, (_, i) =>
    waiting('row-' + i, 'clip-' + i + '.mp4', 'Video archive', i + 1, 200),
  );
  await show([file, ...long]);
  await size(1920, 1080);
  await checkViewport();
  await size(1366, 768);
  await checkViewport();
  const overview = ui('.rail-inner');
  assert.equal(await overview.evaluate((node) => node.scrollHeight <= node.clientHeight + 1), true);
  await size(1024, 600);
  await row('iso').click();
  await ui('.diagnostic summary').click();
  await checkViewport();

  const positions = () =>
    page.evaluate(() =>
      ['.masthead', '.list-head', '.queue-foot', '.details header', '.detail-actions'].map(
        (s) => document.querySelector(s).getBoundingClientRect().top,
      ),
    );
  // Clicking the disclosure can scroll it into view on a short screen.
  await detail.evaluate((node) => node.scrollTo(0, 0));
  await settle();
  const initial = await positions();
  const wheel = async (el, distance) => {
    const box = await el.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, distance);
    await page.waitForFunction((node) => node.scrollTop > 0, await el.elementHandle());
    await settle();
  };
  await wheel(list, 640);
  const offset = await top(list);
  assert.equal(await top(detail), 0);
  await wheel(detail, 500);
  const detailOffset = await top(detail);
  assert.ok(detailOffset > 0);
  await show([{ ...file, done: 429 }, ...long]);
  assert.equal(await top(detail), detailOffset);
  assert.equal(await top(list), offset);
  assert.deepEqual(await positions(), initial);
  await languages.select('ru');
  assert.equal(await top(list), offset);
  await checkViewport();
  await snap('16-independent-panes');
  await languages.select('en');
  await row('row-8').click();
  assert.equal(await top(detail), 0);
  assert.equal(await top(list), offset);
  await ui('.details header button').click();

  await list.focus();
  await page.keyboard.press('End');
  await page.waitForFunction(
    (node) => node.scrollTop + node.clientHeight >= node.scrollHeight - 1,
    await list.elementHandle(),
  );
  await row('row-69').click();
  await checkViewport();
  await ui('.details header button').click();
  await ui('.filter-state.waiting').click();
  assert.equal(await top(list), 0);
  await ui('.batch.waiting .fold').click();
  assert.equal(await row('row-69').count(), 0);
  await ui('.batch.waiting .fold').click();
  await row('row-69').scrollIntoViewIfNeeded();
  await ui('.finder input').fill('clip-2');
  assert.equal(await top(list), 0);
  await ui('.clear-all').click();
  await show([], true);
  await ui('.empty-state').waitFor();
  await checkViewport();
  await show([file, ...long], true);
  for (const [width, height] of [
    [1280, 720],
    [880, 540],
    [879, 540],
    [720, 360],
    [390, 844],
    [320, 568],
  ]) {
    await size(width, height);
    await checkViewport();
  }
  await languages.select('uk');
  await checkViewport();
  await snap('17-mobile-queue');
  await row('iso').click();
  await ui('.job-sheet .details').waitFor();
  await page.keyboard.press('Escape');
  await ui('.job-sheet').waitFor({ state: 'detached' });
  await checkViewport();
  await show([file, ...long]);
  await size(460, 320);
  await ui('.mini-search').click();
  await ui('.finder input').fill('clip');
  await checkViewport();
  assert.ok(await list.evaluate((node) => node.clientHeight >= 100));
  await ui('.finder input').fill('');
  await ui('.mini-search').click();
  await languages.select('auto');
  await size(1400, 900);
};
