// Measurement math. Pure (no DOM, no three.js) so Vitest covers it.

export const MILESTONES = [64, 256, 1024] as const;

export interface SamplePoint {
  /** Milliseconds since the render started. */
  t: number;
  samples: number;
}

export interface MinuteRate {
  minute: number;
  samples: number;
  samplesPerSecond: number;
}

/**
 * Tracks sample counts over time for one render. Call `add` every frame (or every poll for the
 * WebGPU tracer, which reports counts asynchronously).
 */
export class SampleTracker {
  readonly points: SamplePoint[] = [];
  readonly milestones = new Map<number, number>();
  firstSampleMs: number | null = null;

  constructor(readonly targets: readonly number[] = MILESTONES) {}

  add(t: number, samples: number): void {
    const last = this.points[this.points.length - 1];
    if (last && samples < last.samples) return; // late async reading
    this.points.push({ t, samples });
    if (this.firstSampleMs === null && samples > 0) this.firstSampleMs = t;
    for (const m of this.targets) {
      if (!this.milestones.has(m) && samples >= m) {
        this.milestones.set(m, interpolateCrossing(last, { t, samples }, m));
      }
    }
  }

  get latest(): SamplePoint {
    return this.points[this.points.length - 1] ?? { t: 0, samples: 0 };
  }

  /** Samples per second over the trailing window (default 5 s). */
  rate(windowMs = 5000): number {
    return rateOver(this.points, windowMs);
  }

  /**
   * Steady-state rate: samples per second measured from the first sample onward, which leaves
   * shader compile time out.
   */
  steadyRate(): number {
    const first = this.points.find((p) => p.samples > 0);
    const last = this.latest;
    if (!first || last.t <= first.t) return 0;
    return ((last.samples - first.samples) / (last.t - first.t)) * 1000;
  }

  perMinute(): MinuteRate[] {
    return perMinuteRates(this.points);
  }
}

function interpolateCrossing(a: SamplePoint | undefined, b: SamplePoint, target: number): number {
  if (!a || b.samples === a.samples) return b.t;
  const f = (target - a.samples) / (b.samples - a.samples);
  return a.t + Math.min(Math.max(f, 0), 1) * (b.t - a.t);
}

/** Linear interpolation of the sample count at time t. */
export function samplesAt(points: readonly SamplePoint[], t: number): number {
  if (points.length === 0) return 0;
  const first = points[0]!;
  if (t <= first.t) return first.samples;
  for (let i = 1; i < points.length; i++) {
    const b = points[i]!;
    if (b.t >= t) {
      const a = points[i - 1]!;
      const f = b.t === a.t ? 1 : (t - a.t) / (b.t - a.t);
      return a.samples + f * (b.samples - a.samples);
    }
  }
  return points[points.length - 1]!.samples;
}

export function rateOver(points: readonly SamplePoint[], windowMs: number): number {
  const last = points[points.length - 1];
  if (!last || points.length < 2) return 0;
  const start = Math.max(points[0]!.t, last.t - windowMs);
  const dt = last.t - start;
  if (dt <= 0) return 0;
  return ((last.samples - samplesAt(points, start)) / dt) * 1000;
}

/** Samples per second within each whole minute of the run (for the thermal throttling log). */
export function perMinuteRates(points: readonly SamplePoint[]): MinuteRate[] {
  const last = points[points.length - 1];
  if (!last) return [];
  const out: MinuteRate[] = [];
  for (let m = 0; (m + 1) * 60_000 <= last.t; m++) {
    const s = samplesAt(points, (m + 1) * 60_000) - samplesAt(points, m * 60_000);
    out.push({ minute: m + 1, samples: s, samplesPerSecond: s / 60 });
  }
  return out;
}

/** Percentile with linear interpolation, p in [0, 100]. */
export function percentile(values: readonly number[], p: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const idx = (p / 100) * (sorted.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  const a = sorted[lo]!;
  const b = sorted[hi]!;
  return a + (b - a) * (idx - lo);
}

/** Drop-off from the first full minute to the last, as a fraction (0.2 = 20% slower). */
export function throttleDrop(rates: readonly MinuteRate[]): number | null {
  const first = rates[0];
  const last = rates[rates.length - 1];
  if (!first || !last || rates.length < 2 || first.samplesPerSecond === 0) return null;
  return 1 - last.samplesPerSecond / first.samplesPerSecond;
}

// ---------------------------------------------------------------------------------------------
// Image statistics used by the feature checks.

/** Rec. 709 luma on 8-bit values. */
function luma(d: ArrayLike<number>, i: number): number {
  return 0.2126 * (d[i] ?? 0) + 0.7152 * (d[i + 1] ?? 0) + 0.0722 * (d[i + 2] ?? 0);
}

/**
 * Counts "fireflies": pixels much brighter than every one of their 8 neighbors. That is the
 * sparkle small emitters leave in a path tracer. RGBA 8-bit input.
 */
export function countFireflies(
  rgba: ArrayLike<number>,
  width: number,
  height: number,
  ratio = 2.5,
  minLuma = 60,
): number {
  let count = 0;
  for (let y = 1; y < height - 1; y++) {
    for (let x = 1; x < width - 1; x++) {
      const i = (y * width + x) * 4;
      const l = luma(rgba, i);
      if (l < minLuma) continue;
      let maxN = 0;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          if (dx === 0 && dy === 0) continue;
          maxN = Math.max(maxN, luma(rgba, ((y + dy) * width + x + dx) * 4));
        }
      }
      if (l > ratio * Math.max(maxN, 1)) count++;
    }
  }
  return count;
}

/** Mean absolute difference over RGB, 0–255 scale. */
export function meanAbsDiff(a: ArrayLike<number>, b: ArrayLike<number>): number {
  if (a.length !== b.length) throw new Error('size mismatch');
  let sum = 0;
  let n = 0;
  for (let i = 0; i < a.length; i += 4) {
    for (let c = 0; c < 3; c++) {
      sum += Math.abs((a[i + c] ?? 0) - (b[i + c] ?? 0));
      n++;
    }
  }
  return n === 0 ? 0 : sum / n;
}

/** Fraction of pixels whose alpha is below 255. */
export function transparentFraction(rgba: ArrayLike<number>): number {
  let t = 0;
  const n = rgba.length / 4;
  for (let i = 3; i < rgba.length; i += 4) if ((rgba[i] ?? 255) < 255) t++;
  return n === 0 ? 0 : t / n;
}

/**
 * Verdict for an A/B feature check. `featureDiff` compares feature on vs off; `noiseDiff`
 * compares two renders with the feature off, which is the noise floor.
 */
export function featureVerdict(featureDiff: number, noiseDiff: number): 'honored' | 'ignored' {
  return featureDiff > Math.max(noiseDiff * 1.5, 0.25) ? 'honored' : 'ignored';
}
