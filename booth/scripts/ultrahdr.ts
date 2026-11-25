// Build-time Ultra HDR encoder for the booth's environments (README, "HDRIs").
//
// The 1K Radiance .hdr files are 1.2 to 1.7 MB each, and base64 makes them a third bigger. An
// Ultra HDR JPEG (an ordinary sRGB JPEG plus a gain-map JPEG that restores the HDR range) holds
// the same lighting in a fraction of that, and three's UltraHDRLoader decodes it in the browser
// from memory, so the CSP still blocks every fetch.
//
// Ported from spikes/s8/src/ultrahdr.ts, which the S8 smoke test proved against three r187's
// UltraHDRLoader and the path tracer. The spike made its JPEGs with canvas.toBlob; here jpeg-js
// (pure JS, no native code) encodes them in Node.
//
// Container (Android Ultra HDR v1, the subset three's UltraHDRLoader reads):
//   primary:  SOI, APP1 XMP (GContainer directory), APP2 MPF, rest of the SDR JPEG
//   gain map: SOI, APP1 XMP (hdrgm parameters), rest of the gain-map JPEG
//
// The decoder in this file mirrors UltraHDRLoader._applyGainmapToSDR, so Vitest and the build can
// measure the round-trip error without a browser.
import jpeg from 'jpeg-js';
import { FloatType } from 'three';
import { HDRLoader } from 'three/examples/jsm/loaders/HDRLoader.js';

export interface GainMapParams {
  /** log2 range of the boost codes 0 and 255 (before the loader's weight). */
  readonly gainMapMin: number;
  readonly gainMapMax: number;
  readonly hdrCapacityMin: number;
  readonly hdrCapacityMax: number;
  /** Offsets as written to XMP (the loader multiplies them by 64). */
  readonly offsetSdr: number;
  readonly offsetHdr: number;
}

/** Linear float RGBA, rows top to bottom, as three's HDRLoader returns with FloatType. */
export interface HdrImage {
  readonly width: number;
  readonly height: number;
  readonly data: Float32Array;
}

/** Parse a Radiance .hdr with three's own HDRLoader, the one the booth used to run in the browser. */
export function readHdr(bytes: Uint8Array): HdrImage {
  const buf = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
  const r = new HDRLoader().setDataType(FloatType).parse(buf);
  if (!(r.data instanceof Float32Array) || r.width === undefined || r.height === undefined) throw new Error('HDRLoader did not return float data');
  return { width: r.width, height: r.height, data: r.data };
}

const XMP_NS = 'http://ns.adobe.com/xap/1.0/\0';

// --- container --------------------------------------------------------------------------------

function segment(marker: number, payload: Uint8Array): Uint8Array {
  const len = payload.length + 2;
  if (len > 0xffff) throw new Error('JPEG segment too long');
  const out = new Uint8Array(len + 2);
  out[0] = 0xff;
  out[1] = marker;
  out[2] = len >> 8;
  out[3] = len & 0xff;
  out.set(payload, 4);
  return out;
}

const ascii = (s: string): Uint8Array => new TextEncoder().encode(s);

function concat(parts: readonly Uint8Array[]): Uint8Array {
  const out = new Uint8Array(parts.reduce((s, p) => s + p.length, 0));
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}

function assertJpeg(j: Uint8Array): void {
  if (j[0] !== 0xff || j[1] !== 0xd8) throw new Error('not a JPEG (missing SOI)');
}

export function primaryXmp(gainMapLength: number): string {
  return (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">' +
    '<rdf:Description xmlns:Container="http://ns.google.com/photos/1.0/container/" ' +
    'xmlns:Item="http://ns.google.com/photos/1.0/container/item/" ' +
    'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" hdrgm:Version="1.0">' +
    '<Container:Directory><rdf:Seq>' +
    '<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>' +
    `<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="GainMap" Item:Mime="image/jpeg" Item:Length="${gainMapLength}"/></rdf:li>` +
    '</rdf:Seq></Container:Directory></rdf:Description></rdf:RDF></x:xmpmeta>'
  );
}

