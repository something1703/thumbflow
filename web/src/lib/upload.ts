import type { Config, LedgerItem, UploadResponse } from './types';

export class UploadError extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = 'UploadError';
  }
}

/** Plain-language explanation for every reject reason in docs/02-contracts §6. */
export const REASONS: Record<string, string> = {
  UNSUPPORTED_FORMAT: 'The first bytes of the file are not JPEG, PNG or WebP. Refused before decoding.',
  TOO_LARGE: 'The file is larger than the size limit. Refused before decoding.',
  TOO_MANY_PIXELS: 'The image has more pixels than the limit (50 MP). Refused before decoding.',
  CORRUPT: 'The file claims to be an image but cannot be decoded.',
  EMPTY: 'The file has no content.',
  MALWARE: 'The malware scan found a threat. The file was never read by a worker.',
  UNSCANNABLE: 'The malware scan could not complete, so the file was not processed.',
  MISSING_OBJECT: 'The uploaded object no longer exists in S3.',
};

export function explainReason(code: string | undefined): string {
  if (!code) return 'Rejected.';
  return `${code} — ${REASONS[code] ?? 'Rejected by the worker.'}`;
}

/** Checks the browser can do before asking for a presigned POST (the server enforces them again). */
export function precheck(file: { type: string; size: number }, cfg: Config['stations']['upload']): string | null {
  if (file.size === 0) return 'EMPTY — the file has no content.';
  if (!cfg.types.includes(file.type)) return `UNSUPPORTED_TYPE — ${file.type || 'unknown type'} is not one of ${cfg.types.join(', ')}.`;
  if (file.size > cfg.max_bytes) return `TOO_LARGE — ${(file.size / 1024 / 1024).toFixed(1)} MiB exceeds ${(cfg.max_bytes / 1024 / 1024).toFixed(0)} MiB.`;
  return null;
}

export const RUN_ID = /^[a-z0-9-]{3,40}$/;

/** POST /api/v1/uploads */
export async function requestUpload(
  apiBase: string,
  body: { filename: string; content_type: string; size_bytes: number; run_id: string },
  fetchFn: typeof fetch = (...a) => fetch(...a),
): Promise<UploadResponse> {
  const res = await fetchFn(`${apiBase}/v1/uploads`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (res.status === 429) throw new UploadError('THROTTLED', 'The API is throttling requests. Try again in a few seconds.');
  if (!res.ok) {
    let code = `HTTP_${res.status}`;
    let message = `The upload API returned ${res.status}.`;
    try {
      const j = (await res.json()) as { error?: { code?: string; message?: string } };
      if (j.error?.code) code = j.error.code;
      if (j.error?.message) message = j.error.message;
    } catch {
      /* body was not JSON */
    }
    throw new UploadError(code, message);
  }
  return (await res.json()) as UploadResponse;
}

/** Presigned POST form: every field in the order given, then `file` as the LAST part (S3 requires it). */
export function buildForm(fields: Record<string, string>, file: Blob, filename: string): FormData {
  const fd = new FormData();
  for (const [k, v] of Object.entries(fields)) fd.append(k, v);
  fd.append('file', file, filename);
  return fd;
}

export async function postToS3(upload: UploadResponse['upload'], file: Blob, filename: string, fetchFn: typeof fetch = (...a) => fetch(...a)): Promise<void> {
  const res = await fetchFn(upload.url, { method: 'POST', body: buildForm(upload.fields, file, filename) });
  if (!res.ok) throw new UploadError('S3_REFUSED', `S3 refused the upload (${res.status}). The presigned POST conditions were not met or it expired.`);
}

export async function getImage(apiBase: string, id: string, fetchFn: typeof fetch = (...a) => fetch(...a)): Promise<LedgerItem | null> {
  const res = await fetchFn(`${apiBase}/v1/images/${encodeURIComponent(id)}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new UploadError(`HTTP_${res.status}`, `GET image returned ${res.status}`);
  return (await res.json()) as LedgerItem;
}

export const isTerminal = (status: string): boolean => status === 'DONE' || status === 'REJECTED' || status === 'FAILED';

/** URL of a thumbnail from a ledger item: prefer the API's urls map, else build it from the output key. */
export function thumbUrl(item: LedgerItem, cdnBase: string, variant = 'md.webp'): string | null {
  const direct = item.urls?.[variant] ?? item.urls?.[variant.replace('.', '_')];
  if (direct) return direct.startsWith('http') || direct.startsWith('/') ? direct : `${cdnBase}/${direct}`;
  const out = item.outputs?.[variant];
  return out ? `${cdnBase}/${out.key}` : null;
}
