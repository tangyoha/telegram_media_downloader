// Keep Chromium, Linux fonts and the rasterizer identical on developer machines and CI.
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
const image = 'mcr.microsoft.com/playwright:v1.56.1-noble@sha256:f1e7e01021efd65dd1a2c56064be399f3e4de00fd021ac561325f2bfbb2b837a';
const update = process.argv[2] === '--update';
if (process.argv.length !== (update ? 3 : 2) || (update && process.env.CI))
  throw new Error('Only local test:visual:update may write reference images.');
const version = require('@playwright/test/package.json').version;
if (!image.includes(':v' + version + '-') || require('playwright-core/package.json').version !== version)
  throw new Error('Pin the runner, playwright-core and the Playwright image to the same version.');

for (const dir of ['test-results', 'visual/baselines'])
  fs.mkdirSync(path.join(root, dir), { recursive: true });
const mount = (source, dest, writable = false) => [
  '--mount',
  'type=bind,src=' + path.resolve(root, source) + ',dst=/ui/' + dest + (writable ? '' : ',readonly'),
];
const result = spawnSync('docker', [
  'run', '--rm', '--init', '--platform=linux/amd64', '--network=none', '--shm-size=512m',
  '--cap-drop=ALL', '--security-opt=no-new-privileges', '-e', 'HOME=/tmp',
  '--user', process.getuid ? process.getuid() + ':' + process.getgid() : 'pwuser',
  ...mount('node_modules', 'frontend/node_modules'),
  ...mount('visual', 'frontend/visual'),
  ...mount('visual/baselines', 'frontend/visual/baselines', update),
  ...mount('../module/static/app', 'module/static/app'),
  ...mount('test-results', 'frontend/test-results', true),
  '-w', '/ui/frontend', image, 'node', 'node_modules/@playwright/test/cli.js', 'test',
  '--config=visual/playwright.config.cjs', ...(update ? ['--update-snapshots=all'] : []),
], { stdio: 'inherit' });
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
