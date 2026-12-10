// Runs shared/glb/vectors/ against normalize(). The render queue runs the same vectors against
// render_job.py (render-queue/tests/test_normalize_vectors.py, and through Blender's importer in
// test_real_blender.py). Each case is built the way GLTFLoader builds a scene: a Group holding the
// scene's root nodes, one Object3D per glTF node (a Mesh when it has one) with its TRS.
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Box3, BufferGeometry, Float32BufferAttribute, Group, Mesh, Object3D, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { boundingSphere, placeCamera, threeBoxToPreset, threeToPreset, type Vec3 } from '../framing/framing';
import { focusCosine, resolveFocusDistance, DEFAULT_DOF } from '../framing/focus';
import { normalize, PROVISIONAL_RULES } from './normalize';
import { autoUpAxis, threeUpMatrix, UP_AXES, UP_MATRICES, type UpAxis } from './up-axis';

const VECTORS = join(dirname(fileURLToPath(import.meta.url)), '../../../shared/glb/vectors');

type V3 = [number, number, number];
interface VectorNode {
  name: string;
  mesh?: number;
  translation?: V3;
  rotation?: [number, number, number, number];
  scale?: V3;
  children?: number[];
}
interface VectorCase {
  name: string;
  upAxis?: UpAxis;
  meshes: { name: string; positions: V3[] }[];
  nodes: VectorNode[];
  scene: number[];
  expected: {
    translation: V3;
    bboxMin: V3;
    bboxMax: V3;
    center: V3;
    radius: number;
    upAxisUsed?: Exclude<UpAxis, 'auto'>;
    naiveBboxMin?: V3;
    naiveBboxMax?: V3;
    vertices?: { node: string; index: number; at: V3 }[];
  };
}
interface VectorFile {
  kind: 'normalize';
  description: string;
  rules: { upAxis: 'Y' | 'Z'; metersPerUnit: number };
  tolerance: number;
  cases: VectorCase[];
}

const files = readdirSync(VECTORS)
  .filter((f) => f.endsWith('.json'))
  .sort();

function build(c: VectorCase): { root: Group; byName: Map<string, Mesh> } {
  const geoms = c.meshes.map((m) => {
    const g = new BufferGeometry();
    g.setAttribute('position', new Float32BufferAttribute(m.positions.flat(), 3));
    return g;
  });
  const byName = new Map<string, Mesh>();
  const make = (i: number): Object3D => {
    const n = c.nodes[i]!;
    const o = n.mesh !== undefined ? new Mesh(geoms[n.mesh]) : new Object3D();
    o.name = n.name;
    if (n.translation) o.position.fromArray(n.translation);
    if (n.rotation) o.quaternion.fromArray(n.rotation);
    if (n.scale) o.scale.fromArray(n.scale);
    if (o instanceof Mesh) byName.set(n.name, o);
    for (const child of n.children ?? []) o.add(make(child));
    return o;
  };
  const root = new Group();
  for (const i of c.scene) root.add(make(i));
  return { root, byName };
}

function close(got: readonly number[], want: readonly number[], tol: number, what: string): void {
  expect(got.length, what).toBe(want.length);
  got.forEach((g, i) => {
    expect(Math.abs(g - want[i]!), `${what}[${i}]: got ${g}, want ${want[i]}`).toBeLessThanOrEqual(tol);
  });
}

function presetBox(b: Box3): { min: Vec3; max: Vec3 } {
  return threeBoxToPreset({ min: [b.min.x, b.min.y, b.min.z], max: [b.max.x, b.max.y, b.max.z] });
}

