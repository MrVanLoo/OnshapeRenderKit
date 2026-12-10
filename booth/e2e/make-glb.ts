// Builds small synthetic GLBs at test time, so no binaries go into git.
import { Document, NodeIO } from '@gltf-transform/core';
import { PALETTE } from '../src/generated/materials';
import { srgb8ToFactor } from '../src/resolver/resolve';

export interface BoxSpec {
  /** Node name; "" leaves the node unnamed. */
  readonly name: string;
  /** 8-bit sRGB color. */
  readonly rgb: readonly [number, number, number];
  readonly alpha?: number;
  /** Center and size in meters, glTF frame (Y up). */
  readonly center: readonly [number, number, number];
  readonly size: readonly [number, number, number];
}

// Colors go into baseColorFactor the way Onshape writes them (paletteRules.colorEncoding).
const toLinear = (c: number): number => srgb8ToFactor(c);

export function paletteRgb(key: string): readonly [number, number, number] {
  const p = PALETTE.find((e) => e.key === key);
  if (!p) throw new Error(`no palette entry ${key}`);
  return p.rgb;
}

/** 24 vertices (flat normals), 12 triangles. */
function boxArrays(size: readonly [number, number, number]): {
  pos: Float32Array<ArrayBuffer>;
  nrm: Float32Array<ArrayBuffer>;
  idx: Uint16Array<ArrayBuffer>;
} {
  const [hx, hy, hz] = size.map((s) => s / 2) as [number, number, number];
  const faces: Array<{ n: [number, number, number]; c: Array<[number, number, number]> }> = [
    { n: [1, 0, 0], c: [[hx, -hy, -hz], [hx, hy, -hz], [hx, hy, hz], [hx, -hy, hz]] },
    { n: [-1, 0, 0], c: [[-hx, -hy, hz], [-hx, hy, hz], [-hx, hy, -hz], [-hx, -hy, -hz]] },
    { n: [0, 1, 0], c: [[-hx, hy, -hz], [-hx, hy, hz], [hx, hy, hz], [hx, hy, -hz]] },
    { n: [0, -1, 0], c: [[-hx, -hy, hz], [-hx, -hy, -hz], [hx, -hy, -hz], [hx, -hy, hz]] },
    { n: [0, 0, 1], c: [[-hx, -hy, hz], [hx, -hy, hz], [hx, hy, hz], [-hx, hy, hz]] },
    { n: [0, 0, -1], c: [[hx, -hy, -hz], [-hx, -hy, -hz], [-hx, hy, -hz], [hx, hy, -hz]] },
  ];
  const pos: number[] = [];
  const nrm: number[] = [];
  const idx: number[] = [];
  faces.forEach((f, i) => {
    for (const c of f.c) {
      pos.push(...c);
      nrm.push(...f.n);
    }
    const b = i * 4;
    idx.push(b, b + 1, b + 2, b, b + 2, b + 3);
  });
  return { pos: new Float32Array(pos), nrm: new Float32Array(nrm), idx: new Uint16Array(idx) };
}

export async function makeBoxesGlb(boxes: readonly BoxSpec[]): Promise<Uint8Array> {
  const doc = new Document();
  const buffer = doc.createBuffer();
  const scene = doc.createScene('Scene');
  for (const b of boxes) {
    const { pos, nrm, idx } = boxArrays(b.size);
    const material = doc
      .createMaterial()
      .setBaseColorFactor([toLinear(b.rgb[0]), toLinear(b.rgb[1]), toLinear(b.rgb[2]), b.alpha ?? 1])
      .setAlphaMode((b.alpha ?? 1) < 1 ? 'BLEND' : 'OPAQUE');
    const prim = doc
      .createPrimitive()
      .setAttribute('POSITION', doc.createAccessor().setType('VEC3').setArray(pos).setBuffer(buffer))
      .setAttribute('NORMAL', doc.createAccessor().setType('VEC3').setArray(nrm).setBuffer(buffer))
      .setIndices(doc.createAccessor().setType('SCALAR').setArray(idx).setBuffer(buffer))
      .setMaterial(material);
    const mesh = doc.createMesh().addPrimitive(prim);
    const node = doc.createNode(b.name).setMesh(mesh).setTranslation([...b.center]);
    scene.addChild(node);
  }
  return new NodeIO().writeBinary(doc);
}

/** The smoke-test model: a palette-matched part, a fallback part, a transparent part, an unnamed part. */
export function smokeModel(): Promise<Uint8Array> {
  return makeBoxesGlb([
    { name: 'Base plate', rgb: paletteRgb('al_anodized.red'), center: [0, 0.005, 0], size: [0.2, 0.01, 0.12] },
    { name: 'Upright', rgb: [123, 45, 67], center: [-0.06, 0.06, 0], size: [0.02, 0.1, 0.06] },
    { name: 'Window', rgb: [200, 210, 220], alpha: 0.5, center: [0.05, 0.05, 0], size: [0.06, 0.08, 0.004] },
    { name: '', rgb: [60, 60, 60], center: [0.07, 0.02, 0.04], size: [0.03, 0.03, 0.03] },
  ]);
}

/**
 * A box with a pull, laid out the way Onshape writes it with "Y axis up" on (ADR 0008): drawn from
 * the origin into Onshape +Y, so it lies entirely at glTF z <= 0 against z = 0, and sits on y = 0.
 * Like the Walnut Box Test: 100 mm box, pull on top, 130 mm tall in all.
 */
