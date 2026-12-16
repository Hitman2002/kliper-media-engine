# Phase 1B.2.5 · Lab spremnost i priprema prvog Live testa

## B2 · konačna granica poverenja · 16.12.2026.

[Ciljana revizija na c12b606](reviews/phase1b2.5-pr10-b1b2-codex-2026-12-16.md) (original): B1 APPROVED, B2 CHANGES REQUIRED. Argument `--clean-env` je bio prihvatan kao dokaz očišćenog okruženja, pa je uz nasleđenu funkciju `cat` pogrešan gost prolazio. [Dokazi recenzenta](evidence/phase1b2.5/codex-b1b2/).

Nova granica, ista u sve četiri skripte:

- Ne veruje se nijednom argumentu, promenljivoj ni funkciji pozivaoca. Argument `--clean-env` više ne postoji.
- Jedini dokaz čistog procesa je zapis kernela: `/proc/$$/environ` je tačno `HOME=/root`, a `/proc/$$/cmdline` je `/bin/bash --noprofile --norc -p -- skripta argumenti`. Inače se skripta ponovo pokreće tako. `-o privileged` sam nije dovoljan jer ga `SHELLOPTS` može postaviti.
- Do tada se koriste samo ključne reči, dodele, preusmerenja i `exec` u POSIX režimu. Prekid je greška ekspanzije koju funkcija ne može presresti.
- `source`, čitanje sa stdin-a, `bash -c` i `sh` se odbijaju. Shebang je `#!/bin/bash -p`. `guest.sh` čita identitet apsolutnim putanjama.

| Proba na pogrešnom gostu, c12b606 | Pre | Posle |
|---|---|---|
| Funkcija `cat` + `--clean-env` (nalaz recenzenta) | packages, application, runtime rc=0 sa upisima, database rc=1 sa upisima | rc različit od 0, nula naredbi i upisa |
| `BASH_ENV` sa `enable -n exec …` (nađeno pri ispravci) | packages, application, database rc=0 sa upisima | isto odbijeno |

[Regresije](../control_plane/tests/test_installation.py): po skripti 19 ranijih i 26 novih negativnih slučajeva (ukupno 180) i 7 pozitivnih (28), sve u kontejneru bez mreže sa dvojnicima. Svaki negativni: rc različit od 0, reached=0, mutations=0, files=0.

**Granica zaštite.** Kod koji pozivalac izvrši u svojoj root ljusci pre skripte (`BASH_ENV`, trap) može sam menjati sistem i nijedna skripta to ne sprečava. Provere garantuju da instalater ne nastavlja na osnovu onoga što je pozivalac podmetnuo. Instalacija u gostu nije izvršena.

## B1 posle nezavisne revizije

[Revizija na 2b7d6fc](reviews/phase1b2.5-pr10-codex-2026-12-16.md): `systemd-sysusers` je dobijao relativnu putanju (rc=1). Sada dobija proverenu `/mnt/app/slot/kliper.conf`, uz `--dry-run` pre prvog upisa. Test koristi `systemd 255.4-1ubuntu8.17` iz gosta. Ciljana revizija je ispravku prihvatila.

## Ispravke posle autorske provere · 16.12.2026.

[Originalni izveštaj](reviews/phase1b2.5-acceptance-2026-12-16.md) je **autorska tehnička provera** na 78debd5d6e8d5d2675796e950b0862cacf5c259f. Za nezavisno prihvatanje potreban je drugi recenzent. Izvorni [probe-b25.log](evidence/phase1b2.5/remediation/probe-b25.log) ostaje sačuvan. Status OK u istraživačkoj probi znači samo da je proba završena. Porediti polja posle Stop-a u [pre](evidence/phase1b2.5/remediation/before.log) i [posle](evidence/phase1b2.5/remediation/after.log).

| Proba | Pre | Posle |
|---|---|---|
| a · bind nije stigao, izlaz | claimed | succeeded |
| b · potvrda izgubljena, izlaz | claimed | succeeded |
| c · proces živ | succeeded | succeeded |
| d · samo authority beleži adopt | claimed | succeeded |
| e · oba zapisa odsutna | succeeded | succeeded |
| f · restart gosta pre bind | claimed | succeeded |

Svih šest završava bez runtime generacije i karantina. Neuspeh komunikacije sam ne oslobađa port. Broker ponavlja samo potvrdu živog identiteta. Za prazan slot authority ponovo posmatra PID, cgroup, Job i UDP, proverava cilj, kanal, boot, aktuelnu komandu i token. Na novom boot-u zahteva eksplicitni Stop. Migracija 006 već vezuje dokaz za operaciju i beleži njegovo korišćenje u auditu. 001–006 i gateway stablo su nepromenjeni. Regresije proveravaju i novi autorizovani Start na dvojniku, odbijanje pogrešne invokacije i ponovno usvajanje iste aktivne invokacije.

