# Phase 1A.2 results

Status: **local implementation and verification complete; shared-server pilot remains blocked**. Base commit `4338824251dc571095ab0d6575442fc2028814c2`; work branch `feature/local-media-pipeline`. No server, staging, production, GPU, Storage Box, or main branch was touched.

## Implemented locally

- Native gateway publishes original MPEG-TS to MediaMTX 1.21.2 through authenticated internal SRT. The File Sink and MediaMTX sink have independent bounded queues, writer processes, reconnect behavior, loss counters, and health states. MediaMTX publish is reset between source connections.
- R4: progress watchdog for both writers. A required stalled sink fails `--check-health`; an optional stalled sink remains visible while the other output continues. The 250 ms health sampling and 3.8 s detection threshold leave margin for a 5 s externally observed deadline.
- R5: active libsrt statistics distinguish detected loss, unrecoverable receiver drops, retransmissions, and output queue loss. Completed connection totals are marked incomplete if libsrt no longer provides a final socket snapshot.
- Local `kliper-engine-dev` Compose project with fixed internal SRT, loopback HLS, separate generated local publish/read credentials, pinned MediaMTX/FFmpeg digests, non-root services, bounded CPU/memory/logs, and the built-in MediaMTX preview page.

Run from WSL in this repository: `bash dev/kliper-dev.sh up`, `bash dev/kliper-dev.sh send 8 60`, `python3 dev/probe_hls.py`, then `bash dev/kliper-dev.sh down`. Preview: <http://127.0.0.1:18889/pilot/> with local `preview_read` credentials in `/tmp/kliper-engine-dev/secrets/`. Secret values are never printed or stored in Git.

## Executed local tests

The [redacted measurement ledger](evidence/phase1a2/local-measurements.md) records test commands, outcomes, and failed attempts. The 8 Mb/s, 15 Mb/s, corrected VBR 60 s, and 8 Mb/s 600 s profiles passed with zero output queue drops and decoded HLS samples. The 600 s run delivered all 674,639,316 received bytes to each sink, used 0.1329 CPU cores in the gateway, and produced 91 monotonic HLS playlist samples. R4 10 s SIGSTOP probes passed for both sink roles in 4.26 s and 4.51 s. R5 1% packet loss was visible in libsrt counters while sink drop counters remained zero. A local MediaMTX outage left ingest and File Sink running, recorded media loss, then HLS resumed after restart. Anonymous HLS read returned 401 and an unauthorized SRT publish was rejected. The initial VBR stress profile, first 15 Mb/s profile under a 256 MiB MediaMTX cap, and an early HLS recovery probe failed; all are retained as failures in the ledger.

The initial VBR attempt exhausted a 512 MiB local MediaMTX cap. The test had opened new HLS sessions frequently; the probe now reuses a cookie/session and samples less often. The corrected VBR profile passed under a 768 MiB local cap. This is evidence for the corrected profile, not proof that arbitrary VBR bursts are lossless.

## Limits and open risks

- The 600 s gateway memory peak was 256.1 MiB, at the configured 256 MiB limit. The process survived, but a higher bitrate or different Docker page-cache behavior could OOM it. The stronger initial VBR stress profile already dropped bytes and OOM-killed MediaMTX under a lower cap.
- The 600 s test sampled 91 playlists and decoded a segment. It did not download and verify every HLS segment; the final 60 s probe observed zero sequence gaps across eight samples. True glass-to-glass latency is unmeasured. The corrected local probe measured first complete HLS segment at 13.634 s after sender launch and estimated live-edge lag at 7.646 s with an uncalibrated FFmpeg PTS origin.
- `srt_bistats` returned no final snapshot on source disconnect in these local runs. The last valid active snapshot is carried into runtime totals and marked incomplete; a final fraction can be missed.
- `PR_SET_PDEATHSIG` and overflow log hysteresis were added for R6/R7, but a dedicated parent-death fault test and log-rate measurement are pending. Reconnect jitter is deferred until multiple parallel Caller outputs exist.
- The local File Sink is a bounded synthetic test file, not a DVR recording session. No segment isolation, retention, disk quota, or incomplete recording semantics are implemented. An in-stream MPEG-TS timestamp reset without an SRT source reconnect is not yet detected; a new SRT source connection is isolated.
- Ten-channel capacity, a one-hour soak, and shared-server behavior remain untested in this phase.

## Gateway regression and sanitizer verification

The full gateway suite ran locally in WSL on the development image: **26 tests passed, one expected skip, 893.253 s**. This includes the 100 synchronized distinct-payload handshake pairs, output limit, broadcast reliability, writer lifecycle, 120 s Caller heartbeat, R4 and R5. The skipped partial-write test requires test-only hooks; it ran separately on `kliper-gateway:output-hooks-test` and passed in 6.662 s. The final source-boundary regression and the R5 1% network impairment rerun also passed.

The glibc ASan/UBSan image built with `-Werror`. Three targeted isolated tests passed: R4 stalled required writer (14.559 s), R5 active transport statistics (7.735 s), and bounded shutdown with a stalled writer (8.858 s). No sanitizer report appeared in these tests. They do not exhaustively prove absence of memory or undefined-behavior faults. TSan was not rerun in this phase. The prior local TSan attempt failed before `main` on Docker Desktop, while the independent review found libsrt warnings in a compatible environment. TSan also cannot establish correctness of the process-shared ring across the two processes.

GitHub CI is recorded in the [Native gateway isolated CI workflow](https://github.com/Hitman2002/kliper-media-engine/actions/workflows/gateway-ci.yml) for the pushed commit. Exact glass-to-glass latency, full segment-by-segment continuity, a ten-channel one-hour soak, and a dedicated parent-death fault test remain future work.

## Separate shared-server pilot gate

| Finding | Status for this phase |
| --- | --- |
| R1 — stop/down/rollback when image or approval is unavailable | Blocked; no pilot action |
| R2 — registry digest and provenance | Blocked; local image is not a release candidate |
| R3 — production fixture bypass | Blocked; not changed here |
| N12 — parent symlink path protection | Blocked; not changed here |
| M1 — actual source IP on target host | Blocked; server was not accessed |
| R8 — free host UDP port preflight | Blocked; no host SRT port opened locally |
| Restricted deploy identity | Planned for pilot |
| Enforced disk quota | Planned for pilot; local file has a 2 GiB application limit only |

No shared-server readiness or deployment approval is implied by these local results.
