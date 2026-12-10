// Component B acceptance criteria (docs/plan.md), run against SYNTHETIC stand-ins for the fixtures.
// global-setup.ts writes the stand-ins with shared/glb/tools/synth.py --standins. Swap in Bill's
// real RK-02, RK-04, RK-05 and RK-06 exports once they exist (booth/README.md, "Acceptance tests").
// Nothing here needs a full-size render, so every test also runs on CI.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type Page } from '@playwright/test';
import { LIBRARY } from '../src/generated/materials';
import { choiceLabel, family } from '../src/materials/library';
import { readStandins, STANDINS_DIR, type StandinFile } from './global-setup';

interface Watch {
  /** Requests the browser reported after the load event (Playwright's request events). */
  afterLoad: string[];
  websockets: string[];
  cspErrors: string[];
  pageErrors: string[];
  /** performance.now() at the load event, for the page's own Resource Timing check. */
  loadedAt: number;
}

/** blob: and data: URLs never leave the machine; any other request after load breaks the rule. */
const local = (url: string): boolean => /^(blob|data):/.test(url);

async function open(page: Page): Promise<Watch> {
  const w: Watch = { afterLoad: [], websockets: [], cspErrors: [], pageErrors: [], loadedAt: 0 };
  let loaded = false;
  page.on('load', () => {
    loaded = true;
  });
  // On the context, so workers' and service workers' requests count too.
  page.context().on('request', (r) => {
    if (loaded && !local(r.url())) w.afterLoad.push(`${r.method()} ${r.url()}`);
  });
  page.on('websocket', (ws) => w.websockets.push(ws.url()));
  page.on('console', (m) => {
    if (/Content.Security.Policy/i.test(m.text())) w.cspErrors.push(m.text());
  });
  page.on('pageerror', (e) => w.pageErrors.push(String(e)));
  const url = test.info().project.use.baseURL;
  if (!url) throw new Error('project has no baseURL');
  await page.goto(url);
  await page.waitForLoadState('load');
  w.loadedAt = await page.evaluate(() => performance.now());
  return w;
}

/** The page's own view: Resource Timing entries that started after the load event. */
async function resourcesSinceLoad(page: Page, since: number): Promise<string[]> {
  return page.evaluate(
    (t) =>
      performance
        .getEntriesByType('resource')
        .filter((e) => e.startTime >= t && !/^(blob|data):/.test(e.name))
        .map((e) => e.name),
    since,
  );
}

async function expectNoNetwork(page: Page, w: Watch): Promise<void> {
  expect(w.afterLoad).toEqual([]);
  expect(w.websockets).toEqual([]);
  expect(await resourcesSinceLoad(page, w.loadedAt)).toEqual([]);
  expect(w.cspErrors).toEqual([]);
  expect(w.pageErrors).toEqual([]);
}

function standin(name: string): StandinFile {
  const f = readStandins().files[name];
  if (!f) throw new Error(`no stand-in ${name} in ${STANDINS_DIR}/standins.json`);
  return f;
}

function glbFile(name: string): { name: string; mimeType: string; buffer: Buffer } {
  const f = standin(name);
  return { name: f.file, mimeType: 'model/gltf-binary', buffer: readFileSync(join(STANDINS_DIR, f.file)) };
}

async function loadStandin(page: Page, name: string): Promise<StandinFile> {
  const f = standin(name);
  await page.getByTestId('file-input').setInputFiles(glbFile(name));
  await expect(page.getByTestId('part-row')).toHaveCount(f.parts.length);
  return f;
}

const row = (page: Page, key: string) => page.locator(`[data-testid=part-row][data-part-key="${key}"]`);
const keys = (page: Page): Promise<string[]> => page.getByTestId('part-row').evaluateAll((rows) => rows.map((r) => r.getAttribute('data-part-key') ?? ''));
const steps = (page: Page): Promise<string[]> => page.getByTestId('part-step').allTextContents();
const samples = async (page: Page): Promise<number> => Number(await page.getByTestId('samples').getAttribute('data-samples'));
const familyLabel = (id: string): string => family(id)?.label ?? id;

