import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { jobText } from './jobs.js';
import * as model from './settingsModel.js';

const fixture = new URL('../../tests/fixtures/download_model.json', import.meta.url);
const { links, invalidLinks, folders } = JSON.parse(readFileSync(fixture, 'utf8'));

test('switching from a message link to the full channel keeps the Telegram peer', () => {
  for (const [link, peer, msg, topic] of links) {
    assert.deepEqual(model.parseMessageLink(link), { peer, msg, topic }, link);
  }
  for (const link of invalidLinks) assert.equal(model.parseMessageLink(link), null, link);
});

test('archive examples reserve ID folders, including IDs of unselected topics', () => {
  for (const [id, name, mode, expected] of folders) {
    assert.deepEqual(model.topicFolders([{ id, name }], mode), [expected], name);
  }
});

test('archive examples disambiguate sanitized names and truncate on UTF-8 boundaries', () => {
  const names = ['A/B', 'a_b (2)', 'a:b', '风'.repeat(54)];
  const items = names.map((name, i) => ({ id: [1, 3, 2, 4][i], name }));
  assert.deepEqual(model.topicFolders(items, 'name'), ['A_B', 'a_b (2)', 'a_b (2)_2', '风'.repeat(53)]);
});

test('archive collisions fold sharp s and final sigma while keeping dotless i distinct', () => {
  const names = ['Straße', 'STRASSE', 'ΟΣ', 'οσ', 'ı', 'I'];
  const items = names.map((name, i) => ({ id: i + 1, name }));
  assert.deepEqual(model.topicFolders(items, 'name'), ['Straße', 'STRASSE (2)', 'ΟΣ', 'οσ (4)', 'ı', 'I']);
});

test('finished downloads without history report skipped files even without a file count', () => {
  const { pair } = jobText((key, args) => args?.n ? key + ':' + args.n : key, 'en');
  const job = { kind: 'download', state: 'done', skipped: 3, completed: 0, files: 1 };
  assert.equal(pair(job), 'tasks.skipped:3');
  assert.equal(pair({ ...job, files: 0 }), 'tasks.skipped:3');
  assert.equal(pair({ ...job, total: 10 }), 'tasks.skipped:3');
  for (const patch of [{ completed: 1 }, { state: 'waiting' }, { history: 'saved' }, { pendingRetry: 1 }])
    assert.equal(pair({ ...job, ...patch }), 'tasks.files');
});

test('a task that is still asking Telegram is not described as queued', () => {
  const { status } = jobText((key) => key, 'en');
  const job = { kind: 'download', state: 'waiting' };
  assert.equal(status(job), 'state.waiting');
  assert.equal(status({ ...job, lookingUp: true }), 'tasks.lookingUp');
  assert.equal(status({ kind: 'forward', state: 'active', lookingUp: true }), 'tasks.lookingUp');
});
