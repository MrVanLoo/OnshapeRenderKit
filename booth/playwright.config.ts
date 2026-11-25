import { defineConfig, devices } from '@playwright/test';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const PORT = 4317;

// Smoke tests run against both production builds: dist/ through `vite preview`, and the
// single-file dist-single/booth.html opened from disk. Install the browser once with
// `pnpm exec playwright install chromium`.
export default defineConfig({
  testDir: 'e2e',
  timeout: 180_000,
  expect: { timeout: 90_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    ...devices['Desktop Chrome'],
    // Headless Chromium on CI has no GPU; SwiftShader gives it WebGL 2.
    launchOptions: { args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] },
  },
  projects: [
    { name: 'dist', use: { baseURL: `http://127.0.0.1:${PORT}/` } },
    { name: 'single', use: { baseURL: `file://${join(here, 'dist-single', 'booth.html')}` } },
  ],
  webServer: {
    command: `pnpm build && pnpm build:single && pnpm preview --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: `http://127.0.0.1:${PORT}/`,
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
});
