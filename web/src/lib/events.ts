import type { AlarmEvent, MarkerEvent, PipelineEvent, ServiceEvent, TaskEvent, Timeline, TimelineEventRaw } from './types';

export type MarkerKind = 'alarm' | 'scale' | 'task' | 'deploy' | 'fis' | 'other';

export interface Marker {
  t: number;
  kind: MarkerKind;
  /** short text drawn next to the marker */
  label: string;
  /** minor markers (task RUNNING) are ticks without a label */
  minor: boolean;
  /** the recorded event, shown verbatim on hover */
  raw: TimelineEventRaw;
}

const str = (v: unknown, d = ''): string => (typeof v === 'string' ? v : d);
const numOr = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined);

export function markerOf(e: TimelineEventRaw): Marker {
  switch (e.kind) {
    case 'alarm': {
      const name = str(e.name).replace(/^uc15-[a-z]+-/, '');
      return { t: e.t, kind: 'alarm', label: `${name} → ${str(e.state)}`, minor: false, raw: e };
    }
    case 'scale': {
      const from = numOr(e.from);
      const to = numOr(e.to);
      const d = from !== undefined && to !== undefined ? to - from : undefined;
      const label = d === undefined ? 'scale' : `${d >= 0 ? '+' : '−'}${Math.abs(d)} → ${to} tasks`;
      return { t: e.t, kind: 'scale', label, minor: false, raw: e };
    }
    case 'task':
      return { t: e.t, kind: 'task', label: `task ${str(e.task).slice(0, 4)} ${str(e.state)}`, minor: true, raw: e };
    case 'deploy':
      return { t: e.t, kind: 'deploy', label: `deploy ${str(e.name, str(e.state))}`.trim(), minor: false, raw: e };
    case 'fis':
      return { t: e.t, kind: 'fis', label: `FIS ${str(e.state, str(e.name))}`.trim(), minor: false, raw: e };
    default:
      return { t: e.t, kind: 'other', label: e.kind, minor: false, raw: e };
  }
}

/** All markers for a recording. Task markers are kept only for RUNNING (the spec's "task RUNNING"). */
export function markersOf(tl: Timeline): Marker[] {
  return tl.events
    .filter((e) => e.kind !== 'task' || str(e.state) === 'RUNNING')
    .map(markerOf)
    .sort((a, b) => a.t - b.t);
}

/** Recorded event -> the live message shape, so the ticker and slot grid have one input format. */
export function toPipelineEvent(e: TimelineEventRaw): PipelineEvent | null {
  const ts = e.t;
  switch (e.kind) {
    case 'alarm': {
      const ev: AlarmEvent = { type: 'alarm', ts, name: str(e.name), state: str(e.state) };
      if (typeof e.reason === 'string') ev.reason = e.reason;
      return ev;
    }
    case 'scale': {
      const ev: ServiceEvent = { type: 'service', ts, lane: e.lane === 'backfill' ? 'backfill' : 'live', event: 'SCALE' };
      const from = numOr(e.from);
      const to = numOr(e.to);
      if (from !== undefined) ev.from = from;
      if (to !== undefined) ev.to = to;
      return ev;
    }
    case 'task': {
      const ev: TaskEvent = {
        type: 'task',
        ts,
        task: str(e.task),
        lane: e.lane === 'backfill' ? 'backfill' : 'live',
        last: str(e.state),
      };
      if (typeof e.capacity === 'string') ev.capacity = e.capacity;
      if (typeof e.az === 'string') ev.az = e.az;
      if (typeof e.stopped_reason === 'string') ev.stopped_reason = e.stopped_reason;
      return ev;
    }
    case 'deploy':
    case 'fis': {
      const ev: MarkerEvent = { type: e.kind, ts, name: str(e.name, str(e.state)) };
      if (typeof e.detail === 'string') ev.detail = e.detail;
      return ev;
    }
    default:
      return null;
  }
}

/** One plain-text line for the ticker strip. */
export function tickerText(e: PipelineEvent): string {
  switch (e.type) {
    case 'alarm':
      return `alarm ${e.name.replace(/^uc15-[a-z]+-/, '')} → ${e.state}`;
    case 'service':
      if (e.event === 'SCALE' && e.to !== undefined)
        return `scale-${e.from !== undefined && e.to < e.from ? 'in' : 'out'} ${e.lane} ${e.from ?? '?'} → ${e.to} tasks`;
      return `service ${e.lane} ${e.event.replace(/^SERVICE_/, '').toLowerCase().replace(/_/g, ' ')}`;
    case 'task':
      return `task ${e.task.slice(0, 4)} ${e.last}${e.capacity ? ` · ${e.capacity === 'FARGATE_SPOT' ? 'Spot' : 'On-Demand'}` : ''}${e.az ? ` · ${e.az}` : ''}`;
    case 'deploy':
      return `deploy ${e.name}`;
    case 'fis':
      return `FIS ${e.name}`;
    case 'batch':
    case 'image':
      return '';
  }
}

/** Events that belong on the ticker (batch/image messages are far too frequent). */
export const isTickerEvent = (e: PipelineEvent): boolean => e.type !== 'batch' && e.type !== 'image';

/** Live message -> recorded-event shape (inverse of toPipelineEvent), so live history can use the same chart code. */
export function toRaw(e: PipelineEvent, t: number): TimelineEventRaw | null {
  switch (e.type) {
    case 'alarm':
      return { t, kind: 'alarm', name: e.name, state: e.state };
    case 'service':
      return e.event === 'SCALE' ? { t, kind: 'scale', lane: e.lane, from: e.from, to: e.to } : { t, kind: 'service', lane: e.lane, event: e.event };
    case 'task':
      return { t, kind: 'task', task: e.task, lane: e.lane, state: e.last, capacity: e.capacity, az: e.az };
    case 'deploy':
    case 'fis':
      return { t, kind: e.type, name: e.name };
    default:
      return null;
  }
}
