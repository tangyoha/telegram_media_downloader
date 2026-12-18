const fs = require('node:fs');
const path = require('node:path');
const { buildSync } = require('esbuild');
const out = path.resolve(__dirname, '../module/static/app');
fs.mkdirSync(out, { recursive: true });
buildSync({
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
const notes = ['react', 'react-dom', 'scheduler', 'lucide-react', 'libphonenumber-js', 'qrcode.react'].map(
  (n) => {
    const dir = path.join('node_modules', n);
    const license = fs.readdirSync(dir).find((s) => s.startsWith('LICENSE'));
    if (!license) throw new Error('Missing license for ' + n);
    return n + '\n' + fs.readFileSync(path.join(dir, license), 'utf8');
  },
);
notes.push(fs.readFileSync('ARTWORK.md', 'utf8'));
fs.writeFileSync(path.join(out, 'notices.txt'), notes.join('\n\n').replace(/\r\n/g, '\n'));
