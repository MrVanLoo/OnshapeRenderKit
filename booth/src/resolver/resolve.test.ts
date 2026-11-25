import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { MATERIALS_SHA256, PALETTE } from '../generated/materials';
import { Resolver, toSrgb8, type ResolverInput } from './resolve';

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
type VectorFile =
  | { kind: 'resolve'; description: string; libraryOverrides?: Record<string, unknown>; cases: ResolveCase[] }
  | { kind: 'srgb'; description: string; cases: SrgbCase[] };

const files = readdirSync(VECTORS)
  .filter((f) => f.endsWith('.json'))
  .sort();

describe('resolver vectors', () => {
  it('finds vector files', () => {
    expect(files.length).toBeGreaterThan(0);
  });

  for (const file of files) {
    const doc = JSON.parse(readFileSync(join(VECTORS, file), 'utf8')) as VectorFile;
    describe(file, () => {
      if (doc.kind === 'srgb') {
        for (const c of doc.cases) {
          it(c.name, () => {
            expect([...toSrgb8(c.linear)]).toEqual(c.srgb8);
          });
        }
        return;
      }
      const resolver = Resolver.withOverrides(doc.libraryOverrides ?? {});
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
