# Phase 1A.2.1 — acceptance remediation

Branch `fix/media-pipeline-acceptance`, based on `dev/zorin-linux-setup`
`dfe90dd6a81167255011654e414a59a600991504` (which contains Phase 1A.2 `ec8583823e7ed66052969ce17d749243e457a127`;
all Zorin changes are kept). It answers the [acceptance review](reviews/phase1a2-zorin-review-2026-12-13.md).

Status: **B1–B4, DEV-1 and DEV-2 are implemented and tested locally; independent confirmation is pending.** These fixes
were written by the same reviewer that found the problems, so the closure evidence is not independent. Phase 1A.3 has
not been started. No server, staging, production, GPU or Storage Box was used; nothing was deployed or merged.

## Findings

| Item | Change | Closure test |
| --- | --- | --- |
| B1 media writer lifecycle | Only the parent stores the child PID. Death is detected, reaped and reported (`Error`, `writer_failed`, `continuity_ok=false`); a required sink clears readiness; ingest and File Sink continue. Shutdown drains the queue and waits for the writer. | SIGKILL while Listening and Connected: reported in under 3 s, no zombie, file keeps growing. Killed parent leaves no live writer. |
| B2 publish loss | Publisher `srt_bistats` and `SRTO_SNDDATA`: sender drops, sent/lost/retransmitted totals, confirmed and incomplete closes, separate from queue drops and accepted bytes. | 2.0 and 2.8 s pauses give drops and `continuity_ok=false`, consistent with the HLS gaps. |
| B3 idle stall | Stall depends only on queued data without writer progress. | Both writers stopped, source gone, 15 s later both still `Stalled`, health check fails. |
| B4 test file capacity | Cap up to 16 GiB, `min_free_bytes` reserve, total budget preflight; reaching either or a full disk stops only the File Sink with a `stop_reason`. | 2.35 GB real write; limit, reserve and full-disk cases keep ingest and MediaMTX running. |
| DEV-1 host authorization | Explicit per-machine opt-in bound to machine identity and socket; refusal on staging/pilot hosts. Production wrapper unchanged. | `dev/test_local_docker.py`, plus the live positive and negative checks. |
| DEV-2 CI | Shell syntax and `dev/` tests; `pull_request` to `feature/local-media-pipeline`; acceptance tests also under ASan/UBSan. | [Workflow runs](https://github.com/Hitman2002/kliper-media-engine/actions/workflows/gateway-ci.yml) |

Test results: [evidence/phase1a2.1/test-results.md](evidence/phase1a2.1/test-results.md). Measurements:
[evidence/phase1a2.1/measurements.md](evidence/phase1a2.1/measurements.md).

## Behaviour changes to review

- A required File Sink that reaches its limit or runs out of space no longer stops the gateway (ADR-015). Other
  required file writer failures still do.
- A dead media writer is not restarted (ADR-016). Restarting it would fork a process that already runs libsrt threads.
  The operator restarts the gateway.
- Guarded dev scripts, including `down`, and local gateway tests now require the opt-in.
- The gateway reopens a fully acknowledged publish connection quietly if the peer closes it while idle.
- Two existing tests changed with ADR-015 (output limit and full disk).

## Open: a stopped writer can block ingest (found during this phase)

The main thread takes each queue mutex with a blocking lock. If a writer is stopped by `SIGSTOP` or a debugger while it
holds that mutex, ingest and `health.json` freeze until it resumes; `--check-health` fails on the stale heartbeat after
3 s. The design predates this phase. The idle-stall test failed once in this way (health at least 15 s old, about
300 ms into the connection); the mechanism is inferred from the code, and it did not recur in 18 repeats of the test,
1200 steady-state stop cycles or 160 stream-start rounds on the fixed and original builds. The test now stops the
writers again when health freezes. Blocking disk or network calls happen outside the lock. Removing the exposure needs a
bounded lock in the ingest thread for both sinks; that decision is open.

## Limits

- A publish ACK or an empty send buffer does not prove MediaMTX processed the data; receiver-side skips stay invisible.
- `pktSndDropTotal` is an event count in libsrt 1.5.3; use the dropped bytes.
- Ingest statistics of a closed source connection remain incomplete (`last_connection_stats_complete=false`).
- A source starting while MediaMTX is down can still publish up to one queue of stale data after reconnect.
- `health.json` shares a volume with the test file in the dev stack.
- MediaMTX memory grows with bitrate; the 768 MiB dev limit is too small for a 28 Mb/s burst (OOM, review C3).
- Real WSL was not run with the new guard; only mocks.

## Resource budget proposed for the ten-channel soak

Based on the three-minute calibration (8 Mb/s CBR per channel, internal bridge, no impairment).

| Component | CPU limit | RAM limit | Sum of RAM limits |
| --- | --- | --- | --- |
| 10 × gateway | 0.5 | 256 MiB | 2.5 GiB |
| 1 × MediaMTX | 2 | 4 GiB (1.8 × measured peak) | 4 GiB |
| 10 × sender, stream copy | 0.25 | 128 MiB | 1.25 GiB |
| Total | measured use ≈ 0.8 cores | | 7.75 GiB, about 10 GiB available |

Disk: a File Sink takes about 4.05 GB (3.8 GiB) per channel-hour at mux 9 Mb/s. Use `max_output_bytes` 8 GiB, a total
budget of 80 GiB and a 2 GiB reserve; require 150 GiB free if all HLS output is also stored (842 GiB free now).
Disable suspend for the run, keep sources out of the measured window's CPU by pre-encoding, sample MediaMTX anonymous
memory for the whole hour, and abort on any OOM kill, drop or incomplete close. The ten-channel harness itself belongs
to Phase 1A.3 and does not exist in the repository.

## Open: shared-server pilot policy

`AGENTS.md` and `CLAUDE.md` allow only the Compose project `kliper-engine-staging` under `/srv/kliper-engine-staging/`.
ADR-011 and `gateway/kliper-pilot-ctl.sh` use a separate project `kliper-engine-gateway-pilot` under
`/srv/kliper-engine-gateway-pilot`. This phase does not resolve the conflict or authorize any server deployment;
it belongs to Phase 1A.4, together with review findings R1–R3, N12, M1, R8 and the disk quota.