export function yUpExportModel(): Promise<Uint8Array> {
  return makeBoxesGlb([
    { name: 'Box', rgb: paletteRgb('wood_walnut.natural'), center: [0.05, 0.05, -0.05], size: [0.1, 0.1, 0.1] },
    { name: 'Pull', rgb: paletteRgb('brass.natural'), center: [0.05, 0.115, -0.05], size: [0.02, 0.03, 0.02] },
  ]);
}

/**
 * Five cubes in a row receding from the hero camera, for depth of field: the middle one sits at
 * the bounding-sphere center, so a click in the middle of the image lands on it.
 */
export function dofModel(): Promise<Uint8Array> {
  const colors = ['al_anodized.red', 'al_anodized.blue', 'al_anodized.black', 'al_anodized.blue', 'al_anodized.red'];
  return makeBoxesGlb(
    colors.map((c, i) => {
      const t = (i - 2) * 0.09;
      // Along the hero camera's line of sight (azimuth 35°): presets (x, y) = t·(−sin 35°, cos 35°),
      // which is glTF (x, z) = (−0.574 t, −0.819 t).
      return { name: `Cube ${i + 1}`, rgb: paletteRgb(c), center: [-0.574 * t, 0.02, -0.819 * t], size: [0.04, 0.04, 0.04] };
    }),
  );
}

/**
 * Wood boards in palette colors, so each resolves to its wood family by palette match. Long axes
 * differ (x, z, and an upright along y) so the grain direction shows (shared/materials/WOOD.md).
 */
export function woodModel(): Promise<Uint8Array> {
  return makeBoxesGlb([
    { name: 'Pine shelf', rgb: paletteRgb('wood_pine.natural'), center: [0, 0.01, 0], size: [0.24, 0.02, 0.08] },
    { name: 'Walnut rail', rgb: paletteRgb('wood_walnut.natural'), center: [0, 0.035, -0.06], size: [0.24, 0.03, 0.03] },
    { name: 'Maple block', rgb: paletteRgb('wood_maple.natural'), center: [-0.08, 0.045, 0.01], size: [0.05, 0.05, 0.05] },
    { name: 'Basswood post', rgb: paletteRgb('wood_basswood.natural'), center: [0.1, 0.1, 0.02], size: [0.025, 0.16, 0.025] },
    { name: 'Balsa stick', rgb: paletteRgb('wood_balsa.natural'), center: [0.02, 0.026, 0.02], size: [0.12, 0.012, 0.012] },
    { name: 'Birch plywood', rgb: paletteRgb('plywood_birch.natural'), center: [0, 0.003, 0.09], size: [0.2, 0.006, 0.06] },
    { name: 'MDF base', rgb: paletteRgb('mdf.natural'), center: [-0.06, 0.065, -0.03], size: [0.08, 0.01, 0.05] },
  ]);
}

/**
 * A model with about `triangles` triangles in `parts` flat grid parts (one mesh each, as Onshape
 * exports), 9 mm squares in a grid. For the too-big-for-the-GPU test: 3.48 million triangles in
 * 1,700 parts needs a 192 MB binding, over WebGPU's 128 MiB default; the GLB is about 87 MB.
 */
export function bigModel(triangles: number, parts: number): Promise<Uint8Array> {
  const doc = new Document();
  const buffer = doc.createBuffer();
  const scene = doc.createScene('Scene');
  const material = doc.createMaterial().setBaseColorFactor([0.6, 0.6, 0.62, 1]);
  const n = Math.max(1, Math.round(Math.sqrt(triangles / parts / 2))); // n × n quads per part
  const side = Math.ceil(Math.sqrt(parts));
  for (let p = 0; p < parts; p++) {
    const pos = new Float32Array((n + 1) * (n + 1) * 3);
    const nrm = new Float32Array(pos.length);
    const idx = new Uint32Array(n * n * 6);
    for (let j = 0; j <= n; j++) {
      for (let i = 0; i <= n; i++) {
        const k = (j * (n + 1) + i) * 3;
        pos[k] = (i / n) * 0.009;
        pos[k + 2] = (j / n) * 0.009;
        nrm[k + 1] = 1;
      }
    }
    let t = 0;
    for (let j = 0; j < n; j++) {
      for (let i = 0; i < n; i++) {
        const a = j * (n + 1) + i;
        idx.set([a, a + n + 1, a + 1, a + 1, a + n + 1, a + n + 2], t);
        t += 6;
      }
    }
    const prim = doc
      .createPrimitive()
      .setAttribute('POSITION', doc.createAccessor().setType('VEC3').setArray(pos).setBuffer(buffer))
      .setAttribute('NORMAL', doc.createAccessor().setType('VEC3').setArray(nrm).setBuffer(buffer))
      .setIndices(doc.createAccessor().setType('SCALAR').setArray(idx).setBuffer(buffer))
      .setMaterial(material);
    const node = doc
      .createNode(`Part ${p + 1}`)
      .setMesh(doc.createMesh().addPrimitive(prim))
      .setTranslation([(p % side) * 0.01, 0, Math.floor(p / side) * 0.01]);
    scene.addChild(node);
  }
  return new NodeIO().writeBinary(doc);
}
