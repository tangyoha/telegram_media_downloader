import assert from 'node:assert/strict';
import { test } from 'node:test';
import { actionFor, isScan, jobText, noData, openTotal, watching } from './jobs.js';

const t = (key, values = {}) => key + Object.values(values).map((v) => ':' + v).join('');
const text = jobText(t, 'en');
const job = {
  kind: 'download', from: 'web', range: 'one', state: 'active', channel: 'News', peer: '-100', name: '64 - a.jpg',
  msg: 3, end: 0, total: 2.6, done: 2.5, rate: 0.4, files: 45, completed: 40, skipped: 0,
};
const scan = { ...job, range: 'channel' };

test('a channel download reports what it saved until the task ends', () => {
  assert.equal(text.pair(scan), 'tasks.got:40 · 2.5 MiB');
  assert.equal(text.pair(scan, true), 'tasks.got:40');
  assert.equal(text.pair(job, true), '2.5 / 2.6 MiB');
  // Files already on disk count as bytes but not as downloads.
  const existing = { ...scan, completed: 0, skipped: 9, done: 3000, state: 'paused', results: { existing: 9 } };
  assert.equal(text.extra(existing), 'tasks.skipped:9');
  assert.equal(text.extra({ ...existing, results: { existing: 0, filtered: 9 } }), '2.93 GiB');
  for (const state of ['paused', 'stopped', 'failure']) assert.ok(openTotal({ ...scan, state }), state);
  assert.ok(!openTotal({ ...scan, state: 'done' }));
  assert.equal(text.pair({ ...scan, state: 'done', done: 2.6 }), '2.6 / 2.6 MiB');
  assert.equal(text.pair({ ...scan, done: 0, completed: 0 }), 'tasks.got:0');
  assert.equal(text.pair({ ...scan, state: 'waiting', done: 0, completed: 0, files: 5 }), 'tasks.waitInfo');
});

test('a channel download keeps the channel as its title', () => {
  assert.equal(text.title(scan), 'News');
  assert.equal(text.title({ ...scan, state: 'done' }), 'News');
  assert.equal(text.title(job), '64 - a.jpg');
});

test('config rules and bot ranges have an open total, single messages do not', () => {
  assert.ok(isScan({ ...job, from: 'config' }));
  assert.ok(isScan({ ...job, from: 'bot', msg: 5, end: 90 }));
  // A file sent to the bot keeps its inbox ID and has no end.
  assert.ok(!isScan({ ...job, from: 'bot', msg: 512, end: 0 }));
  assert.ok(!isScan({ ...job, from: 'bot', msg: 0, end: 0 }));
  assert.ok(isScan({ ...job, from: 'bot', range: 'channel', msg: 1, end: 0 }));
  assert.ok(!isScan({ ...job, from: 'bot', msg: 5, end: 5 }));
  assert.ok(!isScan(job));
  assert.ok(!isScan({ ...scan, kind: 'forward' }));
  assert.equal(text.pair(job), '2.5 / 2.6 MiB');
});

test('a transfer without data says so instead of showing zero speed', () => {
  const idle = { ...job, done: 0, rate: 0 };
  assert.ok(noData(idle));
  assert.equal(text.pace(idle), 'tasks.noData');
  assert.equal(text.pace(job), '0.4 MiB/s');
  assert.equal(text.pace({ ...job, rate: 0 }), '0.0 MiB/s');
  assert.ok(!noData({ ...idle, state: 'paused' }));
  assert.equal(text.pace(idle, true), '0.0 MiB/s');
});

test('a followed channel waits for new messages only after a whole pass', () => {
  const follow = { ...scan, follow: true, state: 'waiting', actions: ['pause', 'stop', 'check'] };
  assert.ok(watching(follow));
  assert.equal(text.status(follow), 'listener.ready');
  assert.equal(actionFor(follow), 'pause');
  // Files from before a restart are only in the records.
  assert.equal(text.pair({ ...follow, completed: 0, done: 0, results: { saved: 5, existing: 0 } }), 'tasks.got:5');
  assert.equal(text.pair({ ...follow, completed: 0, done: 0 }), 'tasks.got:0');
  const queued = { ...follow, actions: ['pause', 'stop'] };
  assert.ok(!watching(queued));
  assert.equal(text.status(queued), 'state.waiting');
  assert.equal(actionFor({ ...scan, state: 'done', actions: ['remove', 'check'] }), 'check');
});
