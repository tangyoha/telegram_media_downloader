import assert from 'node:assert/strict';
import test from 'node:test';
import { newChannel, settingsText } from './settingsModel.js';

test('the end-of-history cursor can be preserved or reset but not entered as a message ID', () => {
  const { channelError } = settingsText((key) => key);
  const end = '2147483648';
  const saved = { ...newChannel, id: 'source', from: end };
  assert.equal(channelError({ ...saved, filter: 'id > 0' }, [], saved), '');
  assert.equal(channelError({ ...saved, from: '2147483647' }, [], saved), '');
  assert.equal(channelError(saved, []), 'validate.range');
  for (const row of [{ id: 'other' }, { from: '2147483649' }, { to: end }, { limit: end }])
    assert.equal(channelError({ ...saved, ...row }, [], saved), 'validate.range');
});
