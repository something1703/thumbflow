import type { Config } from './types';
import type { PipelineState } from '../source/store';
import { fmtBytes, fmtInt, fmtDec } from './format';

export type StationId = 'upload' | 'originals' | 'gate' | 'queue' | 'workers' | 'thumbnails' | 'ledger' | 'dlq' | 'bf-queue' | 'bf-dlq';

export interface StationDef {
  id: StationId;
  label: string;
  x: number;
  y: number;
  /** the metro line it sits on */
  line: 'main' | 'dlq' | 'backfill';
}

export const MAP_W = 1200;
export const MAP_H = 372;
export const MAIN_Y = 176;
const LEFT = 84;
const RIGHT = MAP_W - 84;

/** Layout of the metro line. The GuardDuty station exists only when the malware gate is on. */
export function layoutStations(gate: boolean): StationDef[] {
  const main: { id: StationId; label: string }[] = [
    { id: 'upload', label: 'Upload API' },
    { id: 'originals', label: 'S3 originals' },
    ...(gate ? [{ id: 'gate' as const, label: 'GuardDuty' }] : []),
    { id: 'queue', label: 'SQS live' },
    { id: 'workers', label: 'Workers' },
    { id: 'thumbnails', label: 'S3 thumbnails' },
    { id: 'ledger', label: 'DynamoDB' },
  ];
  const step = (RIGHT - LEFT) / (main.length - 1);
  const out: StationDef[] = main.map((s, i) => ({ ...s, x: Math.round(LEFT + i * step), y: MAIN_Y, line: 'main' as const }));
  const q = out.find((s) => s.id === 'queue') as StationDef;
  out.push({ id: 'dlq', label: 'DLQ', x: q.x + 46, y: 58, line: 'dlq' });
  out.push({ id: 'bf-queue', label: 'SQS backfill', x: q.x, y: 296, line: 'backfill' });
  out.push({ id: 'bf-dlq', label: 'backfill DLQ', x: q.x + 46, y: 346, line: 'backfill' });
  return out;
}

/** Counter lines shown under a station. Numbers come from the pipeline state only. */
export function counterOf(id: StationId, s: PipelineState): string {
  const st = s.stats;
  const q = st?.queues.live;
  const sv = st?.services.live;
  const finished = s.counters.done + s.counters.rejected + s.counters.failed;
  const accepted = finished + (q ? q.visible + (q.in_flight ?? 0) : 0);
  switch (id) {
    case 'upload':
      return st ? `${fmtDec(s.rates.arrival, s.rates.arrival < 10 ? 1 : 0)} img/s in` : '–';
    case 'originals':
      return st ? `${fmtInt(accepted)} stored` : '–';
    case 'gate':
      return st?.malware_gate === false ? 'bypassed' : 'scanning';
    case 'queue':
      return q ? `${fmtInt(q.visible)} waiting` : '–';
    case 'workers':
      return sv ? `${fmtInt(sv.running)} tasks${sv.pending > 0 ? ` +${fmtInt(sv.pending)}` : ''}` : '–';
    case 'thumbnails':
      return st ? `${fmtInt(s.counters.done)} written` : '–';
    case 'ledger':
      return st ? `${fmtInt(s.counters.done + s.counters.rejected)} items` : '–';
    case 'dlq':
      return st ? `${fmtInt(st.queues.live_dlq.visible)} in DLQ` : '–';
    case 'bf-queue':
      return st?.queues.backfill ? `${fmtInt(st.queues.backfill.visible)} waiting` : '–';
    case 'bf-dlq':
      return st?.queues.backfill_dlq ? `${fmtInt(st.queues.backfill_dlq.visible)} in DLQ` : '–';
  }
}

export interface Described {
  title: string;
  blurb: string;
  /** values read from config.json */
  config: [string, string][];
  /** values from live or replayed stats */
  live: [string, string][];
}

const capacityText = (c: string): string =>
  c
    .split(',')
    .map((p) => {
      const [name = '', w = ''] = p.split(':');
      return `${name === 'FARGATE_SPOT' ? 'Spot' : name === 'FARGATE' ? 'On-Demand' : name} weight ${w}`;
    })
    .join(', ');

