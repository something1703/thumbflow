// Types for every contract the UI reads (docs/02-contracts.md §9–12). Optional fields are the ones the contract does
// not guarantee; the UI degrades (hides a number) rather than inventing one.

export type Lane = 'live' | 'backfill';

// ---- §9 GET /api/v1/stats ------------------------------------------------------------------------------------
export interface QueueDepth {
  visible: number;
  in_flight?: number;
  delayed?: number;
}
export interface ServiceCounts {
  desired: number;
  running: number;
  pending: number;
}
export interface Stats {
  /** epoch ms (live) or ms since run start (replay) */
  ts: number;
  queues: {
    live: QueueDepth;
    live_dlq: QueueDepth;
    backfill?: QueueDepth;
    backfill_dlq?: QueueDepth;
  };
  services: { live: ServiceCounts; backfill?: ServiceCounts };
  scaling_mode?: string;
  malware_gate?: boolean;
}

// ---- §10 WebSocket messages ----------------------------------------------------------------------------------
export type StageName = 'accepted' | 'uploaded' | 'scanned' | 'queued' | 'picked' | 'written' | 'done';
export type StageTimes = Partial<Record<StageName, number>>;

export interface ImageEvent {
  v?: number;
  type: 'image';
  ts: number;
  id: string;
  status: string;
  stage?: string;
  t?: StageTimes;
  worker?: { task?: string; arch?: string; capacity?: string; az?: string } | null;
  reason?: string | null;
  bytes_in?: number | null;
  bytes_out?: number | null;
}
export interface BatchSample {
  id: string;
  status: string;
  e2e_ms?: number;
}
export interface BatchEvent {
  v?: number;
  type: 'batch';
  ts: number;
  counts: { done?: number; rejected?: number; processing?: number; failed?: number; duplicate?: number };
  samples?: BatchSample[];
  /** replay only: counts since the start of the run (sent after a seek), not an increment */
  cumulative?: boolean;
}
export interface TaskEvent {
  v?: number;
  type: 'task';
  ts: number;
  task: string;
  lane: Lane;
  last: string;
  desired?: string;
  capacity?: string;
  az?: string | null;
  stopped_reason?: string | null;
}
export interface AlarmEvent {
  v?: number;
  type: 'alarm';
  ts: number;
  name: string;
  /** ALARM | OK | INSUFFICIENT_DATA */
  state: string;
  reason?: string;
}
export interface ServiceEvent {
  v?: number;
  type: 'service';
  ts: number;
  lane: Lane;
  event: string;
  /** scaling action: desired count before/after (recorded runs) */
  from?: number;
  to?: number;
}
/** Recorded runs only: deploys and FIS actions appear in timeline.json events. */
export interface MarkerEvent {
  v?: number;
  type: 'deploy' | 'fis';
  ts: number;
  name: string;
  detail?: string;
}
export type PipelineEvent = ImageEvent | BatchEvent | TaskEvent | AlarmEvent | ServiceEvent | MarkerEvent;

