# Phase 1B.2.11 · uzrok povremenog pada `test_authority_refuses_the_start_stage_of_a_recover`

## Nalaz

Na `b615c29` (merge PR #14) Channel Manager CI povremeno pada u `test_lab_recovery`, najčešće u `test_authority_refuses_the_start_stage_of_a_recover`, a ponekad u `test_default_worker_still_recovers_once_per_exit` ili `test_explicit_start_after_a_refused_recover_is_still_possible`. `control_plane/` je između `a188032` i `b615c29` bajt-identičan: Proxy modul (PR #14) nije uzrok. T-1 (PR #18) takođe nije uzrok: izmena je bez uticaja na vreme, a pad se ponavlja i sa njom i bez nje.

**Uzrok je izvršni kod, ne test i ne vremenski budžet:** svaki upit authority sesije PostgreSQL kompajlira LLVM-om (JIT). Dok autovacuum nije analizirao tabele `lifecycle`, planer koristi podrazumevane procene (npr. 1540 redova za praznu tabelu), cena `lifecycle.authority_state` je oko 243 800, iznad `jit_above_cost` (100 000), pa se kompajlira 102 funkcije: 37 do 43 ms po upitu, iako sam upit traje manje od milisekunde. Jedna razmena troši 2 do 3 takva upita (`state`, `pulse`, `certify`), pa Stop potvrda traje 70 do 107 ms prema nepromenjenom limitu od 100 ms, a `statement_timeout` od 80 ms je još bliži. Kasan odgovor je po dizajnu bez ovlašćenja (`Unavailable`), pa je ponašanje bezbedno, ali nepotrebno nepouzdano. Prozor traje dok se statistika ne napravi (nekoliko sekundi), zato pet pokušaja u razmaku od 0,2 s ne pomaže.

## Dokazi

| Merenje | Rezultat |
|---|---|
| Izolovan test, 25 puta, `b615c29` i `a188032`, lokalno | uvek prolazi, razmena 3 do 9 ms |
| CI, 39 pokretanja dijagnostičke grane (samo merenja, bez izmene ponašanja) | 14 padova, svi u `test_lab_recovery` (8 puta `test_authority_refuses_the_start_stage_of_a_recover`, 5 puta `test_default_worker_still_recovers_once_per_exit`, jednom `test_explicit_start_after_a_refused_recover_is_still_possible`); u neuspešnim pokretanjima 31 do 69 ms po pozivu `state`/`pulse`/`certify`, u uspešnim 2 do 8 ms |
| Sonda procesa (5 ms spavanje), sonda čitanja, trajnog i asinhronog commit-a, `pg_locks` | bez zastoja: nije CPU, disk, fsync ni zaključavanje |
| `authority_state` iz druge sesije, istovremeno | isto 24 do 66 ms: sporost je u samoj funkciji |
| `auto_explain` iz CI baze | `JIT: Functions: 102, Timing: ... Emission 32 do 36 ms, Total 37 do 43 ms`; `Seq Scan on observer_session rows=1540` (podrazumevana procena neanalizirane tabele) |
| Lokalno, server traži JIT za svaki upit (`jit_above_cost=0`) | razmena 50 do 63 ms (kao u CI); sa `jit=off` 3 do 9 ms |

## Ispravka

`Ledger._adopt` (`control_plane/slot_authority.py`) uz `statement_timeout='80ms'` postavlja `SET jit=off` na sesiji authority-ja. Važi i za svaku ponovnu vezu. Limit od 100 ms, `statement_timeout` od 80 ms, ponavljanja i sve provere ostaju nepromenjeni; ne dodaje se nijedan retry. Ništa se ne menja u bazi (bez migracije) i ne dira se `lab_service.py`.

Test: `control_plane/tests/test_authority_session.py` (4 testa; bez ispravke 3 padaju). Njima se proverava da je limit 0,1 s i `80ms`, da sesija nema JIT, da ga ne dobija ni kad server traži JIT za svaki upit, i da ponovo uspostavljena sesija nema JIT.

## Posledica za drugi upgrade paket (PR #19)

Ispravka menja `slot_authority.py`, jednu od tri datoteke koje paket menja. Posle spajanja ove ispravke PR #19 treba da se uskladi sa osnovom i paket da se ponovo izgradi (novi `SOURCE_SHA`, `PACKAGE_SHA256`, nova stara/nova suma za `slot_authority.py`). Do tada paket iz PR #19 ne nosi ovu ispravku. Nije izvršeno: gradnja novog paketa, ISO, primena na VM.
