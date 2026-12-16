# Phase 1B.2.4 — Nezavisna revizija (059a4a7, osnova 1076155)

Recenzent: Claude · 2026-12-16. Kod nije menjan, ništa nije commitovano ni mergeovano; VM, hipervizor, systemd unit-i, polkit, mreža, supervisor, gateway i dev stack nisu pokretani/instalirani. Javni Start/Stop/Restart ostaju 501 (`app.py:242-253`). Sav test rad: `git archive 059a4a7` u `phase1b2.4-evidence/src/` + moj PostgreSQL 18.7 (pinovani digest, 127.0.0.1:15999, uklonjen). Docker kontejneri/mreže/volumeni/slike identični pre i posle. Dev kontejneri su bili Exited i pre rada (nisam ih dirao).

## 0. Šta je pregledano
`git diff 1076155..059a4a7` = 1 commit, 54 fajla (+2191/−85). Migracije 001–004 bajtovski nepromenjene (`cmp`), 005 sha256 `4c60a933…`. Gateway stablo, `gateway.c`, `Dockerfile` nepromenjeni (GW-SRT-1 dijagnostika je već u 1076155). Pročitano u celosti: `005_authority.sql`, `slot_authority.py`, `unit_broker.py`, `systemd_slot.py`, `systemd_backend.py`, `lab_service.py`, izmene `worker.py`/`database.py`/`models.py`/`process_backend.py`/`database_acl.sql`/`bootstrap.sql`, `test_systemd.py`, ceo `lab/review/` (sedam unit-a, tmpfiles, polkit, README, render/preflight/artifact_check). CI: za 059a4a7 oba workflow-a (Channel Manager 49693990765, Gateway 49693990864) `success`, 0 koraka koji nisu uspeli, push događaj; osnova 1076155 ima roditelje f43f324 i 5392a19.

## 1. Testovi (izolovani PostgreSQL)
| Skup | Rezultat |
|---|---|
| `control_plane/tests` | **86/86 OK** (98 s) — `control-plane-tests-059a4a7.log` |
| `dev` | 79/79 OK (u kopiji sa `git init`; u golom `git archive` 2 testa ne mogu bez `.git` — okruženje, ne nalaz) |
| `ruff check` / `format --check control_plane` | čisto (isti opseg kao CI) |
| Moje probe (`probe_b24.py`, 14 testova) | rezultati ispod; logovi `probe-*.log` |

## 2. G-1 · Boot reconciliation — APPROVED WITH CONDITIONS
**Potvrđeno (probe c1/c3):** posle promene boot ID-a worker stavlja karantin `boot`, `desired_state` postaje `stopped` (nema auto-starta), Stop se razrešava tek kada authority vidi: novi boot, prazan cgroup, bez pending job-a, bez bind-a, i postoji evidencija origin-a. Proof je potrošen jednom, događaj `previous_boot_reconciled` upisan, audit (events 4→11) očuvan, lease oslobođen samo posle dokaza. Pending job posle reboot-a drži karantin do pražnjenja (c3). Eksplicitan novi Start posle razrešenja radi (generacija 3).
**Nalazi:**
- **D-1 (blokira prvi stvarni Start):** *neuspeo StartUnit job* (tipična greška prvog paljenja: pogrešan unit, mount, exec) ostavlja **trajan karantin**: broker baci grešku posle upisa `fence{phase:start}`, worker karantinira, a Stop se zauvek odbija (`inspect` bez zapisa traži `fence.phase=="stop"`). Probe a: 4× Stop → Stop op ostaje `claimed`, nov Start → `invalid transition`. Jedini izlaz je vraćanje snapshot-a.
- **D-1b:** pad između dispatch-a i upisa evidencije (`records.write(key)`) isto: unit radi, nema zapisa, Stop nemoguć (probe b). Isto važi za izgubljene zapise posle reboot-a (c2).
- Predlog najmanje ispravke (ne implementirano): kad je slot *vacant* i `fence.origin==runtime_op`, authority sme da izda dokaz izlaska bez InvocationID-a (odsustvo procesa je dokaz samo po sebi); kad je unit aktivan a zapisa nema, dozvoliti Stop uz usvajanje InvocationID-a iz systemd-a (jedan fiksan unit, fence dokazuje da smo ga mi pokrenuli).
- Oporavak „bez dokaza" ostaje karantin (po dizajnu); treba dokumentovan administratorski postupak (snapshot restore) — nije napisan.

