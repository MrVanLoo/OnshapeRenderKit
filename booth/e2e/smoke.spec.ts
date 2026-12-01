import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';
import { readTextChunks } from '../src/png/png-text';
import { smokeModel, woodModel } from './make-glb';

interface Watch {
  afterLoad: string[];
  cspErrors: string[];
  pageErrors: string[];
}

async function open(page: Page): Promise<Watch> {
  const w: Watch = { afterLoad: [], cspErrors: [], pageErrors: [] };
  let loaded = false;
  page.on('load', () => {
    loaded = true;
  });
  page.on('request', (r) => {
    // blob: and data: never leave the machine; anything else after load breaks the no-network rule.
    if (loaded && !/^(blob|data):/.test(r.url())) w.afterLoad.push(r.url());
  });
  page.on('console', (m) => {
    if (/Content.Security.Policy/i.test(m.text())) w.cspErrors.push(m.text());
  });
  page.on('pageerror', (e) => w.pageErrors.push(String(e)));
  const url = test.info().project.use.baseURL;
  if (!url) throw new Error('project has no baseURL');
  await page.goto(url);
  await page.waitForLoadState('load');
  return w;
}

async function loadModel(page: Page): Promise<void> {
  const glb = await smokeModel();
  await page.getByTestId('file-input').setInputFiles({ name: 'smoke.glb', mimeType: 'model/gltf-binary', buffer: Buffer.from(glb) });
}

const samples = async (page: Page): Promise<number> => Number(await page.getByTestId('samples').getAttribute('data-samples'));

