// Render progress: samples done, fraction, and time left from the measured sample rate.

export interface Progress {
  readonly samples: number;
  readonly target: number;
  readonly fraction: number;
  /** Seconds left, or null until there is enough data to estimate. */
  readonly secondsLeft: number | null;
  readonly done: boolean;
}

/**
 * @param samples   samples finished so far (can be fractional while tiles fill in)
 * @param target    the quality preset's sample count
 * @param elapsedMs time since sampling started
 */
export function progress(samples: number, target: number, elapsedMs: number): Progress {
  const s = Math.max(0, Math.min(samples, target));
  const done = s >= target;
  let secondsLeft: number | null = null;
  if (done) secondsLeft = 0;
  else if (s >= 1 && elapsedMs > 0) secondsLeft = ((target - s) * elapsedMs) / s / 1000;
  return { samples: s, target, fraction: target > 0 ? s / target : 1, secondsLeft, done };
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
