import { describe, expect, it } from 'vitest';
import type { PipelineEvent, Stats } from '../lib/types';
import { PipelineStore } from './store';
import { Emitter, type ConnectionInfo, type PipelineSource } from './types';

class FakeSource implements PipelineSource {
  readonly kind = 'live' as const;
  stats = new Emitter<[Stats]>();
  events = new Emitter<[PipelineEvent]>();
  resets = new Emitter<[]>();
  conns = new Emitter<[ConnectionInfo]>();
  now = 0;
  subscribeStats = (cb: (s: Stats) => void) => this.stats.on(cb);
  subscribeEvents = (cb: (e: PipelineEvent) => void) => this.events.on(cb);
  subscribeImage = () => () => undefined;
  subscribeReset = (cb: () => void) => this.resets.on(cb);
  subscribeConnection = (cb: (c: ConnectionInfo) => void) => this.conns.on(cb);
  clock = () => ({ now: this.now, mode: 'live' as const, speed: 1 });
  start = () => undefined;
  stop = () => undefined;
}

const stats = (ts: number, visible: number, running: number, dlq = 0, pending = 0): Stats => ({
  ts,
  queues: { live: { visible, in_flight: 0, delayed: 0 }, live_dlq: { visible: dlq } },
  services: { live: { desired: running + pending, running, pending } },
});

function setup() {
  const src = new FakeSource();
  const store = new PipelineStore(10);
  store.attach(src);
  return { src, store };
}

