// Procedural environments (no HDRI downloads) and the in-browser Ultra HDR self-test.
import {
  DataTexture,
  EquirectangularReflectionMapping,
  FloatType,
  HalfFloatType,
  LinearFilter,
  LinearSRGBColorSpace,
  RGBAFormat,
  type Texture,
} from 'three';
import { HDRLoader } from 'three/examples/jsm/loaders/HDRLoader.js';
import { UltraHDRLoader } from 'three/examples/jsm/loaders/UltraHDRLoader.js';
import { assembleUltraHdr, encodeChannel, paramsForPeak } from './ultrahdr';

export interface StudioOptions {
  width?: number;
  height?: number;
  /** Peak softbox radiance (linear). */
  key?: number;
  /** Base brightness of the walls/sky. */
  ambient?: number;
}

/**
 * Studio-like equirect, Y up in three.js convention: a gray dome, a big key softbox, a fill and a
 * top strip. Bright, smallish emitters make it a fair convergence test.
 */
export function studioEnvData(o: StudioOptions = {}): { data: Float32Array; width: number; height: number } {
  const width = o.width ?? 512;
  const height = o.height ?? 256;
  const key = o.key ?? 14;
  const ambient = o.ambient ?? 0.35;
  const data = new Float32Array(width * height * 4);
  const box = (lon: number, lat: number, cLon: number, cLat: number, hw: number, hh: number) => {
    let dl = Math.abs(lon - cLon);
    dl = Math.min(dl, 2 * Math.PI - dl);
    const sx = Math.max(0, 1 - Math.max(0, dl - hw) / 0.03);
    const sy = Math.max(0, 1 - Math.max(0, Math.abs(lat - cLat) - hh) / 0.03);
    return sx * sy;
  };
  const D = Math.PI / 180;
  for (let y = 0; y < height; y++) {
    // three.js samples data-texture row 0 as v = 0, the bottom (latitude -90°), when flipY is false
    const lat = ((y + 0.5) / height - 0.5) * Math.PI;
    for (let x = 0; x < width; x++) {
      const lon = ((x + 0.5) / width) * 2 * Math.PI - Math.PI;
      const up = Math.sin(lat);
      let v = up >= 0 ? ambient * (0.55 + 0.45 * up) : ambient * 0.25;
      v += key * box(lon, lat, -40 * D, 30 * D, 22 * D, 14 * D);
      v += key * 0.35 * box(lon, lat, 120 * D, 20 * D, 18 * D, 18 * D);
      v += key * 0.5 * box(lon, lat, 0, 80 * D, 60 * D, 4 * D);
      const i = (y * width + x) * 4;
      // slightly warm key, neutral elsewhere
      data[i] = v * 1.0;
      data[i + 1] = v * 0.98;
      data[i + 2] = v * 0.95;
      data[i + 3] = 1;
    }
  }
  return { data, width, height };
}

export function makeEquirect(data: Float32Array | Uint16Array, width: number, height: number, half = false): DataTexture {
  const tex = new DataTexture(data, width, height, RGBAFormat, half ? HalfFloatType : FloatType);
  tex.mapping = EquirectangularReflectionMapping;
  tex.colorSpace = LinearSRGBColorSpace;
  tex.minFilter = LinearFilter;
  tex.magFilter = LinearFilter;
  tex.generateMipmaps = false;
  tex.flipY = false;
  tex.needsUpdate = true;
  return tex;
}

export function studioEnv(o?: StudioOptions): DataTexture {
  const { data, width, height } = studioEnvData(o);
  return makeEquirect(data, width, height);
}

function canvasJpeg(img: ImageData, quality: number): Promise<Uint8Array> {
  const c = document.createElement('canvas');
  c.width = img.width;
  c.height = img.height;
  c.getContext('2d')!.putImageData(img, 0, 0);
  return new Promise((res, rej) =>
    c.toBlob(
      (b) => (b ? b.arrayBuffer().then((a) => res(new Uint8Array(a)), rej) : rej(new Error('toBlob failed'))),
      'image/jpeg',
      quality,
    ),
  );
}

