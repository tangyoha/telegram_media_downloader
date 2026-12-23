import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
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
