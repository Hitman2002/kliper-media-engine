// Plays an HLS URL with the SAME player build the admin panel uses (hls.js, full build) in the pinned Playwright
// Chromium, and reports what a viewer would get: tracks the player sees, whether video advances, and which
// tone is actually audible (WebAudio analyser). Runs inside the lab network; the URL is passed in PROBE_URL.
//   docker run ... mcr.microsoft.com/playwright:v1.66.0-noble node /repo/dev/standalone/player_probe.js
const { chromium } = require('/repo/frontend/node_modules/@playwright/test');
const fs = require('fs');

(async () => {
  setTimeout(() => { console.log(JSON.stringify({ error: 'probe_timeout' })); process.exit(0); }, 90000);
  const url = process.env.PROBE_URL;
  const seconds = Number(process.env.PROBE_SECONDS || 12);
  const log = (m) => process.env.PROBE_DEBUG && console.error('[probe]', m);
  log('launching');
  const browser = await chromium.launch({ args: ['--autoplay-policy=no-user-gesture-required'] });
  const page = await browser.newPage();
  log('launched');
  // Same origin as the media, so the probe measures the player and not CORS or private-network rules.
  await page.goto(new URL(url).origin + '/', { waitUntil: 'commit' }).catch(() => {});
  log('blank');
  await page.addScriptTag({ path: '/repo/frontend/node_modules/hls.js/dist/hls.min.js' });
  log('script added');
  const result = await page.evaluate(async ({ url, seconds }) => {
    const out = { url_host_only: new URL(url).host, support: {}, errors: [] };
    out.support.hls_isSupported = window.Hls.isSupported();
    for (const type of ['video/mp4; codecs="avc1.64001f,mp4a.40.2"', 'video/mp2t; codecs="avc1.64001f,mp4a.40.2"']) {
      out.support[type] = window.MediaSource ? MediaSource.isTypeSupported(type) : false;
    }
    const video = document.createElement('video');
    video.muted = false;
    video.crossOrigin = 'anonymous';
    document.body.append(video);
    const hls = new window.Hls({ liveSyncDurationCount: 3, maxBufferLength: 12 });
    hls.on(window.Hls.Events.ERROR, (_e, data) => out.errors.push(`${data.type}:${data.details}${data.fatal ? ':FATAL' : ''}`));
    hls.loadSource(url);
    hls.attachMedia(video);
    const context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 8192;
    context.createMediaElementSource(video).connect(analyser);
    analyser.connect(context.destination);
    const withTimeout = (promise, ms, label) => Promise.race([promise, new Promise((r) => setTimeout(() => { out.errors.push('timeout:' + label); r(); }, ms))]);
    await withTimeout(context.resume(), 3000, 'audio_context_resume');
    await withTimeout(video.play().catch((e) => out.errors.push('play:' + e.name)), 8000, 'video_play');
    // One measurement window per audio track the player offers (the panel's selector does the same).
    const listen = async (ms) => {
      const peaks = [];
      const bins = new Float32Array(analyser.frequencyBinCount);
      const started = performance.now();
      while (performance.now() - started < ms) {
        await new Promise((r) => setTimeout(r, 500));
        analyser.getFloatFrequencyData(bins);
        let best = 0;
        for (let i = 1; i < bins.length; i++) if (bins[i] > bins[best]) best = i;
        if (bins[best] > -70) peaks.push(Math.round((best * context.sampleRate) / analyser.fftSize));
      }
      return [...new Set(peaks.map((p) => Math.round(p / 20) * 20))];
    };
    out.tracks = [];
    const count = (hls.audioTracks || []).length;
    for (let index = 0; index < Math.max(count, 1); index++) {
      if (count > 1) {
        hls.audioTrack = index;
        await new Promise((r) => setTimeout(r, 3000)); // let the new rendition reach the buffer
      }
      out.tracks.push({ index, name: count ? hls.audioTracks[index].name : null, audible_hz: await listen(seconds * 1000 / Math.max(count, 1)) });
    }
    const peaks = out.tracks.flatMap((t) => t.audible_hz);
    out.audio_context_state = context.state;
    out.video = { width: video.videoWidth, height: video.videoHeight, currentTime: video.currentTime, readyState: video.readyState };
    out.player_audio_tracks = (hls.audioTracks || []).length;
    out.element_audio_tracks = video.audioTracks ? video.audioTracks.length : null;
    out.audible_distinct_hz = [...new Set(peaks)];
    hls.destroy();
    return out;
  }, { url, seconds });
  await browser.close();
  console.log(JSON.stringify(result));
  process.exit(0);
})().catch((e) => { console.log(JSON.stringify({ error: String(e) })); process.exit(0); });
