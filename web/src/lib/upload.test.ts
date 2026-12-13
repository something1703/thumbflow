import { describe, expect, it } from 'vitest';
import { buildForm, explainReason, getImage, isTerminal, postToS3, precheck, requestUpload, thumbUrl, UploadError } from './upload';
import type { UploadResponse } from './types';

const limits = { max_bytes: 15 * 1024 * 1024, types: ['image/jpeg', 'image/png', 'image/webp'] };
const resp: UploadResponse = {
  image_id: '0193abc',
  upload: { url: 'https://bucket.s3.ap-south-1.amazonaws.com/', fields: { key: 'uploads/0193abc/original.jpg', 'Content-Type': 'image/jpeg', 'x-amz-meta-run-id': 'adhoc', policy: 'P', 'x-amz-signature': 'S' } },
  expires_at: '2026-12-14T10:05:00Z',
  status_url: '/api/v1/images/0193abc',
  ws_topic: 'image:0193abc',
};

describe('precheck', () => {
  it('accepts a valid file', () => expect(precheck({ type: 'image/png', size: 1000 }, limits)).toBeNull());
  it('refuses empty, wrong type and oversize before any request', () => {
    expect(precheck({ type: 'image/png', size: 0 }, limits)).toMatch(/^EMPTY/);
    expect(precheck({ type: 'application/pdf', size: 10 }, limits)).toMatch(/^UNSUPPORTED_TYPE/);
    expect(precheck({ type: 'image/jpeg', size: 20 * 1024 * 1024 }, limits)).toMatch(/^TOO_LARGE .* 20\.0 MiB exceeds 15 MiB/);
  });
  it('treats exactly the limit as fine', () => expect(precheck({ type: 'image/jpeg', size: limits.max_bytes }, limits)).toBeNull());
});

describe('buildForm', () => {
  it('sends every presigned field in order and `file` LAST', () => {
    const fd = buildForm(resp.upload.fields, new Blob(['x'], { type: 'image/jpeg' }), 'IMG_1.jpg');
    const keys = [...fd.keys()];
    expect(keys.slice(0, -1)).toEqual(Object.keys(resp.upload.fields));
    expect(keys[keys.length - 1]).toBe('file');
    expect(fd.get('policy')).toBe('P');
  });
});

describe('requestUpload', () => {
  it('POSTs JSON to /v1/uploads and returns the presigned POST', async () => {
    let seen: { url: string; init?: RequestInit } | undefined;
    const f = ((url: string, init?: RequestInit) => {
      seen = { url, ...(init ? { init } : {}) };
      return Promise.resolve(new Response(JSON.stringify(resp), { status: 201 }));
    }) as typeof fetch;
    const out = await requestUpload('/api', { filename: 'a.jpg', content_type: 'image/jpeg', size_bytes: 5, run_id: 'adhoc' }, f);
    expect(out.image_id).toBe('0193abc');
    expect(seen?.url).toBe('/api/v1/uploads');
    expect(seen?.init?.method).toBe('POST');
    expect(JSON.parse(seen?.init?.body as string)).toMatchObject({ run_id: 'adhoc', size_bytes: 5 });
  });
  it('surfaces the API error code and message (400)', async () => {
    const f = (() => Promise.resolve(new Response(JSON.stringify({ error: { code: 'UNSUPPORTED_TYPE', message: 'nope' } }), { status: 400 }))) as unknown as typeof fetch;
    await expect(requestUpload('/api', { filename: 'a', content_type: 'x', size_bytes: 1, run_id: 'adhoc' }, f)).rejects.toMatchObject({ code: 'UNSUPPORTED_TYPE', message: 'nope' });
  });
  it('maps 429 to a throttling message and a non-JSON 500 to HTTP_500', async () => {
    const f429 = (() => Promise.resolve(new Response('', { status: 429 }))) as unknown as typeof fetch;
    await expect(requestUpload('/api', { filename: 'a', content_type: 'x', size_bytes: 1, run_id: 'adhoc' }, f429)).rejects.toMatchObject({ code: 'THROTTLED' });
    const f500 = (() => Promise.resolve(new Response('boom', { status: 500 }))) as unknown as typeof fetch;
    await expect(requestUpload('/api', { filename: 'a', content_type: 'x', size_bytes: 1, run_id: 'adhoc' }, f500)).rejects.toMatchObject({ code: 'HTTP_500' });
  });
});

describe('postToS3', () => {
  it('posts a multipart body to the presigned URL', async () => {
    let body: unknown;
    let url = '';
    const f = ((u: string, init?: RequestInit) => {
      url = u;
      body = init?.body;
      return Promise.resolve(new Response(null, { status: 204 }));
    }) as typeof fetch;
    await postToS3(resp.upload, new Blob(['x']), 'a.jpg', f);
    expect(url).toBe(resp.upload.url);
    expect(body).toBeInstanceOf(FormData);
  });
  it('turns an S3 refusal into an UploadError', async () => {
    const f = (() => Promise.resolve(new Response('<Error/>', { status: 403 }))) as unknown as typeof fetch;
    await expect(postToS3(resp.upload, new Blob(['x']), 'a.jpg', f)).rejects.toBeInstanceOf(UploadError);
  });
});

describe('getImage / isTerminal / thumbUrl / explainReason', () => {
  it('404 means "not in the ledger yet"', async () => {
    const f = (() => Promise.resolve(new Response('', { status: 404 }))) as unknown as typeof fetch;
    expect(await getImage('/api', 'x', f)).toBeNull();
  });
  it('knows terminal statuses', () => {
    expect(['DONE', 'REJECTED', 'FAILED'].every(isTerminal)).toBe(true);
    expect(['AWAITING_UPLOAD', 'PROCESSING'].some(isTerminal)).toBe(false);
  });
  it('builds the thumbnail URL from urls or from the output key', () => {
    expect(thumbUrl({ image_id: 'a', status: 'DONE', urls: { 'md.webp': '/t/a/v1/md.webp' } }, '')).toBe('/t/a/v1/md.webp');
    expect(thumbUrl({ image_id: 'a', status: 'DONE', outputs: { 'md.webp': { key: 't/a/v1/md.webp', bytes: 1, w: 1, h: 1 } } }, 'https://cdn.example')).toBe('https://cdn.example/t/a/v1/md.webp');
    expect(thumbUrl({ image_id: 'a', status: 'PROCESSING' }, '')).toBeNull();
  });
  it('explains every reason code from the contract', () => {
    for (const c of ['UNSUPPORTED_FORMAT', 'TOO_LARGE', 'TOO_MANY_PIXELS', 'CORRUPT', 'EMPTY', 'MALWARE', 'UNSCANNABLE', 'MISSING_OBJECT']) {
      expect(explainReason(c).startsWith(`${c} — `)).toBe(true);
    }
    expect(explainReason(undefined)).toBe('Rejected.');
  });
});
