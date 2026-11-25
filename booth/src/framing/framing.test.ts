import { describe, expect, it } from 'vitest';
import { OUTPUTS, VIEWS, output, view } from '../presets/presets';
import {
  boundingSphere,
  cameraDirection,
  cameraUp,
  fieldOfView,
  framingDistance,
  orbit,
  placeCamera,
  presetToThree,
  threeBoxToPreset,
  threeToPreset,
  type Vec3,
} from './framing';

const close = (a: readonly number[], b: readonly number[], digits = 9): void => {
  expect(a.length).toBe(b.length);
  a.forEach((v, i) => expect(v).toBeCloseTo(b[i] ?? NaN, digits));
};

const norm = (v: Vec3): number => Math.hypot(v[0], v[1], v[2]);
const dot = (a: Vec3, b: Vec3): number => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

describe('cameraDirection', () => {
  it('front looks from -Y', () => close(cameraDirection(0, 0), [0, -1, 0]));
  it('right looks from +X', () => close(cameraDirection(90, 0), [1, 0, 0]));
  it('back looks from +Y', () => close(cameraDirection(180, 0), [0, 1, 0]));
  it('top looks from +Z', () => close(cameraDirection(0, 90), [0, 0, 1]));
  it('is a unit vector for every view preset', () => {
    for (const v of VIEWS) expect(norm(cameraDirection(v.azimuthDeg, v.elevationDeg))).toBeCloseTo(1, 12);
  });
  it('hero: 35 az, 20 el', () => {
    const r = (d: number): number => (d * Math.PI) / 180;
    close(cameraDirection(35, 20), [Math.sin(r(35)) * Math.cos(r(20)), -Math.cos(r(35)) * Math.cos(r(20)), Math.sin(r(20))]);
  });
});

describe('cameraUp', () => {
  it('is +Z for ordinary views', () => close(cameraUp(35, 20), [0, 0, 1]));
  it('is +Y for the Top view (PRESETS.md)', () => close(cameraUp(0, 90), [0, 1, 0]));
  it('is perpendicular to the view direction at the pole', () => {
    expect(dot(cameraUp(70, 90), cameraDirection(70, 90))).toBeCloseTo(0, 12);
  });
});

describe('fieldOfView', () => {
  it('uses a 36 mm sensor across the long side', () => {
    const f = fieldOfView(50, 1920, 1080);
    expect(f.fovLongRad).toBeCloseTo(2 * Math.atan(18 / 50), 12);
    expect(f.fovShortRad).toBeCloseTo(2 * Math.atan(Math.tan(Math.atan(18 / 50)) * (1080 / 1920)), 12);
    expect(f.fovVerticalRad).toBe(f.fovShortRad);
  });
  it('portrait outputs have the long side vertical', () => {
    const f = fieldOfView(50, 1600, 2000);
    expect(f.fovVerticalRad).toBe(f.fovLongRad);
    expect(f.fovShortRad).toBeLessThan(f.fovLongRad);
  });
  it('square outputs have equal fovs', () => {
    const f = fieldOfView(35, 1600, 1600);
    expect(f.fovShortRad).toBeCloseTo(f.fovLongRad, 12);
  });
  it('rejects bad input', () => {
    expect(() => fieldOfView(0, 10, 10)).toThrow();
    expect(() => fieldOfView(50, 0, 10)).toThrow();
  });
});

describe('framing', () => {
  const box = { min: [-0.1, -0.05, 0] as Vec3, max: [0.1, 0.05, 0.08] as Vec3 };

  it('bounding sphere is center and half diagonal', () => {
    const s = boundingSphere(box);
    close(s.center, [0, 0, 0.04]);
    expect(s.radius).toBeCloseTo(Math.hypot(0.2, 0.1, 0.08) / 2, 12);
  });

  it('distance follows D = r / sin(fovShort/2) * (1 + margin)', () => {
    expect(framingDistance(1, Math.PI / 3, 0)).toBeCloseTo(2, 12);
    expect(framingDistance(1, Math.PI / 3, 0.1)).toBeCloseTo(2.2, 12);
  });

  it('places the camera at c + D d for every view and output', () => {
    for (const v of VIEWS) {
      for (const o of OUTPUTS) {
        const p = placeCamera(box, v, o.width, o.height);
        const { center, radius } = boundingSphere(box);
        const d = cameraDirection(v.azimuthDeg, v.elevationDeg);
        const fov = fieldOfView(v.focalLengthMm, o.width, o.height);
        const D = (radius / Math.sin(fov.fovShortRad / 2)) * (1 + v.margin);
        close(p.position, [center[0] + D * d[0], center[1] + D * d[1], center[2] + D * d[2]]);
        close(p.target, center);
        expect(p.distance).toBeCloseTo(D, 12);
        // The bounding sphere fits inside the near and far planes.
        expect(p.near).toBeLessThan(D - radius);
        expect(p.far).toBeGreaterThan(D + radius);
        // The sphere fits the short side: its angular radius is at most fovShort/2.
        expect(Math.asin(radius / D)).toBeLessThanOrEqual(fov.fovShortRad / 2 + 1e-12);
      }
    }
  });

  it('hero on a 16:9 slide matches a hand-computed value', () => {
    const p = placeCamera({ min: [-1, -1, 0], max: [1, 1, 2] }, view('hero'), 1920, 1080);
    const r = Math.sqrt(12) / 2;
    const fovShort = 2 * Math.atan(Math.tan(Math.atan(18 / 50)) * (1080 / 1920));
    expect(p.distance).toBeCloseTo((r / Math.sin(fovShort / 2)) * 1.08, 12);
    expect(p.fovVerticalDeg).toBeCloseTo((fovShort * 180) / Math.PI, 12);
    expect(output('slide_16x9').width).toBe(1920);
  });

  it('an empty box still yields a usable camera', () => {
    const p = placeCamera({ min: [0, 0, 0], max: [0, 0, 0] }, view('front'), 100, 100);
    expect(p.distance).toBeGreaterThan(0);
    expect(Number.isFinite(p.position[1])).toBe(true);
  });
});

describe('frame conversion', () => {
  it('maps Z up to three Y up and back', () => {
    close(presetToThree([1, 2, 3]), [1, 3, -2]);
    close(threeToPreset(presetToThree([1, 2, 3])), [1, 2, 3]);
  });
  it('converts boxes and keeps min <= max', () => {
    const b = threeBoxToPreset({ min: [-1, 0, -3], max: [1, 2, 3] });
    close(b.min, [-1, -3, 0]);
    close(b.max, [1, 3, 2]);
  });
});

describe('orbit', () => {
  it('wraps azimuth and clamps elevation', () => {
    const o = orbit({ azimuthDeg: 10, elevationDeg: 80, focalLengthMm: 50, margin: 0 }, 100, 100, 1);
    expect(o.azimuthDeg).toBeCloseTo(270, 12);
    expect(o.elevationDeg).toBe(90);
  });
});
