import { describe, expect, it } from 'vitest';
import { fixtureTimeline } from './fixture';
import { markerOf, markersOf, tickerText, toPipelineEvent, toRaw } from './events';

describe('markers', () => {
  it('keeps task RUNNING as a minor tick and drops other task states', () => {
    const m = markersOf(fixtureTimeline);
    const tasks = m.filter((x) => x.kind === 'task');
    expect(tasks.length).toBe(fixtureTimeline.events.filter((e) => e.kind === 'task' && e.state === 'RUNNING').length);
    expect(tasks.every((x) => x.minor)).toBe(true);
    expect(m.filter((x) => !x.minor).map((x) => x.kind)).toEqual(['alarm', 'scale', 'scale', 'alarm', 'alarm', 'scale']);
    const ts = m.map((x) => x.t);
    expect(ts).toEqual([...ts].sort((a, b) => a - b));
  });
  it('labels scaling actions the way the spec writes them', () => {
    expect(markerOf({ t: 1, kind: 'scale', from: 2, to: 6 }).label).toBe('+4 → 6 tasks');
    expect(markerOf({ t: 1, kind: 'scale', from: 10, to: 0 }).label).toBe('−10 → 0 tasks');
  });
  it('shortens alarm names', () => {
    expect(markerOf({ t: 1, kind: 'alarm', name: 'uc15-dev-live-visible', state: 'ALARM' }).label).toBe('live-visible → ALARM');
  });
});

describe('event conversion', () => {
  it('recorded events become live-shaped messages', () => {
    expect(toPipelineEvent({ t: 5, kind: 'alarm', name: 'a', state: 'OK' })).toEqual({ type: 'alarm', ts: 5, name: 'a', state: 'OK' });
    expect(toPipelineEvent({ t: 5, kind: 'task', task: 'x', state: 'RUNNING', capacity: 'FARGATE_SPOT', az: 'ap-south-1a' })).toMatchObject({ type: 'task', last: 'RUNNING', az: 'ap-south-1a' });
    expect(toPipelineEvent({ t: 5, kind: 'scale', from: 0, to: 4 })).toMatchObject({ type: 'service', event: 'SCALE', from: 0, to: 4 });
    expect(toPipelineEvent({ t: 5, kind: 'mystery' })).toBeNull();
  });
  it('toRaw is the inverse for the kinds the timeline charts', () => {
    const ev = toPipelineEvent({ t: 9, kind: 'scale', lane: 'live', from: 1, to: 3 });
    expect(ev && toRaw(ev, 9)).toMatchObject({ kind: 'scale', from: 1, to: 3 });
    expect(toRaw({ type: 'batch', ts: 1, counts: {} }, 1)).toBeNull();
  });
  it('ticker lines are plain and name units', () => {
    expect(tickerText({ type: 'service', ts: 0, lane: 'live', event: 'SCALE', from: 0, to: 8 })).toBe('scale-out live 0 → 8 tasks');
    expect(tickerText({ type: 'service', ts: 0, lane: 'live', event: 'SCALE', from: 10, to: 0 })).toBe('scale-in live 10 → 0 tasks');
    expect(tickerText({ type: 'task', ts: 0, task: '7f3a99', lane: 'live', last: 'RUNNING', capacity: 'FARGATE_SPOT', az: 'ap-south-1b' })).toBe('task 7f3a RUNNING · Spot · ap-south-1b');
    expect(tickerText({ type: 'alarm', ts: 0, name: 'uc15-dev-live-visible', state: 'ALARM' })).toBe('alarm live-visible → ALARM');
  });
});
