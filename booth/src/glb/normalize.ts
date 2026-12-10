// GLB normalizer. STUB pending spike S1.
//
// TODO(S1): implement the rules in shared/glb/GLB.md (not written yet). Spike S1 exports RK-01 to
// RK-06 from Onshape and records the up axis (the exporter has a Y-axis-up option), the units,
// node naming, and UVs. Until then this reads the GLB as Z up (Onshape's export with "Y axis up"
// off, confirmed on the Skadis board), or as Y up when the model's box shows that option was on
// (ADR 0008), in meters, turns it into three.js's Y-up frame, and places it.
//
// What this stub does, which PRESETS.md requires regardless of S1: put the model on the floor
// (lowest point at three y = 0, which is presets z = 0) and center it on the floor plane.
//
// It must pass every vector in shared/glb/vectors/ (normalize.test.ts), as render_job.py does in
// the queue. The box is of world-space vertices (setFromObject's precise mode), not of each mesh's
// local box corners, which is larger for a rotated mesh. S1 changes start with new vectors there.
import { Box3, Object3D, Vector3 } from 'three';
import { autoUpAxis, threeUpMatrix, type UpAxis } from './up-axis';

export interface NormalizeRules {
  /** Which GLB axis points up. glTF says Y; Onshape with "Y axis up" off writes Z (S1). */
  readonly upAxis: 'Y' | 'Z';
  /** Meters per GLB unit. glTF says 1. TODO(S1): confirm. */
  readonly metersPerUnit: number;
}

/**
 * Z up: Onshape writes its own Z-up coordinates into the GLB when "Export models oriented Y axis
 * up" is off (S1, the Skadis board, confirmed 2026-11-27). Meters per glTF. Replace with the
 * GLB.md rules once S1 lands.
 */
export const PROVISIONAL_RULES: NormalizeRules = { upAxis: 'Z', metersPerUnit: 1 };

export interface NormalizeResult {
  /** Bounding box after normalizing, in three's frame (Y up), meters. */
  readonly box: Box3;
  readonly rules: NormalizeRules;
  /** Shown in the UI so nobody mistakes the stub for the real thing. */
  readonly provisional: boolean;
  /** The student's up-axis override that was applied ("auto" = the rules' up axis). */
  readonly upAxis: UpAxis;
  /** The turn actually applied: the override itself, or what auto picked from the model's box. */
  readonly upAxisUsed: Exclude<UpAxis, 'auto'>;
}

/**
 * Normalizes `root` in place: axis and unit conversion, then floor and centering. `up` is the
 * student's override (glb/up-axis.ts): the GLB axis that points up, applied before the box is
 * measured, so framing, the floor, and the ground all follow it.
 */
export function normalize(root: Object3D, rules: NormalizeRules = PROVISIONAL_RULES, up: UpAxis = 'auto'): NormalizeResult {
  // An override names the file's up axis outright. Auto with the Z rules picks +Z or +Y from the
  // box in glTF's own frame (autoUpAxis): measured with the root untouched, at unit scale.
  let turn: Exclude<UpAxis, 'auto'> = '+Y';
  if (up !== 'auto') turn = up;
  else if (rules.upAxis === 'Z') {
    root.position.set(0, 0, 0);
    root.quaternion.identity();
    root.scale.setScalar(1);
    root.updateMatrixWorld(true);
    const raw = new Box3().setFromObject(root, true);
    turn = raw.isEmpty() ? '+Z' : autoUpAxis(raw.min.toArray(), raw.max.toArray());
  }
  root.quaternion.setFromRotationMatrix(threeUpMatrix(turn));
  root.scale.setScalar(rules.metersPerUnit);
  root.updateMatrixWorld(true);

  const box = new Box3().setFromObject(root, true);
  if (!box.isEmpty()) {
    const center = box.getCenter(new Vector3());
    root.position.x -= center.x;
    root.position.z -= center.z;
    root.position.y -= box.min.y;
    root.updateMatrixWorld(true);
    box.setFromObject(root, true);
  }
  return { box, rules, provisional: rules === PROVISIONAL_RULES, upAxis: up, upAxisUsed: turn };
}
