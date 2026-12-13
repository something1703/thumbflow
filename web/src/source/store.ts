import { RateModel, type Rates } from '../lib/rates';
import { buildSlots, TaskTracker, type Slot } from '../lib/slots';
import { isTickerEvent, tickerText } from '../lib/events';
import type { PipelineEvent, Stats } from '../lib/types';
import type { ConnectionInfo, PipelineSource } from './types';

export interface TickerEntry {
  id: number;
  /** source time of the event (replay: ms since start, live: epoch ms) */
  ts: number;
  text: string;
  /** scaling activity, alarms in ALARM, DLQ arrivals, draining: the only things drawn in the signal colour */
  attention: boolean;
  /** events of the same kind in the same couple of seconds are one line: "8 tasks RUNNING" */
  group?: { key: string; count: number; label: (n: number) => string };
}

export interface Counters {
  done: number;
  rejected: number;
  failed: number;
  duplicate: number;
}

export interface HistoryPoint {
  /** ms since the first sample the store saw */
  t: number;
  visible: number;
  in_flight: number;
  desired: number;
  running: number;
  pending: number;
  dlq: number;
}

export interface PipelineState {
  stats: Stats | null;
  counters: Counters;
  rates: Rates;
  slots: Slot[];
  backfillSlots: Slot[];
  ticker: TickerEntry[];
  alarms: Record<string, string>;
  history: HistoryPoint[];
  /** live only: non-batch events with t relative to the first sample, for timeline markers */
  liveEvents: { t: number; event: PipelineEvent }[];
  connection: ConnectionInfo;
  /** latest e2e samples from batch messages (ms) */
  recentE2e: number[];
  seq: number;
}

const TICKER_LEN = 6;
const GROUP_WINDOW_MS = 3000;
const HISTORY_MAX = 1800;
const EVENTS_MAX = 300;

const zero = (): Counters => ({ done: 0, rejected: 0, failed: 0, duplicate: 0 });

/**
 * Folds a PipelineSource into one immutable snapshot. Messages mutate private state; subscribers are told at most once
 * per animation frame (04-ui-spec §3: "no global re-render on every message"). `useSyncExternalStore` reads
 * `getSnapshot()`.
 */
export class PipelineStore {
  private listeners = new Set<() => void>();
  private offs: (() => void)[] = [];
  private tracker = new TaskTracker();
  private rateModel = new RateModel();
  private counters = zero();
  private stats: Stats | null = null;
  private ticker: TickerEntry[] = [];
  private alarms: Record<string, string> = {};
  private history: HistoryPoint[] = [];
  private liveEvents: { t: number; event: PipelineEvent }[] = [];
  private recentE2e: number[] = [];
  private firstTs: number | null = null;
  private connection: ConnectionInfo = { state: 'idle', attempt: 0 };
  private lastDlq = 0;
  private nextId = 1;
  private seq = 0;
  private dirty = false;
  private frame: number | null = null;
  private snapshot: PipelineState;
  private source: PipelineSource | null = null;

  constructor(private readonly maxTasks: number) {
    this.snapshot = this.build();
  }

  attach(source: PipelineSource): void {
    this.detach();
    this.source = source;
    this.reset();
    this.offs = [
      source.subscribeReset(() => this.reset()),
      source.subscribeStats((s) => this.onStats(s)),
      source.subscribeEvents((e) => this.onEvent(e)),
      source.subscribeConnection((c) => {
        this.connection = c;
        this.markDirty();
      }),
    ];
  }

  detach(): void {
    this.offs.forEach((o) => o());
    this.offs = [];
    this.source = null;
    if (this.frame !== null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this.frame);
    this.frame = null;
  }

  subscribe = (cb: () => void): (() => void) => {
    this.listeners.add(cb);
    return () => {
      this.listeners.delete(cb);
    };
  };

  getSnapshot = (): PipelineState => this.snapshot;

  /** Current throughput in images per second of source time (the Map multiplies by replay speed). */
  currentRates(): Rates {
    return this.rateModel.rates(this.source?.clock().now ?? 0);
  }

  /** Publish now (tests, and the frame callback). */
  flush(): void {
    this.frame = null;
    if (!this.dirty) return;
    this.dirty = false;
    this.snapshot = this.build();
    this.listeners.forEach((l) => l());
  }

  // ---- inputs --------------------------------------------------------------------------------------------------
  private reset(): void {
    this.tracker.reset();
    this.rateModel.reset();
    this.counters = zero();
    this.ticker = [];
    this.alarms = {};
    this.history = [];
    this.liveEvents = [];
    this.recentE2e = [];
    this.firstTs = null;
    this.stats = null;
    this.lastDlq = 0;
    this.markDirty();
  }

