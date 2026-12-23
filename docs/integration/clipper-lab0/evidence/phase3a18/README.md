# Phase 3A.1.8: dokazi pre i posle (L-3b, fail-closed Run.http)

"Pre" je sonda iz `3b6bd5b` (pregledani SHA), "posle" je sonda ove izmene. Sve samo na lokalnom fixture-u i izolovanom PostgreSQL 18.7 kontejneru. Stvarni Engine nije kontaktiran.

| Dokaz | Pre | Posle |
|---|---|---|
| `minimal.*.log` (originalna `minimal.py` iz LAB317: treći GET 401 zamenjen sa 403 i praznim telom) | FAIL, 20 zahteva, **17 posle greške** | FAIL, **3 zahteva, 0 posle** |
| `regression-before.txt` / `regression-after.txt` (ceo skup sa bazom, novi testovi) | 794 neuspela podslučaja | 91 od 91 prolazi |
| `lab315-wire.*.jsonl`, `lab315-app-real-http.*.log` (pet originalnih LAB315 reprodukcija i pravi FastAPI/Uvicorn) | zatvoreno (0 naknadnih) | zatvoreno (0 naknadnih), L-2 `tag` i dalje pada |
| `frozen-package2-suite.log` (`control_plane` iz `aed40df` + test i sonda ove izmene) | | 91 od 91 prolazi |
| Ceo skup (`../test-clipper-lab0a.log`) | | 91 test, matrica 40/40, E2E sa pravom aplikacijom |
| Sadržaj svih 15 tabela (`public`, `lifecycle`; broj redova i hash) posle svakog od tri slučaja nad pravim HTTP-om (prazno, 0xff, `{}` umesto 401) | | nepromenjen (`test_the_content_of_all_tables_is_known_and_unchanged_after_every_matrix_case`) |

Pre ove izmene `lab315-*` su već bili zatvoreni (L-3b prvi krug); ovde su ponovljeni da se potvrdi da ostaju zatvoreni.

Pregled izlaznih putanja `Run.http`: (1) kod nije očekivan → beleži se, sesija se zatvara, `Halt`; (2) kod očekivan, ima dokumentovano telo (`NEGATIVE_BODIES`) → provera tela, nevalidno → zatvara, `Halt`; (3) kod 200 očekivan → vraća pozivaocu, koji telo validira (`must_read`, preflight) i staje na nevalidnom; (4) očekivan kod bez dokumentovanog tela → zatvara, `Halt`; (5) izuzetak transporta → `Session` se zatvara. Jedina putanja koja vraća kontrolu pozivaocu bez dalje provere je (3).