/**
 * Chromium on GitHub's Linux runners draws WebGL in software (SwiftShader), and the preview path
 * tracer keeps the page too busy to answer menus and file drops in time (as in features.spec.ts).
 * There the tests check loading, the resolver column and the network, and leave the interactive
 * steps to WebKit on CI (which stays responsive) and to local runs on a real GPU.
 */
const softwareChromiumOnCi = (): boolean => !!process.env.CI && !test.info().project.name.startsWith('webkit');
const INTERACTIVE_SKIP = "Chromium on CI draws WebGL in software and can't answer menus in time; WebKit on CI and local runs cover this";

test('RK-02 stand-in loads, and every swatch resolves by palette match with no fallbacks', async ({ page }) => {
  const w = await open(page);
  const f = await loadStandin(page, 'RK-02-standin');
  expect(f.parts).toHaveLength(LIBRARY.palette.length); // one swatch per palette color
  expect((await keys(page)).sort()).toEqual(f.parts.map((p) => p.name).sort());

  // The resolver step column: palette match on every row, never fallback.
  const all = await steps(page);
  expect(all).toHaveLength(f.parts.length);
  expect(all.filter((s) => s !== 'palette match')).toEqual([]);

  // And each swatch resolves to the palette color it was written in (half of them drifted by 1).
  const materials = await page.getByTestId('part-row').evaluateAll((rows) =>
    Object.fromEntries(rows.map((r) => [r.getAttribute('data-part-key'), r.querySelector('[data-testid=part-material]')?.textContent ?? ''])),
  );
  for (const p of f.parts) {
    const pal = p.palette;
    if (!pal) throw new Error(`${p.name} has no palette entry in the manifest`);
    expect(materials[p.name], p.name).toBe(choiceLabel({ family: pal.family, tint: pal.tint, level: pal.level }));
  }
  await expectNoNetwork(page, w);
});

test('RK-06 stand-in loads, and every part shows "fallback" with a working override', async ({ page }) => {
  const w = await open(page);
  const f = await loadStandin(page, 'RK-06-standin');
  const all = await steps(page);
  expect(all).toHaveLength(f.parts.length);
  expect(all.filter((s) => s !== 'fallback')).toEqual([]);
  // Opaque parts fall back to the fallback family, transparent ones to the transparent family.
  for (const p of f.parts) {
    const fam = p.alpha < 1 ? LIBRARY.fallback.transparentFamily : LIBRARY.fallback.family;
    await expect(row(page, p.name).getByTestId('part-material')).toHaveText(choiceLabel({ family: fam, tint: null, level: null }));
  }

  if (softwareChromiumOnCi()) {
    test.info().annotations.push({ type: 'skipped steps', description: `overrides: ${INTERACTIVE_SKIP}` });
    await expectNoNetwork(page, w);
    return;
  }
  // A part override.
  const bumper = row(page, 'Bumper');
  await bumper.getByLabel('Material family for Bumper').selectOption('brass');
  await expect(bumper.getByTestId('part-step')).toHaveText('your override');
  await expect(bumper.getByTestId('part-material')).toHaveText(new RegExp(`^${familyLabel('brass')}`));
  await expect(row(page, 'Logo plate').getByTestId('part-step')).toHaveText('fallback'); // only that part
  // Reset brings the fallback back.
  await bumper.getByRole('button', { name: 'Reset' }).click();
  await expect(bumper.getByTestId('part-step')).toHaveText('fallback');

  // A color override: every part in the default gray at once.
  const gray = f.parts.find((p) => p.name === 'Part 1')?.colors[0];
  const grayParts = f.parts.filter((p) => p.colors.includes(gray ?? '')).map((p) => p.name);
  expect(grayParts.length).toBeGreaterThan(1);
  const part1 = row(page, 'Part 1');
  await part1.getByLabel('Material family for Part 1').selectOption('steel');
  await part1.getByRole('button', { name: 'All this color' }).click();
  for (const name of grayParts) {
    await expect(row(page, name).getByTestId('part-step')).toHaveText('your color override');
    await expect(row(page, name).getByTestId('part-material')).toHaveText(new RegExp(`^${familyLabel('steel')}`));
  }
  await expect(row(page, 'Cover').getByTestId('part-step')).toHaveText('fallback');
  await expectNoNetwork(page, w);
});

