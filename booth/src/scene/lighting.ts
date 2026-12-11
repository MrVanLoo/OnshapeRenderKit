// The student's lighting: the environment's brightness in stops and the key light. The render
// queue resolves the same values the same way (render-queue/src/renderq/scene.py, lighting()),
// checked by shared/presets/vectors/lighting.json.
import type { Vec3 } from '../framing/framing';
import { LIGHTING, environment as envPreset, type KeyLightState, type SliderRange } from '../presets/presets';

export const clampTo = (r: SliderRange, v: number): number => Math.min(r.max, Math.max(r.min, v));

/** Degrees in [0, 360). */
export const wrapDeg = (v: number): number => ((v % 360) + 360) % 360;

export interface LightingInput {
  readonly envId: string;
  /** Missing or not a finite number: 0. */
  readonly intensityEv?: unknown;
  /** Missing fields, or fields of the wrong type, take the preset's. */
  readonly keyLight?: unknown;
}

export interface Lighting {
  readonly intensityEv: number;
  readonly keyLight: KeyLightState;
}

const finite = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

export function resolveLighting(input: LightingInput): Lighting {
  const preset = envPreset(input.envId).keyLight;
  const k = typeof input.keyLight === 'object' && input.keyLight !== null ? (input.keyLight as Record<string, unknown>) : {};
  return {
    intensityEv: clampTo(LIGHTING.intensityEv, finite(input.intensityEv) ? input.intensityEv : 0),
    keyLight: {
      enabled: typeof k.enabled === 'boolean' ? k.enabled : preset.enabled,
      strength: clampTo(LIGHTING.keyLight.strength, finite(k.strength) ? k.strength : preset.strength),
      azimuthDeg: wrapDeg(finite(k.azimuthDeg) ? k.azimuthDeg : preset.azimuthDeg),
      elevationDeg: clampTo(LIGHTING.keyLight.elevationDeg, finite(k.elevationDeg) ? k.elevationDeg : preset.elevationDeg),
    },
  };
}

/** Unit vector from the model toward the light, presets frame (Z up), like the camera direction. */
export function lightDirection(azimuthDeg: number, elevationDeg: number): Vec3 {
  const az = (azimuthDeg * Math.PI) / 180;
  const el = (elevationDeg * Math.PI) / 180;
  return [Math.sin(az) * Math.cos(el), -Math.cos(az) * Math.cos(el), Math.sin(el)];
}

/**
 * The key light's azimuth is relative to the camera (0 = from the camera, 90 = the camera's
 * right), so every view, and the sweep behind the model, is lit the same way, and a turntable
 * turns the model under it. Matches key_light_azimuth() in render-queue/blender/render_job.py.
 */
export function keyLightWorldAzimuth(keyAzimuthDeg: number, cameraAzimuthDeg: number): number {
  return wrapDeg(cameraAzimuthDeg + keyAzimuthDeg);
}

/** Where the key light comes from, seen from the camera, for the slider's label. */
export function keyLightSide(azimuthDeg: number): string {
  const names = ['the camera', 'front right', 'the right', 'back right', 'behind', 'back left', 'the left', 'front left'];
  return names[Math.round(wrapDeg(azimuthDeg) / 45) % 8] ?? 'the camera';
}
