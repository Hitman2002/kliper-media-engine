/** Demo mode in a real browser: playback, views and one screenshot of every page. */
import { expect, test, type Page } from '@playwright/test';

const SHOTS = process.env.KLIPER_SCREENSHOTS ?? 'test-results/screenshots';
const CHANNEL = '00000000-0000-4000-8000-000000000001';

const shot = (page: Page, name: string, fullPage = true) =>
  page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage });

const playing = (page: Page) =>
  page.waitForFunction(
    () => {
      const videos = [...document.querySelectorAll('video')];
      return videos.length > 0 && videos.every((v) => v.currentTime > 1 && v.videoWidth > 0);
    },
    undefined,
    { timeout: 30_000 },
  );

async function demo(page: Page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'Otvori demo režim' }).click();
  await expect(page.getByRole('article')).toHaveCount(10);
}

const errors: string[] = [];
test.beforeEach(({ page }) => {
  errors.length = 0;
  page.on('pageerror', (e) => errors.push(e.message));
});
test.afterEach(() => expect(errors).toEqual([]));

test('connect screen', async ({ page }) => {
  await page.goto('/');
  await shot(page, '01-connect');
});

test('multiview plays the synthetic live signal', async ({ page }) => {
  await demo(page);
  await playing(page);
  await shot(page, '02-dashboard-10-dark');
  await page.getByRole('button', { name: 'Svetla tema' }).click();
  await shot(page, '03-dashboard-10-light');
  await page.getByRole('button', { name: 'Tamna tema' }).click();
  for (const view of ['4', '1']) {
    await page.getByRole('group').getByRole('button', { name: view, exact: true }).click();
    await expect(page.getByRole('article')).toHaveCount(Number(view));
    await playing(page);
    await shot(page, `04-dashboard-${view}`);
  }
});

test('channel pages', async ({ page }) => {
  await demo(page);
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await shot(page, '05-channels');
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  await expect(page).toHaveURL(new RegExp(CHANNEL));
  await playing(page);
  await shot(page, '06-channel-detail');
});

test('lifecycle stays unconfirmed until the operation finishes', async ({ page }) => {
  await demo(page);
  page.on('dialog', (dialog) => void dialog.accept());
  const tile = page.getByRole('article', { name: 'Arena 1' });
  await tile.getByRole('button', { name: 'Stop' }).click();
  await expect(tile.getByText('Ishod još nije potvrđen')).toBeVisible();
  await shot(page, '07-lifecycle-accepted', false);
  await expect(tile.getByText(/operacija succeeded/)).toBeVisible({ timeout: 15_000 });
});

test('DVR playback and switch to Live', async ({ page }) => {
  await demo(page);
  await page.getByRole('link', { name: 'DVR', exact: true }).click();
  await page.getByRole('button', { name: 'Pusti' }).first().click();
  await playing(page);
  await shot(page, '08-dvr');
  await page.getByRole('button', { name: 'Pređi na Live' }).click();
  await playing(page);
});

test('monitoring pages', async ({ page }) => {
  await demo(page);
  const pages = [
    ['CPU', '09-cpu'], ['RAM', '10-ram'], ['GPU', '11-gpu'], ['Disk', '12-disk'],
    ['Mreža', '13-network'], ['SRT statistika', '14-srt'], ['Aktivne sesije', '15-sessions'],
    ['Greške i upozorenja', '16-alerts'], ['System health', '17-health'], ['Audit log', '18-audit'],
  ] as const;
  for (const [link, name] of pages) {
    await page.getByRole('link', { name: link, exact: true }).click();
    await expect(page.getByRole('heading', { level: 1, name: link })).toBeVisible();
    await expect(page.locator('main table, main .chart, main .facts').first()).toBeVisible();
    await shot(page, name);
  }
});

test('narrow screen has no horizontal page scroll', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await demo(page);
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  await shot(page, '19-mobile', false);
});

/** Counts blob URLs created for media and not yet revoked: a leaked player leaves some behind. */
async function trackMediaResources(page: Page) {
  await page.addInitScript(() => {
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
    (window as unknown as { __mediaBlobs: () => number }).__mediaBlobs = () => live.size;
  });
}
const mediaBlobs = (page: Page) =>
  page.evaluate(() => (window as unknown as { __mediaBlobs: () => number }).__mediaBlobs());

