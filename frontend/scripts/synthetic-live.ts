/**
 * Development-only sliding-window HLS playlist built from the looped synthetic segments.
 * It imitates a Live stream so the player can be exercised without any engine process.
 */
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import type { Connect, Plugin } from 'vite';

export const SEGMENT_SECONDS = 2;
export const SEGMENT_COUNT = 30;
const WINDOW = 6;

export function livePlaylist(nowMs: number): string {
  const latest = Math.floor(nowMs / 1000 / SEGMENT_SECONDS);
  const first = latest - WINDOW + 1;
  const lines = [
    '#EXTM3U',
    '#EXT-X-VERSION:3',
    `#EXT-X-TARGETDURATION:${SEGMENT_SECONDS}`,
    `#EXT-X-MEDIA-SEQUENCE:${first}`,
    // Number of loop boundaries that have already left the window.
    `#EXT-X-DISCONTINUITY-SEQUENCE:${Math.floor((first - 1) / SEGMENT_COUNT)}`,
  ];
  for (let n = first; n <= latest; n++) {
    const index = n % SEGMENT_COUNT;
    if (index === 0) lines.push('#EXT-X-DISCONTINUITY');
    lines.push(`#EXTINF:${SEGMENT_SECONDS}.000,`, `seg${String(index).padStart(3, '0')}.ts`);
  }
  return lines.join('\n') + '\n';
}

export function syntheticLive(): Plugin {
  const handler =
    (root: string): Connect.NextHandleFunction =>
    (req, res, next) => {
      const match = /^\/synthetic\/(proxy|main)\/live\.m3u8(\?.*)?$/.exec(req.url ?? '');
      if (!match || !existsSync(join(root, 'synthetic', match[1]!, 'seg000.ts'))) return next();
      res.setHeader('Content-Type', 'application/vnd.apple.mpegurl');
      res.setHeader('Cache-Control', 'no-store');
      res.end(livePlaylist(Date.now()));
    };
  return {
    name: 'kliper-synthetic-live',
    configureServer(server) {
      server.middlewares.use(handler(server.config.publicDir));
    },
    configurePreviewServer(server) {
      server.middlewares.use(handler(join(server.config.root, server.config.build.outDir)));
    },
  };
}
