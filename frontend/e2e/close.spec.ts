/**
 * Closing a player in every browser. A reviewer reported a Firefox deviation on close; this
 * spec records what each browser actually does (console output, media element events, requests
 * after close, leftover resources) and asserts only the invariants that must hold everywhere.
 * Observations are attached as annotations; no cause is asserted.
 */
import { expect, test, type Page } from '@playwright/test';

const phase = (page: Page) => page.locator('[data-phase]').first().getAttribute('data-phase');

async function open(page: Page, query: string) {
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

/** Records the events and error state of the first <video> so they survive its removal. */
const watchVideo = (page: Page) =>
  page.evaluate(() => {
    const log: string[] = [];
    (window as unknown as { __videoLog: string[] }).__videoLog = log;
    const video = document.querySelector('video')!;
    for (const name of ['error', 'abort', 'emptied', 'pause', 'suspend', 'stalled', 'ended']) {
      video.addEventListener(name, () => log.push(`${name}${video.error ? `(code ${video.error.code})` : ''}`));
    }
  });
const videoLog = (page: Page) => page.evaluate(() => (window as unknown as { __videoLog: string[] }).__videoLog);

interface Seen { console: string[]; errors: string[]; mediaRequestsAfterClose: string[] }
function observe(page: Page): Seen & { closed: () => void } {
  const seen: Seen = { console: [], errors: [], mediaRequestsAfterClose: [] };
  let closed = false;
  page.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning') seen.console.push(`${m.type()}: ${m.text().slice(0, 200)}`);
  });
  page.on('pageerror', (e) => seen.errors.push(e.message));
  page.on('request', (r) => {
    if (closed && r.url().includes('/synthetic/')) seen.mediaRequestsAfterClose.push(r.url());
  });
  return Object.assign(seen, { closed: () => void (closed = true) });
}

const settled = async (page: Page, seen: ReturnType<typeof observe>, label: string) => {
  await page.waitForTimeout(4_000); // anything a leaked player would still do
  const blobs = await page.evaluate(() => (window as unknown as { __blobs: () => number }).__blobs());
  test.info().annotations.push(
    { type: `${label}: console errors/warnings`, description: seen.console.join(' | ') || 'none' },
    { type: `${label}: video events around close`, description: (await videoLog(page).catch(() => [])).join(', ') || 'none' },
  );
  expect(seen.errors).toEqual([]);
  expect(seen.mediaRequestsAfterClose).toEqual([]);
  expect(blobs).toBe(0);
};

test('DVR player: Zatvori while playing', async ({ page }) => {
  test.setTimeout(90_000);
  const seen = observe(page);
  await open(page, '?fixture-ttl=300');
  await page.getByRole('link', { name: 'DVR', exact: true }).click();
  await page.getByRole('button', { name: 'Pusti' }).first().click();
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  await watchVideo(page);
  await page.getByRole('button', { name: 'Zatvori' }).click();
  await expect(page.locator('video')).toHaveCount(0);
  seen.closed();
  await settled(page, seen, 'dvr close');
});

test('Live player: leaving the page while playing', async ({ page }) => {
  test.setTimeout(90_000);
  const seen = observe(page);
  await open(page, '?fixture-ttl=300');
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  await watchVideo(page);
  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.locator('video')).toHaveCount(0);
  seen.closed();
  await settled(page, seen, 'live leave');
});

test('player closed while reconnecting', async ({ page }) => {
  test.setTimeout(120_000);
  const seen = observe(page);
  let blocked = false;
  await open(page, '?fixture-ttl=300');
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await page.route('**/live.m3u8', (r) => (blocked ? r.fulfill({ status: 403, body: 'expired' }) : r.continue()));
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  blocked = true;
  await expect.poll(() => phase(page), { timeout: 90_000 }).toBe('reconnecting');
  await watchVideo(page);
  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.locator('video')).toHaveCount(0);
  seen.closed();
  await settled(page, seen, 'close while reconnecting');
});

interface Rec {
  id: number;
  startedAt: number;
  abortedOnArrival: boolean;
  inactiveOnArrival: boolean;
  abortedAt?: number;
  endedAt?: number;
  outcome?: string;
}
type Hook = { faults: { delayMs?: number }; pending: number; issued: number; log: Rec[] };
const hook = <T,>(page: Page, read: (h: Hook) => T) =>
  page.evaluate(`(${read.toString()})(window.__fixturePlayback)`) as Promise<T>;

/**
 * A renewal request that started before the player was disposed is legitimate: it must be told
 * to stop (abort) at dispose time and end promptly. A request that starts after dispose, or one
 * that outlives it and still yields a ticket, is a leak. Times are on the page clock.
 */
test('close during a slow ticket renewal: the request in flight is aborted, none starts afterwards', async ({ page }) => {
  test.setTimeout(120_000);
  const seen = observe(page);
  await open(page, '?fixture-ttl=12');
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  await expect.poll(() => phase(page), { timeout: 30_000 }).toBe('playing');
  await hook(page, (h) => void (h.faults.delayMs = 5_000));
  // Close exactly while a renewal is being answered, not by guessing a delay.
  await expect.poll(() => hook(page, (h) => h.pending), { timeout: 30_000, intervals: [50] }).toBe(1);
  await page.evaluate(() => {
    const w = window as unknown as { __removedAt?: number };
    new MutationObserver((_, observer) => {
      if (!document.querySelector('video')) {
        w.__removedAt = performance.now();
        observer.disconnect();
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
  const issuedBefore = await hook(page, (h) => h.issued);
  await watchVideo(page);
  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.locator('video')).toHaveCount(0);
  seen.closed();
  await page.waitForTimeout(7_000); // longer than the 5 s the renewal would have taken
  const removedAt = await page.evaluate(() => (window as unknown as { __removedAt?: number }).__removedAt);
  const log = await hook(page, (h) => h.log);
  const pending = await hook(page, (h) => h.pending);
  const issuedAfter = await hook(page, (h) => h.issued);
  expect(removedAt).toBeDefined();
  const fromRemoval = removedAt as number;

  const startedBefore = log.filter((r) => r.startedAt <= fromRemoval);
  const startedAfter = log.filter((r) => r.startedAt > fromRemoval || r.abortedOnArrival || r.inactiveOnArrival);
  const inFlight = startedBefore.filter((r) => r.endedAt === undefined || r.endedAt > fromRemoval - 1_000);
  const last = inFlight[inFlight.length - 1]!;
  test.info().annotations.push({
    type: 'renewal in flight at close (page clock, ms): started / aborted / ended / DOM removed / outcome',
    description: [last.startedAt, last.abortedAt, last.endedAt, fromRemoval].map((n) => (n === undefined ? '-' : Math.round(n))).join(' / ') + ` / ${last.outcome}`,
  });
  test.info().annotations.push({ type: 'requests started after dispose', description: String(startedAfter.length) });

  expect(startedAfter).toEqual([]); // nothing begins after dispose
  expect(last.abortedAt).toBeDefined(); // the one in flight was told to stop
  expect(last.outcome).toBe('aborted'); // and did not turn into a ticket
  expect((last.endedAt as number) - (last.abortedAt as number)).toBeLessThan(500); // promptly
  expect(pending).toBe(0);
  expect(issuedAfter).toBe(issuedBefore);
  expect(seen.errors).toEqual([]);
  expect(seen.mediaRequestsAfterClose).toEqual([]);
});
