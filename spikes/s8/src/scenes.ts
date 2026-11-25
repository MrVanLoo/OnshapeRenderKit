// Synthetic test scenes. Content is built Z up in meters (shared/presets/PRESETS.md) inside a
// `content` group; the scene root turns it Y up for three.js.
import {
  Box3,
  BoxGeometry,
  BufferAttribute,
  BufferGeometry,
  Color,
  CylinderGeometry,
  Group,
  Mesh,
  MeshPhysicalMaterial,
  type MeshStandardMaterial,
  type Object3D,
  SphereGeometry,
  SRGBColorSpace,
  TorusGeometry,
  Vector3,
} from 'three';
import materialsJson from '../../../shared/materials/materials.json';
import { expandSwatches, gridLayout, type MaterialsJson, type Rgb, type Swatch } from './library';
import { planHeavy } from './heavyPlan';

export const LIB = materialsJson as unknown as MaterialsJson;
export const SWATCHES = expandSwatches(LIB);

export interface BuiltScene {
  /** Z-up content, in meters. */
  content: Group;
  stats: { meshes: number; triangles: number; materials: number };
  legend: string[];
  /** Hide this for the transparent-background check. */
  backdrop: Mesh | null;
}

export function srgb(rgb: Rgb): Color {
  return new Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, SRGBColorSpace);
}

/** MeshPhysicalMaterial from a library swatch (nominal tint color; no wood textures in S8). */
export function swatchMaterial(s: Swatch, thickness = 0.04): MeshPhysicalMaterial {
  const p = s.pbr;
  const color = srgb(s.rgb);
  const m = new MeshPhysicalMaterial({
    name: s.key,
    color,
    metalness: p.metalness,
    roughness: p.roughness,
    clearcoat: p.clearcoat,
    clearcoatRoughness: p.clearcoatRoughness,
    anisotropy: p.anisotropy,
    ior: p.ior,
    sheen: p.sheen,
    sheenRoughness: p.sheenRoughness,
    sheenColor: color,
  });
  if (p.transmission > 0) {
    m.transmission = p.transmission;
    m.thickness = thickness;
    const clear = s.tint === 'clear';
    m.color = clear ? new Color(1, 1, 1) : color;
    m.attenuationColor = clear ? new Color(1, 1, 1) : color;
    m.attenuationDistance = clear ? Infinity : 0.03;
  }
  if (s.emissiveStrength > 0) {
    m.emissive = color;
    m.emissiveIntensity = s.emissiveStrength;
  }
  return m;
}

function swatch(key: string): Swatch {
  const s = SWATCHES.find((x) => x.key === key);
  if (!s) throw new Error(`no swatch ${key}`);
  return s;
}

function countTriangles(root: Object3D): { meshes: number; triangles: number; materials: number } {
  let meshes = 0;
  let triangles = 0;
  const mats = new Set<unknown>();
  root.traverse((o) => {
    const m = o as Mesh;
    if (!m.isMesh) return;
    meshes++;
    const g = m.geometry;
    triangles += (g.index ? g.index.count : g.attributes.position!.count) / 3;
    for (const mm of Array.isArray(m.material) ? m.material : [m.material]) mats.add(mm);
  });
  return { meshes, triangles, materials: mats.size };
}

/**
 * Backdrop sweep: a floor that curves up into a back wall (Z up). Width and depth scale with
 * the model's radius.
 */
export function sweep(radius: number, rgb: Rgb, roughness: number): Mesh {
  const width = radius * 10;
  const depthFront = radius * 6;
  const back = radius * 2.5;
  const bend = radius * 1.5;
  const height = radius * 6;
  // profile in (y, z)
  const prof: [number, number][] = [[-depthFront, 0], [back - bend, 0]];
  const N = 16;
  for (let i = 1; i <= N; i++) {
    const a = (i / N) * (Math.PI / 2);
    prof.push([back - bend + Math.sin(a) * bend, bend - Math.cos(a) * bend]);
  }
  prof.push([back, height]);
  const pos: number[] = [];
  const idx: number[] = [];
  for (let i = 0; i < prof.length; i++) {
    const [y, z] = prof[i]!;
    pos.push(-width / 2, y, z, width / 2, y, z);
    if (i > 0) {
      const a = (i - 1) * 2;
      idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
    }
  }
  const g = new BufferGeometry();
  g.setAttribute('position', new BufferAttribute(new Float32Array(pos), 3));
  g.setIndex(idx);
  g.computeVertexNormals();
  const m = new Mesh(g, new MeshPhysicalMaterial({ color: srgb(rgb), roughness, metalness: 0 }));
  m.name = 'backdrop';
  return m;
}

