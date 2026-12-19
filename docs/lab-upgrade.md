# Ciljana nadogradnja instaliranog laboratorijskog VM-a

Drugi alat, za zaštitu od automatskog recovery-ja posle ove nadogradnje, je u [phase1b2.10](phase1b2.10-recovery-guard-upgrade.md). Menja aplikacioni kod i jedinicu bez ponovne instalacije Ubuntu-a, PostgreSQL-a i zavisnosti. **Predlog. Nije primenjen na instalirani VM.** Svaka primena traži posebno odobrenje.

## Šta se menja

| Izvor | Odredište u gostu | Vlasnik i režim (pre i posle) |
|---|---|---|
| `control_plane/systemd_slot.py` | venv `site-packages/control_plane/`, `/opt/kliper-lab/control_plane/` | root:root 0444 |
| `control_plane/unit_broker.py` | ista dva mesta | root:root 0444 |
| `kliper-gw@01.service` | `/etc/systemd/system/` | root:root 0644 |
| `kliper-gw@01.service` | `/opt/kliper-lab/slot/` | root:root 0444 |

Režimi su posledica `lab/install/application.sh`: `cp -r` sa Rock Ridge medija zadržava režim sa medija, a `install -m644` piše 0644 u `/etc`. Medij daje 0444, osim fajlovima koji su u git-u izvršni: oni imaju 0555 (sedam skripti u `lab/review` i `lab/vm`). `BASELINE` traži upravo te režime. `control_plane/tests/app-67536ff.modes` beleži ih po putanji iz prihvaćenog APP ISO-a (`lab/upgrade/simulate/iso-modes.sh`), bez normalizacije. Ne menjaju se: baza, migracije, uloge, tajne, markeri, wheels, gateway ELF, SquashFS, mreža, nftables, polkit, bazni snapshot.

## Vezivanje za verzije

- Polazna verzija je `67536ff8f518830d272284f6617ec47658101650`: upisana je u samoj skripti, sa heševima šest odredišta. `BASELINE` u paketu dodatno potvrđuje sve ostale instalirane kod i slot fajlove.
- Ciljni `TARGET_SHA` i `PACKAGE_SHA256` (SHA-256 manifesta medija) zadaju se **spolja**, iz prihvaćene revizije. Vrednosti sa samog medija nisu dokaz.
- Paket sme sadržati samo tačno određen skup fajlova, a `MANIFEST` mora odgovarati fiksnom spisku odredišta.
- `upgrade.sh` počinje istim guard blokom kao instaleri i radi samo na odobrenom gostu.

## Koraci

1. **Posle prihvatanja revizije i odobrenja nadogradnje**, na hostu, iz checkout-a prihvaćenog commit-a:
   ```sh
   lab/upgrade/build.sh 67536ff8f518830d272284f6617ec47658101650 TARGET_SHA /novi/paket   # ispisuje PACKAGE_SHA256
   bash lab/media/disc.sh /novi/paket /novi/izlaz KLIPER_UPDATE
   sha256sum /novi/izlaz/KLIPER_UPDATE.iso /novi/izlaz/KLIPER_UPDATE.manifest           # manifest = PACKAGE_SHA256
   ```
2. **Rollback tačka**, dok je VM ugašen: `qemu-img check disk/lab01.qcow2`, zatim `cp --reflink=auto disk/lab01.qcow2 disk/lab01.pre-upgrade.qcow2.old` i `sha256sum` obe datoteke. Kopija sadrži bazu i tajne gosta i ostaje privatna.
3. Proveriti SHA-256 medija, pa pokrenuti gosta istim profilom kao `lab/vm/30-run.sh` (bez mreže), uz medij kao dodatni read-only CD (`index=1`).
4. U gostu, kao root, **na hladnom gostu** (posle boot-a ništa ne kreće samo, mrežni namespace-ovi ne postoje):
   ```sh
   systemctl start kliper-db.service
   mkdir -p /mnt/update
   mount -o ro,nosuid,nodev,noexec /dev/disk/by-label/KLIPER_UPDATE /mnt/update
   bash /mnt/update/upgrade.sh check TARGET_SHA PACKAGE_SHA256
   bash /mnt/update/upgrade.sh apply TARGET_SHA PACKAGE_SHA256
   ```
