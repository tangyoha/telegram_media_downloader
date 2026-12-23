import assert from 'node:assert/strict';
import { test } from 'node:test';
import { historyCsv } from './historyData.js';

const selected = ['saved', 'existing', 'filtered', 'failed'].map((status, index) => ({
  status,
  id: index + 1,
  name: 'secret.txt',
  topicId: 19,
  topicName: '=cmd()',
  path: '@photos/secret.txt',
}));
const options = {
  selected,
  total: selected.length,
  params: { history: 'a'.repeat(32), status: 'all', topic: 19, query: 'secret', reason: '' },
  channel: 'example',
  forum: true,
  signal: new AbortController().signal,
  locale: 'en',
  t: (key) => key,
};

test('CSV separates actual and expected topic paths and escapes spreadsheet formulas', async () => {
  const text = await (await historyCsv(options)).text();
  const [header, ...rows] = text.trimEnd().split('\r\n');
  assert.match(header, /"topicDetails.actual","topicDetails.expected"$/);
  assert.equal(rows.length, selected.length);
  for (const [i, row] of rows.entries()) {
    assert.ok(row.includes('"19","\'=cmd()","records.' + selected[i].status + '"'));
    const safe = '"\'@photos/secret.txt"';
    assert.ok(row.endsWith(i < 2 ? safe + ',""' : '"",' + safe));
  }
});

test('hidden downloads omit filenames and paths, ordinary channel exports keep their columns', async () => {
  const hidden = await (await historyCsv({ ...options, hideFileName: true })).text();
  assert.doesNotMatch(hidden, /secret|@photos|topicDetails\.actual|topicDetails\.expected/);
  assert.match(hidden, /topicDetails\.topicId/);
  const plain = await (await historyCsv({ ...options, forum: false })).text();
  assert.doesNotMatch(plain, /topicDetails|@photos/);
  assert.match(plain, /secret\.txt/);
});

test('exporting all matches retains the topic and query across pages and rejects duplicate messages', async (ctx) => {
  const seen = [];
  let duplicate = false;
  ctx.mock.method(globalThis, 'fetch', async (_, init) => {
    const body = JSON.parse(init.body);
    seen.push(body);
    const start = duplicate ? 0 : body.offset;
    return Response.json({ items: selected.slice(start, start + 2), total: 4 });
  });
  const all = { ...options, selected: [] };
  assert.equal(await (await historyCsv(all)).text(), await (await historyCsv(options)).text());
  assert.deepEqual(
    seen,
    [0, 2].map((offset) => ({ action: 'page', ...all.params, offset, limit: 100 })),
  );
  duplicate = true;
  await assert.rejects(historyCsv(all), /history_changed/);
});
