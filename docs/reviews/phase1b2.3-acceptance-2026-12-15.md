# Phase 1B.2.3 · Nezavisna revizija (final 69055a3, implementacija 8e353e5, baza f43f324)

Datum: 2026-12-15 · Reviewer: Claude · Branch: feature/phase1b2-persistent-runtime
Dokazi: `phase1b2.3-evidence/` (van repozitorijuma). Kod nije menjan, ništa nije commitovano, mergeovano, instalirano ni provisionirano.

## 1. Obim i izvršeno

Pročitano: AGENTS.md, CLAUDE.md, moja revizija 1B.2.2, phase1b2.3-results, ADR (R-1..R-4), db-permissions, lifecycle, api-contract, source-code-reference, NEXT_TASK, diff f43f324..69055a3 (44 fajla), sav kod (manifest.py, persistent_simulation.py, worker.py, 004_runtime.sql, database.py, models.py), test_runtime.py, test_lab_review.py i svih 14 fajlova lab/review.

Izvršeno (sopstveni izolovani PostgreSQL 18.7, ista pinovana slika, 127.0.0.1:15999, uklonjen na kraju):
- Kontrolni testovi na 69055a3: **67/67 OK**; dev testovi **79/79 OK**; ruff check/format čisti; worktree čist.
- CI na 69055a3: Gateway (integration) i Channel Manager (postgres) `success` (ci-final.txt).
- Sopstvene probe: `r1.py` (R-1: 27 mutacija i 3 prekida, probe-r1.log), `r2.py` (R-2/R-3, probe-r2.log), `r3.py` (privilegije 004, upgrade, probe-004.log).
- Gateway CI: preuzeti i pročitani logovi oba job-a i završnog run-a (evidence/ci/).
- Alpine artefakt: read-only `docker image inspect` i `docker save` lokalne slike kliper-gateway:phase1a2-local u scratch direktorijum (bez pokretanja kontejnera), analiza slojeva i ELF-a (evidence/image/).
- Resursi laptopa: nproc, free, swap, /dev/kvm, instalirani hipervizori.
- **Nije izvršeno:** stvarni procesi, systemd, broker, polkit, netns, nft, VM, MediaMTX, gateway. Simulacija i disk testovi ne dokazuju OS izolaciju, power-loss trajnost, stvarni bind ni InvocationID.

Migracije 001, 002, 003 su bajtovski nepromenjene (git diff prazan; 003 sha256 5bf268c2… isti kao u 1B.2.2). 004 je jedina nova migracija.

## 2. R-1 · Trajni manifest

Nezavisno potvrđeno:
- **Novi interpreter:** `python -I` podproces sa praznom memorijom otvara manifest i observer, adoptuje isti proces; bajtovi manifesta i observera nepromenjeni; PATCH (rev 2) ne menja primenjenu reviziju 1; runtime lease (12020,false,1) uz konfiguracionu (12021,true).
- **Zapis:** privatni tmp u istom direktorijumu (O_EXCL|O_NOFOLLOW, 0600), fsync fajla, `os.replace`, fsync direktorijuma; čitanje preko deskriptora bez praćenja linkova, dir 0700 pod istim UID, regularan fajl 0600, nlink=1, ≤4096 B, kanonski JSON. Manifest ima 12 polja (slot, channel, generation, revision, operation, boot, unit, backend, artifact, invocation, mode, port); **nema tajni** (grep passphrase nema pogodaka).
- **Negativne probe (svaka sa novim worker-om):** nestao, skraćen, nasumični bajtovi, nekanonski JSON, mod 0644, symlink, hardlink, preveliki, FIFO, dir 0755, tuđa operacija, pogrešna generacija/revizija/boot/slot/kanal/artefakt, InvocationID različit od observera, ne-UUID, port van opsega i kao string, nevažeći mod, nedostajući i višak ključ, observer obrisan/tuđi ID/exited bez manifesta: **svih 27 daje karantin**, API `reliable=false, quarantined=true, orphaned/unknown`, zadržan lease, Restart odbijen ("quarantined"), Start odbijen.
- **Prekidi:** posle observer-prepared a pre manifesta → karantin identity (fail-safe, v. G-1); posle manifesta pre aktivacije i posle aktivacije pre DB potvrde → nastavak bez dupliranja, 1 manifest, status listening/healthy.
- **Nepoznat proces nikada ne dozvoljava Start:** strani "live" u slotu pre prvog Start-a daje karantin, 0 manifesta, Start/Restart odbijeni.

