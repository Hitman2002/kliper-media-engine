# Source Code Reference

Referenca opisuje nove relevantne izvorne fajlove od Phase 1B.1. Uz svaki konkretan modul dodaj putanju, namenu, odgovornosti, glavne funkcije ili javni interfejs, zavisnosti i pripadajuće testove. Indeks starijih komponenata omogućava navigaciju do postojeće dokumentacije. [Navigacioni indeks](repository-index.md)

| Datoteka | Namena i odgovornosti | Glavni interfejsi | Zavisnosti i provera |
|---|---|---|---|
| [control_plane/app.py](../control_plane/app.py) | HTTP rute, kontrola prava, redakcija grešaka, OpenAPI i health | `create_app`, rute i modeli odgovora | FastAPI, settings, database, models. PostgreSQL API testovi za prava, bezbedne greške i odložene operacije. |
| [control_plane/models.py](../control_plane/models.py) | Tipovi konfiguracije i invarijante SRT režima | `Config`, `ConfigWrite`, `ConfigReplace`, `ConfigPatch`, `ChannelCreate`, `Channel`, `Status`, `Telemetry` | Pydantic i standardna biblioteka. API testovi za Caller/Listener, Stream ID, port i rollback. |
| [control_plane/settings.py](../control_plane/settings.py) | Čitanje privatnih fajlova, konfiguracija i provera hashovanih tokena | `Settings.load`, `Settings.authenticate`, `Settings.authenticate_header` | Fernet i standardna biblioteka. API test prava, tajni i pokretanja novog procesa. |
| [control_plane/database.py](../control_plane/database.py) | Migracije sa checksumom, redakcija reprezentacije baze, transakcije za konfiguraciju i audit | `connect`, `migrate`, `check_readiness`, `enforce_profile`, `get_channel`, `list_channels`, `save_channel`, CLI `migrate` | psycopg, PostgreSQL, modeli i settings. Testovi konkurentnosti, šifrovanja, ponovljive migracije i restartovanja. |
| [control_plane/migrations/001_channels.sql](../control_plane/migrations/001_channels.sql) | Slotovi, jedinstvena aktivna UDP rezervacija i audit istorija | `channels`, `channels_enabled_udp_port`, `channel_audit` | PostgreSQL migrator. Testovi ograničenja, konflikta i audita. |
| [control_plane/tests/test_api.py](../control_plane/tests/test_api.py) | Integracija sa namenskim PostgreSQL kontejnerom i stvarnim restartom API i DB procesa | `ChannelApiTests` | unittest, httpx, FastAPI TestClient i Docker isključivo u testu. Izvršava se lokalno i u CI-ju. |
| [control-plane-ci.yml](../.github/workflows/control-plane-ci.yml) | Pokreće lint, format, izolovanu PostgreSQL integraciju i postojeće razvojne testove | GitHub Actions posao `postgres` | Zaključana PG slika i Python 3.12. Provera na novoj grani i PR-u. |

[Runtime zavisnosti](../control_plane/requirements.txt) i [test zavisnosti](../control_plane/requirements-test.txt) drže direktne verzije. Prioritet je mali broj zavisnosti, jasna odgovornost i proverljiv razlog za uvođenje novog paketa.


| Datoteka | Namena i odgovornosti | Glavni interfejsi | Zavisnosti i provera |
|---|---|---|---|
| [control_plane/request_guard.py](../control_plane/request_guard.py) | Provera prava pre čitanja i ograničeno prihvatanje mutacija | `ChannelMutationGuard`, `MAX_BODY` | ASGI, Starlette i Settings. Direktni ASGI i HTTP testovi za 401/403/413 i granice čitanja. |
| [control_plane/migrations/002_lifecycle_and_acl.sql](../control_plane/migrations/002_lifecycle_and_acl.sql) | Odvojena lifecycle namera, bezbedna ACL početna vrednost i istorija migracije | `channels.desired_state`, revizija i audit | PostgreSQL. Test migracije stare šeme i running reda. |
| [control_plane/tests/test_request_guard.py](../control_plane/tests/test_request_guard.py) | Provera granice ASGI prijema i prekida čitanja | `RequestGuardTests` | unittest i ASGI guard. Izvršava se lokalno i u CI-ju. |
| [control_plane/requirements-runtime.lock](../control_plane/requirements-runtime.lock) i [test lock](../control_plane/requirements-test.lock) | Pinovane direktne i tranzitivne verzije i wheel hash-evi za CPython 3.12/Linux x86_64 | pip `--require-hashes` | Instalacija bez rezolucije promenljivih verzija, proverena u CI-ju. |

Phase 1B.2 ima implementiranu DB osnovu. Planirane sistemske komponente opisuje [ADR-022](adr-phase1b2-supervisor.md).

## Phase 1B.2.1

| Putanja | Odgovornost i interfejs | Zavisnosti i provera |
|---|---|---|
| control_plane/bootstrap.sql | Jednokratno kreira PostgreSQL identitete, ograničava CONNECT/TEMP, prenosi vlasništvo starih tabela. | DBA na namenskom klasteru. DatabaseFixture i test_real_privileges_and_readiness. |
| control_plane/migrations/003_operations.sql | Trajne operacije, generacije, host, rezervacije, snapshot, događaji i [rutine](phase1b2-db-permissions.md). | Bootstrap i 001–002. test_lifecycle.py, legacy i rollback testovi. |
| control_plane/database.py | migrate, install_probe, check_readiness i save_channel odvajaju migrator od API-ja. | Psycopg, Fernet, save_config i redigovani pogledi. test_api.py. |
| control_plane/app.py | lifecycle_conflict prevodi konflikt u 409. | FastAPI i database.LifecycleConflict. test_lifecycle.py. |
| control_plane/tests/test_api.py | DatabaseFixture proverava vlasništvo test kontejnera, prijave i migracije. | unittest, Docker i PostgreSQL. ChannelApiTests i LifecycleTests. |
| control_plane/tests/test_lifecycle.py | LifecycleTests simulira transakcije i proverava privilegije, boot, recovery i konkurentnost. | DatabaseFixture i psycopg, pokreće Channel Manager CI. |

### Granice funkcija 003

[SQL migracija](../control_plane/migrations/003_operations.sql) zavisi od bootstrap uloga, 001, 002 i [DB ACL](../control_plane/database_acl.sql). Poslednja skripta ograničava CONNECT, TEMP i advisory brave u namenskoj bazi. Izvršava je DBA pri instalaciji i posle obnove. Testovi su u test_api.py i test_lifecycle.py.

