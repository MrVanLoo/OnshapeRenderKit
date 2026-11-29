import { describe, expect, it } from 'vitest';
import {
  ESTIMATE_FACTOR,
  HOT_AFTER_SECONDS,
  HOT_STRETCH,
  RateWindow,
  STARTUP_SECONDS,
  estimateRenderSeconds,
  formatEstimate,
  predictedRate,
  progress,
  secondsFor,
} from './progress';

const FULL = 1920 * 1080;
const PREVIEW = Math.round(1920 * 0.35) * Math.round(1080 * 0.35);

describe('render-time estimates from the preview', () => {
  it('WebGPU: speed follows pixel count (the measured RK-02 case: 23.5 preview samples/s)', () => {
    const rate = predictedRate(23.5 * PREVIEW, FULL, 'webgpu');
    // measured full-size speed was 2.85 samples/s; pixel scaling gives about 2.87
    expect(rate).toBeCloseTo(2.87, 1);
    // Good (256): about 90 s, as measured (89.5 s)
    expect(estimateRenderSeconds(256, 23.5 * PREVIEW, FULL, 'webgpu')).toBeGreaterThan(85);
    expect(estimateRenderSeconds(256, 23.5 * PREVIEW, FULL, 'webgpu')).toBeLessThan(95);
  });

  it('WebGL: the frame-capped preview is scaled up by the measured factor', () => {
    expect(predictedRate(15 * PREVIEW, FULL, 'webgl')).toBeCloseTo((15 * PREVIEW * ESTIMATE_FACTOR.webgl) / FULL, 6);
    expect(ESTIMATE_FACTOR.webgl).toBeGreaterThan(2);
  });

  it('a different output size rescales the same preview measurement', () => {
    const square = predictedRate(23.5 * PREVIEW, 1600 * 1600, 'webgpu')!;
    const slide = predictedRate(23.5 * PREVIEW, FULL, 'webgpu')!;
    expect(square / slide).toBeCloseTo(FULL / (1600 * 1600), 6);
  });

  it('no estimate without a preview measurement', () => {
    expect(predictedRate(null, FULL, 'webgpu')).toBeNull();
    expect(estimateRenderSeconds(256, null, FULL, 'webgpu')).toBeNull();
    expect(formatEstimate(null)).toBe('');
  });

  it('long renders are stretched for the hot-Mac slowdown past 3 minutes', () => {
    expect(secondsFor(100, 1)).toBeCloseTo(100 + STARTUP_SECONDS, 6);
    expect(secondsFor(600, 1)).toBeCloseTo(HOT_AFTER_SECONDS + (600 - HOT_AFTER_SECONDS) * HOT_STRETCH + STARTUP_SECONDS, 6);
  });

  it('rounds for the quality buttons', () => {
    expect(formatEstimate(4)).toBe('under 10 s');
    expect(formatEstimate(23)).toBe('about 25 s');
    expect(formatEstimate(89.5)).toBe('about 1.5 min');
    expect(formatEstimate(6.2 * 60)).toBe('about 6 min');
    expect(formatEstimate(25 * 60)).toBe('about 25 min');
    expect(formatEstimate(95 * 60)).toBe('about 1.5 h');
  });
});

describe('RateWindow', () => {
  it('measures the recent speed and forgets old readings', () => {
    const w = new RateWindow(10_000);
    for (let t = 0; t <= 20_000; t += 250) w.add(t, t < 10_000 ? t / 250 : 40 + (t - 10_000) / 500);
    // the last 10 s ran at 2 samples/s (the first 10 s at 4)
    expect(w.rate()).toBeCloseTo(2, 1);
  });

  it('needs a few seconds of data, and starts over when the count drops (a restart)', () => {
    const w = new RateWindow();
    w.add(0, 0);
    w.add(1000, 3);
    expect(w.rate()).toBeNull();
    w.add(4000, 12);
    expect(w.rate()).toBeCloseTo(3, 6);
    w.add(4250, 0);
    expect(w.rate()).toBeNull();
  });
});

describe('progress during a render', () => {
  it('ignores the start-up before the first sample', () => {
    // 2 s of start-up, then 20 samples in 10 s: 2 samples/s, 236 left -> 118 s
    const p = progress({ samples: 20, target: 256, elapsedMs: 12_000, firstSampleMs: 2000 });
    expect(p.secondsLeft).toBeCloseTo(118, 0);
  });

  it('leans on the pre-render estimate early, then on the measured speed', () => {
    const early = progress({ samples: 2, target: 256, elapsedMs: 1300, firstSampleMs: 300, recentRate: null, priorRate: 2.8 });
    // 1 s of sampling: mostly the prior (2.8/s), a little of the measured average (2/s)
    expect(early.secondsLeft!).toBeGreaterThan(254 / 2.8);
    expect(early.secondsLeft!).toBeLessThan(254 / 2.7);
    const later = progress({ samples: 100, target: 256, elapsedMs: 40_300, firstSampleMs: 300, recentRate: 2.0, priorRate: 2.8 });
    expect(later.secondsLeft).toBeCloseTo(156 / 2.0, 3);
  });

  it('the bar shows estimated time done, and reaches 1 when done', () => {
    const p = progress({ samples: 128, target: 256, elapsedMs: 50_000, firstSampleMs: 0, recentRate: 128 / 50 });
    expect(p.fraction).toBeCloseTo(0.5, 2);
    expect(progress({ samples: 256, target: 256, elapsedMs: 1, firstSampleMs: 0 }).fraction).toBe(1);
  });

  it('before the first sample, a prior still gives an estimate (with start-up)', () => {
    const p = progress({ samples: 0, target: 64, elapsedMs: 100, firstSampleMs: null, priorRate: 3.2 });
    expect(p.secondsLeft).toBeCloseTo(64 / 3.2 + STARTUP_SECONDS, 6);
  });
});
