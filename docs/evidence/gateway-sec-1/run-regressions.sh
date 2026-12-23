#!/bin/bash
# GATEWAY-SEC-1 regression run. From the repository root:  docs/evidence/gateway-sec-1/run-regressions.sh <output-dir>
# Builds the images under the tag prefix kliper-sec1 (own images only, removed by the caller), then runs the
# same groups as .github/workflows/gateway-ci.yml plus the libsrt binary verification and the 60 s integrity check.
set -u
out=${1:?output dir}; mkdir -p "$out"; T=kliper-sec1
step() { echo "### $*" | tee -a "$out/summary.txt"; }
run() { local name=$1; shift; "$@" >"$out/$name.log" 2>&1; local rc=$?; echo "$name rc=$rc  $(grep -E '^Ran |^OK|^FAILED' "$out/$name.log" | tr '\n' ' ')" | tee -a "$out/summary.txt"; }
step "builds"
docker build -q -f gateway/tests/Dockerfile.locktest gateway >/dev/null && echo "locktest build ok" | tee -a "$out/summary.txt"
docker build -q -t $T:release gateway >/dev/null
docker build -q --build-arg ENABLE_TEST_HOOKS=1 -t $T:hooks gateway >/dev/null
docker build -q -t $T:peer -f gateway/tests/Dockerfile.peer gateway >/dev/null
docker build -q -f gateway/tests/Dockerfile.sanitizer -t $T:asan gateway >/dev/null
docker build -q -f gateway/tests/Dockerfile.sanitizer --build-arg ENABLE_TEST_HOOKS=1 -t $T:asan-hooks gateway >/dev/null
export KLIPER_TEST_PEER_IMAGE=$T:peer
step "libsrt binary verification (release, peer, sanitizer)"
run libsrt-version env KLIPER_TEST_GATEWAY_IMAGE=$T:release KLIPER_TEST_SANITIZER_IMAGE=$T:asan python3 -m unittest discover -s gateway/tests -p test_libsrt_version.py -v
step "full gateway suite on the release image (Listener, Caller, recovery, handshakes, broadcast 60 s with -xerror)"
run full-release env KLIPER_TEST_GATEWAY_IMAGE=$T:release python3 -m unittest discover -s gateway/tests -v
step "hooks image"
export KLIPER_TEST_HOOKS=1
for t in "partial_disk_writes:test_gateway.py -k partial_disk_writes" "peer_gone:test_gateway.py -k test_peer_gone -k test_fatal_option" "writer_lock:test_writer_lock.py" "remediation:test_remediation.py"; do
  run "hooks-${t%%:*}" env KLIPER_TEST_GATEWAY_IMAGE=$T:hooks python3 -m unittest discover -s gateway/tests -p ${t#*:}
done
step "ASan/UBSan"
for t in "writer_lock:test_writer_lock.py" "remediation:test_remediation.py" "peer_gone:test_gateway.py -k test_peer_gone -k test_fatal_option"; do
  run "asan-hooks-${t%%:*}" env KLIPER_TEST_GATEWAY_IMAGE=$T:asan-hooks python3 -m unittest discover -s gateway/tests -p ${t#*:}
done
unset KLIPER_TEST_HOOKS
for t in "r4:test_gateway.py -k r4_stalled_required_writer" "r5:test_gateway.py -k r5_active_transport_stats" "shutdown:test_gateway.py -k shutdown_accounts_for_stalled_writer" "acceptance:test_acceptance.py" "caller_limit:test_caller_attempt_limit.py"; do
  run "asan-${t%%:*}" env KLIPER_TEST_GATEWAY_IMAGE=$T:asan python3 -m unittest discover -s gateway/tests -p ${t#*:}
done
step "60 s stream integrity, SHA-256 of sent and received (linger=5), 2 runs"
python3 docs/evidence/gateway-sender-linger/stream_integrity.py $T:release 60 2 5 >"$out/integrity-60s.jsonl" 2>&1
python3 -c "
import json,sys
for l in open('$out/integrity-60s.jsonl'):
    r=json.loads(l); print('integrity run',r['run'],'identical=',r['identical'],'bytes',r['sent_bytes'],r['received_bytes'],'decode_rc',r['decode_rc_sent'],r['decode_rc_received'],r['received_sha256'])" | tee -a "$out/summary.txt"
echo "finished" | tee -a "$out/summary.txt"