Nije dokazano: trajnost pri nestanku napajanja, zaštita od kompromitovanog servisnog UID-a (manifest i observer su isti UID u simulaciji, kako dokumentacija i kaže), stvarni InvocationID/cgroup.

**R-1: APPROVED WITH CONDITIONS** (uslovi G-1, G-2, v. §10).

## 3. R-2 · Trajni karantin (004)

Potvrđeno:
- Preživljava restart API-ja i worker-a (novi TestClient + novi Worker, red u lifecycle.quarantine).
- Vidljiv u bazi i API-ju (quarantined, razlog, since, generacija, last_confirmed odvojen).
- Start/Restart/recovery: Restart i begin_recovery odbijeni, Start odbijen (trigger `guard_quarantine` blokira svaku novu operaciju osim failed/superseded i Stop/Disable).
- Zadržava lease i port: nova konfiguracija na isti port → 409; PATCH prolazi (konfiguraciona izmena, bez uticaja na runtime lease).
- Ne može biti uklonjen direktno: kl_api, kl_supervisor, kl_auditor, kl_migrator imaju sva četiri DML/TRUNCATE odbijena na quarantine i confirmed; record_quarantine odbijen za kl_api, kl_auditor, kl_migrator; supervisor bez registrovane sesije, sa pogrešnom generacijom, nepoznatim kanalom i nevažećim razlogom odbijen. Samo kl_worker ima SELECT/INSERT; brisanje ide isključivo iz trigger-a pri uspešnom Stop/Disable (lease oslobođen, opažanje stopped/inactive, target_generation jednak).
- Stop bez dokaza ostaje failed i karantin ostaje; ponovljen Stop ne briše; sa vraćenim istim manifestom Stop uspeva, karantin se briše, port runtime lease oslobođen, Start sa tekućom revizijom prolazi.
- Privilegije 004: definer funkcije imaju NOLOGIN vlasnike (kl_owner, kl_worker), `search_path=pg_catalog,pg_temp`, nijedan PUBLIC EXECUTE; nijedna prijava nema write prava u lifecycle/public; CREATE na lifecycle šemi samo kl_owner (privremeni GRANT/REVOKE u migraciji čisto vraćen); pogled `runtime` ne izlaže šifrat, token, epoch ni konfiguraciju (izlaže nepovjerljive ID-eve operacija i boot).
- Zaštita od zastarelih tokena: nova stanja idu preko record_observation sa epoch proverom iz 003 plus trigger `track_observation` koji odbija niži generation, stariji observed_at i healthy posle exited.

Nalazi:
- **G-1 (uslov pre stvarnog Start-a, ne blokira merge):** karantin bez puta razrešenja u tri realna slučaja. (a) Stvarni restart hosta: boot ID se promeni, `inspect` vraća orphaned za svaku generaciju sa starim boot-om, pa Stop nikad ne uspeva (probe-r2 R-2 C: Stop x3 → failed, karantin 'boot' ostaje, lease zadržan). U realnosti posle reboot-a procesi ne postoje i novi worker može da dokaže prazan slot. (b) Proces je mrtav a manifest izgubljen. (c) Pad između upisa observera i manifesta. U sva tri slučaja kanal je trajno blokiran, a docs priznaju da administrativne rute nema ("zahteva buduću proceduru"). Fail-safe, ali za VM sa rebootom ili produkciju neprihvatljivo. Potrebna je definicija dokaza (npr. novi boot + prazan cgroup + unit inactive + broker potvrda) i auditovana break-glass procedura.
- **G-2 (ograničenje poverenja, mora biti eksplicitno u dokumentaciji):** DB ne može da proveri dokaz. Supervisor sesija koja pozove finish_operation(stop, true, true) na karantiniranom kanalu bez ikakvog dokaza briše karantin i oslobađa lease (probe-004.log). To je u skladu sa modelom ("SQL ne vidi cgroup"), ali tvrdnja iz rezultata "ne može biti uklonjen bez potrebnih dokaza" važi samo za worker kod, ne za bazu. Zatvara se tek nezavisnim autoritetom R-4.

