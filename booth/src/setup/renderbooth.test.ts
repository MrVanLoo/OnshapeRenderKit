import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import type { Rgb } from '../generated/materials';
import type { Box3Like } from '../framing/framing';
import { environment as envPreset } from '../presets/presets';
import { effectiveChoice, fnv1a, geometryHash, partKey, type Overrides, type PartInfo } from '../model/parts';
import { resolve, toSrgb8 } from '../resolver/resolve';
import { defaultEnvironment, defaultSceneState, parse, reapplyReport, serialize, setupFileName, type SceneState } from './renderbooth';

const toLinear = (c: number): number => {
  const s = c / 255;
  return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
};

function part(name: string, rgb: Rgb, bbox: Box3Like = { min: [0, 0, 0], max: [0.1, 0.1, 0.1] }, triangles = 12): PartInfo {
  const bcf = [...rgb.map(toLinear), 1];
  const resolution = resolve({ baseColorFactor: bcf });
  return {
    key: partKey(name, bbox, triangles),
    name,
    triangles,
    bbox,
    primitives: [{ index: 0, baseColorFactor: bcf, partColor: toSrgb8(bcf), resolution, triangles }],
  };
}

describe('part keys', () => {
  it('uses the node name when there is one', () => {
    expect(partKey('Bracket <1>', { min: [0, 0, 0], max: [1, 1, 1] }, 10)).toBe('Bracket <1>');
    expect(partKey('  Plate ', { min: [0, 0, 0], max: [1, 1, 1] }, 10)).toBe('  Plate ');
    expect(partKey('   ', { min: [0, 0, 0], max: [1, 1, 1] }, 10)).toMatch(/^h:/);
  });

  it('hashes bbox and triangle count when the name is missing', () => {
    const b: Box3Like = { min: [-0.01, 0, 0], max: [0.01, 0.02, 0.03] };
    const k = partKey('', b, 100);
    expect(k).toMatch(/^h:[0-9a-f]{8}$/);
    expect(k).toBe(geometryHash(b, 100));
    // Float noise below 0.1 mm doesn't change the key.
    expect(partKey('', { min: [-0.0100001, 0, -0], max: [0.01, 0.02, 0.0300002] }, 100)).toBe(k);
    // A different triangle count or size does.
    expect(partKey('', b, 101)).not.toBe(k);
    expect(partKey('', { ...b, max: [0.01, 0.02, 0.031] }, 100)).not.toBe(k);
  });

  it('fnv1a matches reference values', () => {
    expect(fnv1a('')).toBe('811c9dc5');
    expect(fnv1a('a')).toBe('e40c292c');
    expect(fnv1a('foobar')).toBe('bf9cf968');
  });
});

describe('effectiveChoice', () => {
  const red: Rgb = [123, 45, 67];
  const p = part('Arm', red);
  const prim = p.primitives[0];
  if (!prim) throw new Error('no primitive');

  it('falls through to the resolver', () => {
    expect(effectiveChoice(p, prim, { parts: {}, colors: {} })).toEqual({
      choice: { family: 'plastic_satin', tint: null, level: null },
      source: 'fallback',
    });
  });

  it('prefers a part override over a color override', () => {
    const o: Overrides = {
      parts: { 'Arm': { family: 'steel', tint: 'natural', level: null } },
      colors: { '#7b2d43': { family: 'rubber', tint: 'black', level: null } },
    };
    expect(effectiveChoice(p, prim, o).source).toBe('part_override');
    expect(effectiveChoice(p, prim, { parts: {}, colors: o.colors })).toEqual({
      choice: { family: 'rubber', tint: 'black', level: null },
      source: 'color_override',
    });
  });
});

