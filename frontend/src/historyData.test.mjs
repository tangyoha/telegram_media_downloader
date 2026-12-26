import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createTopicColorCache, historyCsv, topicColors } from './historyData.js';

test('returning to a job preserves its topic colors and evicts only the least recently used job', () => {
  const colors = createTopicColorCache(2);
  const rows = [{ id: 3 }, { id: 254467 }];
  const reversed = [...rows].reverse();
  const first = colors('A', rows);
  const second = colors('B', reversed);
  assert.notEqual(first.get(3), second.get(3));
  assert.equal(colors('A', reversed), first);
  colors('C', rows);
  assert.equal(colors('A', reversed), first);
  assert.deepEqual(colors('B', rows), first);
});

test('topic colors stay distinct across palette collisions, expansion and rank changes', () => {
  const rows = [3, 267717, 254467, 5, ...Array.from({ length: 96 }, (_, i) => 7000 + 7 * i)].map((id) => ({ id }));
  const first = topicColors(rows.slice(0, 4));
  assert.notEqual(first.get(3), first.get(254467));
  const all = topicColors([...rows].reverse(), first);
  assert.equal(first.size, 4);
  assert.equal(new Set(all.values()).size, rows.length);
  for (const [id, color] of first) assert.equal(all.get(id), color);
  assert.equal(topicColors(rows, all), all);
});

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
