# Phase 2B.3 · dokazi

| Fajl | Šta je |
|---|---|
| `baseline-failures.log` | novi regresioni testovi (`dvr/tests/test_reliability.py`) pokrenuti na osnovi `6aed0c8` |
| `baseline-measurements.txt` | zatečene mere: tap bez granice, `submit` 300 ms, naplata 5.096 B |
| `dvr-tests.log` | ceo DVR skup na novom kodu (90/90) |
| `reliability-probe.json` | merenje najdužeg `submit`, vrha `Budget`-a, bafera pre FPS-a, RSS (`dev/dvr_reliability_probe.py`) |
| `proxy-compat-check.log` | provera šeme i fixtures Proxy 2C.2 (`1f53a48`) protiv novog DVR-a |
| `proxy-restart-*.json`, `proxy-replay.json` | Proxy `restart.py` (sa i bez `flush_tap` na strani pozivaoca) i `replay.py` |
| `gateway-dvr-sink.log`, `gateway-scenario.json`, `proxy-kill-stall.log` | pravi gateway i SRT: sink testovi, scenario, Proxy `SIGKILL`/`SIGSTOP` |

Proxy skripte (`restart.py`, `replay.py`) su iz paketa Phase-2C.2-DVR (`evidence/`), `no_flush.py` je iz izvornog izveštaja revizije. Pokretane su iz izvoza Git-a (`1f53a48` Proxy + ovaj DVR) u radnom direktorijumu van repozitorijuma. Sve lokalno, loopback, CPU.
