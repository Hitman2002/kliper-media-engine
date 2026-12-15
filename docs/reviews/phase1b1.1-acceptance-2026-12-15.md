# Phase 1B.1.1 · Ciljana nezavisna re-revizija (2026-12-15)

- Grana: `feature/phase1b-channel-manager`
- SHA: `25adeb0a21913d287f7cde3977cefaf9ff698298`, prethodni `63aced2d7bb6e0fc1987cee8fab712e9b95429ff`
- Cilj merge-a: `feature/local-media-pipeline` na `21f7e8d` (nije pomeren, merge je čist)
- Originalni izveštaj `phase1b1-acceptance-2026-12-15.md` nije menjan. Kopija u repozitorijumu je bajt po bajt ista.
- Dokazi: `phase1b1.1-evidence/`

Kod nije menjan. Ništa nije commitovano, mergovano ni deployovano. Soak nije ponavljan.

## Odluke

| Stavka | Odluka |
|---|---|
| A1 · CI na integrisanoj grani | APPROVED WITH CONDITIONS |
| B1 · PUT/PATCH | APPROVED |
| B2 · desired_state | APPROVED |
| B3 · CIDR i Caller politika | APPROVED WITH CONDITIONS |
| B4 · ADR-022 | APPROVED WITH CONDITIONS |
| Dodatni C nalazi | APPROVED WITH CONDITIONS |
| Clean Code | APPROVED |
| Tehnička dokumentacija | APPROVED |
| **Phase 1B.1.1 ukupno** | **APPROVED WITH CONDITIONS** |
| Spremnost za Git integraciju | APPROVED WITH CONDITIONS |
| Spremnost za Phase 1B.2 | APPROVED WITH CONDITIONS |
| Shared-server pilot | CHANGES REQUIRED (ostaje blokiran) |

## Šta je izvršeno

- Instalacija iz oba hash lock-a u čiste venv-ove (`--require-hashes`), `pip check`, import aplikacije.
- Ruff lint i format: čisto. Kontrolni testovi 20/20, razvojni 79/79.
- Nadogradnja baze koju je napravio stari API (`63aced2`) na novu šemu (`upgrade.py`).
- Ciljane HTTP probe nad PostgreSQL 18.7 (`probe3.py`).
- Učitavanje API konfiguracija i 17 CIDR zapisa u gateway izgrađen iz `25adeb0`, sa `--network none` (`b3.py`).
- CI run 49417988302 (push, `25adeb0`): lock instalacija, Ruff, 20 i 79 testova, uspeh. Gateway CI 49417987425: uspeh na istom SHA-u.

Migracija 001, `gateway/` i `dev/` nisu menjani u odnosu na `63aced2`.

## A1

Workflow sada ima push filter za `feature/local-media-pipeline`. Uslov ostaje: zeleni run na stvarnom integrisanom SHA-u posle merge-a.

## B1 · potvrđeno

Originalni scenario (enabled Caller, latency 2000, passphrase, zatim `PUT {"name":"renamed only"}`) daje 422 i ne menja ništa. Isti zahtev kao PATCH menja samo `name`, a passphrase ostaje.

- PUT bez bilo kog od 13 javnih polja: 422 u svih 13 slučajeva. Puni PUT: 200. Izostavljena passphrase ostaje.
- PATCH: `null` za obavezno polje, prazan objekat, nepoznato polje, string umesto broja i `desired_state` daju 422. `passphrase: null` briše tajnu. Nova vrednost menja šifrat i dešifruje se ispravno.
- Stari ETag 412, bez If-Match 428, 20 paralelnih izmena iste revizije: 1×200, 19×412.
- Neuspeh audita vraća sve (postojeći test). Konflikt porta ne ostavlja audit red.

Napomena: PATCH iz Caller u Listener bez `allowed_cidrs` ostavlja praznu listu (odbija sve), dok novi Listener dobija `127.0.0.1/32`. Ponašanje je bezbedno i pomenuto u troubleshooting-u.

## B2 · potvrđeno

POST, PUT i PATCH odbijaju `desired_state`. Start, Stop i Restart vraćaju 501. Baza dodatno ograničenjem odbija `desired_state` u JSON konfiguraciji.

