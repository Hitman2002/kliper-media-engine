# Phase 1B.2 · PostgreSQL privilegije i red operacija

Predložena šema je deo dizajna. Svaki runtime identitet dobija poseban PostgreSQL login bez SUPERUSER, CREATEROLE, CREATEDB, REPLICATION, BYPASSRLS, vlasništva nad objektima ili članstva u migrator ulozi. Odvojene su šeme za podatke i javne rutine. PUBLIC nema CREATE u tim šemama niti podrazumevani EXECUTE nad funkcijama.

| Uloga | Čitanje | Upis / izvršavanje | Zabranjeno |
|---|---|---|---|
| Vlasnik šeme, NOLOGIN | Sve kontrolne tabele | Vlasništvo strukture, bez svakodnevnog pristupa | Runtime login |
| Migrator, namenski login | Šema, verzije, tabele u migraciji | Privremeni SET ROLE vlasnika samo u odobrenom migracionom poslu | Runtime korišćenje i deljenje pristupa |
| API runtime | Redigovani config, namera, status i ishodi kroz view/rutine | EXECUTE nad `save_config`, `enqueue_operation` i `set_enabled`. Jedna transakcija zajedno sa auditom i rezervacijom. Passphrase predaje kao šifrat. | Direktni DML, čitanje šifrata, menjanje ishoda ili istorije |
| Supervisor | View statusa i minimalne informacije o autorizovanim operacijama | EXECUTE nad `claim_operation`, `read_launch_config`, `record_observation`, `finish_operation` i rutini za potvrdu runtime lease-a | Direktni DML nad konfiguracijom, namerom, auditom, ili tuđim ishodima |
| Audit reader | Read-only pogled bez passphrase, tokena i šifrata | SELECT nad pogledom uz razdvojeni identitet revizora | INSERT, UPDATE, DELETE, TRUNCATE |
| Vlasnici rutina, NOLOGIN | Minimalni SELECT po zadatku | Konfig pisac menja config/intent i kreira operacije. Supervisor pisac menja samo claim, opažanja, ishod i runtime lease. Audit append uloga ima samo INSERT. | UPDATE, DELETE i TRUNCATE audit istorije iz bilo koje runtime rutine |
| Gateway i MediaMTX | Bez DB naloga | Ništa | Direktna komunikacija sa PostgreSQL-om |

Funkcije koriste parametrizovani SQL, potpuno kvalifikovane objekte i fiksan search_path samo sa poverljivim šemama. Oduzeti EXECUTE od PUBLIC i dodeliti ga samo navedenim ulogama. Odvojeni NOLOGIN vlasnici dobijaju samo potrebne column grantove. `read_launch_config` vraća snapshot i šifrat samo za konkretni autorizovani Start/Restart sa važećim claim tokenom, kanalom i revizijom; za Stop izdaje samo referencu ciljnoj generaciji. API funkcije ne vraćaju tajne. U auditu beležiti izvor, revizije, akciju i ishod bez sadržaja tajne. Model je append-only za runtime, uz poverenje u DBA; backup, rotacija i udaljeni integritet audita ostaju produkcione obaveze.

## Red, usklađivanje i port

| Objekat | Sadržaj i granica |
|---|---|
| `channels` i snapshot konfiguracije | Trenutna konfiguraciona revizija, enabled, ACL, šifrat. Runtime konfiguracija je vezana za određenu reviziju. |
| `channel_intent` | Desired state, generation, pending disable i poslednja autorizovana operacija. |
| `operations` | UUID, kanal, actor, action, idempotency key/digest, očekivana revizija, target generation, status i vreme, claim fencing token, redigovani rezultat. |
| `channel_observations` | Observed state, process health, signal state, applied revision, generacija, timestamp, redigovani razlog i exit status. |
| `port_reservations` | Konfiguracione i runtime rezervacije jednog vlasnika po UDP portu u istoj zoni. Za isti kanal mogu zajedno postojati konfiguracioni i runtime razlog. Aktivna stara i nova buduća rezervacija mogu biti na različitim portovima. |
| `channel_audit` | Neizmenjivi konfiguracioni i operacioni događaji, actor i vreme. |

Lifecycle operacije idu queued → claimed → running → succeeded/failed/superseded. Kod izlaza iz procesa i kod operacije su odvojeni. API u jednoj transakciji proverava pravo, idempotentnost i reviziju, menja desired state/generaciju, dodaje operaciju i audit, pa vraća 202 sa ID-em. Supervisor drži ekskluzivni session lock za lokalnu instancu i serijalizuje radnje po kanalu. Claim se beleži sa monotonim tokenom. Ako supervisor izgubi svoju sesiju ili token, prekida nove sistemske akcije. Rutine proveravaju vlasništvo, UID instance, token, generaciju i monotone atomic update uslove. Stop supersedes čekaći Restart; rad u toku proverava token i Stop prioritet pre svake operacije nad unit-om. API i supervisor nemaju distribuiranu atomsku transakciju sa systemd-om. Ako Stop stigne pošto je prethodni StartUnit već predat, supervisor ne potvrđuje uspešan Start za zastarelu generaciju, već odmah serijalizuje Stop tog potvrđenog unit-a. Port i tajne ostaju vezani za tu generaciju do potvrde izlaza. Novi supervisor najpre usklađuje postojeće unit-e i trajne manifest-e, pa tek onda potvrđuje ili ponavlja nedovršene operacije. IPC je samo signal za polling i gubitak signala ne gubi autorizovani posao.

Konfiguracione i runtime rezervacije se menjaju pod jednom uređenom DB bravom pre row lock-ova. Stari port ostaje zauzet dok je njegovo vlasništvo aktivno ili nejasno, čak i posle PATCH ili Disable zahteva. Novi port dobija konfiguracionu rezervaciju ako je slobodan. Oslobađanje runtime lease-a zahteva konačnu potvrdu supervisor-a za istu generaciju. Pre puštanja lifecycle-a probati grantove, race testove, pad API-ja posle commit-a, pad supervisora pre/posle starta i replay zastarelog tokena. [Matrica stanja](phase1b2-lifecycle.md)
