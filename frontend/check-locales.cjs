// Keep the offline bundle complete, including uncommon errors and parameterized messages.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { settingsText } = require('./src/settingsModel.js');
const src = path.join(__dirname, 'src');
const english = require('./src/locales/en.json');
const keys = Object.keys(english).sort();
const slots = (value) => (value.match(/\{[A-Za-z]\w*\}/g) || []).sort();

for (const code of ['en', 'zh', 'ru', 'uk']) {
  const messages = require('./src/locales/' + code + '.json');
  assert.deepEqual(Object.keys(messages).sort(), keys, 'Mismatched message keys in ' + code);
  for (const key of keys) {
    const label = code + ' / ' + key;
    const value = messages[key];
    assert.ok(typeof value === 'string' && value.trim(), 'Missing translation for ' + label);
    assert.deepEqual(slots(value), slots(english[key]), 'Inconsistent parameters in ' + label);
    if (code !== 'zh') assert.doesNotMatch(value, /\p{Script=Han}/u, label);
  }
  const { validate } = settingsText((key) => messages[key]);
  const original = { formats: {}, web: true, hasWebSecret: true };
  const change = (webSecret) => validate({ ...original, webSecret }, original);
  for (const value of ['', '12345678', '1234567🔐']) assert.equal(change(value), null, code);
  for (const value of ['1234567', '123456🔐'])
    assert.deepEqual(change(value), ['web', messages['validate.secret']], code);
  for (const key of ['validate.secret', 'web.passwordHint', 'error.short_web_secret'])
    assert.match(messages[key], /\b8\b/, code + ' / ' + key);
}

// Also check keys in option tables, ternaries, notices, page metadata and JSX.
// Treat a quoted "namespace.key" inside a known catalog namespace as a reference.
const namespaces = new Set(keys.map((key) => key.split('.')[0]));
function check(key) {
  assert.ok(Object.hasOwn(english, key), 'Unknown message key ' + key);
}
for (const file of fs.readdirSync(src).filter((f) => /\.jsx?$/.test(f))) {
  const source = fs.readFileSync(path.join(src, file), 'utf8');
  for (const [, key] of source.matchAll(/['"]([a-z]\w*\.[a-z]\w*)['"]/g))
    if (namespaces.has(key.split('.')[0])) check(key);
  for (const [, key] of source.matchAll(/(?:\bt\(\s*|<Message\s+id=)['"]([\w.]+)['"](?!\s*\+)/g))
    check(key);
}
for (const kind of ['all', 'download', 'forward', 'listen']) {
  check('kind.' + kind);
  check('tab.' + kind);
  if (kind !== 'all') check('state.' + kind);
}
for (const state of ['all', 'active', 'waiting', 'paused', 'failure', 'done', 'stopped'])
  check('state.' + state);
for (const action of ['pause', 'resume', 'retry', 'stop', 'remove', 'check']) check('common.' + action);
console.log('Validated four Web locales with ' + keys.length + ' messages each.');
