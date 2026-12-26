import { existsSync } from 'node:fs';
import { defineConfig } from '@playwright/test';

const chromium = '/opt/pw-browsers/chromium';

// Run `npm run test:build` first: the tests use a production build that points at the mock on port 8030.
export default defineConfig({
  testDir: 'tests',
  workers: 1, // the mock API holds shared state
  reporter: 'list',
  use: {
    baseURL: 'http://localhost:3030',
    headless: true,
    trace: 'off',
    launchOptions: existsSync(chromium) ? { executablePath: chromium } : {},
  },
  webServer: [
    { command: 'MOCK_PORT=8030 MOCK_STEP_MS=0 node mock/server.mjs', url: 'http://localhost:8030/healthz', name: 's3-mock' },
    { command: 'npx next start -p 3030', url: 'http://localhost:3030', name: 's3-console' },
  ],
});
