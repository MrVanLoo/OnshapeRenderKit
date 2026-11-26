// Material resolver. Spec: shared/resolver/RESOLVER.md. Must pass shared/resolver/vectors/.
import {
  LIBRARY,
  type ColorEncoding,
  type CotsColor,
  type Family,
  type MaterialLibrary,
  type PaletteEntry,
  type Rgb,
} from '../generated/materials';

export type Step = 'render_tag' | 'palette' | 'material_alias' | 'cots_color' | 'fallback';

export interface RenderTag {
  readonly family: string;
  readonly tint?: string | null;
  readonly level?: string | null;
}

export interface ResolverInput {
  /** glTF pbrMetallicRoughness.baseColorFactor, linear. Missing means [1, 1, 1, 1]. */
  readonly baseColorFactor?: readonly number[] | null;
  /** Queue only. The booth always leaves this out. */
  readonly renderTag?: RenderTag | null;
  /** Queue only. The booth always leaves this out. */
  readonly onshapeMaterial?: string | null;
}

export interface Resolution {
  readonly family: string;
  readonly tint: string | null;
  readonly level: string | null;
  readonly step: Step;
  readonly paletteKey: string | null;
  readonly rgb: Rgb;
  readonly alpha: number;
  readonly notes: readonly string[];
}

export function linearToSrgb8(value: number): number {
  const l = Math.min(1, Math.max(0, value));
  const s = l <= 0.0031308 ? 12.92 * l : 1.055 * Math.pow(l, 1 / 2.4) - 0.055;
  return Math.min(255, Math.max(0, Math.floor(s * 255 + 0.5)));
}

export function toSrgb8(linear: readonly number[]): Rgb {
  return [linearToSrgb8(linear[0] ?? 0), linearToSrgb8(linear[1] ?? 0), linearToSrgb8(linear[2] ?? 0)];
}

export const COLOR_ENCODINGS: readonly ColorEncoding[] = ['linear', 'srgb-in-linear'];

/** A float that is already sRGB / 255: clamp, scale, round half up. No curve. */
export function unitTo8bit(value: number): number {
  return Math.min(255, Math.max(0, Math.floor(Math.min(1, Math.max(0, value)) * 255 + 0.5)));
}

/**
 * The part's 8-bit sRGB color from baseColorFactor, read per paletteRules.colorEncoding.
 * 'linear' follows the glTF spec (linear floats, converted). 'srgb-in-linear' reads the floats as
 * 8-bit sRGB / 255, which is what Onshape may write (docs/spikes/S1.md, Skadis board).
 */
export function partColor(baseColorFactor: readonly number[], encoding: ColorEncoding): Rgb {
  if (encoding === 'linear') return toSrgb8(baseColorFactor);
  if (encoding === 'srgb-in-linear') {
    return [unitTo8bit(baseColorFactor[0] ?? 0), unitTo8bit(baseColorFactor[1] ?? 0), unitTo8bit(baseColorFactor[2] ?? 0)];
  }
  throw new Error(`unknown colorEncoding ${String(encoding)}, expected one of ${COLOR_ENCODINGS.join(', ')}`);
}

/**
 * Inverse of partColor for one channel: the baseColorFactor float an export carries for 8-bit
 * `value`. Defaults to the library's encoding, so test inputs follow paletteRules.colorEncoding.
 */
export function srgb8ToFactor(value: number, encoding: ColorEncoding = LIBRARY.paletteRules.colorEncoding): number {
  if (encoding === 'srgb-in-linear') return value / 255;
  if (encoding === 'linear') {
    const s = value / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  }
  throw new Error(`unknown colorEncoding ${String(encoding)}, expected one of ${COLOR_ENCODINGS.join(', ')}`);
}

export function isTransparent(alpha: number): boolean {
  return Math.floor(alpha * 255 + 0.5) < 255;
}

export function dist(a: Rgb, b: Rgb): number {
  return Math.max(Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1]), Math.abs(a[2] - b[2]));
}

export type LibraryOverrides = Partial<Pick<MaterialLibrary, 'onshapeMaterialAliases' | 'knownCotsColors'>>;

const OVERRIDABLE = new Set(['onshapeMaterialAliases', 'knownCotsColors']);

export class Resolver {
  private readonly families: ReadonlyMap<string, Family>;
  private readonly tolerance: number;
  readonly colorEncoding: ColorEncoding;

  constructor(
    private readonly lib: MaterialLibrary = LIBRARY,
    colorEncoding?: ColorEncoding,
  ) {
    this.families = new Map(lib.families.map((f) => [f.id, f]));
    this.tolerance = lib.paletteRules.matchTolerance;
    this.colorEncoding = colorEncoding ?? lib.paletteRules.colorEncoding;
    if (!COLOR_ENCODINGS.includes(this.colorEncoding)) {
      throw new Error(`unknown colorEncoding ${String(this.colorEncoding)}, expected one of ${COLOR_ENCODINGS.join(', ')}`);
    }
  }