  onStats(s: Stats): void {
    this.firstTs ??= s.ts;
    const dlq = s.queues.live_dlq.visible;
    if (dlq > this.lastDlq) this.pushTicker(s.ts, `DLQ +${dlq - this.lastDlq} · ${dlq} in dead-letter queue`, true);
    this.lastDlq = dlq;
    this.stats = s;
    this.rateModel.addBacklog(s.ts, s.queues.live.visible + (s.queues.live.in_flight ?? 0));
    const sv = s.services.live;
    this.history.push({
      t: s.ts - this.firstTs,
      visible: s.queues.live.visible,
      in_flight: s.queues.live.in_flight ?? 0,
      desired: sv.desired,
      running: sv.running,
      pending: sv.pending,
      dlq,
    });
    if (this.history.length > HISTORY_MAX) this.history.splice(0, this.history.length - HISTORY_MAX);
    this.markDirty();
  }

  onEvent(e: PipelineEvent): void {
    switch (e.type) {
      case 'batch': {
        this.counters.done += e.counts.done ?? 0;
        this.counters.rejected += e.counts.rejected ?? 0;
        this.counters.failed += e.counts.failed ?? 0;
        this.counters.duplicate += e.counts.duplicate ?? 0;
        if (!e.cumulative) this.rateModel.addCompletions(e.ts, (e.counts.done ?? 0) + (e.counts.rejected ?? 0));
        for (const s of e.samples ?? []) {
          if (s.e2e_ms !== undefined) this.recentE2e.push(s.e2e_ms);
        }
        if (this.recentE2e.length > 200) this.recentE2e.splice(0, this.recentE2e.length - 200);
        break;
      }
      case 'task':
        this.tracker.apply(e);
        break;
      case 'alarm':
        this.alarms[e.name] = e.state;
        break;
      default:
        break;
    }
    if (isTickerEvent(e)) {
      const attention =
        (e.type === 'alarm' && e.state === 'ALARM') ||
        e.type === 'service' ||
        (e.type === 'task' && (e.last === 'DEACTIVATING' || e.last === 'STOPPING')) ||
        e.type === 'fis';
      // PROVISIONING and PENDING only move slots on the grid; a ticker line per container would bury the real events
      const quiet = e.type === 'task' && !['RUNNING', 'DEACTIVATING', 'STOPPING'].includes(e.last);
      if (!quiet) {
        if (e.type === 'task') this.pushGrouped(e.ts, tickerText(e), attention, `task:${e.last}`, (n) => `${n} tasks ${e.last}`);
        else this.pushTicker(e.ts, tickerText(e), attention);
      }
      this.firstTs ??= e.ts;
      this.liveEvents.push({ t: e.ts - this.firstTs, event: e });
      if (this.liveEvents.length > EVENTS_MAX) this.liveEvents.splice(0, this.liveEvents.length - EVENTS_MAX);
    }
    this.markDirty();
  }

  private pushTicker(ts: number, text: string, attention: boolean, group?: TickerEntry['group']): void {
    this.ticker.unshift({ id: this.nextId++, ts, text, attention, ...(group ? { group } : {}) });
    if (this.ticker.length > TICKER_LEN) this.ticker.length = TICKER_LEN;
  }

  private pushGrouped(ts: number, text: string, attention: boolean, key: string, label: (n: number) => string): void {
    const top = this.ticker[0];
    if (top?.group?.key === key && ts - top.ts <= GROUP_WINDOW_MS) {
      const count = top.group.count + 1;
      this.ticker[0] = { ...top, ts, text: label(count), group: { ...top.group, count } };
      return;
    }
    this.pushTicker(ts, text, attention, { key, count: 1, label });
  }

  private markDirty(): void {
    this.dirty = true;
    if (this.frame !== null) return;
    if (typeof requestAnimationFrame === 'function') this.frame = requestAnimationFrame(() => this.flush());
  }

  private build(): PipelineState {
    const tracked = this.tracker.all();
    const now = this.source?.clock().now ?? 0;
    return {
      stats: this.stats,
      counters: { ...this.counters },
      rates: this.rateModel.rates(now),
      slots: buildSlots(this.maxTasks, tracked, this.stats?.services.live, 'live'),
      backfillSlots: this.stats?.services.backfill ? buildSlots(this.maxTasks, tracked, this.stats.services.backfill, 'backfill') : [],
      ticker: [...this.ticker],
      alarms: { ...this.alarms },
      history: [...this.history],
      liveEvents: [...this.liveEvents],
      connection: this.connection,
      recentE2e: [...this.recentE2e],
      seq: ++this.seq,
    };
  }
}