## 3. G-2 · Authority i migracija 005 — G-2: APPROVED WITH CONDITIONS · Migracija 005: APPROVED
Matrica prava (probe d1): `kl_authority` (LOGIN, bez super/createrole/bypassrls, bez članstva u rolama) nema nijedno tabelarno pravo i samo EXECUTE nad 4 funkcije (`authority_state`, `authority_pulse`, `certify_exit`, `confirm_empty`). `kl_supervisor` ima samo SELECT nad `lifecycle.runtime` + svoje funkcije; ne može `certify_exit/confirm_empty`, ni direktan INSERT/DELETE/UPDATE/TRUNCATE nad `port_reservations`, `quarantine`, `exit_proofs`, ni `SET ROLE`, ni `session_replication_role`. Svi definer-i: vlasnik `kl_owner`, `search_path=pg_catalog,pg_temp`, bez PUBLIC EXECUTE. Authority ne može `finish_operation`, `claim_operation`, `record_quarantine`, ni SELECT nad `exit_proofs`/`runtime` (probe d2).
Dokaz (probe d2/d3): direktan `finish_operation(stop,true,true)` bez dokaza → `independent exit proof required`; izmenjena generacija/fence/akcija i nil InvocationID → `stale evidence`; dokaz kasniji od 2 s → odbijen; ista nonce → `UniqueViolation`; novi dokaz posle oslobađanja → `stale`; dokaz se troši tačno jednom (`consumed` [false,true]). Trigger `proof_before_release` je na tabeli (BEFORE DELETE/UPDATE), pa pokriva Stop, Restart (`prepare_launch`), Disable i kaskadna brisanja; vezuje dokaz za operaciju, generaciju, fence, epoch, boot. Restore: `pg_dump/pg_restore` + `database_acl.sql` daje identična prava za svih 5 uloga **uključujući kl_authority** (originalni test restore-a ne obuhvata kl_authority — moja provera je zatvorila prazninu); trigger i pogled postoje.
Uslovi (nisu blokade za merge): (1) InvocationID se čuva u `exit_proofs`, ali ga DB ne proverava — vezivanje radi authority; zavisi od OS izolacije authority-ja (dokazivo tek u VM-u); (2) supervisor i dalje piše posmatranja (prikaz stanja) dok drži operaciju — lažno „listening" je moguće od kompromitovanog supervisor-a, ali lease/karantin ne može; (3) `exit_proofs` nema retenciju; (4) `fresh` pada na „samo worker" kada `observer_session` nema red za tekući epoch — tačno samo uz authority na putanji (sada jeste, jer sva posmatranja idu preko brokera/authority-ja).
Upgrade: test 003→005 na popunjenoj bazi prolazi (originalni); 004→005 korak nisam zasebno ponavljao (isti `CREATE OR REPLACE VIEW`, pokriveno).

