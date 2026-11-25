// Pure planning for the "heavy" scene: split a triangle budget across many meshes, the way an
// Onshape GLB arrives with one mesh per face. Each mesh is a torus, whose triangle count is
// exactly 2 × radialSegments × tubularSegments, so the total is predictable.

export interface TorusPlan {
  radial: number;
  tubular: number;
  triangles: number;
}

export interface HeavyPlan {
  meshes: TorusPlan[];
  triangles: number;
}

export const MIN_TRIS_PER_MESH = 2 * 3 * 4;

export function torusTriangles(radial: number, tubular: number): number {
  return 2 * radial * tubular;
}

/** Pick (radial, tubular) with tubular ≈ 3 × radial and 2·r·t close to `target`. */
export function torusSegmentsFor(target: number): TorusPlan {
  const quads = Math.max(target / 2, 12);
  const radial = Math.max(3, Math.round(Math.sqrt(quads / 3)));
  const tubular = Math.max(4, Math.round(quads / radial));
  return { radial, tubular, triangles: torusTriangles(radial, tubular) };
}

export function planHeavy(totalTriangles: number, meshCount: number): HeavyPlan {
  if (!(totalTriangles > 0) || !(meshCount > 0)) throw new Error('totals must be positive');
  const count = Math.min(Math.floor(meshCount), Math.floor(totalTriangles / MIN_TRIS_PER_MESH));
  const meshes: TorusPlan[] = [];
  let remaining = totalTriangles;
  for (let i = 0; i < count; i++) {
    // Vary sizes ±50% like real faces (a few big faces, many small fillets), then let the
    // last meshes absorb the rounding error.
    const left = count - i;
    const even = remaining / left;
    const wobble = left > 1 ? 0.5 + ((i * 2654435761) % 1000) / 1000 : 1;
    const plan = torusSegmentsFor(Math.max(MIN_TRIS_PER_MESH, even * wobble));
    meshes.push(plan);
    remaining -= plan.triangles;
  }
  return { meshes, triangles: meshes.reduce((s, m) => s + m.triangles, 0) };
}
