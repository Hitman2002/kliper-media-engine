# Phase 1A.2.2: closing independent review findings R01–R05

Base `f49dda925e2e1a7bba92a68d24906d68abbb6f7a`, branch `fix/media-pipeline-acceptance`. Review: [independent review of Phase 1A.2.1](reviews/phase1a2.1-independent-review-2026-12-14.md) (decision CHANGES REQUIRED). Evidence: [tests](evidence/phase1a2.2/test-results.md), [measurements](evidence/phase1a2.2/measurements.md).

The fixes were written and checked by one agent; they are not independently reviewed.

| Finding | Reproduced on base | Result | Regression test |
| --- | --- | --- | --- |
| R01 lock deadline | 83 ms (simulated), 97 ms at 0.06 CPU | Fixed for the programmed wait; scheduling delay remains | `lock_deadline_test.c`, `test_writer_lock` |
| R02 live byte accounting | 783,176 and 1,361,496 B missing | Fixed | `test_remediation.AccountingTest` |
| R03 disk reserve | 7,140 KiB free with 10 MiB reserve, `Healthy` | Fixed for own writes; not a quota | `test_remediation.DiskReserveTest` |
| R04 stop without opt-in | by inspection: guard ran before every action | Fixed; WSL not verified | `dev/test_local_docker.py`, `test_safe_stop` |
| R05 CI endpoint check | by inspection: `GITHUB_ACTIONS` skipped the guard | Fixed | `dev/test_local_docker.py` |

## R01

An absolute monotonic deadline replaces "at least 20 attempts and 20 ms". No sleep starts after it; one nonblocking try follows each wake-up, so a mutex released during a late wake-up is still taken. Both queues share 20 ms per ingest step, with a 2 ms floor for the second (nominal maximum 22 ms instead of 40 ms). Robust recovery is unchanged and there is no busy loop. Health adds `lock.wait_overrun_max_us`. ADR-018 now states that the bound covers what the program asks for, not wall-clock time.

Remaining: a frozen or descheduled process can wake tens of milliseconds late. Without the old minimum attempts, a writer that is itself throttled while holding the mutex is given up on sooner, so loss under severe throttling is possible; it is counted. None occurred in the 8 and 15 Mb/s runs at 0.5 CPU.

## R02

Each sink now tracks `in_flight_bytes` and `unknown_bytes`, and health reports `unobserved_bytes`, so that every received byte is in exactly one category in every snapshot (formula in [local pipeline](local-media-pipeline.md#byte-accounting)). When a writer is reaped, what is missing from the offered total is counted once, from the difference; shutdown repeats the same step, which finds nothing. The File writer checks limit and space before taking a block from the queue.

Remaining: reaping is polled about every 0.5 s. `unknown` is deliberately not resolved from the file size. SRT acceptance is not MediaMTX delivery. A live writer stopped for good (for example by `SIGSTOP`) keeps its data as queued, not dropped.

## R03

The File writer checks `fstatvfs` of the output file before every block, rounded up to filesystem blocks. New `stop_reason` `output_reserve`; `output_no_space` now means the block does not fit at all. Status is `Error`, a required File Sink still does not stop ingest, and health reports `min_free_bytes` and `filesystem_free_bytes`. The dev preflight now checks free space per filesystem and keeps the total budget.

Remaining: check and write are not atomic. Concurrent gateways can each overshoot by about one block; other processes are unlimited. `health.json` and metadata also use space. **A hard filesystem quota stays mandatory for a server deployment.**

## R04

`kliper-dev.sh down` and the new `stop` run `dev/local_docker.py`, before the opt-in check and without reading the Compose file. They require the local socket and no server resources, prove ownership of every labelled container and network (service, working directory, config path, name, no foreign attachment), refuse as a whole otherwise, and act by ID. No build, pull, create, start, restart or volume operation exists on this path. The production wrapper is unchanged.

Checked with a simulated daemon (missing, damaged and revoked opt-in), with real fixture containers under a throwaway project name, and by a read-only ownership proof of the running dev stack.

Remaining: a stack started from another checkout path is refused. Labels prove origin against mistakes, not against someone who controls the daemon.

## R05

Every test entry point (`test_gateway.setUpModule`, which the other integration modules use, `broadcast_probe.py`, `test_pilot_isolation.py`) calls `require_test_host()`: endpoint and server checks always, the per-machine opt-in unless `GITHUB_ACTIONS=true`. It then pins `DOCKER_HOST` to the local socket; only exactly that value is accepted. Negative tests run the real entry points with CI variables, a `tcp://` endpoint and a recording stand-in for `docker`, which is never called.

`gateway/kliper-pilot-ctl.sh` (unchanged) uses `GITHUB_ACTIONS` only to allow fixture mode; it already rejects `DOCKER_HOST`, `DOCKER_CONTEXT` and `DOCKER_CONFIG` and pins the socket.

## Scope

Read at `b0df942764e1d97639aa12d79df0eb6928b1bbef`: the Media Engine does not implement clipping, cutting, editing or clip export. That documentation branch is not integrated. No Phase 1A.3 work, no merge, no deployment, no server access, no GPU or Storage Box.

## Open, outside R01–R05

- TSan warnings.
- Mutex initialisation and `pthread_mutex_consistent` results are unchecked, and `ENOTRECOVERABLE` exits the process (review, static risk).
- Shared-server pilot blockers, including the ADR-011 project-name conflict with `AGENTS.md`.
- MediaMTX memory at bursts, `health.json` on the recording volume, incomplete final SRT counters.
