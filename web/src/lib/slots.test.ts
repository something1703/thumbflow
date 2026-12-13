import { describe, expect, it } from 'vitest';
import { azSplit, buildSlots, stateOfLast, TaskTracker } from './slots';
import type { TaskEvent } from './types';

const ev = (task: string, last: string, extra: Partial<TaskEvent> = {}): TaskEvent => ({ type: 'task', ts: 0, task, lane: 'live', last, ...extra });

describe('stateOfLast', () => {
  it('maps ECS last statuses to slot states', () => {
    expect(stateOfLast('PROVISIONING')).toBe('pending');
    expect(stateOfLast('PENDING')).toBe('pending');
    expect(stateOfLast('RUNNING')).toBe('running');
    expect(stateOfLast('DEACTIVATING')).toBe('draining');
    expect(stateOfLast('STOPPING')).toBe('draining');
    expect(stateOfLast('STOPPED')).toBeNull();
    expect(stateOfLast('SOMETHING_NEW')).toBeNull();
  });
});

describe('TaskTracker + buildSlots', () => {
  it('keeps a task in the same slot through its life and frees it when stopped', () => {
    const t = new TaskTracker();
    t.apply(ev('a', 'PENDING'));
    t.apply(ev('b', 'PENDING'));
    t.apply(ev('a', 'RUNNING', { az: 'ap-south-1a', capacity: 'FARGATE_SPOT' }));
    expect(t.all().map((x) => [x.task, x.index])).toEqual([['a', 0], ['b', 1]]);
    t.apply(ev('a', 'STOPPED'));
    t.apply(ev('c', 'PENDING'));
    expect(t.all().map((x) => [x.task, x.index])).toEqual([['c', 0], ['b', 1]]); // c reuses the freed slot
  });

  it('renders one square per possible task, with the right state for each', () => {
    const t = new TaskTracker();
    t.apply(ev('r1', 'RUNNING', { az: 'ap-south-1a' }));
    t.apply(ev('r2', 'RUNNING', { az: 'ap-south-1b', capacity: 'FARGATE' }));
    t.apply(ev('p1', 'PENDING'));
    t.apply(ev('d1', 'DEACTIVATING'));
    const slots = buildSlots(10, t.all(), { desired: 4, running: 2, pending: 1 });
    expect(slots).toHaveLength(10);
    expect(slots.map((s) => s.state)).toEqual(['running', 'running', 'pending', 'draining', 'empty', 'empty', 'empty', 'empty', 'empty', 'empty']);
    expect(slots[1]).toMatchObject({ task: 'r2', az: 'ap-south-1b', capacity: 'FARGATE' });
  });

  it('stats counts win over events: missing tasks become anonymous slots, extras are dropped', () => {
    const t = new TaskTracker();
    t.apply(ev('r1', 'RUNNING'));
    const more = buildSlots(10, t.all(), { desired: 3, running: 3, pending: 0 });
    expect(more.filter((s) => s.state === 'running')).toHaveLength(3);
    expect(more.filter((s) => s.state === 'running' && s.task === undefined)).toHaveLength(2);

    const t2 = new TaskTracker();
    ['a', 'b', 'c'].forEach((x) => t2.apply(ev(x, 'RUNNING')));
    const fewer = buildSlots(10, t2.all(), { desired: 1, running: 1, pending: 0 });
    expect(fewer.filter((s) => s.state === 'running')).toHaveLength(1);
  });

  it('without stats it shows what the events say', () => {
    const t = new TaskTracker();
    t.apply(ev('a', 'RUNNING'));
    expect(buildSlots(4, t.all(), undefined).map((s) => s.state)).toEqual(['running', 'empty', 'empty', 'empty']);
  });

  it('grows past max if more tasks exist than the configured max (never hides a task)', () => {
    expect(buildSlots(2, [], { desired: 5, running: 5, pending: 0 })).toHaveLength(5);
  });

  it('separates lanes', () => {
    const t = new TaskTracker();
    t.apply(ev('a', 'RUNNING'));
    t.apply({ ...ev('b', 'RUNNING'), lane: 'backfill' });
    expect(buildSlots(4, t.all(), { desired: 1, running: 1, pending: 0 }, 'live').filter((s) => s.state === 'running')).toHaveLength(1);
  });

  it('splits running tasks by availability zone', () => {
    const t = new TaskTracker();
    t.apply(ev('a', 'RUNNING', { az: 'ap-south-1b' }));
    t.apply(ev('b', 'RUNNING', { az: 'ap-south-1a' }));
    t.apply(ev('c', 'RUNNING', { az: 'ap-south-1b' }));
    t.apply(ev('d', 'PENDING', { az: 'ap-south-1a' }));
    expect(azSplit(buildSlots(6, t.all(), { desired: 4, running: 3, pending: 1 }))).toEqual([
      { az: 'ap-south-1a', running: 1 },
      { az: 'ap-south-1b', running: 2 },
    ]);
  });
});