function finish(content: Group, legend: string[], backdropRgb: Rgb, backdropRough: number, withBackdrop: boolean): BuiltScene {
  const stats = countTriangles(content);
  let backdrop: Mesh | null = null;
  if (withBackdrop) {
    const box = new Box3().setFromObject(content);
    const r = box.getSize(new Vector3()).length() / 2;
    backdrop = sweep(Math.max(r, 0.05), backdropRgb, backdropRough);
    content.add(backdrop);
  }
  return { content, stats, legend, backdrop };
}

function sphereGeometry(radius: number, w = 48, h = 32): SphereGeometry {
  const g = new SphereGeometry(radius, w, h);
  g.computeTangents(); // anisotropy needs a tangent frame
  return g;
}

// --- (a) swatch board -----------------------------------------------------------------------

export function buildSwatchBoard(backdropRgb: Rgb, backdropRough: number, withBackdrop: boolean): BuiltScene {
  const content = new Group();
  content.name = 'swatch_board';
  const geo = sphereGeometry(0.02);
  const slots = gridLayout(SWATCHES.length, 0.06, 10);
  SWATCHES.forEach((s, i) => {
    const mesh = new Mesh(geo, swatchMaterial(s));
    mesh.name = s.key;
    const slot = slots[i]!;
    mesh.position.set(slot.x, slot.y, 0.02);
    content.add(mesh);
  });
  const legend = [
    `${SWATCHES.length} spheres, Ø40 mm on a 60 mm grid, 10 per row, library order from the back-left.`,
    'Wood families show their flat nominal color (no textures in S8).',
    'plastic_satin uses a gray stand-in for the part color.',
  ];
  return finish(content, legend, backdropRgb, backdropRough, withBackdrop);
}

// --- (b) heavy --------------------------------------------------------------------------------

const HEAVY_KEYS = [
  'al_anodized.black',
  'al_anodized.red',
  'al_machined.natural',
  'steel.natural',
  'plastic_gloss.black',
  'plastic_matte.orange',
  'rubber.black',
  'metal_painted.blue',
];

function heavyMaterials(): MeshPhysicalMaterial[] {
  return HEAVY_KEYS.map((k) => {
    try {
      return swatchMaterial(swatch(k));
    } catch {
      return new MeshPhysicalMaterial({ color: 0x888888, roughness: 0.4 });
    }
  });
}

export function buildHeavy(
  triangles: number,
  meshCount: number,
  backdropRgb: Rgb,
  backdropRough: number,
  withBackdrop: boolean,
): BuiltScene {
  const plan = planHeavy(triangles, meshCount);
  const mats = heavyMaterials();
  const content = new Group();
  content.name = 'heavy';
  const n = plan.meshes.length;
  const side = Math.ceil(Math.cbrt(n));
  const cell = 0.4 / side; // the whole clump is about 0.4 m, like a robot subassembly
  plan.meshes.forEach((t, i) => {
    const r = cell * 0.32;
    const g = new TorusGeometry(r, r * 0.35, t.radial, t.tubular);
    const mesh = new Mesh(g, mats[i % mats.length]);
    mesh.name = `face_${i}`;
    const ix = i % side;
    const iy = Math.floor(i / side) % side;
    const iz = Math.floor(i / (side * side));
    mesh.position.set((ix - (side - 1) / 2) * cell, (iy - (side - 1) / 2) * cell, (iz + 0.5) * cell);
    mesh.rotation.set(i * 0.7, i * 1.3, i * 0.37);
    content.add(mesh);
  });
  const legend = [
    `${n} meshes (one per "face", like an Onshape GLB), ${plan.triangles.toLocaleString()} triangles in total.`,
    `${mats.length} shared materials.`,
  ];
  return finish(content, legend, backdropRgb, backdropRough, withBackdrop);
}

