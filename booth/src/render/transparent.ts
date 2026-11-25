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

export type BackgroundMode = 'sweep' | 'transparent';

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
export function unshadowedFloorLuminance(irradiance: readonly [number, number, number], albedoLinear: readonly [number, number, number], intensity: number): number {
  return luminance(albedoLinear[0] * irradiance[0], albedoLinear[1] * irradiance[1], albedoLinear[2] * irradiance[2]) * intensity / Math.PI;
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
}

/** Rewrites `rgba` in place into the shadow-catcher composite. Pure, so Vitest covers it. */
export function compositeShadowCatcher(p: CompositeInput): CompositeStats {
  const { rgba, linear, coverage, width, height, unshadowed } = p;
  let transparent = 0;
  let opaque = 0;
  let partial = 0;
  let shadowPixels = 0;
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
      const modelShare = mr + gr > 0 ? mr / (mr + gr) : 1;
      const m = hit * modelShare;
      const g = hit - m;
      let s = 0;
      if (g > 0 && modelShare < 0.02) {
        // Only ground (and maybe sky, which the tracer leaves out of the color) in this pixel.
        s = shadowAlpha(luminance(linear[li] ?? 0, linear[li + 1] ?? 0, linear[li + 2] ?? 0), unshadowed);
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
  }
  return { transparent, opaque, partial, shadowPixels };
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
