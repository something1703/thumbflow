import { describe, expect, it } from 'vitest';
import { ReplayClock, SPEEDS } from './replayClock';

describe('ReplayClock', () => {
  it('starts paused at 0 and does not move until played', () => {
    const c = new ReplayClock(60_000);
    expect(c.t).toBe(0);
    expect(c.playing).toBe(false);
    expect(c.advance(1000)).toBeNull();
    expect(c.t).toBe(0);
  });

  it('advances by real time x speed and reports the interval', () => {
    const c = new ReplayClock(600_000, 10);
    c.play();
    expect(c.advance(100)).toEqual({ from: 0, to: 1000 });
    expect(c.advance(250)).toEqual({ from: 1000, to: 3500 });
    expect(c.t).toBe(3500);
  });

  it('changes speed mid-run without a jump', () => {
    const c = new ReplayClock(600_000);
    c.play();
    c.advance(1000);
    c.setSpeed(30);
    expect(c.t).toBe(1000);
    c.advance(1000);
    expect(c.t).toBe(31_000);
  });

  it('rejects non-positive speeds', () => {
    const c = new ReplayClock(1000);
    expect(() => c.setSpeed(0)).toThrow(RangeError);
    expect(() => c.setSpeed(-1)).toThrow(RangeError);
    expect(() => c.setSpeed(Number.NaN)).toThrow(RangeError);
  });

  it('clamps at the end and pauses there', () => {
    const c = new ReplayClock(5000, 10);
    c.play();
    expect(c.advance(1000)).toEqual({ from: 0, to: 5000 });
    expect(c.ended).toBe(true);
    expect(c.playing).toBe(false);
    expect(c.advance(1000)).toBeNull();
  });

  it('play after the end restarts from 0', () => {
    const c = new ReplayClock(5000, 10);
    c.play();
    c.advance(1000);
    c.play();
    expect(c.t).toBe(0);
    expect(c.playing).toBe(true);
  });

  it('seek clamps to [0, duration] and keeps the play state', () => {
    const c = new ReplayClock(5000);
    c.play();
    c.seek(-10);
    expect(c.t).toBe(0);
    c.seek(9999);
    expect(c.t).toBe(5000);
    expect(c.playing).toBe(true);
  });

  it('steps through the speed ladder with [ and ] and stops at the ends', () => {
    const c = new ReplayClock(5000, 1);
    expect(c.stepSpeed(-1)).toBe(1);
    expect(c.stepSpeed(1)).toBe(4);
    expect(c.stepSpeed(1)).toBe(10);
    expect(c.stepSpeed(1)).toBe(30);
    expect(c.stepSpeed(1)).toBe(30);
    expect(c.stepSpeed(-1)).toBe(10);
    expect(SPEEDS).toEqual([1, 4, 10, 30]);
  });

  it('snaps an off-ladder speed to the next rung up', () => {
    const c = new ReplayClock(5000, 7);
    expect(c.stepSpeed(1)).toBe(30);
  });

  it('ignores zero or negative elapsed time', () => {
    const c = new ReplayClock(5000);
    c.play();
    expect(c.advance(0)).toBeNull();
    expect(c.advance(-5)).toBeNull();
  });
});
