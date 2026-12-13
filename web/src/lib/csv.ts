import type { ImageRow } from './types';

/** Minimal RFC-4180 parser (quotes, doubled quotes, CRLF). images.csv has no embedded newlines but we handle them. */
export function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const c = text.charAt(i);
    if (inQuotes) {
      if (c === '"') {
        if (text.charAt(i + 1) === '"') {
          field += '"';
          i++;
        } else inQuotes = false;
      } else field += c;
    } else if (c === '"') inQuotes = true;
    else if (c === ',') {
      row.push(field);
      field = '';
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && text.charAt(i + 1) === '\n') i++;
      row.push(field);
      field = '';
      if (row.length > 1 || (row[0] ?? '') !== '') rows.push(row);
      row = [];
    } else field += c;
  }
  if (field !== '' || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows;
}

const num = (v: string | undefined): number | undefined => {
  if (v === undefined || v === '') return undefined;
  const n = Number(v);
  return Number.isFinite(n) ? n : undefined;
};

/**
 * images.csv (02-contracts §11): one row per image. `t_*` are epoch ms in the file (same as the ledger); the UI works
 * in ms since run start, so they are rebased here. Rows without an image_id are dropped.
 */
export function parseImagesCsv(text: string, startedAtMs: number): ImageRow[] {
  const [header, ...body] = parseCsv(text);
  if (!header) return [];
  const idx = new Map(header.map((h, i) => [h.trim(), i]));
  const get = (r: string[], k: string): string | undefined => {
    const i = idx.get(k);
    return i === undefined ? undefined : r[i];
  };
  const rel = (v: string | undefined): number | undefined => {
    const n = num(v);
    return n === undefined ? undefined : n - startedAtMs;
  };
  const out: ImageRow[] = [];
  for (const r of body) {
    const id = get(r, 'image_id');
    if (!id) continue;
    const row: ImageRow = {
      image_id: id,
      status: get(r, 'status') ?? '',
      reason_code: get(r, 'reason_code') ?? '',
      worker_capacity: get(r, 'worker_capacity') ?? '',
      worker_arch: get(r, 'worker_arch') ?? '',
    };
    const set = <K extends keyof ImageRow>(k: K, v: ImageRow[K] | undefined): void => {
      if (v !== undefined) row[k] = v;
    };
    set('t_accepted', rel(get(r, 't_accepted')));
    set('t_uploaded', rel(get(r, 't_uploaded')));
    set('t_picked', rel(get(r, 't_picked')));
    set('t_written', rel(get(r, 't_written')));
    set('t_done', rel(get(r, 't_done')));
    set('queue_wait_ms', num(get(r, 'queue_wait_ms')));
    set('processing_ms', num(get(r, 'processing_ms')));
    set('end_to_end_ms', num(get(r, 'end_to_end_ms')));
    set('bytes_in', num(get(r, 'bytes_in')));
    set('bytes_out', num(get(r, 'bytes_out')));
    out.push(row);
  }
  return out;
}