test('loads a GLB, lists parts with resolver steps, and the sample counter rises', async ({ page }) => {
  const w = await open(page);
  await loadModel(page);

  const rows = page.getByTestId('part-row');
  await expect(rows).toHaveCount(4);
  await expect(page.getByTestId('model-stats')).toHaveText(/4 parts · 48 triangles/);

  const row = (key: string) => page.locator(`[data-testid=part-row][data-part-key="${key}"]`);
  await expect(row('Base plate').getByTestId('part-step')).toHaveText('palette match');
  await expect(row('Base plate').getByTestId('part-material')).toHaveText('Aluminum, anodized, Red');
  await expect(row('Upright').getByTestId('part-step')).toHaveText('fallback');
  await expect(row('Window').getByTestId('part-material')).toHaveText(/Acrylic/);

  // Override a part and see the list update.
  await row('Upright').getByLabel('Material family for Upright').selectOption('brass');
  await expect(row('Upright').getByTestId('part-step')).toHaveText('your override');

  // The path tracer is sampling.
  await expect.poll(() => samples(page), { timeout: 120_000 }).toBeGreaterThan(0);
  const first = await samples(page);
  await expect.poll(() => samples(page), { timeout: 120_000 }).toBeGreaterThan(first);

  expect(w.pageErrors).toEqual([]);
  expect(w.cspErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
});

test('renderer: WebGPU when the browser has an adapter, else WebGL; ?renderer=webgl forces WebGL (ADR 0007)', async ({ page }) => {
  test.setTimeout(300_000);
  const w = await open(page);
  const hasAdapter = await page.evaluate(async () => {
    const gpu = (navigator as Navigator & { gpu?: { requestAdapter(): Promise<unknown> } }).gpu;
    return !!(gpu && (await gpu.requestAdapter().catch(() => null)));
  });
  const renderer = page.getByTestId('renderer');
  // An adapter that still fails to start falls back to WebGL, so only "no adapter" is certain.
  // The chrome-webgpu project (real Chrome on the M5) must get WebGPU; elsewhere an adapter that
  // still fails to start falls back to WebGL, so only "no adapter" is certain.
  const want = test.info().project.name === 'chrome-webgpu' ? 'webgpu' : hasAdapter ? /^(webgpu|webgl)$/ : 'webgl';
  await expect(renderer).toHaveAttribute('data-renderer', want);
  const kind = await renderer.getAttribute('data-renderer');
  test.info().annotations.push({ type: 'renderer', description: `${kind} (adapter: ${hasAdapter})` });
  await loadModel(page);
  await expect.poll(() => samples(page), { timeout: 120_000 }).toBeGreaterThan(0);
  expect(w.pageErrors).toEqual([]);
  expect(w.cspErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);

  // The fallback, forced: it starts, renders, and says so.
  const base = test.info().project.use.baseURL!;
  await page.goto(`${base}${base.includes('?') ? '&' : '?'}renderer=webgl`);
  await page.waitForLoadState('load');
  await expect(page.getByTestId('renderer')).toHaveAttribute('data-renderer', 'webgl');
  await loadModel(page);
  await expect.poll(() => samples(page), { timeout: 120_000 }).toBeGreaterThan(0);
  expect(w.pageErrors).toEqual([]);
});

test('saves a PNG at the output size with the provenance chunk', async ({ page }) => {
  // A full-size render needs a real GPU. GitHub's Linux runners draw WebGL in software
  // (SwiftShader), where one 1920x1080 frame blocks the page for minutes. Runs locally on the M5.
  test.skip(!!process.env.CI, 'full-size render needs a GPU; run locally with pnpm -C booth test:e2e');
  const w = await open(page);
  await loadModel(page);
  await expect(page.getByTestId('part-row')).toHaveCount(4);
  await page.getByRole('button', { name: 'Render', exact: true }).click();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save PNG' }).click();
  const file = await (await download).path();
  const png = new Uint8Array(readFileSync(file));
  const view = new DataView(png.buffer, png.byteOffset);
  expect([view.getUint32(16), view.getUint32(20)]).toEqual([1920, 1080]);
  const meta = JSON.parse(readTextChunks(png).RenderKit ?? '{}') as { boothVersion?: string; parts?: unknown[]; output?: { id: string } };
  expect(meta.boothVersion).toMatch(/^\d+\.\d+\.\d+$/);
  expect(meta.output?.id).toBe('slide_16x9');
  expect(meta.parts).toHaveLength(4);
  expect(w.afterLoad).toEqual([]);
  expect(w.pageErrors).toEqual([]);
});

test('wood parts resolve by palette and render with box-projected UVs', async ({ page }) => {
  const w = await open(page);
  const glb = await woodModel();
  await page.getByTestId('file-input').setInputFiles({ name: 'wood.glb', mimeType: 'model/gltf-binary', buffer: Buffer.from(glb) });
  await expect(page.getByTestId('part-row')).toHaveCount(7);
  const row = (key: string) => page.locator(`[data-testid=part-row][data-part-key="${key}"]`);
  await expect(row('Pine shelf').getByTestId('part-material')).toHaveText('Pine');
  await expect(row('Basswood post').getByTestId('part-step')).toHaveText('palette match');
  await expect.poll(() => samples(page), { timeout: 120_000 }).toBeGreaterThan(1);

  // Locally (wood maps embedded, a real GPU) render at full size and keep the PNG in
  // test-results/ to look at. CI has neither the maps nor a GPU, so it stops at the preview.
  // BOOTH_E2E_WOOD_SAMPLES=64 waits for a cleaner image (about 3 minutes on an M5).
  if (!process.env.CI) {
    const want = Number(process.env.BOOTH_E2E_WOOD_SAMPLES ?? 12);
    test.setTimeout(180_000 + want * 4_000);
    await page.getByRole('button', { name: /^Draft/ }).click();
    await page.getByRole('button', { name: 'Render', exact: true }).click();
    await expect.poll(() => samples(page), { timeout: 60_000 + want * 4_000 }).toBeGreaterThanOrEqual(want);
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save PNG' }).click();
    await (await download).saveAs(test.info().outputPath('booth-wood.png'));
  }
  expect(w.pageErrors).toEqual([]);
  expect(w.cspErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
});
