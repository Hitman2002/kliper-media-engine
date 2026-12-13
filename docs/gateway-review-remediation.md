# Phase 1A.1.1 — gateway review remediation

## Scope and status

This branch starts at `34946d0c41f606d8ba6c9fa112a9f7b0688fab22`. It changes only the native gateway, its local pilot Compose definition, tests, and documentation. No shared server or production deployment was attempted.

| Finding | Remediation | Status |
|---|---|---|
| Concurrent Listener handshakes could claim the same channel | Mutex protected reservation in the libsrt callback; main accept loop checks the reserved socket; failed reservations expire. | Implemented; 100 synchronized local attempts passed. |
| Pilot control could target the staging project | Dedicated `kliper-engine-gateway-pilot` project, bind root and fixed action wrapper. | Implemented; local fixture test passed. Root Docker access remains privileged. |
| Callback and main loop shared mutable state | Ownership, counters and reject reason use mutex; only main loop writes health/log. | Implemented; three ASan/UBSan integration tests passed. TSan blocked by local runtime mapping error. |
| Slow or failed output could consume memory, lose bytes or reset byte limit | Separate writer process, bounded nonblocking pipe, explicit failure, existing file size counted on start. | Implemented; local tests passed. |
| Health could remain green after main loop stopped | One second health publishing and three second heartbeat check. | Implemented; local test passed. |
| Weak configuration range and string validation | Explicit integer ranges and NUL/string length validation before cast or use. | Implemented; local test passed. |
| Alpine build failure in review environment | Build from pinned Alpine base and package versions, with `-pthread`. | Local Docker Desktop build passed; CI verification pending. |
| Aborted handshake and quick disconnect could leave a stale owner | Expire failed reservations and verify a subsequent valid Caller after repeated aborted and immediate disconnect attempts. | Local targeted test passed; CI verification pending. |

## Boundaries

The test sink is still a pilot MPEG-TS file, not DVR or distribution. A byte cap on that file does not replace a filesystem quota. The pilot wrapper prevents accidental Compose targeting but does not confine a root operator. Pilot image deployment, host UDP exposure, and server tests require a new review and separate authorization.
