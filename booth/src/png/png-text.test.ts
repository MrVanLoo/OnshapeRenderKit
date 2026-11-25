import { deflateSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';
import { asciiSafe, crc32, insertTextChunk, isPng, makeTextChunk, readChunks, readTextChunks } from './png-text';

function chunk(type: string, data: Uint8Array): Uint8Array {
  const out = new Uint8Array(12 + data.length);
  const v = new DataView(out.buffer);
  v.setUint32(0, data.length);
  for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i);
  out.set(data, 8);
  v.setUint32(8 + data.length, crc32(out, 4, 8 + data.length));
  return out;
}

/** A valid 2x1 RGB PNG built by hand. */
function tinyPng(): Uint8Array {
  const ihdr = new Uint8Array(13);
  const v = new DataView(ihdr.buffer);
  v.setUint32(0, 2);
  v.setUint32(4, 1);
  ihdr.set([8, 2, 0, 0, 0], 8);
  const raw = new Uint8Array([0, 255, 0, 0, 0, 0, 255]);
  const parts = [
    new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', ihdr),
    chunk('IDAT', new Uint8Array(deflateSync(raw))),
    chunk('IEND', new Uint8Array(0)),
  ];
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}

describe('crc32', () => {
  it('matches the standard check value', () => {
    expect(crc32(new TextEncoder().encode('123456789'))).toBe(0xcbf43926);
  });
  it('matches the well-known IEND CRC', () => {
    expect(crc32(new TextEncoder().encode('IEND'))).toBe(0xae426082);
  });
});

describe('tEXt chunks', () => {
  it('inserts a chunk before IEND and keeps the PNG valid', () => {
    const png = tinyPng();
    const out = insertTextChunk(png, 'RenderKit', '{"boothVersion":"0.1.0"}');
    expect(isPng(out)).toBe(true);
    const chunks = readChunks(out);
    expect(chunks.map((c) => c.type)).toEqual(['IHDR', 'IDAT', 'tEXt', 'IEND']);
    expect(chunks.every((c) => c.crcOk)).toBe(true);
    expect(readTextChunks(out)).toEqual({ RenderKit: '{"boothVersion":"0.1.0"}' });
    expect(out.length).toBe(png.length + 12 + 'RenderKit'.length + 1 + 24);
  });

  it('leaves the input untouched', () => {
    const png = tinyPng();
    const copy = png.slice();
    insertTextChunk(png, 'A', 'b');
    expect(png).toEqual(copy);
  });

  it('writes the exact chunk layout', () => {
    const c = makeTextChunk('k', 'v');
    expect([...c.subarray(0, 4)]).toEqual([0, 0, 0, 3]);
    expect(String.fromCharCode(...c.subarray(4, 8))).toBe('tEXt');
    expect([...c.subarray(8, 11)]).toEqual([107, 0, 118]);
    expect(new DataView(c.buffer).getUint32(11)).toBe(crc32(c, 4, 11));
  });

  it('round-trips JSON with non-ASCII text through asciiSafe', () => {
    const obj = { part: 'Bracket – café ✓' };
    const out = insertTextChunk(tinyPng(), 'RenderKit', asciiSafe(JSON.stringify(obj)));
    expect(JSON.parse(readTextChunks(out).RenderKit ?? '')).toEqual(obj);
  });

  it('rejects bad keywords, non-Latin-1 text, and non-PNG input', () => {
    expect(() => makeTextChunk('', 'x')).toThrow();
    expect(() => makeTextChunk('x'.repeat(80), 'x')).toThrow();
    expect(() => makeTextChunk(' lead', 'x')).toThrow();
    expect(() => makeTextChunk('ok', '✓')).toThrow();
    expect(() => insertTextChunk(new Uint8Array([1, 2, 3]), 'k', 'v')).toThrow();
  });

  it('detects a corrupted chunk CRC', () => {
    const out = insertTextChunk(tinyPng(), 'k', 'v');
    const t = readChunks(out).find((c) => c.type === 'tEXt');
    expect(t).toBeDefined();
    const i = (t?.offset ?? 0) + 9;
    out[i] = (out[i] ?? 0) ^ 0xff;
    expect(readChunks(out).find((c) => c.type === 'tEXt')?.crcOk).toBe(false);
  });
});
