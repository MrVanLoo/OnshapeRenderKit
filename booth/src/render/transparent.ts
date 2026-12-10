// Transparent-background PNGs with the ground shadow kept (docs/plan.md, "Backdrop").
//
// three-gpu-pathtracer 0.0.28 has no shadow catcher. Its `matte` flag is a holdout: a camera ray
// that hits a matte surface writes alpha 0 and stops, so the surface never shows the model's
// shadow. With `scene.background = null` the tracer does write alpha 0 for rays that miss
// everything, and alpha 1 for rays that hit something, averaged over samples (soft edges).
//
// So the booth composites a shadow catcher itself, once, when the PNG is saved:
//
// 1. The scene has the model and a large Lambertian ground plane (no specular), no sweep, and no
//    background. Camera rays that miss write alpha 0; the ground and the model write alpha 1.
// 2. A rasterized mask (same camera, supersampled) says how much of each pixel is model and how
//    much is ground.
// 3. The ground's unshadowed brightness is known in closed form: an infinite environment lights
//    a flat Lambertian floor with nothing above it uniformly, at albedo · E / π, where E is the
//    environment's irradiance on an upward-facing surface. upwardIrradiance() integrates it from
//    the environment map's pixels.
// 4. On ground pixels, shadow = 1 − (traced brightness / unshadowed brightness). The PNG gets black
//    with alpha = shadow there, the model's own pixels keep their color at full alpha, and
//    everything else is transparent.
//
// Known limits: reflections of the model in the ground are dropped (it's a shadow-only catcher,
// like Blender's); with depth of field on, the blurred rim of an out-of-focus model over the
// ground is classified by the sharp mask and partly cut away; transparent parts show the ground
// through them in the ground's color.
import { DataUtils } from 'three';

/**
 * 'sweep': the sweep or the environment behind the model. 'transparent': a see-through PNG.
 * 'white': rendered like transparent, then laid over white with the ground shadow at the
 * environment's shadowOpacity, like Onshape's white background (ADR 0009).
 */
export type BackgroundMode = 'sweep' | 'transparent' | 'white';

/** Backgrounds the tracer renders with no environment behind the model. */
export const isClearBackground = (b: BackgroundMode | undefined): boolean => b === 'transparent' || b === 'white';

/**
 * White background: lays straight-alpha RGBA over white, in place, with the ground shadow (black,
 * partly transparent pixels) at `shadowOpacity`. Matches flatten_on_white() in
 * render-queue/blender/render_job.py.
 */
export function flattenOnWhite(rgba: Uint8ClampedArray | Uint8Array, shadowOpacity: number): void {
  for (let o = 0; o < rgba.length; o += 4) {
    const r = rgba[o] ?? 0;
    const g = rgba[o + 1] ?? 0;
    const b = rgba[o + 2] ?? 0;
    let a = (rgba[o + 3] ?? 255) / 255;
    if (a < 1 && Math.max(r, g, b) < 8) a *= shadowOpacity;
    rgba[o] = Math.round(r * a + 255 * (1 - a));
    rgba[o + 1] = Math.round(g * a + 255 * (1 - a));
    rgba[o + 2] = Math.round(b * a + 255 * (1 - a));
    rgba[o + 3] = 255;
  }
}

