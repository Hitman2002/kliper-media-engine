import { defineConfig } from '@playwright/test';

const use = { baseURL: 'http://127.0.0.1:8765', viewport: { width: 800, height: 600 } };
export default defineConfig({
  testDir: '.',
  workers: 1,
  timeout: 120_000,
  reporter: [['list'], ['json', { outputFile: '/work/results.json' }]],
  projects: [
    { name: 'chromium', use: { ...use, browserName: 'chromium' } },
    { name: 'firefox', use: { ...use, browserName: 'firefox' } },
    { name: 'webkit', use: { ...use, browserName: 'webkit' } },
  ],
});
