// What the student reads when the renderer fails after a model loaded. Before this, a model too big
// for the GPU loaded, showed its triangle warning, and then drew nothing: the GPU reported the
// error only to the console.

/**
 * 'gpu-error': the GPU rejected work (WebGPU validation or out-of-memory). The booth stops tracing
 * this model; loading another one tries again.
 * 'device-lost': the GPU device or WebGL context is gone. Only a reload brings it back.
 * 'build': building the path tracer's scene threw.
 */
export type FailureKind = 'gpu-error' | 'device-lost' | 'build';

export interface BoothFailure {
  readonly kind: FailureKind;
  /** The browser's own message, for the details line. */
  readonly detail: string;
}

/** Above this the advice is to re-export coarser; below it the failure is probably not size. */
export const FAILURE_SIZE_HINT = 1_000_000;

export function failureMessage(f: BoothFailure, triangles: number | null): string {
  const big = triangles !== null && triangles >= FAILURE_SIZE_HINT;
  const size = triangles !== null ? ` (${triangles.toLocaleString('en-US')} triangles)` : '';
  const advice = big
    ? ' It may be too big for this computer: re-export the GLB from Onshape at Coarse resolution and load that.'
    : ' Try loading the model again. If it keeps failing, show this message to your teacher.';
  const head =
    f.kind === 'device-lost'
      ? `The graphics processor stopped while rendering this model${size}. Reload the page before loading another model.`
      : `The booth couldn't render this model${size}.`;
  const detail = f.detail.trim().split('\n')[0]?.slice(0, 200) ?? '';
  return `${head}${advice}${detail ? ` Details: ${detail}` : ''}`;
}
