# Phase 1B.2.1 · Nezavisno prihvatanje Lifecycle Database Foundation (2026-12-15)

- Grana: `feature/phase1b2-supervisor`
- SHA: `f42d9d7a7ff4d1a0f05ef6869388630aa006ac12`
- Design SHA: `5dc41b2a90a8b0a79dd7d7b4a2368d076b069c1a`
- CI: Channel Manager 49435766100 i Gateway 49435766026, push na istom SHA-u, uspeh
- Dokazi: `phase1b2.1-evidence/`

Kod nije menjan, ništa nije commitovano ni mergovano. Korišćen je samo sopstveni PostgreSQL 18.7 na loopback-u.

## Odluke

| Stavka | Odluka |
|---|---|
| DB-1 · Disable | APPROVED |
| DB-2 · Recovery | APPROVED WITH CONDITIONS |
| DB-3 · Snapshot | APPROVED WITH CONDITIONS |
| DB-4 · Readiness | APPROVED |
| DB-5 · PostgreSQL granice | APPROVED WITH CONDITIONS |
| Boot ID | APPROVED |
| Migracije | APPROVED |
| PostgreSQL privilegije | APPROVED |
| Konkurentnost i lifecycle operacije | CHANGES REQUIRED |
| Recovery i fencing | APPROVED WITH CONDITIONS |
| Clean Code | APPROVED |
| Tehnička dokumentacija | APPROVED WITH CONDITIONS |
| **Phase 1B.2.1 ukupno** | **CHANGES REQUIRED** (ciljano) |
| Spremnost za Phase 1B.2.2 | APPROVED WITH CONDITIONS |
| Shared-server pilot | CHANGES REQUIRED (blokiran) |

Privilegije, fencing tokeni, migracije i port rezervacije su ispravni. Blokiraju tri stanja iz prihvaćene matrice koja baza ne može da predstavi i jedan podatak koji worker ne može da dobije.

## Blokirajući nalazi

Javni lifecycle vraća 501, pa trenutno nema uticaja na korisnika. Blokiraju merge jer 003 posle merge-a postaje nepromenljiva, a worker se gradi na ovom ugovoru.

### B-1 · Odbijen Restart ostavlja živ proces bez nadzora
Matrica traži proveru nove revizije i politike **pre** gašenja. Kada worker tada odbije (`finish_operation(..., false, false)`):
- stanje: `desired=running`, lease generacije 1, poslednja operacija je neuspeli Restart generacije 2;
- `record_observation` je odbijen i sa starim i sa novim tokenom;
- `begin_recovery` i `adopt_operation` su odbijeni, i posle restarta supervisor-a.

Proces koji i dalje radi ostaje zauvek `listening`, njegov pad se ne beleži i nema oporavka. Isto važi u prozoru od upisa Restart-a do `prepare_launch`. Izlaz je samo nova operatorska komanda.

Uzrok: `record_observation`, `adopt_operation` i `begin_recovery` vezuju se za `current_op`, a ne za operaciju koja drži runtime lease.

### B-2 · Nepotvrđen Stop ne može da se zabeleži
Tokom Stop-a i posle `finish(false)` opažanja `unknown` i `orphaned` su odbijena. Stanje ostaje `listening` stare generacije. Red „Stop nije potvrđen → orphaned" iz matrice nije predstavljiv. Lease se ispravno zadržava i novi Stop je moguć.

### B-3 · Pad posle StartUnit uz PATCH zaključava operaciju
Redosled: claim, `prepare_launch`, pad worker-a, PATCH (vraća 200), preuzimanje. Novi `prepare_launch` pada jer poredi tekuću reviziju, pa operacija ostaje `claimed`. Ni opažanje ni potvrda nisu mogući, iako proces radi sa ispravnim snapshot-om. Reviziju proveravati samo kada se lease prenosi, ne kada ga operacija već drži.

### B-4 · Worker ne može da sazna slot kanala
`lifecycle.queue` i `lifecycle.status` nemaju `slot`, a `kl_supervisor` nema pristup drugim izvorima. Snapshot ga ne sadrži, a Stop nema snapshot. Unit se mapira po slotu, pa dodati `slot` u oba pogleda. U `status` dodati i generaciju runtime lease-a, koja sada nije vidljiva posle neuspele operacije.

Pošto 003 nije mergovana, preporuka je izmena same 003 sa po jednim regresionim testom za B-1 do B-4. Lokalne baze sa starom 003 tada treba napraviti iznova.

## Potvrđeno

**Testovi.** 29/29 kontrolnih i 79/79 razvojnih, Ruff lint i format čisti. Migracije 001 i 002, `gateway/` i `dev/` nisu menjani.

**DB-1.** Disable bez potvrde gašenja je odbijen. Port ostaje do potvrde. Kada Stop pretekne Disable, `disable_pending` ostaje, PATCH daje 409, Start je odbijen, a drugi Disable završava posao.

**DB-2.** Tri pokušaja sa odlaganjem 1, 2 i 4 s, četvrti odbijen. Budžet je u bazi. Stop poništava recovery. Neuspelo pokretanje u recovery pokušaju završava seriju (dokumentovano ponašanje).

**DB-3.** Nijedna runtime uloga ne može da menja snapshot. Recovery koristi stari port i šifrat posle PATCH-a. Restart primenjuje novu reviziju.

