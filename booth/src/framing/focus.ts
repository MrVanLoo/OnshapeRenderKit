// Depth of field (docs/plan.md, Component B step 5: "optional depth of field focused by clicking a
// point"). Pure math in the presets frame (Z up, meters), so Vitest covers it.
//
// three-gpu-pathtracer's PhysicalCamera turns fStop into an aperture: bokehSize = focal length /
// fStop (mm), and the shader scatters ray origins over a disc of that diameter (in meters, × 1e-3).
// The booth sets the camera's filmGauge to the framing's 36 mm sensor, so its focal length is the
// one the student picked and the aperture is physically sized. The student-facing focus distance
// is the straight-line distance from the camera to the clicked point. The tracer's is different:
// its camera rays start on the near clip plane, not at the camera, and it places the focal point
// `focusDistance` along the ray from there (camera_util_functions.glsl in 0.0.28), so the booth
// subtracts the stretch from the camera to the near plane (tracerFocusDistance).
import type { Vec3 } from './framing';

/** f-stops offered in the UI, in full stops. */
export const F_STOPS: readonly number[] = [1.4, 2, 2.8, 4, 5.6, 8, 11, 16, 22];

export interface DofState {
  readonly enabled: boolean;
  readonly fStop: number;
  /**
   * Distance from the camera to the focus point, in meters, as last rendered. Null until the
   * booth has resolved one (it then focuses on the model's center). In .renderbooth.json it is
   * informational only: the render queue ignores it and focuses on focusPoint.
   */
  readonly focusDistanceM: number | null;
  /** The clicked point the booth keeps in focus as the camera moves (presets frame), if any. */
  readonly focusPoint: Vec3 | null;
}

/** f/2.8 by default (Bill, 2026-11-25): at student-model scale f/5.6 and up look nearly all sharp. */
export const DEFAULT_DOF: DofState = { enabled: false, fStop: 2.8, focusDistanceM: null, focusPoint: null };

export function distance(a: Vec3, b: Vec3): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
}

/**
 * Where the camera focuses: the clicked point if there is one, else a saved distance, else the
 * framing target (the model's bounding-sphere center).
 */
export function resolveFocusDistance(dof: DofState, cameraPosition: Vec3, target: Vec3): number {
  if (dof.focusPoint) return Math.max(distance(cameraPosition, dof.focusPoint), 1e-4);
  if (dof.focusDistanceM !== null && dof.focusDistanceM > 0) return dof.focusDistanceM;
  return Math.max(distance(cameraPosition, target), 1e-4);
}

/** Cosine of the angle between the view axis (camera to target) and the ray to `point`. */
export function focusCosine(camera: Vec3, target: Vec3, point: Vec3): number {
  const a = [target[0] - camera[0], target[1] - camera[1], target[2] - camera[2]];
  const b = [point[0] - camera[0], point[1] - camera[1], point[2] - camera[2]];
  const la = Math.hypot(a[0] ?? 0, a[1] ?? 0, a[2] ?? 0);
  const lb = Math.hypot(b[0] ?? 0, b[1] ?? 0, b[2] ?? 0);
  if (la === 0 || lb === 0) return 1;
  return ((a[0] ?? 0) * (b[0] ?? 0) + (a[1] ?? 0) * (b[1] ?? 0) + (a[2] ?? 0) * (b[2] ?? 0)) / (la * lb);
}

/**
 * The tracer's focusDistance for a focus point `focusM` from the camera, seen at `cosAngle` off the
 * view axis: the ray toward it starts on the near plane, near / cos from the camera.
 */
export function tracerFocusDistance(focusM: number, nearM: number, cosAngle: number): number {
  const toNear = nearM / Math.max(cosAngle, 0.05);
  return Math.max(focusM - toNear, 1e-4);
}

/** Aperture diameter in mm for a focal length and f-stop: what the tracer calls bokehSize. */
export function apertureMm(focalLengthMm: number, fStop: number): number {
  if (!(fStop > 0)) throw new Error(`f-stop must be positive, got ${fStop}`);
  return focalLengthMm / fStop;
}

/** Pointer position over an element to normalized device coordinates (-1..1, +Y up). */
export function pointerToNdc(offsetX: number, offsetY: number, elementWidth: number, elementHeight: number): [number, number] {
  return [(offsetX / elementWidth) * 2 - 1, -(offsetY / elementHeight) * 2 + 1];
}

/** A pointer press counts as a click (not an orbit drag) if it moved less than this many pixels. */
export const CLICK_SLOP_PX = 4;

export function isClick(dxPx: number, dyPx: number): boolean {
  return Math.hypot(dxPx, dyPx) < CLICK_SLOP_PX;
}

/**
 * Total depth of field (near to far limit) in meters, thin-lens approximation, for the UI hint.
 * Circle of confusion: 36 mm sensor / 1500, about 0.024 mm, one pixel-ish at 1920 wide.
 * Infinity when the far limit is past the hyperfocal distance.
 */
export function depthOfFieldM(focalLengthMm: number, fStop: number, focusDistanceM: number, cocMm = 36 / 1500): number {
  const f = focalLengthMm / 1000;
  const c = cocMm / 1000;
  const s = focusDistanceM;
  const h = (f * f) / (fStop * c) + f; // hyperfocal distance
  const near = (s * (h - f)) / (h + s - 2 * f);
  if (s >= h) return Infinity;
  const far = (s * (h - f)) / (h - s);
  return far - near;
}
