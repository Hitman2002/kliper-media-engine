/**
 * WebKit diagnostics (2D.2.3): a stall at "Povezivanje…" with the list available and Pusti
 * activated was reported once and has not been explained. This probe starts a DVR recording many
 * times; if playback does not begin within the normal window it keeps what is needed to explain it:
 * the media element's events and state, the HLS instance's events and state, MediaSource
 * activity, the network results of every media request, the console and the page phase. No
 * timeout is raised and no check is weakened: a stall fails the test and attaches the evidence.
 * Run with `KLIPER_STALL_PROBE=1 ... --repeat-each=N --workers=8` to stress it.
 */
import { expect, test, type Page } from '@playwright/test';

const WINDOW_MS = 25_000; // far above the ~2 s a start takes, below the test timeout

async function instrument(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>;
    w.__kliperHls = { instances: [], log: [] };
    const media: { t: number; what: string }[] = [];
    w.__mediaLog = media;
    const note = (what: string) => {
      if (media.length < 800) media.push({ t: performance.now(), what });
    };
    // Every media element event.
    const names = ['loadstart', 'loadedmetadata', 'loadeddata', 'canplay', 'canplaythrough', 'playing', 'pause', 'waiting', 'stalled', 'suspend', 'seeking', 'seeked', 'error', 'abort', 'emptied', 'durationchange', 'progress'];
    new MutationObserver((records) => {
      for (const record of records) {
        for (const node of Array.from(record.addedNodes)) {
          const videos = node instanceof HTMLVideoElement ? [node] : node instanceof Element ? Array.from(node.querySelectorAll('video')) : [];
          for (const video of videos) for (const n of names) video.addEventListener(n, () => note(`video:${n} rs=${video.readyState} ns=${video.networkState} t=${video.currentTime.toFixed(2)}${video.error ? ` err=${video.error.code}` : ''}`));
        }
      }
    }).observe(document, { childList: true, subtree: true });
    // MediaSource activity (standard and managed).
    for (const key of ['MediaSource', 'ManagedMediaSource'] as const) {
      const Ctor = (window as unknown as Record<string, { prototype: MediaSource } | undefined>)[key];
      if (!Ctor) continue;
      const add = Ctor.prototype.addSourceBuffer;
      Ctor.prototype.addSourceBuffer = function (this: MediaSource, type: string) {
        note(`${key}.addSourceBuffer ready=${this.readyState}`);
        const buffer = add.call(this, type);
        buffer.addEventListener('updateend', () => note(`${key}.sb.updateend buffered=${buffer.buffered.length}`));
        buffer.addEventListener('error', () => note(`${key}.sb.error`));
        return buffer;
      };
    }
  });
}

