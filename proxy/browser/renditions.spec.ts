/**
 * PROXY-RENDITION-7: the derived renditions in a real browser (Chromium, Firefox, WebKit) on the ep-<id> layout:
 * both audio tracks selectable, continuity while a new generation is published, behaviour when the generation the
 * player is on expires (HTTP 410), and recovery of the player from the master.
 */
import { expect, test, type Page } from '@playwright/test';

const post = (page: Page, path: string) => page.request.post(path).then((r) => r.json());
const log = (page: Page): Promise<[string, number, string | null][]> => page.request.get('/ctl/log').then((r) => r.json());
const st = (page: Page) => page.evaluate(() => (window as any).state);
const time = (page: Page) => page.evaluate(() => document.querySelector('video')!.currentTime);

const toneHz = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<number | null>((resolve) => {
        const video = document.querySelector('video')!;
        const Ctx = window.AudioContext ?? (window as any).webkitAudioContext;
        const holder = window as any;
        holder.__tone ??= (() => { const ctx = new Ctx(); return { ctx, source: ctx.createMediaElementSource(video) }; })();
        const { ctx, source } = holder.__tone;
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 8192;
        source.connect(analyser);
        source.connect(ctx.destination);
        void ctx.resume();
        const data = new Float32Array(analyser.fftSize);
        setTimeout(() => {
          analyser.getFloatTimeDomainData(data);
          let crossings = 0, peak = 0;
          for (let i = 1; i < data.length; i++) { peak = Math.max(peak, Math.abs(data[i])); if (data[i - 1] < 0 && data[i] >= 0) crossings++; }
          source.disconnect(analyser);
          resolve(peak < 0.005 ? null : Math.round((crossings * ctx.sampleRate) / data.length));
        }, 1500);
      }),
  );

async function open(page: Page) {
  await post(page, '/ctl/setup?seconds=40');
  await page.goto('/page.html');
  const mse = await page.evaluate(() => 'MediaSource' in window || 'ManagedMediaSource' in window);
  test.skip(!mse, 'This browser build has no Media Source Extensions, so hls.js cannot play.');
  await page.click('#go');
  await expect.poll(async () => (await st(page)).tracks.length, { timeout: 20_000 }).toBe(2);
  await expect.poll(() => time(page), { timeout: 20_000 }).toBeGreaterThan(1);
}

const folders = (entries: [string, number, string | null][], pattern: RegExp) =>
  [...new Set(entries.filter(([p, s]) => s === 200 && pattern.test(p)).map(([p]) => p.split('/').slice(0, 2).join('/')))];

test('both audio tracks are offered and the chosen one is the one that is fetched', async ({ page, browserName }) => {
  await open(page);
  expect((await st(page)).tracks).toEqual(['Traka 1', 'Traka 2']);
  await post(page, '/ctl/clear');
  await page.evaluate(() => (window as any).pick('Traka 2'));
  await expect.poll(async () => (await st(page)).selected).toBe('Traka 2');
  await page.waitForTimeout(6000);
  const segments = (await log(page)).filter(([p, s]) => s === 200 && /\/a\d\/\d{9}\.ts$/.test(p));
  expect(segments.length).toBeGreaterThan(0);
  expect(segments.every(([p]) => /\/a1\//.test(p)), `${browserName}: only audio track 1 after the switch`).toBe(true);
  expect(new Set(segments.map(([, , e]) => e)).size).toBe(1);
  expect((await st(page)).fatals).toEqual([]);
});

test('playback continues, on one generation, while a new generation is published; the old one expires and the player recovers', async ({ page, browserName }) => {
  test.setTimeout(180_000);
  await open(page);
  const first = (await log(page)).find(([p]) => /^ep-/.test(p))![0].split('/')[0];
  if (browserName === 'chromium') expect(Math.abs(((await toneHz(page)) ?? 0) - 440)).toBeLessThan(25);

  // 1. a new generation is published (track order swapped) while the client is playing
  const before = await time(page);
  await post(page, '/ctl/clear');
  const second = (await post(page, '/ctl/swap?grace=30')).epoch as string;
  expect(second).not.toBe(first);
  await expect.poll(async () => (await log(page)).filter(([p]) => /\.ts$/.test(p)).length, { timeout: 40_000, message: 'the player fetches more segments after the publication' }).toBeGreaterThan(0);
  await expect.poll(() => time(page), { timeout: 30_000, message: `${browserName}: the picture advances while the generation is replaced` }).toBeGreaterThan(before + 3);
  const during = await log(page);
  expect(during.filter(([, s]) => s !== 200)).toEqual([]);
  expect(new Set(during.filter(([p]) => /\.ts$/.test(p)).map(([, , e]) => e)), 'the session stays on its generation').toEqual(new Set([first]));
  expect((await st(page)).fatals).toEqual([]);
  if (browserName === 'chromium') expect(Math.abs(((await toneHz(page)) ?? 0) - 440), 'still the old release audio').toBeLessThan(25);

  // 2. the retention of the old generation is over: the player's next request gets 410 and it recovers from the master
  await post(page, '/ctl/swap?grace=0');
  await post(page, '/ctl/clear');
  const positionBefore = await time(page);
  await expect.poll(async () => (await st(page)).attaches, { timeout: 60_000 }).toBeGreaterThanOrEqual(2);
  const state = await st(page);
  expect(state.fatals.some((f: unknown[]) => f[2] === 410), `${browserName}: the expiry is reported as 410`).toBe(true);
  expect(state.tracks).toEqual(['Traka 1', 'Traka 2']);
  await expect.poll(() => time(page), { timeout: 30_000 }).toBeGreaterThan(positionBefore + 2);
  const after = await log(page);
  const epochs = new Set(after.filter(([p, s]) => s === 200 && /\.ts$/.test(p)).map(([, , e]) => e));
  expect(epochs.size, 'after the recovery the session is on exactly one generation').toBe(1);
  expect(epochs.has(first)).toBe(false);
  expect(folders(after, /\.ts$/).every((f) => /\/a0$|\/v$/.test(f)), 'the chosen track is kept').toBe(true);
});
