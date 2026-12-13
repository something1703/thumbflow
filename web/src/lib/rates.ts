// Throughput model shared by live and replay. Both sources deliver the same two inputs: `batch` messages (images that
// finished) and stats (queue depth). Arrival rate is not observable directly, so it is derived by conservation:
// arrivals = completions + change in backlog. All rates are per second of the source's own time axis.

interface Comp {
  ts: number;
  n: number;
}
interface Back {
  ts: number;
  b: number;
}

export interface Rates {
  /** images/s entering the pipeline (estimated) */
  arrival: number;
  /** images/s leaving it (done + rejected) */
  done: number;
}

export class RateModel {
  private comps: Comp[] = [];
  private backs: Back[] = [];

  constructor(private readonly windowMs = 8000) {}

  reset(): void {
    this.comps = [];
    this.backs = [];
  }

  addCompletions(ts: number, n: number): void {
    if (n > 0) this.comps.push({ ts, n });
  }

  /** backlog = visible + in-flight messages of the lane */
  addBacklog(ts: number, backlog: number): void {
    this.backs.push({ ts, b: backlog });
  }

  rates(now: number): Rates {
    const from = now - this.windowMs;
    this.comps = this.comps.filter((c) => c.ts > from);
    // keep one sample older than the window so the slope covers the whole window
    const firstIn = this.backs.findIndex((b) => b.ts > from);
    if (firstIn > 1) this.backs = this.backs.slice(firstIn - 1);
    const total = this.comps.reduce((s, c) => s + c.n, 0);
    const done = total / (this.windowMs / 1000);
    let slope = 0;
    const first = this.backs[0];
    const last = this.backs[this.backs.length - 1];
    if (first && last && last.ts > first.ts) slope = ((last.b - first.b) / (last.ts - first.ts)) * 1000;
    return { arrival: Math.max(0, done + slope), done };
  }
}
