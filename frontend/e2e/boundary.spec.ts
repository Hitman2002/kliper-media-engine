/**
 * B-1 (2D.2.3) in a browser: API answers are untrusted. Invalid identifiers must not reach the
 * page, a link, the address bar or storage, and an unrecognised operation id is an unknown
 * outcome that is not repeated. The control plane is replaced by route stubs; canaries are
 * synthetic.
 */
import { expect, test, type Page } from '@playwright/test';

const CHANNEL_CANARY = 'CHANNEL_CANARY-SYNTH-7f3a91c2d8e4b6a1';
const KEY_CANARY = 'KEY_CANARY-SYNTH-5d2e8b4a9c1f7e03';
const CANARIES = [CHANNEL_CANARY, KEY_CANARY];
const CH = '7a1d2c3e-4b5f-4a6b-8c7d-9e0f1a2b3c4d';

const channel = (id: string, enabled = true) => ({
  id, slot: 1, revision: 4, passphrase_configured: false,
  configuration: {
    name: 'Kanal 1', enabled, mode: 'listener', bind_host: '127.0.0.1', bind_port: 12020, remote_host: null,
    remote_port: null, stream_id_policy: 'disabled', expected_stream_id: null, outgoing_stream_id: null,
    latency_ms: 120, allowed_cidrs: [], allow_public_cidr: false,
  },
  status: {
    desired_state: 'stopped', observed_state: 'stopped', process_health: 'inactive', source: 'none', reliable: true,
    age_seconds: 1, runtime_generation: null, applied_revision: 4, last_confirmed_state: null,
    last_confirmed_health: null, confirmed_at: null, confirmed_generation: null, quarantined: false,
    quarantine_reason: null, quarantine_since: null, quarantine_generation: null, exit_confirmed: false,
  },
});
const json = (body: unknown, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) });

/** Everything a canary could be found in, other than the admin token the session stores on purpose. */
async function surface(page: Page) {
  return page.evaluate(() => ({
    text: document.body.innerText,
    html: document.body.innerHTML,
    links: Array.from(document.links, (a) => a.href),
    url: location.href,
    storage: Object.fromEntries(
      [...Object.entries(sessionStorage), ...Object.entries(localStorage)].filter(([k]) => k !== 'kliper.session'),
    ),
  }));
}
const expectClean = (seen: object) => {
  const text = JSON.stringify(seen);
  for (const canary of CANARIES) expect(text).not.toContain(canary);
};

async function connect(page: Page, init?: () => void) {
  if (init) await page.addInitScript(init);
  await page.route('**/health/*', (route) => route.fulfill({ status: 200, body: 'ok' }));
  await page.goto('/');
  await page.getByLabel('API token').fill('synthetic-token-not-real');
  await page.getByRole('button', { name: 'Poveži se na API' }).click();
}

test('CHANNEL_CANARY as channel.id: the connection is refused and nothing of it is kept', async ({ page }) => {
  await page.route('**/api/v1/channels', (route) => route.fulfill(json([channel(CHANNEL_CANARY)])));
  await connect(page);
  await expect(page.getByRole('alert')).toHaveText('Odgovor servisa nije prepoznat.');
  const seen = await surface(page);
  expectClean(seen);
  expect(seen.links.some((l) => l.includes('/channels/'))).toBe(false);
});

test('CHANNEL_CANARY arriving in a later refresh never reaches the page, a link or storage', async ({ page }) => {
  let answers = 0;
  await page.route('**/api/v1/channels', (route) => {
    answers += 1;
    return route.fulfill(json([channel(answers <= 2 ? CH : CHANNEL_CANARY)]));
  });
  await connect(page);
  await expect(page.getByText('Kanal 1').first()).toBeVisible();
  await expect(page.getByText('Osvežavanje nije uspelo: Odgovor servisa nije prepoznat.')).toBeVisible({ timeout: 15_000 });
  await page.getByRole('link', { name: 'Kanali', exact: true }).click();
  const seen = await surface(page);
  expectClean(seen);
  // The last valid data stays, marked as stale; no link is built from the bad id.
  const detail = seen.links.filter((l) => /\/channels\/(?!new)/.test(l));
  expect(detail.length).toBeGreaterThan(0);
  expect(detail.every((l) => l.endsWith(`/channels/${CH}`))).toBe(true);
  expect(seen.url).not.toContain(CHANNEL_CANARY);
});

test('a legacy snapshot with CHANNEL_CANARY, KEY_CANARY and op-123 is cleaned on load', async ({ page }) => {
  await page.route('**/api/v1/channels', (route) => route.fulfill(json([channel(CH)])));
  await connect(page, () => {
    if (sessionStorage.getItem('kliper.operations.api')) return;
    const entry = { action: 'start', revision: 2 };
    sessionStorage.setItem('kliper.operations.api', JSON.stringify({
      'CHANNEL_CANARY-SYNTH-7f3a91c2d8e4b6a1': { ...entry, key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', phase: 'unknown' },
      'op-123': { ...entry, key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', phase: 'unknown' },
      '7a1d2c3e-4b5f-4a6b-8c7d-9e0f1a2b3c4d': { ...entry, key: 'KEY_CANARY-SYNTH-5d2e8b4a9c1f7e03', phase: 'unknown' },
      '11111111-2222-4333-8444-555555555555': { ...entry, key: '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01', phase: 'accepted', operationId: 'op-123' },
    }));
  });
  await expect(page.getByText('Kanal 1').first()).toBeVisible();
  await page.waitForTimeout(500);
  const seen = await surface(page);
  expectClean(seen);
  const stored = JSON.parse(seen.storage['kliper.operations.api'] ?? '{}') as Record<string, { phase: string; operationId?: string }>;
  expect(Object.keys(stored)).toEqual(['11111111-2222-4333-8444-555555555555']);
  // The accepted entry with an invalid operation id survives only as an unknown outcome, without the id.
  expect(stored['11111111-2222-4333-8444-555555555555']).toMatchObject({ phase: 'unknown' });
  expect(JSON.stringify(stored)).not.toContain('op-123');
});

test('op-123 from a Start is an unknown outcome: not followed, not stored, not repeated', async ({ page }) => {
  const calls = { start: 0, operations: 0 };
  await page.route('**/api/v1/channels', (route) => route.fulfill(json([channel(CH)])));
  await page.route(`**/api/v1/channels/${CH}/start`, (route) => {
    calls.start += 1;
    return route.fulfill(json({ operation_id: 'op-123', status_url: '/api/v1/operations/op-123' }, 202));
  });
  await page.route('**/api/v1/operations/**', (route) => {
    calls.operations += 1;
    return route.fulfill(json({ detail: 'Operation not found' }, 404));
  });
  await connect(page);
  await page.getByRole('button', { name: 'Start' }).first().click();
  await expect(page.getByRole('status').filter({ hasText: 'ISHOD NEPOZNAT' }).first()).toBeVisible();
  await page.waitForTimeout(4_000); // longer than two operation polls
  expect(calls).toEqual({ start: 1, operations: 0 });
  const seen = await surface(page);
  expect(JSON.stringify(seen.storage)).not.toContain('op-123');
  expect(seen.text).not.toContain('op-123');
  const stored = JSON.parse(seen.storage['kliper.operations.api'] ?? '{}') as Record<string, { phase: string }>;
  expect(stored[CH]).toMatchObject({ phase: 'unknown' });
  // Only the operator can ask again; Start stays blocked meanwhile.
  await expect(page.getByRole('button', { name: 'Start' }).first()).toBeDisabled();
});
