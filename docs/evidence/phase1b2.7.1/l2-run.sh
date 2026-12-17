#!/bin/sh
# usage: run.sh KILLMODE idle|active OUTDIR   -- accepted ELF in a throwaway user unit, loopback only
set -eu
B=$(cd "$(dirname "$0")" && pwd); R=$B/rootfs; D=$3; U=kliper-probe-l2
mkdir -p "$D"; rm -f "$D"/health.json "$D"/exit; printf 'probepassword01' >"$D/publish"
python3 -I - "$B/iso/lab/review/gateway-01.json" "$D" <<'P'
import json,sys
c=json.load(open(sys.argv[1])); d=sys.argv[2]
c.update(bind_port=28020,health_path=d+"/health.json",test_output_path=d+"/unused.ts")
c["media_sink"].update(host="127.0.0.1",port=28890,password_file=d+"/publish")
json.dump(c,open(d+"/channel.json","w"))
P
"$B/iso/mtx/mediamtx" "$B/mtx.yml" >"$D/sink.log" 2>&1 & SINK=$!
SRC=
sleep 1
systemd-run --user -q --unit=$U -p Type=exec -p KillMode=$1 -p TimeoutStopSec=10 \
  -p "ExecStopPost=/bin/sh -c 'echo \$EXIT_CODE/\$EXIT_STATUS >$D/exit'" \
  $R/lib/ld-musl-x86_64.so.1 --library-path $R/lib:$R/usr/lib $R/usr/local/bin/kliper-gateway --config "$D/channel.json"
sleep 3
if [ "$2" = active ]; then
  ffmpeg -nostdin -v error -re -f lavfi -i testsrc=size=320x240:rate=25 -c:v mpeg2video -f mpegts 'srt://127.0.0.1:28020?mode=caller' >"$D/src.log" 2>&1 & SRC=$!
  sleep 4
fi
python3 -I -c 'import json,sys;h=json.load(open(sys.argv[1]));m=h["sinks"]["media"];print("before: state",h["state"],"connected",m["connected"],"sent",m["sent_bytes"],"errors",m["errors"])' "$D/health.json"
systemctl --user stop $U
sleep 1
python3 -I -c 'import json,sys;h=json.load(open(sys.argv[1]));m=h["sinks"]["media"];print("after : state",h["state"],"writer_failed",m["writer_failed"],"errors",m["errors"],"incomplete",m["transport"]["incomplete_closes"],"confirmed",m["transport"]["confirmed_closes"],"dropped",m["dropped_bytes"])' "$D/health.json"
echo "exit: $(cat "$D/exit")"
systemctl --user reset-failed $U 2>/dev/null || true
[ -z "$SRC" ] || kill $SRC 2>/dev/null || true
kill $SINK 2>/dev/null || true; wait 2>/dev/null || true
echo "leftover gateway processes: $(pgrep -fc "$D/channel.json" || true)"
