// Backdrop sweep: a floor that curves up into a wall, sized from the model's bounding sphere.
// The profile is pure math in the presets frame (Z up), so Vitest covers it. backdrop.ts turns it
// into a three.js mesh.

export interface SweepDims {
  /** Width across the camera's view, centered on the model. */
  readonly width: number;
  /** How far the floor reaches toward the camera, from the model center. */
  readonly front: number;
  /** Distance from the model center to where the floor starts curving up. */
  readonly back: number;
  /** Radius of the curve between floor and wall. */
  readonly radius: number;
  /** Wall height above the floor. */
  readonly height: number;
}

/** Multiples of the bounding-sphere radius r. Big enough to fill the frame at every view preset. */
export function sweepDims(r: number): SweepDims {
  const R = r > 0 ? r : 0.05;
  return { width: 40 * R, front: 30 * R, back: 3 * R, radius: 3 * R, height: 25 * R };
}

/**
 * The sweep's cross-section as (depth, z) points, depth measured away from the camera. Starts at
 * the front edge of the floor, runs along the floor to `back`, around a quarter circle, and up the
 * wall. Every point has z >= 0, and the floor part sits exactly at z = 0.
 */
export function sweepProfile(d: SweepDims, curveSegments = 16): Array<readonly [number, number]> {
  const pts: Array<readonly [number, number]> = [
    [-d.front, 0],
    [d.back, 0],
  ];
  for (let i = 1; i <= curveSegments; i++) {
    const a = (i / curveSegments) * (Math.PI / 2);
    pts.push([d.back + d.radius * Math.sin(a), d.radius * (1 - Math.cos(a))]);
  }
  pts.push([d.back + d.radius, d.height]);
  return pts;
}
