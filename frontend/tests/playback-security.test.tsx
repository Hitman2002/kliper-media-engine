/** Playback URLs and session parameters are bearer secrets: they must not leak anywhere visible. */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, errorMessage, httpError } from '../src/api/errors';
import type { PlaybackApi, PlaybackRequest, PlaybackTicket } from '../src/api/playback';
import { leaks, redact } from '../src/api/redact';
import type { AttachHls, HlsFatal } from '../src/components/hlsEngine';
import { Player } from '../src/components/Player';

const SECRET = 'SESSIONSECRET9f3a1c77';
const URL_WITH_SESSION = `https://media.example:8888/proxy/live/index.m3u8?session=${SECRET}&expires=1767225600`;
const SIGNED_PATH = `/synthetic/signed/1767225600.${SECRET}/proxy/live.m3u8`;
const ADMIN_TOKEN = 'admin-token-should-never-reach-media-9981';

describe('redact', () => {
  it.each([
    [`Greška na ${URL_WITH_SESSION} nije uspela`],
    [`fetch ${SIGNED_PATH} failed`],
    [`manifestLoadError: ${SIGNED_PATH}?x=1`],
    [`session=${SECRET}`],
    [`token: ${SECRET}`],
    [`request to //media.example/a/b.m3u8?session=${SECRET}`],
    [`Authorization: Bearer ${ADMIN_TOKEN}`],
    [`jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV`],
    [`segment /live/seg-00012.ts?sid=${SECRET}`],
  ])('removes the secret from %s', (text) => {
    const out = redact(text);
    expect(out).not.toContain(SECRET);
    expect(out).not.toContain(ADMIN_TOKEN);
    expect(out).not.toMatch(/https?:\/\/|signed\/|\.m3u8|eyJ/);
    expect(leaks(out)).toBe(false); // idempotent
  });

  it('keeps ordinary operator messages unchanged', () => {
    for (const text of [
      'Greška servisa (HTTP 503).',
      'HTTP 403 (pokušaj 2/4)',
      'Zahtev za playback URL nije uspeo. (istek vremena)',
      'NETWORK_ERROR: manifestLoadError',
      'Reprodukcija',
    ]) {
      expect(redact(text)).toBe(text);
    }
  });

  it('is applied to API error messages', () => {
    expect(errorMessage(new Error(`boom ${URL_WITH_SESSION}`))).not.toContain(SECRET);
    expect(errorMessage(httpError(502, `upstream ${SIGNED_PATH}`))).not.toContain(SECRET);
    expect(errorMessage(new ApiError(500, `x session=${SECRET}`, 'unknown'))).not.toContain(SECRET);
  });
});

describe('the player never shows or stores a playback URL', () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: new Date('2026-12-20T10:00:00Z') });
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {});
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    sessionStorage.clear();
    localStorage.clear();
  });

  const ticket = (url: string, ms = 60_000): PlaybackTicket => ({
    url, expires_at: new Date(Date.now() + ms).toISOString(), origin: 'engine', live: true,
  });
  const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const everything = () => document.documentElement.outerHTML + document.body.textContent;

  function mount(api: PlaybackApi, attach: AttachHls) {
    return render(<Player request={{ kind: 'proxy-live', slot: 1 }} playback={api} title="t" attach={attach} />);
  }

  it('keeps the URL out of the page while playing, buffering and paused', async () => {
    const attach: AttachHls = () => ({ destroy() {} });
    mount({ integrated: true, issue: async () => ticket(URL_WITH_SESSION) }, attach);
    await advance(0);
    const video = screen.getByLabelText('t');
    for (const fire of [fireEvent.playing, fireEvent.waiting, fireEvent.pause]) {
      fire(video);
      expect(everything()).not.toContain(SECRET);
    }
    expect(JSON.stringify({ ...sessionStorage })).not.toContain(SECRET);
    expect(JSON.stringify({ ...localStorage })).not.toContain(SECRET);
  });

  it('redacts a URL that the HLS engine or the backend puts into an error', async () => {
    let fatal!: (e: HlsFatal) => void;
    const attach: AttachHls = (_v, _u, o) => {
      fatal = o.onFatal;
      return { destroy() {} };
    };
    mount({ integrated: true, issue: async () => ticket(SIGNED_PATH) }, attach);
    await advance(0);
    act(() => fatal({ kind: 'network', httpStatus: undefined, detail: `manifestLoadError ${URL_WITH_SESSION}` }));
    expect(everything()).not.toContain(SECRET);
    act(() => fatal({ kind: 'other', detail: `boom ${SIGNED_PATH}` }));
    await advance(10_000);
    expect(everything()).not.toContain(SECRET);
  });

  it('shows nothing of a URL carried by a rejected request', async () => {
    mount({ integrated: true, issue: async () => { throw new Error(`failed ${URL_WITH_SESSION}`); } }, () => ({ destroy() {} }));
    await advance(600_000);
    expect(screen.getByRole('alert').textContent).not.toContain(SECRET);
    expect(everything()).not.toContain(SECRET);
  });

  it('asks for a ticket with the request only, and never touches the network itself', async () => {
    const fetcher = vi.spyOn(globalThis, 'fetch');
    const issue = vi.fn(async (_request: PlaybackRequest, _signal?: AbortSignal) => ticket('/x.m3u8'));
    const attach = vi.fn<AttachHls>((_video, _url, _options) => ({ destroy() {} }));
    mount({ integrated: true, issue }, attach);
    await advance(0);
    expect(issue.mock.calls[0]).toHaveLength(2); // (request, signal)
    expect(JSON.stringify(issue.mock.calls[0]![0])).not.toContain(ADMIN_TOKEN);
    expect(attach.mock.calls[0]![2]).not.toHaveProperty('headers');
    expect(Object.keys(attach.mock.calls[0]![2]).sort()).toEqual(['onAudio', 'onFatal', 'startPosition']);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it('trusts only the stated expiry: a one-hour ticket is neither renewed nor assumed short', async () => {
    const issue = vi.fn(async () => ticket('/x.m3u8', 3_600_000));
    mount({ integrated: true, issue }, () => ({ destroy() {} }));
    await advance(30 * 60_000);
    expect(issue).toHaveBeenCalledTimes(1);
    await advance(20 * 60_000); // past 75 % of the stated lifetime
    expect(issue).toHaveBeenCalledTimes(2);
  });
});

describe('static guarantees', () => {
  const source = (path: string) => readFileSync(resolve(process.cwd(), 'src', path), 'utf8');
  it.each(['components/Player.tsx', 'components/playbackSession.ts', 'components/hlsEngine.ts', 'api/playback.ts', 'api/ticket.ts', 'api/mock/playback.ts'])(
    '%s has no way to attach credentials',
    (file) => {
      const code = source(file).replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, ''); // comments may name the rule
      expect(code).not.toMatch(/xhrSetup|fetchSetup|withCredentials|credentials\s*:|Authorization|Bearer|sessionStorage|localStorage|document\.cookie|console\./i);
    },
  );
  it('the player files do not import the control API or the session', () => {
    for (const file of ['components/Player.tsx', 'components/playbackSession.ts', 'components/hlsEngine.ts']) {
      expect(source(file)).not.toMatch(/api\/http'|state\/session|state\/engine|HttpControlApi/);
    }
  });
});
