# Broadcast reliability — Phase 1A.1.2

## Pilot output contract

The native gateway still has one test MPEG-TS file sink. Its writer runs in a child process. A process-shared, bounded single-producer/single-consumer ring sits between SRT receive and file writes. `output_queue_bytes` accepts exactly 1, 4 or 8 MiB; the default is 4 MiB. The producer copies whole SRT messages into the ring in order. The child waits on a process-shared condition variable, copies available bytes out under a robust mutex, and performs partial file writes outside the lock. Neither `F_SETPIPE_SZ` nor unbounded buffering is used.

On overflow, this **distribution** sink drops the incoming message, increments `output_dropped_bytes` and `output_dropped_packets`, and starts a new `output_discontinuities` interval. It retains queued earlier messages in order. The next successful enqueue records recovery. Ingest stays connected. A slow sink can therefore produce an intentionally damaged transport stream; its loss is explicit in health and logs. `queue_occupancy_bytes` and `queue_high_water_bytes` measure buffered bytes; `output_written_bytes` measures completed file writes. The fixed test file limit includes existing bytes after restart. Actual write failure, writer death, or file limit is a terminal pilot sink error. Shutdown gives the writer up to three seconds to drain, within Compose's five-second stop grace period. If the writer does not finish, the gateway kills it, counts received but unwritten bytes as loss, increments discontinuity, publishes final `Error` health and exits unsuccessfully.

This is not DVR. A future DVR sink needs a separate queue and a session state that becomes **incomplete** on any dropped byte or missing segment; it must never report a complete recording after loss. The preview/distribution sink and DVR sink require separate lifecycle and overflow policies, consistent with ADR-004 and ADR-013.

## CPU and liveness

Accepted sockets explicitly set `SRTO_RCVSYN=1` with a 500 ms receive timeout. The listening socket remains nonblocking for a bounded shutdown loop. The main loop checks the writer at most every 500 ms during an active connection and every 100 ms while idle. `waitpid(WNOHANG)` detects a zombie or exited writer. Caller backoff publishes health on its 100 ms tick, with one write per wall-clock second.

CPU measurements use the gateway container's cgroup v2 `cpu.stat usage_usec` difference divided by monotonic elapsed wall time. The number includes the gateway and writer process, and uses the pilot `--cpus 0.5 --memory 256m --memory-swap 256m` limits. This is a per-container CPU-core fraction, not host-wide CPU utilization. Bitrate uses actual output-file bytes divided by sender wall time; it is not inferred from FFmpeg's requested bitrate. `ffprobe` confirms video and audio, and FFmpeg decodes the saved stream with `-xerror` for normal profiles.

## Pilot admission

`gateway/compose.pilot.yaml` has no build stanza. The wrapper uses a fixed project, a fixed production Compose location under `/srv/kliper-engine-gateway-pilot`, a local Unix Docker socket, an allowlisted action, loopback UDP 11020–11029, `--no-build` and `--pull never` for `up` and `recreate`. It checks a root-owned `approved-image.txt` against the allowed GHCR repository, full SHA-256 RepoDigest, and image labels. No candidate image has been published or deployed. CI may build and test a candidate; publishing by digest requires separate approval and existing registry permissions. The local fixture mode is limited to Docker Desktop or CI and uses disposable roots and local image digests; it is not an approval path for the shared server.

The proposed production root, config file, approval file, secret directory and Compose file are root-owned without group/other write permission. `output` must be uid 20051 with mode 0750. The read-only mounted SRT secret must be root:20051 with mode 0440. The approval file records the image digest and the 40-hex source commit on two lines. These are configuration requirements, not applied server changes.

Root access remains a privileged boundary. Before any pilot review, inspect directory ownership, image source SHA, container/network ownership, source IP behind Docker bridge, free UDP port, and the external registry digest. The wrapper is an operator error guard, not a sandbox.
