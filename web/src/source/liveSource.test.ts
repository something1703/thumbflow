import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ImageEvent, PipelineEvent, Stats } from '../lib/types';
import { backoffDelay, LiveSource, parseMessage, type WebSocketLike } from './liveSource';
import type { ConnectionInfo } from './types';

class FakeSocket implements WebSocketLike {
  static all: FakeSocket[] = [];
  onopen: WebSocketLike['onopen'] = null;
  onmessage: WebSocketLike['onmessage'] = null;
  onclose: WebSocketLike['onclose'] = null;
  onerror: WebSocketLike['onerror'] = null;
  closed = false;
  constructor(readonly url: string) {
    FakeSocket.all.push(this);
  }
  close(): void {
    this.closed = true;
  }
  open(): void {
    this.onopen?.({});
  }
  send(data: unknown): void {
    this.onmessage?.({ data: typeof data === 'string' ? data : JSON.stringify(data) });
  }
  drop(): void {
    this.onclose?.({});
  }
}

const stats = (visible: number): Stats => ({
  ts: Date.now(),
  queues: { live: { visible, in_flight: 0, delayed: 0 }, live_dlq: { visible: 0 } },
  services: { live: { desired: 0, running: 0, pending: 0 } },
});
const ok = (body: unknown): Response => new Response(JSON.stringify(body), { status: 200 });
const cfg = { api_base: '/api', ws_url: 'wss://abc.execute-api.ap-south-1.amazonaws.com/dev' };

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.all = [];
});
afterEach(() => vi.useRealTimers());

const make = (fetchFn: typeof fetch, c = cfg) => new LiveSource(c, { fetch: fetchFn, webSocket: (u) => new FakeSocket(u), random: () => 1 });

describe('backoffDelay', () => {
  it('doubles from 1 s and caps at 30 s (no jitter at random = 1)', () => {
    expect([0, 1, 2, 3, 4, 5, 6, 9].map((a) => backoffDelay(a, () => 1))).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
  });
  it('jitters into [50 %, 100 %]', () => {
    expect(backoffDelay(3, () => 0)).toBe(4000);
    expect(backoffDelay(3, () => 0.5)).toBe(6000);
  });
});

describe('parseMessage', () => {
  const now = 123;
  it('accepts the five message types of contract §10', () => {
    const msgs = [
      { v: 1, type: 'image', ts: 1, id: 'a', status: 'DONE' },
      { v: 1, type: 'batch', ts: 1, counts: { done: 3 } },
      { v: 1, type: 'task', ts: 1, task: 't', lane: 'live', last: 'RUNNING' },
      { v: 1, type: 'alarm', ts: 1, name: 'n', state: 'ALARM' },
      { v: 1, type: 'service', ts: 1, lane: 'live', event: 'SERVICE_STEADY_STATE' },
    ];
    for (const m of msgs) expect(parseMessage(JSON.stringify(m), now)).toMatchObject({ type: m.type });
  });
  it('drops bad JSON, other versions, unknown types and malformed bodies', () => {
    expect(parseMessage('{nope', now)).toBeNull();
    expect(parseMessage(JSON.stringify({ v: 2, type: 'batch', counts: {} }), now)).toBeNull();
    expect(parseMessage(JSON.stringify({ type: 'batch', counts: {} }), now)).toBeNull();
    expect(parseMessage(JSON.stringify({ v: 1, type: 'weather' }), now)).toBeNull();
    expect(parseMessage(JSON.stringify({ v: 1, type: 'batch' }), now)).toBeNull();
    expect(parseMessage(JSON.stringify({ v: 1, type: 'image' }), now)).toBeNull();
    expect(parseMessage(JSON.stringify([1]), now)).toBeNull();
    expect(parseMessage(new ArrayBuffer(2), now)).toBeNull();
  });
  it('fills a missing ts with the local clock', () => {
    expect(parseMessage(JSON.stringify({ v: 1, type: 'batch', counts: {} }), now)?.ts).toBe(123);
  });
});