describe('normalizer vectors', () => {
  it('finds vector files', () => {
    expect(files.length).toBeGreaterThan(0);
  });

  for (const file of files) {
    const doc = JSON.parse(readFileSync(join(VECTORS, file), 'utf8')) as VectorFile;
    describe(file, () => {
      it('is written for the provisional rules', () => {
        expect(doc.rules).toEqual(PROVISIONAL_RULES);
      });
      for (const c of doc.cases) {
        it(c.name, () => {
          const tol = doc.tolerance;
          const exp = c.expected;
          const { root, byName } = build(c);
          const result = normalize(root, PROVISIONAL_RULES, c.upAxis ?? 'auto');
          expect(result.provisional).toBe(true);
          expect(result.upAxis).toBe(c.upAxis ?? 'auto');
          if (exp.upAxisUsed) expect(result.upAxisUsed).toBe(exp.upAxisUsed);
          else if (c.upAxis && c.upAxis !== 'auto') expect(result.upAxisUsed).toBe(c.upAxis);

          const box = presetBox(result.box);
          close(box.min, exp.bboxMin, tol, 'bboxMin');
          close(box.max, exp.bboxMax, tol, 'bboxMax');
          close(threeToPreset([root.position.x, root.position.y, root.position.z]), exp.translation, tol, 'translation');

          // Framing: the camera target and radius the booth uses (and the queue's center/radius).
          const sphere = boundingSphere(box);
          close(sphere.center, exp.center, tol, 'center');
          close([sphere.radius], [exp.radius], tol, 'radius');

          // The naive box (each mesh's local bbox corners moved to world) must be the one recorded.
          const naive = presetBox(new Box3().setFromObject(root, false));
          close(naive.min, exp.naiveBboxMin ?? exp.bboxMin, tol, 'naiveBboxMin');
          close(naive.max, exp.naiveBboxMax ?? exp.bboxMax, tol, 'naiveBboxMax');

          // Vertices: the presets frame the booth picks a DoF focusPoint in (pickFocusPoint).
          for (const v of exp.vertices ?? []) {
            const mesh = byName.get(v.node)!;
            const p = new Vector3().fromBufferAttribute(mesh.geometry.getAttribute('position') as Float32BufferAttribute, v.index);
            mesh.localToWorld(p);
            close(threeToPreset([p.x, p.y, p.z]), v.at, tol, `${v.node}[${v.index}]`);
          }
        });
      }
    });
  }
});

describe('focus frame after normalizing', () => {
  // The rotated vectors are where the old queue bbox (local corners) moved the framing center.
  const doc = JSON.parse(readFileSync(join(VECTORS, 'rotated.json'), 'utf8')) as VectorFile;
  for (const c of doc.cases) {
    it(`${c.name}: a clicked vertex is in focus around the shared framing target`, () => {
      const { root } = build(c);
      const box = presetBox(normalize(root, PROVISIONAL_RULES, c.upAxis ?? 'auto').box);
      const cam = { azimuthDeg: 35, elevationDeg: 20, focalLengthMm: 50, margin: 0.08 };
      const p = placeCamera(box, cam, 1920, 1080);
      close(p.target, c.expected.center, doc.tolerance, 'target');
      for (const v of c.expected.vertices ?? []) {
        const dof = { ...DEFAULT_DOF, enabled: true, focusPoint: v.at };
        const d = resolveFocusDistance(dof, p.position, p.target);
        // The queue focuses Cycles at the point's depth along the view axis; the booth at the
        // straight-line distance. They are the same point: depth = distance * cos(off-axis angle).
        const depth = d * focusCosine(p.position, p.target, v.at);
        const axis = p.target.map((t, i) => t - p.position[i]!);
        const len = Math.hypot(...axis);
        const want = v.at.reduce((s, a, i) => s + (a - p.position[i]!) * axis[i]!, 0) / len;
        expect(Math.abs(depth - want)).toBeLessThan(1e-9);
      }
    });
  }
});

