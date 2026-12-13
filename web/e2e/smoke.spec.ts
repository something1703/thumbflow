import { expect, test, type Page, type Route } from '@playwright/test';
import { scrub } from './helpers';

// Smoke tests against `vite preview` of the fixture build: five screens render, replay plays at 10x, nothing
// touches AWS. The run is the synthetic fixture (src/fixtures), served at /runs/fixture-e2-burst/.

const RUN = 'fixture-e2-burst';

async function open(page: Page, path = '/'): Promise<void> {
  const csv = page.waitForResponse((r) => r.url().endsWith(`/runs/${RUN}/images.csv`));
  await page.goto(path);
  await expect(page.getByTestId('mode')).toContainText(`REPLAY ${RUN}`);
  await csv;
}

const clockSeconds = async (page: Page): Promise<number> => {
  const t = (await page.getByTestId('position').first().textContent()) ?? '';
  const m = /T\+(?:(\d+):)?(\d\d):(\d\d)/.exec(t);
  return m ? Number(m[1] ?? 0) * 3600 + Number(m[2]) * 60 + Number(m[3]) : -1;
};

test.describe('Map', () => {
  test('renders the metro line, slot grid, ticker and a station panel with values from config.json', async ({ page }) => {
    await open(page);
    await expect(page.getByRole('navigation', { name: 'Screens' }).getByRole('link')).toHaveCount(5);
    for (const id of ['upload', 'originals', 'queue', 'workers', 'thumbnails', 'ledger', 'dlq', 'bf-queue', 'bf-dlq']) {
      await expect(page.locator(`[data-station="${id}"]`)).toBeVisible();
    }
    await expect(page.locator('[data-station="gate"]')).toHaveCount(0); // gate off in the fixture config
    await expect(page.getByTestId('slot-grid').locator('li')).toHaveCount(10);
    await expect(page.getByTestId('ticker')).toBeVisible();

    await page.locator('[data-station="workers"]').click();
    const panel = page.getByTestId('panel-config');
    await expect(panel).toContainText('0.50 vCPU, 1.0 GB');
    await expect(panel).toContainText('+1/+2/+4/+8');
    await expect(panel).toContainText('0 / 10');
    await page.locator('[data-station="queue"]').click();
    await expect(page.getByTestId('panel-config')).toContainText('120 s');
    await expect(page.getByTestId('panel-config')).toContainText('14 days');
  });

  test('replay at 10x: clock, queue counter, slots, AZ split and dots follow the recorded run', async ({ page }) => {
    await open(page);
    await page.getByTestId('speed-10').click();
    await expect(page.getByTestId('mode')).toContainText('×10');
    await page.getByTestId('play').click();

    // 10x: ~1 s of wall time is ~10 s of run time
    await expect.poll(() => clockSeconds(page), { timeout: 15_000 }).toBeGreaterThan(70);
    await expect(page.getByTestId('ticker')).toContainText('live-visible → ALARM');
    await expect(page.getByTestId('ticker')).toContainText('scale-out live 0 → 8 tasks');

    await expect.poll(() => page.getByTestId('slot-grid').locator('li[data-state="pending"]').count(), { timeout: 10_000 }).toBeGreaterThan(0);
    await expect.poll(() => page.getByTestId('slot-grid').locator('li[data-state="running"]').count(), { timeout: 15_000 }).toBeGreaterThan(5);
    await expect(page.locator('[data-station="queue"] .st-count')).toContainText('waiting');
    await expect(page.locator('[data-station="thumbnails"] .st-count')).toContainText('written');
    await expect.poll(() => page.getByTestId('dots').locator('circle').count()).toBeGreaterThan(0);
    await expect(page.getByTestId('dot-legend')).toContainText(/1 dot = \d+ images?/);
  });

  test('replay keeps working with the network cut after load', async ({ page, context }) => {
    await open(page);
    await context.setOffline(true);
    await page.getByTestId('speed-10').click();
    await page.getByTestId('play').click();
    await expect.poll(() => clockSeconds(page), { timeout: 15_000 }).toBeGreaterThan(40);
    await page.keyboard.press('3'); // client-side navigation, no request
    await expect(page.locator('svg[data-chart="depth"]')).toBeVisible();
    await expect(page.locator('svg[data-chart="depth"] path[data-series="real"]')).toBeVisible();
  });

  test('reduced motion: counters tick, nothing travels', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await open(page);
    await expect(page.getByTestId('dots')).toHaveCount(0);
    await expect(page.getByTestId('dot-legend')).toContainText('Reduced motion');
  });
});

