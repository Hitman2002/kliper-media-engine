/**
 * Audio track choice in a real browser (Chromium, Firefox, WebKit): a recording whose HLS lists two
 * audio renditions must offer both, play with the default, switch on request, and keep the choice.
 * The tone check (440 Hz vs 880 Hz) runs where the browser lets a muted-by-policy page measure audio.
 */
import { expect, test, type Page } from '@playwright/test';

const select = (page: Page) => page.getByLabel('Audio traka');

/** Dominant tone of what the video element plays, by zero crossings of the analyser signal. */
const toneHz = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<number | null>((resolve) => {
        const video = document.querySelector('video')!;
        const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        const holder = window as unknown as { __tone?: { ctx: AudioContext; source: MediaElementAudioSourceNode } };
        // One context and one source per element: an element can be wrapped only once.
        holder.__tone ??= (() => {
          const ctx = new Ctx();
          return { ctx, source: ctx.createMediaElementSource(video) };
        })();
        const { ctx, source } = holder.__tone;
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 8192;
        source.connect(analyser);
        source.connect(ctx.destination);
        void ctx.resume();
        const data = new Float32Array(analyser.fftSize);
        setTimeout(() => {
          analyser.getFloatTimeDomainData(data);
          let crossings = 0;
          let peak = 0;
          for (let i = 1; i < data.length; i++) {
            peak = Math.max(peak, Math.abs(data[i]!));
            if (data[i - 1]! < 0 && data[i]! >= 0) crossings++;
          }
          source.disconnect(analyser);
          resolve(peak < 0.005 ? null : Math.round((crossings * ctx.sampleRate) / data.length));
        }, 1500);
      }),
  );

async function openRecording(page: Page) {
  await page.goto('/?fixture-audio=2&fixture-ttl=300');
  const mse = await page.evaluate(() => 'MediaSource' in window || 'ManagedMediaSource' in window);
  test.skip(!mse, 'This browser build has no Media Source Extensions, so hls.js cannot play.');
  await page.getByRole('button', { name: 'Otvori demo režim' }).click();
  await page.getByRole('link', { name: 'DVR', exact: true }).click();
  await page.getByRole('button', { name: 'Pusti' }).first().click();
}

test('a recording with two audio tracks offers both and the operator can switch', async ({ page, browserName }) => {
  await openRecording(page);
  await expect(select(page)).toBeVisible({ timeout: 20_000 });
  const options = await select(page).locator('option').allTextContents();
  expect(options).toHaveLength(2);
  const first = await select(page).inputValue();
  const second = (await select(page).locator('option').evaluateAll((o) => o.map((x) => (x as HTMLOptionElement).value)))[1]!;
  expect(first).not.toBe(second);

  await select(page).selectOption(second);
  await expect(select(page)).toHaveValue(second);
  // The choice survives the page being busy: still the same one a moment later, and the picture still advances.
  await page.waitForTimeout(1500);
  await expect(select(page)).toHaveValue(second);
  const advancing = await page.evaluate(
    () => new Promise<boolean>((r) => { const v = document.querySelector('video')!; const t = v.currentTime; setTimeout(() => r(v.currentTime > t), 1500); }),
  );
  expect(advancing, `${browserName}: playback continues after the switch`).toBe(true);
});

test('the chosen track is the one that is audible (440 Hz first, 880 Hz second)', async ({ page, browserName }) => {
  test.skip(browserName !== 'chromium', 'Audio is measured through WebAudio, which only Chromium lets this headless run do reliably.');
  await openRecording(page);
  await expect(select(page)).toBeVisible({ timeout: 20_000 });
  await page.getByRole('button', { name: 'Unmute' }).click();
  const values = await select(page).locator('option').evaluateAll((o) => o.map((x) => (x as HTMLOptionElement).value));
  await select(page).selectOption(values[0]!);
  await page.waitForTimeout(3000);
  expect(Math.abs(((await toneHz(page)) ?? 0) - 440)).toBeLessThan(25);
  await select(page).selectOption(values[1]!);
  await page.waitForTimeout(4000);
  expect(Math.abs(((await toneHz(page)) ?? 0) - 880)).toBeLessThan(25);
});
