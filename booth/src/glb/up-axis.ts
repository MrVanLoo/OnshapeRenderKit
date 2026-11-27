// The student's up-axis override: which axis of the GLB points up. Onshape's "Export models
// oriented Y axis up" option decides whether a part's up direction lands on glTF's +Y or +Z, and
// the booth can't tell from the file (docs/spikes/S1.md, the Skadis board). A model that loads
// lying flat or on its side is fixed by naming the axis that should point up.
//
// Saved in .renderbooth.json as model.upAxis (schema version 2). The render queue applies the same
// turn (render-queue/blender/render_job.py, UP_MATRICES), and shared/glb/vectors/up_axis.json pins
// both. "auto" is the normalizer's own rule (provisional: Z up, Onshape with "Y axis up" off).
import { Matrix4 } from 'three';

export type UpAxis = 'auto' | '+Y' | '+Z' | '-Y' | '-Z' | '+X' | '-X';

export const UP_AXES: readonly UpAxis[] = ['auto', '+Z', '+Y', '+X', '-Z', '-Y', '-X'];

export const UP_AXIS_LABELS: Readonly<Record<UpAxis, string>> = {
  auto: 'Auto (Z up)',
  '+Z': 'Z up (exported with “Y axis up” off)',
  '+Y': 'Y up (exported with “Y axis up” on)',
  '+X': 'X up',
  '-Z': '−Z up (upside down)',
  '-Y': '−Y up (upside down)',
  '-X': '−X up',
};

export function isUpAxis(v: unknown): v is UpAxis {
  return typeof v === 'string' && (UP_AXES as readonly string[]).includes(v);
}

type Row = readonly [number, number, number];

/**
 * The turn, in the presets frame (Z up), applied to the scene after glTF's +Y has been made +Z,
 * as rows. The same table as render_job.UP_MATRICES. Every entry is a proper rotation.
 */
export const UP_MATRICES: Readonly<Record<UpAxis, readonly [Row, Row, Row]>> = {
  auto: [
    [1, 0, 0],
    [0, 0, 1],
    [0, -1, 0],
  ],
  '+Y': [
    [1, 0, 0],
    [0, 1, 0],
    [0, 0, 1],
  ],
  '+Z': [
    [1, 0, 0],
    [0, 0, 1],
    [0, -1, 0],
  ],
  '-Y': [
    [1, 0, 0],
    [0, -1, 0],
    [0, 0, -1],
  ],
  '-Z': [
    [1, 0, 0],
    [0, 0, -1],
    [0, 1, 0],
  ],
  '+X': [
    [0, 1, 0],
    [0, 0, 1],
    [1, 0, 0],
  ],
  '-X': [
    [0, -1, 0],
    [0, 0, 1],
    [-1, 0, 0],
  ],
};

/**
 * The same turn in three.js's frame (Y up, which is glTF's frame): P⁻¹ · R · P, where P takes
 * three (x, y, z) to the presets frame (x, -z, y).
 */
export function threeUpMatrix(up: UpAxis): Matrix4 {
  const [a, b, c] = UP_MATRICES[up];
  const r = new Matrix4().set(a[0], a[1], a[2], 0, b[0], b[1], b[2], 0, c[0], c[1], c[2], 0, 0, 0, 0, 1);
  const p = new Matrix4().set(1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1);
  const pInv = p.clone().transpose();
  return pInv.multiply(r).multiply(p);
}
