// Render progress and time estimates.
//
// Before a render: the live preview (PREVIEW_SCALE of the output, render/booth.ts) is path traced
// too, so its measured speed predicts the full render's. Measured in Chrome on the M5 (2026-11-29,
// RK-01, RK-02, the Skadis board and a 1M-triangle model):
//   - WebGPU: full-size samples/s = preview pixel-samples/s ÷ output pixels, within about 6%. The
//     tracer does a fixed amount of work per frame, so speed follows pixel count.
//   - WebGL: the preview is held to the display's frame rate (15 samples/s: four 2×2 tiles per
//     sample at 60 fps), so it understates the GPU. Full size ran 2.2 to 3.3 times (median 2.7)
//     faster than pixel scaling predicts; estimates are rougher (about ±30%).
// During a render: the speed over the last ~10 seconds, blended with the pre-render estimate while
// there's little data. Start-up (shader compile, upload) before the first sample isn't counted.
import type { RendererKind } from './backend';

export interface Progress {
  readonly samples: number;
  readonly target: number;
  /** 0..1 for the progress bar: estimated time done ÷ total, or samples ÷ target without an estimate. */
  readonly fraction: number;
  /** Seconds left, or null until there is enough data to estimate. */
  readonly secondsLeft: number | null;
  readonly done: boolean;
}

/** Full-size speed ÷ (preview pixel speed ÷ output pixels), per renderer (see above). */
export const ESTIMATE_FACTOR: Readonly<Record<RendererKind, number>> = { webgpu: 1, webgl: 2.7 };

/** Seconds before the first sample of a render: compile and upload (about 0.25 s on WebGPU). */
export const STARTUP_SECONDS = 0.3;

/**
 * The fanless Airs slow down as they heat up: S8 measured 17% slower after about 4 minutes. Time
 * past this point is stretched by HOT_STRETCH.
 */
export const HOT_AFTER_SECONDS = 180;
export const HOT_STRETCH = 1.2;

/** Full-size samples per second predicted from the preview, or null without a measurement. */
export function predictedRate(previewPixelRate: number | null, outputPixels: number, renderer: RendererKind): number | null {
  if (!previewPixelRate || previewPixelRate <= 0 || outputPixels <= 0) return null;
  return (previewPixelRate / outputPixels) * ESTIMATE_FACTOR[renderer];
}

/** Seconds a render of `samples` would take at `rate` samples/s, with start-up and the hot-Mac stretch. */
export function secondsFor(samples: number, rate: number): number {
  let t = samples / rate;
  if (t > HOT_AFTER_SECONDS) t = HOT_AFTER_SECONDS + (t - HOT_AFTER_SECONDS) * HOT_STRETCH;
  return t + STARTUP_SECONDS;
}

/** Estimated seconds for a render of `samples`, or null until the preview has been timed. */
export function estimateRenderSeconds(samples: number, previewPixelRate: number | null, outputPixels: number, renderer: RendererKind): number | null {
  const rate = predictedRate(previewPixelRate, outputPixels, renderer);
  return rate === null ? null : secondsFor(samples, rate);
}

/** A rounded "about" for a duration, for the quality buttons: "about 25 s", "about 1.5 min". */
export function formatEstimate(sec: number | null): string {
  if (sec === null) return '';
  if (sec < 10) return 'under 10 s';
  if (sec < 60) return `about ${Math.round(sec / 5) * 5} s`;
  const min = sec / 60;
  if (min < 10) return `about ${(Math.round(min * 2) / 2).toString()} min`;
  if (min < 60) return `about ${Math.round(min)} min`;
  return `about ${(Math.round((min / 60) * 2) / 2).toString()} h`;
}

/** Recent sample speed from (time, samples) readings, over a sliding window. */
export class RateWindow {
  private readonly points: Array<readonly [number, number]> = [];

  constructor(private readonly windowMs = 10_000) {}

  /** Add a reading. Samples going down means a restart, so the window starts over. */
  add(ms: number, samples: number): void {
    const last = this.points.at(-1);
    if (last && samples < last[1]) this.points.length = 0;
    this.points.push([ms, samples]);
    while (this.points.length > 2 && ms - this.points[1]![0] >= this.windowMs) this.points.shift();
  }

  reset(): void {
    this.points.length = 0;
  }

  /** Samples per second over the window, or null with under `minMs` of data. */
  rate(minMs = 3000): number | null {
    const a = this.points[0];
    const b = this.points.at(-1);
    if (!a || !b || b[0] - a[0] < minMs || b[1] <= a[1]) return null;
    return ((b[1] - a[1]) * 1000) / (b[0] - a[0]);
  }
}

export interface ProgressInput {
  readonly samples: number;
  readonly target: number;
  /** Milliseconds since the render (re)started. */
  readonly elapsedMs: number;
  /** Milliseconds from the start to the first sample, or null while still starting up. */
  readonly firstSampleMs?: number | null;
  /** Recent speed in samples/s (RateWindow), if known. */
  readonly recentRate?: number | null;
  /** The pre-render estimate's speed in samples/s (predictedRate), if known. */
  readonly priorRate?: number | null;
}

/** Seconds of sampling after which the measured speed fully replaces the pre-render estimate. */
const TRUST_MEASURED_AFTER_S = 10;

export function progress(input: ProgressInput | number, target?: number, elapsedMs?: number): Progress {
  const p: ProgressInput = typeof input === 'number' ? { samples: input, target: target ?? 0, elapsedMs: elapsedMs ?? 0 } : input;
  const s = Math.max(0, Math.min(p.samples, p.target));
  const done = s >= p.target;
  const sampleFraction = p.target > 0 ? s / p.target : 1;
  if (done) return { samples: s, target: p.target, fraction: 1, secondsLeft: 0, done };

  // Sampling time so far, without the start-up before the first sample.
  const startup = p.firstSampleMs ?? null;
  const samplingS = startup === null ? 0 : Math.max(0, (p.elapsedMs - startup) / 1000);
  const averageRate = s >= 1 && samplingS > 0 ? s / samplingS : null;
  const measured = p.recentRate ?? averageRate;
  const prior = p.priorRate ?? null;

  let rate: number | null;
  if (measured && prior) {
    const w = Math.min(1, samplingS / TRUST_MEASURED_AFTER_S);
    rate = measured * w + prior * (1 - w);
  } else {
    rate = measured ?? prior;
  }
  if (!rate || rate <= 0) {
    // The old behavior: average since the start, when nothing better is known.
    const secondsLeft = s >= 1 && p.elapsedMs > 0 ? ((p.target - s) * p.elapsedMs) / s / 1000 : null;
    return { samples: s, target: p.target, fraction: sampleFraction, secondsLeft, done };
  }
  const secondsLeft = (p.target - s) / rate + (startup === null ? STARTUP_SECONDS : 0);
  const elapsedS = p.elapsedMs / 1000;
  const fraction = elapsedS + secondsLeft > 0 ? Math.min(1, Math.max(0, elapsedS / (elapsedS + secondsLeft))) : sampleFraction;
  return { samples: s, target: p.target, fraction, secondsLeft, done };
}

export function formatSeconds(sec: number | null): string {
  if (sec === null) return 'estimating…';
  const t = Math.ceil(sec);
  if (t < 60) return `${t} s left`;
  const m = Math.floor(t / 60);
  const s = t % 60;
  if (m < 60) return `${m} min ${s.toString().padStart(2, '0')} s left`;
  return `${Math.floor(m / 60)} h ${(m % 60).toString().padStart(2, '0')} min left`;
}
