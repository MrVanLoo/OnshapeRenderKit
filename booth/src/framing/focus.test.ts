import { describe, expect, it } from 'vitest';
import { parse, serialize, defaultSceneState } from '../setup/renderbooth';
import { DEFAULT_DOF, F_STOPS, focusCosine, tracerFocusDistance, apertureMm, depthOfFieldM, isClick, pointerToNdc, resolveFocusDistance } from './focus';
import { placeCamera } from './framing';

describe('focus math', () => {
  const cam = [0, -1, 0] as const;
  const target = [0, 0, 0] as const;

  it('focuses on the clicked point, its straight-line distance from the camera', () => {
    const d = resolveFocusDistance({ ...DEFAULT_DOF, enabled: true, focusPoint: [0.3, -0.6, 0.4] }, cam, target);
    expect(d).toBeCloseTo(Math.hypot(0.3, 0.4, 0.4), 9);
  });

  it('falls back to a saved distance, then to the model center', () => {
    expect(resolveFocusDistance({ ...DEFAULT_DOF, focusDistanceM: 0.7 }, cam, target)).toBe(0.7);
    expect(resolveFocusDistance(DEFAULT_DOF, cam, target)).toBe(1);
  });

  it('keeps a clicked point in focus when the camera orbits', () => {
    const box = { min: [-0.05, -0.05, 0], max: [0.05, 0.05, 0.1] } as const;
    const point = [0.05, -0.05, 0.1] as const; // a corner
    const a = placeCamera(box, { azimuthDeg: 0, elevationDeg: 0, focalLengthMm: 50, margin: 0 }, 1920, 1080);
    const b = placeCamera(box, { azimuthDeg: 90, elevationDeg: 30, focalLengthMm: 50, margin: 0 }, 1920, 1080);
    const dof = { ...DEFAULT_DOF, enabled: true, focusPoint: point };
    const da = resolveFocusDistance(dof, a.position, a.target);
    const db = resolveFocusDistance(dof, b.position, b.target);
    expect(da).not.toBeCloseTo(db, 3);
    expect(da).toBeCloseTo(Math.hypot(a.position[0] - 0.05, a.position[1] + 0.05, a.position[2] - 0.1), 9);
  });

  it('converts to the tracer, whose rays start on the near plane', () => {
    // On axis: focus 1 m away, near plane at 0.4 m: 0.6 m past the near plane.
    expect(tracerFocusDistance(1, 0.4, 1)).toBeCloseTo(0.6, 9);
    // 60° off axis the ray meets the near plane at 0.4 / cos 60° = 0.8 m.
    expect(tracerFocusDistance(1, 0.4, 0.5)).toBeCloseTo(0.2, 9);
    expect(tracerFocusDistance(0.1, 0.4, 1)).toBeGreaterThan(0);
    expect(focusCosine([0, 0, 0], [0, 1, 0], [0, 2, 0])).toBeCloseTo(1, 9);
    expect(focusCosine([0, 0, 0], [0, 1, 0], [1, 1, 0])).toBeCloseTo(Math.SQRT1_2, 9);
  });

  it('sizes the aperture as focal length / f-stop (the tracer\'s bokehSize, mm)', () => {
    expect(apertureMm(50, 2)).toBe(25);
    expect(apertureMm(100, 8)).toBe(12.5);
    expect(() => apertureMm(50, 0)).toThrow();
  });

  it('maps pointer positions to NDC with +Y up', () => {
    expect(pointerToNdc(0, 0, 200, 100)).toEqual([-1, 1]);
    expect(pointerToNdc(100, 50, 200, 100)).toEqual([0, 0]);
    expect(pointerToNdc(200, 100, 200, 100)).toEqual([1, -1]);
  });

  it('tells a click from an orbit drag', () => {
    expect(isClick(1, 2)).toBe(true);
    expect(isClick(5, 0)).toBe(false);
  });

  it('estimates a shallower sharp zone at lower f-numbers and closer focus', () => {
    const wide = depthOfFieldM(50, 2, 0.5);
    const narrow = depthOfFieldM(50, 16, 0.5);
    expect(wide).toBeGreaterThan(0);
    expect(narrow).toBeGreaterThan(wide * 5);
    expect(depthOfFieldM(50, 2, 0.25)).toBeLessThan(wide);
    expect(depthOfFieldM(18, 22, 100)).toBe(Infinity);
  });
});

describe('.renderbooth.json depth of field and background', () => {
  it('defaults: depth of field off, white background (studio_white, ADR 0009)', () => {
    const s = defaultSceneState();
    expect(s.camera.dof).toEqual(DEFAULT_DOF);
    expect(s.environment.background).toBe('white');
    const json = JSON.parse(serialize(s, '0.1.0')) as { camera: { dof: unknown }; environment: { background: string } };
    expect(json.camera.dof).toEqual({ enabled: false, fStop: 2.8, focusDistanceM: null, focusPoint: null });
    expect(json.environment.background).toBe('white');
  });

  it('round-trips a depth-of-field setup and a transparent background', () => {
    const base = defaultSceneState();
    const state = {
      ...base,
      camera: { ...base.camera, dof: { enabled: true, fStop: 2.8, focusDistanceM: 0.512, focusPoint: [0.01, 0.02, 0.03] as const } },
      environment: { ...base.environment, background: 'transparent' as const, groundShadow: true },
    };
    const r = parse(serialize(state, '0.1.0'));
    expect(r.warnings).toEqual([]);
    expect(r.state.camera.dof).toEqual(state.camera.dof);
    expect(r.state.environment.background).toBe('transparent');
  });

  it('reads files without the new fields (older booths, the render queue)', () => {
    const r = parse(
      JSON.stringify({
        schemaVersion: 1,
        camera: { view: 'hero', azimuthDeg: 35, elevationDeg: 20, focalLengthMm: 50, margin: 0.08 },
        environment: { id: 'studio_soft' },
      }),
    );
    expect(r.warnings).toEqual([]);
    expect(r.state.camera.dof).toEqual(DEFAULT_DOF);
    expect(r.state.environment.background).toBe('sweep');
  });

  it('snaps odd f-stops to the list and warns about bad values', () => {
    const cam = (dof: unknown): string =>
      JSON.stringify({ schemaVersion: 1, camera: { view: 'hero', azimuthDeg: 35, elevationDeg: 20, focalLengthMm: 50, margin: 0.08, dof }, environment: { id: 'studio_soft', background: 'glass' } });
    const r = parse(cam({ enabled: true, fStop: 3.2, focusDistanceM: -1, focusPoint: [1, 2] }));
    expect(F_STOPS).toContain(r.state.camera.dof.fStop);
    expect(r.state.camera.dof).toEqual({ enabled: true, fStop: 2.8, focusDistanceM: null, focusPoint: null });
    expect(r.state.environment.background).toBe('sweep');
    expect(r.warnings).toEqual(['unknown background "glass"; using the sweep']);
    const bad = parse(cam('yes'));
    expect(bad.state.camera.dof).toEqual(DEFAULT_DOF);
    expect(bad.warnings[0]).toMatch(/depth of field/);
  });
});
