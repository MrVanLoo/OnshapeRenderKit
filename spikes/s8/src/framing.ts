// Framing math from shared/presets/PRESETS.md (Z up, meters). Pure, so Vitest checks it.

export type Vec3 = [number, number, number];

export interface ViewPreset {
  azimuthDeg: number;
  elevationDeg: number;
  focalLengthMm: number;
  margin: number;
}

export interface Framing {
  position: Vec3;
  target: Vec3;
  up: Vec3;
  /** Vertical field of view in degrees, for a three.js PerspectiveCamera. */
  fovYDeg: number;
  distance: number;
}

const DEG = Math.PI / 180;

export function viewDirection(azDeg: number, elDeg: number): Vec3 {
  const az = azDeg * DEG;
  const el = elDeg * DEG;
  return [Math.sin(az) * Math.cos(el), -Math.cos(az) * Math.cos(el), Math.sin(el)];
}

export function frame(
  boxMin: Vec3,
  boxMax: Vec3,
  view: ViewPreset,
  width: number,
  height: number,
): Framing {
  const c: Vec3 = [
    (boxMin[0] + boxMax[0]) / 2,
    (boxMin[1] + boxMax[1]) / 2,
    (boxMin[2] + boxMax[2]) / 2,
  ];
  const r = Math.hypot(boxMax[0] - boxMin[0], boxMax[1] - boxMin[1], boxMax[2] - boxMin[2]) / 2;
  const long = Math.max(width, height);
  const short = Math.min(width, height);
  const fovLong = 2 * Math.atan(18 / view.focalLengthMm);
  const fovShort = 2 * Math.atan((Math.tan(fovLong / 2) * short) / long);
  const distance = (r / Math.sin(fovShort / 2)) * (1 + view.margin);
  const d = viewDirection(view.azimuthDeg, view.elevationDeg);
  const fovY = height >= width ? fovLong : fovShort;
  const up: Vec3 = Math.abs(view.elevationDeg) >= 89.999 ? [0, 1, 0] : [0, 0, 1];
  return {
    position: [c[0] + distance * d[0], c[1] + distance * d[1], c[2] + distance * d[2]],
    target: c,
    up,
    fovYDeg: fovY / DEG,
    distance,
  };
}
