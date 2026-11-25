// Framing and camera placement. Spec: shared/presets/PRESETS.md ("Coordinates" and "Framing").
//
// All math here is in the presets frame: Z up, meters, model on the floor at z = 0.
// three.js is Y up, so the scene code converts at one boundary with presetToThree().
// Pure functions only, so Vitest covers them without WebGL.

export type Vec3 = readonly [number, number, number];

export interface Box3Like {
  readonly min: Vec3;
  readonly max: Vec3;
}

export interface CameraParams {
  readonly azimuthDeg: number;
  readonly elevationDeg: number;
  readonly focalLengthMm: number;
  readonly margin: number;
}

export interface CameraPlacement {
  /** Camera position, presets frame. */
  readonly position: Vec3;
  /** Look-at point (bounding sphere center), presets frame. */
  readonly target: Vec3;
  /** Camera up vector, presets frame. */
  readonly up: Vec3;
  /** Vertical field of view in degrees, for three's PerspectiveCamera.fov. */
  readonly fovVerticalDeg: number;
  readonly fovLongRad: number;
  readonly fovShortRad: number;
  readonly distance: number;
  readonly radius: number;
  readonly near: number;
  readonly far: number;
}

/** Sensor width across the image's longer side, in mm (Blender's sensor_fit = AUTO). */
export const SENSOR_MM = 36;

const DEG = Math.PI / 180;

/** Unit vector from the model toward the camera: d = (sin az cos el, -cos az cos el, sin el). */
export function cameraDirection(azimuthDeg: number, elevationDeg: number): Vec3 {
  const az = azimuthDeg * DEG;
  const el = elevationDeg * DEG;
  return [Math.sin(az) * Math.cos(el), -Math.cos(az) * Math.cos(el), Math.sin(el)];
}

/**
 * Camera up vector. +Z, except looking straight down or up, where it is the horizontal direction
 * away from the camera's azimuth side: +Y at azimuth 0, so the Top view reads like Onshape's.
 */
export function cameraUp(azimuthDeg: number, elevationDeg: number): Vec3 {
  if (Math.abs(Math.cos(elevationDeg * DEG)) < 1e-6) {
    const az = azimuthDeg * DEG;
    return [-Math.sin(az), Math.cos(az), 0];
  }
  return [0, 0, 1];
}

export interface FieldOfView {
  readonly fovLongRad: number;
  readonly fovShortRad: number;
  readonly fovVerticalRad: number;
}

export function fieldOfView(focalLengthMm: number, width: number, height: number): FieldOfView {
  if (!(focalLengthMm > 0)) throw new Error(`focal length must be positive, got ${focalLengthMm}`);
  if (!(width > 0 && height > 0)) throw new Error(`output size must be positive, got ${width}x${height}`);
  const long = Math.max(width, height);
  const short = Math.min(width, height);
  const fovLongRad = 2 * Math.atan(SENSOR_MM / 2 / focalLengthMm);
  const fovShortRad = 2 * Math.atan((Math.tan(fovLongRad / 2) * short) / long);
  const fovVerticalRad = width >= height ? fovShortRad : fovLongRad;
  return { fovLongRad, fovShortRad, fovVerticalRad };
}

export function boundingSphere(box: Box3Like): { center: Vec3; radius: number } {
  const center: Vec3 = [
    (box.min[0] + box.max[0]) / 2,
    (box.min[1] + box.max[1]) / 2,
    (box.min[2] + box.max[2]) / 2,
  ];
  const dx = box.max[0] - box.min[0];
  const dy = box.max[1] - box.min[1];
  const dz = box.max[2] - box.min[2];
  return { center, radius: Math.sqrt(dx * dx + dy * dy + dz * dz) / 2 };
}

/** D = r / sin(fovShort / 2) * (1 + margin). */
export function framingDistance(radius: number, fovShortRad: number, margin: number): number {
  return (radius / Math.sin(fovShortRad / 2)) * (1 + margin);
}

export function placeCamera(box: Box3Like, cam: CameraParams, width: number, height: number): CameraPlacement {
  const { center, radius: rawRadius } = boundingSphere(box);
  // An empty or degenerate box still needs a usable camera.
  const radius = rawRadius > 0 ? rawRadius : 0.05;
  const fov = fieldOfView(cam.focalLengthMm, width, height);
  const distance = framingDistance(radius, fov.fovShortRad, cam.margin);
  const d = cameraDirection(cam.azimuthDeg, cam.elevationDeg);
  const position: Vec3 = [center[0] + distance * d[0], center[1] + distance * d[1], center[2] + distance * d[2]];
  return {
    position,
    target: center,
    up: cameraUp(cam.azimuthDeg, cam.elevationDeg),
    fovVerticalDeg: fov.fovVerticalRad / DEG,
    fovLongRad: fov.fovLongRad,
    fovShortRad: fov.fovShortRad,
    distance,
    radius,
    near: Math.max(distance - radius * 4, distance * 0.01),
    far: distance + radius * 60,
  };
}

/** Presets frame (Z up) to three.js frame (Y up): (x, y, z) -> (x, z, -y). */
export function presetToThree(v: Vec3): Vec3 {
  return [v[0], v[2], -v[1]];
}

/** three.js frame (Y up) to presets frame (Z up): (x, y, z) -> (x, -z, y). */
export function threeToPreset(v: Vec3): Vec3 {
  return [v[0], -v[2], v[1]];
}

/** Box in three's frame to box in the presets frame (axis-aligned stays axis-aligned). */
export function threeBoxToPreset(box: Box3Like): Box3Like {
  const a = threeToPreset(box.min);
  const b = threeToPreset(box.max);
  return {
    min: [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.min(a[2], b[2])],
    max: [Math.max(a[0], b[0]), Math.max(a[1], b[1]), Math.max(a[2], b[2])],
  };
}

/** Orbit: drag pixels to new azimuth and elevation. Elevation stays within [-89, 90]. */
export function orbit(cam: CameraParams, dxPx: number, dyPx: number, degPerPx = 0.3): CameraParams {
  const az = (((cam.azimuthDeg - dxPx * degPerPx) % 360) + 360) % 360;
  const el = Math.min(90, Math.max(-89, cam.elevationDeg + dyPx * degPerPx));
  return { ...cam, azimuthDeg: az, elevationDeg: el };
}
