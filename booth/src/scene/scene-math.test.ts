import { describe, expect, it } from 'vitest';
import { placeCamera } from '../framing/framing';
import { ENVIRONMENTS, OUTPUTS, QUALITIES, VIEWS } from '../presets/presets';
import { formatSeconds, progress } from '../render/progress';
import { sweepDims, sweepProfile } from './sweep';

describe('sweep', () => {
  it('scales with the bounding radius', () => {
    const a = sweepDims(1);
    const b = sweepDims(2);
    expect(b.width).toBeCloseTo(a.width * 2);
    expect(b.height).toBeCloseTo(a.height * 2);
  });

  it('profile is a floor at z = 0 that curves smoothly into a vertical wall', () => {
    const d = sweepDims(0.1);
    const p = sweepProfile(d, 8);
    expect(p[0]).toEqual([-d.front, 0]);
    expect(p[1]).toEqual([d.back, 0]);
    const last = p[p.length - 1];
    expect(last?.[0]).toBeCloseTo(d.back + d.radius);
    expect(last?.[1]).toBe(d.height);
    for (let i = 1; i < p.length; i++) {
      const [y0, z0] = p[i - 1] ?? [0, 0];
      const [y1, z1] = p[i] ?? [0, 0];
      expect(y1).toBeGreaterThanOrEqual(y0 - 1e-12);
      expect(z1).toBeGreaterThanOrEqual(z0);
    }
  });

  it('fills the frame: the camera never sees past the sweep edges at any preset', () => {
    const box = { min: [-0.1, -0.1, 0] as const, max: [0.1, 0.1, 0.2] as const };
    for (const v of VIEWS) {
      if (v.elevationDeg < 0) continue;
      for (const o of OUTPUTS) {
        const p = placeCamera(box, v, o.width, o.height);
        const d = sweepDims(p.radius);
        // Half the visible extent at the model center, along the long side, with generous slack.
        const halfLong = Math.tan(p.fovLongRad / 2) * p.distance;
        expect(d.width / 2).toBeGreaterThan(halfLong * 1.5);
        expect(d.front).toBeGreaterThan(p.distance * Math.cos((v.elevationDeg * Math.PI) / 180));
      }
    }
  });
});

describe('progress', () => {
  it('estimates time left from the sample rate', () => {
    const p = progress(64, 256, 10_000);
    expect(p.fraction).toBe(0.25);
    expect(p.secondsLeft).toBeCloseTo(30);
    expect(p.done).toBe(false);
  });
  it('has no estimate before the first full sample', () => {
    expect(progress(0.5, 64, 1000).secondsLeft).toBeNull();
  });
  it('clamps at the target', () => {
    const p = progress(300, 256, 1000);
    expect(p).toMatchObject({ samples: 256, fraction: 1, secondsLeft: 0, done: true });
  });
  it('formats seconds', () => {
    expect(formatSeconds(null)).toBe('estimating…');
    expect(formatSeconds(4.2)).toBe('5 s left');
    expect(formatSeconds(125)).toBe('2 min 05 s left');
    expect(formatSeconds(3 * 3600 + 120)).toBe('3 h 02 min left');
  });
});

describe('presets', () => {
  it('has the plan quality presets from outputs.json', () => {
    expect(QUALITIES.map((q) => [q.id, q.samples])).toEqual([
      ['draft', 64],
      ['good', 256],
      ['final', 1024],
    ]);
  });
  it('offers only booth outputs', () => {
    expect(OUTPUTS.map((o) => o.id)).toEqual(['slide_16x9', 'portfolio_4x5', 'square']);
  });
  it('has the six environments', () => {
    expect(ENVIRONMENTS.map((e) => e.id)).toEqual(['studio_white', 'studio_soft', 'studio_dark', 'workshop', 'outdoor_overcast', 'studio_night']);
  });
});
