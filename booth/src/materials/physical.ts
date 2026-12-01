// Builds three.js MeshPhysicalMaterial settings from the library's PBR values (docs/plan.md,
// Component B, "Rendering details"). materialSpec() is pure so Vitest covers it; buildMaterial()
// turns a spec into a three.js material.
import { Color, LinearSRGBColorSpace, MeshPhysicalMaterial, SRGBColorSpace } from 'three';
import type { Rgb } from '../generated/materials';
import { family, level, renderColor, type MaterialChoice } from './library';
import { roughnessFactor, tintFactor, woodSet } from './wood';

export interface MaterialFlags {
  /**
   * Brushed aluminum through anisotropy. three-gpu-pathtracer 0.0.28's WebGPU tracer honors it;
   * the WebGL fallback ignores it (S8), so the app turns it on for WebGPU only.
   */
  readonly anisotropy: boolean;
  /**
   * Clearcoat on anodized and painted metal. The WebGL fallback renders clearcoat parts solid
   * black on the first booth page after Chrome starts (three-gpu-pathtracer 0.0.28's deprecated
   * WebGLPathTracer; booth/README.md, "Renderer"), so the app turns it off under WebGL.
   */
  readonly clearcoat: boolean;
}

export const DEFAULT_FLAGS: MaterialFlags = { anisotropy: false, clearcoat: true };

/**
 * Light absorption distance for transmission families, in model units (meters after the
 * normalizer). A tinted 3 mm acrylic sheet should read clearly tinted. Look tuning in S8 may
 * change it.
 */
export const ATTENUATION_DISTANCE_M = 0.02;

/** Plain description of a MeshPhysicalMaterial. Colors are 8-bit sRGB. */
export interface MaterialSpec {
  readonly name: string;
  readonly color: Rgb;
  readonly metalness: number;
  readonly roughness: number;
  readonly clearcoat: number;
  readonly clearcoatRoughness: number;
  readonly anisotropy: number;
  readonly transmission: number;
  readonly ior: number;
  readonly thickness: number;
  readonly attenuationColor: Rgb;
  readonly attenuationDistance: number;
  readonly sheen: number;
  readonly sheenRoughness: number;
  readonly sheenColor: Rgb;
  readonly emissive: Rgb;
  readonly emissiveIntensity: number;
  /**
   * Manifest texture id for wood families (shared/materials/WOOD.md), else null. buildMaterial
   * uses the maps when the build embeds them, and the flat `color` when it doesn't.
   */
  readonly texture: string | null;
}

const WHITE: Rgb = [255, 255, 255];
const BLACK: Rgb = [0, 0, 0];

/**
 * @param choice   the resolved (or overridden) family, tint, and level
 * @param partColor the part's own 8-bit sRGB color, used by partColor families and fallbacks
 */
export function materialSpec(choice: MaterialChoice, partColor: Rgb, flags: MaterialFlags = DEFAULT_FLAGS): MaterialSpec {
  const fam = family(choice.family);
  if (!fam) throw new Error(`unknown material family "${choice.family}"`);
  const pbr = fam.pbr;
  const tintColor = renderColor(choice, partColor);
  const transmissive = pbr.transmission > 0;
  const lv = level(fam, choice.level);
  const emissive = lv !== undefined;

  return {
    name: [choice.family, choice.tint, choice.level].filter((x) => x !== null).join('.'),
    // Transmission families get a white surface; the tint goes into the volume as attenuation, so
    // thick parts look darker than thin ones, as real tinted plastic does.
    color: transmissive ? WHITE : tintColor,
    metalness: pbr.metalness,
    roughness: pbr.roughness,
    clearcoat: flags.clearcoat ? pbr.clearcoat : 0,
    clearcoatRoughness: flags.clearcoat ? pbr.clearcoatRoughness : 0,
    anisotropy: flags.anisotropy ? pbr.anisotropy : 0,
    transmission: pbr.transmission,
    ior: pbr.ior,
    thickness: transmissive ? ATTENUATION_DISTANCE_M : 0,
    attenuationColor: transmissive ? tintColor : WHITE,
    attenuationDistance: transmissive ? ATTENUATION_DISTANCE_M : Infinity,
    sheen: pbr.sheen,
    sheenRoughness: pbr.sheenRoughness,
    sheenColor: pbr.sheen > 0 ? tintColor : BLACK,
    emissive: emissive ? tintColor : BLACK,
    emissiveIntensity: emissive ? lv.emissiveStrength : 0,
    texture: fam.texture,
  };
}

function srgb(rgb: Rgb): Color {
  return new Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, SRGBColorSpace);
}

export function buildMaterial(spec: MaterialSpec): MeshPhysicalMaterial {
  const m = new MeshPhysicalMaterial({
    name: spec.name,
    color: srgb(spec.color),
    metalness: spec.metalness,
    roughness: spec.roughness,
    clearcoat: spec.clearcoat,
    clearcoatRoughness: spec.clearcoatRoughness,
    anisotropy: spec.anisotropy,
    transmission: spec.transmission,
    ior: spec.ior,
    thickness: spec.thickness,
    attenuationColor: srgb(spec.attenuationColor),
    attenuationDistance: spec.attenuationDistance,
    sheen: spec.sheen,
    sheenRoughness: spec.sheenRoughness,
    sheenColor: srgb(spec.sheenColor),
    emissive: srgb(spec.emissive),
    emissiveIntensity: spec.emissiveIntensity,
  });
  applyWood(m, spec);
  return m;
}

/**
 * Wood maps (shared/materials/WOOD.md, "Color"). Tint "family" multiplies the map by the factor
 * that turns its mean into the family tint; tint "none" uses the map as is (white base color).
 * Roughness is scaled so the map's mean is the family's roughness. Without embedded maps the
 * material keeps its flat tint.
 */
function applyWood(m: MeshPhysicalMaterial, spec: MaterialSpec): void {
  const set = woodSet(spec.texture);
  if (!set) return;
  m.map = set.color;
  if (set.meta.tint === 'family') {
    const f = tintFactor(set.meanLinear, spec.color);
    m.color.setRGB(f[0], f[1], f[2], LinearSRGBColorSpace);
  } else {
    m.color.setRGB(1, 1, 1, LinearSRGBColorSpace);
  }
  m.roughnessMap = set.roughness;
  m.roughness = roughnessFactor(set.meanRoughness, spec.roughness);
  if (set.normal) m.normalMap = set.normal;
}