| Funkcija | Odgovornost |
|---|---|
| save_config | Provera revizije, rezervacija, konfiguracija i audit u jednoj transakciji |
| set_enabled | Interna sinhronizacija enabled, revizije, porta i audita |
| enqueue_operation | Deduplikacija i serijalizacija namere, snapshot i supersede |
| register_worker | Boot ograda i registracija epoch-a pod sesijskom bravom |
| worker_session | Provera nivoa izolacije, PID-a i brave |
| claim_operation | Preuzimanje posla uz novi token |
| checked | Provera trenutnog posla i tokena |
| check_action | Ponovna provera autorizacije i revizije pred akciju |
| read_launch_config | Čitanje snapshot-a uz preuzet posao |
| release_runtime | Uklanjanje odgovarajuće runtime rezervacije |
| prepare_launch | Prenos ili potvrda postojećeg lease-a |
| record_observation | Opažanje za konkretni lease i epoch |
| finish_operation | Potvrda ishoda, Disable ili očuvanje odbijene prethodne generacije |
| begin_recovery | Vremenski budžet i kopiranje autorizovanog snapshot-a |
| adopt_operation | Novi token za potvrđenu generaciju na istom boot-u |

## Phase 1B.2.2 · Simulacija

Sve putanje su relativne u odnosu na control_plane/. Glavna regresija je tests/test_worker.py, a tests/test_api.py i tests/test_lifecycle.py proveravaju kompatibilnost.

| Fajl | Odgovornost i interfejs | Zavisnosti |
|---|---|---|
| policy.py | enforce_profile proverava lokalni bind, mreže i Caller za API i worker. ProfileViolation i InvalidConfiguration ostaju dostupni preko database.py. | ipaddress, models, settings |
| process_backend.py | Target povezuje slot, UUID i generaciju. Backend definiše inspect, start i stop. BackendError izoluje grešku slota. | dataclasses, typing, uuid |
| simulation.py | SimulatedBackend modeluje identitet, zauzet port, neizvestan izlazak i stale stanje. crash simulira potvrđeni izlazak. | process_backend, uuid |
| worker.py | kernel_boot čita host, validate_snapshot proverava konfiguraciju i tajnu. Worker.poll preuzima poslove, potvrđuje identitet i prati stanje. close oslobađa sesiju. | psycopg, database, policy, models, process_backend, Fernet |
| tests/test_worker.py | WorkerTests proverava ugovor u PostgreSQL-u i prekide u simulaciji. | DatabaseFixture, unittest, psycopg, worker, simulation |

## Phase 1B.2.3 · Trajni identitet i karantin

Putanje su od korena repozitorijuma. RT označava control_plane/tests/test_runtime.py, WR control_plane/tests/test_worker.py, DB control_plane/tests/test_lifecycle.py i LAB control_plane/tests/test_lab_review.py.

| Putanja | Ulaz, izlaz i odgovornost | Zavisnosti i greške | Provera |
|---|---|---|---|
| control_plane/manifest.py | Records.read i write prevode privatni JSON u rečnik i obratno. _directory šeta po deskriptorima. | Linux os, stat, json. Missing vraća None, ostale greške BackendError. | RT parent_link, invalid_manifests, crash_after_manifest |
| control_plane/persistent_simulation.py | identity i DiskSimulation.inspect/start/stop porede Target sa dva disk zapisa i vraćaju opažanje ili menjaju simulirani slot. | Records, UUID, SHA-256, boot iz proc. Nepodudaranje daje orphaned ili BackendError. | RT new_interpreter, recovery, crash_after_activation |
| control_plane/process_backend.py | Target dobija operation, revision i boot iz runtime lease-a. Backend prima Target i vraća stanje. | UUID i dataclass. BackendError za nepoznate dokaze. | RT i WR |
| control_plane/worker.py | Worker._quarantine povezuje tekuću operaciju i lease. _poll čita runtime i dozvoljava samo Stop/Disable u karantinu. | psycopg, procesni interfejs. Greške ostaju lokalne, gubitak sesije prekida rad. | RT i WR |
| control_plane/migrations/004_runtime.sql | record_quarantine prima kanal, generaciju i razlog. guard_quarantine ograničava promene, track_observation čuva poslednju potvrdu. runtime daje redigovani pogled. | Šema 003 i worker_session. Nevažeći lease, staro opažanje ili zabranjena akcija poništavaju transakciju. | RT upgrade, stale_and_permissions, DB |
| control_plane/database.py i control_plane/models.py | runtime_status prevodi red runtime u Status za API i OpenAPI. | psycopg i Pydantic. Nepouzdano daje unknown, neispravan red 503. | RT i control_plane/tests/test_api.py |
| control_plane/tests/test_runtime.py | RuntimeTests priprema izolovane direktorijume, restartuje worker i proverava API i DB. | DatabaseFixture, novi Python interpreter, TestClient. Neslaganje obara test. | Channel Manager CI |
| control_plane/tests/test_lab_review.py | LabReviewTests čita statičke predloške i proverava granice paketa, slotove, IP i putanje. | csv, json, pathlib. Bez sistemskog izvršavanja. | Channel Manager CI |
| lab/review/ | [Inventar i postupak](../lab/review/README.md) opisuju ulaze i ciljne jedinice za svaki slot, filtere, policy i predloške. | Samo pregled. Nedostajuće poreklo, ID, hash ili odobrenje znače NO-GO. | LAB, budući testovi u VM-u |

## GW-FLAKE-1 · Adresa testnog peer-a

