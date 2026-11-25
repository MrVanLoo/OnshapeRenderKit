// Wood color math against shared/materials/wood_vectors/tint.json, the v-grain transpose, the
// flat fallback, and the build plugin's zip reader. Spec: shared/materials/WOOD.md.
import { crc32, deflateRawSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';
import tintVectors from '../../../shared/materials/wood_vectors/tint.json';
import { findMap, zipEntries, zipRead } from '../../scripts/wood-plugin';
import { LIBRARY } from '../generated/materials';
import { buildMaterial, materialSpec } from './physical';
import { embeddedWood, meanLinearRgb, meanRawGreen, roughnessFactor, tintFactor, transposeUv, woodMeta, woodSet } from './wood';

const TOL = tintVectors.tolerance;
const close = (got: readonly number[], want: readonly number[]): void => got.forEach((g, i) => expect(Math.abs(g - want[i]!)).toBeLessThanOrEqual(TOL));
const rgba = (px: number[][]): Uint8ClampedArray => Uint8ClampedArray.from(px.flatMap((p) => [...p, 255]));

describe('wood color math (vectors)', () => {
  for (const c of tintVectors.tint) {
    it(c.name, () => {
      const mean = meanLinearRgb(rgba(c.pixels));
      close(mean, c.meanLinear);
      const f = tintFactor(mean, c.tint as [number, number, number]);
      close(f, c.factor);
      // Average albedo after tinting is the family tint, in linear light.
      const avg = [0, 1, 2].map((k) => c.albedoLinear.reduce((s, a) => s + a[k]!, 0) / c.albedoLinear.length);
      close(avg, c.tintLinear);
    });
  }
  for (const c of tintVectors.roughness) {
    it(`roughness ${c.name}`, () => {
      const mean = meanRawGreen(rgba(c.green.map((g) => [0, g, 0])));
      expect(Math.abs(mean - c.meanRaw)).toBeLessThanOrEqual(TOL);
      expect(roughnessFactor(mean, c.roughness)).toBeCloseTo(c.factor, 6);
    });
  }
});

describe('transposeUv', () => {
  // Nearest-texel sample with flipY = true semantics: v = 0 is the bottom row.
  const sample = (data: ArrayLike<number>, w: number, h: number, u: number, v: number, ch: number): number => {
    const x = Math.min(w - 1, Math.floor(u * w));
    const row = Math.min(h - 1, Math.floor((1 - v) * h));
    return data[(row * w + x) * 4 + ch]!;
  };
  const W = 4;
  const H = 3;
  const src = Uint8ClampedArray.from({ length: W * H * 4 }, (_, i) => (i * 7) % 251);

  it('samples T(u, v) = O(v, u), the texel WOOD.md step 8 names for v-grain textures', () => {
    const t = transposeUv(src, W, H, false);
    expect([t.width, t.height]).toEqual([H, W]);
    for (const u of [0.05, 0.3, 0.55, 0.9]) {
      for (const v of [0.1, 0.4, 0.7, 0.95]) {
        for (const ch of [0, 1, 2]) expect(sample(t.data, t.width, t.height, u, v, ch)).toBe(sample(src, W, H, v, u, ch));
      }
    }
  });

  it('swaps a normal map red and green with the axes', () => {
    const t = transposeUv(src, W, H, true);
    expect(sample(t.data, t.width, t.height, 0.3, 0.7, 0)).toBe(sample(src, W, H, 0.7, 0.3, 1));
    expect(sample(t.data, t.width, t.height, 0.3, 0.7, 1)).toBe(sample(src, W, H, 0.7, 0.3, 0));
  });
});

describe('wood materials without embedded maps (CI)', () => {
  it('reads grain, size, and tint mode from the manifest', () => {
    expect(woodMeta('tex_wood_pine')).toMatchObject({ grainAxis: 'v', physicalSizeCm: 50, repeatM: 0.5, tint: 'none' });
    expect(woodMeta('tex_wood_fine_generic')).toMatchObject({ grainAxis: 'u', tint: 'family', repeatM: 0.6 });
    expect(woodMeta('tex_mdf')?.grainAxis).toBeNull();
  });

  it('every wood family names a known texture and falls back to its flat tint', () => {
    expect(embeddedWood()).toEqual([]);
    const woods = LIBRARY.families.filter((f) => f.texture !== null);
    expect(woods).toHaveLength(8);
    for (const fam of woods) {
      expect(woodMeta(fam.texture!)).toBeDefined();
      expect(woodSet(fam.texture)).toBeUndefined();
      const spec = materialSpec({ family: fam.id, tint: fam.tints[0]!.id, level: null }, [1, 2, 3]);
      expect(spec.texture).toBe(fam.texture);
      const m = buildMaterial(spec);
      expect(m.map).toBeNull();
      expect(m.roughness).toBe(fam.pbr.roughness);
    }
  });
});

/** A minimal zip writer for the reader test. */
function makeZip(files: Array<{ name: string; data: Buffer; deflate: boolean }>): Buffer {
  const locals: Buffer[] = [];
  const centrals: Buffer[] = [];
  let offset = 0;
  for (const f of files) {
    const body = f.deflate ? deflateRawSync(f.data) : f.data;
    const name = Buffer.from(f.name, 'utf8');
    const crc = crc32(f.data) >>> 0;
    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0);
    lh.writeUInt16LE(f.deflate ? 8 : 0, 8);
    lh.writeUInt32LE(crc, 14);
    lh.writeUInt32LE(body.length, 18);
    lh.writeUInt32LE(f.data.length, 22);
    lh.writeUInt16LE(name.length, 26);
    const ch = Buffer.alloc(46);
    ch.writeUInt32LE(0x02014b50, 0);
    ch.writeUInt16LE(f.deflate ? 8 : 0, 10);
    ch.writeUInt32LE(crc, 16);
    ch.writeUInt32LE(body.length, 20);
    ch.writeUInt32LE(f.data.length, 24);
    ch.writeUInt16LE(name.length, 28);
    ch.writeUInt32LE(offset, 42);
    locals.push(lh, name, body);
    centrals.push(ch, name);
    offset += lh.length + name.length + body.length;
  }
  const cd = Buffer.concat(centrals);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(files.length, 8);
  eocd.writeUInt16LE(files.length, 10);
  eocd.writeUInt32LE(cd.length, 12);
  eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, cd, eocd]);
}