Nadogradnja četiri `running` reda: svi postali `stopped`, revizija 1→2, stari ETag 412, četiri istorijska audit reda zadržala `running`, dodata četiri reda `migration-002`. Ponovljena migracija ne radi ništa.

Posledice koje treba znati (ne blokiraju merge):
- Stari Caller redovi sa hostname-om ili `0x7f.1` ostaju. GET ih prikazuje, a svaka izmena vraća 422 dok se `remote_host` ne ispravi. Supervisor mora ponovo proveriti politiku pri startu.
- Stari API nad migriranom bazom vraća 500 na listu. Povratak na prethodnu verziju traži restore baze. To nije dokumentovano.
- Iz SQL-a (nije izvršeno): produkcioni Listener van loopback-a dobija praznu ACL listu i ostaje `enabled`. Bezbedno, ali operater mora ponovo uneti izvore.

## B3

Potvrđeno: svih 11 konfiguracija sačuvanih kroz API gateway prihvata (podrazumevani i prazan ACL, 32 CIDR-a, Stream ID 512 B, passphrase 79 B, latency 20 i 8000, Caller, disabled). Za 17 CIDR zapisa API i native parser daju isti ishod. `/0` traži `allow_public_cidr`. Produkcijski profil odbija literal van odobrenih mreža, heksadecimalni i decimalni zapis i `169.254.169.254`.

Implementirano je: provera oblika, IP literala i egress liste bez mrežnog pristupa.
Nije implementirano, samo planirano u ADR-022: DNS provera, numerički handoff, egress kontrola. Produkcijski profil zato danas prima bilo koji hostname.

Uslov pre produkcije: `0.0.0.0/1` + `128.0.0.0/1` otvara ceo IPv4 bez `allow_public_cidr` (API 201). Treba tražiti odobrenje za svaku javnu mrežu ili ograničiti minimalni prefiks.

## B4 · ADR-022

Smer je ispravan i može se bezbedno implementirati: nema Docker socket-a, SO_PEERCRED sa tačnim UID-om, ograničen protokol bez putanja i komandi, numerički handoff, pidfd, generacije, idempotencija, budžet oporavka, test izolacije devet kanala. `pidfd_open` i `pidfd_send_signal` postoje na razvojnom hostu (kernel 7.0). Ništa od ovoga nije implementirano ni testirano.

### Blokira implementaciju supervisor-a (dopuniti ADR)

1. **Izolacija tajni i kanala.** Gateway procesi nisu odvojeni od supervisor UID-a. Kompromitovan gateway (parsira mrežni ulaz) mogao bi da pročita Fernet ključ, DB pristup i passphrase svih kanala i da signalizira ostale procese. Izabrati zaštitu (poseban UID, Landlock/seccomp/namespaces) ili izričito prihvatiti rizik za lokalnu fazu. Definisati i memory/CPU/fd limite po procesu.
2. **DB ugovor.** Uloga je „read-only", a supervisor treba da prijavljuje status i ishod operacija. Definisati tabelu operacija sa stanjima, ko upisuje opažanja i grant-ove po ulozi. Definisati i isporuku kada API padne između commit-a i IPC poziva.
3. **Lokalno pokretanje.** Ko pravi dva UID-a, grupu i `/run/kliper-supervisor` (traži root)? Ako API i supervisor rade pod istim korisnikom, SO_PEERCRED ne razdvaja ništa. Odlučiti da li deca preživljavaju restart supervisor-a (npr. systemd KillMode). Od toga zavisi da li usvajanje procesa uopšte postoji.
4. **Native artefakt i MediaMTX.** Prihvaćeni gateway je Alpine image. Native build na Zorin-u (glibc, `libsrt1.5-gnutls`) je drugi artefakt i traži recept i ponovnu proveru. Dev Compose na host objavljuje samo HLS port, pa native gateway nema put za publish.
5. **Matrica stanja.** Stop mora da zaustavi vlasnički proces kanala i posle izmene konfiguracije, bez obzira na reviziju. Definisati šta PATCH i `enabled=false` rade nad pokrenutim kanalom. Isključivanje oslobađa rezervaciju porta iako proces još drži port.

