import { describe, expect, it } from 'vitest';
import { RateModel } from './rates';

describe('RateModel', () => {
  it('reports done as completions per second over the window', () => {
    const m = new RateModel(8000);
    for (let t = 1000; t <= 8000; t += 1000) m.addCompletions(t, 10);
    expect(m.rates(8000).done).toBe(10);
  });

  it('derives arrivals by conservation: completions plus backlog growth', () => {
    const m = new RateModel(8000);
    m.addBacklog(0, 0);
    m.addBacklog(8000, 800); // backlog grew 100 per second
    for (let t = 1000; t <= 8000; t += 1000) m.addCompletions(t, 20);
    const r = m.rates(8000);
    expect(r.done).toBe(20);
    expect(r.arrival).toBeCloseTo(120, 5);
  });

  it('a draining queue means arrivals are lower than completions, never negative', () => {
    const m = new RateModel(8000);
    m.addBacklog(0, 800);
    m.addBacklog(8000, 0);
    for (let t = 1000; t <= 8000; t += 1000) m.addCompletions(t, 30);
    expect(m.rates(8000).arrival).toBeCloseTo(0, 5); // 30 done/s - 100/s drain, clamped at 0
  });

  it('forgets old data: rates fall to zero when the system goes quiet', () => {
    const m = new RateModel(8000);
    m.addCompletions(1000, 50);
    m.addBacklog(0, 10);
    m.addBacklog(1000, 10);
    expect(m.rates(20_000).done).toBe(0);
    expect(m.rates(20_000).arrival).toBe(0);
  });

  it('reset clears everything', () => {
    const m = new RateModel();
    m.addCompletions(1, 5);
    m.reset();
    expect(m.rates(2)).toEqual({ arrival: 0, done: 0 });
  });
});
