# Phase 2B.3.2 · dokazi

| Fajl | Šta je |
|---|---|
| `repro.py` | ponavlja B1, B2, B3 po probama revizije (`PYTHONPATH=. python3 -W ignore docs/evidence/phase2b32/repro.py`) |
| `repro-baseline-b9cb441.log`, `repro-fixed.log` | ishod na polaznom SHA i na novom kodu |
| `shared-loss-probe-*.log` | `proxy/dvr_loss_probe.py` (zajednički test iz PR #14): pada na `b9cb441`, prolazi |
| `dvr-tests.log` | ceo DVR skup, 163/163 |
| `proxy-tests.log`, `proxy-replay.log`, `proxy-restart.log`, `proxy-no_flush.log`, `proxy-bridge.log` | Proxy testovi i probe iz paketa revizije na novom kodu |

Sve lokalno, bez mreže i GPU-a. Probe `replay.py`, `restart.py`, `no_flush.py` i `bridge.py` su iz paketa nezavisne revizije; pokretane iz izvoza Git-a van repozitorijuma.
