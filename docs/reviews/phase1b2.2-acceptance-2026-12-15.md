# Phase 1B.2.2 · Nezavisna revizija DB remediation (8599ac8) i testnog worker-a (35479e7)

Datum: 2026-12-15 · Reviewer: Claude · Repo: feature/phase1b2-supervisor · Prethodni SHA: f42d9d7
Dokazi: `phase1b2.2-evidence/` (van repozitorijuma). Kod nije menjan, ništa nije commitovano ni mergeovano.

## 1. Obim i metod

Pročitani: AGENTS.md, CLAUDE.md, moja revizija 1B.2.1, phase1b2.1-remediation-results, phase1b2.2-results, ADR, db-permissions, lifecycle, source-code-reference, NEXT_TASK, oba diff-a (f42d9d7..8599ac8, 8599ac8..35479e7), worker.py, policy.py, process_backend.py, simulation.py, test_worker.py.

Izvršeno na sopstvenom izolovanom PostgreSQL 18.7 (isti pinovani digest, loopback 127.0.0.1:15999, oznaka vlasništva, uklonjen na kraju):
- control_plane testovi na 35479e7: **53/53 OK**; ruff check i format čisti; dev testovi **79/79 OK**.
- CI na oba SHA-a: Channel Manager i Gateway, sva četiri run-a `success` (ci-runs.txt).
- Sopstvene probe (nezavisne od Codex testova): `b1.py` (B-1..B-4, dodatni DB nalazi), `w1.py`/`w2.py`/`w3.py` (pravi Worker + SimulatedBackend), `v1.py` (validate_snapshot, 26 slučajeva).
- Nisu izvršeni: stvarni procesi, systemd, broker, netns, polkit, VM, gateway. Simulacija nije dokaz OS izolacije.
- Nisam samostalno ponovio pg_dump/pg_restore; restore ACL potvrđujem preko testa test_restore_runtime_acl koji je prošao u mom pokretanju, plus sopstvenom proverom ACL-a na svežoj bazi.

Migracije: 001 i 002 bajtovski nepromenjene (git diff prazan). 003 je razvojna i menja checksum 2d7919ba… → 5bf268c2… (dokumentovano u remediation-results i phase1b1-installation "Obnova 003"). Direktna nadogradnja stare razvojne 003 nije podržana, što je prihvatljivo jer 003 nije integrisana.

## 2. DB remediation: B-1..B-4 (nezavisno ponovljeno, probe-b1-b4.log)

| Nalaz | Moj negativni scenario | Rezultat |
|---|---|---|
| B-1 | start → restart → claim → finish(false,false). | intent ostaje running gen 1, current_op vraćen na originalni start, lease (12022,true,1) nepromenjen. Staro opažanje i izlazak starog procesa primljeni, begin_recovery primljen. **Rešeno.** |
| B-2 | stop claimed; unknown i orphaned primljeni; listening/healthy odbijen. Posle finish(false) opažanje i dalje prima orphaned. | Lease zadržan, Start odbijen ("invalid transition"), drugi Stop može da se stavi u red. Status tokom Stop-a odmah 'unknown'. **Rešeno.** |
| B-3 | claim + read + prepare, pad, PATCH (rev 2), novi worker sa istim boot-om. | Stari token odbijen, ponovni claim daje novi token, prepare_launch prolazi na zamrznutom snapshot-u, finish bez svežeg opažanja odbijen ("no launch confirmation"), sa svežim prolazi; applied_revision=1 uz config rev 2. **Rešeno.** |
| B-4 | queue i status pod kl_supervisor. | Oba pogleda nose slot; status nosi runtime_generation, runtime_op, runtime_state, config_revision. Direktan SELECT nad channels, port_reservations, key_probe, snapshots, operations i public.channels odbijen. **Rešeno.** |