export function gainMapXmp(p: GainMapParams): string {
  return (
    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">' +
    '<rdf:Description xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" hdrgm:Version="1.0" ' +
    `hdrgm:GainMapMin="${p.gainMapMin}" hdrgm:GainMapMax="${p.gainMapMax}" hdrgm:Gamma="1" ` +
    `hdrgm:OffsetSDR="${p.offsetSdr}" hdrgm:OffsetHDR="${p.offsetHdr}" ` +
    `hdrgm:HDRCapacityMin="${p.hdrCapacityMin}" hdrgm:HDRCapacityMax="${p.hdrCapacityMax}" ` +
    'hdrgm:BaseRenditionIsHDR="False"/></rdf:RDF></x:xmpmeta>'
  );
}

/** MPF APP2 payload ("MPF\0" + little-endian TIFF IFD with two MP entries). */
export function mpfPayload(primarySize: number, gainMapSize: number, gainMapOffset: number): Uint8Array {
  const buf = new Uint8Array(4 + 8 + 2 + 3 * 12 + 4 + 2 * 16);
  const dv = new DataView(buf.buffer);
  buf.set(ascii('MPF\0'), 0);
  const t = 4; // TIFF header start; MPF offsets are relative to it
  dv.setUint32(t, 0x49492a00, false); // "II*\0"
  dv.setUint32(t + 4, 8, true); // first IFD
  let o = t + 8;
  dv.setUint16(o, 3, true);
  o += 2;
  const entriesAt = 8 + 2 + 3 * 12 + 4; // TIFF-relative offset of the MP entry list = 50
  const tag = (id: number, type: number, count: number, value: number | Uint8Array): void => {
    dv.setUint16(o, id, true);
    dv.setUint16(o + 2, type, true);
    dv.setUint32(o + 4, count, true);
    if (value instanceof Uint8Array) buf.set(value, o + 8);
    else dv.setUint32(o + 8, value, true);
    o += 12;
  };
  tag(0xb000, 7, 4, ascii('0100')); // MPFVersion
  tag(0xb001, 4, 1, 2); // NumberOfImages
  tag(0xb002, 7, 32, entriesAt); // MPEntry
  dv.setUint32(o, 0, true); // no next IFD
  o += 4;
  dv.setUint32(o, 0x030000, true); // entry 1: primary, baseline JPEG, representative image
  dv.setUint32(o + 4, primarySize, true);
  dv.setUint32(o + 8, 0, true);
  o += 16;
  dv.setUint32(o, 0, true); // entry 2: gain map
  dv.setUint32(o + 4, gainMapSize, true);
  dv.setUint32(o + 8, gainMapOffset, true);
  return buf;
}

/** Drop APP1–APP15 segments, so the only XMP and MPF the loader sees are ours. Keeps APP0 (JFIF). */
export function stripAppSegments(jpegBytes: Uint8Array): Uint8Array {
  assertJpeg(jpegBytes);
  const keep: Uint8Array[] = [jpegBytes.subarray(0, 2)];
  let o = 2;
  while (o + 4 <= jpegBytes.length && jpegBytes[o] === 0xff) {
    const marker = jpegBytes[o + 1] ?? 0;
    if (marker < 0xe0 || marker > 0xef) break;
    const len = ((jpegBytes[o + 2] ?? 0) << 8) | (jpegBytes[o + 3] ?? 0);
    if (marker === 0xe0) keep.push(jpegBytes.subarray(o, o + 2 + len));
    o += 2 + len;
  }
  keep.push(jpegBytes.subarray(o));
  return concat(keep);
}

/** Assemble an Ultra HDR JPEG from an SDR JPEG and a gain-map JPEG of the same aspect. */
export function assembleUltraHdr(sdrIn: Uint8Array, gainIn: Uint8Array, p: GainMapParams): Uint8Array {
  const sdrJpeg = stripAppSegments(sdrIn);
  const gainJpeg = stripAppSegments(gainIn);
  const soi = new Uint8Array([0xff, 0xd8]);
  const gain = concat([soi, segment(0xe1, concat([ascii(XMP_NS), ascii(gainMapXmp(p))])), gainJpeg.subarray(2)]);
  const xmp = segment(0xe1, concat([ascii(XMP_NS), ascii(primaryXmp(gain.length))]));
  const mpfLen = segment(0xe2, mpfPayload(0, 0, 0)).length; // fixed length
  const primarySize = 2 + xmp.length + mpfLen + (sdrJpeg.length - 2);
  const mpfStart = 2 + xmp.length;
  const tiffStart = mpfStart + 4 + 4; // marker(2) + length(2) + "MPF\0"(4)
  const gainOffset = primarySize - tiffStart;
  const mpf = segment(0xe2, mpfPayload(primarySize, gain.length, gainOffset));
  return concat([soi, xmp, mpf, sdrJpeg.subarray(2), gain]);
}