## 4. G-3 · Monitoring — APPROVED WITH CONDITIONS
Probe e1 (pravi `poll_loop`, 5 s, 76 s): aktivan kanal uvek `reliable` (starost ≤ ~3 s u uzorcima na 2,5 s); uredno zaustavljen kanal **ostaje `stopped/reliable`** dok loop radi (G-3 zatvoren); posle prekida petlje `reliable` pada tačno kad starost pređe 15 s (sample 15,8 s). Restart worker-a: nepouzdan do prvog poll-a pa pouzdan (test `test_stopped_freshness`).
- **D-3 (blokira prvi Start, mala ispravka):** `Broker.ask` zahteva ceo authority krug < 100 ms (`LIMIT=0.1`) za *svaki* zahtev. Jedna spora razmena (120 ms) na zdravom pokrenutom kanalu → `BackendError` → **karantin** (probe e3). Isto pad authority-ja (e2): zdrav kanal u karantinu, oporavak samo kroz Stop. Na 2 deljena vCPU sa PostgreSQL-om to je realan rizik. Predlog: LIMIT 100 ms samo za `certify`/`refresh`, ≥500 ms za `inspect`/`bind`; prolazne greške ne karantinirati odmah (npr. 3 uzastopne).
- Poll preko 5 s: `poll_loop` je monotonski, bez nadoknade; najgori slučaj Stop putanje ≈ 4 razmene × 2 s timeout > period; dva uzastopna spora poll-a (>15 s zajedno) daju prolazno `unknown`. Prag je zadovoljavajući za lab, merenje u VM-u.
- Izolacija grešaka: `BackendError`/`LockNotAvailable` hvataju se po kanalu, ali bilo koji drugi izuzetak (npr. `OSError` iz probe b, psycopg greška) izlazi iz `poll()` i ruši `poll_loop` (supervisor `Restart=no`) — fail-safe ali krhko.
- Supervisor-ovo „recover": nakon neočekivanog izlaska procesa `begin_recovery` automatski zakazuje do 3 restarta u 5 min (backoff 2^n s) — to NIJE systemd restart (`Restart=no`), ali jeste spontano ponovno paljenje; lab test „bez spontanog restarta" mora to da razdvoji (samo posle uredne Stop komande važi `desired=stopped`).

## 5. R-4 · Unit Broker — APPROVED WITH CONDITIONS
Dobro: zatvorena gramatika (probe f: 15/16 mutacija odbijeno — `slot=true`, `slot=2`, dodatni ključ, velika slova UUID, nil UUID, `reload`, negativne/bool generacije; prihvaćen samo besmislen `10**40`); fiksan slot 01 i jedinica `kliper-gw@01.service`; `SO_PEERCRED` u oba smera + režim i grupa direktorijuma 2750; jedan paket ≤4096 B, duplirani ključevi odbijeni; odgovor vezan za SHA-256 zahteva; start `fail`, stop `replace` (test na Gio sloju); serijalizacija (`Lock`) znači da Stop ne može upasti usred Start-a; fence se upisuje (fsync) pre D-Bus-a, zatim druga provera `inspect()==obs` i **ponovljen** upit authority-ju neposredno pre `submit`.
Granice/nalazi:
- **D-2 (blokira prvi Start):** `serve()` hvata samo `OSError, ValueError, BackendError, TypeError, KeyError, RecursionError`. Probe g: `psycopg.QueryCanceled` (Ledger ima `statement_timeout=80ms`), `psycopg.OperationalError` i `RuntimeError` **ruše servis** (server_died); `GLib.GError` iz D-Bus poziva (timeout 400 ms) po kodu isto (gi nije dostupan u mom venv-u, pa nije izvršeno). Jedan prolazni DB/D-Bus tajmaut ubija broker/authority, a `Restart=no` — ručni restart + karantin kanala.
- `request_id` se validira ali ne pamti; zaštita od replay-a stoji na DB fence-u/generaciji i stanju zapisa (stari Start → odbijen, test `test_stale_start_and_wire`), nonce authority-ja je jednokratan u DB-u. Dovoljno za jednog privilegovanog klijenta; nije klasična replay lista.
- TOCTOU: preostao je prozor između drugog authority odgovora i `StartUnit` (ms). `StartUnit(fail)` na već aktivnom unit-u ne podiže grešku; `settle` ga hvata uslovom `current.invocation != obs.invocation`, ali bi tuđe (root) pokretanje u tom prozoru bilo upisano kao naše. Samo root/polkit može; **ne može se potvrditi bez VM-a**.
- Ne proglašavam OS garancije dokazanim: sve gore je ponašanje koda sa dvojnikom (`Manager`), ne systemd-a/polkit-a/kernela.

