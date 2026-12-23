/**
 * The control plane's ticket endpoint, kept apart from the player-facing contract in playback.ts so that the
 * player files can be shown to hold no credentials at all.
 */
import { PlaybackUnavailable, type PlaybackApi, type PlaybackRequest, type PlaybackTicket } from './playback';

/** The administrator token goes only to this REST call, never to a media URL. */
export class HttpPlaybackApi implements PlaybackApi {
  readonly integrated = true;
  constructor(
    private readonly token: string,
    private readonly channels: () => ReadonlyArray<{ id: string; slot: number }> | undefined,
    private readonly fetcher: typeof fetch = (input, init) => fetch(input, init),
  ) {}

  async issue(request: PlaybackRequest, signal?: AbortSignal): Promise<PlaybackTicket> {
    // The channel is the list entry for the slot; the backend refuses a session that belongs to another channel.
    const channel = this.channels()?.find((c) => c.slot === request.slot);
    if (!channel) throw new PlaybackUnavailable('not_found');
    const id = channel.id;
    const body =
      request.kind === 'proxy-live'
        ? { kind: 'proxy-live' }
        : { kind: 'proxy-dvr', session_id: request.sessionId };
    let response: Response;
    try {
      response = await this.fetcher(`/api/v1/channels/${encodeURIComponent(id)}/playback`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${this.token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        cache: 'no-store',
        signal,
      });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new PlaybackUnavailable('request_failed');
    }
    if (response.status === 409) throw new PlaybackUnavailable('proxy_not_ready');
    if (response.status === 404) {
      // FastAPI's own "Not Found" means the route does not exist on this backend.
      const found: unknown = await response.json().catch(() => null);
      const detail = (found as { detail?: unknown } | null)?.detail;
      throw new PlaybackUnavailable(detail === 'Not Found' ? 'no_endpoint' : 'not_found');
    }
    if (!response.ok) throw new PlaybackUnavailable('request_failed');
    const ticket: unknown = await response.json().catch(() => null);
    if (typeof ticket !== 'object' || ticket === null) throw new PlaybackUnavailable('request_failed');
    return { ...(ticket as object), origin: 'engine' } as PlaybackTicket;
  }
}
