import { describe, expect, it } from 'vitest';
import { LIBRARY, PALETTE } from '../generated/materials';
import { resolve, srgb8ToFactor } from '../resolver/resolve';
import { choiceLabel, family, hexRgb, normalizeChoice, renderColor, rgbHex } from './library';
import { ATTENUATION_DISTANCE_M, buildMaterial, materialSpec } from './physical';

describe('materialSpec', () => {
  it('builds a spec for every family, tint, and level', () => {
    for (const fam of LIBRARY.families) {
      const tints = fam.tintMode === 'partColor' ? [null] : fam.tints.map((t) => t.id);
      const levels = fam.levels ? fam.levels.map((l) => l.id) : [null];
      for (const t of tints) {
        for (const l of levels) {
          const spec = materialSpec({ family: fam.id, tint: t, level: l }, [10, 20, 30]);
          expect(spec.metalness).toBe(fam.pbr.metalness);
          expect(spec.roughness).toBe(fam.pbr.roughness);
          expect(() => buildMaterial(spec)).not.toThrow();
        }
      }
    }
  });

  it('shows the nominal tint, not the nudged palette color (ADR 0001)', () => {
    const nudged = PALETTE.find((p) => p.rgb.some((c, i) => c !== p.nominal[i]) && !LIBRARY.families.find((f) => f.id === p.family)?.pbr.transmission);
    expect(nudged).toBeDefined();
    if (!nudged) return;
    const r = resolve({ baseColorFactor: [...nudged.rgb.map((c) => srgb8ToFactor(c)), 1] });
    expect(r.step).toBe('palette');
    const spec = materialSpec(r, nudged.rgb);
    expect(spec.color).toEqual(nudged.nominal);
    expect(spec.color).not.toEqual(nudged.rgb);
  });

  it('gives anodized and painted metal a clearcoat', () => {
    for (const id of ['al_anodized', 'metal_painted']) {
      const c = normalizeChoice({ family: id });
      expect(c).not.toBeNull();
      if (c) expect(materialSpec(c, [0, 0, 0]).clearcoat).toBeGreaterThan(0);
    }
  });

  it('acrylic and polycarb transmit, with the tint driving attenuation', () => {
    const spec = materialSpec({ family: 'acrylic', tint: 'red', level: null }, [1, 2, 3]);
    expect(spec.transmission).toBeGreaterThan(0);
    expect(spec.color).toEqual([255, 255, 255]);
    expect(spec.attenuationColor).toEqual(family('acrylic')?.tints.find((t) => t.id === 'red')?.rgb);
    expect(spec.attenuationDistance).toBe(ATTENUATION_DISTANCE_M);
    const pc = materialSpec({ family: 'polycarb', tint: 'clear', level: null }, [1, 2, 3]);
    expect(pc.transmission).toBeGreaterThan(0);
  });

  it('opaque families never attenuate', () => {
    const spec = materialSpec({ family: 'steel', tint: 'natural', level: null }, [1, 2, 3]);
    expect(spec.attenuationDistance).toBe(Infinity);
    expect(spec.transmission).toBe(0);
  });

  it('Light parts glow with the per-level strength', () => {
    const light = family('light');
    expect(light?.levels).not.toBeNull();
    for (const lv of light?.levels ?? []) {
      const spec = materialSpec({ family: 'light', tint: 'amber', level: lv.id }, [0, 0, 0]);
      expect(spec.emissiveIntensity).toBe(lv.emissiveStrength);
      expect(spec.emissive).toEqual(light?.tints.find((t) => t.id === 'amber')?.rgb);
    }
    const strengths = (light?.levels ?? []).map((l) => l.emissiveStrength);
    expect([...strengths].sort((a, b) => a - b)).toEqual(strengths);
  });

  it('non-Light families do not glow', () => {
    expect(materialSpec({ family: 'plastic_gloss', tint: null, level: null }, [5, 5, 5]).emissiveIntensity).toBe(0);
  });

  it('anisotropy stays off unless flagged', () => {
    const c = { family: 'al_machined', tint: 'natural', level: null };
    expect(materialSpec(c, [0, 0, 0]).anisotropy).toBe(0);
    expect(materialSpec(c, [0, 0, 0], { anisotropy: true, clearcoat: true }).anisotropy).toBe(family('al_machined')?.pbr.anisotropy);
  });

  it('clearcoat is on by default and off when flagged off (the WebGL fallback)', () => {
    const c = { family: 'al_anodized', tint: 'red', level: null };
    expect(materialSpec(c, [0, 0, 0]).clearcoat).toBe(family('al_anodized')?.pbr.clearcoat);
    expect(materialSpec(c, [0, 0, 0]).clearcoat).toBeGreaterThan(0);
    const off = materialSpec(c, [0, 0, 0], { anisotropy: false, clearcoat: false });
    expect([off.clearcoat, off.clearcoatRoughness]).toEqual([0, 0]);
  });

  it('partColor families and fallbacks use the part color', () => {
    const r = resolve({ baseColorFactor: [0.5, 0.2, 0.7, 1] });
    expect(r.step).toBe('fallback');
    expect(materialSpec(r, r.rgb).color).toEqual(r.rgb);
    expect(renderColor({ family: 'plastic_satin', tint: null, level: null }, [9, 8, 7])).toEqual([9, 8, 7]);
  });

  it('rejects unknown families', () => {
    expect(() => materialSpec({ family: 'unobtainium', tint: null, level: null }, [0, 0, 0])).toThrow();
  });
});

describe('library helpers', () => {
  it('normalizeChoice fills defaults and rejects bad tints and levels', () => {
    expect(normalizeChoice({ family: 'light' })).toEqual({ family: 'light', tint: 'warm_white', level: 'low' });
    expect(normalizeChoice({ family: 'plastic_satin', tint: 'red' })).toEqual({ family: 'plastic_satin', tint: null, level: null });
    expect(normalizeChoice({ family: 'acrylic', tint: 'plaid' })).toBeNull();
    expect(normalizeChoice({ family: 'light', tint: 'red', level: 'blinding' })).toBeNull();
    expect(normalizeChoice({ family: 'nope' })).toBeNull();
  });
  it('labels choices', () => {
    expect(choiceLabel({ family: 'light', tint: 'red', level: 'high' })).toBe('Light (emissive), Red, High');
    expect(choiceLabel({ family: 'steel', tint: 'natural', level: null })).toBe('Steel, machined');
  });
  it('round-trips hex colors', () => {
    expect(rgbHex([1, 171, 255])).toBe('#01abff');
    expect(hexRgb('#01abff')).toEqual([1, 171, 255]);
    expect(hexRgb('nope')).toBeNull();
  });
});