test.describe('Timeline', () => {
  test('four charts share one axis; both depth lines, event markers and the scaling delay are drawn', async ({ page }) => {
    await open(page, '/timeline');
    for (const c of ['depth', 'tasks', 'latency', 'outcomes']) await expect(page.locator(`svg[data-chart="${c}"]`)).toBeVisible();
    await expect(page.locator('svg[data-chart="depth"] path[data-series="real"]')).toBeVisible();
    await expect(page.locator('svg[data-chart="depth"] path[data-series="autoscaler"]')).toBeVisible();
    await expect(page.getByTestId('scaling-delay')).toContainText('scaling delay 44 s');
    // per-image charts need images.csv (loaded lazily)
    await expect(page.locator('svg[data-chart="latency"] path[data-series="p95"]')).toBeVisible();
    await expect(page.locator('svg[data-chart="outcomes"] rect.o-done').first()).toBeVisible();
    await expect(page.locator('svg[data-chart="tasks"] path[data-series="desired"]')).toBeVisible();

    // charts fill their column (guards against measuring the container before it mounts)
    const [svgW, boxW] = await page.locator('svg[data-chart="depth"]').evaluate((el) => [el.getBoundingClientRect().width, (el.parentElement as HTMLElement).getBoundingClientRect().width]);
    expect(Math.abs((svgW ?? 0) - (boxW ?? 0))).toBeLessThan(2);

    // all four plot areas start at the same x (shared time axis)
    const xs = await page.locator('svg[data-chart] line.axis[y1]').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().left)));
    expect(new Set(xs).size).toBe(1);

    // hover a marker: the recorded event is shown verbatim
    await page.locator('[data-testid="marker-lane"] [data-kind="alarm"]').first().hover();
    await expect(page.getByTestId('marker-raw')).toContainText('"kind": "alarm"');
  });

  test('controls: 10x play, scrubber, marker jump, keyboard', async ({ page }) => {
    await open(page, '/timeline');
    await page.getByTestId('speed-10').click();
    await page.getByTestId('play').click();
    await expect.poll(() => clockSeconds(page), { timeout: 12_000 }).toBeGreaterThan(30);
    await page.keyboard.press('Space');
    await expect(page.getByTestId('play')).toHaveText('Play');
    const paused = await clockSeconds(page);
    await page.waitForTimeout(400);
    expect(await clockSeconds(page)).toBe(paused);

    await scrub(page, 200_000);
    await expect.poll(() => clockSeconds(page)).toBe(200);
    await page.keyboard.press('ArrowRight');
    await expect.poll(() => clockSeconds(page)).toBe(205);
    await page.keyboard.press('Shift+ArrowRight'); // next marker after 205 s: the 306 s alarm
    await expect.poll(() => clockSeconds(page)).toBe(306);
    await page.keyboard.press('Shift+ArrowLeft');
    await expect.poll(() => clockSeconds(page)).toBeLessThan(306);
    await page.keyboard.press('['); // one step slower than 10x
    await expect(page.getByTestId('mode')).toContainText('×4');
  });
});

