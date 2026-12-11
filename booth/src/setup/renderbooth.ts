// .renderbooth.json: a student's saved setup (docs/plan.md, Component B, "Save the setup").
// After a design change the student re-exports the GLB, loads it with this file, and the booth
// reapplies everything by part key.
import { DEFAULT_ENVIRONMENT, DEFAULT_OUTPUT, DEFAULT_VIEW, ENVIRONMENTS, OUTPUTS, QUALITIES, VIEWS, view, type KeyLightState } from '../presets/presets';
import { resolveLighting } from '../scene/lighting';
import type { Rgb } from '../generated/materials';
import { normalizeChoice, rgbHex, type MaterialChoice } from '../materials/library';
import type { Overrides, PartInfo } from '../model/parts';
import { DEFAULT_DOF, F_STOPS, type DofState } from '../framing/focus';
import { isClearBackground, type BackgroundMode } from '../render/transparent';
import { isUpAxis, type UpAxis } from '../glb/up-axis';

export const FORMAT = 'renderbooth';
/**
 * 2 added `model` (`upAxis`). The booth reads 1 and 2; a version 1 file means upAxis "auto".
 * The render queue reads both (render-queue/src/renderq/models.py, Sidecar).
 */
export const SCHEMA_VERSION = 2;
const READS_VERSIONS: readonly unknown[] = [1, 2];

/**
 * The name the booth gives a saved setup file. With a model loaded it is the GLB's own name
 * (`Rivera-Gearbox.glb` → `Rivera-Gearbox.renderbooth.json`), so the render queue pairs the two
 * without the student renaming anything. With no model loaded it falls back to a dated name.
 */
export function setupFileName(glbName: string | null, stamp: string): string {
  const stem = glbName?.replace(/\.(glb|gltf)$/i, '').trim();
  return stem ? `${stem}.renderbooth.json` : `setup-${stamp}.renderbooth.json`;
}

export interface CameraState {
  readonly view: string;
  readonly azimuthDeg: number;
  readonly elevationDeg: number;
  readonly focalLengthMm: number;
  readonly margin: number;
  /** Depth of field. Off by default; the booth focuses where the student clicks. */
  readonly dof: DofState;
}

export interface EnvironmentState {
  readonly id: string;
  readonly rotationDeg: number;
  /**
   * Environment light in stops, on top of the preset's exposure. Files saved before it existed
   * read as 0. Older booths ignore it, so the schema version stays 2.
   */
  readonly intensityEv: number;
  /** The key light. Files saved before it existed get the environment preset's. */
  readonly keyLight: KeyLightState;
  readonly backdrop: { readonly enabled: boolean; readonly rgb: Rgb };
  /** Sweep mode: a ground plane that catches shadows when the backdrop is off (preset default). */
  readonly shadowCatcher: boolean;
  /**
   * Transparent mode: "Keep the ground shadow", kept as a semi-transparent black
   * (src/render/transparent.ts). On by default. Files saved before this field existed used
   * shadowCatcher for it; parse() reads them with groundShadow = shadowCatcher ?? true.
   */
  readonly groundShadow: boolean;
  /**
   * "sweep": the PNG shows the sweep or the environment behind the model (the default).
   * "transparent": the PNG's background is see-through (groundShadow decides the shadow).
   */
  readonly background: BackgroundMode;
}

export interface OutputState {
  readonly id: string;
  readonly quality: string;
}

/** How the GLB is placed. `upAxis`: which GLB axis points up (glb/up-axis.ts). */
export interface ModelState {
  readonly upAxis: UpAxis;
}

export const DEFAULT_MODEL: ModelState = { upAxis: 'auto' };

export interface RenderBoothFile {
  readonly format: typeof FORMAT;
  readonly schemaVersion: typeof SCHEMA_VERSION;
  readonly boothVersion: string;
  readonly savedAt: string;
  readonly overrides: Readonly<Record<string, MaterialChoice>>;
  readonly colorOverrides: Readonly<Record<string, MaterialChoice>>;
  readonly camera: CameraState;
  readonly environment: EnvironmentState;
  readonly output: OutputState;
  readonly model: ModelState;
}

