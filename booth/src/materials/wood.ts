// Wood textures for the booth (spec: shared/materials/WOOD.md).
//
// The maps are embedded in the bundle at build time by scripts/wood-plugin.ts (CSP connect-src
// 'none' blocks fetching them), decoded once from memory, and shared by every material of the
// same texture. When the build has no maps (CI, a fresh clone without fetch_assets.py), wood
// parts render in their flat family tint and nothing errors.
//
// Geometry carries texture-independent wood coordinates (a, b) in meters (uv/wood-geometry.ts).
// Each texture applies WOOD.md step 8 itself: a repeat of 1 / R, and for a v-grain texture the
// decoded image is transposed, so stored (a, b) sample the texel the spec's (b, a) / R names.
import { CanvasTexture, NoColorSpace, RepeatWrapping, SRGBColorSpace, type Texture } from 'three';
import manifestJson from '../../../shared/assets/manifest.json';
import { WOOD_MAPS } from 'virtual:booth-wood';
import { woodRepeatM, type GrainAxis } from '../uv/wood-uv';

export type TintMode = 'family' | 'none';

export interface WoodMeta {
  readonly id: string;
  readonly grainAxis: GrainAxis;
  readonly physicalSizeCm: number | null;
  readonly tint: TintMode;
  readonly repeatM: number;
}

interface ManifestAsset {
  id: string;
  kind: string;
  grainAxis?: string | null;
  physicalSizeCm?: number | null;
  tint?: string;
}

const META = new Map<string, WoodMeta>(
  (manifestJson.assets as ManifestAsset[])
    .filter((a) => a.kind === 'texture')
    .map((a) => {
      const grainAxis: GrainAxis = a.grainAxis === 'v' ? 'v' : a.grainAxis === 'u' ? 'u' : null;
      const size = a.physicalSizeCm ?? null;
      const meta: WoodMeta = { id: a.id, grainAxis, physicalSizeCm: size, tint: a.tint === 'family' ? 'family' : 'none', repeatM: woodRepeatM(size) };
      return [a.id, meta];
    }),
);

export function woodMeta(textureId: string): WoodMeta | undefined {
  return META.get(textureId);
}

// ---------------------------------------------------------------------------------------------
// Color math, pure (tested against shared/materials/wood_vectors/tint.json).
// ---------------------------------------------------------------------------------------------

export type Rgb3 = readonly [number, number, number];

const SRGB_LUT = Float64Array.from({ length: 256 }, (_, i) => {
  const s = i / 255;
  return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
});

export const srgb8ToLinear = (c: number): number => SRGB_LUT[Math.max(0, Math.min(255, Math.round(c)))]!;

/** Mean of lin(byte) per channel over RGBA pixels. */
export function meanLinearRgb(rgba: ArrayLike<number>): Rgb3 {
  const sum = [0, 0, 0];
  const n = Math.floor(rgba.length / 4);
  for (let i = 0; i < n * 4; i += 4) {
    sum[0]! += SRGB_LUT[rgba[i]!]!;
    sum[1]! += SRGB_LUT[rgba[i + 1]!]!;
    sum[2]! += SRGB_LUT[rgba[i + 2]!]!;
  }
  return n === 0 ? [0, 0, 0] : [sum[0]! / n, sum[1]! / n, sum[2]! / n];
}

/** Mean of the raw green channel (byte / 255) over RGBA pixels: roughness maps are data. */
export function meanRawGreen(rgba: ArrayLike<number>): number {
  let sum = 0;
  const n = Math.floor(rgba.length / 4);
  for (let i = 1; i < n * 4; i += 4) sum += rgba[i]!;
  return n === 0 ? 0 : sum / n / 255;
}

/** Linear factor that turns the map's mean into the family tint. */
export function tintFactor(meanLinear: Rgb3, tintSrgb8: readonly [number, number, number]): Rgb3 {
  return [0, 1, 2].map((k) => srgb8ToLinear(tintSrgb8[k]!) / Math.max(meanLinear[k]!, 1e-4)) as unknown as Rgb3;
}

export function roughnessFactor(meanRaw: number, roughness: number): number {
  return roughness / Math.max(meanRaw, 1e-4);
}

/**
 * Transposes an RGBA image in UV space, T(u, v) = O(v, u), for images shown with flipY = true
 * (v up). In pixel rows from the top: T[r][x] = O[hO - 1 - x][wO - 1 - r], and T is hO wide and
 * wO tall. `swapRedGreen` swaps a tangent-space normal map's x and y along with the axes.
 */
