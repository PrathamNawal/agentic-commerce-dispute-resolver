import { existsSync } from 'node:fs';
import { defineConfig } from '@playwright/test';

// The same console against the real API, worker and Postgres. Needs DATABASE_URL: use a throwaway database.
const chromium = '/opt/pw-browsers/chromium';
const python = process.env.PYTHON ?? '.venv/bin/python';
const env = {
  DATABASE_URL: process.env.DATABASE_URL ?? '', DEV_LOGIN: '1', AGENT_MODE: 'scripted', CORS_ORIGINS: 'http://localhost:3090',
  AUTH_JWT_SECRET: 'k9Vq2LxT7mZr4BnW8sHd1YpGc6JfUa3E',
};
export default defineConfig({
  testDir: 'tests-real',
  workers: 1,
  reporter: 'list',
  use: { baseURL: 'http://localhost:3090', headless: true, trace: 'off', launchOptions: existsSync(chromium) ? { executablePath: chromium } : {} },
  webServer: [
    {
      command: `${python} -m service.migrate && (${python} -m service.worker & exec ${python} -m uvicorn service.main:app --port 8090 --log-level warning)`,
      cwd: '..', env, url: 'http://localhost:8090/readyz', name: 'api', gracefulShutdown: { signal: 'SIGTERM', timeout: 3000 },
    },
    { command: 'npx next start -p 3090', url: 'http://localhost:3090', name: 'console' },
  ],
});
