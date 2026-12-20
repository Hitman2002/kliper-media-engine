/**
 * F-1: API mode must not accept fixture fault parameters. The REST service is answered by
 * route stubs (no backend), so this runs anywhere; it only needs a connected API session.
 */
import { expect, test } from '@playwright/test';

test('API mode ignores fixture-ttl, fixture-fail-after and fixture-delay on /dvr', async ({ page }) => {
  test.setTimeout(90_000);
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/api/v1/channels', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
  await page.route('**/health/*', (route) => route.fulfill({ status: 200, body: 'ok' }));
  await page.goto('/?fixture-ttl=1&fixture-fail-after=0&fixture-delay=20000');
  const mse = await page.evaluate(() => 'MediaSource' in window || 'ManagedMediaSource' in window);
  test.skip(!mse, 'no Media Source Extensions in this browser build');
  await page.getByLabel('API token').fill('synthetic-token-not-real');
  await page.getByRole('button', { name: 'Poveži se na API' }).click();
  await page.getByRole('link', { name: 'DVR', exact: true }).click();
  await expect(page.getByText('SIMULACIJA')).toBeVisible();
  await page.getByRole('button', { name: 'Pusti' }).first().click();
  // With the parameters honoured this would be a 20 s delay, then "ticket too short", then an error.
  await expect.poll(
    () => page.evaluate(() => {
      const v = document.querySelector('video');
      return !!v && v.currentTime > 1 && document.querySelector('[data-phase="playing"]') !== null;
    }),
    { timeout: 30_000 },
  ).toBe(true);
  expect(await page.evaluate(() => '__fixturePlayback' in window)).toBe(false);
  await expect(page.getByText('Reprodukcija nije uspela.')).toHaveCount(0);
  expect(errors).toEqual([]);
});