describe('wood plugin zip reader', () => {
  const color = Buffer.from('fake color jpeg '.repeat(50));
  const zip = makeZip([
    { name: 'Wood096_1K-JPG.blend', data: Buffer.from('never read'), deflate: true },
    { name: 'nested/Wood096_1K-JPG_Roughness.jpg', data: Buffer.from('nested'), deflate: false },
    { name: 'Wood096_1K-JPG_Color.jpg', data: color, deflate: true },
    { name: 'Wood096_1K-JPG_NormalGL.jpg', data: Buffer.from('normal'), deflate: false },
  ]);

  it('finds only top-level maps by suffix and reads stored and deflated entries', () => {
    const entries = zipEntries(zip);
    expect(entries.map((e) => e.name)).toHaveLength(4);
    expect(findMap(entries, 'Roughness')).toBeUndefined();
    expect(findMap(entries, 'Color')?.name).toBe('Wood096_1K-JPG_Color.jpg');
    expect(zipRead(zip, findMap(entries, 'Color')!).equals(color)).toBe(true);
    expect(zipRead(zip, findMap(entries, 'NormalGL')!).toString()).toBe('normal');
  });

  it('refuses a corrupted entry', () => {
    const bad = Buffer.from(zip);
    const e = findMap(zipEntries(bad), 'NormalGL')!;
    const at = e.localOffset + 30 + e.name.length;
    bad.writeUInt8(bad.readUInt8(at) ^ 0xff, at);
    expect(() => zipRead(bad, e)).toThrow(/CRC/);
  });
});