describe('up-axis override', () => {
  // The same table as render_job.UP_MATRICES (render-queue/tests/test_normalize_vectors.py checks
  // that side); shared/glb/vectors/up_axis.json pins what both do to a model.
  it('turns the chosen GLB axis to three +Y (presets +Z), without mirroring', () => {
    const axes: Record<UpAxis, V3> = { '+X': [1, 0, 0], '-X': [-1, 0, 0], '+Y': [0, 1, 0], '-Y': [0, -1, 0], '+Z': [0, 0, 1], '-Z': [0, 0, -1], auto: [0, 0, 1] };
    for (const up of UP_AXES) {
      const m = threeUpMatrix(up);
      expect(m.determinant(), up).toBeCloseTo(1, 12);
      const v = new Vector3(...axes[up]).applyMatrix4(m);
      close([v.x, v.y, v.z], [0, 1, 0], 1e-12, up);
    }
  });

  it('keeps the table the queue uses', () => {
    expect(UP_MATRICES['+Z']).toEqual([
      [1, 0, 0],
      [0, 0, 1],
      [0, -1, 0],
    ]);
    expect(Object.keys(UP_MATRICES).sort()).toEqual([...UP_AXES].sort());
  });

  it('normalizing a turned root again does not stack the turns', () => {
    const doc = JSON.parse(readFileSync(join(VECTORS, 'up_axis.json'), 'utf8')) as VectorFile;
    const c = doc.cases.find((x) => x.upAxis === '+Z');
    if (!c) throw new Error('no +Z case');
    const { root } = build(c);
    normalize(root, PROVISIONAL_RULES, '+X');
    root.position.set(0, 0, 0);
    const box = presetBox(normalize(root, PROVISIONAL_RULES, '+Z').box);
    close(box.max, c.expected.bboxMax, doc.tolerance, 'bboxMax');
  });
});

// The same real-export boxes as render-queue/tests/test_normalize_vectors.py REAL_EXPORTS (glTF
// frame, meters): auto must pick the same axis in the booth and the queue (ADR 0008).
const REAL_EXPORTS: Record<string, [V3, V3, '+Y' | '+Z']> = {
  'RK-01_medium_yup': [[0, 0, -0.04], [0.06, 0.03, 0], '+Y'],
  'RK-01_medium_zup': [[0, 0, 0], [0.06, 0.04, 0.03], '+Z'],
  'RK-03_medium_yup': [[0, 0, -0.06], [0.22, 0.05, 0], '+Y'],
  'RK-03_medium_zup': [[0, 0, 0], [0.22, 0.06, 0.05], '+Z'],
  'RK-04_asm_medium_yup': [[0, -0.0052, -0.15951], [0.224159, 0.03, 0], '+Y'],
  'RK-04_asm_medium_zup': [[0, 0, -0.0052], [0.224159, 0.15951, 0.03], '+Z'],
  'RK-04_ps_medium_yup': [[0, 0, -0.129998], [0.226596, 0.03, 0], '+Y'],
  'RK-04_ps_medium_zup': [[0, 0, 0], [0.226596, 0.129998, 0.03], '+Z'],
  'IKEA Skadis Board (Z up)': [[0, -0.005, 0], [0.36195, 0, 0.561975], '+Z'],
  'Walnut Box Test (Y up)': [[0, 0, -0.1016], [0.1016, 0.130175, 0], '+Y'],
  'RK-02_medium_yup': [[-0.02, -0.02, -0.0199414], [0.44, 0.02, 0.0199414], '+Z'],
  'RK-02_medium_zup': [[-0.0199707, -0.0199414, -0.02], [0.44, 0.0199414, 0.02], '+Z'],
};

describe('autoUpAxis on real Onshape exports', () => {
  for (const [name, [lo, hi, want]] of Object.entries(REAL_EXPORTS)) {
    it(name, () => {
      expect(autoUpAxis(lo, hi)).toBe(want);
    });
  }
  it('an empty or flat box keeps the +Z fallback', () => {
    expect(autoUpAxis([0, 0, 0], [0, 0, 0])).toBe('+Z');
  });
});