- [gateway/tests/test_gateway.py](../gateway/tests/test_gateway.py) · GatewayTest.setUp čuva ID novog internog bridge-a. start_race_gateway poziva start_gateway sa privatnim Docker cidfile van mount-a, proverava puni ID i čita jedan docker inspect zapis. race_ipv4 proverava ID, ime, Running, status i NetworkID na traženoj mreži. Vraća numeričku adresu preko ipaddress.IPv4Address. Nedostajući ili nevažeći podaci prekidaju test. RaceAddressTest proverava i drugi interfejs, pogrešan identitet, zamenjenu mrežu i neaktivan proces.
- [gateway/tests/test_wait_state.py](../gateway/tests/test_wait_state.py) · unit test za `GatewayTest.wait_state` (ograničeno čekanje na objavljeno stanje, 100 × 0,1 s): kasno stanje se prihvata, zaglavljeno stanje pada. Dokaz: [gateway-peer-gone-test-stability.md](gateway-peer-gone-test-stability.md); bez Docker-a.
- [gateway/tests/broadcast_probe.py](../gateway/tests/broadcast_probe.py) · `sender_command()` pokreće FFmpeg → `srt-send` (drži SRT vezu 500 ms posle kraja toka, F-SEC11-1); `linger` uklonjen; dekodiranje `-xerror` nepromenjeno.
- [gateway/tests/test_broadcast_sender_url.py](../gateway/tests/test_broadcast_sender_url.py) · unit test komande pošiljaoca (`pipefail`, `srt-send gateway 11020 120 500`, hold > latencija, strogo dekodiranje ostaje).
- test_aborted_and_rapid_disconnect_recovery prosleđuje istu adresu za abort, disconnect i završni ffmpeg_sender → ffmpeg_sender_cmd. Ostali pozivaoci zadržavaju podrazumevani host gateway. test_100_synchronized_handshakes_no_payload_mixing daje istu adresu obema stranama trke A/B. Provera je trenutni snimak posle pokretanja. Promena endpoint-a kasnije ne pokreće novu pretragu.
- [gateway/libsrt/pin.env](../gateway/libsrt/pin.env) · pinovana verzija, commit, tree i SHA-256 manifest libsrt 1.5.7 (GATEWAY-SEC-1).
- [gateway/libsrt/build-libsrt.sh](../gateway/libsrt/build-libsrt.sh) · preuzima pinovani commit, odbija izgradnju ako se commit, tree ili manifest razlikuju, gradi samo deljenu biblioteku, pita IZGRAĐENU biblioteku za verziju (`srt_getversion`) i piše `libsrt-build.txt` sa SHA-256 fajla. Koriste ga Gateway, peer i sanitizer image.
- [gateway/tests/srtver.c](../gateway/tests/srtver.c) · ispisuje verziju i putanju libsrt koju je proces zaista učitao (`srt_getversion`, `dladdr`).
- [gateway/tests/test_libsrt_version.py](../gateway/tests/test_libsrt_version.py) · proverava binarnu verziju u Gateway, peer, FFmpeg i sanitizer image-u, SHA-256 fajla prema zapisu izgradnje, da nema distributivnog libsrt paketa i putanju koju razrešava loader.
- [gateway/tests/Dockerfile.ffmpeg](../gateway/tests/Dockerfile.ffmpeg) · test FFmpeg pošiljalac: Alpine 3.24.4 `ffmpeg-8.1.4-r0` sa libsrt 1.5.7 iz `gateway/libsrt`, distributivni libsrt uklonjen, build pada ako ostane trag; zamenjuje `bluenviron/mediamtx:*-ffmpeg` (libsrt 1.5.3-r1) u Gateway testovima, `broadcast_probe.py` i `dev/Dockerfile.netem-sender` (GATEWAY-SEC-1.1).
- [gateway/tests/srt_send.c](../gateway/tests/srt_send.c) · test-only stdin→SRT relej (libsrt 1.5.7): prazni bafer i drži vezu otvorenom `HOLD_MS` ≥ latencija pre `srt_close`, jer prijemnik libsrt-a odbacuje pakete koji još nisu dospeli kad stigne SHUTDOWN.
- [docs/evidence/gateway-srt-tail/tail.c](evidence/gateway-srt-tail/tail.c) · dijagnostička minimalna reprodukcija gubitka završnog SRT paketa (nije deo Gateway-a).
- [gateway/tests/race.c](../gateway/tests/race.c) · main prima port, marker, putanju barijere, IPv4 i opcioni režim. strtol i inet_pton formiraju sockaddr_in za libsrt. Neispravan unos daje 2 pre ready, inicijalizacija 3, barijera 4, neuspešno povezivanje u send/disconnect 10, slanje 11. Abort i dalje odmah zatvara socket. test_race_rejects_hostname_and_reports_failed_connect proverava odbijanje pogrešnih argumenata i stvarni kod 10 na portu bez Listener-a.

Za GW-SRT-1 race.c pre zatvaranja neuspelog blokirajućeg connect-a beleži srt_getlasterror, poruku i srt_getrejectreason. Python dodaje režim i indeks u assertion. Kodovi i rokovi ostaju isti.

## Phase 1B.2.4 · Slot 01

Putanje ispod su relativne korenu. Ugovorni testovi su u control_plane/tests/test_systemd.py, statičke provere u control_plane/tests/test_lab_review.py. Izvršni moduli nemaju dejstvo pri importu.

| Fajl | Pozivalac, glavni interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| control_plane/systemd_backend.py | Worker → SystemdBackend.command/validate uzima claim i zamrznuti snapshot. inspect/start/stop/certify/refresh mapiraju Target na zahtev, publish pravi channel.json, poll_loop zakazuje prolaze | os, json, Path, monotonic. Neodgovarajući profil, direktorijum, UID ili dokaz prekidaju akciju. contract, publish, stopped_freshness |
| control_plane/lab_service.py | systemd bira fiksnu ulogu po UID-u. supervisor pokreće Worker, broker i authority zovu serve. exchange povezuje jednu poruku i odgovor preko digest-a | Unix seqpacket, SO_PEERCRED, psycopg i Fernet. Pogrešan UID, duplikati, prekoračenje 4096 B ili timeout prekidaju vezu. peer_and_duplicate, timeout. Stvarni credentials i bus čekaju VM |
| control_plane/unit_broker.py | serve → validate i Broker.handle, ask traži svež odgovor za tačan korak. Vraća opažanje ili potvrdu slanja | Records, Lock, uuid. Fence odbija niže generacije, promenjen posao i ponovljenu akciju. stale_start_and_wire, job_change_at_fence, stop_during_start, drain_does_not_free_port |
| control_plane/slot_authority.py | Broker → Authority.check poredi Observation i Ledger.state sa ciljem. Ledger.certify, pulse i refresh pozivaju ograničene SQL funkcije | Zaseban DB login, UUID, privatni Records. Nema dokaza kad se boot, invokacija, sesija ili generacija ne podudaraju. independent_exit_and_replay, boot_reconciliation, fence |
| control_plane/systemd_slot.py | Broker i authority koriste SystemdSlot.inspect. Samo broker poziva submit i settle. trusted, verify_artifact i listener_bound proveravaju odobreni ELF, unit i kernel UDP tabelu | PyGObject Gio iz gosta, cgroup v2, procfs, D-Bus. Nepoznat posao, identitet ili artefakt ne odobravaju tranziciju. fixed_bus_methods i Manager dvojnik. Stvarni JobRemoved i socket zahtevaju VM |
| control_plane/migrations/005_authority.sql | migrate kreira exit_proofs i observer_session. authority_state daje ograničen JSON, certify_exit i confirm_empty izdaju potvrdu, authority_pulse označava epoch, guard_release troši jedan dokaz | PostgreSQL 18, 004, kl_authority iz bootstrap.sql i database_acl.sql. Zastareo ili nedostajući dokaz poništava transakciju. test_lifecycle, test_runtime, test_systemd |
| control_plane/worker.py i process_backend.py | Worker._execute i _stop proveravaju izlaz pre nastavka. JobPending odlaže obradu već prihvaćenog Stop-a. _poll obnavlja prazne slotove | BackendError čuva lease. test_worker i test_systemd |
| control_plane/database.py i models.py | API runtime_status i Status izlažu izvor systemd uz simulation i none | runtime pogled, Pydantic. Bez sveže potvrde unknown. test_api i stopped_freshness |
| control_plane/tests/test_systemd.py | unittest → SlotTests i WireTests. Manager menja samo testne podatke. Tri backend-a dele ugovor | PostgreSQL fixture i privremeni direktorijumi. Neusklađen ishod obara test. test_api.DatabaseFixture obezbeđuje poseban testni login za simulacije u test_lifecycle, test_runtime i test_worker |
| lab/review/render.py | Recenzent → render pravi nov direktorijum, sedam servisa, pravila, inventar i prazan dnevnik | pathlib, hashlib. Odbija postojeći cilj i neočekivane aktivacione veze. test_offline_slot_one |
| lab/review/network-plan.sh | Recenzent dobija tekst komandi za tri namespace-a bez izvršavanja | sh i cat. Syntax check, test_slot_routing za šablone. Proveriti nft u gostu |
| lab/review/preflight.py | Operater → inventory vraća JSON o VMX, CPU, KVM, dostupnom RAM-u, disku i alatima | procfs, os i shutil. Nedostupna provera zahteva obustavu. Očitavanje na hostu, bez kreiranja VM-a |
| lab/review/artifact_check.py | Recenzent → candidate, descriptor, digest, inventory proveravaju postojeći OCI layout, dva rootfs-a, ELF i MediaMTX | readelf, os, hashlib. Nesklad podiže grešku, uspešan izveštaj ostaje NO-GO do potpisa. test_privilege_bits |
| lab/review/kliper-authority.service, kliper-reader.service, kliper-source.service | Administrator pregleda fiksne uloge nezavisnog posmatrača, HLS probe i sintetičkog izvora | LoadCredential, netns, curl, FFmpeg. Bez automatske aktivacije. test_offline_slot_one i systemd-analyze verify |

