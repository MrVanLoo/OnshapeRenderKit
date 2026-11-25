import { describe, expect, it } from 'vitest';
import materials from '../../../shared/materials/materials.json';
import views from '../../../shared/presets/views.json';
import { expandSwatches, gridLayout, type MaterialsJson } from './library';
import { planHeavy, torusSegmentsFor, torusTriangles } from './heavyPlan';
import { frame, viewDirection } from './framing';
import {
  SampleTracker,
  countFireflies,
  featureVerdict,
  meanAbsDiff,
  percentile,
  perMinuteRates,
  throttleDrop,
  transparentFraction,
} from './metrics';
import {
  assembleUltraHdr,
  decodeChannel,
  encodeChannel,
  paramsForPeak,
  stripAppSegments,
} from './ultrahdr';

const lib = materials as unknown as MaterialsJson;

describe('swatch board', () => {
  const swatches = expandSwatches(lib);

  it('has one swatch per family × tint × level, about 90', () => {
    // 90 palette entries plus one stand-in for plastic_satin (takes the part color)
    expect(swatches.length).toBe(91);
    expect(new Set(swatches.map((s) => s.key)).size).toBe(swatches.length);
  });

  it('crosses Light colors with levels and shares print colors', () => {
    expect(swatches.filter((s) => s.family === 'light')).toHaveLength(18);
    expect(swatches.filter((s) => s.family === 'plastic_matte')).toHaveLength(9);
    const high = swatches.find((s) => s.key.endsWith('.high'));
    expect(high?.emissiveStrength).toBeGreaterThan(0);
  });

  it('lays swatches on a 60 mm grid', () => {
    const slots = gridLayout(swatches.length, 0.06, 10);
    expect(slots).toHaveLength(91);
    expect(slots[1]!.x - slots[0]!.x).toBeCloseTo(0.06);
    expect(slots[0]!.y - slots[10]!.y).toBeCloseTo(0.06);
  });
});

describe('heavy scene plan', () => {
  it('torus triangle count is exact', () => {
    const t = torusSegmentsFor(5000);
    expect(t.triangles).toBe(torusTriangles(t.radial, t.tubular));
    expect(Math.abs(t.triangles - 5000) / 5000).toBeLessThan(0.1);
  });

  it.each([
    [100_000, 100],
    [500_000, 500],
    [1_000_000, 1000],
    [2_000_000, 5000],
  ])('%i triangles across %i meshes', (tris, meshes) => {
    const plan = planHeavy(tris, meshes);
    expect(plan.meshes).toHaveLength(meshes);
    expect(Math.abs(plan.triangles - tris) / tris).toBeLessThan(0.02);
  });

  it('caps mesh count when the budget is too small', () => {
    expect(planHeavy(1000, 5000).meshes.length).toBeLessThanOrEqual(1000 / 24);
  });
});

describe('framing (PRESETS.md)', () => {
  it('azimuth 0 looks from -Y, 90 from +X', () => {
    const f = viewDirection(0, 0);
    expect(f[1]).toBeCloseTo(-1);
    const r = viewDirection(90, 0);
    expect(r[0]).toBeCloseTo(1);
  });

  it('fits the bounding sphere with margin at 1920×1080', () => {
    const hero = views.views.find((v) => v.id === 'hero')!;
    const f = frame([-0.5, -0.5, 0], [0.5, 0.5, 1], hero, 1920, 1080);
    const r = Math.sqrt(3) / 2;
    const fovShort = (f.fovYDeg * Math.PI) / 180;
    expect(f.distance).toBeCloseTo((r / Math.sin(fovShort / 2)) * 1.08, 6);
    expect(f.target).toEqual([0, 0, 0.5]);
    expect(f.position[2]).toBeGreaterThan(0.5);
  });
});

