/**
 * Playback reliability in a real browser (Phase 2D.2): URL renewal limits, a failed renewal that
 * must not end valid playback, slow backends and secrecy of playback URLs. The backend is the
 * labelled fixture adapter with fault injection (`?fixture-ttl`, `?fixture-fail-after`,
 * `?fixture-delay`); no real playback endpoint exists yet.
 */
import { expect, test, type Page } from '@playwright/test';

const SHOTS = process.env.KLIPER_SCREENSHOTS ?? 'test-results/screenshots';
const shot = (page: Page, name: string) => page.screenshot({ path: `${SHOTS}/${name}.png` });

interface Counters { issued: number; failed: number; peak: number }
const counters = (page: Page) =>
  page.evaluate(() => {
    const m = (window as unknown as { __fixturePlayback: Counters }).__fixturePlayback;
    return { issued: m.issued, failed: m.failed, peak: m.peak };
  });
const phase = (page: Page) => page.locator('[data-phase]').first().getAttribute('data-phase');

/** Demo mode, then the channel list (no players), then one channel's detail with one player. */
async function openDetail(page: Page, query: string) {
  await page.goto(`/${query}`);
  const mse = await page.evaluate(() => 'MediaSource' in window || 'ManagedMediaSource' in window);
  test.skip(!mse, 'This browser build has no Media Source Extensions, so hls.js cannot play.');
  await page.getByRole('button', { name: 'Otvori demo režim' }).click();
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  // The dashboard's ten players are gone; count only what this one player does.
  await page.evaluate(() => {
    (window as unknown as { __fixturePlayback: { peak: number } }).__fixturePlayback.peak = 0;
  });
  const before = await counters(page);
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  return before;
}

const advancing = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<boolean>((resolve) => {
        const v = document.querySelector('video')!;
        const t = v.currentTime;
        setTimeout(() => resolve(v.currentTime > t), 1200);
      }),
  );

/** Longest time the picture stood still during `ms`. */
const longestFreeze = (page: Page, ms: number) =>
  page.evaluate(
    (duration) =>
      new Promise<number>((resolve) => {
        const video = document.querySelector('video')!;
        let last = video.currentTime;
        let since = performance.now();
        let worst = 0;
        const timer = setInterval(() => {
          const now = performance.now();
          if (video.currentTime !== last) {
            last = video.currentTime;
            since = now;
          }
          worst = Math.max(worst, now - since);
        }, 100);
        setTimeout(() => {
          clearInterval(timer);
          resolve(worst);
        }, duration);
      }),
    ms,
  );

const errors: string[] = [];
test.beforeEach(({ page }) => {
  errors.length = 0;
  page.on('pageerror', (e) => errors.push(e.message));
});
test.afterEach(() => expect(errors).toEqual([]));

