# PostgreSQL 003 · Matrica privilegija

[Bootstrap](../control_plane/bootstrap.sql) se primenjuje jednom na zasebnom klasteru. [Migracija](../control_plane/migrations/003_operations.sql) uvodi šemu lifecycle. PUBLIC gubi CONNECT i TEMP u ciljnoj bazi, CREATE u public i EXECUTE nad lifecycle funkcijama. SECURITY DEFINER rutine koriste kvalifikovane objekte i search_path pg_catalog,pg_temp. Pomoćne funkcije su invoker i zatvorene za login uloge.

| Identitet | Dozvoljeno | Granica |
|---|---|---|
| kl_owner NOLOGIN | Vlasnik tabela, šeme i pomoćnih funkcija | Dostupan migratoru kroz SET ROLE. DBA i migrator su poverljivi. |
| kl_migrator LOGIN NOINHERIT | CONNECT, transakcioni SET LOCAL ROLE kl_owner | Van runtime-a. |
| kl_api LOGIN | SELECT schema_migrations, key_probe, lifecycle.channels i status. EXECUTE save_config, enqueue_operation. | Bez direktnog DML, šifrata, ishoda i menjanja audita. |
| kl_supervisor LOGIN | SELECT queue, status. EXECUTE register_worker, claim_operation, adopt_operation, read_launch_config, prepare_launch, record_observation, finish_operation, begin_recovery. | Bez direktnog DML ili slobodnog čitanja konfiguracije. |
| kl_auditor LOGIN | SELECT audit i config_history | Samo metapodaci, bez tokena i sadržaja konfiguracije. |
| kl_config NOLOGIN | Čita konfiguraciju, piše konfiguraciju, rezervacije, nameru i operacije, dodaje snapshot i audit. | Bez izmene postojećih snapshot-a i audita. |
| kl_worker NOLOGIN | Čita snapshot, menja claim, runtime, opažanja, ishod i boot, dodaje recovery i audit. Za Disable ima UPDATE samo enabled, configuration, revision nad channels. | Mogućnosti dostupne isključivo kroz fiksne rutine. Nema UPDATE/DELETE/TRUNCATE audita. |
| Gateway, MediaMTX | Bez naloga | Bez pristupa bazi. |

## Ugovor transakcija

Sve mutacije uzimaju transakcionu advisory bravu (1263292240,2) pre redova. Za deset slotova to serijalizuje i različite kanale, zato zaključane transakcije ne smeju čekati sistemske akcije. Koristiti READ COMMITTED. Idempotentnost vezuje actor, kanal, akciju i UUID zahteva za očekivanu reviziju. Druga revizija sa istim ključem se odbija. Stop ne poredi tekuću reviziju. Novi Stop poništava posao u toku. Enable je sinhron nad neaktivnim kanalom. Disable čeka potvrdu čak i kod ugašenog slota. Ako ga Stop pretekne, pending blokira Enable i izmene do novog autorizovanog Disable.

Supervisor koristi jednu trajnu sesiju, register_worker sa lokalnim kernel boot UUID i session lock (1263292240,3). Nov epoch na istom boot-u omogućava ponovni claim nedovršenog posla ili adopt_operation potvrđene generacije nakon provere identiteta. Token raste preko sekvence. Gubitak sesije obustavlja sistemske akcije. Promena boot-a poništava poslove i nameru. Stari lease zahteva Stop i potvrdu praznog slota pre novog eksplicitnog Start-a. Restart API-ja ništa ne registruje.

Red vodi queued → claimed → running → succeeded ili failed, sa mogućim superseded. Start i Restart zamrzavaju config i šifrat. read_launch_config zahteva važeći claim. prepare_launch proverava reviziju, potvrđenu prethodnu generaciju i prenosi runtime lease. Za recovery se kopira autorizovani snapshot uz staru rezervaciju. Samo potvrđen proces koji je neočekivano izašao može u recovery. Najviše tri u pet minuta uz odlaganje 1, 2 i 4 s. Iscrpljena serija traži novu autorizaciju. Neuspešan bind ili nejasan izlazak zahtevaju intervenciju. Opažanje ima sopstvenu generaciju i vreme, pa se zastareli status ne sme pripisati novoj nameri.

Potvrde izlaska, boot ID i identitet operatera dolaze od poverljivih klijenata. SQL proverava korelaciju i autorizaciju operacije, ali ne vidi cgroup. Dokazi o vlasništvu, svežini, adresama i identitetu binara su obaveza budućeg worker-a. Append-only važi za runtime. DBA, bekap, nezavisan integritet i retencija snapshot-a ostaju operativne obaveze.