test.describe('Upload', () => {
  test('without an API in config.json the drop zone is present but disabled, and the QR code is drawn', async ({ page }) => {
    await open(page, '/upload');
    await expect(page.getByTestId('dropzone')).toBeVisible();
    await expect(page.getByTestId('upload-disabled')).toBeVisible();
    await expect(page.getByTestId('file-input')).toBeDisabled();
    await expect(page.locator('svg.qr')).toBeVisible();
    await expect(page.getByTestId('qr-url')).toContainText('/upload?run=adhoc');
  });

  test('a mocked upload fills the receipt in stage order, shows before/after and the GPS line', async ({ page }) => {
    const BASE = 1_765_700_000_000;
    const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==', 'base64');
    let s3Body: Buffer | null = null;
    let polls = 0;

    await page.route('**/config.json', async (route: Route) => {
      const res = await route.fetch();
      const cfg = (await res.json()) as Record<string, unknown>;
      await route.fulfill({ json: { ...cfg, api_base: '/api' } });
    });
    await page.route('**/api/v1/uploads', (route) =>
      route.fulfill({
        status: 201,
        json: {
          image_id: '0193abcd',
          upload: { url: 'http://localhost:4173/__s3/', fields: { key: 'uploads/0193abcd/original.png', 'Content-Type': 'image/png', 'x-amz-meta-run-id': 'adhoc', policy: 'P', 'x-amz-signature': 'S' } },
          expires_at: '2026-12-14T10:05:00Z',
          status_url: '/api/v1/images/0193abcd',
          ws_topic: 'image:0193abcd',
        },
      }),
    );
    await page.route('**/__s3/', (route) => {
      s3Body = route.request().postDataBuffer();
      return route.fulfill({ status: 204 });
    });
    await page.route('**/api/v1/images/0193abcd', (route) => {
      polls++;
      const early = polls < 3;
      return route.fulfill({
        json: early
          ? { image_id: '0193abcd', status: 'PROCESSING', t_accepted: BASE, t_uploaded: BASE + 1840, t_queued: BASE + 2430, t_picked: BASE + 2700, worker_task: '7f3a99', worker_arch: 'ARM64', worker_capacity: 'FARGATE_SPOT', worker_az: 'ap-south-1b' }
          : {
              image_id: '0193abcd', status: 'DONE', t_accepted: BASE, t_uploaded: BASE + 1840, t_queued: BASE + 2430, t_picked: BASE + 2700, t_written: BASE + 2890, t_done: BASE + 2910,
              worker_task: '7f3a99', worker_arch: 'ARM64', worker_capacity: 'FARGATE_SPOT', worker_az: 'ap-south-1b', src_bytes: 4_404_019, bytes_out: 38_912, had_gps: true, src_version_id: '3f9abc',
              outputs: { 'md.webp': { key: 't/0193abcd/v1/md.webp', bytes: 38_912, w: 480, h: 320 }, 'sm.webp': { key: 't/0193abcd/v1/sm.webp', bytes: 1, w: 160, h: 160 } },
            },
      });
    });
    await page.route('**/t/0193abcd/v1/md.webp', (route) => route.fulfill({ status: 200, contentType: 'image/png', body: png }));

    await open(page, `/upload?replay=${RUN}`);
    await expect(page.getByTestId('file-input')).toBeEnabled();
    await page.getByTestId('file-input').setInputFiles({ name: 'IMG_2041.png', mimeType: 'image/png', buffer: png });

    const receipt = page.getByTestId('receipt');
    await expect(receipt).toContainText('IMG_2041.png');
    await expect(receipt.locator('[data-stage="done"][data-done="true"]')).toBeVisible({ timeout: 15_000 });
    const stages = await receipt.locator('[data-stage]').evaluateAll((els) => els.map((e) => e.getAttribute('data-stage')));
    expect(stages).toEqual(['accepted', 'uploaded', 'queued', 'picked', 'written', 'done']);
    await expect(receipt).toContainText('+1.84 s');
    await expect(receipt).toContainText('task 7f3a · arm64 · Spot · ap-south-1b');
    await expect(receipt).toContainText('end-to-end 1.07 s from upload');
    await expect(page.getByTestId('thumb')).toBeVisible();
    // the object URL for the original must outlive the width/height update that follows decoding
    await expect.poll(() => page.getByAltText('Your original').evaluate((i) => (i as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);
    await expect(page.getByTestId('gps-line')).toContainText('Location data in original: yes · in thumbnails: removed');

    // S3 requires the file as the last multipart field
    const body = (s3Body as Buffer | null)?.toString('latin1') ?? '';
    expect(body.indexOf('name="policy"')).toBeGreaterThan(-1);
    expect(body.indexOf('name="file"')).toBeGreaterThan(body.indexOf('name="x-amz-signature"'));
  });

  test('a file the config refuses is rejected in the browser, with the reason', async ({ page }) => {
    await page.route('**/config.json', async (route: Route) => {
      const res = await route.fetch();
      const cfg = (await res.json()) as Record<string, unknown>;
      await route.fulfill({ json: { ...cfg, api_base: '/api' } });
    });
    await open(page, `/upload?replay=${RUN}`);
    await page.getByTestId('file-input').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('hello') });
    await expect(page.getByTestId('upload-error')).toContainText('UNSUPPORTED_TYPE');
  });
});