describe('PipelineStore', () => {
  it('holds the latest stats and publishes only on flush (one notification per batch of messages)', () => {
    const { src, store } = setup();
    let notified = 0;
    store.subscribe(() => notified++);
    src.stats.emit(stats(1000, 50, 0));
    src.stats.emit(stats(3000, 80, 2));
    src.events.emit({ type: 'batch', ts: 3000, counts: { done: 4 } });
    expect(notified).toBe(0);
    store.flush();
    expect(notified).toBe(1);
    const s = store.getSnapshot();
    expect(s.stats?.queues.live.visible).toBe(80);
    expect(s.counters.done).toBe(4);
  });

  it('snapshots are immutable between flushes', () => {
    const { src, store } = setup();
    src.stats.emit(stats(1, 1, 0));
    store.flush();
    const a = store.getSnapshot();
    src.stats.emit(stats(2, 2, 0));
    expect(store.getSnapshot()).toBe(a);
    store.flush();
    expect(store.getSnapshot()).not.toBe(a);
    expect(a.stats?.queues.live.visible).toBe(1);
  });

  it('accumulates counters across batches and keeps e2e samples', () => {
    const { src, store } = setup();
    src.events.emit({ type: 'batch', ts: 1, counts: { done: 3, rejected: 1 }, samples: [{ id: 'a', status: 'DONE', e2e_ms: 1200 }] });
    src.events.emit({ type: 'batch', ts: 2, counts: { done: 2, failed: 1 } });
    store.flush();
    const s = store.getSnapshot();
    expect(s.counters).toEqual({ done: 5, rejected: 1, failed: 1, duplicate: 0 });
    expect(s.recentE2e).toEqual([1200]);
  });

  it('a cumulative batch (after a replay seek) does not look like a throughput spike', () => {
    const { src, store } = setup();
    src.now = 100_000;
    src.events.emit({ type: 'batch', ts: 100_000, counts: { done: 5000 }, cumulative: true });
    store.flush();
    expect(store.getSnapshot().counters.done).toBe(5000);
    expect(store.getSnapshot().rates.done).toBe(0);
  });

  it('reset clears derived state', () => {
    const { src, store } = setup();
    src.stats.emit(stats(1, 9, 1));
    src.events.emit({ type: 'batch', ts: 1, counts: { done: 9 } });
    src.events.emit({ type: 'alarm', ts: 1, name: 'a', state: 'ALARM' });
    src.resets.emit();
    store.flush();
    const s = store.getSnapshot();
    expect(s.stats).toBeNull();
    expect(s.counters.done).toBe(0);
    expect(s.ticker).toEqual([]);
    expect(s.alarms).toEqual({});
    expect(s.history).toEqual([]);
  });

  it('keeps the last six events, newest first, and flags attention', () => {
    const { src, store } = setup();
    for (let i = 0; i < 9; i++) src.events.emit({ type: 'task', ts: i * 10_000, task: `t${i}abcd`, lane: 'live', last: 'RUNNING' });
    src.events.emit({ type: 'alarm', ts: 10, name: 'uc15-dev-live-visible', state: 'ALARM' });
    src.events.emit({ type: 'alarm', ts: 11, name: 'uc15-dev-live-visible', state: 'OK' });
    store.flush();
    const { ticker } = store.getSnapshot();
    expect(ticker).toHaveLength(6);
    expect(ticker[0]?.text).toContain('OK');
    expect(ticker[0]?.attention).toBe(false);
    expect(ticker[1]?.text).toContain('ALARM');
    expect(ticker[1]?.attention).toBe(true);
  });

  it('folds a burst of tasks starting together into one ticker line and ignores provisioning noise', () => {
    const { src, store } = setup();
    src.events.emit({ type: 'alarm', ts: 1000, name: 'uc15-dev-live-visible', state: 'ALARM' });
    src.events.emit({ type: 'service', ts: 1000, lane: 'live', event: 'SCALE', from: 0, to: 8 });
    for (let i = 0; i < 8; i++) src.events.emit({ type: 'task', ts: 1000, task: `p${i}abcd`, lane: 'live', last: 'PROVISIONING' });
    for (let i = 0; i < 8; i++) src.events.emit({ type: 'task', ts: 40_000 + i * 200, task: `p${i}abcd`, lane: 'live', last: 'RUNNING' });
    store.flush();
    const texts = store.getSnapshot().ticker.map((t) => t.text);
    expect(texts).toEqual(['8 tasks RUNNING', 'scale-out live 0 \u2192 8 tasks', 'alarm live-visible \u2192 ALARM']);
  });

  it('announces DLQ arrivals once per increase', () => {
    const { src, store } = setup();
    src.stats.emit(stats(1, 0, 0, 0));
    src.stats.emit(stats(3, 0, 0, 2));
    src.stats.emit(stats(5, 0, 0, 2));
    src.stats.emit(stats(7, 0, 0, 3));
    store.flush();
    const dlq = store.getSnapshot().ticker.filter((t) => t.text.startsWith('DLQ'));
    expect(dlq.map((t) => t.text)).toEqual(['DLQ +1 · 3 in dead-letter queue', 'DLQ +2 · 2 in dead-letter queue']);
    expect(dlq.every((t) => t.attention)).toBe(true);
  });

  it('slot grid follows task events and matches the stats counts', () => {
    const { src, store } = setup();
    src.events.emit({ type: 'task', ts: 1, task: 'a1', lane: 'live', last: 'RUNNING', az: 'ap-south-1a' });
    src.events.emit({ type: 'task', ts: 1, task: 'b2', lane: 'live', last: 'PENDING' });
    src.stats.emit(stats(2, 10, 1, 0, 1));
    store.flush();
    const slots = store.getSnapshot().slots;
    expect(slots).toHaveLength(10);
    expect(slots.filter((s) => s.state === 'running')).toHaveLength(1);
    expect(slots.filter((s) => s.state === 'pending')).toHaveLength(1);
  });

  it('records history for the live timeline, relative to the first sample', () => {
    const { src, store } = setup();
    src.stats.emit(stats(1_000_000, 5, 0));
    src.stats.emit(stats(1_002_000, 7, 1));
    store.flush();
    expect(store.getSnapshot().history.map((h) => [h.t, h.visible, h.running])).toEqual([[0, 5, 0], [2000, 7, 1]]);
  });

  it('tracks connection state and detaches cleanly', () => {
    const { src, store } = setup();
    src.conns.emit({ state: 'reconnecting', attempt: 2 });
    store.flush();
    expect(store.getSnapshot().connection).toEqual({ state: 'reconnecting', attempt: 2 });
    store.detach();
    src.stats.emit(stats(1, 1, 1));
    store.flush();
    expect(store.getSnapshot().stats).toBeNull();
  });
});
