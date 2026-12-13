// Generates the FIXTURE run used for offline development and tests. Deterministic (seeded), no network, no AWS.
//
//   pnpm fixture
//
// It simulates an E2-like burst against the documented step-scaling policy (docs/01-architecture.md §10):
// 1,500 images in 30 s from zero tasks; the visible-messages alarm is evaluated once per CloudWatch minute; steps
// +1/+2/+4/+8 at 0/50/200/1000; 60 s cooldown; max 10 tasks; scale-in to 0 after three empty minutes.
// Output is contract-valid (docs/02-contracts.md §11, §12) and carries `params.fixture = true`. It is a simulation:
// never quote it as a result.

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const out = join(here, '..', 'src', 'fixtures', 'site');
const RUN = 'fixture-e2-burst';
mkdirSync(join(out, 'runs', RUN), { recursive: true });

// ---- seeded randomness ------------------------------------------------------------------------------------------
let seed = 15;
const rnd = () => {
  seed |= 0;
  seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};
const between = (a, b) => a + rnd() * (b - a);
const hex = (n) => Array.from({ length: n }, () => Math.floor(rnd() * 16).toString(16)).join('');
const normal = () => Math.sqrt(-2 * Math.log(1 - rnd())) * Math.cos(2 * Math.PI * rnd());
const uuid7 = (ms) => {
  const t = Math.floor(ms).toString(16).padStart(12, '0');
  return `${t.slice(0, 8)}-${t.slice(8, 12)}-7${hex(3)}-${'89ab'[Math.floor(rnd() * 4)]}${hex(3)}-${hex(12)}`;
};

// ---- parameters ------------------------------------------------------------------------------------------------
const START = Date.parse('2026-12-14T10:00:00.000Z');
const COUNT = 1500;
const BURST_FROM = 20_000;
const BURST_TO = 50_000;
const MAX_TASKS = 10;
const CONCURRENCY = 2;
const STEP = 100; // simulation tick, ms
const SAMPLE = 2000;
const AZS = ['ap-south-1a', 'ap-south-1b'];
const PRICE = { vcpu: 0.03238, gb: 0.00356, spot: 0.7 }; // fixture values

// ---- images ----------------------------------------------------------------------------------------------------
const images = Array.from({ length: COUNT }, (_, i) => {
  const accepted = Math.round(BURST_FROM + (i / COUNT) * (BURST_TO - BURST_FROM) + between(-8, 8));
  const uploaded = accepted + Math.round(between(500, 1800));
  const queued = uploaded + Math.round(between(80, 260));
  const rejected = rnd() < 0.012;
  const ms = rejected ? Math.round(between(60, 160)) : Math.round(Math.min(3500, Math.max(350, Math.exp(Math.log(900) + 0.35 * normal()))));
  const bytesIn = Math.round(between(0.4, 7.5) * 1024 * 1024);
  return {
    id: uuid7(START + accepted),
    accepted,
    uploaded,
    queued,
    rejected,
    ms,
    bytesIn,
    bytesOut: rejected ? 0 : Math.round(between(20, 62) * 1024),
    picked: null,
    written: null,
    done: null,
    capacity: null,
    task: null,
  };
});
images.sort((a, b) => a.queued - b.queued);

// ---- simulation ------------------------------------------------------------------------------------------------
const tasks = [];
const events = [];
const ev = (t, e) => events.push({ t: Math.round(t), ...e });
let desired = 0;
let lastScale = -1e9;
let nextImage = 0;
const queue = []; // indices of queued, unpicked images
const inflight = []; // {img, doneAt, task}
let visibleAlarm = 'OK';
let drainedAlarm = 'OK';
let emptyMinutes = 0;
const bins = new Map(); // minute -> {maxVisible, maxAge, runSum, n, anyMsg}
const samples = [];

const stepFor = (v) => (v >= 1000 ? 8 : v >= 200 ? 4 : v >= 50 ? 2 : 1);
const taskState = (k) => tasks.filter((t) => t.state === k);

function startTask(t) {
  const idx = tasks.length;
  const task = {
    id: hex(32),
    az: AZS[idx % 2],
    capacity: idx % 4 === 3 ? 'FARGATE' : 'FARGATE_SPOT',
    state: 'PROVISIONING',
    created: t,
    pendingAt: t + 4000,
    runningAt: t + Math.round(between(30_000, 46_000)),
    stopAt: null,
    stoppedAt: null,
    slots: 0,
  };
  tasks.push(task);
  ev(t, { kind: 'task', lane: 'live', task: task.id, state: 'PROVISIONING', capacity: task.capacity, az: task.az });
}

