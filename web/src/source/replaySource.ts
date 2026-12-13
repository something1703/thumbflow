import { parseImagesCsv } from '../lib/csv';
import { parseTimeline } from '../lib/contracts';
import { toPipelineEvent } from '../lib/events';
import { outcomeOf, runDuration, sampleToStats } from '../lib/series';
import type { BatchEvent, BatchSample, ImageEvent, ImageRow, PipelineEvent, Stats, Timeline } from '../lib/types';
import { ReplayClock } from './replayClock';
import { Emitter, type ConnectionInfo, type PipelineSource, type SourceClock, type Unsubscribe } from './types';

export interface ReplayDeps {
  /** real-time source in ms (performance.now); injectable for tests */
  now?: () => number;
  /** set false in tests to drive `tick()` by hand */
  autoStart?: boolean;
}

/** Longest real-time gap one frame may represent. A backgrounded tab must not fast-forward the run on return. */
const MAX_FRAME_MS = 250;
/** Batch messages are synthesised per this much virtual time, mirroring the broadcaster's 1 s window. */
const BATCH_WINDOW_MS = 1000;

/**
 * A recorded run, played through the same callbacks as live data. `runs/<run_id>/timeline.json` is loaded eagerly,
 * `images.csv` lazily (the UI is fully usable without it; only the throughput numbers and the latency/outcome charts
 * need it). After load no network access is needed.
 */
export class ReplaySource implements PipelineSource {
  readonly kind = 'replay' as const;
  readonly clockModel: ReplayClock;
  readonly duration: number;
  private startedAt: number;

  private stats = new Emitter<[Stats]>();
  private events = new Emitter<[PipelineEvent]>();
  private resets = new Emitter<[]>();
  private conns = new Emitter<[ConnectionInfo]>();
  private changes = new Emitter<[]>();

  private rows: ImageRow[] | null = null;
  /** images sorted by t_done for window counting */
  private done: ImageRow[] = [];
  private lastEmitted = -1;
  private lastBatchT = 0;
  private raf: number | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private lastReal = 0;
  private readonly now: () => number;
  private readonly autoStart: boolean;
  private readonly cleanEvents: PipelineEvent[];

  constructor(
    readonly timeline: Timeline,
    images: ImageRow[] | null = null,
    deps: ReplayDeps = {},
  ) {
    this.duration = runDuration(timeline);
    this.clockModel = new ReplayClock(this.duration);
    this.startedAt = Date.parse(timeline.started_at);
    this.now = deps.now ?? (() => performance.now());
    this.autoStart = deps.autoStart ?? true;
    this.cleanEvents = timeline.events
      .map((e) => toPipelineEvent(e))
      .filter((e): e is PipelineEvent => e !== null);
    if (images) this.setImages(images);
  }

  /** Fetch and validate a run. images.csv is requested after timeline.json and never blocks or fails the load. */
  static async load(
    runId: string,
    base = '',
    fetchFn: typeof fetch = (...a) => fetch(...a),
    deps: ReplayDeps = {},
  ): Promise<ReplaySource> {
    const res = await fetchFn(`${base}/runs/${encodeURIComponent(runId)}/timeline.json`);
    if (!res.ok) throw new Error(`run "${runId}": timeline.json returned ${res.status}`);
    const src = new ReplaySource(parseTimeline(await res.json()), null, deps);
    void src.loadImages(`${base}/runs/${encodeURIComponent(runId)}/images.csv`, fetchFn);
    return src;
  }

  /** @returns true when rows arrived */
  async loadImages(url: string, fetchFn: typeof fetch = (...a) => fetch(...a)): Promise<boolean> {
    try {
      const res = await fetchFn(url);
      if (!res.ok) return false;
      this.setImages(parseImagesCsv(await res.text(), this.startedAt));
      return true;
    } catch {
      return false; // optional file; the UI says "no per-image data" where it matters
    }
  }

  private setImages(rows: ImageRow[]): void {
    this.rows = rows;
    this.done = rows
      .filter((r) => r.t_done !== undefined && outcomeOf(r.status) !== null)
      .sort((a, b) => (a.t_done as number) - (b.t_done as number));
    this.changes.emit();
  }

  get images(): ImageRow[] | null {
    return this.rows;
  }

  // ---- PipelineSource ------------------------------------------------------------------------------------------
  subscribeStats(cb: (s: Stats) => void): Unsubscribe {
    return this.stats.on(cb);
  }
  subscribeEvents(cb: (e: PipelineEvent) => void): Unsubscribe {
    return this.events.on(cb);
  }
  subscribeImage(_id: string, _cb: (e: ImageEvent) => void): Unsubscribe {
    return () => undefined; // a recording has no per-image topics
  }
  subscribeReset(cb: () => void): Unsubscribe {
    return this.resets.on(cb);
  }
  subscribeConnection(cb: (c: ConnectionInfo) => void): Unsubscribe {
    cb({ state: 'open', attempt: 0 });
    return this.conns.on(cb);
  }
  /** play state, speed, seek and late data (images.csv) changes; never fires per frame */
  subscribeChange(cb: () => void): Unsubscribe {
    return this.changes.on(cb);
  }
  clock(): SourceClock {
    return { now: this.clockModel.t, mode: 'replay', speed: this.clockModel.speed };
  }