- F-3. Raniji paket od 270 deb-ova [nije rešio zavisnosti](evidence/phase1b2.5/remediation/sim-lab.txt). Novi KLIPER_DEPS je napravljen na [tačnom inventaru](evidence/phase1b2.5/remediation/guest-status.sha256), 475 instaliranih paketa. Samo lokalni file izvor u [simulaciji](evidence/phase1b2.5/remediation/offline.sim), rc=0, 200 novih, 43 nadogradnje, nula uklanjanja i nerešenih zavisnosti. [Potpisi](evidence/phase1b2.5/remediation/signatures.log), [243 SHA-256 i izvori](evidence/phase1b2.5/remediation/manifest.tsv), [manifest ISO-a](evidence/phase1b2.5/remediation/KLIPER_DEPS.manifest), 18/18 zaključanih wheel-ova i pip dry-run bez mreže.
- F-4. [Vodič](lab-installation.md) i KLIPER_APP obuhvataju izvor na SOURCE_SHA, migracije, offline venv, OCI, SquashFS, MediaMTX, sintetički MPEG-TS H.264/AAC, profil 01 i deset ručnih jedinica. Hash medija i spisak fajlova dostavljaju se posebno zbog samoreferencije. Proveren je format jedinica u privremenom systemd root-u sa zamenama za putanje programa. Provera pravih izvršnih fajlova je obavezna u gostu.
- F-5. [Payload](evidence/phase1b2.5/remediation/payload.sha256) vezuje 531 stavku inventara za read-only SquashFS. LabGate proverava mount, loop backing file, celu sliku, inventar, loader, linkove, biblioteke i izvršne fajlove. [Sigstore dokaz izdavača](evidence/phase1b2.5/remediation/bundle.json) za MediaMTX potvrdila je autorska provera, release.yml@refs/tags/v1.21.2, commit 914e3953. Ponovo upoređeni subject, checksums.sha256, arhiva i binar. Tri jednake lokalne gateway gradnje ne dokazuju poreklo.
- F-6. Pročitani lanac i hash zamrznute baze se poklapaju. Skripte fiksiraju uređaje, -nodefaults, hash baze i zavisnosti. Drugi digest dolazi iz odvojene primopredaje.
- Izvršeno lokalno 138/138 kontrolnih i 79/79 razvojnih testova, PostgreSQL 18.7 u privremenom označenom kontejneru. D-Bus i procesi su modelovani. Nema izmene gosta, stvarnog Start-a ili potvrde prikaza i zvuka. Otvoreni su OS testovi, vremenski budžet od 100 ms, gateway provenance, GW-SRT-1 i nezavisna revizija. PR ostaje draft, shared-server pilot blokiran.

## Nezavisno ponavljanje

1. Uporediti diff sa 78debd5 za gateway i control_plane/migrations. Ponoviti Channel Manager CI na posebnom označenom PostgreSQL 18.7 sa development proverama. U istom izolovanom okruženju dodati control_plane/tests i docs/evidence/phase1b2.5/remediation na PYTHONPATH. Pokrenuti python -m unittest sa imenima probe_b25.Probe.test_a… do test_e… i probe_b25.Reboot.test_f… iz probe_b25.py. Probe pokretati nad zasebnom svežom bazom, ne nad bazom iz prethodnog Python procesa, jer drugi procesni ključ obara readiness. Proveriti sadržaj svih šest after_stop zapisa i regresije u test_systemd.py.
2. Proveriti spoljne hash-eve ISO-a, SOURCE_SHA, SHA256SUMS i poređenje sa git archive. Iz lokalne kopije DEPS pokrenuti python3 lab/media/provenance.py PUTANJA i uporediti manifest.tsv. U svež prazan direktorijum kopirati debs i originalni guest-dpkg-status sa potvrđenim hash-om. Pokrenuti bash lab/media/resolve.sh DIREKTORIJUM offline. Uporediti Inst i Conf sa offline.sim. Režim online koristi nove potpisane indekse i može dati druge verzije.
3. Iz APP izvući runtime.sqfs i candidate.json. Pokrenuti unsquashfs -pf tree.pseudo runtime.sqfs pa python3 -m lab.media.check_tree tree.pseudo candidate.json. Iz OCI layout-a ponoviti lab.media.runtime i porediti inventar. Ne izvršavati gateway. Ponoviti Sigstore proveru prema identitetu izdavača i proveriti zasebnu odluku o gateway poreklu.
4. Pregledati skripte, odsustvo markera, odbijanje stranih putanja i nepoznate baze, četvorostruki uslov LabGate, razdvojene UID i zabranu aktivacije. [Provere u gostu](lab-installation.md) zahtevaju sledeće odobrenje.

