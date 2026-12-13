# Redacted local test evidence

All tests ran on WSL Ubuntu 24.04 against Docker Desktop `desktop-linux`. Test networks and media were disposable. Output below contains only test names, counts, durations, and outcomes.

```text
100 synchronized A/B handshake attempts:
Ran 1 test in 419.268s — OK

Pilot project isolation fixture:
Ran 1 test in 34.628s — OK
8 pilot operations preserved staging fixture IDs, StartedAt, RestartCount and persistent data.

Gateway plus pilot final suite (race reduced to 3 repetitions):
Ran 15 tests in 159.165s — OK

Aborted handshake and rapid disconnect recovery:
Ran 1 test in 25.182s — OK

ASan/UBSan gateway, 3 selected integration tests:
Ran 3 tests in 48.976s — OK

TSan gateway startup:
exit 66 — FATAL: ThreadSanitizer: unexpected memory mapping

First GitHub Actions run, commit 22d062e681872548b7b9c93bf1cfc0540137d26c:
15/16 integration tests passed. The abort/disconnect test asserted health.received_bytes
before the next one-second health publication; output media had already arrived.
The test assertion now waits for the health publication; the following run verified it.

GitHub Actions run #10, commit 92277fefd254dfd089fc5c5c12b3c2cb761ac4c1:
Ran 16 tests in 268.964s — OK
100 synchronized handshake pairs — OK
8 pilot operations preserved the staging fixture — OK
```

The local candidate gateway was built from `gateway/Dockerfile`; the instrumented image from `gateway/tests/Dockerfile.sanitizer`. These observations do not establish a shared-server result.