/** Split an Ultra HDR file written by assembleUltraHdr into its two JPEGs and gain-map params. */
export function splitUltraHdr(bytes: Uint8Array): { primary: Uint8Array; gain: Uint8Array; params: GainMapParams } {
  assertJpeg(bytes);
  // Find our MPF segment: APP2 starting with "MPF\0".
  let o = 2;
  while (o + 4 <= bytes.length && bytes[o] === 0xff) {
    const marker = bytes[o + 1] ?? 0;
    const len = ((bytes[o + 2] ?? 0) << 8) | (bytes[o + 3] ?? 0);
    if (marker === 0xe2 && String.fromCharCode(...bytes.subarray(o + 4, o + 8)) === 'MPF\0') {
      const tiff = o + 8;
      const dv = new DataView(bytes.buffer, bytes.byteOffset);
      const entries = tiff + 50;
      const primarySize = dv.getUint32(entries + 4, true);
      const gainSize = dv.getUint32(entries + 16 + 4, true);
      const gainOffset = dv.getUint32(entries + 16 + 8, true);
      const gain = bytes.subarray(tiff + gainOffset, tiff + gainOffset + gainSize);
      const xmp = new TextDecoder().decode(gain.subarray(0, Math.min(gain.length, 4096)));
      const attr = (name: string): number => {
        const m = new RegExp(`hdrgm:${name}="([^"]+)"`).exec(xmp);
        if (!m?.[1]) throw new Error(`gain map XMP has no ${name}`);
        return Number(m[1]);
      };
      return {
        primary: bytes.subarray(0, primarySize),
        gain,
        params: {
          gainMapMin: attr('GainMapMin'),
          gainMapMax: attr('GainMapMax'),
          hdrCapacityMin: attr('HDRCapacityMin'),
          hdrCapacityMax: attr('HDRCapacityMax'),
          offsetSdr: attr('OffsetSDR'),
          offsetHdr: attr('OffsetHDR'),
        },
      };
    }
    if (marker < 0xe0 || marker > 0xef) break;
    o += 2 + len;
  }
  throw new Error('no MPF segment: not an Ultra HDR file from this encoder');
}

// --- gain math --------------------------------------------------------------------------------

/** Extended sRGB encode: keeps going above 1 so HDR values survive. */
export function linearToSrgb(v: number): number {
  if (v <= 0.0031308) return 12.92 * v;
  return 1.055 * Math.pow(v, 1 / 2.4) - 0.055;
}

/** UltraHDRLoader._srgbToLinear, on 0–255 (and above) encoded values. */
export function loaderSrgbToLinear(value: number): number {
  if (value < 10.31475) return value * 0.000303527;
  return Math.pow(value * 0.003717127 + 0.0521327014, 2.4);
}

/** The weight three's UltraHDRLoader applies to the encoded boost (it assumes a display boost). */
export function loaderWeight(hdrCapacityMin: number, hdrCapacityMax: number): number {
  const maxDisplayBoost = Math.pow(1.8, hdrCapacityMax * 0.5);
  const w = (Math.log2(maxDisplayBoost) - hdrCapacityMin) / (hdrCapacityMax - hdrCapacityMin);
  return Math.min(Math.max(w, 0), 1);
}

/** What the loader produces for one channel: sdr and gain are 0–255 codes. */
export function decodeChannel(sdr: number, gain: number, p: GainMapParams): number {
  const w = loaderWeight(p.hdrCapacityMin, p.hdrCapacityMax);
  const logBoost = p.gainMapMin + (p.gainMapMax - p.gainMapMin) * (gain / 255);
  const scale = logBoost * w === 0 ? 1 : Math.pow(2, logBoost * w);
  const hdr = (sdr + p.offsetSdr * 64) * scale - p.offsetHdr * 64;
  return Math.min(Math.max(loaderSrgbToLinear(hdr), 0), 65504);
}