export interface SceneState {
  readonly overrides: Overrides;
  readonly camera: CameraState;
  readonly environment: EnvironmentState;
  readonly output: OutputState;
  readonly model: ModelState;
}

export function defaultCamera(viewId = DEFAULT_VIEW): CameraState {
  const v = view(viewId);
  return { view: v.id, azimuthDeg: v.azimuthDeg, elevationDeg: v.elevationDeg, focalLengthMm: v.focalLengthMm, margin: v.margin, dof: DEFAULT_DOF };
}

export function defaultEnvironment(id = DEFAULT_ENVIRONMENT): EnvironmentState {
  const e = ENVIRONMENTS.find((x) => x.id === id) ?? ENVIRONMENTS[0];
  if (!e) throw new Error('no environment presets');
  return { id: e.id, rotationDeg: e.rotationDeg, intensityEv: 0, keyLight: e.keyLight, backdrop: { enabled: e.backdrop.enabled, rgb: e.backdrop.rgb }, shadowCatcher: e.shadowCatcher, groundShadow: true, background: e.background ?? 'sweep' };
}

export function defaultSceneState(): SceneState {
  return {
    overrides: { parts: {}, colors: {} },
    camera: defaultCamera(),
    environment: defaultEnvironment(),
    output: { id: DEFAULT_OUTPUT, quality: QUALITIES[0]?.id ?? 'draft' },
    model: DEFAULT_MODEL,
  };
}

export function toFile(state: SceneState, boothVersion: string, now: Date = new Date()): RenderBoothFile {
  return {
    format: FORMAT,
    schemaVersion: SCHEMA_VERSION,
    boothVersion,
    savedAt: now.toISOString(),
    overrides: sortKeys(state.overrides.parts),
    colorOverrides: sortKeys(state.overrides.colors),
    camera: state.camera,
    environment: state.environment,
    output: state.output,
    model: { upAxis: state.model.upAxis },
  };
}

export function serialize(state: SceneState, boothVersion: string, now?: Date): string {
  return `${JSON.stringify(toFile(state, boothVersion, now), null, 2)}\n`;
}

function sortKeys<T>(rec: Readonly<Record<string, T>>): Record<string, T> {
  return Object.fromEntries(Object.entries(rec).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)));
}

export interface ParseResult {
  readonly state: SceneState;
  /** Things that were dropped or replaced with defaults. Shown to the student. */
  readonly warnings: readonly string[];
}

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);
const num = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

function parseChoices(raw: unknown, what: string, warnings: string[]): Record<string, MaterialChoice> {
  const out: Record<string, MaterialChoice> = {};
  if (raw === undefined) return out;
  if (!isObj(raw)) {
    warnings.push(`${what} is not an object; ignored`);
    return out;
  }
  for (const [key, v] of Object.entries(raw)) {
    if (!isObj(v) || typeof v.family !== 'string') {
      warnings.push(`${what} "${key}" has no family; ignored`);
      continue;
    }
    const tint = typeof v.tint === 'string' ? v.tint : null;
    const level = typeof v.level === 'string' ? v.level : null;
    const c = normalizeChoice({ family: v.family, tint, level });
    if (!c) {
      warnings.push(`${what} "${key}" names an unknown material ${[v.family, tint, level].filter(Boolean).join('.')}; ignored`);
      continue;
    }
    out[key] = c;
  }
  return out;
}

function parseRgb(v: unknown): Rgb | null {
  if (!Array.isArray(v) || v.length !== 3) return null;
  if (!v.every((c) => Number.isInteger(c) && c >= 0 && c <= 255)) return null;
  return [v[0] as number, v[1] as number, v[2] as number];
}

/** A file without a background takes the environment preset's (studio_white: white). */
function parseBackground(v: unknown, warnings: string[], presetBackground: BackgroundMode): BackgroundMode {
  if (v === undefined) return presetBackground;
  if (v === 'sweep' || v === 'transparent' || v === 'white') return v;
  warnings.push(`unknown background "${String(v)}"; using the sweep`);
  return 'sweep';
}

