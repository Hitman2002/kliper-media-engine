# Phase 1B.2.10 · drugi ciljani upgrade paket (laboratorijski profil bez automatskog recovery-ja)

Alat za primenu [zaštite iz 1B.2.9](phase1b2.9-results.md) (PR #17, spojen u `a188032`) i [authority sesije bez JIT-a](phase1b2.11-authority-jit.md) (PR #21, spojen u `22dabd8`) na VM koji je već ciljano nadograđen na `3581146`. **Alat je pripremljen i testiran. Nije primenjen na VM**, VM nije pokretan, ISO nije pravljen, Start nije poslat. Prvi (prihvaćeni) paket i njegov `upgrade.sh`/`build.sh` nisu menjani.

## Šta paket menja

| Izvor | Odredišta u gostu | Vlasnik i režim |
|---|---|---|
| `control_plane/worker.py` | venv `site-packages/control_plane/`, `/opt/kliper-lab/control_plane/` | root:root 0444 |
| `control_plane/slot_authority.py` (sa `SET jit=off`, PR #21) | ista dva mesta | root:root 0444, SHA-256 `ce109c5a9081ea18467ad5b97474f383b9c7eb0db7b5ba6d1297e51f4a944677` u obe kopije |
| `control_plane/lab_service.py` | ista dva mesta | root:root 0444 |

Šest ciljeva. Ne menjaju se baza, migracije, uloge, tajne, markeri, jedinica `kliper-gw@01.service`, gateway ELF, SquashFS, mreža, polkit ni APP/DEPS ISO.

## Alat

`lab/upgrade/recovery-guard/build.sh INSTALLED_SHA NEW_SHA NEW_DIR` i `upgrade.sh check|apply|rollback TARGET_SHA PACKAGE_SHA256`. Odvojeni su od prvog alata jer ovaj ima drugu polaznu verziju (`FROM=358114635bc544ada58913315ab4c11ea0542290`) i drugi spisak ciljeva. Zaštitni blok (guard) je isti kao u svim instalerima, a `guest.sh` isti kao u prvom paketu.

**Stvarni inventar gosta.** Gost posle prvog upgrade-a drži originalnu instalaciju (`67536ff`) za sve fajlove osim šest ciljeva prvog paketa, koji su na `3581146`. Zato `build.sh` izvodi `BASELINE` iz tri stabla (original, `FROM`, novo) i odbija paket ako:

- `FROM` i original nisu isti u fajlovima koje ovaj paket menja (gost ih drži u originalnoj verziji);
- novo stablo menja bilo koji od šest ciljeva prvog paketa;
- bilo koji drugi izvršni fajl (`control_plane`, `slot`, `lab/install`, osim testova) razlikuje se od originala.

`test_upgrade_guard` proverava da je izvedeni `BASELINE` (171 stavka) **tačno** `BASELINE` prihvaćenog prvog paketa, bez tri nova cilja, plus šest ciljeva prvog paketa kakve je ostavio (hash i režim). Taj `BASELINE` je u gostu prošao proveru pre prve primene, a posle nje su svih šest ciljeva ručno potvrđeni (hash, vlasnik 0:0, režimi 444/644/444). Stari hash svakog novog cilja jednak je stavci u `BASELINE` prvog paketa. Test takođe izgrađuje prvi paket iz repozitorijuma i traži da je njegov `PACKAGE_SHA256` i dalje `46bbd7f67a962ac517e502bbdc90fbeddf57661408fe3fc5294dd61510b04843`.

**Učitavanje politike iz instaliranog venv-a.** Posle zamene (`apply`) i posle povratka (`rollback`) `upgrade.sh` pokreće `/opt/kliper-lab/venv/bin/python -I -B` i traži:

- posle `apply`: `control_plane.lab_service` je učitan iz `site-packages` venv-a, `AUTO_RECOVERY is False`, podrazumevana vrednost `auto_recovery` u `Worker` i `Authority` je `True`, a `Ledger` na lažnoj sesiji izvršava `SET statement_timeout='80ms'` i `SET jit=off`;
- posle `rollback`: politika ne postoji (`AUTO_RECOVERY` odsutan, nijedan konstruktor nema `auto_recovery`) i `Ledger` ne izvršava `SET jit=off`.

Neuspeh prekida postupak sa greškom. Isti izrazi se u testu izvršavaju nad oba stanja koda, uključujući slučaj da je modul učitan sa drugog mesta.

## Plan primene (nije izvršeno, traži posebno odobrenje)

1. **Rollback tačka.** Ugašen VM, `qemu-img check disk/lab01.qcow2`, pa `cp --reflink=auto --sparse=always` u **novu** datoteku (npr. `disk/lab01.pre-recovery-guard.qcow2.old`), `chmod 400`, SHA-256 obe. Postojeća `lab01.pre-upgrade-3581146.qcow2.old` je stanje **pre prvog** upgrade-a i ne koristi se za ovaj povratak. Ništa se ne briše.
2. **Paket i medijum.** `build.sh 358114635bc544ada58913315ab4c11ea0542290 TARGET_SHA /novi/paket` ispisuje `PACKAGE_SHA256`; `lab/media/disc.sh` pravi `KLIPER_UPDATE` iz **kopije** paketa. `TARGET_SHA` i `PACKAGE_SHA256` zadaju se spolja, iz prihvaćene revizije.
3. **Pokretanje** kao u prvoj nadogradnji (`-nic none`, medijum read-only `index=1`), uz proveru sume diska, APP, DEPS i medijuma.
4. **U gostu**, hladno, kao root: `systemctl start kliper-db.service`, mount medijuma `ro,nosuid,nodev,noexec`, `upgrade.sh check`, pa `apply` sa istim argumentima. Pre toga: nema markera, gateway `inactive`, bez poslova i zakupa, UDP 12020 slobodan (to proverava i sam `upgrade.sh`).
5. **Ručna provera**: sume i vlasnik/režim šest ciljeva, `state` je `applied`, `/opt/kliper-lab/venv/bin/python -I -B -c 'from control_plane import lab_service as s; print(s.AUTO_RECOVERY, s.__file__)'` ispisuje `False` i putanju u `site-packages`, jedinica `kliper-gw@01` nepromenjena (`4a3a65a0…1491`).
6. Kontrolni servisi (korak 1 [procedure](first-live-procedure.md)), negativne provere, vremena odgovora, slot `stopped` i `reliable=true`, bez poslova i zakupa, UDP 12020 slobodan, gateway nije pokrenut, markeri odsutni. Ništa od ovoga ne šalje Start.
7. **Rollback**: `upgrade.sh rollback` sa istim argumentima (vraća `3581146` i proverava da politike nema) ili vraćanje diska iz kopije iz koraka 1 (`mv -n`, `cp --sparse=always`, `chmod 644`, SHA-256, `qemu-img check`). Ne koristiti `lab/vm/40-rollback.sh`.

## Provere (izvršene)

| Provera | Test |
|---|---|
| Guard isti kao u instalerima | `test_upgrade_guard.PackageTests` |
| Prvi paket i dalje prihvaćeni (`46bbd7f6…`), reproducibilan | isto |
| Paket sadrži tačno očekivane fajlove i veze (`FROM`, `INSTALLED_SHA`, `SOURCE_SHA`) | isto |
| `BASELINE` izveden iz inventara prvog paketa, stari hash ciljeva jednak instaliranom | isto |
| Builder odbija druge izmene (druga izvršna datoteka, cilj prvog paketa, instaler, pogrešna polazna verzija) | `BuilderRefusals` |
| Politika se učitava iz venv-a; stari kod je ne ispunjava; kod sa drugog mesta se odbija | `PolicyLoadTests` |
| Ceo ciklus check, apply, rollback, odbijanja i prekidi na svakoj granici naredbe, iz gosta kakvog je ostavio prvi paket (kontejner bez mreže, dvojnici komandi) | `UpgradeCycle` |

Prvi paket i dalje prolazi svoj ciklus (`test_upgrade`). Pun rezultat i CI su u PR-u. **Nije izvršeno:** proba u pravom gostu, primena na VM, bilo kakav Start.

## Ponovna izgradnja posle PR #21

Prvi izgrađeni paket iz ovog PR-a (`SOURCE_SHA 987ac47`, `PACKAGE_SHA256 91933588…44d4`) **nije više kandidat za primenu**: nosio je `slot_authority.py` bez `SET jit=off`. PR #21 (`22dabd8`) menja tu datoteku, pa je paket izgrađen iznova iz grane usklađene sa osnovom `22dabd8` (novi `SOURCE_SHA` i `PACKAGE_SHA256` su u PR-u i u paketu za reviziju). Dodate provere: pinovan SHA-256 `slot_authority.py` u obe kopije, provera `jit=off` iz instaliranog venv-a i test da kod sa politikom ali bez `jit=off` ne prolazi proveru.
