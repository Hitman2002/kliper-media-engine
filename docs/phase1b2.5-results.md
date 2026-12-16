# Phase 1B.2.5 · Lab spremnost i priprema prvog Live testa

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

Puni podaci: [artifact-candidate.json](evidence/phase1b2.5/artifact-candidate.json), [MediaMTX](evidence/phase1b2.5/mediamtx-1.21.2.txt). Odluka ostaje **NO-GO** do potpisa vlasnika. `materialize` je proveren samo u testu bez root-a. Ponoviti u gostu i uporediti hash.

## Offline paket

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

U QEMU prozoru, bez mreže i bez host portova. U gostu, unutar `kl-reader` namespace-a, `mpv --vo=drm --ao=alsa` čita autentikovani HLS sa MediaMTX-a (kredencijali iz privatnog fajla, ne u argv). Zvuk ide preko emuliranog Intel HDA na host PipeWire. Za dokaz: kratak snimak upisati na `export.img` (drugi virtuelni disk), ugasiti gosta, pa na hostu pustiti `ffplay`. Fajl iz gosta tretirati kao nepouzdan ulaz. Nije izvršeno. Prikaz preko DRM-a i zvuk treba potvrditi pri prvom pokretanju.

## Testovi

control_plane 126/126 i dev 79/79 na PostgreSQL 18.7 u privremenom označenom kontejneru, Ruff check i format čisti. Checksum 001–005 nepromenjen, 006 je nova. Test restore-a sada obuhvata `kl_authority`.

## Redosled za naredni lab Start (posle nezavisnog prihvatanja)

1. Proveriti hash baze. Po potrebi `40-rollback.sh`.
2. `30-run.sh`, u gostu instalirati offline paket i identitete po [lab/review](../lab/review/README.md), `materialize` rootfs-a, uporediti `inventory` sa `7aff1ed1…`, pa root-owned `verified-artifact` i `guest.json`.
3. Negativne provere: adapter van gosta 501, pogrešan artefakt 501, `systemd-analyze verify`, mrežna izolacija.
4. Tek uz posebno odobrenje: jedan `Start` slota 01, izvor, HLS u `mpv`, `Stop`, provera praznog cgroup-a, porta i audita.
