# Phase 1A.2 local media pipeline

This development stack runs on Ubuntu or Zorin with native Docker Engine and on WSL with Docker Desktop. It does not deploy to the shared server. Its Compose project is fixed to `kliper-engine-dev`; the HLS listener is bound to `127.0.0.1:18889`, and SRT sockets remain inside its private bridge network.

## Run

Once per machine, authorize it as a development host (see "Host opt-in" below):

```sh
python3 dev/local_docker.py authorize
```

Then, from the repository root:

```sh
bash dev/kliper-dev.sh up
bash dev/kliper-dev.sh ps
bash dev/kliper-dev.sh send 8 60
python3 dev/probe_hls.py
bash dev/kliper-dev.sh down
```

The local MediaMTX player is at <http://127.0.0.1:18889/pilot/>; this is the [built-in HLS page in MediaMTX 1.21.2](https://github.com/bluenviron/mediamtx/blob/v1.21.2/docs/4-read/06-hls.md). It requires the local `preview_read` credential generated in `/tmp/kliper-engine-dev/secrets/`. The secrets are generated locally with mode 0600, never committed, and mounted read-only. The gateway publish secret is mounted separately. `dev/probe_hls.py` reads the preview credential from the file without putting it in a process argument.

`dev/kliper-dev.sh` accepts only fixed actions and requires the `default` context and a local Linux engine on `unix:///var/run/docker.sock`. Endpoint and builder overrides are rejected. See [Zorin setup](zorin-development-setup.md). The local gateway image is built for development. MediaMTX 1.21.2 and its FFmpeg image are pinned by registry digest in `dev/compose.yaml`. The gateway and MediaMTX run without root, with read-only root filesystems, dropped capabilities, CPU and memory limits, and bounded logs. This is not a shared-server deployment recipe.

## Host opt-in

A native Linux Docker Engine does not identify a development machine. Every guarded script therefore requires `~/.config/kliper-engine/dev-host.json` (mode 0600), which holds a hash of `/etc/machine-id` and the resolved Docker socket. Only the explicit `authorize` command creates it; starting the stack never does. `python3 dev/local_docker.py revoke` removes it. Authorization and every run are refused when `/srv/kliper-engine-staging` or `/srv/kliper-engine-gateway-pilot` exists, or when the local daemon holds containers, networks or volumes of those Compose projects. Remote endpoints and builder overrides stay rejected. The guard prevents mistakes; it is not a security boundary against a user who controls the machine.

## Test file capacity

The File Sink writes one bounded test file per channel. `max_output_bytes` accepts up to 16 GiB, and `min_free_bytes` (default 512 MiB) is the free space the gateway keeps on the output filesystem. When either is reached, or the disk is full, only the File Sink stops: `sinks.file.stop_reason` is `output_limit` or `output_no_space`, SRT ingest and MediaMTX continue, and `overall_ready` is false if the File Sink is required. The sink stays stopped until the gateway restarts.

`dev/prepare.py` sets an 8 GiB cap and a 2 GiB reserve, and refuses to prepare when the cap exceeds the total budget for local test files (20 GiB) or the disk cannot hold it (`dev/output_budget.py`). Override with `KLIPER_DEV_FILE_MAX_BYTES` and `KLIPER_DEV_FILE_BUDGET_BYTES`. The total budget across channels is a preflight admission check, not a filesystem quota. This is not DVR or retention.

## Sink failures

A stalled writer (queued data, no progress for 3.8 s) is `Stalled` whether or not a source is connected. A media writer that dies is reported as `Error` with `writer_failed: true`, and a required media sink then clears `overall_ready`. It is **not restarted**: the parent already runs libsrt threads, and forking it again is unsafe. Ingest and the File Sink continue; restart the gateway to restore distribution.

## Data path

