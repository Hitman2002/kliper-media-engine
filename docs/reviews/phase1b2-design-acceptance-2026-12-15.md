# Phase 1B.2 · Nezavisno prihvatanje dizajna supervisor-a (2026-12-15)

- Grana: `feature/phase1b2-supervisor`
- Design SHA: `5dc41b2a90a8b0a79dd7d7b4a2368d076b069c1a`
- Integrisana osnova: `e779128c8565f03fb5b5da7d51a284c53f62a6d7`
- Diff: samo dokumentacija (17 fajlova)
- PR #6 je integracioni PR za Phase 1B.1 (MERGED). Za design granu PR ne postoji i CI na `5dc41b2` nije pokretan.
- Channel Manager i Gateway CI na `e779128` su zeleni. Uslov A1 iz prethodne revizije je zatvoren.

Kod i sistem nisu menjani. Nisu korišćeni Docker daemon, korisnici, unit-i, polkit ni namespace-ovi. Ništa iz dizajna nije implementirano ni testirano. Ocene znače „dovoljno precizno za implementaciju", ne „potvrđen mehanizam".

Osnova za tvrdnje o platformi: systemd 255.4 (lokalna man strana i izvorni kod taga `v255`), polkit 124, `gateway/gateway.c` na design SHA.

## Odluke

| Stavka | Odluka |
|---|---|
| A · Izolacija identiteta | APPROVED WITH CONDITIONS |
| B · DB privilegije i operacije | APPROVED WITH CONDITIONS |
| C · Provisioning, identitet, recovery | APPROVED WITH CONDITIONS |
| D · Native artefakt i mreža | APPROVED WITH CONDITIONS |
| E · Matrica stanja i portovi | APPROVED WITH CONDITIONS |
| Systemd Unit Broker | APPROVED WITH CONDITIONS |
| DB model | APPROVED WITH CONDITIONS |
| Lifecycle matrica | APPROVED WITH CONDITIONS |
| Threat model | APPROVED WITH CONDITIONS |
| Plan implementacije | APPROVED |
| **Dizajn ukupno** | **APPROVED WITH CONDITIONS** |
| Shared-server pilot | CHANGES REQUIRED (blokiran) |

Svih pet prethodnih nalaza ima konkretan i ispravan odgovor. Preostale stavke su dopune, ne promena arhitekture.

## Dozvole za sledeći korak

1. **DB migracije i testovi privilegija: DA, odmah**, nad izolovanom lokalnom bazom. Stavke DB-1 do DB-5 rešavaju se u toj isporuci.
2. **Provisioning laboratorije: NE još.** Vidi blokade P-1 do P-4.
3. **Stvarni Start gateway-a: NE još.** Vidi blokade S-1 do S-6.

## Systemd Unit Broker

Model je izvodljiv.

**Potvrđeno iz izvora v255**
- Za `StartUnit`/`StopUnit` polkit dobija `unit` i `verb` (`dbus-unit.c`, `bus_unit_method_start_generic`). JS pravilo na polkit 124 može da ih ograniči.
- **Job mode se ne autorizuje.** Proverava se samo da je ime režima važeće. ADR je u ovome tačan.
- Rizik je konkretan: ko sme `start` jednog unit-a može poslati `flush`, koji otkazuje sve instalirane job-ove na sistemu (`transaction.c`, `JOB_ISOLATE || JOB_FLUSH`), ili `replace-irreversibly`. Zato broker ima smisla kao zaštita od kompromitovanog supervisor-a. Kompromitovan broker zadržava tu mogućnost. To je prihvatljivo u zasebnom VM-u, ne na deljenom serveru.

**Dopune**

