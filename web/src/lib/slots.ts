import type { Lane, ServiceCounts, TaskEvent } from './types';

export type SlotState = 'running' | 'pending' | 'draining' | 'empty';

export interface Slot {
  state: SlotState;
  task?: string;
  capacity?: string;
  az?: string;
  lane?: Lane;
}

interface Tracked {
  task: string;
  state: Exclude<SlotState, 'empty'>;
  capacity?: string;
  az?: string;
  lane: Lane;
  index: number;
}

export function stateOfLast(last: string): Exclude<SlotState, 'empty'> | null {
  switch (last.toUpperCase()) {
    case 'PROVISIONING':
    case 'PENDING':
    case 'ACTIVATING':
      return 'pending';
    case 'RUNNING':
      return 'running';
    case 'DEACTIVATING':
    case 'STOPPING':
    case 'DEPROVISIONING':
      return 'draining';
    default:
      return null; // STOPPED and anything unknown: the task no longer occupies a slot
  }
}

/** Follows ECS task state-change events; each live task keeps the same grid slot while it exists. */
export class TaskTracker {
  private tasks = new Map<string, Tracked>();

  reset(): void {
    this.tasks.clear();
  }

  apply(e: TaskEvent): void {
    const state = stateOfLast(e.last);
    if (state === null) {
      this.tasks.delete(e.task);
      return;
    }
    const prev = this.tasks.get(e.task);
    const t: Tracked = prev ?? { task: e.task, state, lane: e.lane, index: this.freeIndex() };
    t.state = state;
    if (e.capacity) t.capacity = e.capacity;
    if (e.az) t.az = e.az;
    this.tasks.set(e.task, t);
  }

  private freeIndex(): number {
    const used = new Set([...this.tasks.values()].map((t) => t.index));
    let i = 0;
    while (used.has(i)) i++;
    return i;
  }

  all(): Tracked[] {
    return [...this.tasks.values()].sort((a, b) => a.index - b.index);
  }
}

/**
 * The slot grid: one square per possible task. Task events say *which* task is in which state; the stats counts say
 * *how many*. When they disagree the counts win (they are what the autoscaler acts on): surplus tracked tasks are
 * dropped, missing ones are shown as anonymous slots. Draining tasks exist only in events.
 */
export function buildSlots(max: number, tracked: Tracked[], counts: ServiceCounts | undefined, lane: Lane = 'live'): Slot[] {
  const mine = tracked.filter((t) => t.lane === lane);
  const pick = (state: 'running' | 'pending', want: number | undefined): Tracked[] => {
    const have = mine.filter((t) => t.state === state);
    return want === undefined ? have : have.slice(0, want);
  };
  const running = pick('running', counts?.running);
  const pending = pick('pending', counts?.pending);
  const draining = mine.filter((t) => t.state === 'draining');

  const slots: Slot[] = [];
  const used = new Set<number>();
  const place = (t: Tracked, state: SlotState): void => {
    const s: Slot = { state, task: t.task, lane: t.lane };
    if (t.capacity) s.capacity = t.capacity;
    if (t.az) s.az = t.az;
    slots[t.index] = s;
    used.add(t.index);
  };
  running.forEach((t) => place(t, 'running'));
  pending.forEach((t) => place(t, 'pending'));
  draining.forEach((t) => place(t, 'draining'));

  const need = (want: number | undefined, got: number): number => (want === undefined ? 0 : Math.max(0, want - got));
  const fill = (state: SlotState, n: number): void => {
    let i = 0;
    for (let c = 0; c < n; c++) {
      while (used.has(i)) i++;
      slots[i] = { state, lane };
      used.add(i);
    }
  };
  fill('running', need(counts?.running, running.length));
  fill('pending', need(counts?.pending, pending.length));

  const size = Math.max(max, slots.length);
  return Array.from({ length: size }, (_, i) => slots[i] ?? { state: 'empty' });
}

export function azSplit(slots: Slot[]): { az: string; running: number }[] {
  const m = new Map<string, number>();
  for (const s of slots) if (s.state === 'running') m.set(s.az ?? 'unknown', (m.get(s.az ?? 'unknown') ?? 0) + 1);
  return [...m.entries()].map(([az, running]) => ({ az, running })).sort((a, b) => a.az.localeCompare(b.az));
}
