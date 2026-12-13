# Phase 1A.1.1 results — local remediation

Base commit: `34946d0c41f606d8ba6c9fa112a9f7b0688fab22` on `feature/native-srt-gateway`. Remediation branch: `fix/native-srt-gateway-hardening`. The final commit SHA and GitHub CI result are reported after push.

## Executed locally

Environment: Windows Docker Desktop `desktop-linux`, WSL Ubuntu 24.04, Docker Engine 29.7.2. All runtime tests used disposable local Docker bridge networks and generated test media. No shared server access or deployment occurred.

| Check | Result |
|---|---|
| Pinned Alpine gateway image and libsrt peer image build | Pass |
| Listener Stream ID policy matrix, with and without ID | Pass |
| 100 synchronized pairs of valid Caller attempts, distinct A/B payload | Pass: one successful connection per pair; no mixed payload; 419.268 s |
| Pilot isolation: eight pilot actions against disposable staging media and database fixture | Pass: same container IDs, start times, restart counts and persisted fixture data; 34.628 s |
| Caller with and without ID, including reconnect | Pass after fixing test container lifecycle |
| Wrong passphrase followed by valid Caller; secret redaction | Pass |
| Slow output bounded queue, partial writes, output limit across restart | Pass |
| Full 8 KiB tmpfs output | Pass: explicit `output_write_failed` |
| Stale health, missing output directory, invalid configuration | Pass |
| Ten aborted handshakes and ten immediate connect/disconnect cycles, then valid H.264/AAC ingest | Pass; 25.182 s |

The 100-attempt test used the same gateway binary as the candidate image. The final full suite repeated three attempts to avoid duplicating the seven-minute race load: **15 tests passed in 159.165 seconds**. The separate abort/disconnect test passed after the peer test tool gained those modes; CI will run all 16 tests together. The Alpine ASan/UBSan build attempt failed at link time because Alpine 3.20 does not provide `libasan` and `libubsan` in the configured repositories. A separate digest-pinned Ubuntu 24.04 test image compiled the gateway with ASan/UBSan; the three selected integration tests (three synchronized pairs, ten aborted plus ten quick disconnects, wrong then correct passphrase) passed in 48.976 seconds with no sanitizer report.

TSan compiled in that Ubuntu test image, but the runtime exited before `main` with `FATAL: ThreadSanitizer: unexpected memory mapping` under local Docker Desktop. There is no TSan runtime result.

The first GitHub Actions run on commit `22d062e681872548b7b9c93bf1cfc0540137d26c` built both images and passed 15 of 16 integration tests. The abort/disconnect test observed output bytes before the next one-second health publication and asserted the old health snapshot. The test now waits for both output and the published health count. This was a test timing failure; the first CI run remains recorded as failed. [GitHub Actions run #10](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49104131349) on `92277fefd254dfd089fc5c5c12b3c2cb761ac4c1` passed **all 16 tests in 268.964 seconds**, including 100 synchronized handshake pairs and the eight-action pilot isolation fixture.

## Not executed / limits

- No shared server tests, public network test, deployment, GPU test, or production change.
- ASan/UBSan covered three selected integration tests, not the entire suite or a prolonged soak. TSan remains blocked by the local container runtime memory mapping failure.
- No multi-CPU saturation, prolonged soak, true DVR, MediaMTX output, or ten-channel test.
- The pilot file limit is not a filesystem quota. Root remains capable of operating any Docker project despite the pilot wrapper.
- Docker Desktop bridge tests do not prove a Linux host loopback UDP mapping or production network ACL behavior.

## Next review gate

An independent review should examine callback reservation races, output process lifecycle, pilot ownership checks, GitHub CI logs and digest pins. The branch is not approved for the shared server by these local results.