// --- (c) light test -----------------------------------------------------------------------------

export function buildLightTest(
  color: string,
  level: string,
  backdropRgb: Rgb,
  backdropRough: number,
  withBackdrop: boolean,
): BuiltScene {
  const content = new Group();
  content.name = 'light_test';
  const body = new Mesh(new BoxGeometry(0.08, 0.05, 0.03), swatchMaterial(swatch('plastic_matte.gray')));
  body.position.set(0, 0, 0.015);
  body.name = 'enclosure';
  content.add(body);
  const reflector = new Mesh(new BoxGeometry(0.06, 0.004, 0.05), swatchMaterial(swatch('plastic_matte.white')));
  reflector.position.set(0.0, 0.035, 0.025);
  reflector.name = 'white_card';
  content.add(reflector);
  const led = swatch(`light.${color}.${level}`);
  const ledMat = swatchMaterial(led);
  // 5 mm LED: a short cylinder plus a dome, standing on the enclosure
  const ledPositions: [number, number][] = [[-0.02, 0.01], [0.02, 0.01]];
  ledPositions.forEach(([x, y], i) => {
    const g = new Group();
    g.name = `led_${i}`;
    const cyl = new Mesh(new CylinderGeometry(0.0025, 0.0025, 0.004, 24), ledMat);
    cyl.rotation.x = Math.PI / 2;
    cyl.position.z = 0.002;
    const dome = new Mesh(new SphereGeometry(0.0025, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), ledMat);
    dome.rotation.x = Math.PI / 2;
    dome.position.z = 0.004;
    g.add(cyl, dome);
    g.position.set(x, y, 0.03);
    content.add(g);
  });
  const legend = [
    `Two 5 mm LEDs, ${led.key} (emissive strength ${led.emissiveStrength}), on a gray PLA box with a white card behind.`,
    'Look for sparkle (isolated bright pixels) on the card and the floor at 256 samples.',
  ];
  return finish(content, legend, backdropRgb, backdropRough, withBackdrop);
}

// --- (d) materials ------------------------------------------------------------------------------

export function buildMaterials(backdropRgb: Rgb, backdropRough: number, withBackdrop: boolean): BuiltScene {
  const content = new Group();
  content.name = 'materials';
  const geo = sphereGeometry(0.02);
  const row = (items: { label: string; mat: MeshPhysicalMaterial }[], y: number) =>
    items.forEach((it, i) => {
      const m = new Mesh(geo, it.mat);
      m.name = it.label;
      m.position.set((i - (items.length - 1) / 2) * 0.06, y, 0.02);
      content.add(m);
    });
  const brushed = (a: number) => {
    const m = swatchMaterial(swatch('al_machined.natural'));
    m.anisotropy = a;
    m.anisotropyRotation = 0;
    return m;
  };
  const coat = (key: string, on: boolean) => {
    const m = swatchMaterial(swatch(key));
    if (!on) m.clearcoat = 0;
    return m;
  };
  // Three short rows (not one long one) so the bounding-sphere framing keeps the spheres big.
  const brushedRow = [
    { label: 'brushed al, anisotropy 0', mat: brushed(0) },
    { label: 'brushed al, anisotropy 0.6 (library)', mat: brushed(0.6) },
    { label: 'brushed al, anisotropy 0.95', mat: brushed(0.95) },
  ];
  const coatRow = [
    { label: 'anodized red, clearcoat 0', mat: coat('al_anodized.red', false) },
    { label: 'anodized red, clearcoat 0.3 (library)', mat: coat('al_anodized.red', true) },
    { label: 'painted blue, clearcoat 0', mat: coat('metal_painted.blue', false) },
    { label: 'painted blue, clearcoat 0.2 (library)', mat: coat('metal_painted.blue', true) },
  ];
  const clearRow = [
    { label: 'acrylic clear', mat: swatchMaterial(swatch('acrylic.clear')) },
    { label: 'acrylic red', mat: swatchMaterial(swatch('acrylic.red')) },
    { label: 'acrylic smoke', mat: swatchMaterial(swatch('acrylic.smoke')) },
    { label: 'polycarbonate clear', mat: swatchMaterial(swatch('polycarb.clear')) },
  ];
  row(brushedRow, 0.06);
  row(coatRow, 0);
  row(clearRow, -0.06);
  // a 3 mm acrylic sheet standing in front of an orange part, to see refraction through a panel
  const sheet = new Mesh(new BoxGeometry(0.05, 0.003, 0.045), swatchMaterial(swatch('acrylic.clear'), 0.003));
  sheet.position.set(0.15, -0.03, 0.0225);
  sheet.name = 'acrylic sheet 3 mm';
  const behind = new Mesh(new BoxGeometry(0.02, 0.02, 0.035), swatchMaterial(swatch('plastic_gloss.orange')));
  behind.position.set(0.15, 0.0, 0.0175);
  behind.name = 'orange block behind sheet';
  content.add(sheet, behind);
  const legend = [
    `Back row, left to right: ${brushedRow.map((b) => b.label).join('; ')}.`,
    `Middle row: ${coatRow.map((b) => b.label).join('; ')}.`,
    `Front row: ${clearRow.map((b) => b.label).join('; ')}. On the right: a 3 mm acrylic sheet in front of an orange block.`,
    'If the three brushed spheres look identical, the renderer ignores anisotropy.',
  ];
  return finish(content, legend, backdropRgb, backdropRough, withBackdrop);
}