test('ten channels, Proxy preview only, no credentials on media requests', async ({ page }) => {
  const media: { url: string; headers: Record<string, string> }[] = [];
  page.on('request', (r) => {
    if (r.url().includes('/synthetic/')) media.push({ url: r.url(), headers: r.headers() });
  });
  await demo(page);
  await playing(page);
  await expect(page.getByRole('article')).toHaveCount(10);
  expect(media.length).toBeGreaterThan(0);
  for (const request of media) {
    expect(request.url).toMatch(/\/synthetic\/signed\/\d+\.[0-9a-f]{8}\/proxy\//);
    expect(request.url).not.toContain('/main/');
    expect(Object.keys(request.headers)).not.toContain('authorization');
    expect(Object.keys(request.headers)).not.toContain('cookie');
  }
});

test('Proxy preview recovers after the signed URL is refused', async ({ page }) => {
  test.setTimeout(90_000);
  let refused = 0;
  await demo(page);
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  // Armed only now: the channel list has no players, so the refusals hit the detail preview.
  await page.route('**/live.m3u8', (route) => {
    if (refused < 3) {
      refused++;
      return route.fulfill({ status: 403, body: 'expired' });
    }
    return route.continue();
  });
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  await expect(page.getByRole('status').filter({ hasText: /Ponovno povezivanje|Greška/ }).first()).toBeVisible({
    timeout: 20_000,
  });
  await shot(page, '25-player-reconnecting', false);
  await playing(page);
  expect(refused).toBeGreaterThan(0);
  await expect(page.locator('[data-phase="playing"]').first()).toBeVisible();
});

test('a permanently refused Proxy preview ends in a visible error with retry', async ({ page }) => {
  test.setTimeout(150_000);
  await page.route('**/live.m3u8', (route) => route.fulfill({ status: 403, body: 'expired' }));
  await demo(page);
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  await expect(page.getByText('Reprodukcija nije uspela.').first()).toBeVisible({ timeout: 90_000 });
  await expect(page.getByRole('button', { name: 'Pokušaj ponovo' }).first()).toBeVisible();
  await shot(page, '26-player-error', false);
});

test('a short-lived URL is renewed while playing, with a bounded freeze', async ({ page }) => {
  test.setTimeout(120_000);
  const tokens = new Set<string>();
  const statuses: number[] = [];
  page.on('response', (r) => {
    const m = /\/synthetic\/signed\/(\d+\.[0-9a-f]{8})\//.exec(r.url());
    if (m && r.url().endsWith('live.m3u8')) {
      tokens.add(m[1]!);
      statuses.push(r.status());
    }
  });
  await page.goto('/?fixture-ttl=12');
  await page.getByRole('button', { name: 'Otvori demo režim' }).click();
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await page.getByRole('link', { name: 'Otvori' }).first().click();
  await playing(page);
  await expect.poll(() => tokens.size, { timeout: 40_000 }).toBeGreaterThanOrEqual(3);
  // Sample the picture for 25 s across at least two renewals and find the longest freeze.
  const longest = await page.evaluate(
    () =>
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
        }, 25_000);
      }),
  );
  test.info().annotations.push({ type: 'longest freeze (ms)', description: String(Math.round(longest)) });
  expect(longest).toBeLessThan(5000);
  expect(statuses.filter((s) => s === 403)).toEqual([]);
});

test('opening and closing players leaves no media resources behind', async ({ page }) => {
  await trackMediaResources(page);
  await demo(page);
  await playing(page);
  expect(await mediaBlobs(page)).toBeGreaterThan(0);
  for (let i = 0; i < 6; i++) {
    await page.getByRole('link', { name: 'Kanali', exact: true }).click();
    await page.getByRole('link', { name: 'Otvori' }).first().click();
    await playing(page);
    await page.getByRole('link', { name: 'DVR', exact: true }).click();
    await page.getByRole('button', { name: 'Pusti' }).first().click();
    await playing(page);
    await page.getByRole('button', { name: 'Zatvori' }).click();
  }
  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.locator('video')).toHaveCount(0);
  await expect.poll(() => mediaBlobs(page)).toBe(0);
});
