// Per-face primitive merging. STUB pending spike S1.
//
// TODO(S1): Onshape writes a separate mesh per face
// (https://forum.onshape.com/discussion/23958). The plan merges them into one mesh per part and
// material with @gltf-transform/core, so BVH builds are faster and the part list reads as parts.
// How faces map back to parts (node hierarchy, names, or something else) is what S1 records in
// shared/glb/GLB.md (not written yet). Until then this is a pass-through: every three.js mesh
// stays a primitive, and parts are grouped by the glTF node that owns them (see model/load.ts).

/** Raw GLB bytes in, raw GLB bytes out. */
export type PrimitiveMerger = (glb: Uint8Array) => Promise<Uint8Array>;

/** Pass-through until GLB.md defines the merge rules. */
export const mergePrimitivesPerPart: PrimitiveMerger = (glb) => Promise.resolve(glb);
