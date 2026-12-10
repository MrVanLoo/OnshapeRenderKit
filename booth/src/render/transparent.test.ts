import { deflateSync, inflateSync } from 'node:zlib';
import { DataUtils } from 'three';
import { describe, expect, it } from 'vitest';
import { decodePng } from '../png/png-decode';
import { crc32 } from '../png/png-text';
import {
  flattenOnWhite,
  SHADOW_FLOOR,
  alphaCounts,
  compositeShadowCatcher,
  luminance,
  maskCoverage,
  shadowAlpha,
  unshadowedFloorLuminance,
  upwardIrradiance,
} from './transparent';

/** Constant-radiance equirect map: rows `upRows` from the top have radiance `up`, the rest `down`. */
function envMap(w: number, h: number, up: number, down: number, half = false): Float32Array | Uint16Array {
  const out = half ? new Uint16Array(w * h * 4) : new Float32Array(w * h * 4);
  for (let y = 0; y < h; y++) {
    const v = y < h / 2 ? up : down;
    for (let x = 0; x < w; x++) {
      for (let c = 0; c < 4; c++) out[(y * w + x) * 4 + c] = half ? DataUtils.toHalfFloat(c === 3 ? 1 : v) : c === 3 ? 1 : v;
    }
  }
  return out;
}

describe('upwardIrradiance', () => {
  it('is π·L for a uniform sky, in floats and half floats', () => {
    const [r] = upwardIrradiance(envMap(64, 32, 2, 0), 64, 32, true, false);
    expect(r / (2 * Math.PI)).toBeCloseTo(1, 1); // midpoint rule on 32 rows: within 1%
    const [h] = upwardIrradiance(envMap(64, 32, 2, 0, true), 64, 32, true, true);
    expect(h / (2 * Math.PI)).toBeCloseTo(1, 1);
  });

  it('reads the right hemisphere for each row order', () => {
    // Bright sky in the top rows: with row 0 up the floor sees it, with row 0 down it doesn't.
    const data = envMap(32, 16, 1, 0);
    expect(upwardIrradiance(data, 32, 16, true, false)[0] / Math.PI).toBeCloseTo(1, 1);
    expect(upwardIrradiance(data, 32, 16, false, false)[0]).toBeCloseTo(0, 6);
  });

  it('turns into the unshadowed floor radiance albedo · E / π', () => {
    const e: [number, number, number] = [Math.PI, Math.PI, Math.PI];
    expect(unshadowedFloorLuminance(e, [0.5, 0.5, 0.5], 2)).toBeCloseTo(1, 6);
  });
});

describe('maskCoverage', () => {
  it('box-filters a supersampled mask and flips WebGL rows to top-down', () => {
    // 1x2 output pixels at factor 2: mask is 2x4, bottom row first.
    const w = 1;
    const h = 2;
    const f = 2;
    const mask = new Uint8Array(w * f * h * f * 4);
    const set = (mx: number, my: number, r: number, g: number): void => {
      const i = (my * w * f + mx) * 4;
      mask[i] = r;
      mask[i + 1] = g;
    };
    // Bottom output pixel (mask rows 0-1): all ground. Top output pixel (rows 2-3): 3 model, 1 empty.
    set(0, 0, 0, 255);
    set(1, 0, 0, 255);
    set(0, 1, 0, 255);
    set(1, 1, 0, 255);
    set(0, 2, 255, 0);
    set(1, 2, 255, 0);
    set(0, 3, 255, 0);
    const c = maskCoverage(mask, w, h, f);
    expect([...c.model]).toEqual([0.75, 0]);
    expect([...c.ground]).toEqual([0, 1]);
  });
});

describe('shadowAlpha', () => {
  it('is 0 on lit floor (and under the noise floor), up to 1 in full shadow', () => {
    expect(shadowAlpha(1, 1)).toBe(0);
    expect(shadowAlpha(1.2, 1)).toBe(0);
    expect(shadowAlpha(1 - SHADOW_FLOOR / 2, 1)).toBe(0);
    expect(shadowAlpha(0, 1)).toBe(1);
    expect(shadowAlpha(0.5, 1)).toBeCloseTo((0.5 - SHADOW_FLOOR) / (1 - SHADOW_FLOOR), 6);
    expect(shadowAlpha(0.5, 0)).toBe(0);
  });
});

/**
 * A 4x1 frame: sky | lit floor | shadowed floor | model. linear rows are bottom-up but with one
 * row that doesn't matter.
 */
function frame(): Parameters<typeof compositeShadowCatcher>[0] {
  const width = 4;
  const height = 1;
  const rgba = new Uint8ClampedArray([
    90, 120, 200, 0, // sky: the tracer leaves color but alpha 0
    200, 200, 200, 255, // lit floor
    60, 60, 60, 255, // floor in shadow
    180, 20, 20, 255, // model
  ]);
  const linear = new Float32Array([
    0.3, 0.4, 0.8, 0, //
    0.5, 0.5, 0.5, 1, //
    0.1, 0.1, 0.1, 1, //
    0.4, 0.02, 0.02, 1,
  ]);
  const coverage = { model: new Float32Array([0, 0, 0, 1]), ground: new Float32Array([0, 1, 1, 0]) };
  return { rgba, linear, coverage, width, height, unshadowed: luminance(0.5, 0.5, 0.5), filterRadius: 0 };
}

