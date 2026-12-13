import { describe, expect, it } from 'vitest';
import { fixtureCsv, fixtureImages, fixtureTimeline } from '../lib/fixture';
import type { BatchEvent, PipelineEvent, Stats } from '../lib/types';
import { ReplaySource } from './replaySource';

function make(withImages = true) {
  let real = 0;
  const r = new ReplaySource(fixtureTimeline, withImages ? fixtureImages : null, { now: () => real, autoStart: false });
  const stats: Stats[] = [];
  const events: PipelineEvent[] = [];
  let resets = 0;
  r.subscribeStats((s) => stats.push(s));
  r.subscribeEvents((e) => events.push(e));
  r.subscribeReset(() => resets++);
  /** advance by `frames` frames of 100 ms real time */
  const run = (frames: number): void => {
    for (let i = 0; i < frames; i++) {
      real += 100;
      r.tick(real);
    }
  };
  return { r, stats, events, run, resets: () => resets };
}

describe('ReplaySource', () => {
  it('does nothing while paused', () => {
    const { r, stats, events, run } = make();
    run(20);
    expect(stats).toHaveLength(0);
    expect(events).toHaveLength(0);
    expect(r.clock()).toEqual({ now: 0, mode: 'replay', speed: 1 });
  });

  it('emits one stats message per 2 s sample, in order, at 10x', () => {
    const { r, stats, run } = make();
    r.setSpeed(10);
    r.play();
    run(100); // 100 frames x 100 ms x 10 = 100 s of run time
    expect(r.clock().now).toBe(100_000);
    const ts = stats.map((s) => s.ts);
    expect(ts[0]).toBe(0); // the initial snapshot of play-from-zero
    expect(ts.slice(1)).toEqual(Array.from({ length: 50 }, (_, i) => (i + 1) * 2000));
    expect(ts).toEqual([...ts].sort((a, b) => a - b));
  });

  it('delivers recorded events exactly once, in time order', () => {
    const { r, events, run } = make();
    r.setSpeed(30);
    r.play();
    run(150); // 450 s: the whole run
    const recorded = events.filter((e) => e.type !== 'batch');
    expect(recorded).toHaveLength(fixtureTimeline.events.length);
    const ts = recorded.map((e) => e.ts);
    expect(ts).toEqual([...ts].sort((a, b) => a - b));
    const alarm = recorded.find((e) => e.type === 'alarm');
    expect(alarm).toMatchObject({ type: 'alarm', name: 'uc15-dev-live-visible', state: 'ALARM', ts: 66_000 });
    const scale = recorded.filter((e) => e.type === 'service');
    expect(scale.map((e) => (e.type === 'service' ? e.to : -1))).toEqual([8, 10, 0]);
  });

  it('synthesises batch messages whose counts add up to the images that finished', () => {
    const { r, events, run } = make();
    r.setSpeed(30);
    r.play();
    run(150);
    const batches = events.filter((e): e is BatchEvent => e.type === 'batch');
    const done = batches.reduce((s, b) => s + (b.counts.done ?? 0), 0);
    const rejected = batches.reduce((s, b) => s + (b.counts.rejected ?? 0), 0);
    expect(done).toBe(fixtureTimeline.images?.done);
    expect(rejected).toBe(fixtureTimeline.images?.rejected);
    expect(batches.every((b) => (b.samples?.length ?? 0) <= 20)).toBe(true);
  });

  it('stops at the end and can be replayed', () => {
    const { r, run } = make();
    r.setSpeed(30);
    r.play();
    run(200);
    expect(r.clockModel.ended).toBe(true);
    expect(r.clockModel.playing).toBe(false);
    r.play();
    expect(r.clock().now).toBe(0);
    expect(r.clockModel.playing).toBe(true);
  });

  it('seek resets consumers, then sends a snapshot of the state at that time', () => {
    const { r, stats, events, run, resets } = make();
    r.setSpeed(30);
    r.play();
    run(10);
    const before = resets();
    r.seek(170_000);
    expect(resets()).toBe(before + 1);
    expect(r.clock().now).toBe(170_000);
    const last = stats[stats.length - 1];
    expect(last.ts).toBe(170_000);
    // every event up to 170 s is replayed so the slot grid and ticker can rebuild
    const upTo = events.slice(events.length - 200).filter((e) => e.type !== 'batch' && e.ts <= 170_000);
    expect(upTo.length).toBeGreaterThan(0);
    const cum = events[events.length - 1] as BatchEvent;
    expect(cum.type).toBe('batch');
    expect(cum.cumulative).toBe(true);
    const expected = fixtureImages.filter((i) => (i.t_done ?? Infinity) <= 170_000 && i.status === 'DONE').length;
    expect(cum.counts.done).toBe(expected);
  });

  it('seeking backwards then playing does not re-emit later events early', () => {
    const { r, events, run } = make();
    r.setSpeed(30);
    r.play();
    run(150);
    r.seek(10_000);
    const n = events.length;
    r.play();
    run(1); // 3 s of run time
    const fresh = events.slice(n).filter((e) => e.type !== 'batch');
    expect(fresh.every((e) => e.ts <= 13_000)).toBe(true);
  });

  it('caps a stalled frame so a backgrounded tab does not fast-forward', () => {
    const { r } = make();
    r.play();
    r.tick(60_000); // one frame, a minute later
    expect(r.clock().now).toBeLessThanOrEqual(250);
  });

  it('works without images.csv: stats and events still flow, no batches', () => {
    const { r, stats, events, run } = make(false);
    r.setSpeed(30);
    r.play();
    run(150);
    expect(stats.length).toBeGreaterThan(100);
    expect(events.some((e) => e.type === 'batch')).toBe(false);
    expect(r.images).toBeNull();
  });

  it('notifies change listeners on play, speed and seek but not per frame', () => {
    const { r, run } = make();
    let n = 0;
    r.subscribeChange(() => n++);
    r.play();
    r.setSpeed(10);
    r.seek(5000);
    const base = n;
    run(20);
    expect(n).toBe(base);
  });

  it('subscribeImage is a no-op for recordings', () => {
    const { r } = make();
    expect(() => r.subscribeImage('x', () => undefined)()).not.toThrow();
  });
});

