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
