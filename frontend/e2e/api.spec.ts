/**
 * Against the real control plane started by `scripts/dev-api.sh --queue-lifecycle`.
 * Skipped without KLIPER_E2E_TOKEN. No media process exists behind it.
 */
import { expect, test } from '@playwright/test';

const token = process.env.KLIPER_E2E_TOKEN;
const SHOTS = process.env.KLIPER_SCREENSHOTS ?? 'test-results/screenshots';

test.skip(!token, 'needs a running development API');
test.setTimeout(90_000);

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

  // Slot 02 as a Caller through the form; slots 03–10 through REST so the panel holds ten channels.
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  await page.getByRole('link', { name: 'Kreiraj' }).first().click();
  await page.getByLabel('Naziv').fill('Caller kanal');
  await page.getByLabel('SRT režim').selectOption('caller');
  await page.getByLabel('Udaljeni host / IP').fill('127.0.0.1');
  await page.getByLabel('Udaljeni port').fill('9000');
  await page.getByRole('button', { name: 'Kreiraj kanal' }).click();
  await expect(page.getByLabel('Naziv')).toHaveValue('Caller kanal');
  await expect(page.getByLabel('Udaljeni port')).toHaveValue('9000');
  for (let slot = 3; slot <= 10; slot++) {
    const caller = slot % 2 === 0;
    const created = await page.request.post('/api/v1/channels', {
      headers,
      data: {
        slot,
        name: `${caller ? 'Caller' : 'Listener'} ${slot}`,
        enabled: false,
        mode: caller ? 'caller' : 'listener',
        bind_host: '127.0.0.1',
        bind_port: null,
        remote_host: caller ? '127.0.0.1' : null,
        remote_port: caller ? 9000 + slot : null,
        stream_id_policy: 'disabled',
        expected_stream_id: null,
        outgoing_stream_id: null,
        latency_ms: 120,
        allowed_cidrs: caller ? [] : ['127.0.0.1/32'],
        allow_public_cidr: false,
      },
    });
    expect(created.status()).toBe(201);
  }

  await page.getByRole('link', { name: 'Pregled' }).click();
  await expect(page.getByRole('article')).toHaveCount(10);
  await expect(page.getByText('Nije konfigurisan')).toHaveCount(0, { timeout: 10_000 });
  await expect(page.locator('dl > div', { hasText: /^Režim\s*Caller/ })).toHaveCount(5);
  await expect(page.locator('dl > div', { hasText: /^Režim\s*Listener/ })).toHaveCount(5);
  await expect(page.getByText('Signal n/d').first()).toBeVisible();
  await expect(page.locator('video')).toHaveCount(0);
  // Telemetry is unavailable, so every measurement is n/d and none is a number.
  const first = page.getByRole('article').first();
  for (const label of ['Ulaz', 'RTT', 'Gubitak', 'Video', 'Rad kanala']) {
    await expect(first.locator('dl > div', { hasText: new RegExp(`^${label}`) })).toContainText('n/d');
  }
  await page.screenshot({ path: `${SHOTS}/21-api-dashboard.png`, fullPage: true });

  // Stop is a second queued operation; it never proves a stopped process.
  page.on('dialog', (dialog) => void dialog.accept());
  await first.getByRole('button', { name: 'Stop' }).click();
  await expect(first.getByText(/zahtev primljen|Ishod još nije potvrđen/).first()).toBeVisible();

  // The test pattern is opt-in, labelled, and media requests carry no administrator credentials.
  const media: Record<string, string>[] = [];
  page.on('request', (r) => {
    if (r.url().includes('/synthetic/')) media.push(r.headers());
  });
  await first.getByRole('button', { name: 'Prikaži test signal (nije kanal)' }).click();
  await expect(first.getByText('SINTETIČKI SIGNAL')).toBeVisible();
  await expect.poll(() => media.length).toBeGreaterThan(0);
  for (const headers of media) expect(Object.keys(headers)).not.toContain('authorization');

  // A service that stops answering must not look like a healthy, current state.
  await page.route('**/api/v1/channels', (route) => route.abort());
  await expect(page.getByText(/nisu aktuelni/).first()).toBeVisible({ timeout: 15_000 });
  for (const button of await page.getByRole('button', { name: /^(Start|Stop)$/ }).all()) {
    await expect(button).toBeDisabled();
  }
  await page.screenshot({ path: `${SHOTS}/27-api-service-unreachable.png`, fullPage: true });
  await page.unroute('**/api/v1/channels');
  await expect(page.getByText(/nisu aktuelni/)).toHaveCount(0, { timeout: 15_000 });

  await page.route('**/health/ready', (route) => route.fulfill({ status: 503, body: '{}' }));
  await page.getByRole('link', { name: 'System health' }).click();
  await expect(page.getByText('Nedostupno').first()).toBeVisible({ timeout: 10_000 });
  await page.screenshot({ path: `${SHOTS}/28-api-health-down.png`, fullPage: true });
  await page.unroute('**/health/ready');
  await expect(page.getByText('OK')).toHaveCount(2, { timeout: 10_000 });
  await page.screenshot({ path: `${SHOTS}/22-api-health.png`, fullPage: true });

  await page.getByRole('link', { name: 'SRT statistika' }).click();
  await expect(page.getByText(/available=false/)).toBeVisible();
  await expect(page.locator('[data-unavailable="supervisor_not_connected"]').first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/29-api-srt-unavailable.png`, fullPage: true });
  await page.getByRole('link', { name: 'GPU', exact: true }).click();
  await expect(page.getByText(/Control plane još nema API za ove metrike/)).toBeVisible();
  await expect(page.getByText('n/d').first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/23-api-unavailable.png`, fullPage: true });

  // The token is kept for this tab only.
  expect(await page.evaluate(() => localStorage.getItem('kliper.session'))).toBeNull();
  expect(errors).toEqual([]);
});
