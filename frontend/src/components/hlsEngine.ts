/** Binds an HLS URL to a video element. Returns a function that releases it. */
import Hls from 'hls.js/light';

export function attachHls(
  video: HTMLVideoElement,
  url: string,
  onError: (message: string) => void,
): () => void {
  if (Hls.isSupported()) {
    const hls = new Hls({ liveSyncDurationCount: 3, maxBufferLength: 12, backBufferLength: 30 });
    hls.on(Hls.Events.ERROR, (_event, data) => {
      if (data.fatal) onError(`${data.type}: ${data.details}`);
    });
    hls.loadSource(url);
    hls.attachMedia(video);
    return () => hls.destroy();
  }
  if (video.canPlayType('application/vnd.apple.mpegurl')) {
    const fail = () => onError('Izvor nije moguće učitati.');
    video.addEventListener('error', fail);
    video.src = url;
    return () => {
      video.removeEventListener('error', fail);
      video.removeAttribute('src');
      video.load();
    };
  }
  onError('Pregledač ne podržava HLS.');
  return () => {};
}
