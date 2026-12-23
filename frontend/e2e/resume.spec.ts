/**
 * B-2 with real hls.js: after a fatal network event the new stream must continue what the
 * operator was doing. Network failures are injected with page.route; the fixture adapter is the
 * only playback source (no real endpoint exists).
 */
import { expect, test, type Page, type Route } from '@playwright/test';

const SHOTS = process.env.KLIPER_SCREENSHOTS ?? 'test-results/screenshots';
const phase = (page: Page) => page.locator('[data-phase]').first().getAttribute('data-phase');
const media = (page: Page) =>
  page.evaluate(() => {
    const v = document.querySelector('video')!;
    return { paused: v.paused, time: v.currentTime, blobs: (window as unknown as { __blobs?: () => number }).__blobs?.() ?? -1 };
  });
const issued = (page: Page) =>
  page.evaluate(() => (window as unknown as { __fixturePlayback: { issued: number } }).__fixturePlayback.issued);
const setFault = (page: Page, patch: Record<string, number | undefined>) =>
  page.evaluate((p) => {
    Object.assign((window as unknown as { __fixturePlayback: { faults: object } }).__fixturePlayback.faults, p);
  }, patch);

async function demoAt(page: Page, query: string) {
  await page.addInitScript(() => {
    const live = new Set<string>();
    const create = URL.createObjectURL.bind(URL);
    const revoke = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = (o: Blob | MediaSource) => {
      const url = create(o);
      if (o instanceof MediaSource) live.add(url);
      return url;
    };
    URL.revokeObjectURL = (u: string) => {
      live.delete(u);
      revoke(u);
    };
    (window as unknown as { __blobs: () => number }).__blobs = () => live.size;
  });
  await page.goto(`/${query}`);
  const mse = await page.evaluate(() => 'MediaSource' in window || 'ManagedMediaSource' in window);
  test.skip(!mse, 'no Media Source Extensions in this browser build');
  await page.getByRole('button', { name: 'Otvori demo režim' }).click();
}
const openChannel = async (page: Page, index = 0) => {
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await page.getByRole('link', { name: 'Otvori' }).nth(index).click();
};
const waitPlaying = (page: Page, timeout = 40_000) =>
  expect.poll(async () => (await phase(page)) === 'playing' && (await media(page)).time > 1, { timeout }).toBe(true);

const errors: string[] = [];
test.beforeEach(({ page }) => {
  errors.length = 0;
  page.on('pageerror', (e) => errors.push(e.message));
});
test.afterEach(() => expect(errors).toEqual([]));

test('Live: playback continues after a fatal network event during a ticket renewal', async ({ page }) => {
  test.setTimeout(180_000);
  let blocked = false;
  await demoAt(page, '?fixture-ttl=40');
  await openChannel(page);
  await waitPlaying(page);
  const t0 = Date.now();
  const before = await issued(page);
  await setFault(page, { delayMs: 8_000 }); // the renewal (due at ~30 s) takes 8 s to be answered
  await page.route('**/live.m3u8', (route: Route) => (blocked ? route.fulfill({ status: 403, body: 'expired' }) : route.continue()));
  // Wait until the renewal request is really in flight, then break the playing stream.
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __fixturePlayback: { pending: number } }).__fixturePlayback.pending), { timeout: 60_000, intervals: [100] })
    .toBe(1);
  blocked = true; // hls.js gives up on the playlist reload while the renewal is still pending
  await expect.poll(() => phase(page), { timeout: 60_000 }).toBe('reconnecting');
  const pendingAtFatal = await page.evaluate(() => (window as unknown as { __fixturePlayback: { pending: number } }).__fixturePlayback.pending);
  test.info().annotations.push({ type: 'renewal in flight when the stream failed (pending requests)', description: `${pendingAtFatal} after ${Math.round((Date.now() - t0) / 1000)} s` });
  await setFault(page, { delayMs: 0 });
  blocked = false;
  await waitPlaying(page, 60_000);
  const after = await media(page);
  expect(after.paused).toBe(false);
  expect(await issued(page)).toBeGreaterThan(before);
});

test('DVR: reconnect returns to the position the operator was at', async ({ page }) => {
  test.setTimeout(240_000);
  let blocked = false;
  await demoAt(page, '?fixture-ttl=300');
  await page.getByRole('link', { name: 'DVR', exact: true }).click();
  await page.getByRole('button', { name: 'Pusti' }).first().click();
  await waitPlaying(page);
  await page.evaluate(() => void (document.querySelector('video')!.currentTime = 30));
  await page.waitForTimeout(2_000);
  const pos = (await media(page)).time;
  expect(pos).toBeGreaterThan(28);
  await page.route('**/seg*.ts', (route) => (blocked ? route.fulfill({ status: 403, body: 'expired' }) : route.continue()));
  blocked = true;
  await expect.poll(() => phase(page), { timeout: 150_000 }).toBe('reconnecting');
  const atFailure = (await media(page)).time;
  blocked = false;
  await waitPlaying(page, 60_000);
  const resumed = await media(page);
  test.info().annotations.push({ type: 'position before / at failure / after reconnect (s)', description: `${pos.toFixed(1)} / ${atFailure.toFixed(1)} / ${resumed.time.toFixed(1)}` });
  expect(resumed.time).toBeGreaterThan(pos - 1); // not back at 0
  expect(resumed.paused).toBe(false);
});

test('Live: a deliberate pause survives a reconnect', async ({ page }) => {
  test.setTimeout(240_000);
  let blocked = false;
  await demoAt(page, '?fixture-ttl=300');
  await openChannel(page);
  await waitPlaying(page);
  await page.getByRole('button', { name: /Pause/ }).first().click();
  await expect.poll(() => phase(page)).toBe('paused');
  const before = await issued(page);
  await page.route('**/live.m3u8', (route) => (blocked ? route.fulfill({ status: 403, body: 'expired' }) : route.continue()));
  blocked = true;
  await expect.poll(async () => (await issued(page)) > before, { timeout: 150_000, message: 'a reconnect must have happened' }).toBe(true);
  blocked = false;
  await expect.poll(async () => (await media(page)).paused === true && (await phase(page)) === 'paused', { timeout: 60_000 }).toBe(true);
  await page.waitForTimeout(3_000);
  expect((await media(page)).paused).toBe(true); // still paused, not resumed by the reconnect
  expect(await phase(page)).toBe('paused');
  await page.screenshot({ path: `${SHOTS}/34-reconnect-keeps-pause.png` });
});

test('changing channel leaves exactly one stream and no leftover media', async ({ page }) => {
  test.setTimeout(120_000);
  await demoAt(page, '?fixture-ttl=300');
  await openChannel(page, 0);
  await waitPlaying(page);
  await openChannel(page, 1);
  await waitPlaying(page);
  await expect(page.locator('video')).toHaveCount(1);
  await expect.poll(async () => (await media(page)).blobs).toBe(1);
  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.locator('video')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => (window as unknown as { __blobs: () => number }).__blobs())).toBe(0);
});