  /** The part's 8-bit sRGB color, read with this resolver's colorEncoding. */
  partColor(baseColorFactor: readonly number[]): Rgb {
    return partColor(baseColorFactor, this.colorEncoding);
  }

  static withOverrides(overrides: Readonly<Record<string, unknown>>, colorEncoding?: ColorEncoding): Resolver {
    const bad = Object.keys(overrides).filter((k) => !OVERRIDABLE.has(k));
    if (bad.length > 0) {
      throw new Error(`libraryOverrides may only hold onshapeMaterialAliases and knownCotsColors, got ${bad.join(', ')}`);
    }
    return new Resolver({ ...LIBRARY, ...(overrides as LibraryOverrides) }, colorEncoding);
  }

  private onlyTint(fam: Family): string | null {
    return fam.tints.length === 1 ? (fam.tints[0]?.id ?? null) : null;
  }

  private paletteEntry(family: string, tint: string, level: string | null): PaletteEntry | undefined {
    return this.lib.palette.find((p) => p.family === family && p.tint === tint && p.level === level);
  }

  private closest<T extends { readonly rgb: Rgb }>(part: Rgb, entries: readonly T[]): T | null {
    let best: T | null = null;
    let bestD = this.tolerance + 1;
    for (const e of entries) {
      const d = dist(part, e.rgb);
      if (d < bestD) {
        best = e;
        bestD = d;
      }
    }
    return best;
  }

  private fromTag(tag: RenderTag, part: Rgb, alpha: number): Resolution | null {
    const fam = this.families.get(tag.family);
    if (!fam) return null;
    if (fam.tintMode === 'partColor') {
      return { family: fam.id, tint: null, level: null, step: 'render_tag', paletteKey: null, rgb: part, alpha, notes: [] };
    }
    const tintId = tag.tint ?? this.onlyTint(fam);
    const tint = fam.tints.find((t) => t.id === tintId);
    if (!tint) return null;
    let level: string | null = null;
    if (fam.levels) {
      const lv = fam.levels.find((l) => l.id === tag.level);
      if (!lv) return null;
      level = lv.id;
    }
    const entry = this.paletteEntry(fam.id, tint.id, level);
    return {
      family: fam.id,
      tint: tint.id,
      level,
      step: 'render_tag',
      paletteKey: entry?.key ?? null,
      rgb: tint.rgb,
      alpha,
      notes: [],
    };
  }

  resolve(input: ResolverInput): Resolution {
    const bcf = input.baseColorFactor ?? [1, 1, 1, 1];
    const part = this.partColor(bcf);
    const alpha = bcf[3] ?? 1;
    const notes: string[] = [];

    if (input.renderTag) {
      const r = this.fromTag(input.renderTag, part, alpha);
      if (r) return r;
      notes.push('invalid render tag');
    }

    const entry = this.closest(part, this.lib.palette);
    if (entry) {
      return {
        family: entry.family,
        tint: entry.tint,
        level: entry.level,
        step: 'palette',
        paletteKey: entry.key,
        rgb: entry.nominal,
        alpha,
        notes,
      };
    }

    if (input.onshapeMaterial != null) {
      const fid = this.lib.onshapeMaterialAliases[input.onshapeMaterial];
      const fam = fid === undefined ? undefined : this.families.get(fid);
      if (fam) {
        return { family: fam.id, tint: this.onlyTint(fam), level: null, step: 'material_alias', paletteKey: null, rgb: part, alpha, notes };
      }
    }

    const cots: CotsColor | null = this.closest(part, this.lib.knownCotsColors);
    const cotsFam = cots ? this.families.get(cots.family) : undefined;
    if (cots && cotsFam) {
      return {
        family: cotsFam.id,
        tint: cots.tint ?? this.onlyTint(cotsFam),
        level: null,
        step: 'cots_color',
        paletteKey: null,
        rgb: part,
        alpha,
        notes,
      };
    }

    const fb = this.lib.fallback;
    const family = isTransparent(alpha) ? fb.transparentFamily : fb.family;
    return { family, tint: null, level: null, step: 'fallback', paletteKey: null, rgb: part, alpha, notes };
  }
}

let defaultResolver: Resolver | null = null;

/** Resolve one primitive against the committed library, with its paletteRules.colorEncoding. */
export function resolve(input: ResolverInput): Resolution {
  defaultResolver ??= new Resolver();
  return defaultResolver.resolve(input);
}
