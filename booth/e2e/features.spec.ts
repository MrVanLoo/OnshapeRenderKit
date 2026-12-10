// Transparent background, depth of field, and the Ultra HDR environments. Full-size renders need a
// real GPU, so the render-and-save parts run locally only (like the PNG test in smoke.spec.ts).
// BOOTH_E2E_OUT=/some/dir also copies the saved PNGs there to look at.
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { inflateSync } from 'node:zlib';
import { expect, test, type Page } from '@playwright/test';
import { decodePng, type DecodedPng } from '../src/png/png-decode';
import { readTextChunks } from '../src/png/png-text';
import { alphaCounts } from '../src/render/transparent';
import { bigModel, dofModel, smokeModel, woodModel, yUpExportModel } from './make-glb';

const assets = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'assets-cache', 'booth');
const haveHdri = existsSync(join(assets, 'hdri_studio_soft.hdr'));

interface Watch {
  afterLoad: string[];
  pageErrors: string[];
}

async function open(page: Page, query = ''): Promise<Watch> {
  const w: Watch = { afterLoad: [], pageErrors: [] };
  let loaded = false;
  page.on('load', () => {
    loaded = true;
  });
  page.on('request', (r) => {
    if (loaded && !/^(blob|data):/.test(r.url())) w.afterLoad.push(r.url());
  });
  page.on('pageerror', (e) => w.pageErrors.push(String(e)));
  const url = test.info().project.use.baseURL;
  if (!url) throw new Error('project has no baseURL');
  await page.goto(url + query);
  await page.waitForLoadState('load');
  return w;
}

async function load(page: Page, glb: Uint8Array, name: string, parts: number): Promise<void> {
  await page.getByTestId('file-input').setInputFiles({ name, mimeType: 'model/gltf-binary', buffer: Buffer.from(glb) });
  await expect(page.getByTestId('part-row')).toHaveCount(parts);
}

const samples = async (page: Page): Promise<number> => Number(await page.getByTestId('samples').getAttribute('data-samples'));

/** Render at Draft to `want` samples, save, and return the PNG and its provenance. */
async function renderAndSave(page: Page, want: number, file: string): Promise<{ png: DecodedPng; meta: Record<string, unknown> }> {
  await page.getByRole('button', { name: /^Draft/ }).click();
  await page.getByRole('button', { name: 'Render', exact: true }).click();
  await expect.poll(() => samples(page), { timeout: 60_000 + want * 4_000 }).toBeGreaterThanOrEqual(want);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save PNG' }).click();
  const out = test.info().outputPath(file);
  await (await download).saveAs(out);
  if (process.env.BOOTH_E2E_OUT) {
    mkdirSync(process.env.BOOTH_E2E_OUT, { recursive: true });
    copyFileSync(out, join(process.env.BOOTH_E2E_OUT, `${test.info().project.name}-${file}`));
  }
  const bytes = new Uint8Array(readFileSync(out));
  const meta = JSON.parse(readTextChunks(bytes).RenderKit ?? '{}') as Record<string, unknown>;
  return { png: decodePng(bytes, (z) => new Uint8Array(inflateSync(z))), meta };
}

const alphaAt = (png: DecodedPng, x: number, y: number): number => png.rgba[(y * png.width + x) * 4 + 3] ?? -1;

