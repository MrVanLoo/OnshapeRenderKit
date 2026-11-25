// A minimal Ultra HDR (JPEG + gain map) writer, so the spike can test three's UltraHDRLoader
// against the path tracer without downloading an asset. Pure byte and math helpers; the page
// supplies the two JPEGs from canvas.toBlob.
//
// Layout (Android Ultra HDR v1, the subset three's UltraHDRLoader reads):
//   primary:  SOI, APP1 XMP (GContainer directory), APP2 MPF, rest of the SDR JPEG
//   gain map: SOI, APP1 XMP (hdrgm parameters), rest of the gain-map JPEG

export interface GainMapParams {
  /** log2 of the smallest and largest boost the map encodes. */
  gainMapMin: number;
  gainMapMax: number;
  hdrCapacityMin: number;
  hdrCapacityMax: number;
  /** Offsets as written to XMP (the loader multiplies them by 64). */
  offsetSdr: number;
  offsetHdr: number;
}

const XMP_NS = 'http://ns.adobe.com/xap/1.0/\0';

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

function ascii(s: string): Uint8Array {
  return new TextEncoder().encode(s);
}

function concat(parts: Uint8Array[]): Uint8Array {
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
  const tag = (id: number, type: number, count: number, value: number | Uint8Array) => {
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
  // entry 1: primary, baseline JPEG, representative image
  dv.setUint32(o, 0x030000, true);
  dv.setUint32(o + 4, primarySize, true);
  dv.setUint32(o + 8, 0, true);
  o += 16;
  // entry 2: gain map
  dv.setUint32(o, 0, true);
  dv.setUint32(o + 4, gainMapSize, true);
  dv.setUint32(o + 8, gainMapOffset, true);
  return buf;
}

/**
 * Drop APP1–APP15 segments (EXIF, ICC, old XMP) a browser may have written, so the only XMP and
 * MPF the loader sees are ours. Keeps APP0 (JFIF) and everything from the first non-APP marker on.
 */
export function stripAppSegments(jpeg: Uint8Array): Uint8Array {
  assertJpeg(jpeg);
  const keep: Uint8Array[] = [jpeg.subarray(0, 2)];
  let o = 2;
  while (o + 4 <= jpeg.length && jpeg[o] === 0xff) {
    const marker = jpeg[o + 1]!;
    if (marker < 0xe0 || marker > 0xef) break;
    const len = (jpeg[o + 2]! << 8) | jpeg[o + 3]!;
    if (marker === 0xe0) keep.push(jpeg.subarray(o, o + 2 + len));
    o += 2 + len;
  }
  keep.push(jpeg.subarray(o));
  return concat(keep);
}

/** Assemble an Ultra HDR JPEG from an SDR JPEG and a gain-map JPEG of the same aspect. */
export function assembleUltraHdr(sdrIn: Uint8Array, gainIn: Uint8Array, p: GainMapParams): Uint8Array {
  const sdrJpeg = stripAppSegments(sdrIn);
  const gainJpeg = stripAppSegments(gainIn);
  const soi = new Uint8Array([0xff, 0xd8]);
  const gain = concat([soi, segment(0xe1, concat([ascii(XMP_NS), ascii(gainMapXmp(p))])), gainJpeg.subarray(2)]);
  const xmp = segment(0xe1, concat([ascii(XMP_NS), ascii(primaryXmp(gain.length))]));
  // MPF length is fixed, so compute sizes with a placeholder first.
  const mpfLen = segment(0xe2, mpfPayload(0, 0, 0)).length;
  const primarySize = 2 + xmp.length + mpfLen + (sdrJpeg.length - 2);
  const mpfStart = 2 + xmp.length; // offset of the APP2 marker
  const tiffStart = mpfStart + 4 + 4; // marker(2) + length(2) + "MPF\0"(4)
  const gainOffset = primarySize - tiffStart;
  const mpf = segment(0xe2, mpfPayload(primarySize, gain.length, gainOffset));
  return concat([soi, xmp, mpf, sdrJpeg.subarray(2), gain]);
}

// --- gain math ---------------------------------------------------------------------------------

export function linearToSrgb(v: number): number {
  // extended sRGB: keeps going above 1 so HDR values survive the round trip
  if (v <= 0.0031308) return 12.92 * v;
  return 1.055 * Math.pow(v, 1 / 2.4) - 0.055;
}

export function srgbToLinear(v: number): number {
  if (v <= 0.04045) return v / 12.92;
  return Math.pow((v + 0.055) / 1.055, 2.4);
}

/** The weight three's UltraHDRLoader applies to the encoded boost (it assumes a display boost). */
export function loaderWeight(hdrCapacityMin: number, hdrCapacityMax: number): number {
  const maxDisplayBoost = Math.pow(1.8, hdrCapacityMax * 0.5);
  const w = (Math.log2(maxDisplayBoost) - hdrCapacityMin) / (hdrCapacityMax - hdrCapacityMin);
  return Math.min(Math.max(w, 0), 1);
}

export interface EncodedPixel {
  sdr: number; // 0–255 sRGB
  gain: number; // 0–255 gain-map code
}

/**
 * Encode one linear HDR channel value so three's loader recovers it. The loader works in
 * sRGB-encoded 0–255 space: hdr' = (sdr + offSdr) · 2^(boost · w) − offHdr, then linearizes.
 */
export function encodeChannel(linear: number, p: GainMapParams): EncodedPixel {
  const w = loaderWeight(p.hdrCapacityMin, p.hdrCapacityMax);
  const offS = p.offsetSdr * 64;
  const offH = p.offsetHdr * 64;
  const sdr = Math.round(Math.min(Math.max(linearToSrgb(Math.min(linear, 1)), 0), 1) * 255);
  const targetEncoded = linearToSrgb(Math.max(linear, 0)) * 255;
  const boost = Math.log2((targetEncoded + offH) / (sdr + offS)) / w;
  const norm = (boost - p.gainMapMin) / (p.gainMapMax - p.gainMapMin);
  return { sdr, gain: Math.round(Math.min(Math.max(norm, 0), 1) * 255) };
}

/** What the loader will produce for an encoded pixel (mirrors UltraHDRLoader). */
export function decodeChannel(e: EncodedPixel, p: GainMapParams): number {
  const w = loaderWeight(p.hdrCapacityMin, p.hdrCapacityMax);
  const logBoost = p.gainMapMin + (p.gainMapMax - p.gainMapMin) * (e.gain / 255);
  const hdr = (e.sdr + p.offsetSdr * 64) * Math.pow(2, logBoost * w) - p.offsetHdr * 64;
  return Math.max(srgbToLinear(hdr / 255), 0);
}

/** Parameters that cover linear values up to `peak`. */
export function paramsForPeak(peak: number): GainMapParams {
  const hdrCapacityMax = Math.max(1, Math.log2(peak) + 1);
  const p: GainMapParams = {
    gainMapMin: 0,
    gainMapMax: 1,
    hdrCapacityMin: 0,
    hdrCapacityMax,
    offsetSdr: 1 / 64,
    offsetHdr: 1 / 64,
  };
  const w = loaderWeight(p.hdrCapacityMin, p.hdrCapacityMax);
  const needed = Math.log2((linearToSrgb(peak) * 255 + 1) / (255 + 1)) / w;
  p.gainMapMax = Math.max(needed * 1.02, 0.1);
  return p;
}
