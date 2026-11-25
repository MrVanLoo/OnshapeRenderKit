// Pure helpers over shared/materials/materials.json. No three.js here so Vitest can run it in Node.

export type Rgb = readonly [number, number, number];

export interface PbrJson {
  metalness: number;
  roughness: number;
  clearcoat: number;
  clearcoatRoughness: number;
  anisotropy: number;
  transmission: number;
  ior: number;
  sheen?: number;
  sheenRoughness?: number;
}

export interface TintJson {
  id: string;
  label: string;
  rgb: number[];
}

export interface LevelJson {
  id: string;
  label: string;
  emissiveStrength: number;
}

export interface FamilyJson {
  id: string;
  label: string;
  pbr: PbrJson;
  texture: string | null;
  tints?: TintJson[];
  tintSet?: string;
  tintMode?: string;
  levels?: { enumName: string; items: LevelJson[] };
}

export interface MaterialsJson {
  tintSets: Record<string, { tints: TintJson[] }>;
  families: FamilyJson[];
}

export interface Swatch {
  key: string;
  family: string;
  tint: string;
  level: string | null;
  /** Nominal tint color, 8-bit sRGB. */
  rgb: Rgb;
  pbr: Required<PbrJson>;
  emissiveStrength: number;
  texture: string | null;
}

/** Stand-in color for families that take the part's own color (plastic_satin). */
export const PART_COLOR_STANDIN: Rgb = [150, 154, 160];

function toRgb(v: number[]): Rgb {
  const [r = 0, g = 0, b = 0] = v;
  return [r, g, b];
}

function fullPbr(p: PbrJson): Required<PbrJson> {
  return { sheen: 0, sheenRoughness: 0, ...p };
}

/** One swatch per family × tint (× level for Light), in library order. */
export function expandSwatches(lib: MaterialsJson): Swatch[] {
  const out: Swatch[] = [];
  for (const fam of lib.families) {
    let tints: TintJson[];
    if (fam.tintSet) {
      const set = lib.tintSets[fam.tintSet];
      if (!set) throw new Error(`unknown tint set ${fam.tintSet}`);
      tints = set.tints;
    } else if (fam.tints && fam.tints.length > 0) {
      tints = fam.tints;
    } else {
      tints = [{ id: 'part_color', label: 'Part color', rgb: [...PART_COLOR_STANDIN] }];
    }
    const levels: (LevelJson | null)[] = fam.levels ? fam.levels.items : [null];
    for (const tint of tints) {
      for (const level of levels) {
        out.push({
          key: level ? `${fam.id}.${tint.id}.${level.id}` : `${fam.id}.${tint.id}`,
          family: fam.id,
          tint: tint.id,
          level: level ? level.id : null,
          rgb: toRgb(tint.rgb),
          pbr: fullPbr(fam.pbr),
          emissiveStrength: level ? level.emissiveStrength : 0,
          texture: fam.texture,
        });
      }
    }
  }
  return out;
}

export interface GridSlot {
  x: number;
  y: number;
}

/** Centered square-ish grid in the XY plane (Z up), `pitch` meters apart. */
export function gridLayout(count: number, pitch: number, columns?: number): GridSlot[] {
  const cols = columns ?? Math.ceil(Math.sqrt(count));
  const rows = Math.ceil(count / cols);
  const slots: GridSlot[] = [];
  for (let i = 0; i < count; i++) {
    const c = i % cols;
    const r = Math.floor(i / cols);
    slots.push({
      x: (c - (cols - 1) / 2) * pitch,
      // first row at the back (+Y), so library order reads top to bottom from the Front view
      y: ((rows - 1) / 2 - r) * pitch,
    });
  }
  return slots;
}