describe('ReplaySource.load', () => {
  const json = (body: unknown, status = 200): Response => new Response(JSON.stringify(body), { status });

  it('fetches timeline.json from /runs/<id>/ and then images.csv lazily', async () => {
    const urls: string[] = [];
    const fetchFn = ((url: string) => {
      urls.push(url);
      if (url.endsWith('timeline.json')) return Promise.resolve(json(fixtureTimeline));
      return Promise.resolve(new Response(fixtureCsv, { status: 200 }));
    }) as typeof fetch;
    const r = await ReplaySource.load('fixture-e2-burst', '', fetchFn, { autoStart: false });
    expect(urls[0]).toBe('/runs/fixture-e2-burst/timeline.json');
    expect(r.images).toBeNull(); // not awaited
    await new Promise((res) => setTimeout(res, 20));
    expect(urls[1]).toBe('/runs/fixture-e2-burst/images.csv');
    expect(r.images?.length).toBe(fixtureImages.length);
  });

  it('survives a missing images.csv', async () => {
    const fetchFn = ((url: string) => Promise.resolve(url.endsWith('timeline.json') ? json(fixtureTimeline) : new Response('nope', { status: 404 }))) as typeof fetch;
    const r = await ReplaySource.load('fixture-e2-burst', '', fetchFn, { autoStart: false });
    await new Promise((res) => setTimeout(res, 20));
    expect(r.images).toBeNull();
  });

  it('rejects a missing run with the status in the message', async () => {
    const fetchFn = (() => Promise.resolve(new Response('', { status: 404 }))) as unknown as typeof fetch;
    await expect(ReplaySource.load('nope-run', '', fetchFn)).rejects.toThrow(/404/);
  });

  it('rejects a contract-invalid timeline', async () => {
    const fetchFn = (() => Promise.resolve(json({ schema: 9 }))) as unknown as typeof fetch;
    await expect(ReplaySource.load('bad-run', '', fetchFn)).rejects.toThrow(/schema/);
  });
});