describe('sample metrics', () => {
  it('interpolates milestone times', () => {
    const t = new SampleTracker([64]);
    t.add(0, 0);
    t.add(1000, 50);
    t.add(2000, 78);
    expect(t.milestones.get(64)).toBeCloseTo(1500);
    expect(t.firstSampleMs).toBe(1000);
  });

  it('measures trailing and steady rates', () => {
    const t = new SampleTracker();
    for (let s = 0; s <= 20; s++) t.add(s * 1000, s === 0 ? 0 : 10 + s * 4);
    expect(t.rate(5000)).toBeCloseTo(4);
    expect(t.steadyRate()).toBeCloseTo(4);
  });

  it('reports samples per second per minute for the sustained run', () => {
    // 10 samples/s for 2 minutes, then 8 samples/s for 1 minute
    const pts = [
      { t: 0, samples: 0 },
      { t: 120_000, samples: 1200 },
      { t: 180_000, samples: 1680 },
    ];
    const rates = perMinuteRates(pts);
    expect(rates.map((r) => r.samplesPerSecond)).toEqual([10, 10, 8]);
    expect(throttleDrop(rates)).toBeCloseTo(0.2);
  });

  it('percentile interpolates', () => {
    expect(percentile([1, 2, 3, 4, 5], 50)).toBe(3);
    expect(percentile([0, 10], 95)).toBeCloseTo(9.5);
  });
});

describe('image checks', () => {
  function flat(w: number, h: number, v: number, a = 255): Uint8ClampedArray {
    const d = new Uint8ClampedArray(w * h * 4);
    for (let i = 0; i < d.length; i += 4) d.set([v, v, v, a], i);
    return d;
  }

  it('counts isolated bright pixels as fireflies', () => {
    const d = flat(8, 8, 20);
    d.set([255, 255, 255, 255], (3 * 8 + 3) * 4);
    d.set([250, 250, 250, 255], (5 * 8 + 6) * 4);
    expect(countFireflies(d, 8, 8)).toBe(2);
    expect(countFireflies(flat(8, 8, 200), 8, 8)).toBe(0);
  });

  it('diffs and alpha fractions', () => {
    expect(meanAbsDiff(flat(2, 2, 10), flat(2, 2, 13))).toBe(3);
    expect(transparentFraction(flat(2, 2, 0, 0))).toBe(1);
    expect(featureVerdict(5, 1)).toBe('honored');
    expect(featureVerdict(0, 0)).toBe('ignored');
  });
});

describe('Ultra HDR writer', () => {
  it('round-trips linear values through the loader math', () => {
    const p = paramsForPeak(16);
    for (const v of [0.02, 0.2, 0.9, 2, 6, 16]) {
      const back = decodeChannel(encodeChannel(v, p), p);
      expect(Math.abs(back - v) / v).toBeLessThan(0.08);
    }
  });

  function fakeJpeg(extraApp1 = false): Uint8Array {
    const app0 = [0xff, 0xe0, 0x00, 0x04, 0x00, 0x00];
    const app1 = extraApp1 ? [0xff, 0xe1, 0x00, 0x05, 0x45, 0x78, 0x69] : [];
    return new Uint8Array([0xff, 0xd8, ...app0, ...app1, 0xff, 0xda, 1, 2, 3, 0xff, 0xd9]);
  }

  it('strips foreign APP segments', () => {
    const s = stripAppSegments(fakeJpeg(true));
    expect(s).toEqual(fakeJpeg(false));
  });

  it('writes MPF offsets the way three’s UltraHDRLoader reads them', () => {
    const out = assembleUltraHdr(fakeJpeg(true), fakeJpeg(), paramsForPeak(8));
    // find the APP2 segment
    let o = 2;
    let mpfAt = -1;
    while (o < out.length) {
      const m = out[o + 1]!;
      const len = (out[o + 2]! << 8) | out[o + 3]!;
      if (m === 0xe2) {
        mpfAt = o;
        break;
      }
      o += 2 + len;
    }
    expect(mpfAt).toBeGreaterThan(0);
    const dv = new DataView(out.buffer, out.byteOffset + mpfAt + 2);
    expect(dv.getUint32(2, false)).toBe(0x4d504600);
    const le = dv.getUint32(6) === 0x49492a00;
    expect(le).toBe(true);
    const primarySize = dv.getUint32(60, le);
    const gainSize = dv.getUint32(76, le);
    const gainOffset = dv.getUint32(80, le) + mpfAt + 2 + 6;
    expect(primarySize).toBe(gainOffset);
    expect(gainOffset + gainSize).toBe(out.length);
    expect([out[gainOffset], out[gainOffset + 1]]).toEqual([0xff, 0xd8]);
    const gainText = new TextDecoder().decode(out.subarray(gainOffset));
    expect(gainText).toContain('hdrgm:GainMapMax=');
  });
});
