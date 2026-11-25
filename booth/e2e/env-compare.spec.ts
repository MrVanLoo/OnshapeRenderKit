// Ultra HDR versus .hdr environments, rendered. Opt-in, because it renders 9 full frames:
//
//   BOOTH_HDRI_FORMAT=hdr pnpm build:single && cp dist-single/booth.html /tmp/booth-hdr.html
//   pnpm build:single
//   BOOTH_E2E_COMPARE_HDR=/tmp/booth-hdr.html pnpm exec playwright test env-compare --project single
//
// For each environment it renders the same scene with both builds and reports the mean absolute
// difference of the saved PNGs (0-255 per channel), plus a noise floor: the Ultra HDR build
// rendered twice. BOOTH_E2E_OUT=/dir keeps the PNGs and writes env-compare.json there.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { inflateSync } from 'node:zlib';
import { expect, test, type Page } from '@playwright/test';
import { decodePng, type DecodedPng } from '../src/png/png-decode';
import { woodModel } from './make-glb';

const hdrBuild = process.env.BOOTH_E2E_COMPARE_HDR;
// Draft's 64: the tracer stops there, so both builds save exactly the same sample count. A
// smaller value is faster but saves at whatever count the poll catches (the noise floor shows it).
const SAMPLES = Number(process.env.BOOTH_E2E_COMPARE_SAMPLES ?? 64);
const ENVS = ['studio_soft', 'studio_dark', 'workshop', 'outdoor_overcast'];

const samples = async (page: Page): Promise<number> => Number(await page.getByTestId('samples').getAttribute('data-samples'));

async function render(page: Page, url: string, env: string, glb: Uint8Array): Promise<{ png: DecodedPng; bytes: Buffer }> {
  await page.goto(url);
  await page.waitForLoadState('load');
  await page.getByTestId('file-input').setInputFiles({ name: 'wood.glb', mimeType: 'model/gltf-binary', buffer: Buffer.from(glb) });
  await expect(page.getByTestId('part-row')).toHaveCount(7);
  await page.getByTestId('environment').selectOption(env);
  await expect(page.getByTestId('env-encoding')).not.toHaveAttribute('data-encoding', 'fallback');
  await page.getByRole('button', { name: /^Draft/ }).click();
  await page.getByRole('button', { name: 'Render', exact: true }).click();
  await expect.poll(() => samples(page), { timeout: 60_000 + SAMPLES * 6_000 }).toBeGreaterThanOrEqual(SAMPLES);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Save PNG' }).click();
  const bytes = readFileSync(await (await download).path());
  return { png: decodePng(new Uint8Array(bytes), (z) => new Uint8Array(inflateSync(z))), bytes };
}

function diff(a: DecodedPng, b: DecodedPng): { mae: number; meanA: number; meanB: number; p99: number } {
  if (a.width !== b.width || a.height !== b.height) throw new Error('size mismatch');
  const n = a.width * a.height;
  const hist = new Uint32Array(256);
  let sum = 0;
  let sa = 0;
  let sb = 0;
  for (let i = 0; i < n; i++) {
    for (let c = 0; c < 3; c++) {
      const va = a.rgba[i * 4 + c] ?? 0;
      const vb = b.rgba[i * 4 + c] ?? 0;
      const d = Math.abs(va - vb);
      sum += d;
      sa += va;
      sb += vb;
      hist[d] = (hist[d] ?? 0) + 1;
    }
  }
  let acc = 0;
  let p99 = 0;
  for (let d = 0; d < 256; d++) {
    acc += hist[d] ?? 0;
    if (acc >= n * 3 * 0.99) {
      p99 = d;
      break;
    }
  }
  return { mae: sum / (n * 3), meanA: sa / (n * 3), meanB: sb / (n * 3), p99 };
}

test('Ultra HDR vs .hdr: rendered difference per environment', async ({ page }, info) => {
  test.skip(!hdrBuild || info.project.name !== 'single', 'opt-in: set BOOTH_E2E_COMPARE_HDR to a .hdr single-file build');
  test.setTimeout((ENVS.length * 2 + 1) * (90_000 + SAMPLES * 6_000));
  const glb = await woodModel();
  const uhdrUrl = info.project.use.baseURL ?? '';
  const hdrUrl = `file://${hdrBuild ?? ''}`;
  const out = process.env.BOOTH_E2E_OUT;
  if (out) mkdirSync(out, { recursive: true });
  const results: Record<string, unknown> = { samples: SAMPLES };
  for (const env of ENVS) {
    const u = await render(page, uhdrUrl, env, glb);
    const h = await render(page, hdrUrl, env, glb);
    const d = diff(h.png, u.png);
    results[env] = { maeRgb255: +d.mae.toFixed(3), p99: d.p99, meanHdr: +d.meanA.toFixed(2), meanUltraHdr: +d.meanB.toFixed(2) };
    if (out) {
      writeFileSync(join(out, `compare-${env}-ultrahdr.png`), u.bytes);
      writeFileSync(join(out, `compare-${env}-hdr.png`), h.bytes);
    }
    if (env === ENVS[0]) {
      const again = await render(page, uhdrUrl, env, glb);
      const nf = diff(u.png, again.png);
      results.noiseFloor = { env, maeRgb255: +nf.mae.toFixed(3), p99: nf.p99 };
    }
  }
  info.annotations.push({ type: 'env-compare', description: JSON.stringify(results) });
  console.log(JSON.stringify(results, null, 2));
  if (out) writeFileSync(join(out, 'env-compare.json'), `${JSON.stringify(results, null, 2)}\n`);
});
