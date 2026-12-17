/**
 * Against the real control plane started by `scripts/dev-api.sh --queue-lifecycle`.
 * Skipped without KLIPER_E2E_TOKEN. No media process exists behind it.
 */
import { expect, test } from '@playwright/test';

const token = process.env.KLIPER_E2E_TOKEN;
const SHOTS = process.env.KLIPER_SCREENSHOTS ?? 'test-results/screenshots';

test.skip(!token, 'needs a running development API');

test('create, edit with revisions and queue a Start through the REST API', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));

  await page.goto('/');
  await page.getByLabel('API token').fill('wrong-token');
  await page.getByRole('button', { name: 'Poveži se na API' }).click();
  await expect(page.getByRole('alert')).toContainText('Token nije prihvaćen');
  await page.getByLabel('API token').fill(token!);
  await page.getByRole('button', { name: 'Poveži se na API' }).click();
  await expect(page.getByRole('article')).toHaveCount(10);

  // Create slot 01 with a passphrase; the backend assigns the default port.
  await page.getByRole('link', { name: 'Konfiguriši' }).first().click();
  await page.getByLabel('Naziv').fill('Integracioni kanal');
  await page.screenshot({ path: `${SHOTS}/24-api-channel-new.png`, fullPage: true });
  await page.getByLabel(/^Passphrase/).selectOption('set');
  await page.getByLabel('Novi passphrase').fill('synthetic-secret-1');
  await page.getByLabel('Kanal omogućen').check();
  await page.getByRole('button', { name: 'Kreiraj kanal' }).click();
  await expect(page.getByLabel('Lokalni port')).toHaveValue('12020');
  await expect(page.getByText('Passphrase je postavljen')).toBeVisible();
  await expect(page.locator('body')).not.toContainText('synthetic-secret-1');
  const id = page.url().split('/').at(-1)!;

  // A change made elsewhere makes the open form stale; its save must not overwrite it.
  const headers = { Authorization: `Bearer ${token}` };
  const patched = await page.request.patch(`/api/v1/channels/${id}/configuration`, {
    headers: { ...headers, 'If-Match': '"1"' },
    data: { name: 'Promenjen spolja' },
  });
  expect(patched.status()).toBe(200);
  await expect(page.getByText('Na serveru postoji novija revizija (2)')).toBeVisible({ timeout: 10_000 });
  await page.getByRole('button', { name: 'Sačuvaj konfiguraciju' }).click();
  await expect(page.getByText('u međuvremenu promenjena')).toBeVisible();
  await page.getByRole('button', { name: 'Učitaj novu reviziju' }).click();
  await page.getByLabel('Latency (ms)').fill('200');
  await page.getByRole('button', { name: 'Sačuvaj konfiguraciju' }).click();
  await expect(page.getByText('Sačuvano, revizija 3')).toBeVisible();

  // The server rejects what only it can know: a port outside the local profile.
  await page.getByLabel('Lokalni port').fill('20000');
  await page.getByRole('button', { name: 'Sačuvaj konfiguraciju' }).click();
  await expect(page.getByText('nije prihvaćena').or(page.getByText('loopback bind'))).toBeVisible();
  await page.getByRole('button', { name: 'Odbaci izmene' }).click();

  // 202 is only a queued operation. No supervisor runs, so it must never look started.
  await page.getByRole('button', { name: 'Start', exact: true }).click();
  await expect(page.getByText('zahtev primljen (queued)')).toBeVisible();
  await expect(page.getByText('Nepouzdano').first()).toBeVisible();
  // Desired state follows the request; observed state does not.
  await expect(page.locator('dl > div', { hasText: 'Željeno stanje' })).toContainText('Pokrenut');
  await expect(page.locator('dl > div', { hasText: 'Opaženo stanje' })).toContainText('Nepoznato');
  await page.screenshot({ path: `${SHOTS}/20-api-channel-queued.png`, fullPage: true });
  await page.reload();
  await expect(page.getByText('zahtev primljen (queued)')).toBeVisible();

  await page.getByRole('link', { name: 'Pregled' }).click();
  await expect(page.getByText('Signal n/d').first()).toBeVisible();
  await expect(page.locator('video')).toHaveCount(0);
  await page.screenshot({ path: `${SHOTS}/21-api-dashboard.png`, fullPage: true });

  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.getByText('OK')).toHaveCount(2);
  await page.screenshot({ path: `${SHOTS}/22-api-health.png`, fullPage: true });
  await page.getByRole('link', { name: 'GPU', exact: true }).click();
  await expect(page.getByText('Nije dostupno')).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/23-api-unavailable.png`, fullPage: true });

  // The token is kept for this tab only.
  expect(await page.evaluate(() => localStorage.getItem('kliper.session'))).toBeNull();
  expect(errors).toEqual([]);
});
