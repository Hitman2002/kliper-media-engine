# Ciljana nadogradnja instaliranog laboratorijskog VM-a

Menja aplikacioni kod i jedinicu bez ponovne instalacije Ubuntu-a, PostgreSQL-a i zavisnosti. **Predlog. Nije primenjen.** Svaka primena traži posebno odobrenje.

## Šta se menja

| Izvor | Odredišta u gostu |
|---|---|
| `control_plane/systemd_slot.py` | venv `site-packages/control_plane/`, `/opt/kliper-lab/control_plane/` |
| `control_plane/unit_broker.py` | ista dva mesta |
| `kliper-gw@01.service` | `/etc/systemd/system/`, `/opt/kliper-lab/slot/` |

Ne menjaju se: baza, migracije, uloge, tajne, markeri, wheels, gateway ELF, SquashFS, mreža, nftables, polkit, bazni snapshot. `lab/review` kopija šablona u `site-packages` ostaje stara; ne koristi se pri radu. Ako se između dva commit-a promeni bilo šta drugo u instaliranom kodu, `build.sh` odbija da napravi paket i potreban je nov, pregledan spisak.

## Koraci

1. **Posle prihvatanja revizije**, na hostu napraviti paket iz commit-ova i jedan read-only medij:
   ```sh
   lab/upgrade/build.sh 67536ff8f518830d272284f6617ec47658101650 PRIHVACENI_SHA /novi/paket
   bash lab/media/disc.sh /novi/paket /novi/izlaz KLIPER_UPDATE
   ```
   Zabeležiti SHA-256 medija i `SOURCE_SHA`.
2. **Rollback tačka**, dok je VM ugašen: `qemu-img check disk/lab01.qcow2`, zatim kopija `cp --reflink=auto disk/lab01.qcow2 disk/lab01.pre-upgrade.qcow2.old` i `sha256sum` obe datoteke. Kopija sadrži bazu i tajne gosta, pa ostaje privatna.
3. Pokrenuti gosta istim profilom kao `lab/vm/30-run.sh` (bez mreže), uz medij za nadogradnju kao dodatni read-only CD (`index=1`). Provera heša medija na hostu pre pokretanja je obavezna.
4. U gostu, kao root:
   ```sh
   systemctl start kliper-db.service    # i ostale kontrolne servise po potrebi
   mount -o ro,nosuid,nodev,noexec /dev/disk/by-label/KLIPER_UPDATE /mnt/update
   sha256sum /mnt/update/SHA256SUMS     # uporediti sa vrednošću van gosta
   bash /mnt/update/upgrade.sh check
   bash /mnt/update/upgrade.sh apply
   ```
5. Provera: `health/ready`, `systemctl show kliper-gw@01.service -p KillMode` daje `mixed`, `sha256sum` jedinice odgovara `unit_sha256` iz [rezultata](phase1b2.7.1-results.md), slot `stopped`, UDP 12020 slobodan, markeri odsutni, spisak `nft` pravila nepromenjen.

`upgrade.sh` pre svake izmene traži: ispravne hešove paketa, bez markera, gateway bez procesa i poslova, slobodan UDP, bez runtime zakupa i da svako odredište ima tačno staru ili novu verziju (root, 0644). Zaustavlja samo supervisor, broker, authority i API koji su bili aktivni, i vraća ih. Baza i MediaMTX rade dalje.

## Povratak

- **Fajlovi (čuva podatke):** `bash /mnt/update/upgrade.sh rollback`. Vraća proverene kopije iz `/var/lib/kliper-upgrade/SHA/`, i posle delimične primene ili neuspelog starta servisa.
- **Ceo disk (krajnja mera):** ugasiti gosta i vratiti `lab01.pre-upgrade.qcow2.old` na mesto `lab01.qcow2` (neispravan disk preimenovati, ne brisati). Time se gube i promene baze nastale posle kopije.

## Provereno i neprovereno

`upgrade.sh` je izvršen u jednokratnom Ubuntu kontejneru sa zamenama za `systemctl`, `ip` i `runuser` (`control_plane/tests/test_upgrade.py`). U stvarnom gostu, sa pravim servisima, bazom i medijem, **nije izvršen**.
