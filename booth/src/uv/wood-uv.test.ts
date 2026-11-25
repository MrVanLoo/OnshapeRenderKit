// Wood UVs against shared/materials/wood_vectors/uv.json (spec: shared/materials/WOOD.md). The
// render queue's tests/test_wood.py runs the same vectors.
import { BoxGeometry, BufferAttribute, BufferGeometry, Group, Mesh } from 'three';
import { describe, expect, it } from 'vitest';
import uvVectors from '../../../shared/materials/wood_vectors/uv.json';
import tintVectors from '../../../shared/materials/wood_vectors/tint.json';
import { presetToThree, type Vec3 } from '../framing/framing';
import { applyWoodCoords } from './wood-geometry';
import { fnv1a32, normalAxis, partFrame, woodAxes, woodCoords, woodRepeatM, woodUv, type GrainAxis } from './wood-uv';

interface UvCase {
  name: string;
  input: { partKey: string; grainAxis: string | null; physicalSizeCm: number | null; meshes: Array<{ positions: number[][]; triangles: number[][] }> };
  expected: {
    bboxMin: number[];
    bboxMax: number[];
    longAxis: string;
    repeatM: number;
    offset: number[];
    fnv1a: string;
    triangles: Array<{ mesh: number; triangle: number; normalAxis: string; face: string; grainAxis3d: string; ab: number[][]; uv: number[][] }>;
  };
}

const CASES = uvVectors.cases as UvCase[];
const TOL = uvVectors.tolerance;
const AXES = 'xyz';
const close = (got: readonly number[], want: readonly number[], tol = TOL): void => {
  expect(got.length).toBe(want.length);
  got.forEach((g, i) => expect(Math.abs(g - want[i]!)).toBeLessThanOrEqual(tol));
};

describe('wood UV vectors (pure)', () => {
  for (const c of CASES) {
    it(c.name, () => {
      const { input, expected } = c;
      const flat = input.meshes.map((m) => m.positions.flat());
      const frame = partFrame(flat, input.partKey);
      close(frame.min, expected.bboxMin);
      close(frame.max, expected.bboxMax);
      expect(AXES[frame.longAxis]).toBe(expected.longAxis);
      expect(woodRepeatM(input.physicalSizeCm)).toBeCloseTo(expected.repeatM, 12);
      close(frame.offset, expected.offset);
      expect(fnv1a32(input.partKey).toString(16).padStart(8, '0')).toBe(expected.fnv1a);
      for (const t of expected.triangles) {
        const mesh = input.meshes[t.mesh]!;
        const corners = mesh.triangles[t.triangle]!.map((i) => mesh.positions[i]!);
        const [a, b, cc] = corners as [number[], number[], number[]];
        const n = normalAxis(a, b, cc);
        expect(AXES[n]).toBe(t.normalAxis);
        expect(n === frame.longAxis ? 'end' : 'side').toBe(t.face);
        expect(AXES[woodAxes(n, frame.longAxis)[0]]).toBe(t.grainAxis3d);
        corners.forEach((p, k) => {
          const ab = woodCoords(frame, p, n);
          close(ab, t.ab[k]!);
          close(woodUv(ab, input.grainAxis as GrainAxis, woodRepeatM(input.physicalSizeCm)), t.uv[k]!);
        });
      }
    });
  }

  it('hashes keys as UTF-8 with FNV-1a', () => {
    for (const { key, hash } of tintVectors.fnv1a) expect(fnv1a32(key).toString(16).padStart(8, '0')).toBe(hash);
  });
});

/** The vector mesh as three.js geometry (Y up), so the adapter's frame conversion is tested too. */
function threeMesh(positions: number[][], triangles: number[][]): Mesh {
  const g = new BufferGeometry();
  g.setAttribute('position', new BufferAttribute(new Float32Array(positions.flatMap((p) => [...presetToThree(p as unknown as Vec3)])), 3));
  g.setIndex(triangles.flat());
  return new Mesh(g);
}

