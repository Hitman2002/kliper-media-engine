import { defineConfig, devices } from '@playwright/test';

/**
 * Runs against the production build served by `vite preview` on loopback.
 * Chromium is the default. `KLIPER_BROWSERS=all` adds Firefox and WebKit from the pinned image.
 */
const all = process.env.KLIPER_BROWSERS === 'all';
const use = { baseURL: 'http://127.0.0.1:4173', viewport: { width: 1920, height: 1080 } };

export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results',
  workers: 1,
  reporter: 'list',
  use,
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'], ...use } },
    ...(all
      ? [
          { name: 'firefox', use: { ...devices['Desktop Firefox'], ...use } },
          { name: 'webkit', use: { ...devices['Desktop Safari'], ...use } },
        ]
      : []),
  ],
  webServer: {
    command: 'npx vite preview',
    url: 'http://127.0.0.1:4173',
    reuseExistingServer: false,
  },
});
