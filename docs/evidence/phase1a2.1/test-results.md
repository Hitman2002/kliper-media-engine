# Phase 1A.2.1 test results (13–14 December 2026, local Zorin, native Docker Engine)

## After B5 (writer lock isolation)

No test is retried. Release, test-hook, ASan/UBSan and TSan images were built from the committed gateway sources.

| Run | Result |
| --- | --- |
| Full gateway discovery, release image, 45 cases | 35 passed, 9 skipped (8 lock cases and partial writes need hooks), 1 failed: `test_pilot_isolation` refuses native Docker by design (not executed) |
| `test_writer_lock`, test-hook release image | 8/8 |
| Partial disk writes, test-hook image | passed |
| ASan/UBSan and TSan, `test_gateway` + `test_acceptance`, images without hooks | each 34 passed, 1 skipped; no ASan/UBSan report |
| `test_writer_lock` under ASan/UBSan and TSan, hook images | 8/8 in each |
| `dev/` guard and budget unit tests | 21/21 |

A first sanitizer run used hook images for every module. In both ASan and TSan it had 2 failures: the two tests that
assert an image has no hooks (`test_invalid_config` with `test_output_delay_ms`, and
`test_release_image_has_no_fault_injection`). They were then run on images without hooks, as CI does.

TSan after B5: 67 warnings (42 data race, 25 lock-order inversion) in the run without hooks, and 97 (63 and 34) in the
hook run. No conflicting access or lock acquisition is in gateway code.

## Before B5 (commit `9307a9f`)

Release, ASan/UBSan and TSan images were built from the committed gateway sources. After the full runs only
`gateway/tests/test_acceptance.py` changed (the retry in the idle-stall test) and documentation.

| Run | Result |
| --- | --- |
| Full gateway discovery, release image, 36 cases | 33 passed, 1 skipped, 2 failed: `test_pilot_isolation` refuses native Docker by design (not executed); the idle-stall test failed once, see below |
| Acceptance tests after the retry change, release and ASan/UBSan images | 10/10 and 10/10 |
| Partial disk writes, test-hook image (the skipped case) | passed |
| ASan/UBSan, `test_gateway` + `test_acceptance` | 33 passed, 1 skipped, no sanitizer report |
| TSan, `test_gateway` + `test_acceptance` | 33 passed, 1 skipped, 60 warnings (below) |
| `dev/` guard and budget unit tests | 21/21 |
| Shell syntax (`bash -n`, `sh -n`) | passed |
| Live guard on this machine: refused without opt-in; accepted after `authorize` | passed; the temporary opt-in was revoked afterwards |
| The new acceptance tests against the original gateway (`dfe90dd`) | 9 of 10 fail (the parent-death test passes, as that behaviour was already correct). Two of them, and parts of others, fail only because the new health fields are absent |

## The one failed release run

`test_stall_persists_after_source_is_lost` passed about 25 other times. In the failed run `health.json` had stopped
updating. See "a stopped writer can block ingest" in the [results](../../phase1a2.1-results.md).

Two earlier failures of `test_output_limit_survives_restart` were a race in the test (health read before the writer exit
was published). The test now waits up to 3 s; it then passed 5/5 on release and 5/5 on ASan.

## ThreadSanitizer: libsrt warnings, recorded separately

36 data-race and 24 lock-order-inversion warnings. In every one, the conflicting accesses or lock acquisitions are
inside `libsrt.so.1.5` (Ubuntu 1.5.3); gateway frames appear only where an object or thread was created. TSan cannot
check the queues shared between processes. These are not claimed to be benign, only not located in gateway code.

To start TSan on this kernel the temporary test containers used `seccomp=unconfined` with `setarch -R`, ran as the local
UID, on internal networks. No Compose file, daemon or kernel setting was changed. Sanitizer containers had 1 GiB and one
CPU instead of 256 MiB and 0.5; the runner that applies these settings is a local wrapper, not part of the repository.
CI runs the targeted and acceptance tests under ASan/UBSan, not TSan.