## 6. R-5 · Systemd backend — APPROVED WITH CONDITIONS
Ugovorni test (`test_contract`) vrti isti scenario nad `SimulatedBackend`, `DiskSimulation` i `SystemdBackend` (prazan slot, Start, dupli Start → greška, pogrešan identitet, Stop, izlaz) ✓; dodatno adopt/restart/disable, fence, identitet. Moje potvrde: drugi Start dok proces postoji → odbijen (record + `vacant()`), dok pending job postoji → odbijen (`pending` ≠ 0 nije vacant), dok je unit „deactivating" bez job-a → `unstable unit`; lease se ne oslobađa dok dokaz ne postoji (drain test). Gio/D-Bus adapter čita `LoadUnit` + `GetAll` (Unit/Service) + `ListJobs`, proverava Id, LoadState, FragmentPath, nema drop-in-ova, `User=kl-gw01`, cgroup `/system.slice/kliper-gw@01.service` (ispravno zbog `Slice=system.slice`), MainPID ∈ `cgroup.procs`, i čita kernel UDP tabelu sa UID 24201 u authority netns-u.
Nedostaci implementacije (rešivi bez VM-a): D-1, D-1b, D-2, D-3 gore; `require()` baca uvek istu poruku „unverified slot" — u prvom laboratorijskom pokretanju neće se videti **koja** provera je pala (preporuka: kod razloga bez tajni u log/audit).
Samo VM može potvrditi: JobRemoved stvarno stiže u glavnom kontekstu, polkit pravilo, cgroup.events/populated, PID reuse nije relevantan (cgroup+InvocationID), kernel bind pod `RootDirectory`, ListJobs/`Job` svojstvo, ponašanje `StartUnit(fail)` na aktivnom unit-u, `ExecMainStatus` za nikad pokrenut unit.

## 7. P-2 · Laboratorijski paket — APPROVED WITH CONDITIONS
Ispravljeno u odnosu na prošli pregled: broker `ReadWritePaths=/run/kl-broker` (+tmpfiles `2750 kl-broker kl-ipc`); `publish()` radi `fchown/fchmod 0640` grupe kl-gw01 (supervisor ima SupplementaryGroups kl-gw01); odvojene tajne (`LoadCredential` po servisu, supervisor nema authority DSN, broker nema DB/API tajne); postoje authority, reader i source unit-i (sedam jedinica); polkit pravilo samo za `kl-broker`, `manage-units`, `kliper-gw@01.service`, verb start/stop; ostatak NO. UID/GID iz README-a se poklapaju sa konstantama u `lab_service.py` (24102/24103/24105; kl-ipc 24110; kl-proof 24111). `render.py` odbija `Requires/Wants/BindsTo/Upholds/[Install]` — nema automatskog Start-a; u jedinicama nema `[Install]`.
`systemd-analyze verify --man=no` na scratch renderu (systemd 255.4 na hostu): **tačno 5 poruka, sve „Command … is not executable"** (`venv/bin/python` ×3, `kliper-gateway`, `mediamtx`) — **nema dodatnih grešaka**. Napomena: za `kliper-gw@01` putanja važi unutar `RootDirectory`, pa verify ne može da je potvrdi.
Uslovi/otkrića koji mogu zaustaviti laboratoriju:
- **A-3:** Alpine rootfs nema `/config` ni `/output` (proveren `docker save` sloj), a unit ih `BindReadOnlyPaths/BindPaths` montira u **read-only** `RootDirectory`; tačke montiranja moraju biti napravljene i ući u odobreni inventar pre read-only montiranja (README to samo pominje). Isto: `/proc`, `/sys`, `/dev`, `/tmp`, `/var/tmp`, `/run` postoje.
- Authority/supervisor/broker koriste `RestrictAddressFamilies=AF_UNIX`: PostgreSQL mora biti isključivo preko Unix socket-a (README to već traži; DSN u tom obliku nije proveren).
- `kliper-mtx.service` je slabije ojačan od ostalih (bez `UMask`, `LimitCORE` ✓, ali bez `InaccessiblePaths`, bez `ReadWritePaths` provere), MediaMTX 1.21.2 i šema (`pathDefaults`, moq, hash lozinke) i dalje nisu pokrenuti — `AF_NETLINK` nije dozvoljen, što Go runtime/WebRTC može tražiti (isključiti WebRTC; proveriti u VM-u).
- Reader unit preuzima samo master playlistu → ne dokazuje segmente; za to postoji zaseban postupak u README (≥3 segmenta, ffprobe).
- Uninstall/rollback postoji u README kao proza (journal.jsonl prazan; skripte ne postoje). Za jednokratni VM sa snapshot-om to je dovoljno.

