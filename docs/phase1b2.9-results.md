# Phase 1B.2.9 · laboratorijski profil bez automatskog recovery-ja

Osnova: `9ca799a` (PR #13 spojen u `feature/local-media-pipeline`). Zaseban draft PR, nije deo PR-a #13. Izmenjeni su `control_plane/worker.py`, `slot_authority.py` i `lab_service.py` (i testovi). VM nije pokretan, ISO nije pravljen, REST Start nije poslat, ništa nije spojeno.

## Problem

Posle uspešnog Start-a izlaz gateway procesa sa sačuvanim identitetom pokretao je `Worker._monitor` → `begin_recovery` → posao `recover` → drugi Start (nova invokacija, generacija 2). `Restart=no` to ne pokriva, jer ne pokreće systemd nego worker. Za prvi kontrolisani lab Start potreban je tehnički dokaz da se to ne može desiti.

## Pravilo

Politika je **konstanta u kodu** `lab_service.AUTO_RECOVERY = False`, koju koristi samo lab. Nema promenljive okruženja, reda u bazi ni migracije koji bi se izgubili ili pogrešno postavili. Ista je posle svakog restarta servisa. Podrazumevane vrednosti (`True`) ostavljaju sve druge profile kakvi su bili.

| Brana | Gde | Šta radi sa `False` |
|---|---|---|
| 1. Nema zakazivanja | `Worker._monitor` | Izlaz se i dalje opaža i upisuje (`exited` ostaje vidljiv), ali `begin_recovery` se ne zove. Zakup ostaje do odobrenog Stop-a. |
| 2. Nema izvršavanja | `Worker._execute` | Već zakazan `recover` se preuzima samo da bi se završio kao `failed`: bez evidence poziva, čitanja snapshot-a, `prepare_launch`, rušenja prethodne generacije i Start-a. |
| 3. Nezavisna brana | `Authority.check`, faza `start` | `action='recover'` se odbija. Broker ne može pokrenuti gateway za recover ni uz grešku worker-a. Obični `start` i `restart` prolaze. |

Posle odbijenog recover-a namera i generacija pokazuju na novu (neuspelu) generaciju, a zakup na staru. To je namerno i proveren je: Stop ostaje moguć i oslobađa zakup (`test_queued_recover_*`).

## Šta ostaje

- Novi ručni REST Start ostaje procedurno ograničen (markeri, jedna odluka vlasnika). Ovo sprečava samo **automatski** drugi Start.
- Ne rešava [B2-LAB-1](risk-b2-lab-1.md), PR11-GW-1 ni N-1. Produkcioni profil nije promenjen.

## Provere (izvršene)

`control_plane/tests/test_lab_recovery.py`, 12 testova, pravi PostgreSQL i žičani protokol, sistemski menadžer je dvojnik:

| Zahtev | Test |
|---|---|
| Izlaz posle `listening` ne izaziva drugi Start, više prolaza i protekao rok | `test_exit_after_listening_never_starts_again`, `test_no_second_start_after_exit_with_any_status_or_a_clean_exit` |
| Isto posle restarta supervisor-a i brokera (novi objekti, ista baza i diskovi) | `test_no_second_start_after_supervisor_and_broker_restarts`, `test_restart_with_a_live_gateway_adopts_and_never_starts` |
| Već zakazan `recover` se odbija bez Start-a, a Stop oslobađa zakup | `test_queued_recover_is_refused_without_a_start_and_stop_releases_it` |
| Isto posle restarta supervisor-a | `test_queued_recover_after_restart_is_refused_and_stop_releases_it` |
| Izričit Start posle odbijenog recover-a i dalje radi | `test_explicit_start_after_a_refused_recover_is_still_possible` |
| Authority odbija fazu `start` za recover, a isti red sa podrazumevanom politikom prolazi | `test_authority_refuses_the_start_stage_of_a_recover` |
| Običan Start prolazi | `test_authority_still_accepts_an_ordinary_start` |
| Podrazumevani profil i dalje daje drugi Start | `test_default_worker_still_recovers_once_per_exit`, `test_defaults_are_unchanged`, postojeći `test_recovery_limit` |
| Lab servisi prosleđuju `False` iz koda | `test_lab_services_pass_the_policy` |

**Provera da testovi hvataju grešku** (privremeno uklonjena svaka brana, zatim vraćena): bez grane 1 pada 8 testova, bez grane 2 pada 2, bez grane 3 pada 1.

Celina: `control_plane` 195 testova OK (3 preskočena; PR #13 imao je 183, ovde je dodato 12), `dev` 79 OK, `ruff check` i `ruff format --check` za `control_plane` čisti. Lifecycle regresije PR #13 (`test_systemd`, `test_lifecycle`, `test_worker`) su u tih 195 i prolaze. Rezultati CI-ja su u opisu PR-a.

## Primena na postojeći nadograđeni VM (plan, nije izvršeno)

Gost je na `3581146` (nadogradnja 17.12.2026). Zaštita menja tri fajla koja su učitana u servise, pa je potreban **drugi ciljani paket**.

1. **Paket.** `lab/upgrade/build.sh` i `upgrade.sh` imaju fiksnu polaznu verziju (`FROM`) i fiksan spisak ciljeva. Za novi paket treba nova, pregledana verzija obe skripte sa `FROM=3581146…`, šest ciljeva (`worker.py`, `slot_authority.py` i `lab_service.py`, svaki na dva mesta: venv `site-packages/control_plane/` i `/opt/kliper-lab/control_plane/`) i novim pinovanim `guest.sh`/testovima paketa. Time se **ne dira** prihvaćeni paket za `3581146`. Izrada paketa je zaseban korak koji traži odobrenje.
2. **Rollback tačka** pre primene: ugašen VM, `qemu-img check`, kopija overlay-a sa sumama (kao `lab01.pre-upgrade-3581146.qcow2.old`). Prethodne kopije se ne brišu.
3. **Medijum**: mali read-only `KLIPER_UPDATE`, `PACKAGE_SHA256` zadat spolja iz prihvaćene revizije. APP i DEPS ISO se ne menjaju.
4. **Primena** na hladnom gostu kao u [lab-upgrade.md](lab-upgrade.md): `check`, `apply` sa `TARGET_SHA` i `PACKAGE_SHA256`, ručna provera svih šest sumi, režima 0:0 444 i vlasnika. Na hladnom gostu kontrolni servisi ne rade, pa ih korak 1 [procedure](first-live-procedure.md) pokreće iz novog koda.
5. **Provera u gostu bez Start-a**: sume šest fajlova; `python3 -I -c "from control_plane import lab_service; print(lab_service.AUTO_RECOVERY)"` ispisuje `False`; `systemctl show -p ActiveEnterTimestamp kliper-supervisor kliper-authority` je posle zamene fajlova; slot `stopped`, `reliable=true`, bez poslova i zakupa, UDP 12020 slobodan, markeri odsutni. Ponašanje recover-a se u gostu ne proverava izazivanjem izlaska (to traži Start): dokaz je test na hostu i identitet koda u gostu.
6. **Rollback**: `upgrade.sh rollback` sa istim argumentima, odnosno vraćanje celog diska iz kopije (postupci A i B iz priloga 1B.2.8). Ne koristiti `lab/vm/40-rollback.sh`.

Obavezno je pre svakog novog Live Start-a, uz posebno odobrenje vlasnika i nezavisnu potvrdu ove celine.

## T-1 · razlog odbijanja Authority-ja (neblokirajući, samo test)

Nezavisna revizija: `assertRaises(BackendError)` u `test_authority_refuses_the_start_stage_of_a_recover` prihvata i `Unavailable` (podklasa), pa bi spor odgovor od 100 ms izgledao kao odbijanje politike. Izvršni rok authority-ja (`LIMIT = 0.1`) i kod nisu menjani. Test sada:

- proverava tačnu klasu (`type(...) is BackendError`), ne podklasu;
- pre odbijanja potvrđuje da su svi ostali uslovi faze `start` ispunjeni (stanje `running`, `recover`, namera, generacija, operacija, bez karantina, prazan slot, bez zapisa), pa može odbiti samo akcija;
- beleži (faza, ishod, ms) svakog authority poziva i ispisuje ih pri neuspehu, a ponovljeni pokušaji certify-ja na sporom runneru ispisuju sva trajanja;
- potvrđuje da ista akcija sa podrazumevanom politikom dobija odgovor u roku.