test('DVR playback starts; on a stall the evidence is kept', async ({ page, browserName }) => {
  // A diagnostic, not a regression guard: the open WebKit risk makes it fail about 1 start in 40
  // there, so it runs only when asked (KLIPER_STALL_PROBE=1), normally with --repeat-each.
  test.skip(!process.env.KLIPER_STALL_PROBE, 'diagnostic probe: set KLIPER_STALL_PROBE=1 to run it');
  test.setTimeout(90_000);
  const net: { t: number; status: number | string; path: string; ms?: number }[] = [];
  const consoleLines: string[] = [];
  const started = new Map<string, number>();
  page.on('console', (m) => consoleLines.push(`${m.type()}: ${m.text().slice(0, 160)}`));
  page.on('request', (r) => {
    if (r.url().includes('/synthetic/')) started.set(r.url(), performance.now());
  });
  page.on('response', (r) => {
    if (r.url().includes('/synthetic/')) net.push({ t: performance.now(), status: r.status(), path: new URL(r.url()).pathname.replace(/\/signed\/[^/]+/, '/signed/…'), ms: Math.round(performance.now() - (started.get(r.url()) ?? performance.now())) });
  });
  page.on('requestfailed', (r) => {
    if (r.url().includes('/synthetic/')) net.push({ t: performance.now(), status: `FAILED ${r.failure()?.errorText ?? ''}`, path: new URL(r.url()).pathname.replace(/\/signed\/[^/]+/, '/signed/…') });
  });

  await instrument(page);
  await page.goto('/?fixture-ttl=300');
  const mse = await page.evaluate(() => 'MediaSource' in window || 'ManagedMediaSource' in window);
  test.skip(!mse, 'no Media Source Extensions in this browser build');
  await page.getByRole('button', { name: 'Otvori demo režim' }).click();
  await page.getByRole('link', { name: 'DVR', exact: true }).click();
  const play = page.getByRole('button', { name: 'Pusti' }).first();
  await expect(play).toBeVisible();
  const clickedAt = await page.evaluate(() => performance.now());
  await play.click();

  const playing = () =>
    page.evaluate(() => {
      const v = document.querySelector('video');
      return !!v && v.currentTime > 0.5 && document.querySelector('[data-phase="playing"]') !== null;
    });
  let ok = false;
  try {
    await expect.poll(playing, { timeout: WINDOW_MS, intervals: [250] }).toBe(true);
    ok = true;
  } catch {
    ok = false;
  }

  if (!ok) {
    const state = await page.evaluate(() => {
      const w = window as unknown as { __kliperHls: { instances: { media: HTMLMediaElement | null; currentLevel: number; loadLevel: number; levels: unknown[]; latency: number; config: { startPosition: number } }[]; log: unknown[] }; __mediaLog: unknown[] };
      const v = document.querySelector('video');
      return {
        phase: document.querySelector('[data-phase]')?.getAttribute('data-phase') ?? null,
        shownText: document.body.innerText.slice(0, 400),
        video: v && { seeking: v.seeking, playbackRate: v.playbackRate, defaultMuted: v.defaultMuted, muted: v.muted, readyState: v.readyState, networkState: v.networkState, paused: v.paused, ended: v.ended, currentTime: v.currentTime, error: v.error?.code ?? null, buffered: Array.from({ length: v.buffered.length }, (_, i) => [v.buffered.start(i), v.buffered.end(i)]), seekable: Array.from({ length: v.seekable.length }, (_, i) => [v.seekable.start(i), v.seekable.end(i)]), src: v.currentSrc ? 'blob-or-url-set' : 'none' },
        hlsInstances: w.__kliperHls.instances.map((h) => ({ attached: !!h.media, currentLevel: h.currentLevel, loadLevel: h.loadLevel, levels: h.levels?.length ?? 0, startPosition: h.config.startPosition })),
        hlsLog: w.__kliperHls.log,
        mediaLog: w.__mediaLog,
      };
    });
    // Diagnostic experiment, recorded after the evidence above and never part of the product:
    // does the element move again if its position is nudged? It separates "the element never
    // finished its seek" from "the application never noticed a finished one".
    const before = await page.evaluate(() => {
      const v = document.querySelector('video')!;
      return { seeking: v.seeking, currentTime: v.currentTime };
    });
    await page.evaluate(() => void (document.querySelector('video')!.currentTime += 0.5));
    await page.waitForTimeout(3_000);
    const nudge = await page.evaluate(() => {
      const v = document.querySelector('video')!;
      return { seeking: v.seeking, currentTime: v.currentTime, paused: v.paused, phase: document.querySelector('[data-phase]')?.getAttribute('data-phase') ?? null };
    });
    const evidence = { browserName, clickedAt, windowMs: WINDOW_MS, state, network: net, console: consoleLines.slice(-40), nudgeExperiment: { before, after: nudge } };
    await test.info().attach('stall-evidence.json', { body: JSON.stringify(evidence, null, 1), contentType: 'application/json' });
    await page.screenshot({ path: test.info().outputPath('stall.png') });
    throw new Error(`playback did not start within ${WINDOW_MS} ms (phase ${state.phase}); evidence attached`);
  }
  expect(ok).toBe(true);
});
