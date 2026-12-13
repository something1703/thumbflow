import { describe, expect, it } from 'vitest';
import { buildReceipt, emptyImage, fmtOffset, mergeEvent, mergeLedger } from './receipt';
import type { ImageEvent, LedgerItem } from './types';

const BASE = 1_765_700_000_000;
const ws = (o: Partial<ImageEvent>): ImageEvent => ({ type: 'image', ts: BASE, id: 'img', status: 'PROCESSING', ...o });

describe('journey receipt', () => {
  it('starts with only "accepted" done and everything else waiting, in pipeline order', () => {
    const rows = buildReceipt(emptyImage('img'), { gate: false });
    expect(rows.map((r) => r.stage)).toEqual(['accepted', 'uploaded', 'queued', 'picked', 'written', 'done']);
    expect(rows.map((r) => r.done)).toEqual([true, false, false, false, false, false]);
  });

  it('includes the scan row only when the gate is on', () => {
    expect(buildReceipt(emptyImage('i'), { gate: true }).map((r) => r.stage)).toContain('scanned');
    expect(buildReceipt(emptyImage('i'), { gate: false }).map((r) => r.stage)).not.toContain('scanned');
  });

  it('fills stages in as WebSocket messages arrive and measures offsets from accepted', () => {
    let s = emptyImage('img');
    s = mergeEvent(s, ws({ t: { accepted: BASE, uploaded: BASE + 1840 }, status: 'AWAITING_UPLOAD' }));
    s = mergeEvent(s, ws({ t: { queued: BASE + 2430 } }));
    s = mergeEvent(s, ws({ t: { picked: BASE + 2700 }, worker: { task: '7f3a9c', arch: 'ARM64', capacity: 'FARGATE_SPOT', az: 'ap-south-1b' } }));
    const rows = buildReceipt(s, { gate: false });
    expect(rows.find((r) => r.stage === 'uploaded')?.at).toBeCloseTo(1.84);
    expect(rows.find((r) => r.stage === 'picked')?.text).toBe('task 7f3a · arm64 · Spot · ap-south-1b');
    expect(rows.find((r) => r.stage === 'written')?.done).toBe(false);
  });

  it('completes: bytes shrink line and end-to-end measured from upload', () => {
    let s = emptyImage('img');
    s = mergeEvent(s, ws({ t: { accepted: BASE, uploaded: BASE + 1840, queued: BASE + 2430, picked: BASE + 2700, written: BASE + 2890, done: BASE + 2910 }, status: 'DONE', bytes_in: 4_404_019, bytes_out: 38_912 }));
    s = mergeLedger(s, { image_id: 'img', status: 'DONE', outputs: { 'sm.webp': { key: 'k', bytes: 1, w: 1, h: 1 }, 'md.webp': { key: 'k', bytes: 1, w: 1, h: 1 } } });
    const rows = buildReceipt(s, { gate: false });
    expect(rows.every((r) => r.done)).toBe(true);
    expect(rows.find((r) => r.stage === 'written')?.text).toMatch(/^2 files · 4\.20 MB → 38 KB \(−99\.1 %\)$/);
    expect(rows.find((r) => r.stage === 'done')?.text).toBe('end-to-end 1.07 s from upload');
  });

  it('a rejected image ends in a rejection row with the reason code and explanation', () => {
    let s = emptyImage('img');
    s = mergeEvent(s, ws({ t: { accepted: BASE, uploaded: BASE + 900, queued: BASE + 1000, picked: BASE + 1200, done: BASE + 1300 }, status: 'REJECTED', reason: 'TOO_MANY_PIXELS' }));
    const rows = buildReceipt(s, { gate: false });
    const last = rows[rows.length - 1];
    expect(last?.stage).toBe('rejected');
    expect(last?.attention).toBe(true);
    expect(last?.text).toMatch(/^TOO_MANY_PIXELS — .*before decoding/);
    expect(rows.map((r) => r.stage)).not.toContain('done');
  });

  it('never moves status backwards when a late frame arrives', () => {
    let s = emptyImage('img');
    s = mergeEvent(s, ws({ status: 'DONE', t: { done: BASE } }));
    s = mergeEvent(s, ws({ status: 'PROCESSING', t: { picked: BASE - 100 } }));
    expect(s.status).toBe('DONE');
    expect(s.t.done).toBe(BASE);
    expect(s.t.picked).toBe(BASE - 100); // but the stage time is still recorded
  });

  it('ledger polling and WebSocket merge: later information wins, nothing is erased', () => {
    let s = emptyImage('img');
    s = mergeEvent(s, ws({ t: { accepted: BASE, uploaded: BASE + 1000 } }));
    const item: LedgerItem = { image_id: 'img', status: 'PROCESSING', t_picked: BASE + 2000, worker_task: 'abcd1234', worker_az: 'ap-south-1a', had_gps: true, src_bytes: 100 };
    s = mergeLedger(s, item);
    expect(s.t).toMatchObject({ accepted: BASE, uploaded: BASE + 1000, picked: BASE + 2000 });
    expect(s.worker).toMatchObject({ task: 'abcd1234', az: 'ap-south-1a' });
    expect(s.bytesIn).toBe(100);
  });

  it('never yields a negative offset when clocks disagree', () => {
    let s = emptyImage('img');
    s = mergeEvent(s, ws({ t: { accepted: BASE, uploaded: BASE - 500 } }));
    expect(buildReceipt(s, { gate: false }).find((r) => r.stage === 'uploaded')?.at).toBe(0);
  });

  it('formats offsets like the printed ticket', () => {
    expect(fmtOffset(0)).toBe('+0.00 s');
    expect(fmtOffset(2.411)).toBe('+2.41 s');
  });
});
