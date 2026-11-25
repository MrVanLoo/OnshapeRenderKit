// Provenance written into every saved PNG as a tEXt chunk (keyword "RenderKit"), so Bill can see
// how an image was made. No file names: a GLB's file name may carry a student's name.
import { MATERIALS_SHA256 } from '../generated/materials';
import { rgbHex } from '../materials/library';
import { effectiveChoice, type Overrides, type PartInfo } from '../model/parts';
import { LOOK } from '../presets/presets';
import { asciiSafe, insertTextChunk } from '../png/png-text';
import type { SaveInfo } from '../render/booth';
import type { EnvEncoding } from '../scene/environment';
import type { CameraState, EnvironmentState, OutputState } from '../setup/renderbooth';

export const PROVENANCE_KEYWORD = 'RenderKit';

export interface ProvenanceInput {
  readonly boothVersion: string;
  readonly output: OutputState & { readonly width: number; readonly height: number };
  readonly samples: number;
  readonly targetSamples: number;
  readonly camera: CameraState;
  /** hdri: embedded map or neutral fallback; encoding: how the map was embedded (Ultra HDR or .hdr). */
  readonly environment: EnvironmentState & { readonly hdri: 'hdri' | 'fallback'; readonly encoding: EnvEncoding };
  /** Background mode and how the transparent ground shadow was made, from the booth at save time. */
  readonly render?: SaveInfo;
  readonly parts: readonly PartInfo[];
  readonly overrides: Overrides;
  readonly normalizer: string;
}

export function provenance(p: ProvenanceInput, now: Date = new Date()): Record<string, unknown> {
  return {
    tool: 'Render Kit booth',
    boothVersion: p.boothVersion,
    materialsSha256: MATERIALS_SHA256,
    renderedAt: now.toISOString(),
    output: p.output,
    samples: Math.floor(p.samples),
    targetSamples: p.targetSamples,
    camera: p.camera,
    environment: p.environment,
    ...(p.render
      ? {
          background: {
            mode: p.render.background,
            groundShadow: p.render.groundShadow,
            ...(p.render.composite
              ? { shadowPixels: p.render.composite.shadowPixels, floorRatio: p.render.composite.floorRatio, litLevel: p.render.composite.litLevel, filterRadius: p.render.composite.filterRadius }
              : {}),
          },
        }
      : {}),
    look: LOOK,
    normalizer: p.normalizer,
    parts: p.parts.map((part) => ({
      key: part.key,
      name: part.name,
      triangles: part.triangles,
      primitives: part.primitives.map((prim) => {
        const eff = effectiveChoice(part, prim, p.overrides);
        return {
          color: rgbHex(prim.partColor),
          alpha: prim.resolution.alpha,
          resolver: { step: prim.resolution.step, family: prim.resolution.family, tint: prim.resolution.tint, level: prim.resolution.level },
          rendered: { ...eff.choice, source: eff.source },
        };
      }),
    })),
  };
}

export async function stampPng(blob: Blob, meta: Record<string, unknown>): Promise<Blob> {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const out = insertTextChunk(bytes, PROVENANCE_KEYWORD, asciiSafe(JSON.stringify(meta)));
  return new Blob([out as Uint8Array<ArrayBuffer>], { type: 'image/png' });
}