// --- feature A/B mini scene -------------------------------------------------------------------

export type Feature = 'anisotropy' | 'clearcoat' | 'transmission';

/** One sphere filling the frame, with the feature on or off. */
export function buildFeatureProbe(feature: Feature, on: boolean): BuiltScene {
  const content = new Group();
  let mat: MeshPhysicalMaterial;
  if (feature === 'anisotropy') {
    mat = swatchMaterial(swatch('al_machined.natural'));
    mat.anisotropy = on ? 0.95 : 0;
  } else if (feature === 'clearcoat') {
    mat = swatchMaterial(swatch('metal_painted.blue'));
    mat.roughness = 0.6;
    mat.clearcoat = on ? 1 : 0;
    mat.clearcoatRoughness = 0.05;
  } else {
    mat = swatchMaterial(swatch('acrylic.clear'));
    mat.transmission = on ? 1 : 0;
  }
  const s = new Mesh(sphereGeometry(0.02), mat);
  s.position.z = 0.02;
  content.add(s);
  // a striped floor so transmission and reflections have something to show
  const stripes = new Group();
  for (let i = -4; i <= 4; i++) {
    const b = new Mesh(new BoxGeometry(0.01, 0.2, 0.001), swatchMaterial(swatch(i % 2 ? 'plastic_matte.black' : 'plastic_matte.white')));
    b.position.set(i * 0.01, 0, -0.0005);
    stripes.add(b);
  }
  content.add(stripes);
  return finish(content, [`${feature} ${on ? 'on' : 'off'}`], [128, 128, 128], 0.8, false);
}

// --- dropped GLB --------------------------------------------------------------------------------

/** Wrap a loaded glTF scene: optionally turn Y up into Z up, then center on XY and floor at z = 0. */
export function wrapGlb(
  gltfScene: Group,
  yUp: boolean,
  backdropRgb: Rgb,
  backdropRough: number,
  withBackdrop: boolean,
): BuiltScene {
  const content = new Group();
  content.name = 'glb';
  const holder = new Group();
  if (yUp) holder.rotation.x = Math.PI / 2;
  holder.add(gltfScene);
  content.add(holder);
  content.updateMatrixWorld(true);
  const box = new Box3().setFromObject(holder);
  const c = box.getCenter(new Vector3());
  holder.position.set(-c.x, -c.y, -box.min.z);
  // glTF materials arrive as MeshStandardMaterial; the path tracers accept them as-is.
  let std = 0;
  holder.traverse((o) => {
    const m = o as Mesh;
    if (m.isMesh && (m.material as MeshStandardMaterial).isMeshStandardMaterial) std++;
  });
  return finish(content, [`Dropped GLB, ${std} meshes with standard/physical materials.`], backdropRgb, backdropRough, withBackdrop);
}
