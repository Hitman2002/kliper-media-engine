# Phase 3A.1.10: dokazi pre i posle (trajno zatvaranje sesije)

"Pre" je sonda iz `4dcaf40` (pregledani SHA), "posle" je sonda ove izmene. Samo lokalni fixture i izolovani PostgreSQL 18.7 kontejner; stvarni Engine nije kontaktiran.

| Dokaz | Pre | Posle |
|---|---|---|
| `explicit-http.*.jsonl` (originalna `explicit_http.py` iz LAB319, pravi `http_call`, pet grešaka) | prazan live, prazan ready, loš ETag, nevalidna telemetrija: `closed=false`, **1** eksplicitni GET stigao do servera; 403 (LAB317): `closed=true`, 0 | svih pet: `closed=true`, **0** dodatnih, 0 automatskih |
| `regression-before.txt` / `regression-after.txt` (ceo skup sa bazom, novi testovi; sesija se ne zatvara ručno) | 92 FAIL i 332 ERROR podslučaja (stari `poll()` nema ni `result.session`) | 95 od 95 prolazi |
| `lab317-minimal.after.log`, `lab315-wire.after.jsonl` | | LAB317: 3 zahteva, 0 posle; LAB315: 33 slučaja, 0 lažnih prolaza, 0 naknadnih |
| `frozen-package2-suite.log` (`control_plane` iz `aed40df` + test i sonda ove izmene) | | 95 od 95 prolazi |
| Ceo skup (`../test-clipper-lab0a.log`) | | 95 testova, matrica 40/40, E2E sa pravom aplikacijom |
| Sadržaj svih 15 tabela posle svakog neuspeha nad pravim HTTP-om (9 slučajeva run i poll) | | nepromenjen |

Zatvaranje je na jednom mestu: `run()` i `poll()` zatvaraju sesiju pri povratku kad `ok` nije tačno, i na neočekivanu grešku. Matrica `test_l3c_every_failed_execution_leaves_a_closed_session_in_run_and_poll` menja svaki odgovor (200 sa devet tela, devet kodova) na svakoj poziciji u live, fixture i poll režimu, pa proverava `closed`, `Halt` i da eksplicitan zahtev ne stiže do transporta.