/** What a station is, its real configuration (from config.json) and its numbers. Nothing here is a constant of ours. */
export function describe(id: StationId, cfg: Config, s: PipelineState): Described {
  const q = cfg.stations.queue;
  const w = cfg.stations.workers;
  const u = cfg.stations.upload;
  const st = s.stats;
  switch (id) {
    case 'upload':
      return {
        title: 'Upload API',
        blurb: 'A Lambda behind API Gateway checks the file type and size, writes an AWAITING_UPLOAD record, and returns a presigned POST. The browser then sends the file straight to S3; the bytes never pass through our code.',
        config: [
          ['max file size', fmtBytes(u.max_bytes)],
          ['allowed types', u.types.join(', ')],
        ],
        live: [['arrival rate (estimated)', `${fmtDec(s.rates.arrival, 1)} img/s`]],
      };
    case 'originals':
      return {
        title: 'S3 originals',
        blurb: 'Each upload lands at uploads/<image id>/original.<ext>. The bucket is encrypted with the project KMS key, versioned, closed to the public, and emits one event per new object.',
        config: [['max object size', fmtBytes(u.max_bytes)]],
        live: [['objects seen', fmtInt(s.counters.done + s.counters.rejected + s.counters.failed + (st ? st.queues.live.visible + (st.queues.live.in_flight ?? 0) : 0))]],
      };
    case 'gate':
      return {
        title: 'GuardDuty malware gate',
        blurb: 'When the gate is on, GuardDuty scans every new object first; only objects with NO_THREATS_FOUND are queued. Infected files are tagged and never reach a worker.',
        config: [['enabled', String(cfg.stations.gate.enabled)]],
        live: [['malware_gate (stats)', st?.malware_gate === undefined ? '–' : String(st.malware_gate)]],
      };
    case 'queue':
      return {
        title: 'SQS live queue',
        blurb: 'Standard queue between upload and processing. A worker that receives a message has the visibility timeout to finish it; if it dies, the message reappears. After max receives it moves to the dead-letter queue. Queue depth is what drives scaling.',
        config: [
          ['visibility timeout', `${q.visibility_timeout_s} s`],
          ['maxReceiveCount', String(q.max_receive_count)],
          ['DLQ retention', `${q.dlq_retention_days} days`],
        ],
        live: [
          ['waiting (visible)', fmtInt(st?.queues.live.visible ?? 0)],
          ['in flight', fmtInt(st?.queues.live.in_flight ?? 0)],
          ['delayed', fmtInt(st?.queues.live.delayed ?? 0)],
        ],
      };
    case 'workers':
      return {
        title: 'Workers, ECS Fargate',
        blurb: 'Containers on Graviton Fargate poll the queue, resize each image with libvips, write six files to S3 and one record to DynamoDB. The service scales on ApproximateNumberOfMessagesVisible and goes back to zero when idle.',
        config: [
          ['task size', `${fmtDec(w.cpu / 1024, 2)} vCPU, ${fmtDec(w.memory / 1024, 1)} GB`],
          ['architecture', w.arch],
          ['capacity', capacityText(w.capacity)],
          ['min / max tasks', `${w.min} / ${w.max}`],
          ['scaling mode', w.scaling_mode],
          ['scale-out steps', w.steps],
        ],
        live: [
          ['desired', fmtInt(st?.services.live.desired ?? 0)],
          ['running', fmtInt(st?.services.live.running ?? 0)],
          ['pending', fmtInt(st?.services.live.pending ?? 0)],
        ],
      };
    case 'thumbnails':
      return {
        title: 'S3 thumbnails',
        blurb: 'Three sizes (sm 160 px square, md 480 px, lg 1080 px) in WebP and JPEG, with all EXIF and GPS data removed. Keys are immutable and served by CloudFront with a one-year cache.',
        config: [],
        live: [['images written', fmtInt(s.counters.done)]],
      };
    case 'ledger':
      return {
        title: 'DynamoDB ledger',
        blurb: 'One item per image with its status, stage timestamps and worker. A conditional write claims each image, so a duplicate delivery cannot be processed twice. On-demand billing, point-in-time recovery on.',
        config: [],
        live: [['done', fmtInt(s.counters.done)], ['rejected', fmtInt(s.counters.rejected)], ['failed', fmtInt(s.counters.failed)]],
      };
    case 'dlq':
      return {
        title: 'Dead-letter queue',
        blurb: 'Messages that were received the maximum number of times without being deleted end up here, with their original body, until the retention period ends. A redrive moves them back to the live queue once the cause is fixed.',
        config: [['maxReceiveCount', String(q.max_receive_count)], ['retention', `${q.dlq_retention_days} days`]],
        live: [['messages', fmtInt(st?.queues.live_dlq.visible ?? 0)]],
      };
    case 'bf-queue':
      return {
        title: 'SQS backfill queue',
        blurb: 'A second queue for reprocessing existing images to a new thumbnail spec. It has its own service, so a backfill never competes with new uploads for tasks.',
        config: [['visibility timeout', `${q.visibility_timeout_s} s`], ['maxReceiveCount', String(q.max_receive_count)]],
        live: [['waiting (visible)', fmtInt(st?.queues.backfill?.visible ?? 0)], ['backfill tasks', fmtInt(st?.services.backfill?.running ?? 0)]],
      };
    case 'bf-dlq':
      return {
        title: 'Backfill dead-letter queue',
        blurb: 'Backfill messages that failed the maximum number of times.',
        config: [['retention', `${q.dlq_retention_days} days`]],
        live: [['messages', fmtInt(st?.queues.backfill_dlq?.visible ?? 0)]],
      };
  }
}