/**
 * shadowCatcher (sweep) and groundShadow (transparent). A file without groundShadow predates it:
 * if it was saved transparent, its shadowCatcher was "Keep the ground shadow" (groundShadow =
 * shadowCatcher ?? true) and the sweep catcher goes back to the preset, as switching back to the
 * sweep did then; otherwise shadowCatcher is the sweep catcher and the ground shadow is on.
 * The render queue reads it the same way (render-queue/src/renderq/models.py, SidecarEnvironment).
 */
function parseShadows(e: Obj, background: BackgroundMode, preset: EnvironmentState): Pick<EnvironmentState, 'shadowCatcher' | 'groundShadow'> {
  const sc = typeof e.shadowCatcher === 'boolean' ? e.shadowCatcher : null;
  if (typeof e.groundShadow === 'boolean') return { shadowCatcher: sc ?? preset.shadowCatcher, groundShadow: e.groundShadow };
  if (isClearBackground(background)) return { shadowCatcher: preset.shadowCatcher, groundShadow: sc ?? true };
  return { shadowCatcher: sc ?? preset.shadowCatcher, groundShadow: true };
}

function parseDof(v: unknown, warnings: string[]): DofState {
  if (v === undefined) return DEFAULT_DOF;
  if (!isObj(v)) {
    warnings.push('depth of field settings are not an object; depth of field is off');
    return DEFAULT_DOF;
  }
  let fStop = DEFAULT_DOF.fStop;
  if (num(v.fStop) && v.fStop > 0) {
    // Snap to the nearest stop the UI offers.
    const want = v.fStop;
    fStop = F_STOPS.reduce((best, f) => (Math.abs(Math.log(f / want)) < Math.abs(Math.log(best / want)) ? f : best), DEFAULT_DOF.fStop);
  } else if (v.fStop !== undefined) warnings.push('depth of field f-stop is not a positive number; using the default');
  const focusDistanceM = num(v.focusDistanceM) && v.focusDistanceM > 0 ? v.focusDistanceM : null;
  const fp = v.focusPoint;
  const focusPoint = Array.isArray(fp) && fp.length === 3 && fp.every(num) ? ([fp[0], fp[1], fp[2]] as [number, number, number]) : null;
  return { enabled: v.enabled === true, fStop, focusDistanceM, focusPoint };
}

