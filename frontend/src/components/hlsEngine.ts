/** Binds an HLS URL to a video element. The URL is the only credential the player ever gets. */
/**
 * The full hls.js build: the light build has no alternate audio renditions, so a stream that carries
 * two audio tracks plays video without sound there (measured in STANDALONE-LAB-1.1).
 */
import Hls from 'hls.js';
import { redact } from '../api/redact';

export interface HlsFatal {
  kind: 'network' | 'media' | 'other';
  /** HTTP status of the failed request, when the browser reported one. */
  httpStatus?: number;
  detail: string;
}
/** One selectable audio track. `key` is stable across re-attachments (renewal, reconnect); `index` is not. */
export interface AudioOption {
  key: string;
  label: string;
  selected: boolean;
}
export interface HlsHandle {
  destroy(): void;
  /** Make the track with this `key` audible. Unknown keys are ignored. */
  selectAudio?(key: string): void;
}
/** Stable identity of a rendition: its NAME, else its language, else its position. */
export const audioKey = (name: string | undefined, lang: string | undefined, index: number) =>
  (name || lang || `track-${index + 1}`).trim();
export type AttachHls = (
  video: HTMLVideoElement,
  url: string,
  options: {
    startPosition?: number;
    onFatal: (error: HlsFatal) => void;
    /** Called whenever the set of audio tracks or the selected one changes; only when there is a choice. */
    onAudio?: (options: AudioOption[]) => void;
  },
) => HlsHandle;

/**
 * Optional diagnostics for an automated browser run. Present only if a test created
 * `window.__kliperHls` before the page loaded; the application never creates it. It records the
 * HLS instances and a bounded log of their events (codes and counters, never a URL).
 */
interface HlsProbe {
  instances: Hls[];
  log: { t: number; event: string; detail?: string; fatal?: boolean; status?: number; sn?: number | string }[];
}
function probe(hls: Hls): void {
  const target = (window as unknown as { __kliperHls?: HlsProbe }).__kliperHls;
  if (!target) return;
  target.instances.push(hls);
  for (const event of Object.values(Hls.Events)) {
    hls.on(event, (_name: string, data: unknown) => {
      const d = (data ?? {}) as { details?: string; fatal?: boolean; response?: { code?: number }; frag?: { sn?: number | string } };
      if (target.log.length >= 600) target.log.shift();
      target.log.push({
        t: performance.now(),
        event,
        detail: typeof d.details === 'string' ? d.details : undefined,
        fatal: d.fatal,
        status: d.response?.code,
        sn: d.frag?.sn,
      });
    });
  }
}

interface NativeAudioTrack {
  label: string;
  language: string;
  enabled: boolean;
}
interface NativeAudioTracks {
  length: number;
  [index: number]: NativeAudioTrack | undefined;
  addEventListener?(type: string, listener: () => void): void;
  removeEventListener?(type: string, listener: () => void): void;
}

export const attachHls: AttachHls = (video, url, { startPosition, onFatal, onAudio }) => {
  if (Hls.isSupported()) {
    // Deliberately no `xhrSetup`: no header, token or cookie is added to media requests.
    const hls = new Hls({
      liveSyncDurationCount: 3,
      maxBufferLength: 12,
      backBufferLength: 30,
      startPosition: startPosition ?? -1,
    });
    probe(hls);
    let recovered = false;
    hls.on(Hls.Events.ERROR, (_event, data) => {
      if (!data.fatal) return;
      if (data.type === Hls.ErrorTypes.MEDIA_ERROR && !recovered) {
        recovered = true;
        hls.recoverMediaError();
        return;
      }
      onFatal({
        kind:
          data.type === Hls.ErrorTypes.NETWORK_ERROR
            ? 'network'
            : data.type === Hls.ErrorTypes.MEDIA_ERROR
              ? 'media'
              : 'other',
        httpStatus: data.response?.code,
        detail: redact(`${data.type}: ${data.details}`),
      });
    });
    const report = () => {
      const tracks = hls.audioTracks;
      if (tracks.length < 2) return onAudio?.([]);
      onAudio?.(
        tracks.map((t, i) => ({
          key: audioKey(t.name, t.lang, i),
          label: t.name || t.lang || `Traka ${i + 1}`,
          selected: i === hls.audioTrack,
        })),
      );
    };
    hls.on(Hls.Events.AUDIO_TRACKS_UPDATED, report);
    hls.on(Hls.Events.AUDIO_TRACK_SWITCHED, report);
    hls.loadSource(url);
    hls.attachMedia(video);
    return {
      destroy: () => hls.destroy(),
      selectAudio: (key) => {
        const index = hls.audioTracks.findIndex((t, i) => audioKey(t.name, t.lang, i) === key);
        if (index >= 0 && index !== hls.audioTrack) hls.audioTrack = index;
      },
    };
  }
  if (video.canPlayType('application/vnd.apple.mpegurl')) {
    const fail = () => onFatal({ kind: 'other', detail: 'Izvor nije moguće učitati.' });
    video.addEventListener('error', fail);
    video.src = startPosition ? `${url}#t=${startPosition}` : url;
    // Safari and WebKit play HLS natively and list the renditions as `video.audioTracks`.
    const list = (video as HTMLVideoElement & { audioTracks?: NativeAudioTracks }).audioTracks;
    const reportNative = () => {
      if (!list || list.length < 2) return onAudio?.([]);
      const tracks = Array.from({ length: list.length }, (_, i) => list[i]!);
      onAudio?.(
        tracks.map((t, i) => ({
          key: audioKey(t.label, t.language, i),
          label: t.label || t.language || `Traka ${i + 1}`,
          selected: t.enabled,
        })),
      );
    };
    list?.addEventListener?.('addtrack', reportNative);
    list?.addEventListener?.('change', reportNative);
    return {
      selectAudio: (key) => {
        if (!list) return;
        for (let i = 0; i < list.length; i++) list[i]!.enabled = audioKey(list[i]!.label, list[i]!.language, i) === key;
      },
      destroy: () => {
        list?.removeEventListener?.('addtrack', reportNative);
        list?.removeEventListener?.('change', reportNative);
        video.removeEventListener('error', fail);
        video.removeAttribute('src');
        video.load();
      },
    };
  }
  onFatal({ kind: 'other', detail: 'Pregledač ne podržava HLS.' });
  return { destroy: () => {} };
};