  start(): void {
    if (!this.autoStart || this.raf !== null || this.timer !== null) return;
    this.lastReal = this.now();
    const frame = (): void => {
      this.tick(this.now());
      this.raf = requestAnimationFrame(frame);
    };
    if (typeof requestAnimationFrame === 'function') this.raf = requestAnimationFrame(frame);
    else this.timer = setInterval(() => this.tick(this.now()), 16);
    // Emit the initial snapshot so the screens have numbers before Play is pressed.
    this.snapshot();
  }
  stop(): void {
    if (this.raf !== null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this.raf);
    if (this.timer !== null) clearInterval(this.timer);
    this.raf = null;
    this.timer = null;
  }

  // ---- controls ------------------------------------------------------------------------------------------------
  play(): void {
    this.lastReal = this.now();
    this.clockModel.play();
    if (this.clockModel.t === 0) this.snapshot();
    this.changes.emit();
  }
  pause(): void {
    this.clockModel.pause();
    this.changes.emit();
  }
  toggle(): void {
    if (this.clockModel.playing) this.pause();
    else this.play();
  }
  setSpeed(s: number): void {
    this.clockModel.setSpeed(s);
    this.changes.emit();
  }
  stepSpeed(dir: 1 | -1): void {
    this.clockModel.stepSpeed(dir);
    this.changes.emit();
  }
  seek(t: number): void {
    this.clockModel.seek(t);
    this.snapshot();
    this.changes.emit();
  }
  /** Time of the next (dir 1) or previous (dir -1) non-minor marker relative to the current position. */
  markerTime(dir: 1 | -1, times: number[]): number | undefined {
    const t = this.clockModel.t;
    return dir === 1 ? times.find((x) => x > t + 500) : [...times].reverse().find((x) => x < t - 500);
  }

  /**
   * Advance by the real time elapsed since the last call and emit everything that fell inside the virtual interval.
   * Public so tests (and the driver) call exactly one code path.
   */
  tick(real: number): void {
    const dt = Math.min(Math.max(0, real - this.lastReal), MAX_FRAME_MS);
    this.lastReal = real;
    const was = this.clockModel.playing;
    const iv = this.clockModel.advance(dt);
    if (iv) this.emitInterval(iv.from, iv.to);
    if (was && !this.clockModel.playing) this.changes.emit(); // reached the end
  }

  private emitInterval(from: number, to: number): void {
    for (const s of this.timeline.samples) {
      if (s.t > from && s.t <= to) this.stats.emit(sampleToStats(s, this.timeline.params));
      else if (s.t > to) break;
    }
    this.cleanEvents.forEach((e) => {
      if (e.ts > from && e.ts <= to) this.events.emit(e);
    });
    if (to - this.lastBatchT >= BATCH_WINDOW_MS || to >= this.duration) {
      const b = this.batchBetween(this.lastBatchT, to);
      this.lastBatchT = to;
      if (b) this.events.emit(b);
    }
    this.lastEmitted = to;
  }

  /** Reset consumers, then replay state up to the clock: last sample, every event, cumulative counts. */
  private snapshot(): void {
    const t = this.clockModel.t;
    this.resets.emit();
    this.lastBatchT = t;
    this.lastEmitted = t;
    let last: Timeline['samples'][number] | undefined;
    for (const s of this.timeline.samples) {
      if (s.t <= t) last = s;
      else break;
    }
    if (last) this.stats.emit(sampleToStats(last, this.timeline.params));
    this.cleanEvents.forEach((e) => {
      if (e.ts <= t) this.events.emit(e);
    });
    const cum = this.batchBetween(-1, t, true);
    if (cum) this.events.emit(cum);
  }

  /** Images that finished in (from, to] as one `batch` message (contract §10). */
  private batchBetween(from: number, to: number, cumulative = false): BatchEvent | null {
    if (this.done.length === 0) return null;
    const counts: BatchEvent['counts'] = {};
    const samples: BatchSample[] = [];
    let n = 0;
    // binary search for the first row with t_done > from
    let lo = 0;
    let hi = this.done.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if ((this.done[mid]?.t_done as number) > from) hi = mid;
      else lo = mid + 1;
    }
    for (let i = lo; i < this.done.length; i++) {
      const r = this.done[i];
      if ((r.t_done as number) > to) break;
      const k = outcomeOf(r.status);
      if (!k) continue;
      const key = k === 'error' ? 'failed' : k;
      counts[key] = (counts[key] ?? 0) + 1;
      n++;
      if (!cumulative && samples.length < 20) {
        const s: BatchSample = { id: r.image_id, status: r.status };
        if (r.end_to_end_ms !== undefined) s.e2e_ms = r.end_to_end_ms;
        samples.push(s);
      }
    }
    if (n === 0) return null;
    const ev: BatchEvent = { type: 'batch', ts: to, counts };
    if (cumulative) ev.cumulative = true;
    else ev.samples = samples;
    return ev;
  }

  /** for tests */
  get position(): number {
    return this.lastEmitted;
  }
}