## 8. VM i memorijski budžet
Host: 8 niti, vmx, KVM dostupan, 13 747 MiB MemAvailable, 840 GiB; `qemu-system-x86_64`, `qemu-img`, `virsh`, `virt-install` **nisu instalirani** (preflight). Profil 2 vCPU / 4096 MiB / 20 GiB: zbir plafona 320+640+128+128+256+192+64+512+256+1024 = **3520 MiB**, rezerva **576 MiB** — tačno. To su `MemoryMax` plafoni (realna potrošnja niža); disk 8+4+2+2+4 = 20 GiB bez slobodnog prostora iznad rezerve. Za jedan kanal bez GPU/DVR/File Sink dovoljno; ne tražim kapacitet za deset kanala. Direktan QEMU/KVM sa `-nic none`, bez deljenih direktorijuma, Docker socketa i dev stack-a je u skladu sa zahtevima.
Praznina: **PostgreSQL 18.7 nije u Ubuntu 24.04** (nosi 16); „offline paket" iz README-a nije opisan. Najkraći postupak: sastaviti ga u privremenom `ubuntu:24.04` kontejneru (sopstveni resurs) `apt-get --download-only` + PGDG, zabeležiti SHA-256 svih `.deb`, spakovati `genisoimage`-jem (već instaliran) u read-only ISO, i tek taj ISO priključiti VM-u.

## 9. Artefakti — NISU potvrđeni (nepromenjeno)
Nedostaje: potpisan/atestiran OCI manifest sa nezavisnim poreklom; layer digest-i; inventar rootfs iz dva nezavisna raspakivanja; ELF sha256 gateway-a sa `test-hooks=0` (label nije dokaz); MediaMTX binar sa hash-om i verzijom; `artifact.json` je i dalje sve `null`/NO-GO.
**Moj pregled `artifact_check.py` (nad lokalnom slikom `phase1a2-local`, samo čitanje):**
- **A-1:** `candidate()` očekuje `platform` u `index.json`; `docker save` (containerd store) daje **ugnežden index** bez `platform` → `ValueError: not enough values to unpack`. Skripta ne može da obradi taj raspored (ponašanje buildx `type=oci` nisam izvršavao).
- **A-2:** `inventory()` odbija **pravi Alpine rootfs** (`ValueError: outside root`): 310 apsolutnih symlink-ova (npr. `/bin/mkdir → /bin/busybox`), a `path.resolve()` se razrešava na hostu. Treba razrešavati u odnosu na koren.
Najkraći bezbedan put: (1) ispraviti A-1/A-2 + test; (2) iz `git archive 1076155` (ili novog SHA posle D-fix-a) napraviti **dva** build-a istog Dockerfile-a (`ENABLE_TEST_HOOKS=0`, `GATEWAY_SOURCE_SHA` = pun SHA) i uporediti ELF sha256; (3) MediaMTX: binar izvući iz već pinovane slike `bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4…` (sadržaj-adresiran) i uporediti sa `checksums` izdavačevog 1.21.2 izdanja; (4) vlasnik potpisuje hash-eve (self-attested, dovoljno za izolovanu laboratoriju; potpisana provenance je zahtev za produkciju). Ne praviti artefakt pre odluke o GW-SRT-1.

