import { describe, expect, it } from 'vitest';
import { fmtBytes, fmtClock, fmtInt, fmtMs, fmtPct, fmtUsd, pctDelta } from './format';

describe('format', () => {
  it('groups thousands', () => expect(fmtInt(1204)).toBe('1,204'));
  it('durations pick a unit', () => {
    expect(fmtMs(820)).toBe('820 ms');
    expect(fmtMs(2910)).toBe('2.91 s');
    expect(fmtMs(38_400)).toBe('38.4 s');
    expect(fmtMs(192_000)).toBe('3 min 12 s');
    expect(fmtMs(Number.NaN)).toBe('–');
  });
  it('T+ clock', () => {
    expect(fmtClock(0)).toBe('T+00:00');
    expect(fmtClock(192_000)).toBe('T+03:12');
    expect(fmtClock(3_723_000)).toBe('T+1:02:03');
    expect(fmtClock(-5)).toBe('T+00:00');
  });
  it('bytes in binary units with the minus sign for shrink', () => {
    expect(fmtBytes(512)).toBe('512 B');
    expect(fmtBytes(38 * 1024)).toBe('38 KB');
    expect(fmtBytes(4_404_019)).toBe('4.20 MB');
    expect(fmtPct(pctDelta(4_404_019, 38_912))).toBe('−99.1 %');
    expect(pctDelta(0, 5)).toBe(0);
  });
  it('usd', () => expect(fmtUsd(0.0059)).toBe('$0.0059'));
});
