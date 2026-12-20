/**
 * Fixture playback adapter: issues short-lived signed URLs over the locally generated synthetic
 * HLS. The signature is checked by the dev server plugin so expiry and renewal are real.
 */
import { SECRET, SIGNED_PREFIX, sign } from './signing';
import {
  PlaybackUnavailable,
  type PlaybackApi,
  type PlaybackRequest,
  type PlaybackTicket,
} from '../playback';

export class MockPlaybackApi implements PlaybackApi {
  readonly integrated = true;
  /** Seconds a ticket stays valid. Tests lower it to exercise renewal. */
  constructor(
    private readonly ttlSeconds = 60,
    private readonly now: () => number = Date.now,
  ) {}
  issued = 0;

  async issue(request: PlaybackRequest): Promise<PlaybackTicket> {
    if (request.kind === 'proxy-dvr' && !/^dvr-\d+$/.test(request.sessionId)) {
      throw new PlaybackUnavailable('not_found');
    }
    this.issued++;
    const expires = Math.floor(this.now() / 1000) + this.ttlSeconds;
    const live = request.kind === 'proxy-live';
    const file = live ? 'live.m3u8' : 'vod.m3u8';
    const token = `${expires}.${sign(SECRET, `${expires}`)}`;
    return {
      url: `${SIGNED_PREFIX}/${token}/proxy/${file}`,
      expires_at: new Date(expires * 1000).toISOString(),
      origin: 'fixture',
      live,
    };
  }
}