/** Relative luminance of linear RGB (Rec. 709). */
export function luminance(r: number, g: number, b: number): number {
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/**
 * Irradiance on an upward-facing surface (+Y in three's frame) from an equirect RGBA map.
 * `rowZeroUp`: true when the first row of `data` is straight up (a .hdr or Ultra HDR texture with
 * flipY = true), false when it's straight down (three-gpu-pathtracer's procedural textures).
 * `half`: the data is half floats in a Uint16Array. Rotation about the vertical axis doesn't
 * change this value, so the environment rotation slider doesn't matter.
 */
export function upwardIrradiance(data: ArrayLike<number>, width: number, height: number, rowZeroUp: boolean, half: boolean): [number, number, number] {
  const e: [number, number, number] = [0, 0, 0];
  const dTheta = (2 * Math.PI) / width;
  const dPhi = Math.PI / height;
  const read = half ? (i: number): number => DataUtils.fromHalfFloat(data[i] ?? 0) : (i: number): number => data[i] ?? 0;
  for (let k = 0; k < height / 2; k++) {
    const phi = ((k + 0.5) / height) * Math.PI; // polar angle from straight up
    const w = Math.cos(phi) * Math.sin(phi) * dTheta * dPhi;
    const row = rowZeroUp ? k : height - 1 - k;
    for (let x = 0; x < width; x++) {
      const i = (row * width + x) * 4;
      e[0] += read(i) * w;
      e[1] += read(i + 1) * w;
      e[2] += read(i + 2) * w;
    }
  }
  return e;
}

/** Radiance (luminance) of an unshadowed Lambertian floor: albedo · E · intensity / π. */
export function unshadowedFloorLuminance(irradiance: readonly [number, number, number], albedoLinear: readonly [number, number, number], intensity: number, keyIrradiance = 0): number {
  // The key light (white) adds its irradiance on the floor: strength × sin(elevation).
  const [r, g, b] = albedoLinear;
  return (luminance(r * irradiance[0], g * irradiance[1], b * irradiance[2]) * intensity + luminance(r, g, b) * keyIrradiance) / Math.PI;
}

export interface Coverage {
  /** Per output pixel, rows top to bottom: fraction covered by the model. */
  readonly model: Float32Array;
  /** Per output pixel, rows top to bottom: fraction covered by the ground plane. */
  readonly ground: Float32Array;
}

/**
 * Box-filters a supersampled mask (red = model, green = ground; RGBA bytes read back from WebGL,
 * so rows bottom to top) down to per-pixel coverage, rows top to bottom.
 */
export function maskCoverage(mask: Uint8Array, width: number, height: number, factor: number): Coverage {
  const mw = width * factor;
  const mh = height * factor;
  if (mask.length < mw * mh * 4) throw new Error(`mask is ${mask.length} bytes, expected ${mw * mh * 4}`);
  const model = new Float32Array(width * height);
  const ground = new Float32Array(width * height);
  const inv = 1 / (factor * factor);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      let m = 0;
      let g = 0;
      for (let dy = 0; dy < factor; dy++) {
        // Output row y (from the top) is mask rows from the bottom: mh - 1 - (y * factor + dy).
        const my = mh - 1 - (y * factor + dy);
        for (let dx = 0; dx < factor; dx++) {
          const i = (my * mw + x * factor + dx) * 4;
          if ((mask[i] ?? 0) > 127) m++;
          else if ((mask[i + 1] ?? 0) > 127) g++;
        }
      }
      model[y * width + x] = m * inv;
      ground[y * width + x] = g * inv;
    }
  }
  return { model, ground };
}

/** Shadows weaker than this are dropped, so path-tracing noise doesn't haze the whole floor. */
export const SHADOW_FLOOR = 0.03;

/** Shadow opacity from traced and unshadowed floor brightness. */
export function shadowAlpha(traced: number, unshadowed: number, floor = SHADOW_FLOOR): number {
  if (!(unshadowed > 0)) return 0;
  const s = 1 - traced / unshadowed;
  return Math.min(Math.max((s - floor) / (1 - floor), 0), 1);
}

export interface CompositeInput {
  /** The saved canvas, decoded: straight (not premultiplied) sRGB RGBA bytes, rows top to bottom. */
  readonly rgba: Uint8ClampedArray;
  /**
   * The path tracer's accumulated linear float RGBA, rows bottom to top (WebGL readback). Its RGB
   * is the average color of the surfaces that rays hit; its alpha is the fraction that hit any.
   */
  readonly linear: Float32Array;
  readonly coverage: Coverage;
  readonly width: number;
  readonly height: number;
  /** unshadowedFloorLuminance() for this environment and ground color. */
  readonly unshadowed: number;
}

export interface CompositeStats {
  /** Pixels that ended up with alpha 0, 255, and in between. */
  readonly transparent: number;
  readonly opaque: number;
  readonly partial: number;
  /** Ground pixels that carry some shadow. */
  readonly shadowPixels: number;
  /**
   * Traced ÷ closed-form floor brightness over the ground-only pixels (after the noise filter):
   * 10th, 50th, 75th, 90th percentiles. About 1 on lit floor, lower in shadow.
   */
  readonly floorRatio: readonly [number, number, number, number];
  /** Box-filter radius used on the floor brightness, in pixels. */
  readonly filterRadius: number;
  /**
   * The lit-floor level the shadows were measured against, as a fraction of the closed form:
   * lowest and highest over the rows (it varies with distance from the camera).
   */
  readonly litLevel: readonly [number, number];
}

