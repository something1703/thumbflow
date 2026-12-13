import type { Page } from '@playwright/test';
import { deflateSync } from 'node:zlib';

/**
 * Move the replay scrubber. React ignores `locator.fill()` on a controlled range input (its value tracker sees no
 * change), so set the value through the prototype's native setter and fire a real `input` event.
 */
export async function scrub(page: Page, ms: number): Promise<void> {
  await page.getByTestId('scrubber').evaluate((el, v) => {
    // eslint-disable-next-line @typescript-eslint/unbound-method -- called with `.call(el, ...)` right below
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
    set?.call(el, String(v));
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }, ms);
}

const crcTable = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc32 = (buf: Buffer): number => {
  let c = 0xffffffff;
  for (const b of buf) c = (crcTable[(c ^ b) & 0xff]) ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
};
const chunk = (type: string, data: Buffer): Buffer => {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([len, body, crc]);
};

/** A real, decodable PNG (grey landscape with a little grain), made without dependencies, for upload screenshots. */
export function makePng(w: number, h: number): Buffer {
  const rows: Buffer[] = [];
  let seed = 7;
  for (let y = 0; y < h; y++) {
    const row = Buffer.alloc(1 + w * 3);
    for (let x = 0; x < w; x++) {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      const grain = (seed >> 16) % 18;
      const ridge = h * 0.62 + Math.sin(x / 90) * h * 0.08 + Math.sin(x / 31) * h * 0.02;
      const dx = x - w * 0.7;
      const dy = y - h * 0.35;
      const sun = dx * dx + dy * dy < (h * 0.16) ** 2;
      const v = y > ridge ? 22 : sun ? 217 : 138 - Math.round((y / h) * 70);
      const g = Math.min(255, v + grain);
      row[1 + x * 3] = g;
      row[2 + x * 3] = g;
      row[3 + x * 3] = Math.max(0, g - 6);
    }
    rows.push(row);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0);
  ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8;
  ihdr[9] = 2;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', deflateSync(Buffer.concat(rows))), chunk('IEND', Buffer.alloc(0))]);
}
