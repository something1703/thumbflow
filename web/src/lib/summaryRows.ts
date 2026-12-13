import { fmtBytes, fmtDec, fmtInt, fmtMs, fmtUsd } from './format';
import type { Summary } from './types';

export interface MetricRow {
  label: string;
  /** one formatted value per run, in the order given */
  values: string[];
}

type Getter = (s: Summary) => number | string | null | undefined;

const num = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined);
const kpi = (k: string): Getter => (s) => s.kpis?.[k];

const SPEC: { label: string; get: Getter; fmt: (v: number) => string }[] = [
  { label: 'accepted', get: (s) => s.images?.accepted, fmt: fmtInt },
  { label: 'done', get: (s) => s.images?.done, fmt: fmtInt },
  { label: 'rejected', get: (s) => s.images?.rejected, fmt: fmtInt },
  { label: 'failed', get: (s) => s.images?.failed, fmt: fmtInt },
  { label: 'lost', get: (s) => s.images?.lost, fmt: fmtInt },
  { label: 'first ALARM after', get: kpi('first_alarm_s'), fmt: (v) => `${fmtDec(v, 0)} s` },
  { label: 'first task RUNNING after', get: kpi('first_running_s'), fmt: (v) => `${fmtDec(v, 0)} s` },
  { label: 'peak tasks', get: kpi('peak_tasks'), fmt: fmtInt },
  { label: 'peak throughput', get: kpi('peak_throughput_img_s'), fmt: (v) => `${fmtDec(v, 1)} img/s` },
  { label: 'time to drain', get: kpi('drain_s'), fmt: (v) => `${fmtDec(v, 0)} s` },
  { label: 'time back to 0 tasks', get: kpi('back_to_zero_s'), fmt: (v) => `${fmtDec(v, 0)} s` },
  { label: 'task-minutes', get: kpi('task_minutes'), fmt: (v) => fmtDec(v, 1) },
  { label: 'e2e p50', get: (s) => s.latency_ms?.e2e?.p50, fmt: fmtMs },
  { label: 'e2e p95', get: (s) => s.latency_ms?.e2e?.p95, fmt: fmtMs },
  { label: 'e2e p99', get: (s) => s.latency_ms?.e2e?.p99, fmt: fmtMs },
  { label: 'processing p50', get: (s) => s.latency_ms?.processing?.p50, fmt: fmtMs },
  { label: 'processing p95', get: (s) => s.latency_ms?.processing?.p95, fmt: fmtMs },
  { label: 'task-seconds', get: (s) => s.cost?.task_seconds, fmt: fmtInt },
  { label: 'estimated cost', get: (s) => s.cost?.usd_estimate, fmt: (v) => fmtUsd(v, 4) },
  { label: 'cost per 1,000 thumbnails', get: (s) => s.cost?.per_1000_images_usd, fmt: (v) => fmtUsd(v, 4) },
];

/** The "Numbers" table of a lab report: only rows that at least one run has a value for. */
export function metricRows(summaries: (Summary | null)[]): MetricRow[] {
  const rows: MetricRow[] = [];
  for (const spec of SPEC) {
    const values = summaries.map((s) => {
      const v = s ? num(spec.get(s)) : undefined;
      return v === undefined ? '–' : spec.fmt(v);
    });
    if (values.some((v) => v !== '–')) rows.push({ label: spec.label, values });
  }
  return rows;
}

export function paramRows(summaries: (Summary | null)[]): MetricRow[] {
  const keys = new Set<string>();
  summaries.forEach((s) => Object.keys(s?.params ?? {}).forEach((k) => keys.add(k)));
  return [...keys].map((k) => ({
    label: k,
    values: summaries.map((s) => {
      const v = s?.params?.[k];
      return v === undefined ? '–' : typeof v === 'number' && k.includes('bytes') ? fmtBytes(v) : typeof v === 'string' ? v : JSON.stringify(v);
    }),
  }));
}