describe('LiveSource stats polling', () => {
  it('polls GET /api/v1/stats now and every 2 s', async () => {
    const fetchFn = vi.fn((_url: string) => Promise.resolve(ok(stats(5))));
    const src = make(fetchFn as unknown as typeof fetch);
    const got: Stats[] = [];
    src.subscribeStats((s) => got.push(s));
    src.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchFn).toHaveBeenCalledTimes(1);
    expect(fetchFn.mock.calls[0]?.[0]).toBe('/api/v1/stats');
    await vi.advanceTimersByTimeAsync(2000);
    await vi.advanceTimersByTimeAsync(2000);
    expect(fetchFn).toHaveBeenCalledTimes(3);
    expect(got).toHaveLength(3);
    src.stop();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetchFn).toHaveBeenCalledTimes(3);
  });

  it('shows "reconnecting" with growing delays on failure, then recovers', async () => {
    let fail = true;
    const fetchFn = vi.fn(() => (fail ? Promise.resolve(new Response('', { status: 503 })) : Promise.resolve(ok(stats(1)))));
    const src = make(fetchFn, { api_base: '/api', ws_url: null as unknown as string });
    const conns: ConnectionInfo[] = [];
    src.subscribeConnection((c) => conns.push(c));
    src.start();
    await vi.advanceTimersByTimeAsync(0); // failure 1
    expect(conns.at(-1)).toMatchObject({ state: 'reconnecting', attempt: 1 });
    await vi.advanceTimersByTimeAsync(1000); // retry after 1 s: failure 2
    expect(fetchFn).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1999);
    expect(fetchFn).toHaveBeenCalledTimes(2); // second wait is 2 s
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchFn).toHaveBeenCalledTimes(3);
    expect(conns.at(-1)).toMatchObject({ state: 'reconnecting', attempt: 3 });
    fail = false;
    await vi.advanceTimersByTimeAsync(4000);
    expect(conns.at(-1)).toMatchObject({ state: 'open', attempt: 0 });
    src.stop();
  });

  it('does not poll when the environment has no API', async () => {
    const fetchFn = vi.fn();
    const src = make(fetchFn, { api_base: null as unknown as string, ws_url: null as unknown as string });
    src.start();
    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchFn).not.toHaveBeenCalled();
    src.stop();
  });
});

describe('LiveSource WebSocket', () => {
  const fetchFn = (() => Promise.resolve(ok(stats(0)))) as unknown as typeof fetch;

  it('connects to topic=firehose when events are subscribed and routes messages', () => {
    const src = make(fetchFn);
    src.start();
    const got: PipelineEvent[] = [];
    src.subscribeEvents((e) => got.push(e));
    const ws = FakeSocket.all[0];
    expect(ws.url).toBe('wss://abc.execute-api.ap-south-1.amazonaws.com/dev?topic=firehose');
    ws.open();
    ws.send({ v: 1, type: 'batch', ts: 5, counts: { done: 2 } });
    ws.send({ v: 1, type: 'alarm', ts: 6, name: 'a', state: 'ALARM' });
    ws.send('garbage');
    ws.send({ v: 9, type: 'batch', ts: 7, counts: {} });
    ws.send({ v: 1, type: 'image', ts: 8, id: 'x', status: 'DONE' }); // image messages belong to image topics
    expect(got.map((e) => e.type)).toEqual(['batch', 'alarm']);
    src.stop();
  });

  it('reconnects with exponential backoff and resets the counter once open', () => {
    const src = make(fetchFn);
    src.start();
    src.subscribeEvents(() => undefined);
    const conns: ConnectionInfo[] = [];
    src.subscribeConnection((c) => conns.push(c));
    (FakeSocket.all[0]).open();
    (FakeSocket.all[0]).drop();
    expect(conns.at(-1)?.state).toBe('reconnecting');
    expect(FakeSocket.all).toHaveLength(1);
    vi.advanceTimersByTime(999);
    expect(FakeSocket.all).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.all).toHaveLength(2); // after 1 s
    (FakeSocket.all[1]).drop(); // fails before opening
    vi.advanceTimersByTime(1999);
    expect(FakeSocket.all).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.all).toHaveLength(3); // after 2 s
    (FakeSocket.all[2]).open();
    expect(src.connection().attempt).toBe(0);
    src.stop();
  });

  it('opens one socket per image topic, delivers only that image, and closes on unsubscribe', () => {
    const src = make(fetchFn);
    const got: ImageEvent[] = [];
    const off = src.subscribeImage('0193abc', (e) => got.push(e));
    const ws = FakeSocket.all[0];
    expect(ws.url).toContain('topic=image%3A0193abc');
    ws.open();
    ws.send({ v: 1, type: 'image', ts: 1, id: '0193abc', status: 'PROCESSING', stage: 'picked' });
    ws.send({ v: 1, type: 'image', ts: 2, id: 'other', status: 'DONE' });
    expect(got.map((e) => e.id)).toEqual(['0193abc']);
    off();
    expect(ws.closed).toBe(true);
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.all).toHaveLength(1); // a closed topic never reconnects
  });

  it('shares one socket between subscribers of the same image', () => {
    const src = make(fetchFn);
    const a = src.subscribeImage('same', () => undefined);
    const b = src.subscribeImage('same', () => undefined);
    expect(FakeSocket.all).toHaveLength(1);
    a();
    expect(FakeSocket.all[0]?.closed).toBe(false);
    b();
    expect(FakeSocket.all[0]?.closed).toBe(true);
  });

  it('image topics are inert without a ws_url (callers fall back to polling)', () => {
    const src = make(fetchFn, { api_base: '/api', ws_url: null as unknown as string });
    src.subscribeImage('x', () => undefined)();
    expect(FakeSocket.all).toHaveLength(0);
  });

  it('stop() closes everything', () => {
    const src = make(fetchFn);
    src.start();
    src.subscribeEvents(() => undefined);
    src.subscribeImage('i', () => undefined);
    src.stop();
    expect(FakeSocket.all.every((s) => s.closed)).toBe(true);
  });
});