describe('.renderbooth.json', () => {
  const state: SceneState = {
    ...defaultSceneState(),
    overrides: {
      parts: { 'Wheel': { family: 'rubber', tint: 'gray', level: null }, 'h:0badf00d': { family: 'light', tint: 'red', level: 'high' } },
      colors: { '#7b2d43': { family: 'acrylic', tint: 'smoke', level: null } },
    },
    camera: {
      view: 'custom',
      azimuthDeg: 120,
      elevationDeg: 30,
      focalLengthMm: 85,
      margin: 0.2,
      dof: { enabled: true, fStop: 2.8, focusDistanceM: 0.42, focusPoint: [0.01, -0.02, 0.03] },
    },
    environment: { id: 'studio_dark', rotationDeg: 90, intensityEv: -1.25, keyLight: { enabled: false, strength: 4.5, azimuthDeg: 200, elevationDeg: 30 }, backdrop: { enabled: false, rgb: [1, 2, 3] }, shadowCatcher: true, groundShadow: false, background: 'transparent' },
    output: { id: 'square', quality: 'final' },
    model: { upAxis: '+Z' },
  };

  it('round-trips through serialize and parse', () => {
    const text = serialize(state, '0.1.0', new Date('2026-11-24T12:00:00Z'));
    const json = JSON.parse(text) as Record<string, unknown>;
    expect(json.format).toBe('renderbooth');
    expect(json.schemaVersion).toBe(2);
    expect(json.model).toEqual({ upAxis: '+Z' });
    expect(json.savedAt).toBe('2026-11-24T12:00:00.000Z');
    const r = parse(text);
    expect(r.warnings).toEqual([]);
    expect(r.state).toEqual(state);
  });

  it('writes override keys in sorted order so diffs stay small', () => {
    const json = JSON.parse(serialize(state, '0.1.0')) as { overrides: Record<string, unknown> };
    expect(Object.keys(json.overrides)).toEqual(['Wheel', 'h:0badf00d']);
  });

  it('reads the render queue sidecar shape (no format key, unknown keys ignored)', () => {
    const r = parse(
      JSON.stringify({
        schemaVersion: 1,
        overrides: { 'Base plate': { family: 'al_anodized', tint: 'blue', level: null } },
        camera: { view: 'front', azimuthDeg: 0, elevationDeg: 0, focalLengthMm: 50, margin: 0.08 },
        environment: { id: 'workshop', rotationDeg: 45, backdrop: { enabled: false, rgb: [128, 128, 128] }, shadowCatcher: true },
        output: { id: 'square', quality: 'good' },
        queueOnly: { anything: true },
      }),
    );
    expect(r.warnings).toEqual([]);
    expect(r.state.overrides.parts).toEqual({ 'Base plate': { family: 'al_anodized', tint: 'blue', level: null } });
    expect(r.state.environment.rotationDeg).toBe(45);
    expect(r.state.output).toEqual({ id: 'square', quality: 'good' });
  });

  it('rejects files that are not renderbooth files', () => {
    expect(() => parse('nope')).toThrow(/JSON/);
    expect(() => parse('{"format":"other","schemaVersion":1}')).toThrow(/not a .renderbooth.json/);
    expect(() => parse('{}')).toThrow(/not a .renderbooth.json/);
    expect(() => parse('{"format":"renderbooth","schemaVersion":99}')).toThrow(/version 99/);
    expect(() => parse('{"format":"renderbooth","schemaVersion":"2"}')).toThrow(/version 2/);
  });

  it('reads version 1 files (no model) with the automatic up axis', () => {
    const r = parse(JSON.stringify({ format: 'renderbooth', schemaVersion: 1, environment: { id: 'workshop' } }));
    expect(r.warnings).toEqual([]);
    expect(r.state.model).toEqual({ upAxis: 'auto' });
    // Saving again upgrades it to version 2.
    const json = JSON.parse(serialize(r.state, '0.1.0')) as Record<string, unknown>;
    expect(json.schemaVersion).toBe(2);
    expect(json.model).toEqual({ upAxis: 'auto' });
  });

  it('drops unknown materials and bad settings with warnings', () => {
    const r = parse(
      JSON.stringify({
        format: 'renderbooth',
        schemaVersion: 1,
        overrides: {
          'A': { family: 'unobtainium' },
          'B': { family: 'acrylic', tint: 'plaid' },
          'C': { family: 'light' },
          'D': 'steel',
        },
        colorOverrides: { red: { family: 'steel' }, '#AABBCC': { family: 'steel' } },
        camera: { view: 'hero', azimuthDeg: 'x' },
        environment: { id: 'moon' },
        output: { id: 'poster', quality: 'ultra' },
      }),
    );
    expect(r.state.overrides.parts).toEqual({ 'C': { family: 'light', tint: 'warm_white', level: 'low' } });
    expect(r.state.overrides.colors).toEqual({ '#aabbcc': { family: 'steel', tint: 'natural', level: null } });
    const d = defaultSceneState();
    expect(r.state.camera).toEqual(d.camera);
    expect(r.state.environment).toEqual(d.environment);
    // poster is queue only, so the booth refuses it.
    expect(r.state.output).toEqual(d.output);
    expect(r.warnings.length).toBe(8);
  });

  it('fills missing environment fields from the preset', () => {
    const r = parse(JSON.stringify({ format: 'renderbooth', schemaVersion: 1, environment: { id: 'workshop' } }));
    expect(r.state.environment).toEqual({ id: 'workshop', rotationDeg: 0, intensityEv: 0, keyLight: envPreset('workshop').keyLight, backdrop: { enabled: false, rgb: [128, 128, 128] }, shadowCatcher: true, groundShadow: true, background: 'sweep' });
  });

  it('writes groundShadow and shadowCatcher as separate fields', () => {
    const json = JSON.parse(serialize(state, '0.1.0')) as { environment: Record<string, unknown> };
    expect(json.environment).toMatchObject({ shadowCatcher: true, groundShadow: false, background: 'transparent' });
    const fresh = JSON.parse(serialize(defaultSceneState(), '0.1.0')) as { environment: Record<string, unknown> };
    expect(fresh.environment.groundShadow).toBe(true);
  });
});

