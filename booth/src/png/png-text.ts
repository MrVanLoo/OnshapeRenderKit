// PNG tEXt chunk writer and reader (PNG spec, section 11.3.4.3). Pure functions over bytes.
// The booth writes one chunk with keyword "RenderKit" holding provenance JSON.

const SIGNATURE = [137, 80, 78, 71, 13, 10, 26, 10] as const;

let crcTable: Uint32Array | null = null;

function table(): Uint32Array {
  if (crcTable) return crcTable;
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  crcTable = t;
  return t;
}

/** CRC-32 as used by PNG (ISO 3309 / ITU-T V.42). */
export function crc32(bytes: Uint8Array, start = 0, end = bytes.length): number {
  const t = table();
  let c = 0xffffffff;
  for (let i = start; i < end; i++) c = (t[(c ^ (bytes[i] ?? 0)) & 0xff] ?? 0) ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

export interface PngChunk {
  readonly type: string;
  /** Offset of the chunk's length field. */
  readonly offset: number;
  readonly data: Uint8Array;
  readonly crcOk: boolean;
}

export function isPng(bytes: Uint8Array): boolean {
  return bytes.length >= 8 && SIGNATURE.every((b, i) => bytes[i] === b);
}

export function readChunks(png: Uint8Array): PngChunk[] {
  if (!isPng(png)) throw new Error('not a PNG file');
  const view = new DataView(png.buffer, png.byteOffset, png.byteLength);
  const chunks: PngChunk[] = [];
  let p = 8;
  while (p + 12 <= png.length) {
    const len = view.getUint32(p);
    const end = p + 12 + len;
    if (end > png.length) throw new Error('truncated PNG chunk');
    const type = String.fromCharCode(...png.subarray(p + 4, p + 8));
    const data = png.subarray(p + 8, p + 8 + len);
    const crcOk = view.getUint32(p + 8 + len) === crc32(png, p + 4, p + 8 + len);
    chunks.push({ type, offset: p, data, crcOk });
    p = end;
    if (type === 'IEND') break;
  }
  return chunks;
}

/**
 * tEXt is Latin-1. Keep it to printable ASCII by escaping anything else as \uXXXX, which JSON
 * readers decode back to the original text.
 */
export function asciiSafe(text: string): string {
  return text.replace(/[^\x20-\x7e\n]/g, (ch) => `\\u${ch.charCodeAt(0).toString(16).padStart(4, '0')}`);
}

function latin1(s: string): Uint8Array {
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c > 0xff) throw new Error('tEXt text must be Latin-1');
    out[i] = c;
  }
  return out;
}

export function makeTextChunk(keyword: string, text: string): Uint8Array {
  if (!/^[\x20-\x7e]{1,79}$/.test(keyword) || /^ | $|  /.test(keyword)) {
    throw new Error(`invalid tEXt keyword "${keyword}"`);
  }
  const k = latin1(keyword);
  const t = latin1(text);
  const len = k.length + 1 + t.length;
  const out = new Uint8Array(12 + len);
  const view = new DataView(out.buffer);
  view.setUint32(0, len);
  out.set([0x74, 0x45, 0x58, 0x74], 4); // "tEXt"
  out.set(k, 8);
  out[8 + k.length] = 0;
  out.set(t, 9 + k.length);
  view.setUint32(8 + len, crc32(out, 4, 8 + len));
  return out;
}

/** Returns a new PNG with a tEXt chunk inserted just before IEND. */
export function insertTextChunk(png: Uint8Array, keyword: string, text: string): Uint8Array {
  const chunks = readChunks(png);
  const iend = chunks.find((c) => c.type === 'IEND');
  if (!iend) throw new Error('PNG has no IEND chunk');
  const chunk = makeTextChunk(keyword, text);
  const out = new Uint8Array(png.length + chunk.length);
  out.set(png.subarray(0, iend.offset), 0);
  out.set(chunk, iend.offset);
  out.set(png.subarray(iend.offset), iend.offset + chunk.length);
  return out;
}

/** All tEXt chunks as keyword to text (Latin-1 decoded). */
export function readTextChunks(png: Uint8Array): Record<string, string> {
  const out: Record<string, string> = {};
  for (const c of readChunks(png)) {
    if (c.type !== 'tEXt') continue;
    const nul = c.data.indexOf(0);
    if (nul < 0) continue;
    const key = String.fromCharCode(...c.data.subarray(0, nul));
    let text = '';
    for (const b of c.data.subarray(nul + 1)) text += String.fromCharCode(b);
    out[key] = text;
  }
  return out;
}
