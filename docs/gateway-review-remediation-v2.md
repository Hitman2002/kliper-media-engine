# Phase 1A.1.2 review finding ledger

Status describes this branch's local evidence. **Resolved** means code and a relevant local test exist; it does not grant shared-server approval. **Mitigated** means only part of the finding is covered. **Planned** and **Blocked** remain open. The 23 earlier and 13 new findings from the independent review are listed below.

## Earlier 23 findings

| ID | Status | Evidence, remaining risk, next phase |
|---|---|---|
| C1 Concurrent handshake mixing | Resolved locally | Mutex reservation passed three synchronized pairs in the full local suite and the required 100 pairs under final-code ASan/UBSan. Final-commit CI remains a separate check. |
| H1 Busy loop / health writes | Resolved locally | Accepted sockets now block with 500 ms timeout; 60 s CPU samples are below the phase targets at measured 8, 10 and 15 Mbps. |
| H2 Health file thread race | Resolved | Main thread alone writes atomically renamed health JSON; callback state is mutex-protected. |
| H3 CIDR suffix permissiveness | Resolved | `/ 8`, `/+8`, `/08`, empty suffix rejected; `/0` requires `allow_public_cidr: true`. |
| H4 Caller transient failure | Mitigated | DNS/connect retries work. Missing secret still exits: an operator must restore the file; blind retry could hide a broken secret mount. Revisit when secret lifecycle exists in Phase 1B. |
| H5 Pilot/staging Compose collision | Resolved locally | Dedicated project and eight-action fixture test compare staging IDs, start times, restart counts and data. |
| M1 Docker bridge CIDR | Mitigated | Local peer `/32` accepted and not loopback; actual shared-server bridge IP must be measured before pilot in a later approved phase. |
| M2 Peer idle timeout / reconnect | Planned | `SRTO_PEERIDLETIMEO` is not explicitly configured. A dead peer may take the libsrt default interval to release; add a bounded option and disconnect test in Phase 1A.1.3. |
| M3 Stale health | Resolved | Three-second heartbeat check rejects stale state; 120-second Caller backoff test remains healthy. |
| M4 Output limit after restart | Resolved | Writer counts existing file size; the regression passed in the full local suite on this branch. |
| M5 Blocking disk I/O | Resolved for pilot distribution | Separate writer and bounded 1/4/8 MiB ring; overflow counts loss and keeps ingest up. True DVR needs a separate incomplete-session policy in Phase 1B. |
| M6 `volatile` shared state | Resolved | Callback ownership and counters use mutex; `stopping` is signal state read by main thread. |
| M7 Caller bind port zero | Resolved | Bind host is used with ephemeral local port; existing integration test retained. |
| M8 Integer/string/config validation | Resolved for reported cases | Integer range, NUL, unknown keys, mandatory absolute health path and CIDR forms validated by targeted tests. |
| M9 Incomplete statistics | Mitigated | Reject reason and output drop/discontinuity counters exist. Wrong passphrase rejection and SRT retransmission/drop counters are still absent; add in Phase 1A.1.3. |
| L1 JSON log escaping | Resolved | Jansson serialization retained. |
| L2 SRT reject reason codes | Planned | No `srt_setrejectreason`; callers receive generic failure. Add mapped codes and interoperability test in Phase 1A.1.3. |
| L3 Passphrase length/read | Resolved | Whole-file length and embedded NUL validation retained. |
| L4 libsrt stderr flood | Resolved | Critical-only libsrt log level retained. |
| L5 Reconnect jitter | Planned | Retry remains synchronized across workers; add bounded jitter in Phase 1B before ten-channel tests. |
| L6 Stale architecture text | Resolved | `docs/architecture.md` now describes native gateway process ownership instead of FFmpeg supervisor children. |
| L7 Image reproducibility | Mitigated | Pilot requires an approved registry RepoDigest and labels. CI build layer IDs can still differ across runs; candidate publishing and provenance verification are planned for Phase 1A.1.3 with approval. |
| Phase 0 H1 tautological ID tests | Planned | Old transport-only tests remain and must be retired or renamed when the Phase 0 suite is cleaned in Phase 1B. Gateway ID enforcement has separate real tests. |

## New 13 findings

| ID | Status | Evidence, remaining risk, next phase |
|---|---|---|
| N1 64 KiB pipe kills ingest | Resolved locally | Base failure reproduced; process-shared bounded ring added. 8, 10 and 15 Mbps 60 s profiles, plus 8 and 15 Mbps 10 min profiles, pass without drop. CI remains required. |
| N2 Busy receive / writer polling | Resolved locally | Explicit blocking accepted socket, 500 ms timeout, timed writer checks. 60 s cgroup CPU measured; baseline was 0.4916 cores at 0.354 Mbps under a 0.5 cap. |
| N3 Compose can build/pull | Resolved locally | No `build:` in pilot Compose; `up`/`recreate` use `--no-build --pull never`. Missing local image rejected before Compose. |
| N4 Mutable image tag | Mitigated | Allowed repository, full digest, local RepoDigest, labels and fixed approval file enforced. No registry candidate exists and no shared-server validation occurred; Phase 1A.1.3 approval gate. |
| N5 `down` leaves pilot running | Resolved locally | Removed inactive service profile; fixture asserts no pilot container after `down`. |
| N6 Wrapper root/environment/port | Mitigated | Fixed production root and Compose path, canonical non-symlink paths, owner/mode checks, local socket, clean Docker environment, loopback 11020–11029, project resource ownership. Local fixture mode is gated to Docker Desktop/CI. Shared-server validation remains Phase 1A.1.3. |
| N7 Idle writer death invisible | Resolved locally | `waitpid(WNOHANG)` in listener loop; forced writer kill while Listening yielded Error in under three seconds. |
| N8 Caller health during long backoff | Resolved locally | Health tick during backoff; 120-second test with 60-second retry passed. |
| N9 glibc `-Werror` | Resolved | Status write results checked; glibc ASan/UBSan Docker build with `-Werror` passed. |
| N10 Test config knobs in runtime | Resolved locally | Production-mode image rejects both knobs; a separately labeled test-hook image runs the deterministic partial-write test. Pilot wrapper rejects hook-enabled images. |
| N11 Aggregated reject log | Planned | Per-interval count/reason still needed; a flood may obscure individual failures. Add in Phase 1A.1.3. |
| N12 Parent path symlinks | Planned | Pilot wrapper rejects symlink mount roots; gateway file open still protects only final component. Restrict output traversal with `openat2` or component-wise `openat` in Phase 1A.1.3 before server use. |
| N13 Ineffective RELEASING state | Resolved | Dead enum transition removed. |

The gateway is **not approved for a shared-server pilot** by this ledger. A new independent review must verify the pending high-rate results, CI, N4/N6 server admission design, and remaining path/config risks.