## 10. GW-SRT-1 — preporuka vlasniku
Dijagnostika postoji: `race.c` pri neuspelom connect-u ispisuje `srt_getlasterror`, poruku i `srt_getrejectreason` (+ naziv), a poruka asercije u testu sada uključuje `detail`, stdout i stderr — sledeći pad više neće biti prazan. Preporuka: **vlasnik MOŽE formalno prihvatiti preostali rizik isključivo za izolovani jednokanalni laboratorijski test** (uzrok nepotvrđen; 0/30 lokalno kod mene, 1/5 kod Codex-a, 0/4 CI; najgori ishod je ograničeno odbijanje ≤4 s bez mešanja sadržaja; lab-Start ne koristi brzi reconnect). Uslovi: zapis „lab-only, ne produkcija", dijagnostika ostaje, ponovljen pad = stop i instrumentisana kampanja. Produkcioni pilot je zasebna odluka.

## 11. Najmanji obim lab-only REST adaptera (nije implementiran, 501 ostaje)
1. Zamena tela `start/stop/restart` (`app.py:242-253`) pozivom postojećeg `lifecycle.enqueue_operation` (već GRANT-ovan `kl_api`) **samo kad je lab profil uključen** i API sluša isključivo 127.0.0.1 i proces je u gostu (markeri `/etc/kliper-lab/verified-artifact` + boot ID; inače 501); `Idempotency-Key`, `If-Match` iz GET-a, 202 + `operation_id`.
2. Isti odgovor 501 za slotove ≠ 1 i za konfiguracije van lab ograničenja (već u `validate`/`eligible`).
3. Bez novih ruta za dokaz/oslobađanje karantina (ne postoje; tako treba da ostane).
4. Testovi: odbijanje van gosta, bez tokena 401, pogrešan slot, ponovljen ključ idempotentan, i jedan end-to-end sa twin-om.
5. U tom obimu potvrditi: PID, InvocationID, cgroup, bind i `applied_revision` (status `source=systemd`, `listening`), zatim sintetički SRT Caller (`kliper-source`), autentikovan HLS, Stop, prazan cgroup + slobodan UDP + potrošen dokaz, ≥4 sveža ciklusa bez ponovnog starta.

**Vizuelni pregled bez javnih portova (najjednostavnije):** u gostu `ffmpeg -i http://10.63.2.1:8888/ch01/index.m3u8 -t 20 -c copy clip.mp4` iz `kl-reader` netns-a (isti kredencijal), `sha256sum clip.mp4`, zatim `dd` fajla na **drugi virtio disk** (`export.img`, raw, 64 MiB, dodat u QEMU samo za ovo). Posle gašenja gosta host čita prvih N bajtova iz `export.img` običnim Python/`dd` (bez mount-a, bez root-a), proverava SHA-256 sa konzole i reprodukuje lokalnim plejerom; fajl tretirati kao neprovereni ulaz (naš sintetički A/V izvor). Alternativa sa host loopback port-forward-om (`hostfwd=127.0.0.1`) menja README zahtev „host nema HLS listener" i ne preporučujem je za prvi test.

## 12. Odluke
| Stavka | Odluka |
|---|---|
| G-1 | **APPROVED WITH CONDITIONS** |
| G-2 | **APPROVED WITH CONDITIONS** |
| G-3 | **APPROVED WITH CONDITIONS** |
| Migracija 005 | **APPROVED** |
| R-4 implementacija | **APPROVED WITH CONDITIONS** |
| R-5 implementacija | **APPROVED WITH CONDITIONS** |
| P-2 | **APPROVED WITH CONDITIONS** |
| Clean Code | **APPROVED WITH CONDITIONS** (dugačke `Authority.check`/`Broker.handle`; opšta poruka `unverified slot`; ostalo čisto, ruff čist) |
| Technical Documentation | **APPROVED WITH CONDITIONS** (dodati postupak za trajni karantin, razliku systemd/supervisor restarta, A-1/A-2/A-3, PG 18 offline paket) |
| **Phase 1B.2.4 ukupno** | **APPROVED WITH CONDITIONS** |
| Git integracija | **APPROVED WITH CONDITIONS** (nema tehničke blokade; lab kod nije dostupan preko API-ja; uslov: D-1…D-3, A-1…A-3 upisani kao otvoreni, odobrenje vlasnika, zelen CI na integrisanom SHA) |
| GW-SRT-1 prihvatanje rizika za laboratoriju | **APPROVED WITH CONDITIONS** (§10) |
| Izgradnja artefakata | **APPROVED WITH CONDITIONS** (posle formalne odluke o GW-SRT-1 i ispravke `artifact_check`) |
| Instalacija QEMU/KVM alata | **APPROVED WITH CONDITIONS** (vlasnikovo odobrenje, `apt -s` pregled, samo `qemu-system-x86` + `qemu-utils` sa `--no-install-recommends`) |
| Provisioning izolovanog VM-a | **APPROVED WITH CONDITIONS** (samo prazan gost + osnovni snapshot; uslovi: offline PG 18 paket, vlasnikovo odobrenje, bez Start-a) |
| Aktiviranje lab-only REST adaptera | **CHANGES REQUIRED** (ne postoji; obim §11) |
| **Prvi stvarni Start** | **CHANGES REQUIRED** (D-1, D-1b, D-2, D-3, verifikovan artefakat, MediaMTX, REST adapter, nezavisna provera ispravki) |
| Shared-server pilot | **CHANGES REQUIRED** (blokiran) |

