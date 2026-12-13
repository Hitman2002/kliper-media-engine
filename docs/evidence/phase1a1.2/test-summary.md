# Executed local test record

All runtime tests used the local WSL Ubuntu 24.04 `default` Docker context pointing to `docker-desktop`. No shared-server SSH session, staging container, GPU, or production media was used.

| Run | Result | Important scope |
|---|---|---|
| Unmodified base image at 720p50 requested 8 Mbps | Failed with `output_queue_full` after 6.91 s | Reproduces N1 before editing; actual throughput until failure was 6.195 Mbps. |
| Full local regression before final shutdown-accounting change | 22 tests in 454.378 s: 21 pass, one expected skip | Three synchronized handshake pairs, all eight pilot fixture operations, encrypted synthetic SRT, 120 s Caller heartbeat, writer crash and overflow. |
| Final production-mode image build | Pass | Alpine pinned digest, `-Werror`, test hooks disabled. |
| Final-code local CI broadcast case | Pass in 69.093 s | 60-second 720p50 profile; decoded video/audio, empty queue, no drops, equal received/written/file bytes, CPU below 0.10 core. |
| Final stalled-writer shutdown case | Pass in 7.870 s | Exit Error, process and writer marked dead, accepted minus written bytes counted as loss and discontinuity. |
| Final glibc ASan/UBSan image build | Pass | Pinned Ubuntu/glibc packages and `-Werror`. |
| Final ASan/UBSan selected cases | Five pass in 399.736 s | Includes 100 synchronized distinct-payload handshake pairs, overflow, shutdown accounting, and active/idle writer crash. |
| Final glibc TSan non-PIE build | Pass | `-Werror` build only; runtime below failed. |
| Final TSan runtime on Docker Desktop | Failed before `main`, exit 66 | `FATAL: ThreadSanitizer: unexpected memory mapping 0x773b23472000-0x773b23900000`. This environment cannot support a valid gateway TSan result. The independent review reported four warnings in libsrt on a compatible host, so the combined system has no clean TSan claim. |

The tests create disposable generated media. The pilot fixture used a private loopback registry only when a local build lacked a RepoDigest, and removed it after the test. No GHCR candidate was published. The full final-code GitHub CI run is recorded separately after the branch push.
