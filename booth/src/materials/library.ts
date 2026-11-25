// Lookups over the generated material library, plus the material choice students make in the
// part list. The family, tint, and level lists are the same ones the FeatureScript uses, because
// both come from shared/materials/materials.json through codegen.
import { LIBRARY, type Family, type Level, type Rgb, type Tint } from '../generated/materials';

/** What a student picks for a part. Mirrors the resolver's family / tint / level output. */
export interface MaterialChoice {
  readonly family: string;
  readonly tint: string | null;
  readonly level: string | null;
}

const FAMILIES = new Map(LIBRARY.families.map((f) => [f.id, f]));

export const families = (): readonly Family[] => LIBRARY.families;

export function family(id: string): Family | undefined {
  return FAMILIES.get(id);
}

export function tint(fam: Family, id: string | null): Tint | undefined {
  return id === null ? undefined : fam.tints.find((t) => t.id === id);
}

export function level(fam: Family, id: string | null): Level | undefined {
  return id === null || fam.levels === null ? undefined : fam.levels.find((l) => l.id === id);
}

/**
 * Checks a choice against the library and fills in defaults: the first tint and level for
 * palette families, null for partColor families. Returns null for an unknown family or a tint
 * or level the family doesn't have.
 */
export function normalizeChoice(choice: { family: string; tint?: string | null; level?: string | null }): MaterialChoice | null {
  const fam = family(choice.family);
  if (!fam) return null;
  if (fam.tintMode === 'partColor') return { family: fam.id, tint: null, level: null };
  const t = choice.tint == null ? fam.tints[0] : tint(fam, choice.tint);
  if (!t) return null;
  let lv: string | null = null;
  if (fam.levels !== null) {
    const l = choice.level == null ? fam.levels[0] : level(fam, choice.level);
    if (!l) return null;
    lv = l.id;
  }
  return { family: fam.id, tint: t.id, level: lv };
}

/**
 * The color to render: the nominal tint color for palette families (ADR 0001: never the nudged
 * palette color), the part's own color for partColor families.
 */
export function renderColor(choice: MaterialChoice, partColor: Rgb): Rgb {
  const fam = family(choice.family);
  if (!fam || fam.tintMode === 'partColor') return partColor;
  return tint(fam, choice.tint)?.rgb ?? partColor;
}

export function choiceLabel(choice: MaterialChoice): string {
  const fam = family(choice.family);
  if (!fam) return choice.family;
  const parts = [fam.label];
  const t = tint(fam, choice.tint);
  if (t && fam.tints.length > 1) parts.push(t.label);
  const l = level(fam, choice.level);
  if (l) parts.push(l.label);
  return parts.join(', ');
}

export function sameChoice(a: MaterialChoice, b: MaterialChoice): boolean {
  return a.family === b.family && a.tint === b.tint && a.level === b.level;
}

export function rgbHex(rgb: Rgb): string {
  return `#${rgb.map((c) => c.toString(16).padStart(2, '0')).join('')}`;
}

export function hexRgb(hex: string): Rgb | null {
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex.trim());
  if (!m) return null;
  return [parseInt(m[1] ?? '0', 16), parseInt(m[2] ?? '0', 16), parseInt(m[3] ?? '0', 16)];
}
