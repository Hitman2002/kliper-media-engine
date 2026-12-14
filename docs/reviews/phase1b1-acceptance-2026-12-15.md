# Phase 1B.1 · Nezavisna revizija Control Plane Foundation

15. decembar 2026. SHA `63aced2d7bb6e0fc1987cee8fab712e9b95429ff`, osnova `21f7e8d463125d9815d7fbf09a48ea27946e66d8`. [API CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49410203793) i [Gateway CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49410200570) uspešni na tom SHA. Kod nije menjan, ništa nije commitovano ni spojeno.

## 1. Odluke

| Oblast | Odluka |
|---|---|
| API | **APPROVED WITH CONDITIONS** |
| Autentikacija i autorizacija (loopback razvoj) | **APPROVED** |
| PostgreSQL i transakcije | **APPROVED** |
| Konfiguracija kanala | **APPROVED WITH CONDITIONS** |
| Upravljanje tajnama (lokalno) | **APPROVED** |
| Clean Code | **APPROVED** |
| Technical Documentation | **APPROVED WITH CONDITIONS** |
| Phase 1B.1 ukupno | **APPROVED WITH CONDITIONS** |
| Spremnost za Phase 1B.2 | **APPROVED WITH CONDITIONS** |
| Shared-server pilot | **CHANGES REQUIRED** (blokiran) |

## 2. Izvršene provere

- 8/8 PostgreSQL testova (uključuje restart API procesa i baze), 79/79 razvojnih, ruff check i format čisti.
- Sopstveni negativni scenariji protiv stvarnog uvicorn procesa i izolovanog PostgreSQL 18.7 (`probe.py`, `probe2.py`).
- Prevođenje API konfiguracija u gateway JSON i učitavanje u pravom gateway binaru iz ovog checkout-a, `--network none` (`translate.py`).
- Instalaciono uputstvo praćeno doslovno (samo drugi host portovi): generisanje tajni, baza sa bind-mount lozinkom, migracija, POST i PUT primer. Radi.

## 3. Potvrđeno

- **Auth:** bez tokena, pogrešna šema, prefiks i 60k token → 401. `monitor` na izmenu/start → 403. Neispravno telo bez tokena → 401. PATCH/DELETE → 405. Javni su samo `/health/*`, `/docs`, `/redoc`, `/openapi.json`; sve rute nad kanalima imaju security u OpenAPI-ju.
- **Tajne:** nema tokena, passphrase, DB lozinke ni Fernet ključa u odgovorima, API logu, PostgreSQL logu ni logu gateway-a. 422 ne vraća ulaz. Privatni fajlovi: 0644, symlink, FIFO, direktorijum i neispravan sadržaj odbijeni, poruka greške bez detalja.
- **Konkurentnost:** 20 kreiranja istog slota → 1×201, 19×409; 10 kanala za isti port → 1×201, 9×409; 10 slotova paralelno → 10×201. Zastarela revizija → 412.
- **Atomicnost:** ubačen kvar upisa audita → 503, konfiguracija, revizija, passphrase i audit nepromenjeni.
- **Migracije:** 6 paralelnih na praznoj bazi uspešno; izmenjen checksum, nedostajuća i novija verzija odbijeni; neuspela druga migracija potpuno vraćena.
- **Ispad baze:** liveness 200, readiness i API 503, oporavak posle starta.
- **Stanja:** `observed_state` i `process_health` su uvek `unknown`; Start/Stop/Restart → 501 bez izmene (404 za nepoznat ID). API ne prijavljuje nepostojeći stream.
- **Prevod u gateway:** Caller, Listener, obe Stream ID politike (512 B), passphrase 10 i 79 B, latency 20/8000, disabled — gateway prihvata.
- **Standard kvaliteta:** evidentiran u AGENTS, CLAUDE, PROJECT_CONTEXT, documentation-plan i roadmap. ER dijagram odgovara migraciji, dijagram arhitekture ispravno odvaja planirani supervisor. Source Code Reference odgovara fajlovima i funkcijama.

## 4. Nalazi

### A. Uslov pre integracije

**A1. Channel Manager CI neće raditi na integrisanom SHA.** `control-plane-ci.yml` ima push samo za `feature/phase1b-channel-manager`; posle merge-a u `feature/local-media-pipeline` pokreće se samo gateway CI (koji ne testira `control_plane/`). NEXT_TASK traži zelen CI na integrisanom SHA. Dodati ciljnu granu u `push.branches`. (`workflow_dispatch` nije dovoljan dok workflow nije na default grani.)

### B. Blokiraju Phase 1B.2 (pre nego što Start postoji)

**B1. Delimičan PUT tiho resetuje konfiguraciju.** Omogućen Caller (latency 2000, `desired_state=running`, remote host) posle `PUT {"name":"renamed only"}` postaje: `enabled=false`, `listener`, latency 120, `stopped`, bez remote-a; 200. Passphrase se pri izostavljanju čuva, sva ostala polja se vraćaju na default. U 1B.2 bi preimenovanje ugasilo kanal. Rešenje: PUT zahteva sva polja (422 ako nedostaje) ili uvesti PATCH.

**B2. `desired_state` se menja kroz konfiguraciju.** POST/PUT prihvataju `running` i vraćaju 200 dok Start vraća 501. Kada supervisor počne da usklađuje stanje, ranije upisane vrednosti pokrenule bi kanale same. Izdvojiti `desired_state` iz `ConfigWrite`; menjaju ga samo Start/Stop. Postojeće redove migrirati na `stopped`.

