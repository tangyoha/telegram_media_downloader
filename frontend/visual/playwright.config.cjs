const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
  testDir: __dirname,
  testMatch: 'ui.spec.cjs',
  outputDir: '../test-results/visual',
  snapshotPathTemplate: '{testDir}/baselines/{arg}{ext}',
  updateSnapshots: 'none',
  reporter: 'list',
  forbidOnly: true,
  workers: 1,
  use: {
    browserName: 'chromium',
    // A single raster worker and full repaints keep SVG edges stable across machines.
    launchOptions: {
      args: ['--disable-skia-runtime-opts', '--disable-gpu', '--disable-partial-raster', '--num-raster-threads=1'],
    },
    viewport: { width: 1366, height: 768 },
    deviceScaleFactor: 1,
    locale: 'en-US',
    timezoneId: 'UTC',
    colorScheme: 'light',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
  },
  expect: {
    toHaveScreenshot: { animations: 'disabled', caret: 'hide', maxDiffPixels: 0, threshold: 0 },
  },
});
