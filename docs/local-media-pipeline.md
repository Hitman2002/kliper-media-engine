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

`dev/kliper-dev.sh` accepts only fixed actions. Every action except `down` and `stop` requires the `default` context and a local Linux engine on `unix:///var/run/docker.sock`. Endpoint and builder overrides are rejected. See [Zorin setup](zorin-development-setup.md). The local gateway image is built for development. MediaMTX 1.21.2 and its FFmpeg image are pinned by registry digest in `dev/compose.yaml`. The gateway and MediaMTX run without root, with read-only root filesystems, dropped capabilities, CPU and memory limits, and bounded logs. This is not a shared-server deployment recipe.

## Host opt-in

A native Linux Docker Engine does not identify a development machine. Every guarded script therefore requires `~/.config/kliper-engine/dev-host.json` (mode 0600), which holds a hash of `/etc/machine-id` and the resolved Docker socket. Only the explicit `authorize` command creates it; starting the stack never does. `python3 dev/local_docker.py revoke` removes it. Authorization and every run are refused when `/srv/kliper-engine-staging` or `/srv/kliper-engine-gateway-pilot` exists, or when the local daemon holds containers, networks or volumes of those Compose projects. Remote endpoints and builder overrides stay rejected. Test runs apply the same endpoint and server checks, also in CI, where only the per-machine file is not required. The guard prevents mistakes; it is not a security boundary against a user who controls the machine.

## Stopping without the opt-in

`bash dev/kliper-dev.sh stop` stops the containers and `down` also removes them and this checkout's network. Both work with a missing, damaged or revoked opt-in and with a broken Compose file, and neither starts, builds, pulls or removes a volume. They require the local Docker socket and act by ID, only on what they can prove:

- **Containers** labelled `kliper-engine-dev` must come from this checkout's `dev/compose.yaml` (service, working directory, config path, name). If one does not, nothing is changed.
- **The network** must carry `io.kliper.dev.checkout` equal to this checkout's `dev` directory, which `dev/compose.yaml` sets when Compose creates it. A network with another value or without the label is left in place and reported, even when it is empty. An own network with a foreign container attached, or with contradictory labels, stops the whole operation.

A `--rm` sender that the daemon removes itself counts as removed, and `down` can be repeated. Any other Docker failure is reported and ends the command with an error. `stop` does not keep a `--rm` sender: the daemon removes it when it stops.

A stack started from another checkout path has to be stopped from that checkout. Not verified on WSL with Docker Desktop.

### Networks created before the ownership label

A stack started before this label existed (or from a checkout that has since moved) has a network that is never removed or reused automatically: `up` and `send` refuse, so that Compose cannot adopt or recreate it. The running containers keep working. To migrate, when you are ready to stop the pipeline:

```sh
bash dev/kliper-dev.sh down
docker --host unix:///var/run/docker.sock network inspect kliper-engine-dev_dev --format '{{.Id}} {{json .Containers}} {{json .Labels}}'
```

`down` removes the containers and leaves the network. Remove it yourself only if you know this checkout created it and the container list is `{}`, using the ID printed above:

```sh
docker --host unix:///var/run/docker.sock network rm <full network ID>
bash dev/kliper-dev.sh up
```

## Test file capacity

The File Sink writes one bounded test file per channel. `max_output_bytes` accepts up to 16 GiB, and `min_free_bytes` (default 512 MiB) is the free space the gateway keeps on the output filesystem. Before every write the writer checks that filesystem and refuses a block that would cross the reserve. Only the File Sink stops: `sinks.file.stop_reason` is `output_limit`, `output_reserve` (the next block would cross the reserve, or free space is unreadable) or `output_no_space` (it does not fit at all). SRT ingest and MediaMTX continue, and `overall_ready` is false if the File Sink is required. The sink stays stopped until the gateway restarts. `sinks.file` also reports `min_free_bytes` and `filesystem_free_bytes`.

The check and the write are not atomic. Gateways sharing a filesystem can each overshoot by at most about one block; other processes can consume the reserve without limit, and `health.json` and filesystem metadata use space too. A shared server needs a hard filesystem quota; this check does not replace it.

`dev/prepare.py` sets an 8 GiB cap and a 2 GiB reserve, and refuses to prepare when the cap exceeds the total budget for local test files (20 GiB) or the disk cannot hold it (`dev/output_budget.py`). Override with `KLIPER_DEV_FILE_MAX_BYTES` and `KLIPER_DEV_FILE_BUDGET_BYTES`. The total budget across channels is a preflight admission check per filesystem, not a filesystem quota. This is not DVR or retention.

## Sink failures

A stalled writer (queued data, no progress for 3.8 s) is `Stalled` whether or not a source is connected. A media writer that dies is reported as `Error` with `writer_failed: true`, and a required media sink then clears `overall_ready`. It is **not restarted**: the parent already runs libsrt threads, and forking it again is unsafe. Ingest and the File Sink continue; restart the gateway to restore distribution.

## Byte accounting

For each enabled sink, in every health snapshot:

`received_bytes = written_bytes (file) or srt_accepted_bytes (media) + queue_occupancy_bytes + in_flight_bytes + dropped_bytes + unknown_bytes + unobserved_bytes`

`in_flight_bytes` is the block the writer has taken from the queue. `unknown_bytes` is a block that was in flight when its writer was killed by a signal: it may or may not have reached the file or libsrt. `unobserved_bytes` is non-zero only while a writer holds its queue mutex, so current counts cannot be read. A dead or stopped-for-good writer's queue is settled as soon as the process is reaped (checked about every 0.5 s). `srt_accepted_bytes` is hand-over to the local SRT send buffer, not delivery: sender drops (`transport.sender_dropped_bytes`) are a subset of accepted bytes and must not be added to the sum. Any dropped or unknown byte makes `continuity_ok=false`.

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

The ingest thread never waits on a queue mutex without a bound. One ingest step shares a 20 ms budget (absolute monotonic deadline) between both queues, and a queue reached after it is spent still gets 2 ms. No sleep starts after the deadline. This bounds the programmed wait, not wall-clock time: a throttled or descheduled process can wake much later. When the wait expires, the queue is marked blocked: later packets try once without waiting and are dropped and counted until the lock can be taken again. The other sink, ingest and `health.json` continue. Writers are woken through an `eventfd`, and shutdown is requested through an atomic flag, so neither needs the mutex.

Each `sinks.<name>.lock` object in health reports `blocked`, `timeouts`, `wait_max_us`, `wait_overrun_max_us` (time past the deadline, i.e. scheduling delay), `dropped_bytes` and `dropped_packets`. The drop totals are included in the sink's `dropped_bytes`, and any loss makes `continuity_ok=false`. While blocked, a sink is `Degraded`, and `Stalled` (not ready, if required) after 3.8 s; its other counters are the last values that could be read.

`gateway/tests/test_writer_lock.py` uses an image built with `ENABLE_TEST_HOOKS=1`, in which a writer stops itself while holding its mutex when `/output/fault-stop-file` or `/output/fault-stop-media` appears (with the `-inflight` suffix: after taking a block, without the mutex). `gateway/tests/Dockerfile.locktest` checks the deadline logic with a simulated clock. The release image contains no such code.

## Measurement boundaries

The 8 and 15 profiles use FFmpeg MPEG-TS `-muxrate`; measured transport bitrate includes stuffing and audio. `dev/probe_hls.py` checks the live playlist, downloads one complete segment, verifies H.264 and AAC with ffprobe, and decodes the segment with FFmpeg `-xerror`. That establishes video/audio decode for the sampled segment, not whole-session continuity. See [results](phase1a2-results.md) for executed and pending measurements.