let t = 0;
let doneAll = false;
let stopAt = 0;
const END_GUARD = 900_000;
while (t <= END_GUARD) {
  // arrivals into the queue
  let sent = 0;
  while (nextImage < images.length && images[nextImage].queued <= t) {
    queue.push(nextImage);
    sent++;
    nextImage++;
  }
  // task lifecycle
  for (const k of tasks) {
    if (k.state === 'PROVISIONING' && t >= k.pendingAt) {
      k.state = 'PENDING';
      ev(t, { kind: 'task', lane: 'live', task: k.id, state: 'PENDING', capacity: k.capacity, az: k.az });
    }
    if (k.state === 'PENDING' && t >= k.runningAt) {
      k.state = 'RUNNING';
      ev(t, { kind: 'task', lane: 'live', task: k.id, state: 'RUNNING', capacity: k.capacity, az: k.az });
    }
    if (k.state === 'DEACTIVATING' && k.slots === 0 && t >= k.stopAt) {
      k.state = 'STOPPED';
      k.stoppedAt = t;
      ev(t, { kind: 'task', lane: 'live', task: k.id, state: 'STOPPED', capacity: k.capacity, az: k.az, stopped_reason: 'Scaling activity initiated by (deployment)' });
    }
  }
  // finish work
  for (let i = inflight.length - 1; i >= 0; i--) {
    const w = inflight[i];
    if (w.doneAt <= t) {
      w.img.written = w.writtenAt;
      w.img.done = w.doneAt;
      w.task.slots--;
      inflight.splice(i, 1);
    }
  }
  // pick up work
  for (const k of tasks) {
    if (k.state !== 'RUNNING') continue;
    while (k.slots < CONCURRENCY && queue.length > 0) {
      const img = images[queue.shift()];
      const picked = t + Math.round(between(10, 60));
      img.picked = picked;
      img.task = k.id;
      img.capacity = k.capacity;
      img.az = k.az;
      const writtenAt = picked + img.ms;
      inflight.push({ img, task: k, writtenAt, doneAt: writtenAt + 30 });
      k.slots++;
    }
  }
  // 1-minute CloudWatch bins and alarm evaluation
  const minute = Math.floor(t / 60_000);
  const visible = queue.length;
  const inFlight = inflight.length;
  const oldest = queue.length > 0 ? (t - images[queue[0]].queued) / 1000 : 0;
  const running = taskState('RUNNING').length;
  let b = bins.get(minute);
  if (!b) {
    b = { maxVisible: 0, maxAge: 0, runSum: 0, n: 0, activity: false };
    bins.set(minute, b);
  }
  b.maxVisible = Math.max(b.maxVisible, visible);
  b.maxAge = Math.max(b.maxAge, oldest);
  b.runSum += running;
  b.n++;
  if (visible + inFlight > 0 || sent > 0) b.activity = true;

  // evaluation 6 s after each minute closes (CloudWatch publishes the previous minute)
  if (t > 0 && t % 60_000 === 6_000) {
    const prev = bins.get(minute - 1);
    if (prev) {
      if (prev.maxVisible > 0) {
        if (visibleAlarm !== 'ALARM') {
          visibleAlarm = 'ALARM';
          ev(t, { kind: 'alarm', name: 'uc15-dev-live-visible', state: 'ALARM' });
        }
        if (t - lastScale >= 60_000) {
          const to = Math.min(MAX_TASKS, desired + stepFor(prev.maxVisible));
          if (to !== desired) {
            ev(t, { kind: 'scale', lane: 'live', from: desired, to });
            desired = to;
            lastScale = t;
          }
        }
      } else if (visibleAlarm !== 'OK') {
        visibleAlarm = 'OK';
        ev(t, { kind: 'alarm', name: 'uc15-dev-live-visible', state: 'OK' });
      }
      // scale-in alarm: three consecutive minutes with nothing visible, in flight, or sent
      emptyMinutes = prev.activity || prev.maxVisible > 0 ? 0 : emptyMinutes + 1;
      if (emptyMinutes >= 3 && drainedAlarm !== 'ALARM') {
        drainedAlarm = 'ALARM';
        ev(t, { kind: 'alarm', name: 'uc15-dev-live-drained', state: 'ALARM' });
        if (desired !== 0) {
          ev(t, { kind: 'scale', lane: 'live', from: desired, to: 0 });
          desired = 0;
          lastScale = t;
        }
      }
    }
  }
  // reconcile desired -> tasks
  const live = tasks.filter((k) => k.state === 'PROVISIONING' || k.state === 'PENDING' || k.state === 'RUNNING');
  if (live.length < desired) for (let i = live.length; i < desired; i++) startTask(t);
  if (live.length > desired) {
    for (const k of live.slice(desired).reverse()) {
      k.state = 'DEACTIVATING';
      k.stopAt = t + 8000;
      ev(t, { kind: 'task', lane: 'live', task: k.id, state: 'DEACTIVATING', capacity: k.capacity, az: k.az });
    }
  }
  // sample
  if (t % SAMPLE === 0) {
    samples.push({
      t,
      live: { visible, in_flight: inFlight },
      dlq: { live: 0 },
      svc: { live: { desired, running: taskState('RUNNING').length, pending: taskState('PROVISIONING').length + taskState('PENDING').length } },
    });
  }
  // finished: everything processed, scale-in done, all tasks stopped
  if (nextImage >= images.length && queue.length === 0 && inflight.length === 0 && desired === 0 && tasks.every((k) => k.state === 'STOPPED')) {
    if (!doneAll) {
      doneAll = true;
      // keep sampling a short while so the chart shows the return to zero
      stopAt = t + 20_000;
    }
    if (t >= stopAt) break;
  }
  t += STEP;
}
const duration = Math.ceil(t / SAMPLE) * SAMPLE;

