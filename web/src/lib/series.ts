import type { ImageRow, Point, Stats, Timeline, TimelineSample } from './types';

/** Nearest-rank-with-interpolation percentile on an unsorted array. p in [0, 100]. */
export function percentile(values: number[], p: number): number {
  if (values.length === 0) return NaN;
  const a = [...values].sort((x, y) => x - y);
  if (a.length === 1) return a[0];
  const rank = (p / 100) * (a.length - 1);
  const lo = Math.floor(rank);
  const hi = Math.ceil(rank);
  const l = a[lo];
  const h = a[hi];
  return l + (h - l) * (rank - lo);
}

export interface LatencyPoint {
  t: number;
  p50: number;
  p95: number;
  n: number;
}

/** EndToEndMs p50/p95 per bin, from images.csv rows that finished DONE in that bin. t = bin end. */
export function latencyBins(images: ImageRow[], binMs = 60_000): LatencyPoint[] {
  const bins = new Map<number, number[]>();
  for (const r of images) {
    if (r.status !== 'DONE' || r.t_done === undefined || r.end_to_end_ms === undefined) continue;
    const b = Math.floor(r.t_done / binMs);
    const arr = bins.get(b);
    if (arr) arr.push(r.end_to_end_ms);
    else bins.set(b, [r.end_to_end_ms]);
  }
  return [...bins.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([b, v]) => ({ t: (b + 1) * binMs, p50: percentile(v, 50), p95: percentile(v, 95), n: v.length }));
}

export interface OutcomeBin {
  t: number; // bin start, ms
  done: number;
  rejected: number;
  duplicate: number;
  error: number;
}

export function outcomeOf(status: string): keyof Omit<OutcomeBin, 't'> | null {
  switch (status.toUpperCase()) {
    case 'DONE':
      return 'done';
    case 'REJECTED':
      return 'rejected';
    case 'DUPLICATE':
      return 'duplicate';
    case 'FAILED':
    case 'ERROR':
      return 'error';
    default:
      return null;
  }
}

/** Outcomes per bin (default 10 s) from images.csv; bins with no images are kept so the axis stays continuous. */
export function outcomeBins(images: ImageRow[], binMs = 10_000, durationMs?: number): OutcomeBin[] {
  const map = new Map<number, OutcomeBin>();
  let max = 0;
  for (const r of images) {
    const k = outcomeOf(r.status);
    if (!k || r.t_done === undefined) continue;
    const b = Math.max(0, Math.floor(r.t_done / binMs));
    max = Math.max(max, b);
    let bin = map.get(b);
    if (!bin) {
      bin = { t: b * binMs, done: 0, rejected: 0, duplicate: 0, error: 0 };
      map.set(b, bin);
    }
    bin[k]++;
  }
  const last = durationMs !== undefined ? Math.floor(durationMs / binMs) : max;
  const out: OutcomeBin[] = [];
  for (let b = 0; b <= Math.max(max, last); b++)
    out.push(map.get(b) ?? { t: b * binMs, done: 0, rejected: 0, duplicate: 0, error: 0 });
  return out;
}

export function runDuration(tl: Timeline): number {
  const last = tl.samples[tl.samples.length - 1];
  const ev = tl.events[tl.events.length - 1];
  const byClock = Date.parse(tl.ended_at) - Date.parse(tl.started_at);
  return Math.max(last?.t ?? 0, ev?.t ?? 0, Number.isFinite(byClock) ? byClock : 0);
}

/** Convert a recorded sample into the same Stats shape the live API returns. */
export function sampleToStats(s: TimelineSample, params: Record<string, unknown> = {}): Stats {
  const stats: Stats = {
    ts: s.t,
    queues: {
      live: { visible: s.live.visible, in_flight: s.live.in_flight ?? 0, delayed: s.live.delayed ?? 0 },
      live_dlq: { visible: s.dlq.live },
    },
    services: { live: s.svc.live },
  };
  if (s.backfill) stats.queues.backfill = { visible: s.backfill.visible, in_flight: s.backfill.in_flight ?? 0 };
  if (s.dlq.backfill !== undefined) stats.queues.backfill_dlq = { visible: s.dlq.backfill };
  if (s.svc.backfill) stats.services.backfill = s.svc.backfill;
  if (typeof params.scaling_mode === 'string') stats.scaling_mode = params.scaling_mode;
  if (typeof params.malware_gate === 'boolean') stats.malware_gate = params.malware_gate;
  return stats;
}

/** Last sample with t <= at, via binary search. Undefined when `at` precedes the first sample. */
export function sampleAt(samples: TimelineSample[], at: number): TimelineSample | undefined {
  let lo = 0;
  let hi = samples.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if ((samples[mid]).t <= at) {
      ans = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  return ans < 0 ? undefined : samples[ans];
}

export const seriesOf = (tl: Timeline, pick: (s: TimelineSample) => number): Point[] =>
  tl.samples.map((s) => [s.t, pick(s)]);