/** Encode RGBA as a PNG (filter 0) with node:zlib, to check what a saved file carries. */
function encodePng(rgba: Uint8ClampedArray, width: number, height: number): Uint8Array {
  const chunk = (type: string, data: Uint8Array): Uint8Array => {
    const out = new Uint8Array(12 + data.length);
    const v = new DataView(out.buffer);
    v.setUint32(0, data.length);
    for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i);
    out.set(data, 8);
    v.setUint32(8 + data.length, crc32(out, 4, 8 + data.length));
    return out;
  };
  const ihdr = new Uint8Array(13);
  new DataView(ihdr.buffer).setUint32(0, width);
  new DataView(ihdr.buffer).setUint32(4, height);
  ihdr.set([8, 6, 0, 0, 0], 8);
  const raw = new Uint8Array(height * (width * 4 + 1));
  for (let y = 0; y < height; y++) raw.set(rgba.subarray(y * width * 4, (y + 1) * width * 4), y * (width * 4 + 1) + 1);
  const parts = [new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', new Uint8Array(deflateSync(raw))), chunk('IEND', new Uint8Array(0))];
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}

describe('compositeShadowCatcher', () => {
  it('makes sky and lit floor transparent, keeps the model opaque, and the shadow as black', () => {
    const f = frame();
    const stats = compositeShadowCatcher(f);
    const a = (i: number): number => f.rgba[i * 4 + 3] ?? -1;
    expect(a(0)).toBe(0);
    expect(a(1)).toBe(0);
    expect(a(2)).toBe(Math.round(shadowAlpha(0.1, 0.5) * 255));
    expect([...f.rgba.subarray(8, 11)]).toEqual([0, 0, 0]);
    expect([...f.rgba.subarray(12, 16)]).toEqual([180, 20, 20, 255]);
    expect(stats).toMatchObject({ transparent: 2, opaque: 1, partial: 1, shadowPixels: 1, filterRadius: 0 });
    expect(stats.floorRatio[0]).toBeCloseTo(0.2, 6);
  });

  it('a saved PNG carries real alpha: 0 in the background, 255 on the model', () => {
    const f = frame();
    compositeShadowCatcher(f);
    const png = decodePng(encodePng(f.rgba, f.width, f.height), (z) => new Uint8Array(inflateSync(z)));
    expect(png.width).toBe(4);
    expect(png.rgba[3]).toBe(0);
    expect(png.rgba[15]).toBe(255);
    expect(alphaCounts(png.rgba)).toEqual({ transparent: 2, opaque: 1, partial: 1 });
  });

  it('treats pixels the mask calls empty but the rays hit as model (depth-of-field blur)', () => {
    const f = frame();
    f.coverage.model[3] = 0;
    f.linear[15] = 0.5; // half the rays hit the blurred model
    compositeShadowCatcher(f);
    expect(f.rgba[15]).toBe(128);
    expect([...f.rgba.subarray(12, 15)]).toEqual([180, 20, 20]);
  });

  it('mixes model edge and floor without a shadow guess', () => {
    const f = frame();
    f.coverage.model[2] = 0.5;
    f.coverage.ground[2] = 0.5;
    compositeShadowCatcher(f);
    expect(f.rgba[11]).toBe(128); // the model's half; the floor's half isn't measured there
  });
});

describe('compositeShadowCatcher on a noisy floor', () => {
  it('filters sampling noise and measures shadows against the lit floor it sees', () => {
    // 60x40 floor, traced 12% under the closed form (as measured), ±50% noise per pixel, and a
    // 20x10 shadow at 30% brightness in the middle.
    const width = 60;
    const height = 40;
    const n = width * height;
    let seed = 1;
    const rand = (): number => (seed = (seed * 16807) % 2147483647) / 2147483647;
    const linear = new Float32Array(n * 4);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const inShadow = x >= 20 && x < 40 && y >= 15 && y < 25;
        const v = 0.88 * (inShadow ? 0.3 : 1) * (0.5 + rand());
        linear.set([v, v, v, 1], ((height - 1 - y) * width + x) * 4);
      }
    }
    const rgba = new Uint8ClampedArray(n * 4).fill(200);
    const coverage = { model: new Float32Array(n), ground: new Float32Array(n).fill(1) };
    const stats = compositeShadowCatcher({ rgba, linear, coverage, width, height, unshadowed: 1, filterRadius: 3 });
    const alpha = (x: number, y: number): number => rgba[(y * width + x) * 4 + 3] ?? -1;
    expect(stats.litLevel[0]).toBeGreaterThan(0.85);
    expect(stats.litLevel[1]).toBeLessThan(1.05);
    // Lit floor away from the shadow: nearly transparent. Shadow center: dark.
    let litSum = 0;
    for (let y = 0; y < 8; y++) for (let x = 0; x < width; x++) litSum += alpha(x, y);
    expect(litSum / (8 * width)).toBeLessThan(15);
    expect(alpha(30, 20)).toBeGreaterThan(140);
  });
});

describe('flattenOnWhite', () => {
  it('lays the model over white and lightens the ground shadow to shadowOpacity', () => {
    const px = new Uint8ClampedArray([
      152, 31, 172, 255, // model: unchanged
      0, 0, 0, 0, // empty: white
      0, 0, 0, 200, // ground shadow: alpha 200 × 0.5
      152, 31, 172, 128, // model edge: plain alpha blend
    ]);
    flattenOnWhite(px, 0.5);
    expect([...px.slice(0, 4)]).toEqual([152, 31, 172, 255]);
    expect([...px.slice(4, 8)]).toEqual([255, 255, 255, 255]);
    const s = Math.round(255 * (1 - (200 / 255) * 0.5));
    expect([...px.slice(8, 12)]).toEqual([s, s, s, 255]);
    const a = 128 / 255;
    expect([...px.slice(12, 16)]).toEqual([Math.round(152 * a + 255 * (1 - a)), Math.round(31 * a + 255 * (1 - a)), Math.round(172 * a + 255 * (1 - a)), 255]);
  });
});