## Integrisana osnova

[PR #9](https://github.com/Hitman2002/kliper-media-engine/pull/9) (doc commit 61c986f) spojen običnim merge commit-om `c3f421661ea303335aee9c9b04331e8dff994dab`. Oba workflow-a su uspešna na tom SHA. Grane su očuvane. Ova grana: `feature/phase1b2-lab-readiness`. Ne spajati je bez ciljane nezavisne potvrde. Stvarni gateway, REST Start protiv procesa i shared-server pilot nisu aktivirani.

## D-1 do D-3

| Nalaz | Izmena | Dokaz (dvojnik i izolovani PostgreSQL, ne OS) |
|---|---|---|
| D-1 | Migracija [006](../control_plane/migrations/006_vacant_proof.sql): `certify_vacant`, osnova `vacant` u auditu. Stop posle neuspelog Start-a dobija dokaz praznog slota od authority-ja | Neuspeo job, odbijen StartUnit, job pre pokretanja. Lease ostaje do Stop-a. Pending job, PID, cgroup ili bind odbijaju dokaz. Posle čišćenja novi Start |
| D-1b | Authority usvaja nezabeleženu invokaciju fiksnog unit-a (`adopt`). Izgubljeni `bind` se ponavlja idempotentno. Fence se posle odbijanja pre dispatch-a označava `abort` | Pad pre evidencije, Stop i nastavak bez drugog StartUnit-a. Drugi boot se ne usvaja |
| D-2 | `serve` odgovara zatvorenim kodom (`unavailable`, `refused`, `identity`) bez poruka. Ledger ponovo otvara izgubljenu sesiju. `poll_loop` preživljava grešku i ponovo registruje worker-a uz ograničen backoff | psycopg timeout i gubitak sesije, RuntimeError, klasa nalik GLib.Error, pogrešan zahtev. Sledeći zahtev prolazi |
| D-3 | `Unavailable` ne stavlja karantin, svežina od 15 s daje unreliable. `IdentityMismatch` i dalje daje karantin `identity`. Stroga granica 100 ms ostaje za start/stop/certify/refresh, 500 ms za čitanje | Spor i nedostupan authority, kasni odgovor za Stop, stare telemetrije i oporavak |

Force-clear ne postoji. Preostali ograničeni slučajevi:

- Aktivan unit bez fence-a i zapisa ne može se usvojiti. Ostaje karantin, a oporavak je povratak snapshot-a.
- Odbijen ili neizvestan Start završava karantinom. Operater mora poslati Stop. Automatsko ponavljanje ne postoji.
- Gio/D-Bus, JobRemoved, stvarni GLib.Error, polkit i kernel bind nisu provereni uživo.

## Artefakti

[artifact_check.py](../lab/review/artifact_check.py) čita OCI layout sa ugneždenim indeksom, odbija docker save arhivu, slojeve čita kao podatke sa whiteout semantikom, linkove razrešava unutar rootfs-a i dodaje prazne `/config` i `/output`. Postupak: [build_artifacts.sh](../lab/review/build_artifacts.sh).

| Stavka | Rezultat |
|---|---|
| Dve gateway gradnje (`--no-cache`, prihvaćeni SHA 059a4a7) | Identičan manifest `ab6f5a48…` i config `1e02deb3…` |
| ELF | `fe7287f8…`, interpreter musl, libsrt 1.5.3-r0, jansson 2.14-r4, musl 1.2.5-r0 |
| Izvedeni runtime rootfs | `7aff1ed1…`. Jedna normalizacija: `etc/network/if-up.d/dad` 0775 → 0755 |
| MediaMTX 1.21.2 | Binar `0ffb7f18…` isti u pinovanoj slici i release arhivi. Lab konfiguracija prolazi `--validate-conf` |
| OCI provenance | **Nije potvrđen**: gradnje nemaju attestation, a release checksum je sa istog izvora |

Puni podaci: [artifact-candidate.json](evidence/phase1b2.5/artifact-candidate.json), [MediaMTX](evidence/phase1b2.5/mediamtx-1.21.2.txt). Gateway ostaje NO-GO do odluke o poreklu. U gostu uporediti hash montiranog SquashFS-a.

## Istorijski offline paket · odbijen, ne koristiti

PostgreSQL `18.7-1.pgdg24.04+5` sa zavisnostima i lab alatima (python3-gi, polkitd, nftables, curl, ffmpeg, mpv, alsa-utils), 270 .deb i 18 wheel-ova, izgrađeno u privremenom Ubuntu 24.04 kontejneru. PGDG ključ `B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8`. [Manifest sa SHA-256](evidence/phase1b2.5/offline-package-manifest.json). ISO `kliper-offline-pg18.iso` SHA-256 `faf1254bca3bb0860e44abcd0fe11173b2b01da0959db77299551617d3ac7685` u privatnom direktorijumu. Instalacija u gostu nije proverena. Pre instalacije PostgreSQL-a postaviti `create_main_cluster = false` u `/etc/postgresql-common/createcluster.conf`.

## Lab-only REST adapter

`POST /api/v1/channels/{id}/start` i `/stop` (202, `Idempotency-Key`, `If-Match` za Start) i `GET /api/v1/operations/{id}`. [LabGate](../control_plane/lab_gate.py) traži zahtev `KLIPER_LAB_LIFECYCLE=1` **i** root-owned `/etc/kliper-lab/guest.json` vezan za machine-id **i** QEMU hypervisor **i** verifikovan artefakt. Slot 2–10 dobija 403. Restart i sve van lab gosta daje 501. [OpenAPI](openapi.json). Testiran samo sa simulacijom.

## Host, QEMU i VM

Preflight 16.12.2026: 8 niti, vmx, KVM dostupan, 13660 MiB MemAvailable, 838 GiB. Pre instalacije je `apt -s` za `qemu-system-x86 qemu-utils qemu-system-gui` sa `--no-install-recommends`: 18 novih paketa, 0 nadogradnji i 0 uklanjanja. `qemu-system-common` donosi `qemu-bridge-helper` sa privilegovanim bitom. Skripte ga ne koriste (`-nic none`).

Ubuntu 24.04.5 live-server ISO: `SHA256SUMS` potpisan ključem `8439 38DF 228D 22F7 B374 2BC0 D94A A3F0 EFE2 1092`, očekivani SHA-256 `97f3d7ff…`.

Vlasnik je instalirao `qemu-system-x86 qemu-utils qemu-system-gui` 8.2.2 (`1:8.2.2+ds-0ubuntu1.20`).

**VM `kliper-lab-01` je kreiran** (UUID `5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01`, 2 vCPU, 4096 MiB, 20 GiB, KVM, bez mrežne kartice i deljenja). Ubuntu 24.04.5 (`ubuntu-server-minimal`) instaliran je offline iz ISO-a, bez Media Engine servisa. ISO SHA-256 je proveren prema potpisanoj listi.

| Disk (u `~/Projects/kliper-lab-vm/disk`) | Stanje |
|---|---|
| `base.qcow2` | Početni snapshot, read-only, SHA-256 `ba9fbd800b49c53291fe488d40f8e26e4901b79a798be55d0e9545104a2c7043`, `qemu-img check` čist |
| `lab01.qcow2` | Čist overlay nad bazom |
| `lab01.*.qcow2.old` | Overlay prvog probnog boot-a, sačuvan |

Provereno: boot do prijave za ~40 s, `info network` prazan, ACPI gašenje, `40-rollback.sh`. Prijava i instalacija offline paketa nisu probani. Korisnik `klab`, lozinka u `~/Projects/kliper-lab-vm/secrets/klab-password`.

Ispravke tokom instalacije: `updates: none` nije važeća vrednost, `systemd-networkd-wait-online` je maskiran jer gost nema mrežu, ispravljena je putanja offline ISO-a u `30-run.sh`. [lab/vm](../lab/vm): `00`, `10`, `20` za novu bazu, `30-run.sh` za rad, `40-rollback.sh` za povratak. Host promene: samo instalirani QEMU paketi.

## Prvi vizuelni Live test (plan)

Aktuelni postupak je u [vodiču, korak 5](lab-installation.md): `mpv` u `kl-reader` čita autentikovani HLS dok stream traje. Nema dodatnog export diska. Nije izvršeno.

## Istorijski testovi pre ispravki

control_plane 126/126 i dev 79/79 na PostgreSQL 18.7 u privremenom označenom kontejneru, Ruff check i format čisti. Checksum 001–005 nepromenjen, 006 je nova. Test restore-a sada obuhvata `kl_authority`.

## Raniji plan · zamenjen vodičem lab-installation.md

1. Proveriti hash baze. Po potrebi `40-rollback.sh`.
2. `30-run.sh`, u gostu instalirati offline paket i identitete po [lab/review](../lab/review/README.md), `materialize` rootfs-a, uporediti `inventory` sa `7aff1ed1…`, pa root-owned `verified-artifact` i `guest.json`.
3. Negativne provere: adapter van gosta 501, pogrešan artefakt 501, `systemd-analyze verify`, mrežna izolacija.
4. Tek uz posebno odobrenje: jedan `Start` slota 01, izvor, HLS u `mpv`, `Stop`, provera praznog cgroup-a, porta i audita.