/**
 * The lit floor's level is taken from the render itself, row by row: the 90th percentile of the
 * filtered floor ratio in each image row, averaged over nearby rows and kept within these bounds
 * of the closed form. Measured 2026-11-25 (studio_soft, wood scene, 35 samples): the traced floor
 * sits 10 to 15% below albedo · E / π, and the near floor reads darker than the far floor (the
 * tracer's diffuse floor isn't perfectly Lambertian at grazing angles), so a single level from the
 * closed form, or even one level for the whole frame, leaves a gray haze. Rows are a good unit
 * because the level changes with distance from the camera, and a shadow rarely fills a row. The
 * bounds stop a frame that is mostly shadow from wiping its own shadow out.
 */
export const LIT_LEVEL_BOUNDS: readonly [number, number] = [0.6, 1.1];
export const LIT_LEVEL_QUANTILE = 0.9;

/**
 * Floor brightness is averaged over a (2r+1)² box of ground-only pixels before the shadow ratio,
 * because a few dozen path-traced samples per pixel are far too noisy for a per-pixel ratio. Studio
 * shadows are soft, so the blur costs little; contact shadows lose a few pixels of sharpness.
 */
export function defaultFilterRadius(height: number): number {
  return Math.max(1, Math.round(height / 180));
}

function quantile(sorted: Float32Array, q: number): number {
  if (sorted.length === 0) return Number.NaN;
  return sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? Number.NaN;
}

