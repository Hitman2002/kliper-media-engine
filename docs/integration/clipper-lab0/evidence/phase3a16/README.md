# Phase 3A.1.6: dokazi pre i posle (L-3a, L-3b)

"Pre" je sonda iz `fe0c87a` (pregledani SHA), "posle" je sonda ove izmene. Nezavisne skripte revizije (`wire.py`, `app_check.py`) pokrenute su **nepromenjene**; `wire.py` i `app_check.py` koriste stvarni `http_call` na `127.0.0.1:18181`, samo sa lokalnim fixture serverom odnosno lokalnom aplikacijom. Stvarni Engine nije kontaktiran.

| Dokaz | Pre | Posle |
|---|---|---|
| `wire-http.*.jsonl`: `available=0` u runu / u monitoringu | PASS, 12 / 7 naknadnih zahteva | FAIL, **0** naknadnih |
| prazno telo 401 / 404 / 422 u runu | PASS, 17 / 8 / 5 naknadnih | FAIL, **0** naknadnih |
| `app-real-http.*.log`: ista pet slučaja na pravoj FastAPI aplikaciji pod Uvicorn-om (telo odgovora se menja posle odgovora aplikacije) | `zero`, `401`, `404`, `422` prolaze; `zero` u monitoringu prolazi | svih pet pada, 0 naknadnih zahteva; `tag` (L-2) i dalje pada; `normal` prolazi (20 i 14 zahteva); stanje baze nepromenjeno |
| `regression-tests-before.txt` / `-after.txt` (testovi bez baze, nova 3A.1.6 regresija) | 34 neuspeha (od 74) | 74 od 74 prolazi |
| `frozen-package2-suite.log`: `control_plane` iz zamrznutog paketa 2 `aed40df` + test i sonda ove izmene | | 85 od 85 prolazi |

Celokupni lokalni skup (`../test-clipper-lab0a.log`): 85 testova, matrica 40/40, E2E nad pravom aplikacijom i PostgreSQL 18.7 fixture-om (uključujući test na tačnom `127.0.0.1:18181`).

"Pre" za regresione testove koristi staru sondu uz dva reda (`strict_equal` kao običan `==` i tabela tela) da bi se testovi uopšte učitali, pa padaju zbog ponašanja, a ne zbog nedostajućeg imena.