test.describe('Lab', () => {
  test('lists every experiment, shows a printed-report layout, and replays a recorded run', async ({ page }) => {
    await open(page, '/lab');
    await expect(page.getByRole('navigation', { name: 'Experiments' }).getByRole('link')).toHaveCount(11); // E1-E9, E7b + fixture
    await expect(page.getByTestId('lab-report')).toContainText('Question');
    await page.getByRole('link', { name: /FIXTURE burst/ }).click();
    await expect(page.getByTestId('lab-report')).toContainText('FIXTURE: synthetic data');
    await expect(page.getByTestId('lab-chart')).toBeVisible();
    await expect(page.locator('[data-testid="lab-chart"] svg[data-chart="depth"]')).toBeVisible();
    const numbers = page.getByTestId('lab-numbers');
    await expect(numbers).toContainText('peak tasks');
    await expect(numbers).toContainText('cost per 1,000 thumbnails');
    await page.getByTestId('replay-run').click();
    await expect(page).toHaveURL(/\/timeline\?replay=fixture-e2-burst/);
    await expect(page.locator('svg[data-chart="depth"]')).toBeVisible();
  });

  test('an experiment without a recording says so instead of inventing numbers', async ({ page }) => {
    await open(page, '/lab/e2-burst');
    await expect(page.getByTestId('lab-result')).toContainText('No recording yet');
    await expect(page.getByTestId('lab-report')).toContainText('Not written yet');
  });
});

test.describe('Build', () => {
  test('shows the deployed chain, flags, module diagram, strategies and cost per 1,000', async ({ page }) => {
    await open(page, '/build');
    const chain = page.getByTestId('chain');
    await expect(chain).toContainText('sha-fixture00000');
    await expect(chain).toContainText('uc15-dev-live:0');
    const flags = page.getByTestId('flags');
    await expect(flags).toContainText('scaling_mode');
    await expect(flags).toContainText('step_visible');
    await expect(page.getByTestId('module-diagram')).toBeVisible();
    await expect(page.getByTestId('rolling')).toContainText('214 s');
    await expect(page.getByTestId('cost-table')).toContainText(RUN);
  });
});

test.describe('Shortcuts and modes', () => {
  test('1-5 switch screens; D toggles the theme; F hides chrome; R opens the replay picker', async ({ page }) => {
    await open(page);
    const nav = page.getByRole('navigation', { name: 'Screens' });
    for (const [key, name] of [['2', 'Upload'], ['3', 'Timeline'], ['4', 'Lab'], ['5', 'Build'], ['1', 'Map']] as const) {
      await page.keyboard.press(key);
      await expect(nav.getByRole('link', { name: new RegExp(name) })).toHaveAttribute('aria-current', 'page');
    }
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.keyboard.press('d');
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await page.keyboard.press('d');
    await page.keyboard.press('r');
    await expect(page.getByRole('dialog', { name: 'Choose a recorded run' })).toContainText(RUN);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.keyboard.press('f');
    await expect(page.getByRole('banner')).toHaveCount(0);
    await page.keyboard.press('f');
    await expect(page.getByRole('banner')).toBeVisible();
  });

  test('?present=1 starts dark with the larger type scale and hides hover-only details', async ({ page }) => {
    await open(page, '/timeline?present=1');
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await expect(page.locator('html')).toHaveAttribute('data-present', '1');
    const size = await page.evaluate(() => getComputedStyle(document.documentElement).fontSize);
    expect(size).toBe('20px');
    await expect(page.locator('.event-log')).toBeHidden();
  });

  test('sticky parameters follow the user between screens', async ({ page }) => {
    await open(page, '/?present=1');
    await page.getByRole('navigation', { name: 'Screens' }).getByRole('link', { name: /Build/ }).click();
    await expect(page).toHaveURL(/\/build\?present=1/);
  });

  test('an unknown run shows an error, not a blank screen', async ({ page }) => {
    await page.goto('/?replay=does-not-exist');
    await expect(page.getByRole('alert')).toContainText('does-not-exist');
  });
});
