import { describe, expect, it, vi } from 'vitest';
import { HttpMonitoringApi, fromTelemetry } from '../src/api/http-monitoring';
import { MockControlApi, seedChannels } from '../src/api/mock/control';
import { MockExtrasApi } from '../src/api/mock/extras';
import { MockMonitoringApi } from '../src/api/mock/monitoring';
import { reasonText, type Reading } from '../src/api/monitoring';

const allReadings = (m: object) => Object.entries(m).filter(([k]) => k !== 'slot') as [string, Reading<unknown>][];

describe('real-mode monitoring', () => {
  it('turns available=false into unavailable readings with the backend reason', () => {
    const m = fromTelemetry(1, { available: false, reason: 'supervisor_not_connected' });
    for (const [, reading] of allReadings(m)) {
      expect(reading).toEqual({ ok: false, reason: 'supervisor_not_connected' });
    }
  });

  it.each([null, 'x', {}, { available: true, bitrate: 5 }, { available: false, reason: 'weird' }])(
    'does not trust payload %j',
    (payload) => {
      for (const [, reading] of allReadings(fromTelemetry(2, payload))) {
        expect(reading.ok).toBe(false);
      }
    },
  );

  it('asks telemetry once per channel and never invents a value', async () => {
    const control = new MockControlApi();
    const telemetry = vi.spyOn(control, 'telemetry');
    const list = seedChannels();
    const api = new HttpMonitoringApi(control, () => list);
    const metrics = await api.channels();
    expect(telemetry).toHaveBeenCalledTimes(list.length);
    expect(metrics.size).toBe(list.length);
    for (const m of metrics.values()) for (const [, r] of allReadings(m)) expect(r.ok).toBe(false);
    for (const [, r] of allReadings(await api.host())) expect(r).toEqual({ ok: false, reason: 'no_endpoint' });
    for (const [, r] of allReadings(await api.sessions())) expect(r).toEqual({ ok: false, reason: 'no_endpoint' });
  });

  it('reports a failed telemetry request as unavailable, not as zero', async () => {
    const control = new MockControlApi();
    vi.spyOn(control, 'telemetry').mockRejectedValue(new Error('down'));
    const metrics = await new HttpMonitoringApi(control, () => seedChannels().slice(0, 1)).channels();
    expect(metrics.get(1)!.input_bitrate_kbps).toEqual({ ok: false, reason: 'request_failed' });
  });

  it('every reason has operator text', () => {
    for (const r of ['supervisor_not_connected', 'no_endpoint', 'unsupported_payload', 'request_failed', 'signal_absent'] as const) {
      expect(reasonText(r).length).toBeGreaterThan(3);
    }
  });
});

describe('demo monitoring', () => {
  it('covers all ten channels and keeps absent channels without values', async () => {
    const metrics = await new MockMonitoringApi(new MockExtrasApi()).channels();
    expect(metrics.size).toBe(10);
    expect(metrics.get(1)!.input_bitrate_kbps.ok).toBe(true);
    expect(metrics.get(9)!.input_bitrate_kbps).toEqual({ ok: false, reason: 'signal_absent' });
    expect(metrics.get(8)!.alarms).toMatchObject({ ok: true });
  });
});