**R-2: APPROVED WITH CONDITIONS.**

## 4. R-3 · Tačnost opažanja

Potvrđeno (probe-r2.log):
- Posle neuspelog adoption-a API prikazuje `reliable=false, quarantined, orphaned/unknown`; poslednja potvrda (`listening/healthy`, confirmed_at) je odvojena u last_confirmed_*; nijedno polje ne tvrdi listening/healthy kao trenutno.
- Starost: healthy kanal bez poll-a postaje `unknown/unknown, reliable=false, age=16.0` posle 16 s, a posle jednog poll-a se vraća na reliable=true.
- Novi epoch (restart worker-a): odmah posle registracije, pre prvog poll-a, `unknown/unknown reliable=false`; posle prvog poll-a reliable=true.
- Stari tokeni i stara opažanja odbijeni (003 + trigger). Potvrđen Stop daje `stopped/inactive, exit_confirmed=true, reliable=true`.
- Prag 15 s: ispravan fail-closed izbor ako je ciklus poll-a najviše oko 5 s (3 ciklusa margine). Poll u radnom servisu ne postoji, pa je prag tek hipoteza. Pre stvarnog Start-a fiksirati interval poll-a i sat (NTP skok unazad trigger tretira kao "stale observation" i blokira upis).

Nalaz **G-3 (netačnost, nije bezbednosna):** potvrđeno zaustavljen kanal prelazi u `observed_state=unknown, reliable=false, exit_confirmed=false` 15 s posle Stop-a (i posle restarta worker-a), jer worker ne ponovo opaža zaustavljene slotove. last_confirmed_* ostaje `stopped/inactive`. Ovo krši semantiku iz NEXT_TASK ("uredan Stop = stopped/inactive, bez lažnog alarma"). Rešenje: worker periodično potvrđuje prazan slot, ili pogled razlikuje "stopped bez lease-a i potvrđen prazan slot" od starog opažanja. Obaveza pre stvarnog Start-a (monitoring), ne blokira integraciju.

**R-3: APPROVED WITH CONDITIONS.**

## 5. Gateway CI dijagnostika

Provereno iz logova (evidence/ci/):
- FAIL job 152781762319: 62 testa, `FAILED (failures=1, skipped=10)`; pao test_aborted_and_rapid_disconnect_recovery na liniji 577 (`'' != 'ready'`), 7 s po prethodnom testu; koraci 11–18 preskočeni, pa sanitizer koraci nisu izvršeni u tom pokušaju.
- PASS job 152852246311 (isti SHA 8e353e5, jedan `rerun failed`): 62 testa OK (skipped=10), zatim 8+8+8+8+11 testova na hook i ASan/UBSan slikama; sva ista tvrđenja i brojevi kao u završnom run-u 49635564782 (62 OK skipped=10 plus 8,8,8,8,11).
- Streaming jezgro nije menjano: u f43f324..69055a3 u gateway/ samo gateway/tests/race.c i gateway/tests/test_gateway.py; gateway.c, media_sink.c, Dockerfile netaknuti. Workflow diff samo dodaje granu u push listu; nema retry, continue-on-error ni ponavljanja.
- Dijagnostika: race.c zamenjuje `return 3` istim povratnim kodom uz stderr poruku; razdvaja `sock==INVALID || setsockflag` u dva uslova istog ishoda; getaddrinfo vraća isti kod 2 uz poruku. test_gateway.py dodaje formatiranje `detail` pre assert-a i prikupljanje stdout/stderr samo kada red nije "ready"; assertEqual je isti uz dodatnu poruku. Broj iteracija (10), rokovi (timeout 8), oba režima i assertions nepromenjeni. Putanja uspeha ne menja ponašanje.
- Rerun nije prikrio dokazanu regresiju, ali ni ne dokazuje njeno odsustvo: pao je test harness korak (peer nije ispisao "ready"), `readline()` ne razlikuje EOF od praznog reda, uzrok je nepotvrđen i tako ostaje. Istorija 45 prethodnih izvršavanja ima jedan drugačiji pad, bez iste greške. Nema novog pada na dijagnostičkom kodu (jedan prolaz završnog run-a nije dokaz stabilnosti).