/** Parses and validates a .renderbooth.json text. Throws only when it isn't one at all. */
export function parse(text: string): ParseResult {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    throw new Error('This file is not valid JSON.');
  }
  // "format" is optional so sidecars written by the render queue (which omit it) still load.
  if (!isObj(raw) || (raw.format !== undefined && raw.format !== FORMAT) || raw.schemaVersion === undefined) {
    throw new Error('This is not a .renderbooth.json file.');
  }
  if (!READS_VERSIONS.includes(raw.schemaVersion)) {
    throw new Error(`This .renderbooth.json uses schema version ${String(raw.schemaVersion)}; this booth reads versions ${READS_VERSIONS.join(' and ')}.`);
  }
  const warnings: string[] = [];
  const base = defaultSceneState();

  const parts = parseChoices(raw.overrides, 'override', warnings);
  const colors: Record<string, MaterialChoice> = {};
  for (const [k, v] of Object.entries(parseChoices(raw.colorOverrides, 'color override', warnings))) {
    if (/^#[0-9a-f]{6}$/i.test(k)) colors[k.toLowerCase()] = v;
    else warnings.push(`color override key "${k}" is not a #rrggbb color; ignored`);
  }

  let camera = base.camera;
  if (isObj(raw.camera)) {
    const c = raw.camera;
    const v = typeof c.view === 'string' && VIEWS.some((x) => x.id === c.view) ? c.view : 'custom';
    if (num(c.azimuthDeg) && num(c.elevationDeg) && num(c.focalLengthMm) && c.focalLengthMm > 0 && num(c.margin)) {
      camera = { view: v, azimuthDeg: c.azimuthDeg, elevationDeg: Math.max(-89, Math.min(90, c.elevationDeg)), focalLengthMm: c.focalLengthMm, margin: c.margin, dof: parseDof(c.dof, warnings) };
    } else warnings.push('camera settings are incomplete; using the default view');
  } else if (raw.camera !== undefined) warnings.push('camera settings are not an object; using the default view');

  let environment = base.environment;
  if (isObj(raw.environment)) {
    const e = raw.environment;
    if (typeof e.id === 'string' && ENVIRONMENTS.some((x) => x.id === e.id)) {
      const preset = defaultEnvironment(e.id);
      const background = parseBackground(e.background, warnings, preset.background);
      const bd = isObj(e.backdrop) ? e.backdrop : {};
      environment = {
        id: e.id,
        rotationDeg: num(e.rotationDeg) ? e.rotationDeg : preset.rotationDeg,
        ...resolveLighting({ envId: e.id, intensityEv: e.intensityEv, keyLight: e.keyLight }),
        backdrop: {
          enabled: typeof bd.enabled === 'boolean' ? bd.enabled : preset.backdrop.enabled,
          rgb: parseRgb(bd.rgb) ?? preset.backdrop.rgb,
        },
        ...parseShadows(e, background, preset),
        background,
      };
    } else warnings.push(`unknown environment "${String(e.id)}"; using the default`);
  }

  let output = base.output;
  if (isObj(raw.output)) {
    const o = raw.output;
    const id = typeof o.id === 'string' && OUTPUTS.some((x) => x.id === o.id) ? o.id : null;
    const q = typeof o.quality === 'string' && QUALITIES.some((x) => x.id === o.quality) ? o.quality : null;
    if (!id) warnings.push(`unknown output "${String(o.id)}"; using the default`);
    if (!q) warnings.push(`unknown quality "${String(o.quality)}"; using the default`);
    output = { id: id ?? base.output.id, quality: q ?? base.output.quality };
  }

  return { state: { overrides: { parts, colors }, camera, environment, output, model: parseModel(raw.model, warnings) }, warnings };
}

/** `model` (version 2). Missing, as in every version 1 file, means upAxis "auto". */
function parseModel(v: unknown, warnings: string[]): ModelState {
  if (v === undefined) return DEFAULT_MODEL;
  if (!isObj(v)) {
    warnings.push('model settings are not an object; using the automatic up axis');
    return DEFAULT_MODEL;
  }
  const up = v.upAxis;
  if (up === undefined) return DEFAULT_MODEL;
  if (isUpAxis(up)) return { upAxis: up };
  warnings.push(`unknown up axis "${String(up)}"; using the automatic up axis`);
  return DEFAULT_MODEL;
}

export interface ReapplyReport {
  /** Part keys in the file that matched a loaded part. */
  readonly matched: readonly string[];
  /** Part keys in the file with no loaded part (renamed or, for hash keys, changed). */
  readonly unmatched: readonly string[];
  /** Color overrides that matched at least one loaded primitive. */
  readonly matchedColors: readonly string[];
  readonly unmatchedColors: readonly string[];
}

/** Which saved overrides apply to the loaded parts. All overrides are kept either way. */
export function reapplyReport(parts: readonly PartInfo[], overrides: Overrides): ReapplyReport {
  const keys = new Set(parts.map((p) => p.key));
  const colors = new Set(parts.flatMap((p) => p.primitives.map((pr) => rgbHex(pr.partColor))));
  const split = (list: string[], have: Set<string>): [string[], string[]] => [list.filter((k) => have.has(k)), list.filter((k) => !have.has(k))];
  const [matched, unmatched] = split(Object.keys(overrides.parts), keys);
  const [matchedColors, unmatchedColors] = split(Object.keys(overrides.colors), colors);
  return { matched, unmatched, matchedColors, unmatchedColors };
}
