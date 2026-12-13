import type { Config, ImageEvent, PipelineEvent, Stats } from '../lib/types';
import { Emitter, type ConnectionInfo, type ConnectionState, type PipelineSource, type SourceClock, type Unsubscribe } from './types';

export const STATS_INTERVAL_MS = 2000;
const BACKOFF_BASE_MS = 1000;
const BACKOFF_MAX_MS = 30_000;

/** Reconnect delay: exponential with a cap, jittered into [50 %, 100 %] so 60 viewers do not reconnect in lockstep. */
export function backoffDelay(attempt: number, random: () => number = Math.random): number {
  const exp = Math.min(BACKOFF_MAX_MS, BACKOFF_BASE_MS * 2 ** Math.max(0, attempt));
  return Math.round(exp * (0.5 + random() * 0.5));
}

const KNOWN = new Set(['image', 'batch', 'task', 'alarm', 'service']);

/** Parse one WebSocket frame. Anything that is not a contract-§10 message (wrong version, unknown type) is dropped. */
export function parseMessage(data: unknown, nowMs: number): PipelineEvent | null {
  if (typeof data !== 'string') return null;
  let raw: unknown;
  try {
    raw = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof raw !== 'object' || raw === null) return null;
  const m = raw as Record<string, unknown>;
  if (m.v !== 1 || typeof m.type !== 'string' || !KNOWN.has(m.type)) return null;
  const ts = typeof m.ts === 'number' && Number.isFinite(m.ts) ? m.ts : nowMs;
  if (m.type === 'image' && typeof m.id !== 'string') return null;
  if (m.type === 'batch' && (typeof m.counts !== 'object' || m.counts === null)) return null;
  if (m.type === 'task' && typeof m.task !== 'string') return null;
  if (m.type === 'alarm' && typeof m.name !== 'string') return null;
  return { ...m, ts } as unknown as PipelineEvent;
}

export interface WebSocketLike {
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
  onclose: ((ev: unknown) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  close(): void;
}
export type WebSocketFactory = (url: string) => WebSocketLike;

export interface LiveDeps {
  fetch?: typeof fetch;
  webSocket?: WebSocketFactory;
  setTimeout?: (fn: () => void, ms: number) => unknown;
  clearTimeout?: (h: unknown) => void;
  random?: () => number;
  now?: () => number;
}

/** One WebSocket topic with automatic reconnect. */
class TopicSocket {
  private ws: WebSocketLike | null = null;
  private timer: unknown = null;
  private closed = false;
  attempt = 0;
  state: ConnectionState = 'idle';

  constructor(
    private readonly url: string,
    private readonly d: Required<Pick<LiveDeps, 'webSocket' | 'setTimeout' | 'clearTimeout' | 'random'>>,
    private readonly onMessage: (data: unknown) => void,
    private readonly onState: () => void,
  ) {}

  open(): void {
    this.closed = false;
    this.state = this.attempt === 0 ? 'connecting' : 'reconnecting';
    this.onState();
    let ws: WebSocketLike;
    try {
      ws = this.d.webSocket(this.url);
    } catch {
      this.retry();
      return;
    }
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      this.state = 'open';
      this.onState();
    };
    ws.onmessage = (ev) => this.onMessage(ev.data);
    ws.onclose = () => {
      if (this.ws === ws) this.retry();
    };
    ws.onerror = () => undefined; // onclose follows and drives the retry
  }

  private retry(): void {
    this.ws = null;
    if (this.closed) return;
    this.attempt++;
    this.state = 'reconnecting';
    this.onState();
    this.timer = this.d.setTimeout(() => this.open(), backoffDelay(this.attempt - 1, this.d.random));
  }

  close(): void {
    this.closed = true;
    if (this.timer !== null) this.d.clearTimeout(this.timer);
    this.timer = null;
    const ws = this.ws;
    this.ws = null;
    if (ws) {
      ws.onclose = null;
      ws.close();
    }
    this.state = 'idle';
  }
}

/** Live data: GET {api_base}/v1/stats every 2 s, WebSocket topics `firehose` and `image:<id>`. */
export class LiveSource implements PipelineSource {
  readonly kind = 'live' as const;
  private stats = new Emitter<[Stats]>();
  private events = new Emitter<[PipelineEvent]>();
  private resets = new Emitter<[]>();
  private conns = new Emitter<[ConnectionInfo]>();
  private images = new Map<string, { sock: TopicSocket; em: Emitter<[ImageEvent]> }>();
  private firehose: TopicSocket | null = null;
  private statsTimer: unknown = null;
  private statsFailures = 0;
  private statsState: ConnectionState = 'idle';
  private started = false;
  private bootMs: number;
  private readonly d: Required<LiveDeps>;
  private lastConn = '';

  constructor(
    private readonly cfg: Pick<Config, 'api_base' | 'ws_url'>,
    deps: LiveDeps = {},
  ) {
    this.d = {
      fetch: deps.fetch ?? ((...a: Parameters<typeof fetch>) => fetch(...a)),
      webSocket: deps.webSocket ?? ((u) => new WebSocket(u) as unknown as WebSocketLike),
      setTimeout: deps.setTimeout ?? ((fn, ms) => setTimeout(fn, ms)),
      clearTimeout: deps.clearTimeout ?? ((h) => clearTimeout(h as ReturnType<typeof setTimeout>)),
      random: deps.random ?? Math.random,
      now: deps.now ?? (() => Date.now()),
    };
    this.bootMs = this.d.now();
  }

