// Environment maps. HDRIs come from shared/assets/manifest.json through fetch_assets.py into the
// gitignored assets-cache/booth/. They are never committed.
//
// Why HDRIs are bundled instead of fetched from a URL: the page's CSP has connect-src 'none', and
// fetch() and XMLHttpRequest are governed by connect-src even for same-origin and data: URLs. So
// the build embeds whatever HDRIs exist in assets-cache/booth/ (see the boothAssets plugin in
// vite.config.ts) and decodes them here from memory. If an HDRI is missing (the normal state of
// a fresh clone, and CI), the booth uses a neutral gradient environment and says so.
//
// The build embeds each HDRI either as an Ultra HDR JPEG (the default, scripts/ultrahdr.ts) or as
// the original Radiance .hdr (BOOTH_HDRI_FORMAT=hdr). Ultra HDR decodes asynchronously (the
// browser decodes the two JPEGs), so loading returns a promise; decoded maps are cached.
import { DataTexture, EquirectangularReflectionMapping, HalfFloatType, LinearFilter, LinearSRGBColorSpace, RGBAFormat, type Texture, type TextureDataType } from 'three';
import { HDRLoader } from 'three/examples/jsm/loaders/HDRLoader.js';
import { UltraHDRLoader } from 'three/examples/jsm/loaders/UltraHDRLoader.js';
import { GradientEquirectTexture } from 'three-gpu-pathtracer';
import { HDRI_ASSETS } from 'virtual:booth-hdri';

/** How the environment reached the renderer, for provenance. */
export type EnvEncoding = 'ultrahdr' | 'hdr' | 'fallback';

export interface LoadedEnvironment {
  readonly texture: Texture;
  /** "hdri" when the asset was embedded, "fallback" for the neutral gradient. */
  readonly kind: 'hdri' | 'fallback';
  readonly encoding: EnvEncoding;
  readonly note: string | null;
}

function decodeBase64(b64: string): ArrayBuffer {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

let fallback: GradientEquirectTexture | null = null;

/** A soft neutral studio: light gray above, darker gray below. */
export function neutralEnvironment(): Texture {
  if (fallback) return fallback;
  const g = new GradientEquirectTexture(64);
  g.topColor.setRGB(0.9, 0.9, 0.9);
  g.bottomColor.setRGB(0.18, 0.18, 0.18);
  g.exponent = 1.5;
  g.update();
  fallback = g;
  return g;
}

const neutral = (note: string | null): LoadedEnvironment => ({ texture: neutralEnvironment(), kind: 'fallback', encoding: 'fallback', note });

const cache = new Map<string, LoadedEnvironment>();

export function hdriAvailable(assetId: string): boolean {
  return HDRI_ASSETS[assetId] !== undefined;
}

/** The decoded environment if it's ready (or can't be loaded at all), without waiting. */
export function cachedEnvironment(assetId: string): LoadedEnvironment | null {
  const hit = cache.get(assetId);
  if (hit) return hit;
  if (!HDRI_ASSETS[assetId]) {
    return neutral(`HDRI "${assetId}" isn't in this build (run shared/assets/fetch_assets.py, then rebuild). Using a neutral environment.`);
  }
  return null;
}

function equirectTexture(data: Uint16Array | Float32Array, width: number, height: number, type: TextureDataType): DataTexture {
  const tex = new DataTexture(data, width, height, RGBAFormat, type);
  tex.colorSpace = LinearSRGBColorSpace;
  tex.minFilter = LinearFilter;
  tex.magFilter = LinearFilter;
  tex.generateMipmaps = false;
  // Both loaders return rows top (sky) first; flipY puts the sky up for the path tracer.
  tex.flipY = true;
  tex.mapping = EquirectangularReflectionMapping;
  tex.needsUpdate = true;
  return tex;
}

const ULTRAHDR_TIMEOUT_MS = 20_000;

/** UltraHDRLoader reports decode errors by throwing inside its own promise, so time out instead. */
function decodeUltraHdr(buffer: ArrayBuffer): Promise<DataTexture> {
  return new Promise((ok, fail) => {
    const timer = setTimeout(() => fail(new Error('Ultra HDR decode timed out')), ULTRAHDR_TIMEOUT_MS);
    try {
      new UltraHDRLoader().setDataType(HalfFloatType).parse(buffer, (r) => {
        clearTimeout(timer);
        // three r187 passes the pixels as `data`; @types/three 0.187 calls it `hdrBuffer`.
        const px = (r as unknown as { data?: Uint16Array | Float32Array }).data ?? r.hdrBuffer;
        ok(equirectTexture(px, r.width, r.height, r.type));
      });
    } catch (e) {
      clearTimeout(timer);
      fail(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

const pending = new Map<string, Promise<LoadedEnvironment>>();

/** Decode an embedded HDRI (once; later calls hit the cache). Never rejects: falls back instead. */
export function loadEnvironment(assetId: string): Promise<LoadedEnvironment> {
  const ready = cachedEnvironment(assetId);
  if (ready) return Promise.resolve(ready);
  const inFlight = pending.get(assetId);
  if (inFlight) return inFlight;
  const asset = HDRI_ASSETS[assetId];
  if (!asset) return Promise.resolve(neutral(null));
  const p = (async (): Promise<LoadedEnvironment> => {
    try {
      let texture: DataTexture;
      let encoding: EnvEncoding;
      if (asset.format === 'hdr') {
        const data = new HDRLoader().setDataType(HalfFloatType).parse(decodeBase64(asset.base64));
        if (!(data.data instanceof Uint16Array) || data.width === undefined || data.height === undefined) throw new Error('unexpected HDRLoader output');
        texture = equirectTexture(data.data, data.width, data.height, HalfFloatType);
        encoding = 'hdr';
      } else if (asset.format === 'ultrahdr') {
        texture = await decodeUltraHdr(decodeBase64(asset.base64));
        encoding = 'ultrahdr';
      } else {
        // Not cached: a later rebuild may fix it.
        return neutral(`HDRI format "${asset.format}" isn't supported. Using a neutral environment.`);
      }
      const env: LoadedEnvironment = { texture, kind: 'hdri', encoding, note: null };
      cache.set(assetId, env);
      return env;
    } catch (e) {
      return neutral(`HDRI "${assetId}" could not be decoded (${String(e)}). Using a neutral environment.`);
    } finally {
      pending.delete(assetId);
    }
  })();
  pending.set(assetId, p);
  return p;
}
