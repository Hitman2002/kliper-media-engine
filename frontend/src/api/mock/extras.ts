/** Invented data for functions without a backend. Never presented as measured. */
import type {
  AlertItem,
  AuditEntry,
  ChannelExtrasConfig,
  DvrSession,
  ExtrasApi,
  MetricKind,
  MetricSeries,
  StreamStats,
} from '../extras';

const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();

/** Deterministic wobble so demo values move without random noise in tests. */
const wave = (seed: number, base: number, amplitude: number, t = Date.now() / 5000) =>
  Math.round((base + amplitude * Math.sin(t + seed)) * 100) / 100;

const session = (
  n: number,
  slot: number,
  name: string,
  startedAgo: number,
  endedAgo: number | null,
  archive: DvrSession['archive'],
): DvrSession => ({
  id: `dvr-${String(n).padStart(4, '0')}`,
  slot,
  channel_name: name,
  state: endedAgo === null ? 'recording' : 'completed',
  started_at: ago(startedAgo),
  ended_at: endedAgo === null ? null : ago(endedAgo),
  size_bytes: Math.round((startedAgo - (endedAgo ?? 0)) * 750_000),
  archive,
});

export class MockExtrasApi implements ExtrasApi {
  private dvr: DvrSession[] = [
    session(1, 1, 'Arena 1', 3720, null, 'none'),
    session(2, 2, 'Arena 2', 1280, null, 'none'),
    session(3, 5, 'Teren A', 640, null, 'none'),
    session(4, 1, 'Arena 1', 93_000, 86_400, 'archived'),
    session(5, 3, 'Studio Centar', 180_000, 176_400, 'pending'),
    session(6, 6, 'Teren B', 270_000, 268_200, 'failed'),
  ];
  private readonly settings = new Map<number, ChannelExtrasConfig>();
  private serial = 6;

  async streamStats(): Promise<Map<number, StreamStats>> {
    const stats = new Map<number, StreamStats>();
    for (let slot = 1; slot <= 10; slot++) {
      const present = slot <= 5;
      stats.set(slot, {
        signal: present ? 'present' : 'absent',
        bitrate_kbps: present ? Math.round(wave(slot, 6000, 350)) : null,
        rtt_ms: present ? wave(slot, 18, 6) : null,
        loss_percent: present ? Math.abs(wave(slot, 0.04, 0.04)) : null,
        retransmissions: present ? slot * 7 : null,
        width: present ? 1920 : null,
        height: present ? 1080 : null,
        fps: present ? 25 : null,
        video_codec: present ? 'H.264' : null,
        audio_codec: present ? 'AAC' : null,
        session_started_at: present ? ago(3600 + slot * 137) : null,
        recording: this.dvr.some((s) => s.slot === slot && s.state === 'recording')
          ? 'recording'
          : 'idle',
        proxy: !present ? 'off' : slot === 4 ? 'generating' : 'ready',
      });
    }
    return stats;
  }

  async sessions() {
    return structuredClone(this.dvr);
  }

  async startRecording(slot: number, name: string) {
    if (this.dvr.some((s) => s.slot === slot && s.state === 'recording')) return;
    this.dvr.unshift(session(++this.serial, slot, name, 0, null, 'none'));
  }

  async stopRecording(sessionId: string) {
    const found = this.dvr.find((s) => s.id === sessionId);
    if (!found || found.state !== 'recording') return;
    found.state = 'completed';
    found.ended_at = new Date().toISOString();
    found.archive = 'pending';
  }

  async extrasConfig(slot: number): Promise<ChannelExtrasConfig> {
    return structuredClone(
      this.settings.get(slot) ?? {
        description: '',
        outputs: { hls: true, srt: false },
        live_preview: true,
        proxy_profile: '360p',
        dvr: { enabled: slot <= 6, retention_days: 7, archive: false },
      },
    );
  }

  async saveExtrasConfig(slot: number, value: ChannelExtrasConfig) {
    this.settings.set(slot, structuredClone(value));
  }

  async metrics(kind: MetricKind): Promise<MetricSeries[]> {
    const series = (label: string, unit: string, max: number | null, base: number, amp: number) => ({
      label,
      unit,
      max,
      points: Array.from({ length: 60 }, (_, i) => ({
        at: ago((59 - i) * 5),
        value: wave(label.length, base, amp, Date.now() / 30_000 + i / 6),
      })),
    });
    const all: Record<MetricKind, MetricSeries[]> = {
      cpu: [series('Ukupno CPU opterećenje', '%', 100, 34, 9)],
      ram: [series('Zauzeta memorija', '%', 100, 47, 3)],
      gpu: [
        series('GPU opterećenje', '%', 100, 22, 8),
        series('GPU memorija', '%', 100, 31, 2),
      ],
      disk: [
        series('Popunjenost diska za snimke', '%', 100, 58, 1),
        series('Brzina upisa', 'MB/s', null, 19, 3),
      ],
      network: [
        series('Dolazni saobraćaj', 'Mbit/s', null, 31, 4),
        series('Odlazni saobraćaj', 'Mbit/s', null, 12, 5),
      ],
    };
    return all[kind];
  }

  async alerts(): Promise<AlertItem[]> {
    return [
      { id: 'a1', severity: 'critical', at: ago(300), slot: 8, message: 'Proces je u karantinu: identitet nije potvrđen.' },
      { id: 'a2', severity: 'warning', at: ago(48), slot: 7, message: 'Telemetrija je zastarela.' },
      { id: 'a3', severity: 'warning', at: ago(3600), slot: 6, message: 'Arhiviranje sesije nije uspelo.' },
    ];
  }

  async audit(): Promise<AuditEntry[]> {
    return [
      { at: ago(120), actor: 'local-manage', action: 'start', target: 'Kanal 05' },
      { at: ago(900), actor: 'local-manage', action: 'configuration.replace', target: 'Kanal 03' },
      { at: ago(4000), actor: 'local-manage', action: 'recording.start', target: 'Kanal 01' },
    ];
  }
}