## Revizija 003 pre integracije

DBA izvršava [database_acl.sql](../control_plane/database_acl.sql) nakon bootstrap-a i nakon restore-a u privatnoj namenskoj bazi. Menja prava nad pg_catalog funkcijama za tu bazu. Sve varijante zauzimanja advisory brave uskraćene su PUBLIC i runtime prijavama. kl_worker koristi dve odobrene funkcije, kl_config i kl_owner samo transakcionu. API proverava reviziju unutar save_config. kl_supervisor dodatno dobija check_action. queue i status prikazuju stabilan slot, status i runtime_op, runtime_generation, runtime_state i config_revision. Nema direktnog SELECT nad konfiguracijom. Worker odbija izolaciju različitu od READ COMMITTED.

### Testni worker

Worker prihvata samo kl_supervisor na trajnoj autocommit sesiji. Koristi queue i status, zatim isključivo dodeljene funkcije. Nema novih grantova u 1B.2.2. Posle lock_timeout pokušaj se nastavlja u sledećem poll-u. Posle gubitka konekcije obavezna je nova registracija.

## Migracija 004

kl_supervisor dobija EXECUTE record_quarantine(channel, generation, reason). Funkcija zahteva worker_session i postojeći lease iste generacije. Vlasnik kl_worker može SELECT i INSERT karantina. kl_api i kl_supervisor čitaju lifecycle.runtime bez šifrata i fencing tokena. Login uloge nemaju direktan DML. Trigger guard_quarantine odbija pokretanje i recovery. Uklanjanje reda i upis događaja quarantine_resolved deo su uspešnog završetka odgovarajućeg Stop ili Disable posla posle provere stopped/inactive i nestanka lease-a. track_observation održava poslednju potvrdu i odbija stariju generaciju, vreme i vraćanje exited u healthy. Obe trigger funkcije su zatvorene za PUBLIC. SQL veruje dokazima worker-a o izlasku. Stvarna provera cgroup-a ostaje R-5.

Nadogradnja sa integrisane 003 zahteva zamrzavanje upisa, privatni backup i proveru restore-a po [uputstvu](phase1b1-installation.md). Migrator primenjuje 004 transakciono, zatim proveriti checksum, audit, privilegije i API readiness. Povratak samo uz kompatibilan API i obnovu odvojene 003 kopije uz popis kasnijih promena. Ne puštati automatske akcije iz obnovljene baze.

## 005 · Dokaz izlaza

| Uloga | Šta sme | Šta je zabranjeno |
|---|---|---|
| kl_authority LOGIN | CONNECT, USAGE lifecycle, EXECUTE authority_state, authority_pulse, certify_exit i confirm_empty | Nema direktnog pristupa tabelama, konfiguraciji, tajnama, promeni namere ili finish_operation |
| kl_supervisor | Postojeće funkcije 003–004, čita indikator systemd_observer | Ne može izdati dokaz niti direktnim finish_operation ili prepare_launch ukloniti aktivnu rezervaciju bez dokaza |
| kl_owner NOLOGIN | Definer sa pg_catalog,pg_temp, trigger guard_release | Ne koristi se za izvršni servis |
| kl_api, kl_auditor, broker, gateway | Prava API-ja i auditora ostaju ograničena. Poslednja dva nemaju login | Nema izdavanja ili potrošnje dokaza van kontrolisanog SQL prelaza |

exit_proofs čuva nonce, UUID komande i runtime operacije, generaciju, slot, unit, InvocationID, oba boot ID-a, epoch, fence i vremena. Nonce je primarni ključ. guard_release u transakciji troši dokaz star najviše 2 s uz potvrdu aktuelne komande. Ograničenje jedinstvenosti sprečava drugu potrošnju. Rollback vraća rezervaciju i potrošnju. SQL ne posmatra PID ili cgroup. Authority je zasebna granica poverenja. observer_session vezuje svežinu za worker epoch i sesijsku bravu. [ER](diagrams/phase1b-database.mmd).

## 006 · Dokaz praznog slota i status operacije

| Uloga | Dodato |
|---|---|
| kl_authority | EXECUTE certify_vacant |
| kl_api | EXECUTE operation_status (bez snapshot-a i tajni) |

Ostale uloge nemaju nove privilegije. 001–005 su nepromenljive. Rollback na 005: obnoviti backup u izdvojenoj bazi uz odgovarajući kod.
