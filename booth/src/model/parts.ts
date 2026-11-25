// The booth's part model: parts, their primitives, part keys, and how overrides layer on top of
// the resolver. Pure data, no three.js, so Vitest covers it.
import type { Rgb } from '../generated/materials';
import type { Box3Like } from '../framing/framing';
import { rgbHex, type MaterialChoice } from '../materials/library';
import type { Resolution, Step } from '../resolver/resolve';

export interface PrimitiveInfo {
  /** Index into the loaded scene's primitive list (three.js meshes), for the scene to update. */
  readonly index: number;
  readonly baseColorFactor: readonly number[];
  /** The primitive's own 8-bit sRGB color. */
  readonly partColor: Rgb;
  readonly resolution: Resolution;
  readonly triangles: number;
}

export interface PartInfo {
  readonly key: string;
  /** GLB node name, or "" when the node has none. */
  readonly name: string;
  readonly triangles: number;
  /** Bounding box in normalized model space. */
  readonly bbox: Box3Like;
  readonly primitives: readonly PrimitiveInfo[];
}

/** Overrides a student set. Keys are part keys and lowercase "#rrggbb" colors. */
export interface Overrides {
  readonly parts: Readonly<Record<string, MaterialChoice>>;
  readonly colors: Readonly<Record<string, MaterialChoice>>;
}

export const NO_OVERRIDES: Overrides = { parts: {}, colors: {} };

export type Source = Step | 'part_override' | 'color_override';

export const SOURCE_LABELS: Readonly<Record<Source, string>> = {
  render_tag: 'render tag',
  palette: 'palette match',
  material_alias: 'Onshape material',
  cots_color: 'vendor color',
  fallback: 'fallback',
  part_override: 'your override',
  color_override: 'your color override',
};

export interface Effective {
  readonly choice: MaterialChoice;
  readonly source: Source;
}

/** Bounding boxes are hashed at 0.1 mm (in meters) so float noise doesn't change keys. */
const HASH_QUANTUM = 1e-4;

/** FNV-1a, 32 bit, as 8 hex digits. */
export function fnv1a(text: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16).padStart(8, '0');
}

export function geometryHash(bbox: Box3Like, triangles: number): string {
  const q = (v: number): number => {
    const r = Math.round(v / HASH_QUANTUM);
    return r === 0 ? 0 : r; // fold -0 into 0
  };
  const coords = [...bbox.min, ...bbox.max].map(q).join(',');
  return `h:${fnv1a(`${triangles}|${coords}`)}`;
}

/**
 * A part's key in .renderbooth.json: its glTF node name as written (the render queue reads the
 * same key), or "h:" plus a hash of its bounding box and triangle count when the name is empty.
 * Name keys survive a dimension change; hash keys don't. Parts sharing a name share a key, so one
 * override covers every instance of a named part.
 */
export function partKey(name: string, bbox: Box3Like, triangles: number): string {
  return name.trim() !== '' ? name : geometryHash(bbox, triangles);
}

/** Part override, then color override, then the resolver. */
export function effectiveChoice(part: PartInfo, prim: PrimitiveInfo, overrides: Overrides): Effective {
  const byPart = overrides.parts[part.key];
  if (byPart) return { choice: byPart, source: 'part_override' };
  const byColor = overrides.colors[rgbHex(prim.partColor)];
  if (byColor) return { choice: byColor, source: 'color_override' };
  const r = prim.resolution;
  return { choice: { family: r.family, tint: r.tint, level: r.level }, source: r.step };
}

/** Distinct colors of a part, as "#rrggbb", in primitive order. */
export function partColors(part: PartInfo): string[] {
  return [...new Set(part.primitives.map((p) => rgbHex(p.partColor)))];
}

export function countTriangles(parts: readonly PartInfo[]): number {
  return parts.reduce((n, p) => n + p.triangles, 0);
}

/** The plan's warning threshold: above this, advise re-exporting at Coarse or Medium. */
export const TRIANGLE_WARNING = 2_000_000;
