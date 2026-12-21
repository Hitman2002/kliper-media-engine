#!/bin/bash
# Isolated technical proof, own containers only, --network none, one shared loopback namespace.
# Run from the repository root with GW=<gateway image built from this commit>.
set -u
GW=${GW:-kliper-gateway:caller-limit-test}
MEDIA=bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95
OUT=$(mktemp -d); chmod 777 "$OUT"
P=kl-caller-e2e-$$
cleanup(){ docker rm -f $P-ns $P-src $P-gw >/dev/null 2>&1; rm -rf "$OUT"; }
trap cleanup EXIT
docker run --rm -v "$OUT:/o" --network none --entrypoint ffmpeg $MEDIA -hide_banner -loglevel error \
  -f lavfi -i testsrc2=size=160x120:rate=10 -f lavfi -i sine=frequency=440:sample_rate=48000 -t 4 \
  -c:v libx264 -preset ultrafast -c:a aac -f mpegts /o/source.ts
python3 - "$OUT" <<'PY'
import json,sys
t=json.load(open("lab/review/caller/gateway-01-caller.json"))
t["channel_id"]="ci-caller"
t["media_sink"]["enabled"]=False; t["media_sink"]["required"]=False
t["file_sink_enabled"]=True; t["file_sink_required"]=True
t["test_output_path"]="/output/pilot.ts"; t["health_path"]="/output/health.json"
t["max_output_bytes"]=33554432
json.dump(t,open(sys.argv[1]+"/config.json","w"))
print(json.dumps({k:t[k] for k in("mode","bind_host","bind_port","remote_host","remote_port","allowed_cidrs","reconnect_policy")}))
PY
docker run -d --name $P-ns --network none --entrypoint sleep $MEDIA 300 >/dev/null
udp(){ docker run --rm --network container:$P-ns --entrypoint cat alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a /proc/net/udp | awk 'NR>1{print $2,$8}' | tr '\n' ';'; }
echo "udp before: [$(udp)]"
[ -n "${NOSRC:-}" ] || docker run -d --name $P-src --network container:$P-ns -v "$OUT:/o:ro" --entrypoint ffmpeg $MEDIA -nostdin -loglevel info -re -i /o/source.ts -c copy -f mpegts "srt://127.0.0.1:12021?mode=listener&latency=120000&listen_timeout=-1" >/dev/null
sleep 1; echo "udp source listening: [$(udp)]"
docker run -d --name $P-gw --network container:$P-ns --read-only --cap-drop ALL -v "$OUT:/output" -v "$OUT/config.json:/config/channel.json:ro" $GW --config /config/channel.json >/dev/null
for i in $(seq 1 12); do sleep 1; echo "t+${i}s udp: [$(udp)] state=$(python3 -c "import json;h=json.load(open('$OUT/health.json'));print(h['state'],h['connect_attempts'],h['reconnect_attempts'],h['received_bytes'],h['bind_failures'])" 2>/dev/null)"; done
echo "--- gateway events"; docker logs $P-gw 2>&1 | head -20
echo "--- source log"; docker logs $P-src 2>&1 | grep -ci 'accept\|Input #0' | sed 's/^/source input opened count: /'
python3 - "$OUT" <<'PY'
import json,sys
h=json.load(open(sys.argv[1]+"/health.json"))
print("FINAL", {k:h[k] for k in("state","connect_attempts","connect_attempt_limit","bind_failures","reconnect_attempts","received_bytes","rejected","process_alive")})
PY
docker stop -t 5 $P-gw >/dev/null; echo "gateway exit code after SIGTERM: $(docker inspect -f '{{.State.ExitCode}}' $P-gw)"
echo "udp after stop: [$(udp)]"
