export interface VideoSource {
  id: string;
  label: string;
  url: string;
  live: boolean;
}

/** The only video available today: a locally generated test pattern, not a channel signal. */
export const SYNTHETIC_LIVE: VideoSource[] = [
  { id: 'proxy', label: 'Proxy 320×180 (sintetički)', url: '/synthetic/proxy/live.m3u8', live: true },
  { id: 'main', label: 'Glavni 960×540 (sintetički)', url: '/synthetic/main/live.m3u8', live: true },
];

export const SYNTHETIC_DVR: VideoSource = {
  id: 'dvr',
  label: 'DVR snimak (sintetički)',
  url: '/synthetic/main/vod.m3u8',
  live: false,
};