export interface EncodeOptions {
  /** JPEG quality of the SDR base image, 1–100. */
  readonly sdrQuality?: number;
  /** JPEG quality of the gain map, 1–100. */
  readonly gainQuality?: number;
  /** Gain map size divisor: 1 (full size) or 2 (half). The loader scales it back up. */
  readonly gainScale?: 1 | 2;
}

export interface EncodeResult {
  readonly bytes: Uint8Array;
  readonly params: GainMapParams;
  readonly peak: number;
}

const HDR_CAPACITY_MAX = 4; // any value works: with HDRCapacityMin 0 the loader's weight is constant
const MIN_LOG_BOOST = -1.5; // lets the gain map correct SDR rounding and JPEG error downward

/**
 * Encode a linear HDR image as an Ultra HDR JPEG three's UltraHDRLoader decodes back to (about)
 * the same values. The gain map is computed against the decoded SDR JPEG, so it also corrects the
 * base image's compression error.
 */
export function encodeUltraHdr(img: HdrImage, opts: EncodeOptions = {}): EncodeResult {
  const { width, height, data } = img;
  const sdrQuality = opts.sdrQuality ?? 92;
  const gainQuality = opts.gainQuality ?? 92;
  const gs = opts.gainScale ?? 1;
  if (width % gs !== 0 || height % gs !== 0) throw new Error(`image size ${width}x${height} is not divisible by ${gs}`);
  const n = width * height;

  // SDR base: the clipped sRGB rendition.
  const sdr = new Uint8Array(n * 4);
  let peak = 0;
  for (let i = 0; i < n; i++) {
    for (let c = 0; c < 3; c++) {
      const v = Math.max(data[i * 4 + c] ?? 0, 0);
      if (v > peak) peak = v;
      sdr[i * 4 + c] = Math.round(Math.min(Math.max(linearToSrgb(Math.min(v, 1)), 0), 1) * 255);
    }
    sdr[i * 4 + 3] = 255;
  }
  const sdrJpeg = new Uint8Array(jpeg.encode({ width, height, data: sdr }, sdrQuality).data);
  const sdrDecoded = jpeg.decode(sdrJpeg, { useTArray: true, formatAsRGBA: true }).data;

  // Boost needed per channel, in the loader's log2 units before its weight.
  const w = loaderWeight(0, HDR_CAPACITY_MAX);
  const boost = new Float32Array(n * 3);
  let maxBoost = 0;
  let minBoost = 0;
  for (let i = 0; i < n; i++) {
    for (let c = 0; c < 3; c++) {
      const target = linearToSrgb(Math.max(data[i * 4 + c] ?? 0, 0)) * 255;
      const b = Math.log2((target + 1) / ((sdrDecoded[i * 4 + c] ?? 0) + 1)) / w;
      boost[i * 3 + c] = b;
      if (b > maxBoost) maxBoost = b;
      if (b < minBoost) minBoost = b;
    }
  }
  const params: GainMapParams = {
    gainMapMin: Math.max(minBoost, MIN_LOG_BOOST),
    gainMapMax: Math.max(maxBoost * 1.001, 0.1),
    hdrCapacityMin: 0,
    hdrCapacityMax: HDR_CAPACITY_MAX,
    offsetSdr: 1 / 64,
    offsetHdr: 1 / 64,
  };

  // Gain map, optionally averaged down (in log space) by gs.
  const gw = width / gs;
  const gh = height / gs;
  const gain = new Uint8Array(gw * gh * 4);
  const range = params.gainMapMax - params.gainMapMin;
  for (let y = 0; y < gh; y++) {
    for (let x = 0; x < gw; x++) {
      for (let c = 0; c < 3; c++) {
        let s = 0;
        for (let dy = 0; dy < gs; dy++) for (let dx = 0; dx < gs; dx++) s += boost[((y * gs + dy) * width + x * gs + dx) * 3 + c] ?? 0;
        const b = s / (gs * gs);
        gain[(y * gw + x) * 4 + c] = Math.round(Math.min(Math.max((b - params.gainMapMin) / range, 0), 1) * 255);
      }
      gain[(y * gw + x) * 4 + 3] = 255;
    }
  }
  const gainJpeg = new Uint8Array(jpeg.encode({ width: gw, height: gh, data: gain }, gainQuality).data);
  return { bytes: assembleUltraHdr(sdrJpeg, gainJpeg, params), params, peak };
}