// ---- §11 run recording ---------------------------------------------------------------------------------------
export interface TimelineSample {
  t: number;
  live: { visible: number; in_flight?: number; delayed?: number };
  backfill?: { visible: number; in_flight?: number; delayed?: number };
  dlq: { live: number; backfill?: number };
  svc: { live: ServiceCounts; backfill?: ServiceCounts };
}
export type Point = [number, number];
export interface TimelineEventRaw {
  t: number;
  kind: string;
  [k: string]: unknown;
}
export interface Timeline {
  schema: 1;
  run_id: string;
  experiment?: string;
  started_at: string;
  ended_at: string;
  params: Record<string, unknown>;
  samples: TimelineSample[];
  cw?: {
    visible_1m?: Point[];
    oldest_age_1m?: Point[];
    running_tasks_1m?: Point[];
    e2e_p50_1m?: Point[];
    e2e_p95_1m?: Point[];
  };
  events: TimelineEventRaw[];
  images?: { accepted?: number; done?: number; rejected?: number; failed?: number; lost?: number };
  latency_ms?: {
    e2e?: { p50?: number; p95?: number; p99?: number };
    processing?: { p50?: number; p95?: number };
  };
  cost?: { task_seconds?: number; usd_estimate?: number; per_1000_images_usd?: number };
}
/** One row of images.csv; timestamps converted to ms since run start. */
export interface ImageRow {
  image_id: string;
  status: string;
  reason_code: string;
  t_accepted?: number;
  t_uploaded?: number;
  t_picked?: number;
  t_written?: number;
  t_done?: number;
  queue_wait_ms?: number;
  processing_ms?: number;
  end_to_end_ms?: number;
  bytes_in?: number;
  bytes_out?: number;
  worker_capacity: string;
  worker_arch: string;
}
/** summary.json: KPI subset. Everything is optional; the Lab page renders what is present. */
export interface Summary {
  schema?: number;
  run_id: string;
  experiment?: string;
  params?: Record<string, unknown>;
  images?: Timeline['images'];
  latency_ms?: Timeline['latency_ms'];
  cost?: Timeline['cost'];
  kpis?: Record<string, number | string | null>;
}

// ---- §12 config.json -----------------------------------------------------------------------------------------
export interface Config {
  region: string;
  api_base: string | null;
  cdn_base: string;
  ws_url: string | null;
  stations: {
    queue: { visibility_timeout_s: number; max_receive_count: number; dlq_retention_days: number };
    workers: {
      cpu: number;
      memory: number;
      arch: string;
      capacity: string;
      min: number;
      max: number;
      scaling_mode: string;
      steps: string;
    };
    upload: { max_bytes: number; types: string[] };
    gate: { enabled: boolean };
  };
  pricing: { fargate_arm_vcpu_hour: number; fargate_arm_gb_hour: number; spot_discount_assumed: number };
  /** optional extras: not in the contract today; shown on the Build screen when infra provides them */
  env?: string;
  flags?: { private_networking?: boolean; chaos_hooks?: boolean };
  slo?: { e2e_p95_ms?: number };
}

// ---- build.json (written by deploy-worker.yml) ----------------------------------------------------------------
export interface BuildInfo {
  commit: string;
  image_tag: string;
  image_digest: string;
  env: string;
  strategy?: string;
  task_definitions?: { service: string; task_definition: string }[];
  smoke?: string;
  deployed_at: string;
  run_url?: string;
  /** optional: last worker deploy facts and the upload API canary (deploy-lambdas.yml) */
  duration_s?: number;
  rolled_back?: boolean;
  api?: {
    version?: string;
    strategy?: string;
    steps?: string;
    outcome?: string;
    deployed_at?: string;
    run_url?: string;
  };
}

// ---- §9 GET /api/v1/images/{id} ----------------------------------------------------------------------------------
export interface LedgerItem {
  image_id: string;
  status: string;
  lane?: string;
  spec_version?: number;
  src_bytes?: number;
  src_content_type?: string;
  src_version_id?: string;
  scan_result?: string;
  width?: number;
  height?: number;
  format?: string;
  had_gps?: boolean;
  outputs?: Record<string, { key: string; bytes: number; w: number; h: number }>;
  bytes_out?: number;
  worker_task?: string;
  worker_az?: string;
  worker_capacity?: string;
  worker_arch?: string;
  reason_code?: string;
  reason_detail?: string;
  t_accepted?: number;
  t_uploaded?: number;
  t_scanned?: number;
  t_queued?: number;
  t_picked?: number;
  t_written?: number;
  t_done?: number;
  end_to_end_ms?: number;
  urls?: Record<string, string>;
}

export interface UploadResponse {
  image_id: string;
  upload: { url: string; fields: Record<string, string> };
  expires_at: string;
  status_url: string;
  ws_topic: string;
}
