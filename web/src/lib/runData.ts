import { useEffect, useState } from 'react';
import { loadSummary } from './config';
import { parseTimeline } from './contracts';
import type { Summary, Timeline } from './types';

export interface RunData {
  runId: string;
  timeline: Timeline | null;
  summary: Summary | null;
  state: 'loading' | 'ready' | 'missing' | 'error';
  error?: string;
}

const cache = new Map<string, Promise<Omit<RunData, 'state'> & { state: RunData['state'] }>>();

async function fetchRun(runId: string, base: string): Promise<RunData> {
  try {
    const [tlRes, summary] = await Promise.all([fetch(`${base}/runs/${encodeURIComponent(runId)}/timeline.json`), loadSummary(runId, base).catch(() => null)]);
    if (tlRes.status === 404 || tlRes.status === 403) return { runId, timeline: null, summary, state: summary ? 'ready' : 'missing' };
    if (!tlRes.ok) return { runId, timeline: null, summary, state: 'error', error: `timeline.json returned ${tlRes.status}` };
    return { runId, timeline: parseTimeline(await tlRes.json()), summary, state: 'ready' };
  } catch (e) {
    return { runId, timeline: null, summary: null, state: 'error', error: e instanceof Error ? e.message : String(e) };
  }
}

/** timeline.json + summary.json of several runs, cached for the session (recordings are immutable). */
export function useRuns(runIds: string[], base: string): RunData[] {
  const key = runIds.join('|');
  const [data, setData] = useState<RunData[]>([]);
  useEffect(() => {
    let cancelled = false;
    const ids = key === '' ? [] : key.split('|');
    void Promise.all(
      ids.map((id) => {
        let p = cache.get(`${base}|${id}`);
        if (!p) {
          p = fetchRun(id, base);
          cache.set(`${base}|${id}`, p);
        }
        return p;
      }),
    ).then((r) => {
      if (!cancelled) setData(r);
    });
    return () => {
      cancelled = true;
    };
  }, [key, base]);
  return key === '' ? [] : data.length === runIds.length ? data : runIds.map((runId) => ({ runId, timeline: null, summary: null, state: 'loading' as const }));
}
