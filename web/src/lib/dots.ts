// Dot sampler for the Map: one dot stands for k images so the screen never carries more than ~20 dots per second,
// however fast the pipeline runs (04-ui-spec §2 Screen 1).

export const MAX_DOTS_PER_SECOND = 20;

/** k = ceil(rate / 20), where rate is the sum of image rates over every edge of the map (images per real second). */
export function imagesPerDot(totalRatePerSec: number): number {
  if (!Number.isFinite(totalRatePerSec) || totalRatePerSec <= 0) return 1;
  return Math.max(1, Math.ceil(totalRatePerSec / MAX_DOTS_PER_SECOND));
}

/** Turns a continuous rate into whole dots, carrying the fraction so nothing is lost between frames. */
export class DotEmitter {
  private carry = 0;

  /** @returns number of dots to spawn this frame (never more than `maxPerFrame`). */
  step(ratePerSec: number, dtSec: number, k: number, maxPerFrame = 6): number {
    if (ratePerSec <= 0 || dtSec <= 0) {
      this.carry = 0;
      return 0;
    }
    this.carry += (ratePerSec / k) * dtSec;
    const n = Math.min(Math.floor(this.carry), maxPerFrame);
    this.carry -= Math.floor(this.carry);
    return n;
  }
}
