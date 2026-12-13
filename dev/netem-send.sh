#!/bin/sh
# Runs only inside a disposable sender container with its own network namespace.
set -eu
tc qdisc add dev eth0 root netem loss 1%
tc -s qdisc show dev eth0
exec ffmpeg -hide_banner -loglevel error -re \
  -f lavfi -i 'testsrc2=size=1280x720:rate=50' \
  -f lavfi -i 'sine=frequency=440:sample_rate=48000' \
  -t 60 -c:v libx264 -preset ultrafast \
  -b:v 8000000 -minrate 8000000 -maxrate 8000000 -bufsize 8000000 \
  -c:a aac -b:a 128k -f mpegts -muxrate 9000000 \
  'srt://gateway:11020?mode=caller&latency=120000'