/**
 * Decode an Ultra HDR file the way UltraHDRLoader does (nearest-neighbor gain-map upscaling
 * instead of the canvas's bilinear one). For tests and the build's error report.
 */
export function decodeUltraHdr(bytes: Uint8Array): HdrImage {
  const { primary, gain, params } = splitUltraHdr(bytes);
  const s = jpeg.decode(primary, { useTArray: true, formatAsRGBA: true });
  const g = jpeg.decode(gain, { useTArray: true, formatAsRGBA: true });
  const out = new Float32Array(s.width * s.height * 4);
  for (let y = 0; y < s.height; y++) {
    const gy = Math.min(Math.floor((y * g.height) / s.height), g.height - 1);
    for (let x = 0; x < s.width; x++) {
      const gx = Math.min(Math.floor((x * g.width) / s.width), g.width - 1);
      const i = (y * s.width + x) * 4;
      const gi = (gy * g.width + gx) * 4;
      for (let c = 0; c < 3; c++) out[i + c] = decodeChannel(s.data[i + c] ?? 0, g.data[gi + c] ?? 0, params);
      out[i + 3] = 1;
    }
  }
  return { width: s.width, height: s.height, data: out };
}

// --- comparison -------------------------------------------------------------------------------

/**
 * Irradiance on an upward-facing surface (three's +Y up) from an equirect image whose row 0 is
 * straight up, the orientation of .hdr files and Ultra HDR JPEGs. Linear RGB.
 */
export function upwardIrradiance(img: HdrImage): [number, number, number] {
  const { width, height, data } = img;
  const e: [number, number, number] = [0, 0, 0];
  const dTheta = (2 * Math.PI) / width;
  const dPhi = Math.PI / height;
  for (let y = 0; y < height / 2; y++) {
    const phi = ((y + 0.5) / height) * Math.PI; // polar angle from +Y
    const wgt = Math.cos(phi) * Math.sin(phi) * dTheta * dPhi;
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 4;
      e[0] += (data[i] ?? 0) * wgt;
      e[1] += (data[i + 1] ?? 0) * wgt;
      e[2] += (data[i + 2] ?? 0) * wgt;
    }
  }
  return e;
}

export interface RoundTripStats {
  /** Median relative luminance error per pixel. */
  readonly medianRelError: number;
  /** 99th percentile relative luminance error per pixel. */
  readonly p99RelError: number;
  /** Relative error of the total (mean) luminance, the environment's overall brightness. */
  readonly meanLuminanceError: number;
  /** Relative error of the irradiance on an upward-facing floor (luminance). */
  readonly floorIrradianceError: number;
}

const lum = (r: number, g: number, b: number): number => 0.2126 * r + 0.7152 * g + 0.0722 * b;

export function compareHdr(a: HdrImage, b: HdrImage): RoundTripStats {
  if (a.width !== b.width || a.height !== b.height) throw new Error('size mismatch');
  const n = a.width * a.height;
  const rel = new Float32Array(n);
  let sa = 0;
  let sb = 0;
  for (let i = 0; i < n; i++) {
    const la = lum(a.data[i * 4] ?? 0, a.data[i * 4 + 1] ?? 0, a.data[i * 4 + 2] ?? 0);
    const lb = lum(b.data[i * 4] ?? 0, b.data[i * 4 + 1] ?? 0, b.data[i * 4 + 2] ?? 0);
    sa += la;
    sb += lb;
    rel[i] = Math.abs(lb - la) / Math.max(la, 1e-3);
  }
  rel.sort();
  const ea = upwardIrradiance(a);
  const eb = upwardIrradiance(b);
  const la = lum(...ea);
  return {
    medianRelError: rel[Math.floor(n / 2)] ?? 0,
    p99RelError: rel[Math.floor(n * 0.99)] ?? 0,
    meanLuminanceError: Math.abs(sb - sa) / Math.max(sa, 1e-9),
    floorIrradianceError: Math.abs(lum(...eb) - la) / Math.max(la, 1e-9),
  };
}
