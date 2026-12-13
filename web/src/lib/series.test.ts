import { describe, expect, it } from 'vitest';
import { fixtureImages, fixtureTimeline } from './fixture';
import { latencyBins, outcomeBins, outcomeOf, percentile, runDuration, sampleAt, sampleToStats } from './series';
import type { ImageRow } from './types';

const row = (o: Partial<ImageRow>): ImageRow => ({ image_id: 'x', status: 'DONE', reason_code: '', worker_capacity: '', worker_arch: '', ...o });

describe('percentile', () => {
  it('interpolates between ranks', () => {
    expect(percentile([10, 20, 30, 40], 50)).toBe(25);
    expect(percentile([10, 20, 30, 40], 0)).toBe(10);
    expect(percentile([10, 20, 30, 40], 100)).toBe(40);
    expect(percentile([5], 95)).toBe(5);
  });
  it('is NaN for no data and does not mutate its input', () => {
    expect(percentile([], 50)).toBeNaN();
    const a = [3, 1, 2];
    percentile(a, 50);
    expect(a).toEqual([3, 1, 2]);
  });
});

describe('latencyBins', () => {
  it('groups DONE images by the minute they finished', () => {
    const bins = latencyBins([
      row({ t_done: 10_000, end_to_end_ms: 1000 }),
      row({ t_done: 20_000, end_to_end_ms: 3000 }),
      row({ t_done: 70_000, end_to_end_ms: 500 }),
      row({ t_done: 71_000, status: 'REJECTED', end_to_end_ms: 99999 }),
    ]);
    expect(bins).toEqual([
      { t: 60_000, p50: 2000, p95: 2900, n: 2 },
      { t: 120_000, p50: 500, p95: 500, n: 1 },
    ]);
  });
  it('runs on the fixture and yields a p95 that is >= p50 in every bin', () => {
    const bins = latencyBins(fixtureImages);
    expect(bins.length).toBeGreaterThan(2);
    for (const b of bins) expect(b.p95).toBeGreaterThanOrEqual(b.p50);
  });
});

describe('outcomeBins', () => {
  it('counts per 10 s bin, keeps empty bins and maps statuses', () => {
    const bins = outcomeBins([row({ t_done: 1000 }), row({ t_done: 9000, status: 'REJECTED' }), row({ t_done: 31_000, status: 'FAILED' })], 10_000);
    expect(bins.map((b) => [b.t, b.done, b.rejected, b.error])).toEqual([
      [0, 1, 1, 0],
      [10_000, 0, 0, 0],
      [20_000, 0, 0, 0],
      [30_000, 0, 0, 1],
    ]);
  });
  it('extends to the run duration so the axis is continuous', () => {
    expect(outcomeBins([row({ t_done: 1000 })], 10_000, 45_000)).toHaveLength(5);
  });
  it('totals match the number of finished images in the fixture', () => {
    const bins = outcomeBins(fixtureImages, 10_000, runDuration(fixtureTimeline));
    const total = bins.reduce((s, b) => s + b.done + b.rejected + b.duplicate + b.error, 0);
    expect(total).toBe(fixtureImages.length);
  });
  it('ignores statuses that are not outcomes', () => {
    expect(outcomeOf('PROCESSING')).toBeNull();
    expect(outcomeOf('done')).toBe('done');
  });
});

describe('sampleAt / sampleToStats', () => {
  it('finds the last sample at or before t', () => {
    const s = fixtureTimeline.samples;
    expect(sampleAt(s, 0)?.t).toBe(0);
    expect(sampleAt(s, 3999)?.t).toBe(2000);
    expect(sampleAt(s, 4000)?.t).toBe(4000);
    expect(sampleAt(s, 1e9)?.t).toBe(s[s.length - 1]?.t);
    expect(sampleAt(s, -1)).toBeUndefined();
  });
  it('maps a sample to the live /stats shape', () => {
    const sample = fixtureTimeline.samples[50];
    expect(sample).toBeDefined();
    const st = sampleToStats(sample, { scaling_mode: 'step_visible', malware_gate: false });
    expect(st.queues.live.visible).toBe(sample.live.visible);
    expect(st.queues.live_dlq.visible).toBe(sample.dlq.live);
    expect(st.services.live).toEqual(sample.svc.live);
    expect(st.scaling_mode).toBe('step_visible');
    expect(st.malware_gate).toBe(false);
  });
});
