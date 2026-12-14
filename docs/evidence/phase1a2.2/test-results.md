# Phase 1A.2.2 local test results

Zorin OS 18.1, native Docker Engine 29.1.3, 14.12.2026. Images built under `kliper-r22*` tags from the working tree; no existing tag was overwritten. Every integration test uses its own internal network and temporary paths. The running `kliper-engine-dev` stack was not restarted or stopped.

| Set | Image | Result |
| --- | --- | --- |
| `python3 -m unittest discover -s dev` | none (daemon simulated) | 34/34 |
| `lock_deadline_test.c` (simulated clock) | Alpine build | passed |
| `test_acceptance` | release | 11/11 |
| `test_broadcast` (8 Mb/s, 60 s, decode) | release | 1/1 |
| `test_gateway` | release | 22 passed, hook-only case skipped |
| `test_remediation`, `test_safe_stop`, `test_writer_lock` | release | 18 run, 9 hook-only cases skipped, rest passed |
| `test_writer_lock`, `test_remediation` | release with test hooks | 16/16 |
| `test_partial_disk_writes_preserve_media` | release with test hooks | 1/1 |
| `test_writer_lock`, `test_remediation` | ASan/UBSan with test hooks | 16/16, no sanitizer report |
| `test_gateway`, `test_acceptance`, `test_remediation` | ASan/UBSan | 43 run, 2 hook-only skipped, no sanitizer report |
| `test_pilot_isolation` | release | **not executed locally**: refuses native Docker by design; CI runs it |

## Attempts that did not pass, and why

1. `test_two_writers_sharing_a_filesystem_keep_the_reserve`, first run: the test required health samples from the second sender after it had already finished. Test corrected; no gateway change.
2. After the R01 change the `lock` object in health had `blocked` and `wait_overrun_max_us` swapped in `json_pack`. Existing tests passed because 0/1 is truthy. Found by reading the reproduction output, fixed, and `test_writer_lock` now asserts that `blocked` is a boolean and checks the programmed part of the wait.
3. One full `gateway/tests` discovery on the release image was cut by my 590 s tool timeout in `test_remediation`; it left one test container and network, which I removed. The remaining modules were then run separately, so no single local run covers the whole directory.
4. The first run of the partial-write case used a wrong test name and executed nothing; rerun with the right name.

No test is retried automatically.

## Not run

- TSan. The earlier TSan warnings (libsrt access stacks, lock-order) remain an open finding; nothing here closes it.
- Codex `large.py` (2.4 GB write). The sparse-prefill 2 GiB test ran in `test_acceptance`.
- WSL: safe stop is not verified there.
