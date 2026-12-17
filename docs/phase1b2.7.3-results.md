# Phase 1B.2.7.3 · ciljane ispravke B-1, B-2 i U-3

Osnova: `02f2b03`, [nezavisna revizija](reviews/phase1b2.7.2-pr13-codex-2026-12-17.md). VM nije pokretan ni menjan. ISO nije pravljen. Gateway ELF, L-2 i originalna L-1 ispravka nisu menjani. REST Start nije poslat.

## B-1 · režimi instalirane verzije

- `build.sh` za `BASELINE` traži 0555 za fajlove koji su u git-u izvršni, a 0444 za ostale. To su režimi prihvaćenog APP ISO-a posle `cp -r`. `/etc` jedinice ostaju 0644, šest ciljeva nadogradnje je nepromenjeno.
- `control_plane/tests/app-67536ff.modes` sadrži režim svake putanje sa prihvaćenog medija (`iso-modes.sh`, Rock Ridge).
- Obe probe (`upgrade_probe.sh`, `simulate/run.sh`) primenjuju te režime po putanji. Normalizacija na 0444 je uklonjena. CI proba staje ako se spisak fajlova razlikuje od zapisa.

Izvršeno:

- revizorova `actual.sh` na novom paketu: nema razlika u `BASELINE`, `check` i `apply` rc=0 ([log](evidence/phase1b2.7.3/reviewer-actual-after.log)). Njena poslednja linija očekuje odbijanje, pa skripta sada izlazi sa 1;
- ciklus check → apply → rollback → apply sa stvarnim systemd i PostgreSQL 18.7, režimi sa medija (7 izvršnih fajlova): 16/16 ([log](evidence/phase1b2.7.3/cycle-originals.log)).

## B-2 · rok i identitet Start posla

- Rok od 120 s važi dok traje poslati Start posao, i kad se PID pojavi i kad je invokacija već vezana. Posle isteka: karantin `backend`, zakup ostaje, nema drugog Start-a.
- Posao koji još traje prihvata se samo ako je njegov broj trajno upisan. Prekid između slanja i upisa daje karantin. Ne prihvata se ni invokacija zatečena pre Start-a.
- Ako se posle takvog prekida posao već završio, nema posla koji bi se identifikovao; prihvatanje i dalje traži potvrdu nezavisnog authority-ja. To ponašanje nije promenjeno.

Izvršeno: nove regresije na starom kodu daju 6 padova od 67 ([log](evidence/phase1b2.7.3/regressions-before.log)), na novom 67/67. Revizorova `edge.py` (oba slučaja) završava u karantinu sa jednim Start-om ([log](evidence/phase1b2.7.3/reviewer-edge-after.log)).

## U-3 · zaključavanje

`upgrade.sh` zaključava postojeći `/root`, otvoren samo za čitanje, umesto da preusmeravanjem pravi `/run/kliper-upgrade.lock`. CI proba: drugo pokretanje dok je brava zauzeta odbija se bez promene, a lock fajl ne nastaje.

## Testovi i ograničenja

`test_upgrade` 3/3; `ruff check` i `format --check` prolaze. Ukupan rezultat i CI su u PR opisu.

Nisu ponavljani: kampanja prekida na svakoj granici naredbe (izmene u `upgrade.sh` su samo dve linije zaključavanja), merenja vremena i soak. Probe koriste dvojnik gosta; stvarni režimi u gostu proveravaju se `check`-om pre `apply`.
