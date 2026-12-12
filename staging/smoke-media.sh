#!/usr/bin/env bash
# Authenticated synthetic SRT -> HLS on the staging-only Docker network.
set -euo pipefail
root=/srv/kliper-engine-staging
work=$(mktemp -d "$root/tmp/auth-media.XXXXXX")
umask 077
sender=''
cleanup() {
  if [ -n "$sender" ]; then docker rm -f "$sender" >/dev/null 2>&1 || true; fi
  rm -f "$work/curl.conf" "$work/master.m3u8" "$work/media.m3u8" "$work/segment.ts" "$work/probe.json"
  rmdir "$work"
}
trap cleanup EXIT
test -z "$(docker ps -aq --filter name=kliper-engine-staging-auth-sender)"
test -f "$root/config/secrets/gateway_publish_password"
test -f "$root/config/secrets/preview_read_password"
image_id=$(docker image inspect -f '{{.Id}}' kliper-srt-auth-probe:infra21)

# The test client reads the publish secret from a file. No credential enters argv.
docker run --rm --network kliper-engine-staging_media --cpus 0.25 --memory 128m \
  --memory-swap 128m --pids-limit 64 --read-only --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint /usr/local/bin/srt-auth-sender \
  "$image_id" --deny
docker run --rm --network kliper-engine-staging_media --cpus 0.25 --memory 128m \
  --memory-swap 128m --pids-limit 64 --read-only --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint /usr/local/bin/srt-auth-sender \
  "$image_id" --deny-no-id

sender=$(docker run -d --name kliper-engine-staging-auth-sender \
  --label kliper.role=smoke --network kliper-engine-staging_media \
  --cpus 0.5 --memory 512m --memory-swap 512m --pids-limit 128 \
  --read-only --cap-drop ALL --security-opt no-new-privileges \
  -v "$root/config/secrets/gateway_publish_password:/run/secrets/publish_password:ro" \
  --entrypoint /bin/sh "$image_id" -c \
  'ffmpeg -hide_banner -loglevel error -nostdin -filter_threads 1 -filter_complex_threads 1 -re -f lavfi -i testsrc2=size=320x180:rate=15 -f lavfi -i sine=frequency=880:sample_rate=44100 -t 24 -c:v libx264 -threads:v 1 -preset ultrafast -g 30 -keyint_min 30 -sc_threshold 0 -b:v 350k -c:a aac -b:a 48k -f mpegts - | /usr/local/bin/srt-auth-sender')

printf 'user = "preview_read:%s"\n' "$(cat "$root/config/secrets/preview_read_password")" >"$work/curl.conf"
ready=0
for _ in $(seq 1 16); do
  if curl --config "$work/curl.conf" --noproxy '*' -fLsS --max-time 3 \
      http://127.0.0.1:18888/pilot/index.m3u8 >"$work/master.m3u8" 2>/dev/null \
      && grep -q '#EXTM3U' "$work/master.m3u8"; then
    ready=1; break
  fi
  sleep 1
done
test "$ready" -eq 1 || { echo 'Authorized HLS playlist unavailable' >&2; exit 1; }
unauth_code=$(curl --noproxy '*' -LsS --max-time 3 -o /dev/null -w '%{http_code}' \
  http://127.0.0.1:18888/pilot/index.m3u8)
case "$unauth_code" in 401|403) ;; *) echo "Unauthorized HLS returned $unauth_code" >&2; exit 1 ;; esac

media=$(grep -v '^#' "$work/master.m3u8" | grep -v '^$' | head -n 1)
media_path=${media%%\?*}
case "$media_path" in *[!A-Za-z0-9._/-]*|'') echo 'Unexpected HLS media path' >&2; exit 1 ;; esac
curl --config "$work/curl.conf" --noproxy '*' -fLsS --max-time 4 \
  "http://127.0.0.1:18888/pilot/$media" >"$work/media.m3u8"
segment=$(grep -v '^#' "$work/media.m3u8" | grep -v '^$' | tail -n 1)
segment_path=${segment%%\?*}
case "$segment_path" in *[!A-Za-z0-9._/-]*|'') echo 'Unexpected HLS segment path' >&2; exit 1 ;; esac
curl --config "$work/curl.conf" --noproxy '*' -fLsS --max-time 4 \
  "http://127.0.0.1:18888/pilot/$segment" >"$work/segment.ts"
test "$(stat -c %s "$work/segment.ts")" -le 5000000
timeout 8s ffprobe -v error -show_entries stream=codec_type -show_entries format=duration \
  -of json "$work/segment.ts" >"$work/probe.json"
python3 - "$work/probe.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding='utf-8') as source:
    result = json.load(source)
streams = {stream['codec_type'] for stream in result['streams']}
duration = float(result['format']['duration'])
assert {'video', 'audio'} <= streams, streams
assert duration >= 1.0, duration
print(f'Authorized HLS video+audio; segment duration {duration:.3f}s.')
PY
status=$(timeout 34s docker wait "$sender")
test "$status" = 0 || { docker logs "$sender" >&2 || true; exit 1; }
echo "Unauthorized SRT and HLS rejected; authorized publish/read passed. HTTP $unauth_code."