// The same files the render queue reads in render-queue/tests/test_sidecar_vectors.py.
const SIDECAR_VECTORS = join(dirname(fileURLToPath(import.meta.url)), '../../../shared/sidecar/vectors');

interface ShadowCase {
  name: string;
  file: { environment: { id: string } };
  expected: { background: string; groundShadow: boolean; shadowCatcher: boolean | 'preset' };
}

describe('sidecar shadow vectors', () => {
  const { cases } = JSON.parse(readFileSync(join(SIDECAR_VECTORS, 'shadows.json'), 'utf8')) as { cases: ShadowCase[] };
  it('has cases', () => expect(cases.length).toBeGreaterThan(0));
  for (const c of cases) {
    it(c.name, () => {
      const r = parse(JSON.stringify(c.file));
      expect(r.warnings).toEqual([]);
      const e = r.state.environment;
      const catcher = c.expected.shadowCatcher === 'preset' ? defaultEnvironment(c.file.environment.id).shadowCatcher : c.expected.shadowCatcher;
      expect({ background: e.background, groundShadow: e.groundShadow, shadowCatcher: e.shadowCatcher }).toEqual({ ...c.expected, shadowCatcher: catcher });
      // Saving and reloading keeps both, now in the new format.
      const again = parse(serialize(r.state, '0.1.0')).state.environment;
      expect(again).toEqual(e);
    });
  }
});

interface UpCase {
  name: string;
  file: unknown;
  expected: { upAxis: string; warns: boolean };
}

describe('sidecar up-axis vectors', () => {
  const { cases } = JSON.parse(readFileSync(join(SIDECAR_VECTORS, 'up_axis.json'), 'utf8')) as { cases: UpCase[] };
  it('has cases', () => expect(cases.length).toBeGreaterThan(0));
  for (const c of cases) {
    it(c.name, () => {
      const r = parse(JSON.stringify(c.file));
      expect(r.state.model.upAxis).toBe(c.expected.upAxis);
      expect(r.warnings.length > 0).toBe(c.expected.warns);
      expect(parse(serialize(r.state, '0.1.0')).state.model).toEqual(r.state.model);
    });
  }
});

