import { defineConfig, devices } from '@playwright/test';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
// BOOTH_E2E_PORT moves the preview server, so two checkouts can run e2e at once without one
// reusing the other's server.
const PORT = Number(process.env.BOOTH_E2E_PORT ?? 4317);
const distURL = `http://127.0.0.1:${PORT}/`;
const singleURL = `file://${join(here, 'dist-single', 'booth.html')}`;

const chromium = {
  ...devices['Desktop Chrome'],
  // Headless Chromium on CI has no GPU; SwiftShader gives it WebGL 2.
  launchOptions: { args: ['--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] },
};
// Google Chrome itself, which has WebGPU on the M5 (Playwright's bundled headless Chromium has no
// WebGPU adapter, so it always takes the WebGL fallback). Local only: CI has no WebGPU (ADR 0007).
const chromeWebGPU = { ...devices['Desktop Chrome'], channel: 'chrome' };
// Playwright's WebKit build: the engine under Safari, not Safari itself (README, "Browsers").
const webkit = { ...devices['Desktop Safari'] };
// The smoke, feature, acceptance and accessibility tests run on both engines. env-compare is a
// Chromium-only measurement.
const bothEngines = /(smoke|features|acceptance|a11y)\.spec\.ts$/;

// Every test runs against both production builds: dist/ through `vite preview`, and the
// single-file dist-single/booth.html opened from disk. Smoke and feature tests also run in
// WebKit. Install the browsers once with `pnpm exec playwright install chromium webkit`.
export default defineConfig({
  testDir: 'e2e',
  // Writes the synthetic fixture stand-ins (shared/glb/tools/synth.py --standins) with uv.
  globalSetup: './e2e/global-setup.ts',
  timeout: 180_000,
  expect: { timeout: 90_000 },
  // One worker: the path tracer needs the whole (software) GPU. fullyParallel only lets CI's
  // --shard split by test instead of by file; no test shares state with another.
  fullyParallel: true,
  workers: 1,
  reporter: [['list']],
  projects: [
    { name: 'dist', use: { ...chromium, baseURL: distURL } },
    { name: 'single', use: { ...chromium, baseURL: singleURL } },
    { name: 'webkit-dist', testMatch: bothEngines, use: { ...webkit, baseURL: distURL } },
    { name: 'webkit-single', testMatch: bothEngines, use: { ...webkit, baseURL: singleURL } },
    // `pnpm test:e2e --project chrome-webgpu` on the M5. Not in CI's matrix.
    ...(process.env.CI ? [] : [{ name: 'chrome-webgpu', testMatch: bothEngines, use: { ...chromeWebGPU, baseURL: singleURL } }]),
  ],
  webServer: {
    command: `pnpm build && pnpm build:single && pnpm preview --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: distURL,
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
});