## 13. Blokade po fazi
- **Pre merge-a:** nijedna tehnička; dokumentacija (D-nalazi kao otvoreni), odobrenje vlasnika.
- **Pre instalacije QEMU / pravljenja praznog VM-a:** vlasnikovo odobrenje; plan offline paketa (PG 18).
- **Pre izgradnje artefakta:** odluka o GW-SRT-1; A-1/A-2 ispravljeni ili ručna provera; izvor MediaMTX binara.
- **Pre prvog stvarnog Start-a:** D-1, D-1b, D-2, D-3 (kod + testovi + kratka nezavisna provera); A-3 mount tačke u odobrenom inventaru; verifikovan artefakat; lab-only REST adapter; potpisan inventar; negativni OS testovi (UID, polkit, netns, egress, mount, tajne) — **prirodan deo VM faze**: JobRemoved, polkit, cgroup, bind pod RootDirectory, TOCTOU, MediaMTX šema.
- **Pre deset kanala:** merenje na više vCPU/RAM, više slotova u authority/broker, deset nezavisnih unit-a.
- **Pre produkcije:** potpisana provenance, review svih OS granica, zasebna odluka za GW-SRT-1, pilot-odobrenje.

## 14. Najkraći bezbedan put do prvog vizuelnog Live testa
1. Vlasnik odobrava merge + formalno prihvata GW-SRT-1 za lab.
2. Mali kod-paket: D-1/D-1b (vacant dokaz preko fence-a, Stop usvaja InvocationID), D-2 (širi skup izuzetaka u `serve`, bez gašenja servisa), D-3 (LIMIT po fazi, bez trenutnog karantina), poruke razloga; ispravka `artifact_check` (A-1/A-2) + mount tačke (A-3); kratka nezavisna provera tog diff-a (ovo je ono što ponovo gledam).
3. Artefakti: dva build-a, ELF hash, MediaMTX iz pinovanog digest-a, vlasnikov potpis hash-eva.
4. Vlasnik odobrava QEMU instalaciju; offline ISO sa paketima; prazan gost + snapshot.
5. U gostu: preflight, sysusers/tmpfiles dry-run, `systemd-analyze verify` (mora biti potpuno uspešan), polkit/netns/nft provere, negativni testovi.
6. Lab-only REST adapter, jedan autorizovan Start slota 01, izvor, HLS, export.img klip → gledanje na hostu, Stop i provere.
Ne ponavljati prethodne revizije; ne prelaziti preko reboot-a u prvoj sesiji.

## Dokazi
`phase1b2.4-evidence/`: `src/` (059a4a7), `base/` (1076155), `probe_b24.py`, `probe-ab-c.log`, `probe-adefg.log` (d2 greška u ovom logu je moj raniji redosled; ispravljen u `probe-de1.log` sa d2/d3/e1), `probe-h.log`, `control-plane-tests-059a4a7.log`, `*-before/after.txt` (Docker stanje).
