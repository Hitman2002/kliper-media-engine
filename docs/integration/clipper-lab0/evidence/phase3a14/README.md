# Phase 3A.1.4: dokazi pre i posle

Originalne nezavisne reprodukcije iz izveštaja revizije (`LAB28`) pokrenute **nepromenjene** nad starim (`2a9c94a`) i novim kodom, i ciljani regresioni testovi. Skripte revizije koriste nasumične lokalne portove, pa se stvarni transport u njima zamenjuje `fixture_call` (isti kod, isto izolovano testno okruženje); stvarni `http_call` je zasebno ispitan (`constructor.after.log`, test na tačnom `127.0.0.1:18181`).

| Dokaz | Pre (`2a9c94a`) | Posle |
|---|---|---|
| `independent.*.jsonl`: 13 kvarova u monitoringu, 6 u jednokratnom runu, 4 scenarija | `bad_date`, `empty_ready`, `duplicate` prolaze; u runu `etag` i `final_invalid` prolaze, 10 i više naknadnih zahteva posle kvara | svi kvarovi padaju, **0 naknadnih zahteva** u oba režima; 4 scenarija izvršena (592 zahteva) |
| `http-stop.*.log`: 4 prekida na stvarnom HTTP-u | `bad_timestamp` prolazi (10 naknadnih zahteva) | sva četiri 0 naknadnih zahteva, nevalidan datum prekida |
| `simulator-review*.log` | stara očekivanja | skripta sa aktivnim assert-ima staje na starom očekivanju (STALE i nevalidan status se više ne mešaju); `-O` prikazuje nova ponašanja |
| `transport-redirect.*.log` | originalni 3A.1.2 kod: preusmerenje praćeno, token stigao na drugi server; 2a9c94a i novi: 302 vraćen, drugi server **nije kontaktiran** | isto |
| `constructor.after.log` | `127.0.0.1:18282`, `127.0.0.2:18181`, `localhost`, `[::1]` prihvaćeni | samo `http://127.0.0.1:18181` prihvaćen |
| `http-fixture.*.log` (pravi FastAPI pod Uvicorn-om, dva kanala) | završni ETag ignorisan | završni ETag stroga provera (u skripti je „drugi“ GET neautorizovani 401, pa je isti slučaj sa autorizovanim GET-om u testu `test_a_changed_final_etag_over_real_http_fails_the_run_and_the_monitoring`) |
| `regression-tests-before.txt` / `-after.txt` | 50 od 66 testova pada | 66 od 66 prolazi |

Napomene: u `independent.after.jsonl` slučaj `stale` (15,001 s uz `reliable=true`) više ne prekida nego se broji kao STALE (ugovor [03, 6](../../03-api-ugovor.md)). Zapisi ne sadrže tokene; svi tokeni u skriptama su sintetički.
