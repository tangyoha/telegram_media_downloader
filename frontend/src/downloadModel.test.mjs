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
    assert.equal(model.topicFolder({ id, name }, mode), expected, name);
  }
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

test('a chat link gives its username or ID', () => {
  assert.equal(model.parseChatLink('https://t.me/c/2153483156'), '-1002153483156');
  assert.equal(model.parseChatLink('https://t.me/minios_news/'), 'minios_news');
  for (const link of ['https://t.me/+AbCdEf123', 'https://t.me/minios_news/123/'])
    assert.equal(model.parseChatLink(link), undefined);
});
