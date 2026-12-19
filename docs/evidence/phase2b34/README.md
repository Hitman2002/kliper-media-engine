# Phase 2B.3.4 — dokazi

Lokalno, CPU, loopback.

- `repro.py` — pokreće se iz korena checkout-a (`PYTHONPATH=. python repro.py`): `[[0,2,"rejected"],[1,3,"conflict"]]`, pa `[[0,2,"rejected"],[1,3,"ack_timeout"]]`, COMPLETED i FAILED, ista i ponovo otvorena baza.
- `repro-baseline-9d78bca.log` — prihvaćeno (greška); `repro-fixed.log` — `Conflict generation_already_finished`.
- `dvr-tests.log` (175), `proxy-tests.log`, `shared-loss-probe-fixed.log`, `conflict.log` (`p232/conflict.py` revizije).
