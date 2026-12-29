import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyPreset, error, hasTopicRule, keptTopics, parse, serialize, topicSelection } from './filterRules.js';

test('topic bindings follow actual fields in visual and raw filters, never literal text', () => {
  for (const expr of [
    'topic_id == 42',
    'topic_id == 42 && (id == 101 || id == 102)',
    "caption == 'topic_id' && (message_thread_id == 42 || id == 101)",
    "caption == 'ordinary' || topic_id >= 2 && id < 90",
  ]) assert.equal(hasTopicRule(expr), true, expr);
  for (const expr of [
    "caption == 'topic_id'",
    "caption == r'(?i).*topic_id.*' && (id == 101 || id == 102)",
    "file_name == 'message_thread_id' || id == 2 && caption == 'topic_id == 42'",
    'caption == "topic_id"',
    'other_topic_id == 42',
  ]) assert.equal(hasTopicRule(expr), false, expr);
});

test('selected topics compile to numeric comparisons and survive a template change', () => {
  const preset = parse("media_type == 'audio'").rows;
  for (const op of ['==', '!=']) {
    const expr = op === '==' ? '(topic_id == 42 || topic_id == 18)' : '(topic_id != 42 && topic_id != 18)';
    const row = { field: 'topic_id', op, value: ['42', '18'], unit: '' };
    assert.equal(serialize([row]), expr);
    assert.deepEqual(parse(expr).rows, [row]);
    assert.equal(applyPreset(parse(expr + ' && id > 2'), preset).draft, expr + " && media_type == 'audio'");
  }
  // Alternatives remain alternatives. The visual editor cannot show the last one.
  for (const [expr, topics, visual] of [
    ['topic_id == 42 || topic_id == 18', '(topic_id == 42 || topic_id == 18)', true],
    ['topic_id < 10 || topic_id > 20 || id == 5', '(topic_id < 10 || topic_id > 20)', false],
  ]) {
    const { draft, model } = applyPreset(parse(expr), preset);
    assert.equal(draft, topics + " && media_type == 'audio'");
    assert.deepEqual(parse(draft), visual ? model : null);
    assert.equal(!!model, visual);
    const again = applyPreset(parse(draft) || keptTopics(draft), parse('id > 2').rows).draft;
    assert.equal(again, topics + ' && id > 2');
  }
  for (const value of [[], ['0'], ['42', '42'], ['x'], ['2147483648'], ['1 || id > 3']]) {
    assert.ok(error({ field: 'topic_id', op: '==', value }));
  }
  assert.ok(error({ field: 'topic_id', op: '>', value: ['1', '2'] }));
  assert.equal(serialize(parse('topic_id >= 0').rows), 'topic_id >= 0');
});

test('topic shortcut preserves unrelated conditions and defers complex rules to the editor', () => {
  const simple = topicSelection('id >= 2 && topic_id == 1');
  assert.deepEqual(simple.ids, ['1']);
  assert.equal(simple.withIds(['1']), 'id >= 2 && topic_id == 1');
  assert.equal(simple.withIds(['42', '18']), '(topic_id == 42 || topic_id == 18) && id >= 2');
  assert.equal(simple.withIds([]), 'id >= 2');
  assert.equal(topicSelection('').withIds(['1']), 'topic_id == 1');
  const compact = "caption!='x' and (topic_id==42 or topic_id==18)";
  assert.equal(topicSelection(compact).withIds(['42', '18']), compact);
  assert.equal(
    topicSelection(compact).withIds(['18', '42']),
    "(topic_id == 18 || topic_id == 42) && caption != 'x'",
  );
  assert.equal(topicSelection('id>=2').withIds([]), 'id>=2');
  for (const expr of ['topic_id != 42', 'topic_id == 0', 'topic_id == 2 || id >= 4', 'custom()'])
    assert.equal(topicSelection(expr), null);
});

test('one-of lists group equality with OR and exclusion with AND', () => {
  const rows = [
    { field: 'media_type', op: '==', value: ['photo', 'video'], unit: '' },
    { field: 'file_extension', op: '!=', value: ['avi', 'mkv'], unit: '' },
    { field: 'file_size', op: '<=', value: '100', unit: 'MB' },
  ];
  assert.equal(
    serialize(rows),
    "(media_type == 'photo' || media_type == 'video') && (file_extension != 'avi' && file_extension != 'mkv') && file_size <= 100MB",
  );
  for (const join of ['and', 'or']) assert.deepEqual(parse(serialize(rows, join)), { rows, join });
});

test('quoted text with operator tokens and regex punctuation stays literal', () => {
  const value = "O'Brien (*.*) + and || && \\x27";
  for (const op of ['contains', 'excludes', '==', '!=']) {
    const row = { field: 'caption', op, value, unit: '' };
    const expr = serialize([row]);
    assert.deepEqual(parse(expr).rows, [row]);
  }
});

test('valid dates serialize to local midnight and incomplete conditions are rejected', () => {
  const row = { field: 'message_date', op: '>=', value: '2024-02-29', unit: '' };
  assert.equal(serialize([row]), 'message_date >= 2024-02-29 00:00:00');
  assert.deepEqual(parse(serialize([row])).rows, [row]);
  assert.ok(error({ ...row, value: '2026-02-29' }));
  for (const invalid of [
    { field: 'topic_id', op: '==', value: '' },
    { field: 'file_size', op: '<', value: '999999999999', unit: 'GB' },
    { field: 'media_type', op: '==', value: [] },
    { field: 'file_extension', op: '==', value: ['.txt'] },
  ])
    assert.ok(error(invalid));
});

test('arbitrary regex and mixed logic stay in raw expression mode', () => {
  for (const expr of [
    "caption == r'(?i).*abc.*'",
    "file_name == 'A' || id == 1 && topic_id == 5",
    'sender_id == 42',
    'media_duration > 1.5',
    'file_size <= 10MB)',
    "caption == '" + '🙂'.repeat(2048) + "'",
  ])
    assert.equal(parse(expr), null);
  assert.deepEqual(parse(''), { rows: [], join: 'and' });
});
