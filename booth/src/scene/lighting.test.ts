// shared/sidecar/vectors/lighting.json: the render queue and student-blender run the same file
// (render-queue/tests/test_lighting_vectors.py, student-blender/tests/test_student_job_parity.py).
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { ENVIRONMENTS, LIGHTING } from '../presets/presets';
import { parse } from '../setup/renderbooth';
import { clampTo, keyLightSide, keyLightWorldAzimuth, lightDirection } from './lighting';

interface Doc {
  cases: { name: string; file: unknown; expected: { intensityEv: number; keyLight: unknown } }[];
  directions: { keyAzimuthDeg: number; cameraAzimuthDeg: number; elevationDeg: number; expected: { worldAzimuthDeg: number; direction: number[] } }[];
}
const doc = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), '../../../shared/sidecar/vectors/lighting.json'), 'utf8')) as Doc;

describe('lighting vectors', () => {
  it('has cases', () => {
    expect(doc.cases.length).toBeGreaterThan(0);
    expect(doc.directions.length).toBeGreaterThan(0);
  });

  for (const c of doc.cases) {
    it(c.name, () => {
      const env = parse(JSON.stringify(c.file)).state.environment;
      expect({ intensityEv: env.intensityEv, keyLight: env.keyLight }).toEqual(c.expected);
    });
  }

  for (const d of doc.directions) {
    it(`key ${d.keyAzimuthDeg}° with the camera at ${d.cameraAzimuthDeg}°`, () => {
      const world = keyLightWorldAzimuth(d.keyAzimuthDeg, d.cameraAzimuthDeg);
      expect(world).toBeCloseTo(d.expected.worldAzimuthDeg, 9);
      const v = lightDirection(world, d.elevationDeg);
      v.forEach((x, i) => expect(x).toBeCloseTo(d.expected.direction[i] ?? NaN, 6));
    });
  }
});

describe('lighting presets', () => {
  it('every preset key light is inside the slider ranges', () => {
    for (const e of ENVIRONMENTS) {
      expect(clampTo(LIGHTING.keyLight.strength, e.keyLight.strength), e.id).toBe(e.keyLight.strength);
      expect(clampTo(LIGHTING.keyLight.elevationDeg, e.keyLight.elevationDeg), e.id).toBe(e.keyLight.elevationDeg);
    }
  });

  it('names where the key light comes from, seen from the camera', () => {
    expect(keyLightSide(0)).toBe('the camera');
    expect(keyLightSide(315)).toBe('front left');
    expect(keyLightSide(90)).toBe('the right');
    expect(keyLightSide(-45)).toBe('front left');
  });
});