// ---- derived series --------------------------------------------------------------------------------------------
const minutes = [...bins.keys()].sort((a, b) => a - b);
const cw = {
  visible_1m: minutes.map((m) => [m * 60_000, bins.get(m).maxVisible]),
  oldest_age_1m: minutes.map((m) => [m * 60_000, Math.round(bins.get(m).maxAge)]),
  running_tasks_1m: minutes.map((m) => [m * 60_000, Number((bins.get(m).runSum / bins.get(m).n).toFixed(2))]),
};

const pct = (arr, p) => {
  const a = [...arr].sort((x, y) => x - y);
  const r = (p / 100) * (a.length - 1);
  const lo = Math.floor(r);
  const hi = Math.ceil(r);
  return Math.round(a[lo] + (a[hi] - a[lo]) * (r - lo));
};
const doneImgs = images.filter((i) => !i.rejected);
const e2e = images.map((i) => i.done - i.uploaded);
const proc = images.map((i) => i.ms);
const taskSeconds = tasks.reduce((s, k) => s + ((k.stoppedAt ?? duration) - k.created) / 1000, 0);
const spotSeconds = tasks.filter((k) => k.capacity === 'FARGATE_SPOT').reduce((s, k) => s + ((k.stoppedAt ?? duration) - k.created) / 1000, 0);
const hourPrice = 0.5 * PRICE.vcpu + 1 * PRICE.gb;
const usd = ((taskSeconds - spotSeconds) / 3600) * hourPrice + (spotSeconds / 3600) * hourPrice * (1 - PRICE.spot);
const firstAlarm = events.find((e) => e.kind === 'alarm' && e.state === 'ALARM');
const firstRunning = events.find((e) => e.kind === 'task' && e.state === 'RUNNING');
const lastDone = Math.max(...images.map((i) => i.done));
const lastStopped = Math.max(...tasks.map((k) => k.stoppedAt ?? 0));
const peakTasks = Math.max(...samples.map((s) => s.svc.live.running));
const perSec = new Map();
for (const i of images) perSec.set(Math.floor(i.done / 1000), (perSec.get(Math.floor(i.done / 1000)) ?? 0) + 1);

const params = {
  fixture: true,
  count: COUNT,
  concurrency: 64,
  scaling_mode: 'step_visible',
  malware_gate: false,
  task_cpu: 512,
  task_mem: 1024,
  engine: 'vips',
  git_sha: 'fixture0000000',
};
const imageStats = { accepted: COUNT, done: doneImgs.length, rejected: images.length - doneImgs.length, failed: 0, lost: 0 };
const latency = {
  e2e: { p50: pct(e2e, 50), p95: pct(e2e, 95), p99: pct(e2e, 99) },
  processing: { p50: pct(proc, 50), p95: pct(proc, 95) },
};
const cost = { task_seconds: Math.round(taskSeconds), usd_estimate: Number(usd.toFixed(4)), per_1000_images_usd: Number(((usd / doneImgs.length) * 1000).toFixed(4)) };

