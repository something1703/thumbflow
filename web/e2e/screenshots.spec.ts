import { expect, test, type Page, type Route } from '@playwright/test';
import { makePng, scrub } from './helpers';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';

// Evidence for docs/04-ui-spec.md §6, captured from the fixture build:  pnpm screenshots
// Not part of `pnpm e2e`; set SCREENSHOTS=1 (the script does).

test.skip(process.env.SCREENSHOTS !== '1', 'screenshots are captured on demand');

const OUT = join(import.meta.dirname, '..', '..', 'docs', 'evidence', 'phase-5', 'ui');
mkdirSync(OUT, { recursive: true });
const RUN = 'fixture-e2-burst';
const shot = (page: Page, name: string): Promise<Buffer> => page.screenshot({ path: join(OUT, name), fullPage: true });

async function open(page: Page, path = '/'): Promise<void> {
  const csv = page.waitForResponse((r) => r.url().endsWith('/images.csv'));
  await page.goto(path);
  await expect(page.getByTestId('mode')).toContainText(`REPLAY ${RUN}`);
  await csv;
}
const seek = async (page: Page, ms: number): Promise<void> => {
  await scrub(page, ms);
  await page.waitForTimeout(250);
};

test('map: light, mid-burst, dots travelling, workers panel', async ({ page }) => {
  await open(page);
  await seek(page, 62_000);
  await page.getByTestId('speed-10').click();
  await page.getByTestId('play').click();
  await expect.poll(() => page.getByTestId('slot-grid').locator('li[data-state="running"]').count(), { timeout: 20_000 }).toBeGreaterThan(5);
  await page.locator('[data-station="workers"]').click();
  await page.waitForTimeout(1200);
  await shot(page, '01-map-light-workers-panel.png');
  await page.getByTestId('play').click();
});

test('map: dark presentation mode, DLQ-free, scaling ring', async ({ page }) => {
  await open(page, '/?present=1');
  await seek(page, 112_000);
  await shot(page, '02-map-dark-present.png');
});

test('map: reduced motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await open(page);
  await seek(page, 150_000);
  await shot(page, '03-map-reduced-motion.png');
});

test('timeline: light, playhead mid-run, markers and scaling delay', async ({ page }) => {
  await open(page, '/timeline');
  await seek(page, 205_000);
  await page.locator('[data-testid="marker-lane"] [data-kind="alarm"]').first().hover();
  await shot(page, '04-timeline-light.png');
});

test('timeline: dark, whole run', async ({ page }) => {
  await open(page, '/timeline?present=1');
  await seek(page, 454_000);
  await shot(page, '05-timeline-dark-end.png');
});

test('upload: receipt and before/after (API mocked, fixture environment has none)', async ({ page }) => {
  const BASE = 1_765_700_000_000;
  // a small gradient "photo" so the before/after pair is not two grey boxes
  const svg = (w: number, h: number): Buffer =>
    Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#8a8f87"/><stop offset="1" stop-color="#2b2d2a"/></linearGradient></defs><rect width="${w}" height="${h}" fill="url(#g)"/><circle cx="${w * 0.7}" cy="${h * 0.35}" r="${h * 0.16}" fill="#d9d4c7"/><path d="M0 ${h} L${w * 0.35} ${h * 0.55} L${w * 0.6} ${h * 0.8} L${w * 0.8} ${h * 0.62} L${w} ${h * 0.9} V${h} Z" fill="#14150f"/></svg>`);
  await page.route('**/config.json', async (route: Route) => {
    const res = await route.fetch();
    await route.fulfill({ json: { ...((await res.json()) as object), api_base: '/api' } });
  });
  await page.route('**/api/v1/uploads', (route) =>
    route.fulfill({ status: 201, json: { image_id: '0193abcd', upload: { url: 'http://localhost:4173/__s3/', fields: { key: 'uploads/0193abcd/original.jpg', policy: 'P' } }, expires_at: 'x', status_url: '/api/v1/images/0193abcd', ws_topic: 'image:0193abcd' } }),
  );
  await page.route('**/__s3/', (route) => route.fulfill({ status: 204 }));
  await page.route('**/api/v1/images/0193abcd', (route) =>
    route.fulfill({
      json: {
        image_id: '0193abcd', status: 'DONE', t_accepted: BASE, t_uploaded: BASE + 1840, t_queued: BASE + 2430, t_picked: BASE + 2700, t_written: BASE + 2890, t_done: BASE + 2910,
        worker_task: '7f3a99', worker_arch: 'ARM64', worker_capacity: 'FARGATE_SPOT', worker_az: 'ap-south-1b', src_bytes: 4_404_019, bytes_out: 38_912, had_gps: true, src_version_id: '3f9abc',
        outputs: { 'md.webp': { key: 't/0193abcd/v1/md.webp', bytes: 38_912, w: 480, h: 320 } },
      },
    }),
  );
  await page.route('**/t/0193abcd/v1/md.webp', (route) => route.fulfill({ status: 200, contentType: 'image/svg+xml', body: svg(480, 320) }));
  await open(page, `/upload?run=demo-day&replay=${RUN}`);
  await page.getByTestId('file-input').setInputFiles({ name: 'IMG_2041.png', mimeType: 'image/png', buffer: makePng(1200, 800) });
  await expect(page.getByTestId('receipt').locator('[data-stage="done"][data-done="true"]')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId('thumb')).toBeVisible();
  await page.waitForTimeout(300);
  await shot(page, '06-upload-receipt.png');
});

test('lab: fixture report with recorded chart and numbers', async ({ page }) => {
  await open(page, '/lab/fixture-e2');
  await expect(page.getByTestId('lab-chart')).toBeVisible();
  await page.waitForTimeout(300);
  await shot(page, '07-lab-report.png');
});

test('build: chain, flags, module diagram, strategies, cost', async ({ page }) => {
  await open(page, '/build');
  await expect(page.getByTestId('cost-table')).toBeVisible();
  await shot(page, '08-build.png');
});
