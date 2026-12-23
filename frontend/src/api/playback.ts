/**
 * Playback contract. The player receives only a short-lived URL ("ticket"); it never sees the
 * administrator token. Only Proxy renditions can be requested: original video is not offered.
 */
export type PlaybackRequest =
  | { kind: 'proxy-live'; slot: number }
  | { kind: 'proxy-dvr'; sessionId: string; slot?: number };

export interface PlaybackTicket {
  url: string;
  /** Absolute expiry of the signature, ISO 8601. */
  expires_at: string;
  /** `fixture`: a locally generated test pattern, not a channel. */
  origin: 'engine' | 'fixture';
  live: boolean;
}

export type PlaybackFailure = 'no_endpoint' | 'proxy_not_ready' | 'not_found' | 'request_failed';

export class PlaybackUnavailable extends Error {
  constructor(readonly reason: PlaybackFailure) {
    super(reason);
  }
}

export const playbackReason: Record<PlaybackFailure, string> = {
  no_endpoint: 'Backend još ne izdaje Proxy playback URL.',
  proxy_not_ready: 'Proxy još nije spreman za ovaj kanal.',
  not_found: 'Snimak ili kanal nije pronađen.',
  request_failed: 'Zahtev za playback URL nije uspeo.',
};

export interface PlaybackApi {
  /** False while no real endpoint exists; the UI then offers no real preview. */
  readonly integrated: boolean;
  issue(request: PlaybackRequest, signal?: AbortSignal): Promise<PlaybackTicket>;
}

/** Real mode today: the engine has no playback endpoint, so nothing is requested. */
export class UnavailablePlaybackApi implements PlaybackApi {
  readonly integrated = false;
  async issue(): Promise<PlaybackTicket> {
    throw new PlaybackUnavailable('no_endpoint');
  }
}
