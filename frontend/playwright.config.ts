import { defineConfig } from '@playwright/test'

// Start a loopback-only demo backend, never a live model server.
const reuseExistingServer = process.env.E2E_REUSE === '1'
export default defineConfig({
  testDir: './tests',
  workers: 1,
  timeout: 35000,
  expect: { timeout: 15000 },
  use: { baseURL: 'http://127.0.0.1:5173', launchOptions: { executablePath: process.env.CHROME_PATH } },
  webServer: [
    {
      command: 'uv run --offline --locked python -m backend --demo',
      cwd: '..',
      env: { PORT: '8000' },
      url: 'http://127.0.0.1:8000/health',
      reuseExistingServer,
    },
    {
      command: 'npm run dev -- --host 127.0.0.1 --port 5173 --strictPort',
      url: 'http://127.0.0.1:5173',
      reuseExistingServer,
    },
  ],
})