**DB-4.** API nema SELECT nad šifratima. Migracija sa pogrešnim ključem staje na 002 bez izmene podataka. Readiness proverava checksum i probe.

**Boot ID.** Novi boot poništava nameru i poslove, zadržava lease, traži Stop pa eksplicitan Start.

**Fencing.** Stari token, stari epoch i sesija bez brave `3` ne mogu da menjaju stanje. Drugi worker ne može da se registruje dok prvi živi. Uz READ COMMITTED gubitak brave zaista zaustavlja DB mutacije.

**Konkurentnost.** Deset kanala pokrenuto, Stop jednog ne menja ostalih devet. 20 istih ključeva daje jednu operaciju. 60 krugova po pet paralelnih komandi: nijedno narušavanje invarijante (najviše jedna otvorena operacija i jedan lease po kanalu).

**Privilegije.** Nijedna login uloga nema INSERT, UPDATE, DELETE ni TRUNCATE, niti TEMP ili povišene atribute. PUBLIC nema EXECUTE. Sve DEFINER funkcije imaju `search_path=pg_catalog,pg_temp` i NOLOGIN vlasnike.

**Migracije.** Baza od deset kanala napravljena prethodnim kodom (`e779128`): kanali i audit identični posle 003, API lista ista, svi `stopped`, bez runtime lease-a. Restore pre-003 bekapa daje identične podatke i stari API radi.

**API.** Start, Stop i Restart vraćaju 501 i ne prave operacije. PATCH/PUT ne mogu da isključe aktivan kanal ni da preuzmu zauzet port.

## Uslovi koji ne blokiraju merge

**DB-5**
- Detalj greške iz DEFINER funkcije (`save_config` bez `bind_port`) vraća `kl_api` prvih 31 od 120 bajtova šifrata. PostgreSQL skraćuje vrednost, pa dešifrovanje nije moguće. Preporuka: validirati `cfg` na početku funkcije.
- Svaka login uloga, i auditor, može držati advisory brave. Brava `3` sprečava registraciju worker-a, a brava `2` blokira sve izmene (503). Rešiti pre produkcije.
- Pod REPEATABLE READ `record_observation` prihvata opažanje za već poništenu operaciju. U `worker_session` odbiti izolaciju različitu od READ COMMITTED.

**Dokumentacija i operativa**
- Restore bekapa baze sa 003 gubi database ACL: `kl_api` ponovo ima TEMP (provereno). Dokumentovati ponovnu primenu REVOKE/GRANT i restore uloga. Sada je opisan samo povratak pre 003.
- Source Code Reference ne navodi funkcije migracije pojedinačno, a stari pasus „Phase 1B.2 je dokumentacioni dizajn" je ostao.

## Obaveze Phase 1B.2.2 (worker)

Pre svake radnje worker mora ponovo proveriti:

1. Jedna trajna sesija, autocommit, READ COMMITTED. `register_worker` sa boot ID-em pročitanim iz `/proc` pri svakoj registraciji. Greška na konekciji zaustavlja sve radnje.
2. Neposredno pre radnje nad procesom: operacija je i dalje `current_op` i nije poništena. Noviji Stop ima prednost.
3. Nikada ne držati DB transakciju preko spoljne radnje (brava `2` je globalna za svih deset kanala). `lock_timeout` ponoviti po kanalu.
4. Snapshot validirati samostalno: šema, profil, slot, port, uniju CIDR-a, Caller politiku i dešifrovanje.
5. `prepare_launch` pre simuliranog Start-a.
6. Pre potvrde Start-a snimiti **novo** opažanje u sopstvenom epoch-u. Baza sada prihvata staro opažanje pre pada (provereno).
7. `inactive=true` i `health=exited` samo uz potvrđen identitet i prazan cgroup ciljne generacije.
8. Posle restarta: usklađivanje po `current_op`, generaciji i lokalnom manifestu; `adopt_operation` tek posle potvrde identiteta. InvocationID se ne čuva u bazi.
9. Greška jednog kanala ne sme zaustaviti ostalih devet.

Upis pre prve registracije worker-a daje grešku, a Stop upisan posle restarta hosta, pre registracije, biva poništen. To treba uzeti u obzir pri uključivanju javnih ruta.

**Spremnost:** polling, simulacija InvocationID-a, portova i padova, fencing i provere u Python-u mogu odmah da se rade. Scenariji odbijenog Restart-a, orphan-a i preuzimanja zavise od B-1 do B-4, pa ih rešiti kao prvi korak.

## Tehnički dug (za završni refactoring)

- `enforce_profile` je u `database.py` i traži ceo `Settings`. Worker mora da deli politiku, pa je izdvojiti u zaseban modul.
- `invalid transition` i `key conflict` imaju isti SQLSTATE `P0001`. API ih kasnije neće moći razlikovati.
- Gust SQL sa dugim linijama; `DatabaseFixture` se uvozi iz `test_api.py`; ADR dobija dopune na kraju umesto izmene teksta.
- Nema jedinstvenog indeksa „jedan runtime lease po kanalu" (sada ga obezbeđuju rutine).
- Snapshot-i sa šifratom se nikada ne brišu. Definisati retenciju pre produkcije.

## Granice provere

Sve je provereno na nivou baze sa simuliranim worker-om. Ponašanje systemd-a, brokera, procesa i mreže nije provereno i pripada narednim fazama.
