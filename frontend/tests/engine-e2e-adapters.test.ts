import { describe, expect, it, vi } from 'vitest';
import { fromTelemetry } from '../src/api/http-monitoring';
import { HttpPlaybackApi } from '../src/api/http-playback';
import { PlaybackUnavailable } from '../src/api/playback';
import * as valid from '../src/api/validate';

const reading = (value: unknown) => ({ available: true, value, source: 'gateway_health' });
const lacking = (reason: string) => ({ available: false, reason });
const full = {
  available: true,
  monitoring: {
    gateway_state: reading('Receiving'),
    signal: reading('present'),
    input_bitrate_kbps: reading(5980),
    rtt_ms: reading(17.5),
    loss_percent: reading(0.1),
    retransmissions: reading(14),
    uptime_seconds: reading(30),
    reconnects: reading(1),
    dvr: reading('recording'),
    proxy: reading('running'),
    video: lacking('no_endpoint'),
    audio_tracks: lacking('no_endpoint'),
  },
};

describe('telemetry from the control plane', () => {
  it('keeps the accepted unavailable answer', () => {
    const raw = { available: false, reason: 'supervisor_not_connected' };
    expect(valid.telemetry(raw)).toEqual(raw);
    expect(() => valid.telemetry({ available: false, reason: 'other' })).toThrow();
    expect(() => valid.telemetry({ available: true })).toThrow();
  });

  it('turns measured readings into values and missing ones into reasons', () => {
    const metrics = fromTelemetry(1, valid.telemetry(full));
    expect(metrics.input_bitrate_kbps).toEqual({ ok: true, value: 5980 });
    expect(metrics.signal).toEqual({ ok: true, value: 'present' });
    expect(metrics.proxy).toEqual({ ok: true, value: 'generating' });
    expect(metrics.video).toEqual({ ok: false, reason: 'no_endpoint' });
    expect(metrics.output_bitrate_kbps.ok).toBe(false);
  });

  it('never shows a stale or invalid reading as a number', () => {
    const stale = {
      available: false,
      reason: 'stale',
      monitoring: { ...full.monitoring, rtt_ms: lacking('stale'), signal: lacking('stale') },
    };
    expect(fromTelemetry(1, valid.telemetry(stale)).rtt_ms).toEqual({ ok: false, reason: 'stale' });
    const bad = { ...full, monitoring: { ...full.monitoring, rtt_ms: reading(-3), dvr: reading('weird') } };
    const metrics = fromTelemetry(1, valid.telemetry(bad));
    expect(metrics.rtt_ms).toEqual({ ok: false, reason: 'invalid_payload' });
    expect(metrics.dvr).toEqual({ ok: false, reason: 'invalid_payload' });
  });

  it('refuses a reading that is both a value and a reason, or neither', () => {
    const both = { ...full, monitoring: { ...full.monitoring, rtt_ms: { available: true, value: 1, reason: 'stale' } } };
    const neither = { ...full, monitoring: { ...full.monitoring, rtt_ms: { available: true } } };
    expect(() => valid.telemetry(both)).toThrow();
    expect(() => valid.telemetry(neither)).toThrow();
    expect(() => valid.telemetry({ ...full, available: false })).toThrow();
  });
});

describe('HttpPlaybackApi', () => {
  const channels = () => [{ id: '11111111-1111-4111-8111-111111111111', slot: 1 }];
  const answer = (status: number, body: unknown) =>
    vi.fn(async () => new Response(JSON.stringify(body), { status }));

  it('asks for a ticket with the token only in the REST call', async () => {
    const fetcher = answer(200, { url: 'https://e/play/1.ab/x/live/index.m3u8', expires_at: '2030-01-01T00:00:00Z', live: true });
    const ticket = await new HttpPlaybackApi('tok', channels, fetcher).issue({ kind: 'proxy-live', slot: 1 });
    expect(ticket.origin).toBe('engine');
    expect(ticket.url).not.toContain('tok');
    const [path, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe('/api/v1/channels/11111111-1111-4111-8111-111111111111/playback');
    expect(JSON.parse(init.body as string)).toEqual({ kind: 'proxy-live' });
  });

  it('maps 409, a missing route and an unknown channel to distinct reasons', async () => {
    const reason = async (status: number, body: unknown) => {
      try {
        await new HttpPlaybackApi('t', channels, answer(status, body)).issue({ kind: 'proxy-live', slot: 1 });
      } catch (error) {
        return (error as PlaybackUnavailable).reason;
      }
    };
    expect(await reason(409, { detail: { code: 'proxy_not_ready' } })).toBe('proxy_not_ready');
    expect(await reason(404, { detail: 'Not Found' })).toBe('no_endpoint');
    expect(await reason(404, { detail: 'Channel not found' })).toBe('not_found');
    expect(await reason(503, {})).toBe('request_failed');
  });
});