test('a saved .renderbooth.json reapplies overrides to the re-exported RK-04 after a dimension change', async ({ page }) => {
  test.skip(softwareChromiumOnCi(), INTERACTIVE_SKIP);
  const before = readFileSync(join(STANDINS_DIR, standin('RK-04-standin').file));
  const after = readFileSync(join(STANDINS_DIR, standin('RK-04-standin-resized').file));
  expect(before.equals(after)).toBe(false); // the arm really changed (test_synth_standins.py checks how)

  let w = await open(page);
  await loadStandin(page, 'RK-04-standin');
  // Bill's assembly export names every instance of a part the same ("Standoff" x4), so the four
  // standoff rows share one key and one override covers all of them.
  await expect(row(page, 'Standoff')).toHaveCount(4);
  await row(page, 'Arm').getByLabel('Material family for Arm').selectOption('brass');
  await row(page, 'Standoff').first().getByLabel('Material family for Standoff').selectOption('steel');
  await expect(row(page, 'Arm').getByTestId('part-step')).toHaveText('your override');
  for (const r of await row(page, 'Standoff').all()) await expect(r.getByTestId('part-step')).toHaveText('your override');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save setup' }).click();
  const saved = await download;
  expect(saved.suggestedFilename()).toMatch(/\.renderbooth\.json$/);
  const setupText = readFileSync(await saved.path(), 'utf8');
  const setup = JSON.parse(setupText) as { overrides: Record<string, { family: string }> };
  expect(Object.keys(setup.overrides).sort()).toEqual(['Arm', 'Standoff']);
  await expectNoNetwork(page, w);

  // A fresh page, as on another day: drop the setup file and the re-exported GLB together.
  w = await open(page);
  const resized = standin('RK-04-standin-resized');
  await page.getByTestId('file-input').setInputFiles([
    { name: saved.suggestedFilename(), mimeType: 'application/json', buffer: Buffer.from(setupText) },
    glbFile('RK-04-standin-resized'),
  ]);
  await expect(page.getByTestId('part-row')).toHaveCount(resized.parts.length);
  await expect(page.getByText('Reapplied 2 part and 0 color overrides.')).toBeVisible();
  await expect(page.getByText(/No part matches/)).toHaveCount(0);
  await expect(row(page, 'Arm').getByTestId('part-step')).toHaveText('your override');
  await expect(row(page, 'Arm').getByTestId('part-material')).toHaveText(new RegExp(`^${familyLabel('brass')}`));
  for (const r of await row(page, 'Standoff').all()) {
    await expect(r.getByTestId('part-step')).toHaveText('your override');
    await expect(r.getByTestId('part-material')).toHaveText(new RegExp(`^${familyLabel('steel')}`));
  }
  await expect(row(page, 'Pin').getByTestId('part-step')).not.toHaveText('your override');
  await expectNoNetwork(page, w);
});

test('zero network requests after load while loading, overriding and saving every stand-in', async ({ page }) => {
  test.setTimeout(600_000);
  const interactive = !softwareChromiumOnCi(); // see INTERACTIVE_SKIP
  const w = await open(page);
  for (const name of ['RK-02-standin', 'RK-04-standin', 'RK-04-standin-resized', 'RK-06-standin', 'RK-05-lite-standin']) {
    const f = await loadStandin(page, name);
    const stats = (await page.getByTestId('model-stats').textContent()) ?? '';
    expect(stats).toMatch(new RegExp(`^${f.parts.length} parts · `));
    expect(Number(stats.replace(/^.*· ([\d,.\s ]+) triangles.*$/, '$1').replace(/\D/g, ''))).toBe(f.triangles);
    // The path tracer is running on this model.
    await expect.poll(() => samples(page), { timeout: 120_000 }).toBeGreaterThan(0);
    if (!interactive) continue;
    const first = f.parts[0];
    if (!first) throw new Error(`${name} has no parts`);
    await row(page, first.name).getByLabel(`Material family for ${first.name}`).selectOption('brass');
    await expect(row(page, first.name).getByTestId('part-step')).toHaveText('your override');
  }
  if (interactive) {
    await page.getByTestId('environment').selectOption('workshop');
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Save setup' }).click();
    await download;
  }
  await expectNoNetwork(page, w);
});
