# Phase 1A.1.2 — executed results and open checks

Base: `9f33709c75e2ebaef51745f9197c76e4a47d7b46`; branch: `fix/gateway-broadcast-reliability`. All runtime tests below are local WSL Ubuntu 24.04 / Docker Desktop. The shared server, existing staging, GPU, and production were not accessed.

## Executed

| Test | Actual result |
|---|---|
| Base 8 Mbps, 15 seconds, 0.5 CPU / 256 MiB | Failed after 6.91 s, `output_queue_full`; 5,352,924 output bytes, 6.195 Mbps until failure. |
| Base low source, 60 seconds, 0.5 CPU cap | 0.354 Mbps measured, 0.4916 CPU cores. CPU was at the cgroup ceiling. |
| New same low source, 60 seconds, 0.5 CPU cap | 0.353 Mbps measured, 0.0151 CPU cores; zero drops. |
| New near-1 Mbps MPEG-TS, 60 seconds | 1.175 Mbps measured, 0.0274 CPU cores; zero drops. Passes the <0.05-core goal. |
| New 720p50 H.264/AAC, 60 seconds | 8.859 Mbps, 0.0449 CPU cores, zero drops, 79,248-byte high-water, full decode passed. |
| Final-code CI broadcast case on local Docker | Passed in 69.093 seconds. Rechecked 60-second 720p50 signal with video/audio, full FFmpeg decode, no drop, queue empty, received bytes = written bytes = output-file bytes, and CPU below 0.10 core. |
| New 1080p50 H.264/AAC, 60 seconds, 10 Mbps requested | 10.849 Mbps, 0.0464 CPU cores, zero drops, 68,952-byte high-water, full decode passed. |
| New 1080p50 H.264/AAC, 60 seconds, 15 Mbps requested | 15.794 Mbps, 0.0566 CPU cores, zero drops, 104,632-byte high-water, full decode passed. |
| New 720p50, 600 seconds, 8 Mbps requested | 8.981 Mbps, 674,639,316 bytes, 0.0598 CPU cores, zero drops, 266,168-byte high-water, full decode passed; process stayed up. |
| New 1080p50, 600 seconds, 15 Mbps requested | 15.972 Mbps, 1,199,332,464 bytes, 0.0666 CPU cores, zero drops, 467,684-byte high-water, full decode passed; process stayed up. |
| Queue comparison, 8 Mbps 15-second profile | 1 MiB: 8.153 Mbps, 91,424-byte high-water; 4 MiB: 8.475 Mbps, 51,184-byte high-water; 8 MiB: 8.493 Mbps, 110,192-byte high-water. All zero drop and full decode passed. High-water depends on sender scheduling; 4 MiB remains the default for burst headroom. |
| VBR 1080p50 H.264/AAC, 60 seconds, CRF 20, 5-second GOP | 20.408 Mbps overall measured; complete one-second bins ranged from 18.789 to 23.581 Mbps. CPU 0.0861 cores; 481,852-byte queue high-water; zero drops; full decode passed. The variable rate and keyframe interval are encoder settings; packet flags were not used as a reliable keyframe count. |
| 200 ms writer pause and longer forced overflow | 200 ms: no drop. Long pause: drops and discontinuity reported; ingest stayed up. Four writer/overflow tests passed. |
| Writer crash while Listening and Connected | Both detected; Listening crash reached Error in under 3 seconds. |
| Bounded shutdown with deliberately stopped writer | Final local image waited at most three seconds, exited unsuccessfully, and final health counted all accepted but unwritten bytes as dropped with a discontinuity; targeted test passed in 7.870 seconds. |
| Caller 60-second reconnect backoff | Heartbeat remained fresh for 120 seconds; targeted test passed in 123.602 seconds. |
| Strict CIDR/JSON validation and actual local Docker bridge peer `/32` | Both targeted tests passed. |
| Pilot wrapper | Eight actual actions preserved simulated staging and performed the expected pilot state changes; invalid endpoint, port, symlink, tag and wrong digest rejected. Synthetic encrypted SRT pilot passed. |
| glibc `-Werror` ASan/UBSan build and selected tests | Final-code build passed; five tests, including 100 synchronized handshake pairs, bounded overflow, stalled-writer shutdown, and active/idle writer crash, passed in 399.736 seconds. An earlier four-test run on the previous shutdown code passed in 31.653 seconds. |
| Runtime test hooks | Production-mode config rejected test delay; separate hook-enabled image passed the partial-write test. |
| Full local regression before final shutdown-accounting change | 22 tests ran in 454.378 seconds: 21 passed and the test-only partial-write case was skipped for the production image. The synchronized-handshake test used three pairs in this run (`KLIPER_RACE_ATTEMPTS=3`); the final-code ASan/UBSan run completed the required 100 pairs. Eight pilot isolation operations ran. The added shutdown case passed separately on the final image; CI will run the full suite on the final commit. |
| TSan non-PIE local Docker attempt | Final-code glibc `-Werror` build passed. Runtime exited 66 before `main` with `FATAL: ThreadSanitizer: unexpected memory mapping 0x773b23472000-0x773b23900000` on Docker Desktop. Independent reviewer reported four libsrt warnings in a compatible environment; no unconditional clean claim. |

## Pending or limited

- A first VBR attempt measured 10.289 Mbps and clean decode but did not record peak-rate bins. A second ABR attempt measured 10.306 Mbps overall with a 10.416 Mbps one-second peak. The final CRF run above exercises a larger peak; these attempts remain recorded rather than silently replaced.
- GitHub CI and a candidate registry digest are pending. No image publication was authorized.
- Pilot file output is not MediaMTX distribution or DVR. File-byte limits are not a filesystem quota.
- No 10-channel one-hour soak, shared-server pilot, real production source IP test, or independent approval in this phase.

See `docs/gateway-review-remediation-v2.md` for all 36 review findings and deferred risks.