Dodatni nalazi:
- **Redakcija šifrata:** save_config sada validira ulaz pre ikakve upotrebe šifrata; četiri neispravna zahteva (bez porta, port 1, konflikt porta K0001, null secret) ne vraćaju DETAIL; poruka ne sadrži bajtove šifrata. **Rešeno.**
- **Advisory lock DoS:** za kl_auditor, kl_api, kl_supervisor i kl_migrator sedam varijanti (lock, try_lock, xact, shared, bigint, proizvoljan ključ) odbijeno "permission denied". Ključ je zatvoren za sve prijave, ne samo auditora. Worker i dalje dobija bravu 3 kroz definer funkciju. **Rešeno za konkretan mehanizam.** Ovo nije opšta zaštita od iscrpljivanja resursa (statement_timeout, limit konekcija, idle_in_transaction_session_timeout po ulozi, dugi upiti nad pogledima ostaju bez ograničenja).
- **Zastarelo opažanje iz ranijeg epoch-a:** finish(success) zahteva observation_epoch = epoch operacije; potvrđeno (B-3).
- **REPEATABLE READ:** register_worker i check_action odbijaju ("require read committed"). Napomena: sesija koja posle registracije postavi default_transaction_isolation ostaje RR, ali svaka lifecycle funkcija je tada odbijena (rizik je fail-closed).
- **Restore ACL:** database_acl.sql + test_restore_runtime_acl (prošao). Zahteva ručni DBA korak posle svakog restore-a i važi samo za dedicated bazu jer menja prava nad pg_catalog funkcijama te baze; to je dokumentovano.
- Dodatno tvrđenje u 003: unique indeks one_runtime (jedan runtime lease po kanalu), UNIQUE(channel,generation), generacije iz istorije bez recikliranja. Ovim je zatvoren moj raniji tehnički dug o jedinstvenom lease-u.

## 3. Devet obaveznih provera worker-a

| # | Provera | Odluka | Dokaz |
|---|---|---|---|
| 1 | Jedna autocommit READ COMMITTED sesija, boot iz /proc, zatvaranje pri grešci, uloga | APPROVED | test_boot_change_and_wrong_role; drugi worker "worker busy"; terminate_backend → poll diže grešku, starts=0 |
| 2 | Fencing neposredno pre akcije | APPROVED WITH CONDITIONS | check_action pre start i stop; unlock_all između inspect i start → starts=0. Preostaje prozor posle poslednjeg check_action (TOCTOU), v. §6 |
| 3 | Nema otvorene transakcije tokom backend operacije, lock_timeout | APPROVED | _guard proverava IDLE; test potvrđuje IDLE u backend.stop; LockNotAvailable → retry u sledećem poll-u |
| 4 | Validacija snapshot-a, CIDR unija, Caller | APPROVED | v1.py: unija 0.0.0.0/1+128.0.0.0/1 odbijena, non-loopback, port van 12020–12029, 0.0.0.0, nepoznat mod, dodatni ključ, passphrase u configu, pogrešna revizija, slot 0/11, IPv6, caller hostname/link-local/0177.0.0.1/127.1 odbijeni, pogrešan ključ i smeće → InvalidToken; production profil odbijen (worker radi samo local). Greške ne ulaze u log (test redakcije) |
| 5 | prepare_launch pre Start-a, odvojeni trajni koraci | APPROVED | pad posle claim, prepare, record_observation, kao i pad između prepare i start: nastavak daje tačno 1 start, lease (port,true,1) |
| 6 | Sveže opažanje pre potvrde | APPROVED | B-3 |
| 7 | Potvrda izlaska iz identiteta i praznog slota | APPROVED WITH CONDITIONS | Simulacija ispravno razlikuje exited/orphaned/vacant. Dokaz zavisi od manifesta u memoriji (§6) |
| 8 | Adoption po nameri, lease-u, generaciji, InvocationID | APPROVED WITH CONDITIONS | Strani InvocationID → karantin bez adoption; ispravno. Posle gubitka manifesta nema puta nazad bez Stop-a |
| 9 | Greška jednog kanala ostaje lokalna | APPROVED | 10 kanala, slot 4 BackendError: 9 radi, 4 u karantinu; Stop slota 7 ostavlja 8 aktivnih i 10 rezervacija |

