/** Binds an HLS URL to a video element. The URL is the only credential the player ever gets. */
import Hls from 'hls.js/light';
import { redact } from '../api/redact';

export interface HlsFatal {
  kind: 'network' | 'media' | 'other';
  /** HTTP status of the failed request, when the browser reported one. */
  httpStatus?: number;
  detail: string;
}
export interface HlsHandle {
  destroy(): void;
}
export type AttachHls = (
  video: HTMLVideoElement,
  url: string,
  options: { startPosition?: number; onFatal: (error: HlsFatal) => void },
) => HlsHandle;

export const attachHls: AttachHls = (video, url, { startPosition, onFatal }) => {
  if (Hls.isSupported()) {
    // Deliberately no `xhrSetup`: no header, token or cookie is added to media requests.
    const hls = new Hls({
      liveSyncDurationCount: 3,
      maxBufferLength: 12,
      backBufferLength: 30,
      startPosition: startPosition ?? -1,
    });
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
    hls.loadSource(url);
    hls.attachMedia(video);
    return { destroy: () => hls.destroy() };
  }
  if (video.canPlayType('application/vnd.apple.mpegurl')) {
    const fail = () => onFatal({ kind: 'other', detail: 'Izvor nije moguće učitati.' });
    video.addEventListener('error', fail);
    video.src = startPosition ? `${url}#t=${startPosition}` : url;
    return {
      destroy: () => {
        video.removeEventListener('error', fail);
        video.removeAttribute('src');
        video.load();
      },
    };
  }
  onFatal({ kind: 'other', detail: 'Pregledač ne podržava HLS.' });
  return { destroy: () => {} };
};