/** Nothing on the page may carry a playback URL or its signature. */
async function expectNoPlaybackUrl(page: Page) {
  const html = await page.content();
  expect(html).not.toMatch(/\/synthetic\/signed\//);
  expect(html).not.toMatch(/session=|\.m3u8/);
}

test('UI-1: a ticket shorter than the minimum is refused, never renewed in a loop', async ({ page }) => {
  test.setTimeout(90_000);
  const media: string[] = [];
  page.on('request', (r) => r.url().includes('/synthetic/') && media.push(r.url()));
  const before = await openDetail(page, '?fixture-ttl=2');
  await expect(page.getByText('Reprodukcija nije uspela.').first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole('alert').first()).toContainText('prekratkim rokom');
  await page.waitForTimeout(10_000); // a loop would keep asking
  const after = await counters(page);
  expect(after.issued - before.issued).toBe(5); // 1 + the 4 bounded retries
  expect(after.peak).toBe(1);
  expect(media).toEqual([]); // nothing was ever attached
  await expectNoPlaybackUrl(page);
  await shot(page, '31-ticket-too-short');
});

test('UI-1: a short valid ticket renews at a bounded rate with one stream at a time', async ({ page }) => {
  test.setTimeout(90_000);
  // 7 s nominal leaves 6-7 s at receipt (expiry is whole seconds): above the 5 s minimum.
  const before = await openDetail(page, '?fixture-ttl=7');
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  const freeze = await longestFreeze(page, 20_000);
  const after = await counters(page);
  const renewals = after.issued - before.issued;
  test.info().annotations.push(
    { type: 'ttl 7 s, 20 s window: requests', description: String(renewals) },
    { type: 'ttl 7 s: longest freeze (ms)', description: String(Math.round(freeze)) },
  );
  expect(renewals).toBeLessThanOrEqual(10); // a 6 s ticket is renewed about every 3 s
  expect(after.peak).toBe(1);
  expect(await phase(page)).toBe('playing');
  expect(freeze).toBeLessThan(5000);
});

test('UI-2: a renewal that always fails does not stop valid playback; it ends clearly after expiry', async ({ page }) => {
  test.setTimeout(150_000);
  // 20 s ticket: renewal is attempted at about 15 s, five seconds before the URL expires.
  const before = await openDetail(page, '?fixture-ttl=20');
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  // From now on the backend refuses every further ticket request.
  await page.evaluate(() => {
    const m = (window as unknown as { __fixturePlayback: { issued: number; faults: { failAfter?: number } } }).__fixturePlayback;
    m.faults.failAfter = m.issued;
  });
  await expect.poll(async () => (await counters(page)).failed, { timeout: 30_000 }).toBeGreaterThan(before.failed);
  // The renewal failed, yet the URL is still valid for a few seconds: playback must go on.
  expect(await phase(page)).toBe('playing');
  expect(await advancing(page)).toBe(true);
  await shot(page, '32-renewal-failed-still-playing');
  // Only once the URL has really expired does the player reconnect, and it gives up after the bound.
  await expect(page.getByText('Reprodukcija nije uspela.').first()).toBeVisible({ timeout: 90_000 });
  const after = await counters(page);
  expect(after.failed - before.failed).toBeLessThanOrEqual(2 + 4 + 1);
  expect(after.peak).toBe(1);
  await expect(page.getByRole('button', { name: 'Pokušaj ponovo' }).first()).toBeVisible();
  await expectNoPlaybackUrl(page);
  await shot(page, '33-renewal-failed-expired');
});

test('UI-2: a slow backend never produces parallel requests and playback comes back', async ({ page }) => {
  test.setTimeout(150_000);
  const tokens = new Set<string>();
  page.on('response', (r) => {
    const m = /\/synthetic\/signed\/(\d+\.[0-9a-f]{8})\//.exec(r.url());
    if (m && r.url().endsWith('live.m3u8')) tokens.add(m[1]!);
  });
  await openDetail(page, '?fixture-ttl=12&fixture-delay=4000');
  await expect.poll(() => tokens.size, { timeout: 90_000 }).toBeGreaterThanOrEqual(3);
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  expect((await counters(page)).peak).toBe(1);
  await expectNoPlaybackUrl(page);
});

test('a refused stream and an exhausted retry show no playback URL anywhere', async ({ page }) => {
  test.setTimeout(150_000);
  await page.route('**/live.m3u8', (route) => route.fulfill({ status: 403, body: 'expired' }));
  await openDetail(page, '');
  await expectNoPlaybackUrl(page);
  await expect(page.getByText('Reprodukcija nije uspela.').first()).toBeVisible({ timeout: 90_000 });
  await expect(page.getByRole('alert').first()).toContainText('HTTP 403');
  await expectNoPlaybackUrl(page);
});

test('players closed during renewal churn leave no media resource behind', async ({ page }) => {
  test.setTimeout(120_000);
  await page.addInitScript(() => {
    (window as unknown as { __kliperHls: object }).__kliperHls = { instances: [], log: [] };
    const live = new Set<string>();
    const create = URL.createObjectURL.bind(URL);
    const revoke = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = (object: Blob | MediaSource) => {
      const url = create(object);
      if (object instanceof MediaSource) live.add(url);
      return url;
    };
    URL.revokeObjectURL = (url: string) => {
      live.delete(url);
      revoke(url);
    };
    (window as unknown as { __blobs: () => number }).__blobs = () => live.size;
  });
  await openDetail(page, '?fixture-ttl=6');
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  await page.waitForTimeout(14_000); // several renewals
  // A renewal that began before the player was disposed is legitimate and may still finish; one
  // that begins after is a leak. React removes the element first and runs the cleanup (dispose)
  // moments later, so the bound is the dispose itself: dispose() clears the renewal timers and
  // only then destroys the HLS instance, so a request after `hlsDestroying` is after dispose.
  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.locator('video')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => (window as unknown as { __blobs: () => number }).__blobs())).toBe(0);
  const settled = await counters(page);
  await page.waitForTimeout(8_000); // a leaked timer would keep asking
  const after = await counters(page);
  const late = await page.evaluate(() => {
    const w = window as unknown as {
      __kliperHls: { log: { t: number; event: string }[] };
      __fixturePlayback: { log: { startedAt: number }[] };
    };
    const destroyed = Math.max(...w.__kliperHls.log.filter((e) => e.event === 'hlsDestroying').map((e) => e.t));
    return w.__fixturePlayback.log.filter((r) => r.startedAt > destroyed).length;
  });
  expect(late).toBe(0); // no request began after the player was disposed
  expect(after.issued).toBe(settled.issued); // and nothing finished late either
});
