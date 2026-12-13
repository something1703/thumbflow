// Number and unit formatting. Every number in the UI goes through here so units and separators stay uniform.

const intFmt = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });

export const MINUS = '−';

export function fmtInt(n: number): string {
  return intFmt.format(Math.round(n));
}

export function fmtDec(n: number, digits = 1): string {
  const s = n.toFixed(digits);
  return s.startsWith('-') ? MINUS + s.slice(1) : s;
}

/** Milliseconds as a duration with an appropriate unit: `820 ms`, `2.9 s`, `3 min 12 s`. */
export function fmtMs(ms: number): string {
  if (!Number.isFinite(ms)) return '–';
  if (ms < 1000) return `${fmtInt(ms)} ms`;
  if (ms < 60_000) return `${fmtDec(ms / 1000, ms < 10_000 ? 2 : 1)} s`;
  const m = Math.floor(ms / 60_000);
  const s = Math.round((ms % 60_000) / 1000);
  return `${m} min ${s} s`;
}

export function fmtSeconds(s: number, digits = 1): string {
  return `${fmtDec(s, digits)} s`;
}

/** `T+03:12` (or `T+1:03:12` past an hour) from ms. */
export function fmtClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, '0');
  const ss = String(s).padStart(2, '0');
  return h > 0 ? `T+${h}:${mm}:${ss}` : `T+${mm}:${ss}`;
}

/** Bytes in binary units, the way S3 and the spec's limits are stated (15 MiB). */
export function fmtBytes(b: number): string {
  if (!Number.isFinite(b)) return '–';
  if (b < 1024) return `${fmtInt(b)} B`;
  if (b < 1024 * 1024) return `${fmtDec(b / 1024, b < 10 * 1024 ? 1 : 0)} KB`;
  if (b < 1024 * 1024 * 1024) return `${fmtDec(b / 1024 / 1024, b < 10 * 1024 * 1024 ? 2 : 1)} MB`;
  return `${fmtDec(b / 1024 ** 3, 2)} GB`;
}

export function fmtPct(p: number, digits = 1): string {
  return `${fmtDec(p, digits)} %`;
}

export function fmtUsd(n: number, digits = 4): string {
  if (!Number.isFinite(n)) return '–';
  return `$${n.toFixed(digits)}`;
}

/** Signed relative delta in percent: (after-before)/before, e.g. -99.1 for 4.2 MB -> 38 KB. */
export function pctDelta(before: number, after: number): number {
  return before > 0 ? ((after - before) / before) * 100 : 0;
}

export function shortId(id: string, n = 4): string {
  return id.replace(/^arn:.*\//, '').slice(0, n);
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return n === 1 ? one : many;
}
