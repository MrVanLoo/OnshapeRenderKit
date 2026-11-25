// Wood UVs, spec in shared/materials/WOOD.md. Pure math, no three.js, so Vitest runs it against
// shared/materials/wood_vectors/. render-queue/blender/render_job.py implements the same spec.
//
// Positions here are in the normalized presets frame: Z up, meters.

export type Axis = 0 | 1 | 2;
export type GrainAxis = 'u' | 'v' | null;

/** Repeat in meters when the manifest gives no physicalSizeCm. A placeholder until look tuning. */
export const DEFAULT_REPEAT_M = 0.6;
/** The per-part offset spans this many meters, so it doesn't depend on the texture. */
export const OFFSET_SPAN_M = 2;
const TIE = 1e-6;

const utf8 = new TextEncoder();

/** FNV-1a, 32 bit, over the UTF-8 bytes of `text`. */
export function fnv1a32(text: string): number {
  let h = 0x811c9dc5;
  for (const byte of utf8.encode(text)) {
    h ^= byte;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h >>> 0;
}

/** (ou, ov) in [0, 1) from the part key. */
export function woodOffset(partKey: string): readonly [number, number] {
  const h = fnv1a32(partKey);
  return [(h & 0xffff) / 65536, (h >>> 16) / 65536];
}

export function woodRepeatM(physicalSizeCm: number | null): number {
  return physicalSizeCm === null ? DEFAULT_REPEAT_M : physicalSizeCm / 100;
}

/** Index of the largest of three values. A later axis wins only by more than 1e-6 of the max. */
export function dominantAxis(x: number, y: number, z: number): Axis {
  const eps = TIE * Math.max(x, y, z);
  let best: Axis = 0;
  let bestValue = x;
  if (y > bestValue + eps) {
    best = 1;
    bestValue = y;
  }
  if (z > bestValue + eps) best = 2;
  return best;
}

/** (grain axis G, cross axis C) for a face whose dominant normal axis is `normalAxis`. */
export function woodAxes(normalAxis: Axis, longAxis: Axis): readonly [Axis, Axis] {
  if (normalAxis !== longAxis) return [longAxis, (3 - normalAxis - longAxis) as Axis];
  return [((longAxis + 1) % 3) as Axis, ((longAxis + 2) % 3) as Axis];
}

/** Dominant axis of the face normal (b - a) x (c - a). Points are [x, y, z]. */
export function normalAxis(a: ArrayLike<number>, b: ArrayLike<number>, c: ArrayLike<number>): Axis {
  const ux = b[0]! - a[0]!;
  const uy = b[1]! - a[1]!;
  const uz = b[2]! - a[2]!;
  const vx = c[0]! - a[0]!;
  const vy = c[1]! - a[1]!;
  const vz = c[2]! - a[2]!;
  const nx = uy * vz - uz * vy;
  const ny = uz * vx - ux * vz;
  const nz = ux * vy - uy * vx;
  return dominantAxis(Math.abs(nx), Math.abs(ny), Math.abs(nz));
}

/** The per-part constants: bounding box, long axis, and offset. */
export interface PartFrame {
  readonly min: readonly [number, number, number];
  readonly max: readonly [number, number, number];
  readonly longAxis: Axis;
  readonly offset: readonly [number, number];
}

/** `positions` are flat xyz triples, one array per primitive of the part. */
export function partFrame(positions: readonly ArrayLike<number>[], partKey: string): PartFrame {
  const min: [number, number, number] = [Infinity, Infinity, Infinity];
  const max: [number, number, number] = [-Infinity, -Infinity, -Infinity];
  for (const p of positions) {
    for (let i = 0; i + 2 < p.length; i += 3) {
      for (let k = 0; k < 3; k++) {
        const v = p[i + k]!;
        if (v < min[k]!) min[k] = v;
        if (v > max[k]!) max[k] = v;
      }
    }
  }
  return { min, max, longAxis: dominantAxis(max[0] - min[0], max[1] - min[1], max[2] - min[2]), offset: woodOffset(partKey) };
}

/** Wood coordinates (a, b) in meters, along and across the grain (WOOD.md step 7). */
export function woodCoords(frame: PartFrame, p: ArrayLike<number>, nAxis: Axis): readonly [number, number] {
  const [g, c] = woodAxes(nAxis, frame.longAxis);
  return [p[g]! - frame.min[g] + OFFSET_SPAN_M * frame.offset[0], p[c]! - frame.min[c] + OFFSET_SPAN_M * frame.offset[1]];
}

/** Final UV from wood coordinates (WOOD.md step 8). */
export function woodUv(ab: readonly [number, number], grainAxis: GrainAxis, repeatM: number): readonly [number, number] {
  return grainAxis === 'v' ? [ab[1] / repeatM, ab[0] / repeatM] : [ab[0] / repeatM, ab[1] / repeatM];
}