Rizik za Git integraciju: prihvatljiv uz uslove: (a) otvoren zapis "GW-FLAKE-1: nepotvrđen uzrok, 1 od ~47" u PROJECT_STATUS (već je u results), (b) pri sledećem padu sačuvati dijagnostički izlaz pre ponavljanja i tretirati kao otvoren nalaz, (c) pre stvarnog Start-a ne oslanjati se na taj test kao dokaz izolacije.

**Gateway CI dijagnostika: APPROVED WITH CONDITIONS.**

## 6. Migracija 004

APPROVED WITH CONDITIONS. Ispravna: aditivna, ne menja 001–003, ponovljiva (migrate x2 daje 4 zapisa, ista 003), `confirmed` se popunjava iz postojećih opažanja (neizvesnost se ne tretira kao potvrda), runtime pogled sa fresh uslovima (epoch, boot, 15 s, generacija). Upgrade 003→004: potvrđeno strukturno (4 verzije, objekti postoje) uz Codex test_upgrade_003_keeps_audit; ja nisam ponovio nadogradnju sa popunjenim podacima i audit-om. Uslovi: G-1, G-2, trigger `observed_at<OLD` osetljiv na skok sata, wildcard `s.*` u pogledu `runtime` uvodi nove kolone automatski (zameniti eksplicitnom listom pre stabilizacije ugovora).

## 7. Laboratorijski paket P-1..P-4 (statički pregled; ništa nije primenjeno)

**Izvodljivost VM profila.** Host: i7-1165G7, 8 logičkih CPU, 19 GiB RAM (14 GiB dostupno, 1,9 GiB swap), 841 GiB slobodno, /dev/kvm dostupan korisniku. 8 vCPU i 16 GiB bi pojelo sve niti i gotovo svu dostupnu memoriju uz dev stack i snimke; nije bezbedno. Hipervizor (qemu/libvirt) nije instaliran (instalacija zahteva odobrenje), a ni offline Ubuntu 24.04 slika. **Predlog za jedan kanal: 2 vCPU, 4 GiB RAM, 20 GiB disk, jedan slot (01), bez 10 netns-ova.** Procena: OS ~0,7 GiB, PostgreSQL ~0,4, MediaMTX ~0,3, gateway ≤320 MiB (cap), supervisor/broker/authority/API ~0,3; vršno ≈2 GiB. Profil za deset kanala (≈6 GiB cap-ova) odložiti.

| Paket | Nalaz | Odluka |
|---|---|---|
| P-1 inventar, UID/GID, redosled | Fiksni UID/GID, kl-ipc, 10 slot UID-ova, tmpfiles, negativni test zamene inode/unit hash/grupe/scope: dobro osmišljeno. Nedostaju izvršni fajlovi: sysusers/useradd lista, preflight skripta, popis i dnevnik promena, potpisan inventar. Profil VM (8/16) nerealan. Bezbednosno: supervisor je član svih deset kl-gwNN grupa (čita status svih slotova, namerno). | APPROVED WITH CONDITIONS |
| P-2 granica upravljanja | Polkit pravilo: samo kl-broker, manage-units, verb start/stop, unit regex 01–10; ostalo NO. Ispravno, ali job mode se ne vidi u polkit-u, pa `fail`/`replace` može da nametne samo broker (kako ADR navodi). **Nalazi:** (1) `kliper-broker.service` ima `ProtectSystem=strict` ali `/run/kl-broker` (socket) nije `ReadWritePaths`/`RuntimeDirectory`, pa bind socketa bi pao sa EROFS; (2) supervisor `UMask=0077` stvara channel.json sa 0600, a gateway (drugi UID) mora da čita 0640 – potrebna eksplicitna fchmod/fchown; (3) nema unit-a/tmpfiles za kl-authority (`/run/kl-authority`), kl-reader, kl-source, ni definicije kako se kredencijali baze daju supervisoru; (4) broker, autoritet i supervisor binar ne postoje (broker.json "pending"); (5) "fail" mod StartUnit ne odbija već aktivnu jedinicu, pa duplikat sprečava samo provera praznog slota u brokeru (R-4 to traži, ali test mora postojati). | CHANGES REQUIRED |
| P-3 artefakti i mreža | Mrežni dizajn je dosledan: po slotu netns bez default rute, /30 veth, MediaMTX na lo 10.63.1.1/32, ip_forward=0, drop politike u oba nft stola (sa established), reader link samo TCP 8888, publish po putanji vezan za IP; testovi proveravaju konzistentnost inventar↔nft↔mediamtx.yml. Nedostaju: skripte za netns/veth/nft/lo, pinovana verzija MediaMTX i provera da `pathDefaults`, `moq` itd. postoje u toj verziji (konfiguracija neprovereni), kl-mtx unit bez RestrictAddressFamilies/ProtectProc/CPU limita, unit za sintetički izvor. Artefakt NO-GO (v. §8). | APPROVED WITH CONDITIONS |
| P-4 rollback/uninstall | Prozni postupak je potpun (zamrzavanje, dokaz vlasništva, prazan cgroup, uklanjanje samo evidentiranog, snapshot rollback sa upozorenjem na gubitak). Nije izvršni niti testiran. | APPROVED WITH CONDITIONS |

