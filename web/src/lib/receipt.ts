import { fmtBytes, fmtDec, fmtMs, pctDelta, MINUS } from './format';
import type { ImageEvent, LedgerItem, StageName, StageTimes } from './types';
import { explainReason } from './upload';

/** Everything known about one image, merged from WebSocket messages and ledger polls. */
export interface ImageState {
  id: string;
  status: string;
  t: StageTimes;
  worker?: { task?: string; arch?: string; capacity?: string; az?: string };
  reason?: string;
  bytesIn?: number;
  bytesOut?: number;
  ledger?: LedgerItem;
}

export const emptyImage = (id: string): ImageState => ({ id, status: 'AWAITING_UPLOAD', t: {} });

const STAGES: StageName[] = ['accepted', 'uploaded', 'scanned', 'queued', 'picked', 'written', 'done'];

function mergeTimes(a: StageTimes, b: StageTimes | undefined): StageTimes {
  const out: StageTimes = { ...a };
  for (const s of STAGES) {
    const v = b?.[s];
    if (typeof v === 'number') out[s] = v;
  }
  return out;
}

/** Later information wins, but a stage time is never erased. A late, older WebSocket frame cannot move status back. */
export function mergeEvent(prev: ImageState, e: ImageEvent): ImageState {
  const rank = (s: string): number => ['AWAITING_UPLOAD', 'PROCESSING', 'DONE', 'REJECTED', 'FAILED'].indexOf(s);
  const next: ImageState = { ...prev, t: mergeTimes(prev.t, e.t) };
  if (rank(e.status) >= rank(prev.status)) next.status = e.status;
  if (e.worker) next.worker = { ...prev.worker, ...e.worker };
  if (e.reason) next.reason = e.reason;
  if (typeof e.bytes_in === 'number') next.bytesIn = e.bytes_in;
  if (typeof e.bytes_out === 'number') next.bytesOut = e.bytes_out;
  return next;
}

export function mergeLedger(prev: ImageState, item: LedgerItem): ImageState {
  const t: StageTimes = {};
  for (const s of STAGES) {
    const v = item[`t_${s}` as keyof LedgerItem];
    if (typeof v === 'number') t[s] = v;
  }
  const next: ImageState = { ...prev, t: mergeTimes(prev.t, t), ledger: item };
  const rank = (s: string): number => ['AWAITING_UPLOAD', 'PROCESSING', 'DONE', 'REJECTED', 'FAILED'].indexOf(s);
  if (rank(item.status) >= rank(prev.status)) next.status = item.status;
  const w: NonNullable<ImageState['worker']> = { ...prev.worker };
  if (item.worker_task) w.task = item.worker_task;
  if (item.worker_arch) w.arch = item.worker_arch;
  if (item.worker_capacity) w.capacity = item.worker_capacity;
  if (item.worker_az) w.az = item.worker_az;
  if (Object.keys(w).length > 0) next.worker = w;
  if (item.reason_code) next.reason = item.reason_code;
  if (typeof item.src_bytes === 'number') next.bytesIn = item.src_bytes;
  if (typeof item.bytes_out === 'number') next.bytesOut = item.bytes_out;
  return next;
}

export interface ReceiptRow {
  stage: StageName | 'rejected';
  /** seconds after `accepted`, null while the stage has not happened */
  at: number | null;
  name: string;
  text: string;
  done: boolean;
  /** true on a rejected image's final row */
  attention: boolean;
}

const capacity = (c?: string): string => (c === 'FARGATE_SPOT' ? 'Spot' : c === 'FARGATE' ? 'On-Demand' : (c ?? ''));

export function fmtOffset(sec: number): string {
  return `+${fmtDec(sec, 2)} s`;
}

/**
 * The journey receipt: a fixed list of stages in pipeline order. Stages fill in as their timestamps arrive; offsets are
 * measured from the server's `accepted` time so client clock skew cannot produce negative numbers.
 */
export function buildReceipt(s: ImageState, opts: { gate: boolean; lane?: string }): ReceiptRow[] {
  const base = s.t.accepted;
  const off = (v: number | undefined): number | null => (v !== undefined && base !== undefined ? Math.max(0, (v - base) / 1000) : null);
  const rejected = s.status === 'REJECTED' || s.status === 'FAILED';
  const w = s.worker;
  const outCount = s.ledger?.outputs ? Object.keys(s.ledger.outputs).length : undefined;

  const rows: ReceiptRow[] = [
    { stage: 'accepted', at: 0, name: 'accepted', text: 'presigned POST issued', done: true, attention: false },
    {
      stage: 'uploaded',
      at: off(s.t.uploaded),
      name: 'uploaded',
      text: s.t.uploaded !== undefined ? `S3 originals${s.ledger?.src_version_id ? `, version ${s.ledger.src_version_id.slice(0, 3)}…` : ''}` : 'waiting for the browser upload',
      done: s.t.uploaded !== undefined,
      attention: false,
    },
  ];
  if (opts.gate) {
    rows.push({
      stage: 'scanned',
      at: off(s.t.scanned),
      name: 'scanned',
      text: s.t.scanned !== undefined ? (s.ledger?.scan_result ?? 'scan complete') : 'waiting for GuardDuty',
      done: s.t.scanned !== undefined,
      attention: false,
    });
  }
  rows.push({
    stage: 'queued',
    at: off(s.t.queued),
    name: 'queued',
    text: s.t.queued !== undefined ? `${s.ledger?.lane ?? opts.lane ?? 'live'} lane` : 'waiting for the queue',
    done: s.t.queued !== undefined,
    attention: false,
  });
  rows.push({
    stage: 'picked',
    at: off(s.t.picked),
    name: 'picked',
    text:
      s.t.picked !== undefined
        ? ['task ' + (w?.task ?? '?').slice(0, 4), w?.arch?.toLowerCase(), capacity(w?.capacity), w?.az].filter((x) => x && x !== '').join(' · ')
        : 'waiting for a worker (scale-out may be starting one)',
    done: s.t.picked !== undefined,
    attention: false,
  });

  if (rejected) {
    rows.push({
      stage: 'rejected',
      at: off(s.t.done ?? s.t.written),
      name: s.status === 'FAILED' ? 'failed' : 'rejected',
      text: explainReason(s.reason),
      done: true,
      attention: true,
    });
    return rows;
  }

  const bytes = s.bytesIn !== undefined && s.bytesOut !== undefined ? `${fmtBytes(s.bytesIn)} ${'→'} ${fmtBytes(s.bytesOut)} (${fmtDelta(pctDelta(s.bytesIn, s.bytesOut))} %)` : '';
  rows.push({
    stage: 'written',
    at: off(s.t.written),
    name: 'written',
    text: s.t.written !== undefined ? `${outCount ?? 6} files${bytes ? ` · ${bytes}` : ''}` : 'waiting for the worker to finish',
    done: s.t.written !== undefined,
    attention: false,
  });
  const e2e = s.t.done !== undefined && s.t.uploaded !== undefined ? s.t.done - s.t.uploaded : s.ledger?.end_to_end_ms;
  rows.push({
    stage: 'done',
    at: off(s.t.done),
    name: 'done',
    text: s.t.done !== undefined ? `end-to-end ${e2e !== undefined ? fmtMs(e2e) : '–'} from upload` : 'not finished',
    done: s.t.done !== undefined,
    attention: false,
  });
  return rows;
}

const fmtDelta = (p: number): string => (p < 0 ? `${MINUS}${fmtDec(Math.abs(p), 1)}` : `+${fmtDec(p, 1)}`);