1. **Job mode `fail` za Stop ne radi ono što matrica traži.** `fail` odbija transakciju kada unit već ima suprotstavljen job u redu (`transaction.c`: „Transaction ... is destructive"). Stop ne može preduhitriti Start koji još traje. Fiksirati `fail` za Start i `replace` za Stop. Bezbednost se ne menja jer polkit ionako ne ograničava režim.
2. **TOCTOU između InvocationID provere i StopUnit.** systemd nema uslovni Stop po InvocationID. Trka se zatvara invarijantom koju treba zapisati:
   - broker je jedini neprivilegovani pokretač unit-a;
   - drži bravu po slotu od provere do završetka job-a (`JobRemoved`);
   - gateway unit ima `Restart=no` i niko ga ne aktivira (nema `Wants=`, `Requires=`, socket, path, timer, `OnFailure=` ni `[Install]`).
   Pod tim uslovima se između provere i Stop-a može desiti samo izlazak procesa, pa nova invokacija ne može biti pogođena.
3. **Zakasneli zahtev.** Brava supervisor-a je DB sesijska, a sistemska akcija je van DB-a. Preporuka: zahtev ka brokeru nosi generaciju, a broker po slotu pamti najveću viđenu (u `StateDirectory`) i odbija manju. Time se zakasneli Start ili Stop odbija bez DB pristupa.
4. **Zavisnosti.** `StartUnit` povlači `Requires=`/`Wants=` bez posebne polkit provere. Gateway unit ne sme zavisiti od privilegovanog netns ili setup unit-a. Koristiti `AssertPathExists=` za namespace. `StopUnit` se širi na unit-e sa `Requires=`, `BindsTo=`, `PartOf=` prema cilju, pa takvih ne sme biti.
5. **Polkit pravilo.** Za broker UID: `YES` samo za deset tačnih imena i verbe `start`/`stop`. Za sve ostalo, uključujući zahtev bez `unit`/`verb`, izričit `NO`. Test pokrenut direktno kao broker UID mora očekivati da polkit **dozvoljava** `flush` na dozvoljenom unit-u (dokumentovan rizik). „Broker odbija proizvoljan job mode" odnosi se samo na broker protokol.
6. **Stop bez zabeleženog InvocationID** (pad posle StartUnit). Broker protokol traži očekivani identitet, a supervisor ga još nema. Broker treba da vrati InvocationID pri Start-u. Za Stop posle pada supervisor čita trenutni ID (čitanje preko D-Bus-a ne traži privilegiju). Pošto je unit statičan i vezan za kanal, ime unit-a dokazuje vlasništvo kanala.

## DB model i trajne operacije

Dobro: odvojeni loginovi, NOLOGIN vlasnici, oduzet `EXECUTE` od PUBLIC, trajni red sa polling-om (pad API-ja posle commit-a je pokriven), idempotentnost, fencing token, redosled brava i zadržavanje runtime porta.

Nedoslednosti koje treba rešiti u migraciji:

- **DB-1 · Disable se ne može završiti.** Matrica kaže da se posle izlaska postavlja `enabled=false` i oslobađaju rezervacije. Supervisor pisac menja samo claim, opažanja, ishod i runtime lease. `finish_operation` treba izričito da primeni prethodno autorizovani pending Disable.
- **DB-2 · Automatski oporavak nema rutinu.** Supervisor ne sme da pravi operacije ni da menja generaciju, a oporavak traži nov pokušaj. Dodati `begin_recovery` koja u bazi proverava nameru, budžet (3 u 5 min) i noviji Stop.
- **DB-3 · Nema trajnog snapshot-a po generaciji.** Posle PATCH-a tabela drži samo novu konfiguraciju i šifrat. Oporavak „poslednje autorizovane konfiguracije" bi pokrenuo pending izmenu ili ne bi mogao da radi. Snapshot (config i šifrat) čuvati uz operaciju/generaciju.
- **DB-4 · API readiness.** Sadašnji `check_readiness` čita `passphrase_ciphertext` radi provere ključa, a novi grantovi API-ju to zabranjuju. Odlučiti: uska rutina za proveru ili premeštanje provere. Inače C8 nazaduje.
- **DB-5 · Granica poverenja.** Funkcija `save_config` prima već izračunat config, pa kompromitovan API zaobilazi Python validaciju. Supervisor mora nezavisno validirati ceo snapshot (šema, profil, ACL, egress). Uz `SECURITY DEFINER` staviti `pg_temp` izričito poslednji u `search_path` i oduzeti `TEMP` i `CONNECT` od PUBLIC. Testirati pokušaj senčenja temp objektom.

Fencing preostala trka: statičan unit ne može imati dve instance, pa dupli proces nije moguć. Najgori slučaj je zakasneli Start kanala koji treba da bude ugašen. Zato zapisati da je usklađivanje **stanjsko**: svaki aktivan unit čija je namera `stopped` ili generacija zastarela biva zaustavljen, i kada se operacija izgubi.

## Lifecycle matrica

Potvrđeno: Stop posle izmene, pending PATCH, Disable zadržava port, rezervacija starog i novog porta, Restart sa proverom pre gašenja, odvajanje zastarele telemetrije od pada.

Dopune:
- **Restart hosta.** Traži se eksplicitan Start, ali `desired_state` ostaje `running`, pa bi oporavak video „nestao proces". Uz generaciju čuvati boot ID. Drugačiji boot ID znači bez oporavka.
- **Caller bez konekcije.** Gateway neograničeno ponavlja konekciju i ne izlazi. Definisati rok i da li se proces tada gasi ili ostaje uz status `failed`.
- **Orphan.** Potvrda operatera nema akciju u protokolu. Dozvoliti autorizovani Stop statičnog unit-a i za orphan.
- **PATCH/PUT sa `enabled=false` nad aktivnim kanalom.** Definisati odgovor API-ja (202 sa operacijom ili odbijanje uz posebnu rutu). Sada `enabled` prolazi kroz sinhroni konfiguracioni zahtev.

## A · Izolacija

UID po kanalu, odvojene grupe i direktorijumi, zaseban netns i odsustvo gateway-a u IPC i docker grupama rešavaju prethodni nalaz: gateway ne može do glavnog ključa, DB pristupa, tajni drugih kanala, supervisor socket-a ni tuđih procesa. To tek treba dokazati negativnim testovima.

Dopune:
- Status direktorijum piše nepoverljiv gateway, a čita supervisor koji je član svih grupa. Čitati uz `O_NOFOLLOW|O_NONBLOCK`, samo regularan fajl, ograničene veličine, i tretirati sadržaj kao nepoverljiv.
- Health JSON nema `channel_id`, reviziju ni generaciju. Obrisati status fajlove pre svakog Start-a, inače stari `Listening` potvrđuje bind. Gateway se ne mora menjati.
- U unit-e dodati `ProtectProc=invisible`, `ProtectSystem=strict` i zatvoren pristup `/run/dbus` i `/run/docker.sock`.

## D · Artefakt i mreža

Izvodljivo: netns po kanalu sa /30 vezama, bez forward-a; pinovan numerički IPv4; unija CIDR-a (`collapse_addresses` daje `/0` za dva `/1`). Bit-identičan C build je ostvariv, ali nije dokazan.

**Predlog jednostavnijeg rešenja.** Plan ionako traži da se referentni Alpine artefakt pokrene u laboratoriji radi poređenja. Za 1B.2 koristiti **izvezeni rootfs prihvaćenog image-a preko `RootDirectory=`** u systemd unit-u. To je isti binar i iste biblioteke kao u 1A.3, bez Docker-a u laboratoriji. Glibc build, drugi sysroot i ekvivalencija tada nisu potrebni. Native glibc ostaje opcija ako se pojavi konkretan razlog. (Nije testirano.)

Dopune:
- MediaMTX `srtAddress` prima jednu adresu, a predviđeno je deset linkova. Izabrati jednu servisnu adresu sa /32 rutama ili wildcard unutar netns-a uz nftables.
- MediaMTX: ugasiti RTSP, RTMP, WebRTC i API, HLS vezati samo za čitalački link, tražiti autentikaciju za čitanje. Inače kompromitovan gateway može da čita tuđe tokove. `ip_forward=0`.
- Kernel egress u laboratoriji je statičan. Ko bi menjao pravila za dinamičke Caller adrese (supervisor nema `CAP_NET_ADMIN`) nije definisano. To blokira produkciju, ne laboratoriju.
- Novi ADR više ne pominje File Sink, a gateway ga podrazumevano uključuje i čini obaveznim (`file_sink_enabled`, `file_sink_required` = 1). Supervisor mora da ga isključi ili ograniči po kanalu.
- Caller bind konflikt ne gasi proces (vidi se samo kao `Reconnecting`). Test stvarnog bind-a definisati za Listener i Caller posebno. Listener konflikt gasi proces.
- Postojeći dev stack se ne dira jer je laboratorija u zasebnom VM-u.

## Blokade pre provisioninga laboratorije

- **P-1** Konkretni fajlovi za pregled: manifest, unit-i, polkit pravilo, tmpfiles, netns/nft skripta i uninstall. Vodič sada opisuje postupak, ali ništa od toga još ne postoji, pa reproduktivnost i reverzibilnost nisu proverljive.
- **P-2** Broker dopune 1–6.
- **P-3** MediaMTX topologija (jedna adresa, ugašeni protokoli, read auth) i odluka o artefaktu.
- **P-4** Zaseban VM sa snapshot-om i izričito odobrenje vlasnika.

## Blokade pre stvarnog Start-a

- **S-1** DB-1 do DB-5 implementirani i testirani.
- **S-2** Status, polling, fencing i recovery prošli sa lažnim worker-om (korak 3 plana).
- **S-3** Negativni testovi izolacije (UID, fajlovi, netns, D-Bus, broker, polkit) prošli u VM-u.
- **S-4** Artefakt identifikovan i potvrđen (SHA-256).
- **S-5** File Sink, čitanje status direktorijuma i brisanje starog health fajla rešeni.
- **S-6** CIDR unija i Caller politika u supervisor-u; boot ID i rok za Caller definisani.

## Rizici samo za produkciju

Kompromitovan broker ili supervisor (deset kanala i job mode), dinamička egress kontrola, C2 (TLS, rate limit, timeout tela, audit neuspele autentikacije), C9 (uloge u produkciji, integritet audita), C11, rotacija ključa i vezivanje šifrata za kanal, oblik deployment-a na shared serveru (dizajn sa host UID-ovima i unit-ima nije primenljiv pod pravilom „samo naš Compose projekat").

## Šta potvrđuje tek praktična provera

Polkit pravilo na ciljnoj distribuciji, ponašanje `fail`/`replace`, hardening opcije i limiti (MemoryMax 320 MiB, CPUQuota, TasksMax 32), usvajanje procesa posle restarta supervisor-a, netns i nftables topologija, `RootDirectory=` sa Alpine rootfs-om, bit-identičan build ako se zadrži.