Statički test paketa (test_lab_review.py) proverava samo NO-GO, mod brokera, unit direktive i slot-IP vezivanje. To je ispravno, ali ne dokazuje da unit-i rade (systemd-analyze verify nije pokrenut jer ne smem da ih instaliram; može se uraditi nad kopijom u scratch direktorijumu u sledećoj iteraciji).

## 8. Alpine artefakt (nije verifikovan)

Činjenice iz lokalne slike kliper-gateway:phase1a2-local (read-only):
- label `io.kliper.source-sha=local-test`, `io.kliper.test-hooks=0`; user 20051:20051; entrypoint /usr/local/bin/kliper-gateway; amd64.
- 3 sloja: Alpine baza (517 članova), sloj sa libsrt 1.5.3/jansson/libstdc++/libgcc, sloj sa jednim ELF-om; gateway ELF sha256 `219ec69f93c29d2b504c153a0c7c6b79ee7b143673390730b84e789007bf59bf`; interpreter `/lib/ld-musl-x86_64.so.1`, NEEDED: libsrt.so.1.5, libjansson.so.4, libc.musl.
- `home/kliper` je direktorijum sa **setgid (02755)** u sloju; pravilo plana "odbiti setuid" mora da kaže "setuid/setgid na regularnim fajlovima", inače bi legitimna slika bila odbijena, ili mora da se ukloni bit.
- Slika sadrži apk i busybox (shell) u rootfs-u; neophodno za pregled, ne blokira.
- test-hooks=0 je samo label: u binarnom fajlu nema niza koji bi to dokazao (strings isti kao hook build, binari se razlikuju). Dokaz mora doći iz nezavisnog build-a sa fiksnim izvorom (SHA) i poređenjem hash-a.
- Lokalni Docker (containerd store) prikazuje index digest `a44678eb…`, koji nije potpisan manifest deskriptor izvedene slike; nema atestacije izvora ("local-test"), pa referentni SHA 54f1515 u artifact.json nije vezan za ovu sliku.

Zaključak: artifact.json je ispravno NO-GO (svi digest-i null). Predloženo ponovno korišćenje je razumno, ali nijedan zahtev (provenance, final OCI digest, layer digest-i, rootfs inventar hash, whiteout, read-only root, servisni identiteti) nije ispunjen. **Artefakt: nije verifikovan.** Pre stvarnog Start-a: build iz fiksnog SHA sa ENABLE_TEST_HOOKS=0, zabeleženi manifest/config/layer digest-i, dva nezavisna raspakivanja, hash inventara, odobren potpis.

## 9. R-4 i R-5, najmanji bezbedan obim

