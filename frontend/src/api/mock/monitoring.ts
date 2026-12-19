/** Invented readings for demo mode only. Never used when connected to the real API. */
import {
  ok,
  unavailableChannel,
  type Alarm,
  type ActiveSessions,
  type ChannelMetrics,
  type HostMetrics,
  type MonitoringApi,
} from '../monitoring';
import { ago, wave, type MockExtrasApi } from './extras';

const GB = 1024 ** 3;

export class MockMonitoringApi implements MonitoringApi {
  constructor(private readonly extras: MockExtrasApi) {}

  async channels() {
    const result = new Map<number, ChannelMetrics>();
    for (let slot = 1; slot <= 10; slot++) {
      const present = slot <= 5;
      if (!present) {
        const base = unavailableChannel(slot, 'signal_absent');
        const alarms: Alarm[] =
          slot === 8
            ? [{ code: 'quarantine', severity: 'critical', message: 'Proces je u karantinu.', since: ago(300) }]
            : slot === 7
              ? [{ code: 'stale', severity: 'warning', message: 'Telemetrija je zastarela.', since: ago(48) }]
              : [];
        result.set(slot, { ...base, signal: ok('absent'), alarms: ok(alarms), proxy: ok('off'), dvr: ok('idle') });
        continue;
      }
      const recording = this.extras.dvr.some((s) => s.slot === slot && s.state === 'recording');
      result.set(slot, {
        slot,
        signal: ok('present'),
        input_bitrate_kbps: ok(Math.round(wave(slot, 6000, 350))),
        output_bitrate_kbps: ok(Math.round(wave(slot, 320, 20))),
        rtt_ms: ok(wave(slot, 18, 6)),
        loss_percent: ok(Math.abs(wave(slot, 0.04, 0.04))),
        retransmissions: ok(slot * 7),
        video: ok({ width: 1920, height: 1080, fps: 25, codec: 'H.264' }),
        audio_tracks: ok([
          { index: 0, codec: 'AAC', channels: 2, language: 'srp' },
          ...(slot % 2 ? [{ index: 1, codec: 'AAC', channels: 2, language: 'eng' }] : []),
        ]),
        uptime_seconds: ok(3600 + slot * 137),
        reconnects: ok(slot % 3),
        dvr: ok(recording ? 'recording' : 'idle'),
        proxy: ok(slot === 4 ? 'generating' : 'ready'),
        alarms: ok([]),
      });
    }
    return result;
  }

  async host(): Promise<HostMetrics> {
    return {
      cpu_percent: ok(wave(1, 34, 9)),
      ram_bytes: ok({ used: Math.round(wave(2, 30, 2) * GB), total: 64 * GB }),
      gpu_percent: ok(wave(3, 22, 8)),
      vram_bytes: ok({ used: Math.round(wave(4, 5, 0.5) * GB), total: 16 * GB }),
      disk_bytes: ok({ used: 4.1e12, total: 8e12 }),
    };
  }

  async sessions(): Promise<ActiveSessions> {
    const recording = this.extras.dvr.filter((s) => s.state === 'recording');
    return {
      dvr: ok(recording.map((s) => ({ id: s.id, slot: s.slot, started_at: s.started_at }))),
      proxy: ok(
        [1, 2, 3, 5].map((slot) => ({ id: `proxy-${slot}`, slot, started_at: ago(1800 + slot * 60) })),
      ),
    };
  }
}