/** Encode the procedural studio as an Ultra HDR JPEG, entirely in the browser. */
export async function encodeStudioUltraHdr(): Promise<{ bytes: Uint8Array; peak: number }> {
  const { data, width, height } = studioEnvData({ width: 512, height: 256 });
  let peak = 1;
  for (let i = 0; i < data.length; i += 4) peak = Math.max(peak, data[i]!, data[i + 1]!, data[i + 2]!);
  const p = paramsForPeak(peak);
  const sdr = new ImageData(width, height);
  const gain = new ImageData(width, height);
  for (let i = 0; i < data.length; i += 4) {
    // our data is bottom row first; a JPEG is top row first
    const px = i / 4;
    const o = ((height - 1 - Math.floor(px / width)) * width + (px % width)) * 4;
    for (let c = 0; c < 3; c++) {
      const e = encodeChannel(data[i + c]!, p);
      sdr.data[o + c] = e.sdr;
      gain.data[o + c] = e.gain;
    }
    sdr.data[o + 3] = 255;
    gain.data[o + 3] = 255;
  }
  const [s, g] = await Promise.all([canvasJpeg(sdr, 0.95), canvasJpeg(gain, 0.95)]);
  return { bytes: assembleUltraHdr(s, g, p), peak };
}

export interface LoadedEnv {
  texture: Texture;
  maxValue: number;
  width: number;
  height: number;
  format: string;
}

function maxOf(data: ArrayLike<number>, half: boolean): number {
  let m = 0;
  for (let i = 0; i < data.length; i++) {
    if (i % 4 === 3) continue;
    const v = half ? halfToFloat(data[i]!) : data[i]!;
    if (v > m) m = v;
  }
  return m;
}

function halfToFloat(h: number): number {
  const s = (h & 0x8000) >> 15;
  const e = (h & 0x7c00) >> 10;
  const f = h & 0x03ff;
  if (e === 0) return (s ? -1 : 1) * Math.pow(2, -14) * (f / 1024);
  if (e === 0x1f) return f ? NaN : (s ? -1 : 1) * Infinity;
  return (s ? -1 : 1) * Math.pow(2, e - 15) * (1 + f / 1024);
}

/** Parse Ultra HDR bytes with three's UltraHDRLoader (HalfFloat output). */
export function loadUltraHdr(bytes: Uint8Array, timeoutMs = 15000): Promise<LoadedEnv> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('UltraHDRLoader timed out (decode failed?)')), timeoutMs);
    try {
      const loader = new UltraHDRLoader();
      loader.setDataType(HalfFloatType);
      const buf = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
      loader.parse(buf, (tex) => {
        clearTimeout(timer);
        // three r187 passes `data`; @types/three still calls it `hdrBuffer`
        const raw = tex as unknown as { data?: Uint16Array; hdrBuffer?: Uint16Array };
        const data = raw.data ?? raw.hdrBuffer;
        if (!data) return reject(new Error('UltraHDRLoader returned no pixel data'));
        const texture = makeEquirect(data, tex.width, tex.height, true);
        texture.flipY = true;
        resolve({
          texture,
          maxValue: maxOf(data, true),
          width: tex.width,
          height: tex.height,
          format: 'Ultra HDR JPEG',
        });
      });
    } catch (e) {
      clearTimeout(timer);
      reject(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

/** Parse a Radiance .hdr a user dropped. */
export function loadRgbe(bytes: ArrayBuffer): LoadedEnv {
  const loader = new HDRLoader();
  loader.setDataType(FloatType);
  const r = loader.parse(bytes);
  if (!r) throw new Error('HDRLoader could not parse the file');
  const data = r.data as Float32Array;
  const width = r.width ?? 0;
  const height = r.height ?? 0;
  const texture = makeEquirect(data, width, height);
  texture.flipY = true;
  return { texture, maxValue: maxOf(data, false), width, height, format: 'Radiance HDR' };
}