Ugovor R-4 (broker.json + ADR) je dobar: fiksna polja bez imena unit-a/mod-a/putanje/PID-a, SO_PEERCRED, jedan serijski izvršilac po slotu, trajni zapis najveće generacije, nezavisni kl-authority sa nonce-om i rokom 100 ms, bez keša, `start=fail`/`stop=replace`, Stop prioritet, JobRemoved, provera ActiveState/InvocationID/cgroup posle. TOCTOU između odgovora autoriteta i D-Bus poziva ostaje i iskreno je navedena; ublažava je Stop prioritet i naknadna provera identiteta. Spremnost za **implementaciju** stvarnog backend-a: da, kao kod i testovi sa dvojnicima, bez instalacije. Spremnost za **pokretanje**: ne.

Najmanji obim za jedan sintetički Listener (slot 01): broker (Unix socket, peer UID, validacija polja, slot 01 samo, start i stop, pending zapis pre StartUnit, JobRemoved, potvrda ActiveState+InvocationID+cgroup+UID), autoritet (read-only SQL funkcija i servis, nonce), RealBackend iza istog `Backend` protokola, ugovorni testovi koji teku nad SimulatedBackend, DiskSimulation i RealBackend (pun skup 1B.2.2/1B.2.3 negativnih scenarija), lab-only profil koji omogućava Start. **Nije potrebno za prvi test:** slotovi 02–10, Caller, recovery petlje preko više generacija, opšta zaštita DB resursa (R-6), produkcioni profil, retencija, reboot VM-a (uz uslov da se test ne radi preko reboot-a).

| Kategorija | Stavke |
|---|---|
| Blokade pre implementacije | Nema tehničkih. Uslov: odobrenje vlasnika i Git integracija 1B.2.3 (kod bez hosta). |
| Blokade pre VM provisioninga | Revidiran VM profil 2 vCPU/4 GiB/20 GiB; ispravke P-2 (1)–(5); skripte i dnevnik za P-1/P-3; offline slika i odobrenje za instalaciju hipervizora; potpisan inventar; izričito odobrenje vlasnika. |
| Blokade pre stvarnog Start-a | Verifikovan artefakt i MediaMTX (§8); broker + autoritet implementirani i nezavisno proveren; RealBackend ugovorni testovi; S-1..S-6; G-1 (barem pravilo: test ne prelazi reboot, plus definisan dokaz) ; G-2 dokumentovan; interval poll-a i sat; odobrenje za jedno paljenje. |
| Pre desetokanalnog rada | Slotovi 02–10, G-1 puno rešenje (reboot), G-3 (zaustavljeni slotovi se potvrđuju), kvote resursa (cap-ovi ≈6 GiB), kapacitet MediaMTX, test izolacije između kanala. |
| Pre produkcije | R-6 (limiti konekcija/upita/idle), rotacija ključeva, mrežna politika, retencija, produkcioni profil, break-glass procedura sa auditom, nadzor. |

## 10. Clean Code i Technical Documentation

**Clean Code: APPROVED.** Odgovornosti su jasno podeljene: manifest.py (bezbedan zapis/čitanje), persistent_simulation.py (dva nezavisna skladišta i identitet), process_backend.py (Target proširen), worker.py (orkestracija), 004 (stanje u bazi), database.py/models.py (qualified status). Nema nepotrebnog dupliranja; testabilno ubrizgavanjem. Kozmetički dug za refactoring: `Worker._poll` raste (karantin, boot, job, monitor u jednom try), `DiskSimulation.inspect` ima mnogo grana sa stringovima stanja (Enum), `database.FIELDS` sa umetnutim pod-upitom kao string, `s.*` u pogledu, dva backend-a u simulaciji (SimulatedBackend i DiskSimulation) treba spojiti kroz zajednički ugovorni test, `Target` sa tri opciona polja.

**Technical Documentation: APPROVED WITH CONDITIONS.** Dobro: svi novi fajlovi u Source Code Reference sa greškama i proverom, razlika simulacija/stvarno jasna, dijagrami (runtime, adoption) odgovaraju kodu, "Nije dokazano" odeljak iskren, API ugovor ima primer i prag. Uslovi: D-1 u results navesti G-1 (reboot karantin), G-2 (DB ne proverava dokaz) i G-3 (zaustavljen kanal prelazi u unknown) kao poznata ograničenja; D-2 jasno da se prag 15 s vezuje za interval poll-a koji još ne postoji; D-3 u lab/README ispraviti P-2 nalaze (broker RW putanja, 0640 channel.json) i smanjiti VM profil; D-4 NEXT_TASK i dalje navodi 8 vCPU/16 GiB u P-1.