test('environments decode from the embedded Ultra HDR maps', async ({ page }) => {
  test.skip(!haveHdri, 'no HDRIs fetched: the build uses the neutral environment');
  const w = await open(page);
  await expect(page.getByTestId('env-encoding')).toHaveAttribute('data-encoding', process.env.BOOTH_HDRI_FORMAT === 'hdr' ? 'hdr' : 'ultrahdr');
  await page.getByTestId('environment').selectOption('workshop');
  await expect(page.getByTestId('env-encoding')).toHaveAttribute('data-encoding', /ultrahdr|hdr/);
  expect(w.pageErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
});

test('transparent background: alpha 0 around the model, 255 on it, the ground shadow see-through', async ({ page }) => {
  test.skip(!!process.env.CI, 'full-size render needs a GPU; run locally with pnpm -C booth test:e2e');
  const want = Number(process.env.BOOTH_E2E_SAMPLES ?? 32);
  test.setTimeout(240_000 + want * 8_000);
  const w = await open(page);
  await load(page, await woodModel(), 'wood.glb', 7);
  await page.getByTestId('background').selectOption('transparent');
  await expect(page.getByTestId('transparent-note')).toContainText('keeps only its shadow');
  await expect(page.getByTestId('shadow-catcher')).toBeChecked();
  const { png, meta } = await renderAndSave(page, want, 'transparent-shadow.png');

  expect([png.width, png.height]).toEqual([1920, 1080]);
  // The corners are lit floor here (the ground plane fills the frame): see-through, give or take
  // a little leftover sampling noise.
  for (const [x, y] of [[0, 0], [png.width - 1, 0], [0, png.height - 1], [png.width - 1, png.height - 1]] as const) {
    // 16 of 255 (about 6%) is invisible; the haze this guards against measured 60 and up.
    expect(alphaAt(png, x, y)).toBeLessThanOrEqual(16);
  }
  const counts = alphaCounts(png.rgba);
  const n = png.width * png.height;
  test.info().annotations.push({ type: 'alpha', description: JSON.stringify({ ...counts, n }) });
  expect(counts.opaque / n).toBeGreaterThan(0.02); // the model
  expect(counts.transparent / n).toBeGreaterThan(0.4); // background and lit floor
  expect(counts.partial).toBeGreaterThan(500); // the shadow (and soft edges)
  expect(meta.environment).toMatchObject({ background: 'transparent', groundShadow: true });
  expect(meta.background).toMatchObject({ mode: 'transparent', groundShadow: 'composited' });
  expect(w.pageErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
});

test('transparent background without the ground: the model floats, no shadow', async ({ page }) => {
  test.skip(!!process.env.CI, 'full-size render needs a GPU; run locally with pnpm -C booth test:e2e');
  test.setTimeout(240_000);
  const w = await open(page);
  await load(page, await woodModel(), 'wood.glb', 7);
  await page.getByTestId('background').selectOption('transparent');
  await page.getByTestId('shadow-catcher').uncheck();
  await expect(page.getByTestId('transparent-note')).toContainText('no shadow');
  const { png, meta } = await renderAndSave(page, 8, 'transparent-floating.png');
  expect(alphaAt(png, 0, 0)).toBe(0);
  const counts = alphaCounts(png.rgba);
  const n = png.width * png.height;
  expect(counts.opaque / n).toBeGreaterThan(0.02);
  expect(counts.transparent / n).toBeGreaterThan(0.5);
  // Only anti-aliased edges are partly transparent: far fewer than with a shadow.
  expect(counts.partial / counts.opaque).toBeLessThan(0.2);
  expect(meta.background).toMatchObject({ mode: 'transparent', groundShadow: 'none' });
  expect(w.pageErrors).toEqual([]);
});

test('the ground shadow and the sweep shadow catcher are separate settings in the setup file', async ({ page }) => {
  test.skip(!!process.env.CI, 'needs a GPU for a responsive page; run locally with pnpm -C booth test:e2e');
  const w = await open(page);
  await load(page, await woodModel(), 'wood.glb', 7);
  await page.getByTestId('environment').selectOption('workshop'); // no backdrop: the catcher is a checkbox
  const box = page.getByTestId('shadow-catcher');
  await expect(box).toBeChecked(); // workshop's preset catcher
  await page.getByTestId('background').selectOption('transparent');
  await expect(box).toBeChecked(); // the ground shadow, on by default
  await box.uncheck();
  await page.getByTestId('background').selectOption('sweep');
  await expect(box).toBeChecked(); // the sweep catcher is untouched
  await page.getByTestId('background').selectOption('transparent');
  await expect(box).not.toBeChecked(); // and the ground shadow stays off

  const setup = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save setup' }).click();
  const json = JSON.parse(readFileSync(await (await setup).path(), 'utf8')) as { environment: Record<string, unknown> };
  expect(json.environment).toMatchObject({ id: 'workshop', background: 'transparent', shadowCatcher: true, groundShadow: false });
  expect(w.pageErrors).toEqual([]);
});

test('up axis: turning the model re-frames it, and the setup file and a reload keep the turn', async ({ page }) => {
  test.setTimeout(420_000);
  const w = await open(page);
  // The smoke model is written Y up (glTF's convention): 200 mm wide (x), 120 mm deep (glTF z),
  // 110 mm tall (glTF y). Auto reads a GLB as Z up, as Onshape writes it with "Y axis up" off. The
  // model is centered on glTF z = 0, so it doesn't look like a Y-up export (ADR 0008): on auto the
  // 120 mm side is the height; Y up stands it the way it was written.
  const glb = await smokeModel();
  await load(page, glb, 'smoke.glb', 4);
  const stats = page.getByTestId('model-stats');
  const upAxis = page.getByLabel(/^Up axis/);
  await expect(upAxis).toHaveValue('auto');
  await expect(stats).toHaveAttribute('data-size', '200,110,120');

  await upAxis.selectOption('+Y');
  await expect(stats).toHaveAttribute('data-size', '200,120,110');
  await expect(page.getByRole('status').first()).toContainText('Turned the model: Y up');
  await expect(page.getByTestId('part-row')).toHaveCount(4); // same parts, same keys
  // X up: the 200 mm width stands up; glTF (x, y, z) -> (-z, y, x), so depth runs across.
  await upAxis.selectOption('+X');
  await expect(stats).toHaveAttribute('data-size', '120,110,200');
  await upAxis.selectOption('+Y');
  await expect(stats).toHaveAttribute('data-size', '200,120,110');

  const setup = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save setup' }).click();
  const path = await (await setup).path();
  const text = readFileSync(path, 'utf8');
  const json = JSON.parse(text) as { schemaVersion: number; model: { upAxis: string } };
  expect(json.schemaVersion).toBe(2);
  expect(json.model).toEqual({ upAxis: '+Y' });

  expect(w.pageErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
  await page.close();

  // A fresh page: the GLB and its setup file together load already turned.
  const fresh = await page.context().newPage();
  const w2 = await open(fresh);
  await fresh.getByTestId('file-input').setInputFiles([
    { name: 'smoke.glb', mimeType: 'model/gltf-binary', buffer: Buffer.from(glb) },
    { name: 'smoke.renderbooth.json', mimeType: 'application/json', buffer: Buffer.from(text) },
  ]);
  await expect(fresh.getByTestId('part-row')).toHaveCount(4);
  await expect(fresh.getByLabel(/^Up axis/)).toHaveValue('+Y');
  await expect(fresh.getByTestId('model-stats')).toHaveAttribute('data-size', '200,120,110');

  // A setup file alone turns the model already loaded: a version 1 file means auto.
  await fresh.getByTestId('file-input').setInputFiles({
    name: 'old.renderbooth.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify({ format: 'renderbooth', schemaVersion: 1, environment: { id: 'studio_soft' } })),
  });
  await expect(fresh.getByLabel(/^Up axis/)).toHaveValue('auto');
  await expect(fresh.getByTestId('model-stats')).toHaveAttribute('data-size', '200,110,120');
  expect(w2.pageErrors).toEqual([]);
  expect(w2.afterLoad).toEqual([]);
});

test('up axis: auto stands a Y-up export up and says how to undo it (ADR 0008)', async ({ page }) => {
  const w = await open(page);
  await load(page, await yUpExportModel(), 'walnut.glb', 2);
  const stats = page.getByTestId('model-stats');
  await expect(page.getByLabel(/^Up axis/)).toHaveValue('auto');
  // Y up: the 130 mm with the pull is the height, not the 100 mm depth.
  await expect(stats).toHaveAttribute('data-size', '100,100,130');
  await expect(page.getByRole('status').first()).toContainText('Auto stood the model Y up');
  // Z up undoes it: the box lies on its back.
  await page.getByLabel(/^Up axis/).selectOption('+Z');
  await expect(stats).toHaveAttribute('data-size', '100,130,100');
  expect(w.pageErrors).toEqual([]);
});

test('a model too big for the GPU says so, and the next model renders', async ({ page }) => {
  // ?gpulimits=default keeps WebGPU's 128 MiB binding limit, so this 3.48 million triangle model
  // fails the way Bill's 3.4 million triangle export did before the booth asked for the adapter's
  // limits (2.66 million still fits under the default).
  const w = await open(page, '?gpulimits=default');
  const renderer = page.getByTestId('renderer');
  await expect(renderer).toHaveAttribute('data-renderer', /webgpu|webgl/);
  test.skip((await renderer.getAttribute('data-renderer')) !== 'webgpu', 'needs WebGPU: pnpm test:e2e --project chrome-webgpu');
  test.setTimeout(240_000);
  // Playwright passes buffers over 50 MB only as files.
  const big = test.info().outputPath('big.glb');
  writeFileSync(big, await bigModel(3_480_000, 1700));
  await page.getByTestId('file-input').setInputFiles(big);
  await expect(page.getByTestId('part-row')).toHaveCount(1700);
  const error = page.getByTestId('error');
  await expect(error).toContainText("The booth couldn't render this model (3,481,600 triangles)");
  await expect(error).toContainText('re-export the GLB from Onshape at Coarse');
  await expect(page.getByRole('button', { name: 'Render', exact: true })).toBeDisabled();

  // Loading another model clears the failure and traces again.
  await load(page, await smokeModel(), 'smoke.glb', 4);
  await expect(error).toHaveCount(0);
  await expect.poll(() => samples(page), { timeout: 60_000 }).toBeGreaterThan(0);
  await expect(page.getByRole('button', { name: 'Render', exact: true })).toBeEnabled();
  expect(w.pageErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
});

test('lighting: fill light and key light reach the setup file and come back (ADR 0009)', async ({ page }) => {
  test.setTimeout(300_000);
  const w = await open(page);
  await load(page, await smokeModel(), 'smoke.glb', 4);
  const lighting = page.getByTestId('lighting');
  // Studio, white (like Onshape), the default: the white background, key light on from the right.
  await expect(page.getByTestId('background')).toHaveValue('white');
  await expect(page.getByTestId('white-note')).toBeVisible();
  await expect(page.getByTestId('key-light')).toBeChecked();
  await expect(lighting).toContainText('Key direction 75° (from the right)');

  // Range inputs: fill() sets the value and fires input.
  await page.getByTestId('env-light').fill('-0.75');
  await page.getByTestId('key-strength').fill('5');
  await page.getByTestId('key-direction').fill('90');
  await page.getByTestId('key-height').fill('60');
  await expect(lighting).toContainText('Fill light −0.75 stops');
  await expect(lighting).toContainText('Key direction 90° (from the right)');
  await expect.poll(() => samples(page), { timeout: 60_000 }).toBeGreaterThan(0);

  const setup = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save setup' }).click();
  const path = await (await setup).path();
  const json = JSON.parse(readFileSync(path, 'utf8')) as { environment: Record<string, unknown> };
  expect(json.environment).toMatchObject({ intensityEv: -0.75, keyLight: { enabled: true, strength: 5, azimuthDeg: 90, elevationDeg: 60 } });

  // Turning the key light off disables its sliders; loading the setup file brings it all back.
  await page.getByTestId('key-light').uncheck();
  await expect(page.getByTestId('key-strength')).toBeDisabled();
  // The download's temp path has no extension; give the booth the file's real name.
  await page.getByTestId('file-input').setInputFiles({ name: 'smoke.renderbooth.json', mimeType: 'application/json', buffer: readFileSync(path) });
  await expect(page.getByTestId('key-light')).toBeChecked();
  await expect(page.getByTestId('key-strength')).toHaveValue('5');
  await expect(page.getByTestId('env-light')).toHaveValue('-0.75');

  // The Render panel says how the setup file reaches the render queue.
  const handoff = page.getByTestId('handoff');
  await handoff.locator('summary').click();
  await expect(handoff).toContainText('smoke.renderbooth.json');
  await expect(handoff).toContainText('Turn in both files');
  expect(w.pageErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
});

test('depth of field: click focuses on the model, settings reach the PNG and the setup file', async ({ page }) => {
  // GitHub's Linux runners draw WebGL in software (SwiftShader); the page is too busy with preview
  // frames to answer clicks and menus in time, so this runs locally on a real GPU only.
  test.skip(!!process.env.CI, 'needs a GPU for a responsive page; run locally with pnpm -C booth test:e2e');
  const w = await open(page);
  await load(page, await dofModel(), 'dof.glb', 5);
  await page.getByTestId('dof').check();
  await page.getByTestId('fstop').selectOption('1.4');
  await expect(page.getByTestId('focus-note')).toContainText('(model center)');
  // Click the middle of the image: the middle cube.
  const box = await page.getByTestId('canvas').boundingBox();
  if (!box) throw new Error('no canvas');
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.getByTestId('focus-note')).not.toContainText('(model center)');
  await expect(page.getByTestId('focus-note')).toContainText(/Focus \d+\.\d{3} m/);

  const setup = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save setup' }).click();
  expect((await setup).suggestedFilename()).toBe('dof.renderbooth.json');
  const json = JSON.parse(readFileSync(await (await setup).path(), 'utf8')) as { camera: { dof: { enabled: boolean; fStop: number; focusDistanceM: number; focusPoint: number[] } } };
  expect(json.camera.dof.enabled).toBe(true);
  expect(json.camera.dof.fStop).toBe(1.4);
  expect(json.camera.dof.focusDistanceM).toBeGreaterThan(0.05);
  expect(json.camera.dof.focusPoint).toHaveLength(3);

  if (!process.env.CI) {
    const want = Number(process.env.BOOTH_E2E_SAMPLES ?? 32);
    test.setTimeout(240_000 + want * 8_000);
    const { png, meta } = await renderAndSave(page, want, 'depth-of-field.png');
    expect([png.width, png.height]).toEqual([1920, 1080]);
    expect(alphaCounts(png.rgba).opaque).toBe(png.width * png.height); // sweep: fully opaque
    const cam = meta.camera as { dof: { enabled: boolean; focusDistanceM: number } };
    expect(cam.dof.enabled).toBe(true);
    expect(cam.dof.focusDistanceM).toBeCloseTo(json.camera.dof.focusDistanceM, 6);
  }
  expect(w.pageErrors).toEqual([]);
  expect(w.afterLoad).toEqual([]);
});