export function transposeUv(
  src: ArrayLike<number>,
  wO: number,
  hO: number,
  swapRedGreen: boolean,
): { data: Uint8ClampedArray<ArrayBuffer>; width: number; height: number } {
  const width = hO;
  const height = wO;
  const out = new Uint8ClampedArray(width * height * 4);
  for (let r = 0; r < height; r++) {
    for (let x = 0; x < width; x++) {
      const s = ((hO - 1 - x) * wO + (wO - 1 - r)) * 4;
      const d = (r * width + x) * 4;
      out[d] = src[swapRedGreen ? s + 1 : s]!;
      out[d + 1] = src[swapRedGreen ? s : s + 1]!;
      out[d + 2] = src[s + 2]!;
      out[d + 3] = src[s + 3]!;
    }
  }
  return { data: out, width, height };
}

// ---------------------------------------------------------------------------------------------
// Runtime: decode the embedded maps once.
// ---------------------------------------------------------------------------------------------

export interface WoodSet {
  readonly meta: WoodMeta;
  readonly color: Texture;
  readonly roughness: Texture;
  readonly normal: Texture | null;
  readonly meanLinear: Rgb3;
  readonly meanRoughness: number;
}

const loaded = new Map<string, WoodSet>();
let preload: Promise<void> | null = null;

/** Texture ids this build embeds maps for. */
export function embeddedWood(): string[] {
  return Object.keys(WOOD_MAPS).filter((id) => WOOD_MAPS[id]?.color && WOOD_MAPS[id]?.roughness);
}

/** The decoded set, or undefined when the build has none (flat tint) or it isn't decoded yet. */
export function woodSet(textureId: string | null): WoodSet | undefined {
  return textureId === null ? undefined : loaded.get(textureId);
}

function bytes(b64: string): Uint8Array<ArrayBuffer> {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

interface Decoded {
  readonly canvas: HTMLCanvasElement;
  readonly pixels: Uint8ClampedArray;
}

/** JPEG bytes to a canvas, transposed for v-grain textures. createImageBitmap uses no URL at all. */
async function decode(b64: string, transpose: boolean, normal: boolean): Promise<Decoded> {
  const bitmap = await createImageBitmap(new Blob([bytes(b64)], { type: 'image/jpeg' }), { colorSpaceConversion: 'none', premultiplyAlpha: 'none' });
  const canvas = document.createElement('canvas');
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('no 2D canvas');
  ctx.drawImage(bitmap, 0, 0);
  bitmap.close();
  let img = ctx.getImageData(0, 0, canvas.width, canvas.height);
  if (transpose) {
    const t = transposeUv(img.data, img.width, img.height, normal);
    canvas.width = t.width;
    canvas.height = t.height;
    img = new ImageData(t.data, t.width, t.height);
    ctx.putImageData(img, 0, 0);
  }
  return { canvas, pixels: img.data };
}

function texture(canvas: HTMLCanvasElement, meta: WoodMeta, srgb: boolean): Texture {
  const t = new CanvasTexture(canvas);
  t.colorSpace = srgb ? SRGBColorSpace : NoColorSpace;
  t.wrapS = RepeatWrapping;
  t.wrapT = RepeatWrapping;
  t.repeat.set(1 / meta.repeatM, 1 / meta.repeatM);
  t.flipY = true;
  t.needsUpdate = true;
  return t;
}

async function loadSet(id: string): Promise<void> {
  const maps = WOOD_MAPS[id];
  const meta = META.get(id);
  if (!maps?.color || !maps.roughness || !meta) return;
  const transpose = meta.grainAxis === 'v';
  const [color, rough, normal] = await Promise.all([
    decode(maps.color, transpose, false),
    decode(maps.roughness, transpose, false),
    maps.normal ? decode(maps.normal, transpose, true) : Promise.resolve(null),
  ]);
  loaded.set(id, {
    meta,
    color: texture(color.canvas, meta, true),
    roughness: texture(rough.canvas, meta, false),
    normal: normal ? texture(normal.canvas, meta, false) : null,
    meanLinear: meanLinearRgb(color.pixels),
    meanRoughness: meanRawGreen(rough.pixels),
  });
}

/**
 * Decodes every embedded wood set once. Never rejects: a set that fails to decode stays flat,
 * and the failures come back as notes for the UI.
 */
const preloadNotes: string[] = [];

export function preloadWoodTextures(): Promise<string[]> {
  preload ??= Promise.all(
    embeddedWood().map((id) =>
      loadSet(id).catch((e: unknown) => {
        preloadNotes.push(`Wood texture "${id}" could not be decoded (${String(e)}); it renders in a flat color.`);
      }),
    ),
  ).then(() => undefined);
  return preload.then(() => [...preloadNotes]);
}
