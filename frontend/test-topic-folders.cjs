// Check the selectable modes and path sample without any Telegram state.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const esbuild = require('esbuild');
const model = esbuild.buildSync({
  entryPoints: [path.join(__dirname, 'src/settingsModel.js')],
  platform: 'node', format: 'cjs', bundle: true, write: false,
});
const api = {};
new Function('module', 'exports', model.outputFiles[0].text)(api, {});
const { sampleName, settingsText } = api.exports;
const config = { save: 'D:\\Downloads', date: '%Y', name: ['message_id'], sep: ' - ' };
for (const lang of ['zh','en','ru','uk']) {
  const dict = JSON.parse(fs.readFileSync(path.join(__dirname, 'src/locales', lang + '.json'), 'utf8'));
  const { prefixNames } = settingsText((k) => dict[k]);
  const names = ['topic','topic_id','topic_title'].map((id) => prefixNames[id]);
  assert.ok(names.every(Boolean) && new Set(names).size === 3);
  assert.ok(dict['naming.topicMode'] && dict['naming.topicHint']);
}
for (const [id, expected] of [['topic','MiniOS_41'],['topic_id','41'],['topic_title','MiniOS']]) {
  assert.equal(sampleName({ ...config, dir: ['chat_title', id, 'media_type'] }),
    ['D:\\Downloads', 'MiniOS News', expected, 'document', '354.iso'].join('\\'));
}
assert.equal(sampleName({ ...config, dir: [] }), 'D:\\Downloads\\354.iso');
console.log('Topic naming preview passed for three modes, four locales and the flat layout.');

module.exports = async function testTopicSettings({ page, get, btn, title, text, read }) {
  const section = '目录与命名';
  const add = '添加话题名_编号';
  const mode = get('combobox', '话题文件夹命名');
  const preview = page.locator('.path-example code');
  const defaults = ['chat_title', 'media_datetime'];
  const modes = [
    ['topic', '话题名_编号', 'MiniOS_41'],
    ['topic_id', '仅话题编号', '41'],
    ['topic_title', '仅话题名', 'MiniOS'],
  ];
  const savedDirs = async () => {
    const response = await page.request.get(new URL('/api/settings', page.url()).href);
    assert.equal(response.status(), 200);
    return (await response.json()).settings.dir;
  };
  const checkPreview = async (folder) => {
    const parts = (await preview.innerText()).split(/[\/]/);
    assert.equal(parts[parts.indexOf('MiniOS News') + 1], folder);
  };
  const save = async (before, dirs) => {
    assert.ok(read() === before, 'A draft changed config.yaml before saving');
    await btn('保存更改');
    await text('已与 config.yaml 同步');
    assert.ok(/^file_path_prefix:/m.test(read()), 'The saved directory order is missing from config.yaml');
    await page.reload();
    await title(section);
    assert.deepEqual(await savedDirs(), dirs);
  };

  await btn(section);
  await title(section);
  assert.deepEqual(await savedDirs(), defaults);
  assert.equal(await mode.count(), 0);
  const baselinePreview = await preview.innerText();
  for (const [id, label, folder] of modes) {
    const before = read();
    if (id === 'topic') {
      await btn(add);
    } else {
      await mode.click();
      await get('option', label).click();
    }
    await mode.getByText(label, { exact: true }).waitFor();
    await checkPreview(folder);
    await save(before, ['chat_title', id, 'media_datetime']);
    await mode.getByText(label, { exact: true }).waitFor();
    await checkPreview(folder);
    assert.equal(await get('button', add).count(), 0);
  }
  const before = read();
  await btn('移除仅话题名');
  await save(before, defaults);
  await get('button', add).waitFor();
  assert.equal(await mode.count(), 0);
  assert.equal(await preview.innerText(), baselinePreview);
  console.log('Topic naming choices, preview, save, reload and removal passed');
};
