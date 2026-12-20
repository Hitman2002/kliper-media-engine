# Phase 2B.3.3 — dokazi

Svi lokalno, CPU, loopback; bez VM-a, staging-a, radnog servera ili produkcionog adaptera.

- `conflict-fixed.log` — originalna reprodukcija revizije (`p232/conflict.py`) na novom kodu: `rejected`, `rejected`, `Conflict generation_already_finished`, posle ponovnog otvaranja `rejected` (na `4b6050a`: `mixed`).
- `dvr-tests.log` — ceo DVR skup, 171 test.
- `proxy-tests.log` — `proxy.test_proxy` + `proxy.test_v2`.
- `shared-loss-probe-fixed.log` — `python -m proxy.dvr_loss_probe` (prazan izlaz, izlazni kod 0).
- `p232-probes.log` — `replay`, `restart`, `no_flush`, `bridge` iz paketa revizije.

Reprodukcija novih testova na starom kodu: `git stash -- dvr/proxy_store.py && python -m unittest dvr.tests.test_phase233`.