## 4. Crash i race probe (probe-worker*.log)

| Scenarij | Rezultat |
|---|---|
| Pad posle claim / prepare / observation | Nastavak: 1 start, status listening, app_rev 1; stari token odbijen. OK |
| Pad odmah posle simuliranog Start-a (bez DB opažanja), zatim PATCH, novi worker | Isti proces adoptovan (starts=1), applied_revision=1; drugi Start odbijen. OK |
| PATCH unutar backend.start (između Start-a i DB potvrde) | Potvrđena revizija 1, runtime lease na portu 12020 (configured=false), nov configured 12021. OK |
| PATCH posle enqueue Start-a, pre prepare | Start završava 'failed' (snapshot_rejected), nema procesa; Stop pa Start rev 2 radi. Posle neuspelog Start-a desired_state ostaje 'running' bez procesa (kozmetički/semantički, v. L-3) |
| Pad između prepare i start | Lease zadržan, op running, nastavak startuje jednom |
| Gubitak sesijske brave (unlock_all i terminate_backend) | starts=0 |
| Zastareli Stop (zamenjen drugim Stop-om) | Stale _execute → NoDataFound, backend nedirnut (live=1) |
| Nepotvrđen izlazak (Stop i Disable) | observed unknown/orphaned, lease zadržan, Disable ostaje pending, enabled=true, Start odbijen |
| Strani InvocationID u slotu pri Start-u | Start nije izvršen, orphaned u DB, lease zadržan, novi Start odbijen |
| Nepoznata generacija / manifest izgubljen i proces mrtav | Stop → orphaned, lease zadržan (fail-safe, traži intervenciju) |
| Neispravan manifest/konfiguracija | Odbijeno pre prepare, prethodni lease očuvan (Restart) |
| Restart: busy port nove generacije | Stari proces potvrđeno zaustavljen, nov nije startovan, lease na novoj generaciji, desired running/failed/exited; zahteva Stop (po dizajnu) |
| Restart: pad posle potvrđenog zaustavljanja stare, pre prepare | Nastavak: 2 starta ukupno, jedan živ, lease gen 2 |
| Stop upisan u prozoru posle poslednjeg guard-a (unutar backend.start) | Proces živi, DB op 'superseded', lease zadržan; sledeći poll Stop ga gasi i oslobađa. Nema dupliranja |
| Promena boot-a | Nema oporavka, Start odbijen do Stop-a, lease zadržan |
| Deset kanala, greška slota 4 | 9 nastavlja, 4 u karantinu |

**Nijedan scenario nije doveo do toga da DB oslobodi rezervaciju dok simulirani proces živi niti da dopusti drugi Start.** Lease se oslobađa samo posle potvrđenog izlaska ili potvrđenog praznog slota.

## 5. Odluke