### Za 1B.2 prihvatanje
Manifest upisan pre ili atomski sa startom (prozor za siroče), čišćenje zaostalih secret fajlova posle pada, provera stvarnog UDP bind-a (tabela C11 je pripisuje supervisor-u, ADR je ne pominje), i to da se kod usvojenog procesa ne može dobiti exit kod.

## Dodatni C nalazi

| Nalaz | Stanje | Provera |
|---|---|---|
| C1 | Zatvoren | 100 MiB: 401/403/413, vršni RSS 69→70 MiB (ranije 366). Nezavršen i beskonačan chunked, najavljen Content-Length, dupli Authorization, kontradiktorna dužina, `--root-path`: ispravno odbijeni. |
| C3 | Zatvoren | 600 paralelnih zahteva za zamenu porta: 600×409, nijedan 503, revizije i audit nepromenjeni. |
| Statusi | Zatvoren | 409 konflikt, 412 stara revizija, 422 konfiguracija, 503 zaključavanje (posle 4,0 s, `Retry-After: 1`). Čitanje radi za to vreme. |
| C4 | Ublažen | Lista 503 bez detalja, zdrav kanal se čita po ID-u, puni PUT popravlja red. `ready` ostaje 200. |
| C5 | Zatvoren | Oba lock-a se instaliraju sa hash proverom. Ne postoji automatska provera usklađenosti `requirements.txt` i lock-a. |
| C6 | Zatvoren | Dodati testovi prolaze. |
| C7 | Zatvoren | Ciljni relacioni model jasno je označen. |
| C8 | Delimično | Pogrešan ključ i checksum daju 503, live 200. Rotacija i vezivanje šifrata otvoreni. |
| C10 | Delimično | Numerički `bind_host` 422. Dupli JSON ključevi se i dalje primaju. |
| C2, C9, C11 | Otvoreni | Pre servera. Telo autorizovanog klijenta nema timeout čitanja (C2). |

Redakcija: u API i PostgreSQL logu nisu nađeni tokeni, passphrase, Fernet ključ ni lozinka baze. Nijedan traceback.

## Clean Code i dokumentacija

`request_guard.py` je mali i ima jednu odgovornost. Autentikacija zaglavlja je zajednička. Nema nepotrebnih apstrakcija. Novi fajlovi, migracija 002 i guard upisani su u Source Code Reference, a dokumenti razdvajaju implementirano, planirano i otvoreno.

Sitnice (ne blokiraju): Source Code Reference ne navodi `check_readiness`, `enforce_profile` i `authenticate_header`; novi redovi su u zasebnoj tabeli; naslov „Ciljni API nakon Phase 1B.1" i docstring u `app.py` imaju staru oznaku faze; test pomoćnik `replace` sada šalje PATCH; nema napomene o povratku posle migracije 002.

## Uslovi po trenutku

**Pre merge-a:** nema tehničkih blokada. Potrebno je odobrenje vlasnika.
**Odmah posle merge-a:** zeleni CI na integrisanom SHA-u.
**Pre implementacije supervisor-a:** B4 tačke 1–5.
**Pre produkcije / shared servera:** C2, C8 (rotacija), C9, C11, odobrenje javnih CIDR-ova, runtime DNS/egress kontrola, postupak povratka posle migracije, odluka o deployment obliku (ADR-ov native model nije primenljiv na shared server pod pravilom „samo naš Compose projekat").

## Ograničenja provere

- Migracija je proverena na lokalnom profilu i četiri reda, ne na produkcionim podacima.
- Gateway je proveren samo na prihvatanju konfiguracije, bez prenosa.
- Wheel hash lock proveren samo na Linux x86_64 / CPython 3.12. Audit ranjivosti zavisnosti nije rađen.
- Prvo pokretanje `probe3.py` prekinula je moja greška u navođenju `%` u SQL-u. Posle ispravke pokrenut je ceo ponovo, a sačuvani log je iz tog pokretanja.

## Čišćenje

Uklonjeni su samo moji kontejner, volumen i gateway image. Liste kontejnera, volumena, mreža i image-a iste su kao pre. Dev marker je opozvan. Dev stack je `healthy`, worktree čist, snimci netaknuti. Docker build cache nije čišćen (bez prune).