```mermaid
flowchart LR
  A[SRT sender] --> B[Native gateway]
  B --> C[File queue 4 MiB]
  B --> D[Media queue 4 MiB]
  C --> E[Local test MPEG-TS file]
  D --> F[Authenticated SRT publish]
  F --> G[MediaMTX]
  G --> H[HLS preview]
```

The gateway forwards original MPEG-TS bytes; no transcode occurs in the gateway or MediaMTX. Each sink owns its process, bounded queue, counters, and lifecycle. The file sink is optional in the local config; MediaMTX is required for readiness. Queue overflow drops an entire SRT receive message, increments dropped bytes and discontinuities, and does not terminate ingest. A stalled required sink makes `overall_ready` false and fails `--check-health`; a stalled optional sink remains visible in `sinks.file.health` while ingest and the other sink continue. Historical discontinuities remain visible even after recovery.

`sinks.media.reconnects` counts both recovery reconnects and the deliberate publish reopen at each new source boundary. Use `errors`, `dropped_bytes`, `discontinuities`, and `continuity_ok` to interpret whether that reconnect interrupted media. A new SRT source may restart MPEG-TS timestamps; the media publish connection is therefore closed before its new bytes are sent. The test File Sink appends across sources and must never be treated as a DVR session file.

MediaMTX publish uses its SRT Stream ID authentication grammar and a dedicated `gateway_publish` user scoped to `pilot`. HLS read uses a separate `preview_read` user. The authorization model follows [MediaMTX authentication documentation](https://mediamtx.org/docs/usage/authentication). The local sender connects only to the gateway on the private bridge. HLS is the only host-mapped port, on loopback.

This is a local distribution and preview pipeline. It does not implement a DVR session, channel manager, production credential handling, or a public endpoint.

## Failure behavior

If MediaMTX stops, the media writer retries independently while the file writer and SRT ingest continue. Pending media data are bounded by the media queue. On reconnect, stale queued bytes are recorded as dropped and the publisher resumes from the live stream. Any resulting HLS discontinuity is a failure of continuity, even if playback later resumes. File stalls likewise do not block MediaMTX. For a future DVR sink, a drop must mark its recording session incomplete.

The ring uses a process-shared robust mutex. If a writer dies while holding it, the parent treats the queue as damaged, clears it, accounts for queued bytes as lost, then calls `pthread_mutex_consistent`. The parent does not try to reinterpret partially updated ring indices as valid data. Writer children request `PR_SET_PDEATHSIG` to avoid surviving a killed parent on Linux.

### Writer lock isolation

The ingest thread never waits on a queue mutex without a bound. It tries the lock for at most 20 ms (monotonic clock, at least 20 attempts so that a throttled writer gets to run). When that expires, the queue is marked blocked: later packets try once without waiting and are dropped and counted until the lock can be taken again. The other sink, ingest and `health.json` continue. Writers are woken through an `eventfd`, and shutdown is requested through an atomic flag, so neither needs the mutex.

Each `sinks.<name>.lock` object in health reports `blocked`, `timeouts`, `wait_max_us`, `dropped_bytes` and `dropped_packets`. The drop totals are included in the sink's `dropped_bytes`, and any loss makes `continuity_ok=false`. While blocked, a sink is `Degraded`, and `Stalled` (not ready, if required) after 3.8 s; its other counters are the last values that could be read.

`gateway/tests/test_writer_lock.py` uses an image built with `ENABLE_TEST_HOOKS=1`, in which a writer stops itself while holding its mutex when `/output/fault-stop-file` or `/output/fault-stop-media` appears. The release image contains no such code.

## Measurement boundaries

The 8 and 15 profiles use FFmpeg MPEG-TS `-muxrate`; measured transport bitrate includes stuffing and audio. `dev/probe_hls.py` checks the live playlist, downloads one complete segment, verifies H.264 and AAC with ffprobe, and decodes the segment with FFmpeg `-xerror`. That establishes video/audio decode for the sampled segment, not whole-session continuity. See [results](phase1a2-results.md) for executed and pending measurements.