**B3. Nema politike izvora i odredišta.** API nema `allowed_cidrs`. Bez tog polja gateway odbija konfiguraciju (`invalid gateway configuration`, exit 2); prazna lista učitava, ali Listener odbija svaki izvor. Supervisor bi morao sam da izmisli bezbednosno pravilo. Za Caller se i u `local` profilu prihvataju javni host, `0.0.0.0` i `0x7f.1`; `docs/architecture.md` traži DNS/IP politiku i proveru posle rezolucije (SSRF). Dodati `allowed_cidrs` (lokalno default `127.0.0.1/32`) i politiku odredišta.

**B4. Odluke o supervisor-u** (odeljak 5).

### C. Kasnije (ne blokira)

| # | Nalaz | Kada |
|---|---|---|
| C1 | Telo zahteva se učitava pre auth i bez limita: 100 MiB bez tokena diže vršni RSS sa 67 na 366 MiB | pre izlaganja van loopback-a |
| C2 | Nema rate limita ni evidencije neuspele autentikacije; docs/OpenAPI javni; nema TLS | pre servera |
| C3 | Zamena portova dva kanala povremeno daje deadlock → 503 umesto 409 (4/300 zahteva); podaci ostaju ispravni | 1B.2 |
| C4 | Jedan sačuvan red koji model ne prihvata obara celu listu (500, traceback sa vrednostima konfiguracije, bez tajni). Važno pri dodavanju polja u 1B.2 | 1B.2 |
| C5 | `pydantic` se direktno uvozi, a nije u `requirements.txt`; tranzitivne verzije i hash-evi nisu zaključani | 1B.2 |
| C6 | Testovi ne pokrivaju 503, checksum/rollback migracija, dozvole privatnih fajlova ni rollback audita (ručno sam potvrdio da rade) | 1B.2 |
| C7 | `api-contract.md`, odeljak „Relacioni model“, nije označen kao ciljni i opisuje tabele/kolone kojih nema (`listener_bindings`, desired/observed). Nema ADR za Fernet, SQL bez ORM-a i semantiku stanja | pre integracije ili 1B.2 |
| C8 | Readiness ne proverava Fernet ključ ni verziju šeme (baza sa novijom migracijom je „ready“); nema rotacije ključa; šifrat nije vezan za kanal | pre servera |
| C9 | Vodič koristi DB superuser-a; audit može menjati runtime nalog | pre servera |
| C10 | Prihvataju se duplirani JSON ključevi (poslednji pobeđuje) i `bind_host` kao broj | po želji |
| C11 | Production profil dozvoljava bilo koji port ≥1024, uključujući opsege drugih servisa | pre servera |

Clean Code: moduli imaju jasne odgovornosti i nema razloga za refactoring sada. Kada se doda 1B.2, izdvojiti rute u router i pravilo o portovima iz `database.py`.

## 5. Ocena plana supervisor-a

Unix socket sa OS autentikacijom, ograničene komande (akcija, UUID kanala, revizija), bez Docker pristupa iz FastAPI-ja i bez tajni u argv-u je dobra osnova. Pre implementacije zapisati:

1. **OS auth:** socket u direktorijumu namenskog korisnika, `SO_PEERCRED` provera UID-a, bez montiranja u druge kontejnere.
2. **Komande:** enum `start/stop/restart/status`; nikad putanje, argumenti, env ili image od klijenta.
3. **Konfiguracija i tajne (sada protivrečno):** protokol nosi samo ID i reviziju, pa supervisor mora sam čitati bazu i dešifrovati (read-only DB uloga + Fernet ključ) ili protokol mora nositi konfiguraciju. Preporuka: prvo; passphrase u fajl 0600 po kanalu, obrisati posle Stop.
4. **Oblik procesa:** gateway traži libsrt/jansson, a na zajedničkom serveru nema instalacije na host — znači kontejner, a supervisor sa Docker socket-om ima praktično root. Fiksni šabloni, pinovan digest, oznake vlasništva, provera kao u `dev/soak/project.py`; bez Compose/prune.
5. **PID reuse:** identitet je ID kontejnera + oznake (ili `pidfd`), nikad PID ili ime.
6. **Idempotentnost i trke:** lock po kanalu, tabela operacija sa `Idempotency-Key`, `desired_state` upisan u istoj transakciji pre akcije, generacija; Stop pobeđuje pending Restart.
7. **Restart kontrolera:** pronaći postojeće procese po oznakama, usvojiti, ne duplirati; siročad prijaviti.
8. **Lažni Error posle Stop:** gateway posle urednog gašenja upisuje sink `Error` i može ostaviti `signal_present=true` (nalaz iz 1A.3). Stanje izvoditi iz `desired_state`, izlaznog koda i starosti heartbeat-a.
9. **MediaMTX:** ko pravi i rotira publish kredencijale po kanalu i kako se autorizuje Live HLS URL.
10. **File Sink:** testni izlaz; u 1B.2 isključen ili ograničen.

## 6. Stanje posle revizije

Korišćeni su samo sopstveni resursi (PostgreSQL kontejneri i volumeni, gateway slika `kliper-review-gateway`), svi uklonjeni; liste kontejnera, volumena, mreža i slika jednake su polaznim. Može ostati Docker build cache (nije rađen prune). Razvojni marker koji sam napravio je opozvan. Dev stack radi, healthy. Snimci nisu dirani.

## Dokazi

`phase1b1-evidence/`: skripte i logovi (`control-plane-tests`, `dev-tests`, `probe`, `probe2`, `translate`). Tajne u njima su sintetičke.