describe('reapply after re-export', () => {
  // First export: three named parts and one unnamed part.
  const before = [
    part('Base plate', [123, 45, 67], { min: [0, 0, 0], max: [0.2, 0.1, 0.005] }),
    part('Upright', [11, 22, 33]),
    part('Wheel', [60, 60, 60]),
    part('', [90, 90, 200], { min: [0, 0, 0], max: [0.05, 0.05, 0.05] }, 36),
  ];
  const unnamed = before[3];
  if (!unnamed) throw new Error('fixture');
  const overrides: Overrides = {
    parts: {
      'Base plate': { family: 'al_anodized', tint: 'blue', level: null },
      'Wheel': { family: 'rubber', tint: 'black', level: null },
      [unnamed.key]: { family: 'brass', tint: null, level: null },
    },
    colors: { '#0b1621': { family: 'plastic_matte', tint: null, level: null } },
  };

  // Second export after a dimension change: the base plate is longer, the unnamed part grew,
  // and the wheel was renamed.
  const after = [
    part('Base plate', [123, 45, 67], { min: [0, 0, 0], max: [0.25, 0.1, 0.005] }),
    part('Upright', [11, 22, 33]),
    part('Wheel v2', [60, 60, 60]),
    part('', [90, 90, 200], { min: [0, 0, 0], max: [0.06, 0.05, 0.05] }, 36),
  ];

  it('reapplies name keys across a dimension change and reports what no longer matches', () => {
    const r = reapplyReport(after, overrides);
    expect(r.matched).toEqual(['Base plate']);
    expect([...r.unmatched].sort()).toEqual([unnamed.key, 'Wheel'].sort());
    expect(r.matchedColors).toEqual(['#0b1621']);
    expect(r.unmatchedColors).toEqual([]);
  });

  it('applies the saved materials to the re-exported parts', () => {
    const eff = after.map((p) => {
      const prim = p.primitives[0];
      if (!prim) throw new Error('fixture');
      return effectiveChoice(p, prim, overrides);
    });
    expect(eff[0]).toEqual({ choice: { family: 'al_anodized', tint: 'blue', level: null }, source: 'part_override' });
    expect(eff[1]).toEqual({ choice: { family: 'plastic_matte', tint: null, level: null }, source: 'color_override' });
    expect(eff[2]?.source).toBe('fallback');
    expect(eff[3]?.source).toBe('fallback');
  });

  it('matches everything when nothing changed', () => {
    const r = reapplyReport(before, overrides);
    expect(r.unmatched).toEqual(['Wheel'].filter((k) => !before.some((p) => p.key === k)));
    expect(r.matched.length).toBe(3);
  });
});

describe('setupFileName', () => {
  it('names the setup file after the loaded GLB so the render queue pairs them', () => {
    expect(setupFileName('Rivera-Gearbox.glb', '20261125-1530')).toBe('Rivera-Gearbox.renderbooth.json');
    expect(setupFileName('Rivera Gearbox v2.GLB', '20261125-1530')).toBe('Rivera Gearbox v2.renderbooth.json');
    expect(setupFileName('arm.gltf', '20261125-1530')).toBe('arm.renderbooth.json');
    expect(setupFileName('Part Studio 1 (1).glb', 'x')).toBe('Part Studio 1 (1).renderbooth.json');
  });
  it('falls back to a dated name with no model loaded', () => {
    expect(setupFileName(null, '20261125-1530')).toBe('setup-20261125-1530.renderbooth.json');
    expect(setupFileName('.glb', '20261125-1530')).toBe('setup-20261125-1530.renderbooth.json');
  });
});
