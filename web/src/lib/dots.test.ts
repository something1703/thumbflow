import { describe, expect, it } from 'vitest';
import { DotEmitter, imagesPerDot, MAX_DOTS_PER_SECOND } from './dots';

describe('imagesPerDot', () => {
  it('is 1 at low rates and when nothing moves', () => {
    expect(imagesPerDot(0)).toBe(1);
    expect(imagesPerDot(-3)).toBe(1);
    expect(imagesPerDot(Number.NaN)).toBe(1);
    expect(imagesPerDot(5)).toBe(1);
    expect(imagesPerDot(20)).toBe(1);
  });
  it('is ceil(rate / 20) above that', () => {
    expect(imagesPerDot(21)).toBe(2);
    expect(imagesPerDot(40)).toBe(2);
    expect(imagesPerDot(41)).toBe(3);
    expect(imagesPerDot(1200)).toBe(60);
  });
});

describe('DotEmitter', () => {
  it('never emits more than ~20 dots per second at any rate', () => {
    for (const rate of [1, 7, 20, 55, 300, 4000, 90_000]) {
      const e = new DotEmitter();
      const k = imagesPerDot(rate);
      let dots = 0;
      const dt = 1 / 60;
      for (let i = 0; i < 60 * 10; i++) dots += e.step(rate, dt, k, 1000);
      expect(dots / 10).toBeLessThanOrEqual(MAX_DOTS_PER_SECOND + 1);
    }
  });
  it('conserves images: dots x k approximates rate x time', () => {
    const e = new DotEmitter();
    const rate = 137;
    const k = imagesPerDot(rate);
    let dots = 0;
    for (let i = 0; i < 600; i++) dots += e.step(rate, 1 / 60, k, 1000);
    expect(dots * k).toBeGreaterThan(rate * 10 - k * 2);
    expect(dots * k).toBeLessThan(rate * 10 + k);
  });
  it('carries fractions between frames', () => {
    const e = new DotEmitter();
    // 2 dots per second at 60 fps: one dot every 30 frames
    const counts = Array.from({ length: 120 }, () => e.step(2, 1 / 60, 1));
    const total = counts.reduce((a, b) => a + b, 0);
    expect(total).toBeGreaterThanOrEqual(3);
    expect(total).toBeLessThanOrEqual(4);
    expect(counts.slice(0, 28).every((n) => n === 0)).toBe(true);
  });
  it('caps a frame (tab wake-up) and drops the debt instead of bursting later', () => {
    const e = new DotEmitter();
    expect(e.step(100, 5, 1, 6)).toBe(6);
    expect(e.step(100, 0.016, 1, 6)).toBeLessThanOrEqual(2);
  });
  it('resets when the flow stops', () => {
    const e = new DotEmitter();
    e.step(10, 0.09, 1);
    e.step(0, 1, 1);
    expect(e.step(10, 0.05, 1)).toBe(0);
  });
});
