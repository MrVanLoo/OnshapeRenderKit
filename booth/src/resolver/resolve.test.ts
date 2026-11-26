import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { LIBRARY, MATERIALS_SHA256, PALETTE, type ColorEncoding } from '../generated/materials';
import { COLOR_ENCODINGS, Resolver, partColor, resolve, srgb8ToFactor, type ResolverInput } from './resolve';

const VECTORS = join(dirname(fileURLToPath(import.meta.url)), '../../../shared/resolver/vectors');

interface ResolveCase {
  name: string;
  input: ResolverInput;
  expected: Record<string, unknown>;
}
interface SrgbCase {
  name: string;
  linear: number[];
  srgb8: number[];
}
type VectorFile = { description: string; colorEncoding?: ColorEncoding } & (
  | { kind: 'resolve'; libraryOverrides?: Record<string, unknown>; cases: ResolveCase[] }
  | { kind: 'srgb'; cases: SrgbCase[] }
);

const files = readdirSync(VECTORS)
  .filter((f) => f.endsWith('.json'))
  .sort();

describe('resolver vectors', () => {
  it('finds vector files', () => {
    expect(files.length).toBeGreaterThan(0);
  });

  for (const file of files) {
    const doc = JSON.parse(readFileSync(join(VECTORS, file), 'utf8')) as VectorFile;
    // Each file runs under its own declared encoding (default 'linear'), not the library's, so
    // flipping paletteRules.colorEncoding never invalidates a vector.
    const encoding = doc.colorEncoding ?? 'linear';
    describe(file, () => {
      if (doc.kind === 'srgb') {
        for (const c of doc.cases) {
          it(c.name, () => {
            expect([...partColor(c.linear, encoding)]).toEqual(c.srgb8);
          });
        }
        return;
      }
      const resolver = Resolver.withOverrides(doc.libraryOverrides ?? {}, encoding);
      for (const c of doc.cases) {
        it(c.name, () => {
          const r = resolver.resolve(c.input);
          const got = {
            family: r.family,
            tint: r.tint,
            level: r.level,
            step: r.step,
            paletteKey: r.paletteKey,
            rgb: [...r.rgb],
            alpha: r.alpha,
          };
          const { notes, ...want } = c.expected;
          expect(got).toEqual(want);
          if (notes !== undefined) expect([...r.notes]).toEqual(notes);
        });
      }
    });
  }
});

describe('color encoding', () => {
  it('has vectors for every encoding', () => {
    const declared = new Set(
      files.map((f) => (JSON.parse(readFileSync(join(VECTORS, f), 'utf8')) as { colorEncoding?: string }).colorEncoding ?? 'linear'),
    );
    expect([...declared].sort()).toEqual([...COLOR_ENCODINGS].sort());
  });
  it('the default resolver uses the library encoding', () => {
    const enc = LIBRARY.paletteRules.colorEncoding;
    expect(COLOR_ENCODINGS).toContain(enc);
    expect(new Resolver().colorEncoding).toBe(enc);
    const skadis = [0.941176, 0.87451, 0.678431, 1];
    expect(resolve({ baseColorFactor: skadis }).rgb).toEqual(partColor(skadis, enc));
  });
  it('srgb8ToFactor inverts partColor for every 8-bit value in both encodings', () => {
    for (const enc of COLOR_ENCODINGS) {
      for (let v = 0; v < 256; v++) {
        const f = srgb8ToFactor(v, enc);
        expect([...partColor([f, f, f], enc)]).toEqual([v, v, v]);
      }
    }
    expect(srgb8ToFactor(240)).toBe(srgb8ToFactor(240, LIBRARY.paletteRules.colorEncoding));
  });
  it('refuses an unknown encoding', () => {
    expect(() => new Resolver(LIBRARY, 'srgb' as ColorEncoding)).toThrow();
    expect(() => partColor([1, 1, 1], 'srgb' as ColorEncoding)).toThrow();
  });
});

describe('generated library', () => {
  it('carries the materials.json hash', () => {
    expect(MATERIALS_SHA256).toMatch(/^[0-9a-f]{64}$/);
  });
  it('has the palette', () => {
    expect(PALETTE.length).toBeGreaterThan(0);
  });
  it('limits overrides', () => {
    expect(() => Resolver.withOverrides({ palette: [] })).toThrow();
  });
});
