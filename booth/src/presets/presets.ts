// Typed access to the shared scene presets in shared/presets/. Spec: shared/presets/PRESETS.md.
// The JSON files are bundled at build time, so reading them never touches the network.
import environmentsJson from '../../../shared/presets/environments.json';
import lookJson from '../../../shared/presets/look.json';
import outputsJson from '../../../shared/presets/outputs.json';
import viewsJson from '../../../shared/presets/views.json';
import { AgXToneMapping, NeutralToneMapping, NoToneMapping } from 'three';
import type { Rgb } from '../generated/materials';

export interface ViewPreset {
  readonly id: string;
  readonly label: string;
  readonly azimuthDeg: number;
  readonly elevationDeg: number;
  readonly focalLengthMm: number;
  readonly margin: number;
}

export interface OutputPreset {
  readonly id: string;
  readonly label: string;
  readonly width: number;
  readonly height: number;
  readonly consumers: readonly string[];
}

export interface QualityPreset {
  readonly id: string;
  readonly label: string;
  readonly samples: number;
}

/**
 * A directional light on top of the environment (a sun in Blender). `strength` is its irradiance
 * (three.js light intensity, Blender sun Strength). It shines from `azimuthDeg` relative to the
 * camera (0 = from the camera, 90 = the camera's right, 315 = 45° to its left) and
 * `elevationDeg` above the floor (PRESETS.md, Lighting).
 */
export interface KeyLightState {
  readonly enabled: boolean;
  readonly strength: number;
  readonly azimuthDeg: number;
  readonly elevationDeg: number;
}

export interface SliderRange {
  readonly min: number;
  readonly max: number;
  readonly step?: number;
}

/** The lighting sliders' ranges. The queue clamps sidecar values to the same ones. */
export interface LightingLimits {
  readonly intensityEv: SliderRange;
  readonly keyLight: { readonly strength: SliderRange; readonly elevationDeg: SliderRange };
}

export interface EnvironmentPreset {
  readonly id: string;
  readonly label: string;
  readonly hdri: string;
  readonly rotationDeg: number;
  readonly exposureEv: number;
  readonly keyLight: KeyLightState;
  /** The background a new setup starts with (default the sweep). */
  readonly background?: 'sweep' | 'transparent' | 'white';
  /** White background: how dark the ground shadow is laid over white, 0 to 1. */
  readonly shadowOpacity?: number;
  readonly backdrop: { readonly enabled: boolean; readonly rgb: Rgb; readonly roughness: number };
  readonly shadowCatcher: boolean;
}

export interface LookPreset {
  readonly toneMapping: string;
  readonly exposureEv: number;
  readonly whiteBalanceK: number;
}

export const VIEWS: readonly ViewPreset[] = viewsJson.views;
export const DEFAULT_VIEW: string = viewsJson.default;

/** Only the outputs the booth offers (consumers includes "booth"). */
export const OUTPUTS: readonly OutputPreset[] = outputsJson.outputs.filter((o) => o.consumers.includes('booth'));
export const DEFAULT_OUTPUT: string = outputsJson.default;

export const QUALITIES: readonly QualityPreset[] = outputsJson.quality;

export const ENVIRONMENTS: readonly EnvironmentPreset[] = environmentsJson.environments.map((e) => {
  const { background, shadowOpacity, ...rest } = e as typeof e & { background?: string; shadowOpacity?: number };
  return {
    ...rest,
    backdrop: { ...e.backdrop, rgb: toRgb(e.backdrop.rgb) },
    ...(background === 'white' || background === 'transparent' || background === 'sweep' ? { background } : {}),
    ...(typeof shadowOpacity === 'number' ? { shadowOpacity } : {}),
  };
});
export const DEFAULT_ENVIRONMENT: string = environmentsJson.default;
export const LIGHTING: LightingLimits = environmentsJson.lighting;

export const LOOK: LookPreset = lookJson;

/**
 * look.json toneMapping as three.js's constant. pbr_neutral (ADR 0009) is NeutralToneMapping,
 * Khronos PBR Neutral, which Blender's queue uses too.
 */
export function lookToneMapping(): typeof NeutralToneMapping | typeof AgXToneMapping | typeof NoToneMapping {
  const t = LOOK.toneMapping.toLowerCase();
  return t === 'pbr_neutral' ? NeutralToneMapping : t === 'agx' ? AgXToneMapping : NoToneMapping;
}

function toRgb(a: readonly number[]): Rgb {
  if (a.length !== 3) throw new Error(`expected an rgb triple, got ${JSON.stringify(a)}`);
  return [a[0] ?? 0, a[1] ?? 0, a[2] ?? 0];
}

function byId<T extends { readonly id: string }>(list: readonly T[], id: string, what: string): T {
  const found = list.find((x) => x.id === id);
  if (!found) throw new Error(`unknown ${what} preset "${id}"`);
  return found;
}

export const view = (id: string): ViewPreset => byId(VIEWS, id, 'view');
export const output = (id: string): OutputPreset => byId(OUTPUTS, id, 'output');
export const quality = (id: string): QualityPreset => byId(QUALITIES, id, 'quality');
export const environment = (id: string): EnvironmentPreset => byId(ENVIRONMENTS, id, 'environment');