| Stavka | Odluka |
|---|---|
| B-1 | APPROVED |
| B-2 | APPROVED |
| B-3 | APPROVED |
| B-4 | APPROVED |
| Dodatne DB ispravke | APPROVED WITH CONDITIONS (advisory DoS i šifrat rešeni; opšta zaštita od iscrpljivanja i ručni ACL korak nakon restore-a ostaju obaveze) |
| Phase 1B.2.1 posle remediation-a | APPROVED WITH CONDITIONS |
| Devet worker provera | APPROVED WITH CONDITIONS (7 APPROVED, 3 i 8 uslovno kroz #2, #7, #8) |
| Recovery i fencing | APPROVED WITH CONDITIONS |
| Izolacija deset simuliranih kanala | APPROVED (samo logička izolacija u simulaciji) |
| Clean Code | APPROVED |
| Technical Documentation | APPROVED WITH CONDITIONS |
| **Phase 1B.2.2 ukupno** | **APPROVED WITH CONDITIONS** |
| Spremnost za Git integraciju | APPROVED WITH CONDITIONS |
| Priprema laboratorijskih manifesta | APPROVED WITH CONDITIONS |
| Provisioning izolovanog VM-a | CHANGES REQUIRED (nije defekt koda, već neispunjeni preduslovi iz §7) |
| Prvi stvarni Start | CHANGES REQUIRED (blokiran) |
| Shared-server pilot | CHANGES REQUIRED (blokiran) |

Nema tehničkih blokada za Git integraciju. Uslovi su: odobrenje vlasnika, ispravka dokumentacije D-1..D-3 (može u istom ili narednom commitu), i zeleni CI na integrisanom SHA-u.

## 6. Preostali rizici

| ID | Rizik | Stanje | Kada mora biti rešeno |
|---|---|---|---|
| R-1 | Manifest (InvocationID po generaciji) postoji samo u memoriji simulacije. Probe: novi backend sa živim procesom → worker ga tretira kao orphaned; mrtav proces bez manifesta → Stop ne može da potvrdi izlaz. Oba su fail-safe, ali ne postoji put oporavka bez intervencije | Otvoreno | **Pre laboratorijskog provisioninga** (dizajn trajnog manifesta: lokacija, atomski zapis, vlasništvo, kako se uparuje sa systemd InvocationID i cgroup-om) i obavezna implementacija pre stvarnog Start-a |
| R-2 | Karantin je samo u memoriji worker-a. Posle restarta worker-a ili adoption odbijanja DB prikazuje poslednje opažanje (probe: listening/healthy sa karantinom {1}), a observed_at ostaje uz staru vrednost. Nema DB signala "nepoznat identitet" | Otvoreno | Dizajn pre provisioninga, DB funkcija (nova migracija 004 posle merge-a, jer je 003 tada nepromenljiva) pre stvarnog Start-a. Predlog: record_quarantine(channel, generation) zaštićen sesijskom bravom (bez op tokena), upisuje orphaned/unknown |
| R-3 | Zastarelo opažanje posle neuspelog adoption-a (podskup R-2) | Otvoreno | Isto kao R-2; status mora da nosi starost i izvor |
| R-4 | TOCTOU: poslednji check_action i backend.start nisu atomarni; Stop u prozoru je ispravno razrešen u DB, ali proces može kratko da radi | Prihvaćeno u simulaciji | Pre stvarnog Start-a: broker/unit mora sam da proveri generaciju (npr. generacija u imenu unit-a / manifest sa CAS-om), a ne samo worker |
| R-5 | Prelaz simulacija → systemd: stringly-typed inspect rezultati, izlazak "exited" mora biti dokazan cgroup-om i InvocationID-om, ne PID-om; polkit job-mode ograničenja iz ADR-022 | Planirano | Pre stvarnog Start-a. Isti skup ugovornih testova mora da se pokrene nad SimulatedBackend i nad pravim backend-om |
| R-6 | Opšte iscrpljivanje DB resursa (statement/idle timeouts, connection limit po ulozi) | Otvoreno | Pre produkcije/pilota, ne blokira laboratoriju |

Lokalni nalazi (ne blokiraju): L-1 enforce_profile u policy.py je ostao zajednički (duplikacija uklonjena, moj raniji dug zatvoren). L-2 `Worker._execute` ima oko 70 linija sa više izlaza; razdvojiti stop i launch putanju pri refactoringu. L-3 posle neuspelog Start-a bez procesa desired_state ostaje running; razmotriti vraćanje na stopped ili poseban status. L-4 `inspect` vraća string umesto Enum-a. L-5 Worker skriva sve LockNotAvailable/NoDataFound/RaiseException pod istim "reconcile_required"; za produkciju razdvojiti uzroke u logu. L-6 ponovljeni neuspeli Restart sa nevažećim snapshot-om menja stanje samo kroz failed op; OK.

## 7. Šta mora biti rešeno kada

**Pre laboratorijskog provisioninga (preduslovi za VM):** P-1..P-4 iz dizajna pregledani kroz manifeste; dizajn trajnog manifesta (R-1) i prikaza karantina u DB (R-2/R-3) napisan i pregledan; inventar, uninstall i rollback; verifikacija OCI digest-a; izričito odobrenje vlasnika za VM sa početnim snapshot-om bez pristupa dev stack-u.

**Pre prvog stvarnog Start-a:** implementiran trajni manifest; migracija 004 za karantin; procesni backend iza istog `Backend` protokola sa istim ugovornim testovima; provera generacije na strani broker-a (R-4); S-1..S-6; negativni testovi UID, mount, tajni, D-Bus, netns, egress, resursni limiti; javni Start ostaje 501 van laboratorije, a omogućava se samo kroz laboratorijsku konfiguraciju.

## 8. Najkraći bezbedan put do prvog paljenja jednog sintetičkog kanala preko REST-a

1. Integrisati 1B.2.1 i 1B.2.2 (uz D-1..D-3), CI zelen.
2. Pregled dizajna trajnog manifesta i DB karantina (dokument, bez izvršavanja).
3. Pregled laboratorijskih manifesta P-1..P-4 (bez izvršavanja).
4. Odobrenje vlasnika, izdvojen VM sa snapshot-om.
5. Migracija 004 (karantin) i trajni manifest; ugovorni testovi nad Sim i pravim backend-om.
6. Procesni backend sa brokerom i generacijom u unit-u; negativni testovi izolacije (S-1..S-6).
7. Lab-only omogućavanje Start-a preko REST-a: jedan sintetički Listener, bez File Sink-a, privatni SRT ingest.
8. Dokazati bind, identitet, tok, Stop, prazan cgroup i oslobođen port; ponoviti Caller, konflikt porta, restart supervisora; tek zatim deset kanala.

## 9. Dokumentacija i Clean Code

Četiri nova modula imaju jasnu podelu: policy (profil i adrese, bez DNS-a), process_backend (Target, Protocol, BackendError), simulation (in-memory model), worker (orkestracija). Nema nepotrebnog dupliranja; enforce_profile je izdvojen. Lifecycle logika je testabilna kroz ubrizgavanje padova (`_call`, `_observe`, patch backend metoda). 17 worker testova, 53 ukupno.

Dokumentacija: svi novi fajlovi imaju zapis u source-code-reference i repository-index; zastareli pasus "dokumentacioni dizajn" više ne postoji; granica dokaza je iskrena (simulacija, memorijski manifest, nema realnog bind-a). Uslovi:
- D-1: sekvencni dijagram ne prikazuje monitor, adoption i recovery granu; worker.mmd je jednolinijski.
- D-2: phase1b2.1-results.md i dalje kaže "Implementacija čeka nezavisnu proveru" i navodi 29 testova (istorijski); dodati oznaku da je zamenjen remediation dokumentom.
- D-3: u phase1b2.2-results navesti R-1..R-3 kao otvorene preduslove za laboratoriju, a ne samo "granicu dokaza".

## 10. Čišćenje

Uklonjeni samo moji: PostgreSQL kontejner i volumen (oznaka io.kliper.review=phase1b22). Liste kontejnera, volumena i mreža pre/posle identične (osim vremena rada dev stack-a); dev stack `kliper-engine-dev-gateway-1` i `-mediamtx-1` healthy. Port 15999 slobodan. Dev-host marker nije kreiran (dev testovi koriste privremene direktorijume). Worktree čist na 35479e7. Snimci u /tmp/kliper-soak-1000 nisu dirani. Nisu instalirani unit-i, korisnici, polkit, VM, gateway procesi, nije dirano ništa na radnom serveru ni staging-u.
