// Writes WOOD.md wood coordinates into three.js geometry at load time.
//
// The `uv` attribute holds (a, b) in meters, the texture-independent coordinates of WOOD.md step
// 7. Each wood texture applies step 8 itself (materials/wood.ts), so a part can switch to any wood
// family without a BVH rebuild. That's why every part gets coordinates, not only wood parts.
//
// TODO(S1): Onshape GLBs are not expected to carry usable UVs, so any UVs in the file are
// replaced. shared/glb/GLB.md (spike S1) will confirm.
import { BufferAttribute, BufferGeometry, Matrix4, Mesh, Vector3, type TypedArray } from 'three';
import { normalAxis, partFrame, woodCoords, type Axis } from './wood-uv';

/** World positions of a mesh in the presets frame (Z up): three (x, y, z) -> (x, -z, y). */
function presetPositions(geometry: BufferGeometry, matrixWorld: Matrix4): Float64Array {
  const pos = geometry.getAttribute('position');
  const out = new Float64Array(pos.count * 3);
  const v = new Vector3();
  for (let i = 0; i < pos.count; i++) {
    v.fromBufferAttribute(pos, i).applyMatrix4(matrixWorld);
    out[3 * i] = v.x;
    out[3 * i + 1] = -v.z;
    out[3 * i + 2] = v.y;
  }
  return out;
}

/** Per-corner vertex indices, in triangle order. */
function cornerIndices(geometry: BufferGeometry): ArrayLike<number> {
  const index = geometry.getIndex();
  if (index) return index.array;
  const n = geometry.getAttribute('position').count;
  const out = new Uint32Array(n);
  for (let i = 0; i < n; i++) out[i] = i;
  return out;
}

/** A new attribute of the same kind with `count` items, copied from `src` through `remap`. */
function remapAttribute(src: BufferGeometry['attributes'][string], remap: Int32Array, count: number): BufferAttribute {
  const size = src.itemSize;
  const Ctor = (src.array as TypedArray).constructor as new (n: number) => TypedArray;
  const out = new BufferAttribute(new Ctor(count * size), size, src.normalized);
  for (let i = 0; i < count; i++) {
    const s = remap[i]!;
    out.setX(i, src.getX(s));
    if (size > 1) out.setY(i, src.getY(s));
    if (size > 2) out.setZ(i, src.getZ(s));
    if (size > 3) out.setW(i, src.getW(s));
  }
  return out;
}

/**
 * Rebuilds one mesh's geometry with a `uv` attribute of wood coordinates. A vertex shared by
 * triangles that project onto different planes is split (box mapping is discontinuous there).
 * Triangle order and draw groups are unchanged.
 */
function woodGeometry(geometry: BufferGeometry, world: Float64Array, frame: ReturnType<typeof partFrame>): BufferGeometry {
  const corners = cornerIndices(geometry);
  const vertexCount = geometry.getAttribute('position').count;
  // (vertex, projection axis) -> new vertex, or -1.
  const slot = new Int32Array(vertexCount * 3).fill(-1);
  const remap = new Int32Array(corners.length);
  const remapAxis = new Uint8Array(corners.length);
  const newIndex = new Uint32Array(corners.length);
  let count = 0;
  const a = [0, 0, 0];
  const b = [0, 0, 0];
  const c = [0, 0, 0];
  const at = (out: number[], v: number): number[] => {
    out[0] = world[3 * v]!;
    out[1] = world[3 * v + 1]!;
    out[2] = world[3 * v + 2]!;
    return out;
  };
  for (let t = 0; t + 2 < corners.length; t += 3) {
    const i0 = corners[t]!;
    const i1 = corners[t + 1]!;
    const i2 = corners[t + 2]!;
    const n = normalAxis(at(a, i0), at(b, i1), at(c, i2));
    for (const [k, v] of [
      [t, i0],
      [t + 1, i1],
      [t + 2, i2],
    ] as const) {
      const key = v * 3 + n;
      let id = slot[key]!;
      if (id < 0) {
        id = count++;
        slot[key] = id;
        remap[id] = v;
        remapAxis[id] = n;
      }
      newIndex[k] = id;
    }
  }

  const out = new BufferGeometry();
  for (const [name, attr] of Object.entries(geometry.attributes)) {
    if (name === 'uv') continue;
    out.setAttribute(name, remapAttribute(attr, remap, count));
  }
  const uv = new Float32Array(count * 2);
  const p = [0, 0, 0];
  for (let i = 0; i < count; i++) {
    const [wa, wb] = woodCoords(frame, at(p, remap[i]!), remapAxis[i] as Axis);
    uv[2 * i] = wa;
    uv[2 * i + 1] = wb;
  }
  out.setAttribute('uv', new BufferAttribute(uv, 2));
  out.setIndex(new BufferAttribute(count > 65535 ? newIndex : Uint16Array.from(newIndex), 1));
  for (const g of geometry.groups) out.addGroup(g.start, g.count, g.materialIndex);
  out.name = geometry.name;
  out.userData = { ...geometry.userData, woodUv: true };
  return out;
}

/**
 * Gives every mesh of one part wood coordinates, from the part's combined bounding box. Each mesh
 * gets a new geometry, so a geometry instanced by several meshes (coordinates come from world
 * positions) is never shared afterwards.
 */
export function applyWoodCoords(meshes: readonly Mesh[], partKey: string): void {
  if (meshes.length === 0) return;
  for (const m of meshes) m.updateWorldMatrix(true, false);
  const world = meshes.map((m) => presetPositions(m.geometry, m.matrixWorld));
  const frame = partFrame(world, partKey);
  meshes.forEach((mesh, i) => {
    mesh.geometry = woodGeometry(mesh.geometry, world[i]!, frame);
  });
}