## 11. Odluke

| Stavka | Odluka |
|---|---|
| R-1 Persistent Process Manifest | APPROVED WITH CONDITIONS |
| R-2 Persistent Quarantine | APPROVED WITH CONDITIONS |
| R-3 Observation Accuracy | APPROVED WITH CONDITIONS |
| Gateway CI dijagnostika | APPROVED WITH CONDITIONS (uzrok nepotvrđen) |
| Migracija 004 | APPROVED WITH CONDITIONS |
| Clean Code | APPROVED |
| Technical Documentation | APPROVED WITH CONDITIONS |
| P-1 | APPROVED WITH CONDITIONS |
| P-2 | CHANGES REQUIRED |
| P-3 | APPROVED WITH CONDITIONS |
| P-4 | APPROVED WITH CONDITIONS |
| **Phase 1B.2.3 ukupno** | **APPROVED WITH CONDITIONS** |
| Git integracija | APPROVED WITH CONDITIONS |
| Implementacija stvarnog systemd backend-a | APPROVED WITH CONDITIONS (samo kod i testovi, bez instalacije) |
| Provisioning izolovanog VM-a | CHANGES REQUIRED |
| Prvi stvarni Start | CHANGES REQUIRED |
| Shared-server pilot | CHANGES REQUIRED (blokiran) |

Stvarne blokade za merge: nijedna. Uslovi za merge: odobrenje vlasnika, D-1..D-4, zapis GW-FLAKE-1, zelen CI na integrisanom SHA-u.

## 12. Najkraći bezbedan put do prvog paljenja preko REST-a

1. Merge 1B.2.3 uz D-1..D-4 (bez izmene jezgra).
2. U repozitorijumu: ispravke lab paketa (P-2) i smanjen profil VM-a 2/4/20; napisati skripte i dnevnik za P-1/P-3 (bez izvršavanja); systemd-analyze verify nad kopijom u scratch direktorijumu.
3. Implementirati broker i kl-authority (slot 01) i RealBackend uz zajednički ugovorni test nad sva tri backend-a; definisati G-1 pravilo (bez reboot-a u prvom testu) i G-2 tekst.
4. Nezavisna revizija koda broker/authority (bez VM).
5. Izgraditi i potpisati artefakt (fiksan SHA, hooks=0), pribaviti MediaMTX sa pinom verzije; nezavisna provera digest-a, sloja, rootfs inventara.
6. Odobrenje vlasnika i instalacije hipervizora; VM 2/4/20 sa početnim snapshot-om; primena pregledanog paketa; negativni testovi UID, mount, polkit, IPC, netns, egress, tajne, limiti.
7. Posebno odobrenje i jedan Start slota 01 preko REST-a u lab profilu (javni profil ostaje 501): Listener bez File Sink-a, privatni SRT i autentikovan HLS; proveriti bind, identitet, InvocationID, cgroup, tok, Stop, prazan cgroup, oslobođen port.
8. Tek zatim Caller, konflikt porta, restart supervisora, pa deset kanala.

## 13. Čišćenje

Uklonjen samo moj PostgreSQL kontejner i volumen (oznaka io.kliper.review=phase1b23). Volumeni, mreže i slike pre/posle identični; port 15999 slobodan; dev-host marker nije kreiran; worktree čist na 69055a3; scratch venv sa lock zavisnostima ostaje u mom scratch direktorijumu. **Napomena:** dev stack kontejneri (`kliper-engine-dev-gateway-1`, `-mediamtx-1`) već su bili zaustavljeni (Exited pre ~10 h, host se restartovao pre ~4 h 40 min) pre početka ovog rada; nisam ih pokretao niti zaustavljao. Snimci u /tmp/kliper-soak-1000 nisu dirani. Nije dirano ništa na radnom serveru, staging-u, hostu mreže ni polkit-u.
