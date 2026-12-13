import { defineConfig, devices } from '@playwright/test';

// Smoke tests run against `vite preview` of a fixture build (src/fixtures): the same bundle as production plus the
// synthetic run and config served at the site root. Nothing talks to AWS.
const PORT = 4173;

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['list']] : [['list']],
  use: { baseURL: `http://localhost:${PORT}`, trace: 'retain-on-failure', viewport: { width: 1440, height: 900 } },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
  webServer: {
    command: `pnpm exec vite build --mode fixture --outDir dist-fixture && pnpm exec vite preview --mode fixture --outDir dist-fixture --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}/config.json`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