## Phase 1B.2.5 · Oporavak, lab adapter i artefakti

| Fajl | Pozivalac, glavni interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| control_plane/migrations/006_vacant_proof.sql | certify_vacant, basis na exit_proofs, nova audit vrsta, operation_status za kl_api | 005. Stale i replay se odbijaju. test_systemd, test_lifecycle |
| control_plane/slot_authority.py | Ledger sa ponovnim povezivanjem, faze bind (idempotentna), adopt i certify praznog slota | Unavailable za bazu i kašnjenje. test_systemd |
| control_plane/unit_broker.py | Usvajanje nezabeleženog Start-a, pending bind, fence abort | IdentityMismatch. test_systemd |
| control_plane/lab_service.py | answer i result_of, zatvoreni kodovi greške | Nikad poruke ni tajne. WireTests |
| control_plane/worker.py | Unavailable bez karantina, vacant sa lease-om traži nezavisan dokaz | test_systemd |
| control_plane/lab_gate.py | LabGate.active proverava identitet gosta, hypervisor i artefakt | systemd_slot.trusted. test_lab_api |
| control_plane/app.py, database.py, models.py | Start, Stop i status operacije | enqueue_operation i operation_status. test_lab_api |
| lab/review/artifact_check.py, build_artifacts.sh | OCI layout, rootfs model, ELF, materialize | Bez Docker-a i izvršavanja. test_artifact_check |
| lab/vm/*.sh, autoinstall-user-data | Jedan izolovan QEMU gost | QEMU i KVM na hostu. 00–40 izvršene 16.12.2026. |

## Phase 1B.2.5 · ispravke i instalacioni mediji

| Putanja | Namena, interfejs i zavisnosti | Provera |
|---|---|---|
| control_plane/unit_broker.py, slot_authority.py | Broker._reconcile i Authority.check, _adopt, _vacant potvrđuju identitet ili prazninu preko systemd uz Ledger 006 | tests/test_systemd.py i probe_b25.py |
| control_plane/runtime_integrity.py, systemd_slot.py | mounted_image i verify_runtime povezuju mountinfo, sysfs, SquashFS i kanonski inventar sa verify_artifact | tests/test_installation.py, test_artifact_check.py |
| control_plane/app.py, wait_ready.py | lokalni profil, LabGate, wait_ready preko http.client na 18081 | tests/test_lab_api.py, health u gostu |
| lab/review/render.py, kliper-api.service, kliper-db.service, kliper-live.service | render proizvodi ručne systemd jedinice za Uvicorn, PostgreSQL i MPV | test_lab_review.py, test_installation.py i systemd-analyze |
| lab/review/network-plan.sh, reader.nft | generišu plan za iproute2 i ograničavaju HLS izlaz | statički pregled, nft u gostu |
| lab/install/guest.sh, packages.sh, application.sh | čuvaju granicu QEMU, proveravaju apt, venv, UID i staging | test_installation.py, offline.sim, pip dry-run |
| lab/install/credentials.py, database.sh, runtime.sh | create generiše tajne, cluster_id proverava PG18, runtime kontroliše loop mount i nft | test_installation.py, test_lifecycle.py, ponoviti u gostu |
| lab/media/resolve.sh, provenance.py | izolovani APT, verify proverava gpgv i SHA-256 paketa | signatures.log, manifest.tsv i offline.sim |
| lab/media/runtime.py, check_tree.py | emit iz OCI modela pravi tar za mksquashfs, inventory čita unsquashfs pseudo format | poređenje 531 zapisa sa candidate.json |
| lab/media/disc.sh, application.sh | genisoimage, isoinfo i git archive, provera svakog fajla | spoljni manifesti i SHA256SUMS |
| lab/vm/check_disk.py, common.sh, 30-run.sh, 40-rollback.sh | check koristi qemu-img info, VM pinovi i kontrolisani rollback | test_installation.py i read-only provera lanca |
| control_plane/tests/test_installation.py | InstallationTests, unittest i privremeni direktorijumi za negativne probe | Channel Manager CI |

## Zaštita instalacionih skripti (B1, B2)

| Fajl | Uloga | Test |
|---|---|---|
| lab/install/guest.sh | require_guest sa apsolutnim putanjama. Učitava se samo posle provere digesta | test_installation.py |
| lab/install/{packages,application,runtime,database}.sh | Isti zaštitni blok: dokaz čistog procesa iz /proc, restart, provera fajla, gosta i argumenata, fail-closed | test_guard_refuses_before_any_mutation |
| control_plane/tests/guard_probe.sh | Dvojnici naredbi u privremenom kontejneru, matrica slučajeva | test_installation.py |
| control_plane/tests/sysusers_probe.sh | Stvarni systemd-sysusers gosta, očekivani UID i GID | test_identities_with_the_guest_systemd_build |

`lab/review/artifact_check.py`, `disk_attrs`: čita proširene atribute; `ENOTSUP` (SquashFS bez xattr tabele) znači da ih nema.

`control_plane/secret_file.py`, `private_file`: fajl čiji je vlasnik servis bez grupnih i ostalih prava, ili njegov systemd kredencijal (root 0440, montiranje samo za čitanje, ACL samo za UID servisa). Testovi: `test_secret_file.py`.

`control_plane/tests/test_network_plan.py`: ceo mrežni plan slota 01 sa stvarnim `ip` i `nft` u privatnom namespace-u (`KLIPER_TEST_NETNS`). `test_reader_unit.py`: stvarna komanda reader unit-a uz preusmerenje.

## Phase 2B · DVR

Putanje, odgovornosti, javni interfejsi i testovi svih novih i izmenjenih fajlova su u [dvr-architecture.md](dvr-architecture.md#novi-i-izmenjeni-fajlovi). Zavisnosti: `gateway/dvr_sink.c` koristi `queue_lock.h`; `dvr/api.py` koristi FastAPI i `control_plane/secret_file.py`; ostatak `dvr/` samo standardnu biblioteku.
ADAPTER-1 F1 ([adapter1-f1.md](adapter1-f1.md)):

| Putanja | Odgovornost | Test |
|---|---|---|
| dvr/feed_journal.py | JournalWriter (nit pisca, red, aktivna grupa, envelope-i, S2–S5, E3), read_journal, evidence | dvr/tests/test_feed_journal.py |
| dvr/failpoint.py | hit(ime) šalje SIGKILL kad je KLIPER_FAILPOINT jednak imenu | A1CrashTest, A2CrashTest |
| dvr/tests/feed_crash.py | podproces za scenarije pada i stvaran ENOSPC | dvr/tests/test_feed_journal.py |
| dvr/tests/test_feed_locks.py | brave 0,35/3/7/30 s, maksimalno opterećenje, latencija | isto |

DVR-TAIL-1 ([dvr-tail-1.md](dvr-tail-1.md)):

| Putanja | Odgovornost | Test |
|---|---|---|
| dvr/segmenter.py, dvr/recorder.py, dvr/settings.py | `Segment.follow/pes_whole`, `SessionWriter._trim_tail/stop_wait`, `close_segment(seal=True)`; `Channel.control` (ograničeno čekanje Stop-a); `stop_wait_seconds` | dvr/tests/test_tail.py |
| dvr/tests/tailcheck.py | samo čitanje: `pes_report`, `strict_decode`, `video_frames` | dvr/tests/test_tail.py |
| dvr/tests/tailrig.py | rig: pravi `Channel` i API; Stop na zadatom bajtu (izvor nastavlja / nestaje); signal_lost, data_loss, source_reconnect, gašenje | dvr/tests/test_tail.py |
| docs/evidence/dvr-tail-1/ | `controls_160.py`, `proof_boundary.py`, `latency_stop.py`, `bench_packet.py`, logovi; `v1/` prva verzija | isto |

## Phase 2A · Administratorski panel

Putanje, javni interfejsi i testovi po modulu su u [dokumentaciji panela](admin-frontend.md#struktura-i-komponente). Phase 2D.1 dodaje `frontend/src/api/monitoring.ts`, `http-monitoring.ts`, `playback.ts`, `mock/monitoring.ts`, `mock/playback.ts`, `mock/signing.ts` i prepisan `components/Player.tsx`; ugovor je u [admin-frontend-api-contract.md](admin-frontend-api-contract.md).

Phase 2D.2 dodaje `frontend/src/components/playbackSession.ts` (životni ciklus playbacka: obnova URL-a, ponovno povezivanje, UI-1 i UI-2), `api/ticket.ts` (provera tiketa), `api/redact.ts` (uklanjanje URL-ova i parametara sesije iz poruka), `api/semantic.ts` i `api/proxy-snapshot.ts` (semantička provera monitoring ugovora iz PR #22), a `components/Player.tsx` je tanak prikaz stanja. Testovi: `tests/playback-reliability.test.tsx`, `tests/playback-security.test.tsx`, `tests/proxy-monitoring.test.ts`, `e2e/playback.spec.ts`. Opis je u [admin-frontend.md](admin-frontend.md#phase-2d2--pouzdanost-playbacka).

Phase 2D.2.1 dodaje `frontend/src/api/sanitize.ts` (`safeText`, `safeDetail`, `sanitizeJson`: serverske greške se nikad ne prikazuju sirove), `sanitizeTracked`/`sanitizeOperations` u `domain/lifecycle.ts` (stanje operacije i `sessionStorage` se grade samo od poznatih polja), namerno očuvanje playback-a u `components/playbackSession.ts` (reprodukcija, pauza, pozicija snimka), redosled snapshot-a u `api/proxy-snapshot.ts` i izolaciju fixture ubacivanja grešaka u `state/engine.tsx`. Testovi: `tests/hardening-secrets.test.tsx`, `tests/playback-resume.test.tsx`, `tests/hardening-monitoring-order.test.ts`, `tests/fixture-isolation.test.tsx`, `e2e/resume.spec.ts`, `e2e/isolation.spec.ts`, `e2e/close.spec.ts`. Opis i dokazi: [admin-frontend.md](admin-frontend.md#phase-2d21--ciljane-ispravke).

| Putanja | Odgovornost | Zavisnosti i provera |
|---|---|---|
| [frontend/src/](../frontend/src/) | React panel: API klijent i mock provideri, domenska pravila, stanje, komponente i stranice | React, React Router, hls.js. Vitest u `frontend/tests/`, Playwright u `frontend/e2e/`. |
| [frontend/scripts/](../frontend/scripts/) | Sintetički HLS, razvojni API sa privremenom bazom i Playwright kontejner | ffmpeg, Docker, `control_plane` (samo čitanje). |
| [frontend-ci.yml](../.github/workflows/frontend-ci.yml) | Testovi, build i demo e2e panela | Pinovana Playwright slika. |

## Phase 1B.2.9 · laboratorijski profil bez automatskog recovery-ja

| Putanja | Pozivalac, interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| control_plane/worker.py | Worker(auto_recovery=True): sa False _monitor ne zove begin_recovery, a _execute završava preuzet recover kao failed bez prepare_launch i Start-a | psycopg. test_lab_recovery, test_recovery_limit (podrazumevani profil) |
| control_plane/slot_authority.py | Authority(auto_recovery=True): sa False faza start odbija action recover | BackendError. test_authority_refuses_the_start_stage_of_a_recover |
| control_plane/lab_service.py | AUTO_RECOVERY = False je konstanta koju supervisor i authority prosleđuju | Bez okruženja i baze. test_lab_services_pass_the_policy |
| control_plane/tests/test_lab_recovery.py | unittest → LabRecoveryTests, pravi PostgreSQL, Manager iz test_systemd | Izlaz, restart, zakazan recover, Stop, authority i podrazumevani profil |

[Rezultati i plan primene](phase1b2.9-results.md).

## [Phase 2C · Proxy Video](proxy-video.md)

- `proxy/__init__.py` je oznaka paketa. `proxy/__main__.py` čita zaseban stdin i `proxy/example.json` kroz main. Provera CLI je opisana u vodiču.
- `proxy/profile.py` definiše Profile, resolve i command za FFmpeg. `proxy/branch.py` vodi Branch.offer, status, finish, nadzor procesa i DVR red.
- `proxy/timeline.py` preko ffprobe u Epoch.measure spaja dekodirane uzorke sa PTS-om zatvorenog segmenta. locate pronalazi kadar u datoj epohi.
- `proxy/test_proxy.py` proverava izbor backend-a, izolaciju i lookup. `proxy/check.py` generiše parove i testira Branch, Epoch, isolation i rolling na Linuxu. `.github/workflows/proxy-ci.yml` pokreće obe provere uz FFmpeg i DejaVu.

## [Phase 2C.2 · integrisani Proxy](proxy-contract-v2.md)

- `proxy/contract.py` daje lift, packet_pts, segment_target, start_message i pravila verzije. `proxy/timeline.py` dodaje RecorderEpoch.from_observer i proveru odmotanih paketa.
- `proxy/renditions.py` iz postojećeg muxed Proxy HLS direktorijuma (`index.m3u8` + `NNNNNNNNN.ts`, nepromenjeni) izvodi video-only i audio-only TS po traci izborom originalnih TS paketa (`derive`, čista funkcija bez FFmpeg-a; PMT prepisan, PCR-only paketi za audio, brojači kontinuiteta očuvani) i piše `master.m3u8` + `v/aN` playliste; `BANDWIDTH` je izračunat vršni bitrate po RFC 8216 §4.1 (tačna aritmetika, kratki završni segmenti); objava je *epoha* `ep-<id>` (URI-ji mastera, playlista i segmenata nose identitet izdanja, `serve` je jedini siguran čitač, `Expired` posle zadržavanja) sa jednim atomskim prebacivanjem `.view`; `reap`/`publish`/`withdraw` dele lock, zadržavanje se računa od povlačenja, svaka pojava PAT/PMT se proverava; neuspeh ili ubijen proces ostavlja prethodno izdanje, pad na < 2 trake ili nestanak indeksa povlači ceo pogled; nepodržan TS (više programa, ponovljen PID, loš CRC) se odbija; `identity`/`SegmentCache` za DVR izvođenje pri čitanju. `proxy/test_renditions.py`, `proxy/test_renditions_integrity.py` i `proxy/test_renditions_release.py` i `proxy/test_renditions_epochs.py` i `proxy/test_renditions_commit.py` (zapis potvrde i oznaka sekvence pre zapisa, jedna validacija pisca i čitaoca, potpun prozor, retention od stvarnog povlačenja, nezavisne kontrole recenzenta, vremenska konzistentnost playlisti, nikad potvrđena epoha, greške `fsync` kao `DurabilityError`, povlačenje, oporavak, izolacija čitaoca, Proxy privremeni fajlovi), `proxy/test_renditions_live.py` (regresije, uključujući nasumične nizove sa seed-ovima) i `proxy/browser/` (provera u Chromium/Firefox/WebKit, ručno, Docker), dokazi: `docs/evidence/proxy-renditions-2/`, `-4/`, `-6/`, `-11/`, `-13/`, `-15/` i `-17/`.
- `proxy/delivery.py` daje zajednički Budget, normalizaciju JSON i Outbox.publish/poll/ack/close. `proxy/branch.py` razlikuje legacy i integrisanu predaju.
- `proxy/coordinator.py` daje Generation.start/offer/status/finish, run_worker i watch_worker za roditeljski proces. Izvršavanje koristi standardnu Python biblioteku i FFmpeg.
- `proxy/contract-v2.schema.json` i `proxy/fixtures/` definišu razmenu. `proxy/test_v2.py` proverava sat, granice, gubitke, procese, primere i opcionu arhivu uz jsonschema 4.23.0. `proxy/check.py` proverava v2 na vidljivim brojevima kadrova.

- [P1 · DVR proba završetka](../proxy/dvr_loss_probe.py) proverava Outbox i Generation.finish sa ProxyStore 5df1335. add_loss u delivery.py sažima pokriće na 128 opsega. test_v2.py proverava proizvoljan redosled i dug zastoj.

- [P1 · watchdog](proxy-contract-v2.md) · proxy/coordinator.py koristi _read_final u watch_worker za ograničeno neblokirajuće čitanje POSIX cevi. proxy/test_v2.py WatchdogTests proverava delimično zaglavlje i telo, izlaz radnika i zakašnjenje.

## Phase 1B.2.12 · Caller lab profil

| Putanja | Pozivalac, interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| gateway/gateway.c `reconnect_policy.max_attempts`, `hold_exhausted` | Caller režim → najviše N poziva `srt_connect`, zatim stanje `Exhausted` (UDP vezan, heartbeat, čeka SIGTERM). Bez ključa ponašanje nepromenjeno | libsrt, jansson. Ključ odbijen za 0, negativne, >1000, nećelobrojne i Listener. test_caller_attempt_limit, test_gateway |
| gateway/tests/test_caller_attempt_limit.py | unittest → limit, nema drugog poziva, zauzet UDP port daje `BindFailed` bez `srt_connect` (connect_attempts=0), SIGTERM, nevažeći limiti | Docker, peer slika. Izvršeno lokalno |
| control_plane/systemd_backend.py `_validate_caller`, `CALLER_TEMPLATE` | supervisor → prihvata samo Caller 127.0.0.1:12020 → 127.0.0.1:12021, bez ACL-a, ID-a i tajne; šablon sa tačno `max_attempts=1` | Listener putanja nepromenjena. ValueError pri svakom odstupanju. test_caller_profile |
| control_plane/systemd_backend.py `CALLER_PROFILE`, `same` | `_validate_caller` poredi ceo instalacioni šablon sa fiksnim profilom (tip i vrednost), osim `channel_id`, `configuration_revision`, `latency_ms` | ValueError za svaku izmenu, dodati ili uklonjeni ključ. test_caller_profile |
| lab/upgrade/caller/rollback-007.sql | DB vlasnik → vraća `authority_state` na 005 i briše red 007 u jednoj transakciji. Odbija zakup, nezavršenu operaciju, noviju migraciju i Caller snimke bez `kliper.rollback_007_ack` sa tačnim brojem | Nije migracija (van `migrations/`). test_caller_rollback |
| control_plane/tests/test_caller_rollback.py | unittest → 006 kod na 007 bazi je NOT READY, rollback daje 006/006 READY, roll-forward, odbijanja | PostgreSQL |
| docs/integration/clipper-lab0/probe/clipper_lab0a_probe.py | URL + `monitor` token iz fajla → `live` (21 provera, samo šest GET ruta, jedini režim komandne linije, transport samo `http://127.0.0.1:18181`; `--poll-seconds` za 20 min monitoringa koji zatvara u slučaju greške, sa završnim dokazom i odvojenim, nepotvrđenim kriterijumima prihvatanja; jedna sesija za sve zahteve; `strict_equal` bez `bool == int`; tela odbijanja iz `NEGATIVE_BODIES`) ili `fixture` (40, sa negativnim mutacijama, samo lokalni testovi); preflight 200/200, UUID slota 01 iz odgovora, stabilno nasuprot dinamičkom, zapis samo dozvoljenih polja. Izlaz 0 samo ako je sve izvršeno i uspešno. `run(call)` radi i nad TestClient-om | HTTP |
| control_plane/tests/test_clipper_lab0a.py | unittest → probe nad pravom aplikacijom i PostgreSQL-om, pravi HTTP transport (loopback, bez preusmerenja i proksija) i skriptovani Engine koji pogrešno radi (L-1 do L-3, preflight 503, nema slota 01, loš UUID, identitet, tihe promene stanja, drift, telemetry ugovor, tajne) | PostgreSQL |
| control_plane/migrations/007_caller_profile.sql | migrate → `authority_state.eligible` za Listener ili tačno taj Caller | 005, 006. test_caller_profile, test_systemd |
| lab/review/caller/ | šablon `gateway-01-caller.json`, `gateway.nft.in` (par portova po smeru), `kliper-source-listener.service` (FFmpeg Listener, jedan prolaz) | Nije instalirano. test_caller_network |
| lab/review/render.py `render_caller` | `render.py NAME caller` → zaseban paket Caller datoteka (uključujući `gateway-caller-switch.nft` i `gateway-listener-restore.nft` za atomsku zamenu tabele) sa inventarom; podrazumevani paket nepromenjen | test_caller_network |
| control_plane/tests/test_caller_profile.py, test_caller_network.py | unittest → backend, SQL, pravila sa pravim nft | PostgreSQL, KLIPER_TEST_NETNS |
| docs/evidence/phase1b2.12/ | E2E skripta i izlazi (izolovani Docker, `--network none`) | Izvršeno lokalno |

[Opis i plan primene](phase1b2.12-caller-lab-profile.md) · [plan dijagnostike](evidence-unavailable-diagnostics-plan.md).

## Phase 1B.2.11 · authority sesija bez JIT-a

| Putanja | Pozivalac, interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| control_plane/slot_authority.py `Ledger._adopt` | Authority → svaka nova ili ponovo uspostavljena sesija dobija `statement_timeout=80ms` i `jit=off` | Bez JIT-a razmena ostaje u budžetu od 100 ms dok planer nema statistiku. test_authority_session |
| control_plane/tests/test_authority_session.py | unittest → limit nepromenjen, sesija bez JIT-a i kad server traži JIT, ponovna veza | DatabaseFixture (PostgreSQL) |

[Uzrok i dokazi](phase1b2.11-authority-jit.md).

## Phase 1B.2.10 · drugi ciljani upgrade paket

| Putanja | Pozivalac, interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| lab/upgrade/recovery-guard/build.sh | Vlasnik repozitorijuma → paket za gost na 3581146 (worker, slot_authority, lab_service), BASELINE iz tri stabla | git, render.py. Odbija druge izmene i cilj prvog paketa. test_upgrade_guard |
| lab/upgrade/recovery-guard/upgrade.sh | Gost → check, apply, rollback, kao prvi alat, uz proveru politike iz venv-a | Guard kao instaleri, guest.sh. UpgradeCycle, PolicyLoadTests |
| control_plane/tests/test_upgrade_guard.py | unittest → inventar iz prvog paketa, odbijanja, politika, ciklus u kontejneru | Docker (ciklus), git. Prvi paket mora ostati 46bbd7f6… |
| control_plane/tests/upgrade_probe.sh | Parametrizovan za drugi paket (PROBE_*, /p1) | Samo u kontejneru |

[Rezultati i plan primene](phase1b2.10-recovery-guard-upgrade.md).



Phase 2D.2.2: `api/sanitize.ts` je fail-closed (zatvorene liste poruka, polja i kategorija), `api/errors.ts` izvozi `isControlled`, `api/mock/playback.ts` ima `log` (vremena `issue()` i abort-a) i `deactivate()/activate()`, `state/engine.tsx` uklanja `window.__fixturePlayback` pri napuštanju demo režima. Testovi: `tests/hardening-failclosed.test.tsx`, `tests/fixture-isolation.test.tsx` (dopunjen), `e2e/isolation.spec.ts` (Demo → Odjava → API → DVR), `e2e/close.spec.ts` (merenje `issue()`/dispose).


Phase 2D.2.3: `api/validate.ts` (strogi parseri odgovora: UUID identifikatori, polja konfiguracije i statusa, operacija), `api/http.ts` (`checked()` validira svaki odgovor), `domain/lifecycle.ts` (`IdPolicy` `api|demo`, `poll` ne prati nevalidan zapis), `api/mock/playback.ts` (generacija i interni `AbortController` za `deactivate()`), `components/hlsEngine.ts` (opciona dijagnostika `window.__kliperHls`, samo ako je test napravi). Testovi: `tests/api-boundary.test.tsx`, `tests/mock-deactivation.test.ts`, `e2e/boundary.spec.ts`, `e2e/stall.spec.ts` (dijagnostička proba, `KLIPER_STALL_PROBE=1`).

## Gateway CI · dijagnostika pada (bez izmena produkcionog koda)

| Putanja | Pozivalac, interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| gateway/tests/ci_diagnostics.py | `broadcast_probe.py` i `test_gateway.py` → `scrub`, `health_subset`, `ts_report`, `save_sample`, `save_json` samo pri padu (best-effort: nikad ne baca izuzetak); bez zapisa ako nema `KLIPER_DIAG_DIR` | Bez Docker-a i mreže. Tajne i putanje se ne kopiraju (allowlist). Test: test_ci_diagnostics.py |
| gateway/tests/test_ci_diagnostics.py | unittest → redakcija, allowlist health-a, TS izveštaj (prekid brojača, gubitak sync-a, skraćenje), nema zapisa bez direktorijuma | 15 testova (uključuje regresije D1/D2), bez Docker-a |
| gateway/tests/broadcast_probe.py | `decode_rc != 0` → dodaje `diagnostics` (stderr dekodera, TS izveštaj, drugi prolaz bez `-xerror`, uzorak); uvek `host_load`, `sender_stderr` | `docker run … cat` čita fajl koji je upisao Gateway; greška prikupljanja ne skriva pad |
| gateway/tests/test_gateway.py `failure_evidence` | pad u `test_aborted_and_rapid_disconnect_recovery` → health, izlazni kod i izlaz Gateway-a, vremenska linija poslednjih 6 pokušaja | Ne čeka, ne ponavlja, ne menja asercije. Test: Docker, peer slika |

## Gateway Listener · oporavak posle nestalog klijenta (PR #31)

| Putanja | Pozivalac, interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| gateway/gateway.c `run_listener` (petlja prihvatanja) | `srt_accept` → posle neuspeha `srt_setsockflag`: `SRT_ECONNLOST` ili stanje BROKEN/CLOSING/CLOSED/NONEXIST = `peer_gone` (zatvori, oslobodi rezervaciju, `rejected/peer_gone`, nastavi); druga greška = `Error/socket_options_failed`, `options_fatal`, povratak −1 | `main` upisuje `Error` i izlazi sa 3. Autorizacija i rezervacija vlasnika nepromenjeni. Test: test_peer_gone_after_accept_keeps_the_listener, test_fatal_option_failure_is_not_reported_as_a_clean_stop |
| gateway/gateway.c `test_accept_delay_ms`, `test_accept_option_fault` | samo `KLIPER_TEST_HOOKS` image → zadržava prvi prihvaćeni soket, odnosno simulira grešku opcija | Release image odbija ključeve (kod 2). Test: test_invalid_config |
| gateway/tests/race.c režim `linger` | peer → poveže se, drži 250 ms, zatvori, kod 0 | Koristi `run_race_peer` u test_gateway.py |

## QA-1.1 · Medijski fixture-i

| Putanja | Odgovornost i interfejs | Zavisnosti i provera |
|---|---|---|
| [sources.json](../dev/qa_media/sources.json) | Zajednički referentni manifest 10 izvora, identitet, PTS, FPS, video i audio broj uzoraka | Fiksni ugovor, QA testovi |
| [generate.py](../dev/qa_media/generate.py) | `encode` — sekvencijalna lokalna H.264/AAC generacija i binarne oznake | FFmpeg, libx264, soak clock |
| [validate.py](../dev/qa_media/validate.py) | `video`, `audio`, `timing`, `validate` — nezavisne provere i hash-evi | FFmpeg, FFprobe, standardna biblioteka |
| [__main__.py](../dev/qa_media/__main__.py) | CLI za generaciju, postojeće izvore i integritet; `compare` za dva dokazna rezultata | QA generator i oracle |
| [test_qa_media.py](../dev/test_qa_media.py) | Lokalni pozitivni i negativni testovi, ponovljivost i prethodni DVR 2C.1 artefakti | unittest, FFmpeg, FFprobe |

[Vodič i rezultati](qa-1.1-media-fixtures.md).

## RE-1.1 · Release manifest

| Putanja | Pozivalac, interfejs i rezultat | Zavisnosti, greške i test |
|---|---|---|
| release/manifest.py | operater i CI → `generate`, `validate`, `verify`; `inventory`; funkcije `generate`, `validate`, `verify`, `write_output`, `parse_requirement`, `is_marker` | Standardna biblioteka, `git` i zaključani `packaging`; čita samo git objekte. Izlazni kodovi 0/2/3/4/5/70. [Ugovor](release/manifest.md) |
| release/inventory.py | `inventory` i `verify` → `create`, `verify`, `read_archive`, `inventory_of`, `check_declared`; piše `installed.json` i OCI arhive | Docker buildx i pinovan BuildKit; gradi iz git objekata; nepripisan fajl je 2, neslaganje 4, odsustvo inventara 5. [Ugovor](release/manifest.md#installed-inventory) |
| release/manifest.py, release/inventory.py (izvorni build) | `check_source_build`, `read_pin`, `docker_stages`; `sourced_files`, `check_built` | Jedini prihvaćeni build iz izvora je libsrt iz `components.json`. [Ugovor](release/manifest.md#source-builds) |
| release/tests/test_source_build.py | prihvaćen libsrt build i odbijanja: pin, skripta, faza, fajlovi, zapis | Bez Dockera; pravila usmerena na mali fixture |
| release/tests/test_inventory.py | sintetičke OCI arhive (bez Dockera) i stvarne gradnje neprijateljskih Dockerfile-a | Stvarne gradnje uz `KLIPER_BUILDKIT_ORACLE=1` |
| release/components.json | alat → klasifikacija svakog fajla, izvori zavisnosti, atestacije, ugovori, migracije | Preklapanje pravila je greška 2; neklasifikovan fajl je blocker |
| release/schema/manifest-v1.schema.json | `validate` → zatvoren podskup JSON Schema 2020-12 | Nepoznata ključna reč je greška 2; test slaganja sa `jsonschema` |
| release/tests/support.py | testovi → sintetički repozitorijumi sa fiksnim datumima | git; commit-i samo u privremenim direktorijumima |
| release/tests/test_generate.py | determinizam, poreklo, potpunost, odbijanje izvora, stvarno stablo | Stvarno stablo traži punu istoriju |
| release/tests/test_validate.py | parser, šema, semantika, slaganje sa nezavisnim validatorom | `jsonschema` iz release lock-a; bez njega se slaganje preskače |
| release/tests/test_verify.py | verify, artefakti, prioritet kodova, atomski upis | Prekid procesa oko svakog rename-a; greška drugog upisa |
| release/requirements.lock | operater i CI → `pip --require-hashes`; jedina zavisnost alata | `packaging==25.0`; druga verzija je kod 2 |
| release/tests/test_apk_reference.py | apk inventar naspram `sh` i BuildKit-a | Lažni `apk`; BuildKit uz `KLIPER_BUILDKIT_ORACLE=1` |
| release/requirements-test.lock | CI i razvoj → `pip --require-hashes` | ruff, jsonschema, packaging; CPython 3.12 Linux x86_64 |
| release/requirements-pip24.lock, release/requirements-pip25.lock | CI → posebna okruženja za poređenje sa pip 24.0 i 25.3 | Hash-pinovani; upisani u `components.json` |
| release/tests/test_pip_reference.py | gramatika lock reda naspram pip i packaging | Koristi pip interne funkcije bez indeksa; alat ne sme prihvatiti više ni zabeležiti manje |
| .github/workflows/release-ci.yml | PR i push na integracionu granu | Testovi, ruff, dva klona, izveštaj blocker-a; `contents: read` |

## QA-1.2 · Proxy semantička provera

| Putanja | Odgovornost i interfejs | Zavisnosti i provera |
|---|---|---|
| [qa_proxy.py](../dev/qa_proxy.py) | `run`, `verified_input`, `produce`, `validate_case`, `picture`, `validate_playlist` — stvaran CPU Proxy 2.0, nezavisno mapiranje PTS, semantički video i audio copy | QA-1.1, Proxy Generation, FFmpeg/FFprobe |
| [test_qa_proxy.py](../dev/test_qa_proxy.py) | Pozitivna matrica 10 kanala × 2 profila i negativni sadržaj, mape, HLS PDT i kontinuitet | unittest, lokalni sintetički TS |

[Vodič i izmereni rezultati](qa-1.2-proxy-content.md).
