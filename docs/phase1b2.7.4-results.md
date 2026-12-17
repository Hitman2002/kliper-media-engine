# Phase 1B.2.7.4 · B-2: poreklo procesa bez upisanog Start posla

Osnova: `9ea1f20`, [nezavisna revizija](reviews/phase1b2.7.3-pr13-codex-2026-12-17.md). Izmenjen je samo `control_plane/unit_broker.py` (i testovi). Authority, worker, protokol, baza, B-1, U-3 i L-2 nisu menjani. VM nije pokretan, ISO nije pravljen, REST Start nije poslat.

## Pravilo

Ako `start_job` nije trajno upisan, ništa ne povezuje aktivan proces sa poslatim Start-om, pa saglasnost broker-a i authority-ja o trenutnom identitetu nije dovoljna.

- Prvi susret sa takvim procesom: odbijanje, karantin `backend`, zakup ostaje, bez drugog Start-a. Odbijanje se upisuje u fence.
- Izlaz: odobren Stop. Tek tada broker i authority usvajaju aktivnu invokaciju, samo da bi je zaustavili. Takav zapis nikad ne daje `listening`, ni ako karantin nije stigao da se sačuva.
- Posao koji još traje, a nije upisan, ostaje odbijen kao ranije.
- Normalan Start i oporavak sa upisanim `start_job` nisu menjani.

## Provere

- `test_systemd` 68/68. Novi testovi: ista i zamenjena invokacija i PID (karantin, ponovljeni pass, Stop oslobađa zakup, `listening` nikad zapisan) i nesačuvan karantin.
- Revizorovih sedam proba ([pre](evidence/phase1b2.7.4/reviewer-identity-before.log), [posle](evidence/phase1b2.7.4/reviewer-identity-after.log)): `replacement` i pet ostalih negativnih su odbijeni sa jednim Start-om i zakupom.
- **Sedma proba, `same`, sada namerno daje karantin**, pa njena stara tvrdnja `listening` pada. Broker nikad nije video prvobitnu invokaciju i ne može je razlikovati od zamenjene.

## Preostala granica

Kada **jeste** upisan `start_job`, ali potvrda nije uspela pre nego što je ijedna invokacija zabeležena, posao se zatim završio i proces zamenjen, zamena se i dalje prihvata ([proba](evidence/phase1b2.7.4/recorded-job-probe.py), [izlaz](evidence/phase1b2.7.4/recorded-job-probe.log)). Broj posla ne vezuje invokaciju posle završetka posla. Ovo nije menjano: zatvaranje bi i automatski oporavak iz prihvaćene L-1 ispravke (nesiguran uzorak, pa potvrda u sledećem prolazu) pretvorilo u karantin i Stop. Vodi se kao [B2-LAB-1](risk-b2-lab-1.md): predloženo uslovno prihvatanje samo za izolovani lab, čeka Codex potvrdu. Restart=no i zabrana drugih pokretača u lab profilu smanjuju rizik; redovan tok ne stvara drugu invokaciju.
