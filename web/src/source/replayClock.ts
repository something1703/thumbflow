// The replay's virtual clock. Pure: it never reads real time itself; the driver passes elapsed real milliseconds, so
// tests are exact and the same clock works under requestAnimationFrame or a timer.

export const SPEEDS = [1, 4, 10, 30] as const;
export type Speed = (typeof SPEEDS)[number];

export class ReplayClock {
  private _t = 0;
  private _speed: number;
  private _playing = false;

  constructor(
    readonly duration: number,
    speed = 1,
  ) {
    this._speed = speed;
  }

  get t(): number {
    return this._t;
  }
  get speed(): number {
    return this._speed;
  }
  get playing(): boolean {
    return this._playing;
  }
  get ended(): boolean {
    return this._t >= this.duration;
  }

  play(): void {
    if (this.ended) this._t = 0; // play from the end restarts
    this._playing = true;
  }
  pause(): void {
    this._playing = false;
  }
  toggle(): void {
    if (this._playing) this.pause();
    else this.play();
  }
  setSpeed(s: number): void {
    if (!(s > 0) || !Number.isFinite(s)) throw new RangeError(`speed must be positive, got ${s}`);
    this._speed = s;
  }
  /** Step to the next/previous entry of SPEEDS (the `]` and `[` keys). */
  stepSpeed(dir: 1 | -1): number {
    const i = SPEEDS.findIndex((s) => s >= this._speed);
    const cur = i < 0 ? SPEEDS.length - 1 : i;
    const next = Math.min(SPEEDS.length - 1, Math.max(0, cur + dir));
    this._speed = SPEEDS[next];
    return this._speed;
  }
  seek(t: number): void {
    this._t = Math.min(this.duration, Math.max(0, t));
  }

  /**
   * Advance by `realDeltaMs` of wall-clock time. Returns the virtual interval (from, to] that elapsed, or null if
   * paused. Reaching the end pauses.
   */
  advance(realDeltaMs: number): { from: number; to: number } | null {
    if (!this._playing || realDeltaMs <= 0) return null;
    const from = this._t;
    this._t = Math.min(this.duration, from + realDeltaMs * this._speed);
    if (this._t >= this.duration) this._playing = false;
    return { from, to: this._t };
  }
}