/** Rewrites `rgba` in place into the shadow-catcher composite. Pure, so Vitest covers it. */
export function compositeShadowCatcher(p: CompositeInput & { readonly filterRadius?: number }): CompositeStats {
  const { rgba, linear, coverage, width, height, unshadowed } = p;
  const n = width * height;
  const hitA = new Float32Array(n);
  const share = new Float32Array(n);
  // Ground-only luminance and a 0/1 weight, rows top to bottom, for the box filter.
  const lum = new Float32Array(n);
  const wgt = new Float32Array(n);
  for (let y = 0; y < height; y++) {
    const ly = height - 1 - y;
    for (let x = 0; x < width; x++) {
      const i = y * width + x;
      const li = (ly * width + x) * 4;
      const hit = Math.min(Math.max(linear[li + 3] ?? 0, 0), 1);
      const mr = coverage.model[i] ?? 0;
      const gr = coverage.ground[i] ?? 0;
      // Model share of what the rays hit. Where the mask has neither but the rays hit something
      // (depth of field spreads the model past its sharp outline), it's the model.
      const ms = mr + gr > 0 ? mr / (mr + gr) : 1;
      hitA[i] = hit;
      share[i] = ms;
      if (hit > 0 && ms < 0.02) {
        // Only ground (and maybe sky, which the tracer leaves out of the color) in this pixel.
        lum[i] = luminance(linear[li] ?? 0, linear[li + 1] ?? 0, linear[li + 2] ?? 0);
        wgt[i] = 1;
      }
    }
  }
  // Summed-area tables of lum·w and w, (width+1)×(height+1).
  const W = width + 1;
  const satL = new Float64Array(W * (height + 1));
  const satW = new Float64Array(W * (height + 1));
  for (let y = 0; y < height; y++) {
    let rowL = 0;
    let rowW = 0;
    for (let x = 0; x < width; x++) {
      const i = y * width + x;
      rowL += (lum[i] ?? 0) * (wgt[i] ?? 0);
      rowW += wgt[i] ?? 0;
      satL[(y + 1) * W + x + 1] = (satL[y * W + x + 1] ?? 0) + rowL;
      satW[(y + 1) * W + x + 1] = (satW[y * W + x + 1] ?? 0) + rowW;
    }
  }
  const r = p.filterRadius ?? defaultFilterRadius(height);
  const boxSum = (sat: Float64Array, x0: number, y0: number, x1: number, y1: number): number =>
    (sat[y1 * W + x1] ?? 0) - (sat[y0 * W + x1] ?? 0) - (sat[y1 * W + x0] ?? 0) + (sat[y0 * W + x0] ?? 0);
  const ratio = new Float32Array(n).fill(Number.NaN);
  const ratios: number[] = [];
  for (let y = 0; y < height; y++) {
    const y0 = Math.max(0, y - r);
    const y1 = Math.min(height, y + r + 1);
    for (let x = 0; x < width; x++) {
      const i = y * width + x;
      if (!wgt[i]) continue;
      const x0 = Math.max(0, x - r);
      const x1 = Math.min(width, x + r + 1);
      const sw = boxSum(satW, x0, y0, x1, y1);
      const v = unshadowed > 0 && sw > 0 ? boxSum(satL, x0, y0, x1, y1) / sw / unshadowed : Number.NaN;
      ratio[i] = v;
      if (Number.isFinite(v)) ratios.push(v);
    }
  }
  const sorted = Float32Array.from(ratios).sort();
  const clampLit = (v: number): number => Math.min(Math.max(v, LIT_LEVEL_BOUNDS[0]), LIT_LEVEL_BOUNDS[1]);
  const globalLit = Number.isFinite(quantile(sorted, LIT_LEVEL_QUANTILE)) ? clampLit(quantile(sorted, LIT_LEVEL_QUANTILE)) : 1;
  // Per-row 90th percentile (rows with too little floor use the frame's), then a moving average.
  const rowLit = new Float32Array(height);
  const minRow = Math.max(8, Math.floor(width / 20));
  for (let y = 0; y < height; y++) {
    const row: number[] = [];
    for (let x = 0; x < width; x++) {
      const v = ratio[y * width + x] ?? Number.NaN;
      if (Number.isFinite(v)) row.push(v);
    }
    rowLit[y] = row.length >= minRow ? clampLit(quantile(Float32Array.from(row).sort(), LIT_LEVEL_QUANTILE)) : globalLit;
  }
  const band = Math.max(1, Math.round(height / 40));
  const lit = new Float32Array(height);
  let litMin = Infinity;
  let litMax = -Infinity;
  for (let y = 0; y < height; y++) {
    let sum = 0;
    let cnt = 0;
    for (let k = Math.max(0, y - band); k <= Math.min(height - 1, y + band); k++) {
      sum += rowLit[k] ?? globalLit;
      cnt++;
    }
    lit[y] = sum / cnt;
    litMin = Math.min(litMin, lit[y] ?? 1);
    litMax = Math.max(litMax, lit[y] ?? 1);
  }

  let transparent = 0;
  let opaque = 0;
  let partial = 0;
  let shadowPixels = 0;
  for (let i = 0; i < n; i++) {
    const hit = hitA[i] ?? 0;
    const m = hit * (share[i] ?? 1);
    const g = hit - m;
    let s = 0;
    const v = ratio[i] ?? Number.NaN;
    if (g > 0 && Number.isFinite(v)) {
      s = shadowAlpha(v, lit[Math.floor(i / width)] ?? globalLit);
      if (s > 0) shadowPixels++;
    }
    const a = Math.min(m + g * s, 1);
    const o = i * 4;
    if (a <= 0) {
      rgba[o] = rgba[o + 1] = rgba[o + 2] = 0;
    } else {
      // Premultiplied: model color · m + black · (g · s). Back to straight color.
      const k = m / a;
      rgba[o] = Math.round((rgba[o] ?? 0) * k);
      rgba[o + 1] = Math.round((rgba[o + 1] ?? 0) * k);
      rgba[o + 2] = Math.round((rgba[o + 2] ?? 0) * k);
    }
    const a8 = Math.round(a * 255);
    rgba[o + 3] = a8;
    if (a8 === 0) transparent++;
    else if (a8 === 255) opaque++;
    else partial++;
  }
  const q = (x: number): number => +quantile(sorted, x).toFixed(4);
  return { transparent, opaque, partial, shadowPixels, floorRatio: [q(0.1), q(0.5), q(0.75), q(0.9)], filterRadius: r, litLevel: [+litMin.toFixed(4), +litMax.toFixed(4)] };
}

/** Alpha histogram of RGBA bytes, for checks: how many pixels are 0, 255, and in between. */
export function alphaCounts(rgba: ArrayLike<number>): { transparent: number; opaque: number; partial: number } {
  let transparent = 0;
  let opaque = 0;
  let partial = 0;
  for (let i = 3; i < rgba.length; i += 4) {
    const a = rgba[i] ?? 0;
    if (a === 0) transparent++;
    else if (a === 255) opaque++;
    else partial++;
  }
  return { transparent, opaque, partial };
}