  // ---- PipelineSource ------------------------------------------------------------------------------------------
  subscribeStats(cb: (s: Stats) => void): Unsubscribe {
    return this.stats.on(cb);
  }
  subscribeEvents(cb: (e: PipelineEvent) => void): Unsubscribe {
    const off = this.events.on(cb);
    this.ensureFirehose();
    return () => {
      off();
      if (this.events.size === 0 && this.firehose) {
        this.firehose.close();
        this.firehose = null;
        this.publishConnection();
      }
    };
  }
  subscribeImage(id: string, cb: (e: ImageEvent) => void): Unsubscribe {
    if (!this.cfg.ws_url) return () => undefined; // no WebSocket in this environment: callers fall back to polling
    let entry = this.images.get(id);
    if (!entry) {
      const em = new Emitter<[ImageEvent]>();
      const sock = this.makeSocket(`image:${id}`, (data) => {
        const m = parseMessage(data, this.d.now());
        if (m?.type === 'image' && m.id === id) em.emit(m);
      });
      entry = { sock, em };
      this.images.set(id, entry);
      sock.open();
    }
    const off = entry.em.on(cb);
    return () => {
      off();
      const e = this.images.get(id);
      if (e && e.em.size === 0) {
        e.sock.close();
        this.images.delete(id);
      }
    };
  }
  subscribeReset(cb: () => void): Unsubscribe {
    return this.resets.on(cb);
  }
  subscribeConnection(cb: (c: ConnectionInfo) => void): Unsubscribe {
    cb(this.connection());
    return this.conns.on(cb);
  }
  clock(): SourceClock {
    return { now: this.d.now(), mode: 'live', speed: 1 };
  }
  /** ms since this source was created (the top bar's T+ clock in live mode) */
  elapsed(): number {
    return this.d.now() - this.bootMs;
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    if (this.cfg.api_base !== null) {
      this.statsState = 'connecting';
      void this.pollStats();
    }
    if (this.events.size > 0) this.ensureFirehose();
    this.publishConnection();
  }

  stop(): void {
    this.started = false;
    if (this.statsTimer !== null) this.d.clearTimeout(this.statsTimer);
    this.statsTimer = null;
    this.firehose?.close();
    this.firehose = null;
    for (const e of this.images.values()) e.sock.close();
    this.images.clear();
    this.statsState = 'idle';
    this.publishConnection();
  }

  // ---- internals -----------------------------------------------------------------------------------------------
  private socketUrl(topic: string): string {
    const base = this.cfg.ws_url ?? '';
    return `${base}${base.includes('?') ? '&' : '?'}topic=${encodeURIComponent(topic)}`;
  }

  private makeSocket(topic: string, onMessage: (data: unknown) => void): TopicSocket {
    return new TopicSocket(this.socketUrl(topic), this.d, onMessage, () => this.publishConnection());
  }

  private ensureFirehose(): void {
    if (!this.started || this.firehose || !this.cfg.ws_url) return;
    this.firehose = this.makeSocket('firehose', (data) => {
      const m = parseMessage(data, this.d.now());
      if (m && m.type !== 'image') this.events.emit(m);
    });
    this.firehose.open();
  }

  private async pollStats(): Promise<void> {
    const base = this.cfg.api_base ?? '';
    try {
      const res = await this.d.fetch(`${base}/v1/stats`, { headers: { accept: 'application/json' } });
      if (!res.ok) throw new Error(`stats ${res.status}`);
      const body = (await res.json()) as Stats;
      this.statsFailures = 0;
      this.statsState = 'open';
      this.stats.emit(body);
    } catch {
      this.statsFailures++;
      this.statsState = 'reconnecting';
    }
    this.publishConnection();
    if (!this.started) return;
    const wait =
      this.statsFailures === 0
        ? STATS_INTERVAL_MS
        : backoffDelay(this.statsFailures - 1, this.d.random);
    this.statsTimer = this.d.setTimeout(() => void this.pollStats(), wait);
  }

  /** Worst state wins: one broken channel means "reconnecting" in the top bar. */
  connection(): ConnectionInfo {
    const parts: { state: ConnectionState; attempt: number }[] = [];
    if (this.cfg.api_base !== null && this.started) parts.push({ state: this.statsState, attempt: this.statsFailures });
    if (this.firehose) parts.push({ state: this.firehose.state, attempt: this.firehose.attempt });
    const worst = parts.find((p) => p.state === 'reconnecting') ?? parts.find((p) => p.state === 'connecting');
    if (worst) return { state: worst.state, attempt: worst.attempt };
    return parts.length > 0 ? { state: 'open', attempt: 0 } : { state: 'idle', attempt: 0 };
  }

  private publishConnection(): void {
    const c = this.connection();
    const key = `${c.state}:${c.attempt}`;
    if (key === this.lastConn) return;
    this.lastConn = key;
    this.conns.emit(c);
  }
}
