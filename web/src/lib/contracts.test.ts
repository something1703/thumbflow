import { describe, expect, it } from 'vitest';
import { ContractError, parseConfig, parseTimeline } from './contracts';
import { fixtureConfig, fixtureImages, fixtureTimeline, rawTimeline } from './fixture';

const clone = (): Record<string, unknown> => JSON.parse(JSON.stringify(rawTimeline)) as Record<string, unknown>;

describe('the fixture run is contract-valid (02-contracts §11, §12)', () => {
  it('timeline.json parses and is marked as a fixture', () => {
    expect(fixtureTimeline.schema).toBe(1);
    expect(fixtureTimeline.run_id).toBe('fixture-e2-burst');
    expect(fixtureTimeline.params.fixture).toBe(true);
    expect(fixtureTimeline.samples.length).toBeGreaterThan(100);
  });
  it('samples are every 2 s from t = 0', () => {
    const s = fixtureTimeline.samples;
    expect(s[0]?.t).toBe(0);
    for (let i = 1; i < s.length; i++) expect((s[i]?.t ?? 0) - (s[i - 1]?.t ?? 0)).toBe(2000);
  });
  it('contains the documented event kinds and the policy steps', () => {
    const kinds = new Set(fixtureTimeline.events.map((e) => e.kind));
    expect(kinds).toEqual(new Set(['alarm', 'scale', 'task']));
    const scale = fixtureTimeline.events.filter((e) => e.kind === 'scale');
    expect(scale.map((e) => e.to)).toEqual([8, 10, 0]);
  });
  it('desired never exceeds max tasks', () => {
    expect(Math.max(...fixtureTimeline.samples.map((s) => s.svc.live.desired))).toBeLessThanOrEqual(fixtureConfig.stations.workers.max);
  });
  it('images.csv rows rebase to run time and add up to the totals in timeline.json', () => {
    expect(fixtureImages.length).toBe(fixtureTimeline.images?.accepted);
    const done = fixtureImages.filter((r) => r.status === 'DONE').length;
    expect(done).toBe(fixtureTimeline.images?.done);
    const first = fixtureImages[0];
    expect(first?.t_accepted).toBeGreaterThanOrEqual(0);
    expect(first?.t_accepted).toBeLessThan(60_000);
  });
  it('reconciles: accepted = done + rejected + failed + lost', () => {
    const i = fixtureTimeline.images;
    expect((i?.done ?? 0) + (i?.rejected ?? 0) + (i?.failed ?? 0) + (i?.lost ?? 0)).toBe(i?.accepted);
  });
  it('config.json parses', () => {
    expect(fixtureConfig.stations.queue.max_receive_count).toBe(3);
    expect(fixtureConfig.api_base).toBeNull();
  });
});

describe('parseTimeline rejects malformed input with a specific message', () => {
  it.each([
    ['wrong schema', (t: Record<string, unknown>) => (t.schema = 2), /unsupported schema 2/],
    ['bad run_id', (t: Record<string, unknown>) => (t.run_id = 'Bad Run'), /run_id/],
    ['empty samples', (t: Record<string, unknown>) => (t.samples = []), /samples is empty/],
    ['non-array events', (t: Record<string, unknown>) => (t.events = {}), /events must be an array/],
    ['bad timestamp', (t: Record<string, unknown>) => (t.ended_at = 'later'), /ended_at/],
  ])('%s', (_name, mutate, message) => {
    const t = clone();
    mutate(t);
    expect(() => parseTimeline(t)).toThrow(message);
  });
  it('rejects samples that go backwards', () => {
    const t = clone();
    (t.samples as { t: number }[])[5].t = 1;
    expect(() => parseTimeline(t)).toThrow(ContractError);
  });
  it('rejects an event without a numeric t', () => {
    const t = clone();
    (t.events as Record<string, unknown>[])[0] = { kind: 'alarm' };
    expect(() => parseTimeline(t)).toThrow(/events\[0\]/);
  });
  it('rejects non-objects', () => {
    expect(() => parseTimeline(null)).toThrow(ContractError);
    expect(() => parseTimeline([])).toThrow(ContractError);
  });
});

describe('parseConfig', () => {
  it('defaults the optional connection fields', () => {
    const { api_base, ws_url, cdn_base, ...rest } = JSON.parse(JSON.stringify(fixtureConfig)) as Record<string, unknown>;
    void api_base;
    void ws_url;
    void cdn_base;
    const c = parseConfig(rest);
    expect(c.api_base).toBeNull();
    expect(c.ws_url).toBeNull();
    expect(c.cdn_base).toBe('');
  });
  it('requires the station blocks and a numeric max', () => {
    expect(() => parseConfig({ region: 'x', stations: {}, pricing: {} })).toThrow(/stations/);
    expect(() => parseConfig({ region: 'x', stations: { queue: {}, workers: { max: 'ten' }, upload: {}, gate: {} }, pricing: {} })).toThrow(/max/);
  });
});
