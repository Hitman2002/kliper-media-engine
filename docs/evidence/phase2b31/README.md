# Phase 2B.3.1 · dokazi

| Fajl | Šta je |
|---|---|
| `repro.py` | ponavlja četiri nalaza revizije (D3, D4a, D4b, D5) i granicu završne poruke na bilo kom izvozu (`PYTHONPATH=. python3 -W ignore docs/evidence/phase2b31/repro.py`) |
| `repro-baseline-5df1335.log` | ishod na polaznom SHA `5df1335`: sva četiri nalaza se ponavljaju |
| `repro-fixed.log` | isti koraci na novom kodu |
| `baseline-new-tests.log` | novi `test_final_fixes.py` na `5df1335` (uvoz konstante preskočen) |
| `dvr-tests.log` | ceo DVR skup, 139/139 |
| `proxy-tests.log`, `proxy-compat-check.log`, `proxy-replay.json`, `proxy-restart-*.json` | Proxy 2C.2 (`1f53a48`) neizmenjen uz novi DVR |

Sve lokalno, bez mreže i GPU-a. Proxy skripte su iz paketa Phase-2C.2-DVR i izvornog izveštaja revizije; pokretane iz izvoza Git-a van repozitorijuma.
