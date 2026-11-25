// Environment maps. HDRIs come from shared/assets/manifest.json through fetch_assets.py into the
// gitignored assets-cache/booth/. They are never committed.
//
// Why HDRIs are bundled instead of fetched from a URL: the page's CSP has connect-src 'none', and
// fetch() and XMLHttpRequest are governed by connect-src even for same-origin and data: URLs. So
// the build embeds whatever HDRIs exist in assets-cache/booth/ (see the boothAssets plugin in
// vite.config.ts) and decodes them here from memory. If an HDRI is missing (the normal state of
// a fresh clone, and CI), the booth uses a neutral gradient environment and says so.
import { DataTexture, EquirectangularReflectionMapping, HalfFloatType, LinearFilter, LinearSRGBColorSpace, RGBAFormat, type Texture } from 'three';
import { HDRLoader } from 'three/examples/jsm/loaders/HDRLoader.js';
import { GradientEquirectTexture } from 'three-gpu-pathtracer';
import { HDRI_ASSETS } from 'virtual:booth-hdri';

export interface LoadedEnvironment {
  readonly texture: Texture;
  /** "hdri" when the asset was embedded, "fallback" for the neutral gradient. */
  readonly kind: 'hdri' | 'fallback';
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

const cache = new Map<string, Texture>();

export function hdriAvailable(assetId: string): boolean {
  return HDRI_ASSETS[assetId] !== undefined;
}

export function loadEnvironment(assetId: string): LoadedEnvironment {
  const cached = cache.get(assetId);
  if (cached) return { texture: cached, kind: 'hdri', note: null };
  const asset = HDRI_ASSETS[assetId];
  if (!asset) {
    return {
      texture: neutralEnvironment(),
      kind: 'fallback',
      note: `HDRI "${assetId}" isn't in this build (run shared/assets/fetch_assets.py, then rebuild). Using a neutral environment.`,
    };
  }
  if (asset.format !== 'hdr') {
    // TODO(S8): Ultra HDR JPEG variants, if S8 shows the path tracer accepts them.
    return { texture: neutralEnvironment(), kind: 'fallback', note: `HDRI format "${asset.format}" isn't supported yet. Using a neutral environment.` };
  }
  try {
    const data = new HDRLoader().setDataType(HalfFloatType).parse(decodeBase64(asset.base64));
    const tex = new DataTexture(data.data, data.width, data.height, RGBAFormat, data.type);
    tex.colorSpace = LinearSRGBColorSpace;
    tex.minFilter = LinearFilter;
    tex.magFilter = LinearFilter;
    tex.generateMipmaps = false;
    tex.flipY = true;
    tex.mapping = EquirectangularReflectionMapping;
    tex.needsUpdate = true;
    cache.set(assetId, tex);
    return { texture: tex, kind: 'hdri', note: null };
  } catch (e) {
    return { texture: neutralEnvironment(), kind: 'fallback', note: `HDRI "${assetId}" could not be decoded (${String(e)}). Using a neutral environment.` };
  }
}