const timeline = {
  schema: 1,
  run_id: RUN,
  experiment: 'E2',
  started_at: new Date(START).toISOString(),
  ended_at: new Date(START + duration).toISOString(),
  params,
  samples,
  cw,
  events,
  images: imageStats,
  latency_ms: latency,
  cost,
};
const summary = {
  schema: 1,
  run_id: RUN,
  experiment: 'E2',
  params,
  images: imageStats,
  latency_ms: latency,
  cost,
  kpis: {
    first_alarm_s: firstAlarm ? firstAlarm.t / 1000 : null,
    first_running_s: firstRunning ? firstRunning.t / 1000 : null,
    peak_tasks: peakTasks,
    peak_throughput_img_s: Math.max(...perSec.values()),
    drain_s: Math.round((lastDone - BURST_TO) / 1000),
    back_to_zero_s: Math.round(lastStopped / 1000),
    task_minutes: Number((taskSeconds / 60).toFixed(1)),
  },
};

const csvRows = images
  .slice()
  .sort((a, b) => a.accepted - b.accepted)
  .map((i) =>
    [
      i.id,
      i.rejected ? 'REJECTED' : 'DONE',
      i.rejected ? 'UNSUPPORTED_FORMAT' : '',
      START + i.accepted,
      START + i.uploaded,
      '',
      START + i.queued,
      START + i.picked,
      START + i.written,
      START + i.done,
      i.picked - i.queued,
      i.ms,
      i.done - i.uploaded,
      i.bytesIn,
      i.bytesOut,
      i.capacity,
      'ARM64',
    ].join(','),
  );
const csv = ['image_id,status,reason_code,t_accepted,t_uploaded,t_scanned,t_queued,t_picked,t_written,t_done,queue_wait_ms,processing_ms,end_to_end_ms,bytes_in,bytes_out,worker_capacity,worker_arch', ...csvRows].join('\n') + '\n';

const config = {
  region: 'ap-south-1',
  api_base: null,
  cdn_base: '',
  ws_url: null,
  env: 'fixture',
  stations: {
    queue: { visibility_timeout_s: 120, max_receive_count: 3, dlq_retention_days: 14 },
    workers: { cpu: 512, memory: 1024, arch: 'ARM64', capacity: 'FARGATE_SPOT:3,FARGATE:1', min: 0, max: MAX_TASKS, scaling_mode: 'step_visible', steps: '+1/+2/+4/+8' },
    upload: { max_bytes: 15728640, types: ['image/jpeg', 'image/png', 'image/webp'] },
    gate: { enabled: false },
  },
  pricing: { fargate_arm_vcpu_hour: PRICE.vcpu, fargate_arm_gb_hour: PRICE.gb, spot_discount_assumed: PRICE.spot },
};
const build = {
  commit: 'fixture0000000000000000000000000000000000',
  image_tag: 'sha-fixture00000',
  image_digest: `sha256:${'0'.repeat(64)}`,
  env: 'fixture',
  strategy: 'rolling (100/200, circuit breaker + alarm rollback)',
  task_definitions: [
    { service: 'uc15-dev-live', task_definition: 'arn:aws:ecs:ap-south-1:000000000000:task-definition/uc15-dev-live:0' },
    { service: 'uc15-dev-backfill', task_definition: 'arn:aws:ecs:ap-south-1:000000000000:task-definition/uc15-dev-backfill:0' },
  ],
  smoke: 'PASS',
  deployed_at: new Date(START - 3_600_000).toISOString(),
  run_url: 'https://github.com/something1703/thumbflow/actions/runs/0',
  duration_s: 214,
  rolled_back: false,
};

const w = (path, data) => writeFileSync(join(out, path), typeof data === 'string' ? data : `${JSON.stringify(data)}\n`);
w(`runs/${RUN}/timeline.json`, timeline);
w(`runs/${RUN}/summary.json`, summary);
w(`runs/${RUN}/images.csv`, csv);
w('config.json', config);
w('build.json', build);

console.log(`fixture ${RUN}: ${duration / 1000} s, ${samples.length} samples, ${events.length} events, ${COUNT} images, peak ${peakTasks} tasks, ${imageStats.done} done`);