5. Provera posle primene:
   ```sh
   systemctl show kliper-gw@01.service -p KillMode -p NeedDaemonReload -p MainPID -p ActiveState
   sha256sum /etc/systemd/system/kliper-gw@01.service   # 4a3a65a0d828e6a743f141472bf6bef46cac44cf31d4ad080ad1dded34751491
   ```
   Zatim **samo korak 1** [procedure prvog testa](first-live-procedure.md) (priprema slota i baze, start kontrolnih servisa, `health/ready`, pouzdan `stopped`, slobodan UDP 12020), bez markera i bez Start-a.

## Šta skripta zahteva

Svaka provera traži uspešnu naredbu i očekivani odgovor. Izostanak dokaza zaustavlja rad sa izlazom različitim od 0.

- Pre prve izmene i pre prvog zaustavljanja servisa: paket i obe verzije; tip, vlasnik, režim i sadržaj svih fajlova; bez markera; gateway `inactive`/`failed`, bez procesa, posla i nepraznog cgroup-a; bez systemd poslova; UDP 12020 slobodan (na hladnom gostu: namespace `kl-gw01` dokazano ne postoji); baza aktivna i bez runtime zakupa; svaki kontrolni servis u poznatom stanju.
- Ponovljen `apply` i pogrešna polazna verzija odbijaju se bez ikakve promene. Zaključavanje paralelnog pokretanja koristi postojeći direktorijum `/root`, otvoren samo za čitanje, pa ne pravi lock fajl.
- Kompletna proverena rezervna kopija svih šest postoji pre prvog zaustavljanja. Ako ne može da se napravi, ništa se ne menja.
- Posle zaustavljanja servisa uslovi se proveravaju ponovo, neposredno pre prve zamene.

## Povratak i prekid

Stanje je u `/var/lib/kliper-upgrade/TARGET_SHA/`: `backup/`, `state` i `services`. Datoteka `services` postoji od trenutka pre zaustavljanja do potvrde da su servisi vraćeni. Dok postoji, `apply` se odbija.

- **Posle svakog prekida ili greške:** pokrenuti `kliper-db.service`, pa `bash /mnt/update/upgrade.sh rollback TARGET_SHA PACKAGE_SHA256`. Vraća svih šest fajlova sa vlasništvom i režimom, radi `daemon-reload` i podiže servise koji su bili aktivni. Sme se ponavljati.
- **Posle reboot-a** pre pokretanja kontrolnih servisa treba pripremiti slot (korak 1 procedure prvog testa), inače authority nema namespace i `rollback` prijavi da servis nije krenuo. Fajlovi su tada već vraćeni; ponoviti `rollback`.
- **Ceo disk (krajnja mera):** ugasiti gosta i vratiti `lab01.pre-upgrade.qcow2.old` na mesto `lab01.qcow2` (neispravan disk preimenovati, ne brisati). Gube se i promene baze nastale posle kopije.

## Proba u dvojniku

`lab/upgrade/simulate/run.sh APP.iso DEPS.iso TARGET_SHA NOVI_DIR` gradi paket (bez ISO-a), podiže jednokratni kontejner bez mreže (systemd kao PID 1, PostgreSQL 18.7 sa DEPS medija, instalacija iz APP medija istim komandama i režimima, stvarne kontrolne jedinice) i izvršava pun ciklus, odbijanja i prekide. CI izvršava istu skriptu sa zamenama za `systemctl`, `ip` i `runuser` (`control_plane/tests/test_upgrade.py`). Sa `CYCLE_ONLY=1` izvršava samo check, apply i rollback ciklus. Obe probe primenjuju režime sa medija po putanji. Nijedno nije izvršavanje u stvarnom gostu.
