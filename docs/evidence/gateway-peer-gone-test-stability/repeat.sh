#!/bin/bash
# usage: repeat.sh <test_file> <image> <runs> <busy_loops>   (run from the repository root)
# <test_file> is a file name in gateway/tests (e.g. test_gateway.py). Runs test_peer_gone_after_accept_keeps_the_listener <runs> times, optionally under <busy_loops> CPU loops
# started (and stopped) by this script. Prints one line per run and a summary.
file=$1; image=$2; runs=$3; busy=${4:-0}; pids=""
for i in $(seq 1 $busy); do (while :; do :; done) & pids="$pids $!"; done
pass=0; fail=0
for i in $(seq 1 $runs); do
  out=$(KLIPER_TEST_HOOKS=1 KLIPER_TEST_GATEWAY_IMAGE=$image python3 -m unittest discover -s gateway/tests -p $file -k test_peer_gone 2>&1)
  if echo "$out" | tail -1 | grep -q '^OK'; then pass=$((pass+1)); echo "run $i: PASS"; else fail=$((fail+1)); echo "run $i: FAIL: $(echo "$out" | grep -E 'AssertionError' | head -1)"; fi
done
[ -n "$pids" ] && kill $pids 2>/dev/null; wait 2>/dev/null
echo "SUMMARY test_file=$file busy_loops=$busy runs=$runs pass=$pass fail=$fail load_end=$(cut -d' ' -f1 /proc/loadavg)"