describe('applyWoodCoords (three.js geometry)', () => {
  for (const c of CASES) {
    it(`${c.name}: stored (a, b) give the vector UVs`, () => {
      const meshes = c.input.meshes.map((m) => threeMesh(m.positions, m.triangles));
      const root = new Group();
      root.add(...meshes);
      applyWoodCoords(meshes, c.input.partKey);
      const repeat = woodRepeatM(c.input.physicalSizeCm);
      for (const t of c.expected.triangles) {
        const g = meshes[t.mesh]!.geometry;
        const index = g.getIndex();
        const uv = g.getAttribute('uv');
        expect(index).not.toBeNull();
        for (let k = 0; k < 3; k++) {
          const v = index!.getX(t.triangle * 3 + k);
          const ab: [number, number] = [uv.getX(v), uv.getY(v)];
          close(ab, t.ab[k]!);
          close(woodUv(ab, c.input.grainAxis as GrainAxis, repeat), t.uv[k]!);
        }
      }
    });
  }

  it('splits vertices shared by faces with different projections and keeps the triangles', () => {
    // BoxGeometry has 24 vertices (4 per face), already split per face: nothing to split.
    // An indexed cube with 8 shared corners must grow to 24.
    const box = new BoxGeometry(0.3, 0.02, 0.1);
    const positions: number[] = [];
    const key = new Map<string, number>();
    const index: number[] = [];
    const pos = box.getAttribute('position');
    for (let i = 0; i < pos.count; i++) {
      const k = `${pos.getX(i)},${pos.getY(i)},${pos.getZ(i)}`;
      if (!key.has(k)) {
        key.set(k, positions.length / 3);
        positions.push(pos.getX(i), pos.getY(i), pos.getZ(i));
      }
    }
    const bi = box.getIndex()!;
    for (let i = 0; i < bi.count; i++) {
      const v = bi.getX(i);
      index.push(key.get(`${pos.getX(v)},${pos.getY(v)},${pos.getZ(v)}`)!);
    }
    const g = new BufferGeometry();
    g.setAttribute('position', new BufferAttribute(new Float32Array(positions), 3));
    g.setIndex(index);
    g.addGroup(0, 18, 0);
    g.addGroup(18, 18, 1);
    expect(g.getAttribute('position').count).toBe(8);
    const mesh = new Mesh(g);
    applyWoodCoords([mesh], 'Box');
    const out = mesh.geometry;
    expect(out.getAttribute('position').count).toBe(24);
    expect(out.getIndex()!.count).toBe(36);
    expect(out.groups).toEqual(g.groups);
    // Every triangle still has its original corner positions.
    const p0 = g.getAttribute('position');
    const p1 = out.getAttribute('position');
    for (let i = 0; i < 36; i++) {
      const a = g.getIndex()!.getX(i);
      const b = out.getIndex()!.getX(i);
      expect([p1.getX(b), p1.getY(b), p1.getZ(b)]).toEqual([p0.getX(a), p0.getY(a), p0.getZ(a)]);
    }
    // The long axis is three's x (presets x); grain on the top face (three +y) runs along x.
    const uv = out.getAttribute('uv');
    const xs = new Set<number>();
    for (let i = 0; i < uv.count; i++) xs.add(Math.round(uv.getX(i) * 1e4));
    expect(Math.max(...xs) - Math.min(...xs)).toBeGreaterThanOrEqual(0.3 * 1e4 - 1);
  });

  it('gives instanced meshes their own geometry', () => {
    const g = new BufferGeometry();
    g.setAttribute('position', new BufferAttribute(new Float32Array([0, 0, 0, 0.1, 0, 0, 0.1, 0, -0.3]), 3));
    const a = new Mesh(g);
    const b = new Mesh(g);
    b.position.set(1, 0, 0);
    applyWoodCoords([a], 'A');
    applyWoodCoords([b], 'B');
    expect(a.geometry).not.toBe(b.geometry);
    expect(a.geometry.getAttribute('uv')).toBeDefined();
  });
});
