// The build-time Ultra HDR encoder (scripts/ultrahdr.ts). The decoder there mirrors three's
// UltraHDRLoader math; the e2e test checks the real loader in Chromium.
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  compareHdr,
  decodeChannel,
  decodeUltraHdr,
  encodeUltraHdr,
  linearToSrgb,
  loaderSrgbToLinear,
  loaderWeight,
  readHdr,
  splitUltraHdr,
  upwardIrradiance,
  type HdrImage,
} from '../../scripts/ultrahdr';

/** A synthetic studio: dim gradient, a bright soft box (peak 300), and a colored wall. */
function studio(w = 128, h = 64): HdrImage {
  const data = new Float32Array(w * h * 4);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      const sky = 0.05 + 0.6 * (1 - y / h);
      const dx = (x - w * 0.3) / (w * 0.06);
      const dy = (y - h * 0.25) / (h * 0.08);
      const box = Math.exp(-(dx * dx + dy * dy)) * 300;
      data[i] = sky + box + (x > w * 0.7 ? 0.3 : 0);
      data[i + 1] = sky + box;
      data[i + 2] = sky * 1.2 + box;
      data[i + 3] = 1;
    }
  }
  return { width: w, height: h, data };
}

describe('Ultra HDR encoder', () => {
  it('mirrors the loader: sRGB transfer and weight', () => {
    for (const v of [0, 0.002, 0.1, 0.5, 1]) expect(loaderSrgbToLinear(linearToSrgb(v) * 255)).toBeCloseTo(v, 3);
    // With HDRCapacityMin 0 the loader's weight is log2(1.8) / 2 whatever the max.
    expect(loaderWeight(0, 4)).toBeCloseTo(Math.log2(1.8) / 2, 9);
    expect(loaderWeight(0, 9)).toBeCloseTo(Math.log2(1.8) / 2, 9);
    const p = { gainMapMin: 0, gainMapMax: 10, hdrCapacityMin: 0, hdrCapacityMax: 4, offsetSdr: 1 / 64, offsetHdr: 1 / 64 };
    expect(decodeChannel(255, 0, p)).toBeCloseTo(1, 3);
    expect(decodeChannel(255, 255, p)).toBeGreaterThan(50);
  });

  it('writes a container the loader can split: primary JPEG, gain-map JPEG with hdrgm XMP', () => {
    const { bytes, params } = encodeUltraHdr(studio());
    const parts = splitUltraHdr(bytes);
    expect([parts.primary[0], parts.primary[1]]).toEqual([0xff, 0xd8]);
    expect([parts.gain[0], parts.gain[1]]).toEqual([0xff, 0xd8]);
    expect(new TextDecoder().decode(parts.primary.subarray(0, 2000))).toContain('Item:Semantic="GainMap"');
    expect(parts.params.gainMapMax).toBeCloseTo(params.gainMapMax, 9);
    expect(parts.params.offsetSdr).toBeCloseTo(1 / 64, 9);
    expect(bytes.length).toBe(parts.primary.length + parts.gain.length);
  });

  it('keeps HDR values and the lighting within a few percent', () => {
    const img = studio();
    const { bytes, peak } = encodeUltraHdr(img, { sdrQuality: 95, gainQuality: 95 });
    expect(peak).toBeGreaterThan(250);
    const back = decodeUltraHdr(bytes);
    let max = 0;
    for (let i = 0; i < back.data.length; i += 4) max = Math.max(max, back.data[i + 1] ?? 0);
    expect(max).toBeGreaterThan(200);
    const s = compareHdr(img, back);
    expect(s.medianRelError).toBeLessThan(0.03);
    expect(s.meanLuminanceError).toBeLessThan(0.03);
    expect(s.floorIrradianceError).toBeLessThan(0.03);
  });

  it('irradiance of a uniform sky is π·L', () => {
    const w = 64;
    const h = 32;
    const data = new Float32Array(w * h * 4).fill(1);
    expect(upwardIrradiance({ width: w, height: h, data })[0] / Math.PI).toBeCloseTo(1, 2);
  });

  // Runs where the HDRIs were fetched (the M5), skipped on CI.
  const real = join(__dirname, '..', '..', '..', 'assets-cache', 'booth', 'hdri_studio_soft.hdr');
  it.skipIf(!existsSync(real))('encodes a fetched HDRI to under a sixth of its size, lighting within 2%', () => {
    const raw = readFileSync(real);
    const img = readHdr(raw);
    const { bytes } = encodeUltraHdr(img, { sdrQuality: 95, gainQuality: 95 });
    expect(bytes.length).toBeLessThan(raw.length / 6);
    const s = compareHdr(img, decodeUltraHdr(bytes));
    expect(s.floorIrradianceError).toBeLessThan(0.02);
    expect(s.meanLuminanceError).toBeLessThan(0.02);
  });
});
