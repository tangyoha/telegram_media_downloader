require('./check-locales.cjs');
const fs = require('node:fs');
const path = require('node:path');
const { buildSync } = require('esbuild');
const out = path.resolve(__dirname, '../module/static/app');
fs.mkdirSync(out, { recursive: true });
const { metafile } = buildSync({
  metafile: true,
  entryPoints: ['src/App.jsx'],
  outfile: path.join(out, 'app.js'),
  bundle: true,
  minify: true,
  format: 'iife',
  target: 'es2020',
  legalComments: 'inline',
  define: { 'process.env.NODE_ENV': '"production"' },
});
fs.copyFileSync('index.html', path.join(out, 'index.html'));
fs.cpSync('art', path.join(out, 'art'), { recursive: true });
// Keep runtime attribution aligned with transitive dependencies included by esbuild.
const packages = new Set();
for (const file of Object.keys(metafile.inputs)) {
  const match = file.replaceAll('\\', '/').match(/^(.*node_modules\/)((?:@[^/]+\/)?[^/]+)\//);
  if (match) packages.add(match[1] + match[2]);
}
const notes = [...packages].sort().map((dir) => {
  const n = dir.split('node_modules/').pop();
  const license = fs.readdirSync(dir).find((s) => s.startsWith('LICENSE'));
  if (!license) throw new Error('Missing license for ' + n);
  return n + '\n' + fs.readFileSync(path.join(dir, license), 'utf8');
});
notes.push(fs.readFileSync('ARTWORK.md', 'utf8'));
fs.writeFileSync(path.join(out, 'notices.txt'), notes.join('\n\n').replace(/\r\n/g, '\n'));
