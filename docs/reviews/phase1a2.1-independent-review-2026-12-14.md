# Kliper Media Engine • Nezavisna revizija Phase 1A.2.1

14. decembar 2026. • Zorin OS 18.1 • Docker Engine 29.1.3 • lokalna revizija bez izmene repozitorijuma

**Odluka: CHANGES REQUIRED.** Ne otvarati Phase 1A.3 dok ne budu zatvoreni nalazi R01–R05 i ponovljene ciljane provere. CI je zelen, ali postojeći testovi ne proveravaju sve invarijante posle nepovratnog gubitka writer-a, preciznost vremenskog budžeta i zaštitu rezerve pri prvom upisu.

[Pregledani commit](https://github.com/Hitman2002/kliper-media-engine/commit/f49dda925e2e1a7bba92a68d24906d68abbb6f7a) • [Razlika od Zorin osnove](https://github.com/Hitman2002/kliper-media-engine/compare/dfe90dd6a81167255011654e414a59a600991504...f49dda925e2e1a7bba92a68d24906d68abbb6f7a) • [Odobreni obim](https://github.com/Hitman2002/kliper-media-engine/tree/b0df942764e1d97639aa12d79df0eb6928b1bbef)

## Odluke

| Predmet | Odluka | Presudni dokaz |
|---|---|---|
| Native Gateway Core | APPROVED WITH CONDITIONS | Ingest, izolacija zdravog izlaza i reconnect rade u ponovljenim scenarijima. Pre proširenja zatvoriti R01–R03. |
| B1 • Media writer lifecycle | APPROVED | Detekcija i reaping u oba stanja, status Error i prekid readiness-a. Obračun izgubljenog reda je zaseban nalaz R02. |
| B2 • Gubici u publish transportu | APPROVED WITH CONDITIONS | Obe pauze su vidljive u brojačima. Za tvrdnju o kontinuitetu do playera treba i nezavisno praćenje HLS-a. |
| B3 • Watchdog bez izvora | APPROVED | Stalled tokom svih 53 osvežavanja u 15,62 s nakon povratka u Listening. |
| B4 • Kapacitet i disk | CHANGES REQUIRED | R02, R03. Rezerva je prekršena čak i bez konkurentnog upisa. |
| B5 • Izolacija lock-a | CHANGES REQUIRED | R01, R02. Nema zamrzavanja u testovima, ali ADR-018 i trenutni obračun nisu zadovoljeni. |
| DEV-1 • Autorizacija | CHANGES REQUIRED | R04, R05. Nedostaje usko ograničeno bezbedno gašenje i provera lokalnosti na svim testnim putanjama. |
| DEV-2 • CI | APPROVED WITH CONDITIONS | Postoje dev testovi i PR okidač. Potvrditi pravi PR run i dodati regresije za nove nalaze. |
| Phase 1A.2.1 | CHANGES REQUIRED | Otvorene su blokade u B4, B5 i DEV-1. |
| Phase 1A.3 readiness | CHANGES REQUIRED | Pre merenja više kanala potrebni su pouzdani brojači, disk, vreme čekanja i gašenje. |
| Shared Server Pilot readiness | CHANGES REQUIRED | Ranije blokade i konflikt politike izolacije ostaju otvoreni. |

## Blokirajući nalazi

### R01 • Vremenski budžet lock-a može biti prekoračen i posle povratka na CPU

**Mesto.** `gateway/queue_lock.h:20–23,44–65`, `gateway/gateway.c:869–872`, `docs/decisions.md:22` (ADR-018), `gateway/tests/test_writer_lock.py:111–112`.

**Dokaz.** Uslov `attempts < 20 || waited < 20000` prekida čekanje na zauzet mutex tek kada su zadovoljena oba praga. Prvo ide neposredni trylock, zatim najmanje 20 pauza po nominalnih 200 µs ako mutex ostane zauzet. CLOCK_MONOTONIC je odgovarajući sat. Relativna pauza nema garantovanu maksimalnu dužinu. Ako prva potraje 30 ms i mutex ostane zaključan, kod traži još 19 ponavljanja. Postojeći test prihvata čekanje do skoro 500 ms.

Zaseban C test uključuje originalni header, drži dva process-shared robust mutex-a u detetu i poziva funkciju serijski. Izmereno ukupno 40,373 ms bez dodatnog kašnjenja, 83,371 ms kada linker omotač produži svako spavanje na 2 ms i 71,023 ms kada samo prvo spavanje po redu traje 30 ms. To su kontrolisane simulacije. Na stvarnom testnom kontejneru sa limitom 0,06 CPU i pet throttled perioda izmereno je 78,010 ms za file i 20,177 ms za media. Maksimumi po redu ne dokazuju da su oba bila u istom prolazu petlje.

**Posledica.** Zdrav sink može kasniti i može rasti prijemni red. Dva odvojena budžeta nominalno daju oko 40 ms serijski. Nema dokazanog konačnog wall-clock maksimuma pri proizvoljnom descheduling-u.

**Minimalna ispravka.** Posle svakog buđenja proveriti apsolutni monotoni rok pre novog spavanja. Ukloniti obavezni minimum nakon roka. Ograničiti sledeću pauzu preostalim vremenom. Ako je cilj 20 ms za ceo ingest korak, deliti jedan rok između izlaza. Precizirati ADR i dodati test sa prvim buđenjem nakon roka koji zahteva nula narednih spavanja. Zadržati neposredni trylock za već blokiran red.

### R02 • Izgubljeni bajtovi ostaju u mrtvom redu do gašenja

**Mesto.** `gateway/gateway.c:659–679,778–798,828–839`, `gateway/media_sink.c:297–316,445–461,482–491`. Testovi `gateway/tests/test_writer_lock.py:177–197` proveravaju prvenstveno preživeli sink. `gateway/tests/test_acceptance.py:217–238` ne proverava jednakost za ugašeni File Sink tokom rada.

**Dokaz.** Posle završetka izvora i pre gašenja gateway-a, oba testa na release slici pokazala su trajan manjak.

| Slučaj | Primljeno | Zapisano ili SRT prihvatio | Prijavljeni drop | Razlika | Ostalo u redu |
|---|---:|---:|---:|---:|---:|
| File limit 200.000 B, opcioni sink | 5.257.420 | 199.844 | 4.200.484 | 857.092 | 855.776 |
| Media SIGSTOP izvan lock-a pa SIGKILL sa backlog-om | 6.392.752 | 783.020 | 4.271.172 | 1.338.560 | 1.338.560 |

U prvom slučaju ni red ne objašnjava 1.316 B već uklonjenih za upis. Kod drugog slučaja writer se više neće vratiti prema ADR-016. U oba slučaja tek završni shutdown vraća razliku na nulu. Kod ENOSPC na izdvojenom tmpfs-u takođe ostaje mrtav red. Ovo je odvojeno od gubitaka u publisher transportu.

**Posledica.** Monitoring potcenjuje gubitak do restarta. Pri brojanju samo primljenih bajtova, napretka i dropova izveštaj može biti netačan i kad gateway ispravno označi prekid.

**Minimalna ispravka.** Po potvrđenom izlasku writer-a pod oporavljenim mutex-om jednom zatvoriti bilans ponuđenih bajtova, uključujući in-flight podatke. Očistiti red, označiti prekid i izbeći dvostruko brojanje guard dropova i EOWNERDEAD. Neizvestan ishod sistemskog poziva prikazati posebno ako se ne može dokazati. Testirati bilans odmah po reaping-u, posle dodatnog izvora i nakon shutdown-a.

### R03 • File Sink može preći rezervu pre prve periodične provere

**Mesto.** `gateway/gateway.c:33,630–646,667–679` i `dev/output_budget.py:10–24`.

**Dokaz.** Na zasebnom praznom tmpfs-u od 12 MiB uz `min_free_bytes=10 MiB` upisano je 5.263.624 B. Ostalo je samo 7.144 KiB umesto najmanje 10.240 KiB, a File Sink je prijavio Healthy i stop_reason=none. Pri startu se proverava samo potrebnih 0 B, a sledeća kontrola dolazi na 8 MiB. Poseban tmpfs od 8 KiB sa rezervom 0 dao je očekivani output_no_space i ingest je nastavio. Sistemski disk nije punjen.

**Posledica.** Rezerva može biti narušena i pri jednom kanalu. Preflight sabira samo navedene putanje, na prvom filesystemu, i ne rezerviše prostor protiv konkurentnih upisa. U dev pripremi je trenutno navedena samo jedna putanja.

**Minimalna ispravka.** Pre prvog i svakog narednog bloka dozvoliti najviše stvarni višak iznad rezerve uz zaokruživanje na blokove. Ako nema mesta za sledeći upis, stati pre njega. Za više writer-a koordinisati budžet po filesystemu i razlikovati procenu od čvrste kvote. Ponoviti test sa 12/10 MiB i sa smanjenjem raspoloživog prostora tokom rada.

### R04 • Opoziv autorizacije blokira i kontrolisano gašenje

**Mesto.** `dev/kliper-dev.sh:9–16,26,31`, `dev/local_docker.py:73–94,109–115`.

**Dokaz.** Prva provera na laptopu bez markera zaista je odbijena. Po statičkom toku, `set -e` i bezuslovni poziv guard-a prethode izboru akcije, uključujući down. Nečitljiv JSON ima isti efekat. Posle uspešne autorizacije down i dalje zavisi od važećeg Compose fajla. Na aktivnom stack-u nisam pozivao down. Postojeća procedura za opoziv uklanja samo marker.

**Posledica.** Operator mora ponovo dati šira prava ili ručno upravljati Dockerom radi zaustavljanja već pokrenutih resursa.

**Minimalna ispravka.** Uvesti samo zaustavljanje uz zadržane provere lokalnog socketa, zabranjenih hostova i override-a. Proveriti identitet i vlasništvo već evidentiranih kontejnera, oznake projekta, servisa i putanju projekta nezavisno od parsiranja sadašnjeg Compose fajla. Pri neusaglašenosti odbiti akciju. Bez pokretanja, build-a ili brisanja volumena. Dodati izolovane negativne testove i slučajeve nedostajućeg markera i neispravne konfiguracije.

### R05 • Testovi ne proveravaju uvek lokalni endpoint

**Mesto.** `gateway/tests/test_gateway.py:55–59,68–70,110–113` i `gateway/tests/broadcast_probe.py:33–42`. `test_acceptance.py` i `test_writer_lock.py` delegiraju proveru istom modulu.

**Dokaz.** Statička analiza pokazuje da odluka o kompletnom preskakanju provere zavisi od neprazne vrednosti promenljive okruženja za GitHub Actions. Naredni Docker pozivi u testovima koriste podrazumevani CLI endpoint. Tako nestaju i provere lokalnosti i zabrana serverskih resursa. Nijedan udaljeni Docker endpoint nije kontaktiran. Ovo je rizik pogrešnog usmeravanja testova, ne tvrdnja o sticanju novih ovlašćenja.

**Minimalna ispravka.** I u CI obavezno proveravati lokalni engine, odbijati override-e i serverske resurse i fiksirati Unix socket. Izuzetak za privremeni runner ograničiti na trajni marker. Dodati mock testove koji potvrđuju da CI okruženje ne ukida te zabrane.

## Nezavisno izvršene provere

Izvor je `git archive` pregledanog SHA u radnom prostoru van klona. Tri zasebne slike, bez prepisivanja postojećih tagova. Svaki integracioni slučaj koristi svoju internu mrežu i privremene putanje. Sintetički FFmpeg, MediaMTX 1.21.2 i gateway sa libsrt 1.5.3. Testovi su delom tekli paralelno, pa brojeve ne treba koristiti kao izolovani benchmark hardvera.

| Lokalni skup | Ishod |
|---|---|
| Shell sintaksa, dev unit | Bash i sh prošli, 21/21 za guard i budžet |
| `test_acceptance.py`, release | 11/11 za 75,274 s, uključujući negativni test oba fault trigger-a |
| Odabrani `test_gateway.py`, release | 6/6 za 34,305 s. ENOSPC, nevalidna konfiguracija, limit posle restarta, R4, R5 i shutdown |
| `test_writer_lock.py`, release sa hook-ovima | 8/8 za 97,855 s |
| `test_writer_lock.py`, ASan/UBSan sa hook-ovima | 8/8 za 98,305 s. Bez prijavljenog pada u izlazu testova. Testovi hvataju deo stderr-a, pa sam prolaz nije dokaz da svaka dijagnostika izostaje. |

B1. Samo roditelj čuva PID (`media_sink.c:342–347`). SIGKILL je u dodatnim probama detektovan za 0,239 s u Listening i 0,547 s u Connected, računajući i docker exec. Obe provere health-a vratile su 1, writer_failed je true i continuity_ok false. Release testovi potvrđuju reaping bez zombija, nastavak File Sink-a i smrt dece nakon smrti roditelja. Automatski respawn nije deo ADR-016.

B2. U dva nezavisna 13-sekundna profila od 8 Mb/s pauziran je samo testni MediaMTX. Pauza 2,0 s dala je 43 sender drop događaja i 1.077.252 B. Pauza 2,8 s dala je 87 događaja i 1.928.384 B. Oba reda imala su nula dropova. continuity_ok je bio false, a overall_ready posle oporavka true. To su različite semantike. `media_sink.c:153–209,276–287` čita SRTO_SNDDATA i srt_bstats, akumulira statistiku po zatvaranju i čeka do nominalno jedne sekunde na planiranom zatvaranju. Sender dropovi su podskup prethodno prihvaćenih podataka po transportnoj metrici. Ne sabirati ih u bilans reda kao nove payload bajtove. ACK ne potvrđuje dekodiranje. HLS PTS rupe iz prethodnog izveštaja nisu ponovo merene.

B3/B5. Tokom 8 Mb/s testa sa trigger fajlovima, mtime je uzorkovan približno svakih 30 ms od uočene blokade. Zabeleženi maksimumi nisu gornja granica latencije. Svaki zaustavljen red prijavio je po jedan timeout. Posle SIGCONT i pražnjenja, oba bilansa su bila tačna u sva četiri slučaja, readiness se vratila, kontinuitet je ostao false. Nezavisni slučajevi u oba hook skupa potvrdili su napredak zdravog izlaza, SIGKILL media i opcionog file writer-a, očekivani izlaz 3 za obavezni File Sink, reconnect dok su oba reda zaključana i gašenje za manje od 10 s.

| Zaustavljen writer | CPU limit | Maks. čekanje file / media (ms) | Najveći opaženi razmak health (ms) | Vrh msRcvBuf (ms) |
|---|---:|---:|---:|---:|
| File | 0,5 | 20,106 / — | 278 | 121 |
| Media | 0,5 | — / 20,093 | 274 | 121 |
| Oba | 0,5 | 20,165 / 20,012 | 334 | 121 |
| Oba | 0,06 | 78,010 / 20,177 | 274 | 121 |

**Tumačenje 59 → 150 ms.** Prethodna razlika od 91 ms nije ponovljena. Dodatno serijsko čekanje jednog reda nominalno objašnjava oko 20 ms kada se poredi jedan blokiran red sa dva. Uzročnost ostaje otvorena. Raspored izvršavanja, paketni naleti i faza uzorkovanja utiču na opaženi vrh. `gateway.c:177,341` objavljuje msRcvBuf na približno 250 ms ili ređe. Kratak skok može promaći i moj prozor počinje nakon detekcije blokade. Nula nepovratnih prijemnih dropova u uzorcima ne dokazuje nepromenjenu latenciju. Za zaključak ponoviti sa istim unapred kodiranim izvorom i sinhronizovanim merenjem vremena prijema, čekanja, throttling-a i reda pre, tokom i posle blokade.

**Mehanika.** `queue_lock.h:79–91` koristi neblokirajući eventfd i poll sa ponovnim buđenjem do nominalnih 100 ms. Kod ignoriše greške čitanja i pisanja, ali provera reda se ponavlja. Atomic stop se postavlja bez mutex-a. Svaki writer ima zasebnu petlju od 60 × 50 ms pre SIGKILL, dve petlje mogu se sabrati. Završni waitpid i I/O nisu vremenski garantovani. Granica izvora se odlaže dok se ne dobije lock, stari red se odbacuje i menja generacija (`media_sink.c:76–93,289–304,381–386`).

**Robust mutex.** Nezavisni C test potvrdio je EOWNERDEAD, uspešan povratak posle consistent i ENOTRECOVERABLE nakon otključavanja nedoslednog mutex-a. U aplikaciji `gateway.c:104–127,701–704` i `media_sink.c:57–79,334–339` resetuju red pri EOWNERDEAD. Povratne vrednosti inicijalizacije i consistent nisu proverene. Ostale greške, uključujući ENOTRECOVERABLE, vode u _exit(5/6), potencijalno i u roditelju bez finalnog health-a. To je statički rizik. Nisam izazvao ENOTRECOVERABLE u samom gateway-u. Proveriti rezultate inicijalizacije, voditi eksplicitan fatalni status oštećenog reda i izbeći ponovnu upotrebu. SIGKILL testovi zaustavljaju writer na početku kritične sekcije, pa ne dokazuju svaku moguću polovičnu mutaciju.

## Kapacitet i performanse

**Stvarni upis preko 2 GiB.** Zaseban release gateway, samo File Sink, cap 8 GiB, rezerva 2 GiB. Sintetički video od 8 Mb/s, MPEG-TS muxrate 80 Mb/s sa stuffing-om, 240 s. Izlaz je nastao od praznog fajla. Izmereno 2.396.433.932 B primljeno = zapisano = veličina fajla. Alocirano 2.396.438.528 B prema st_blocks × 512. Nula dropova i timeout-a, najveće čekanje 3,525 ms. Ovo je test kapaciteta, bez tvrdnje o dekodiranju ili istovremenom MediaMTX prenosu tog profila. Ugrađeni test `test_acceptance.py:244–255` koristi sparse prefill. Ne mešati ova dva dokaza. Konfiguracija prihvata 8 i 16 GiB i odbija 16 GiB + 1 B. Pročitani su 64-bitni brojači i granice (`gateway.c:30–33,430–436,479,644–670`). Testovi budžeta koriste mock slobodnog prostora, uključuju deset planiranih putanja, postojeće veličine i odbijanje prekoračenja.

**Dva izlaza, po 60 s, 720p50.** Cgroup gateway-a sa 0,5 CPU i 256 MiB. CPU je približni broj jezgara iz razlike usage_usec kroz vreme sendera. Završni uzorak uključuje oko sekundu smirivanja. Memorija je memory.peak sa kešom i završna anon memorija, bez sendera i MediaMTX-a. Muxrate je video cilj + 1 Mb/s.

| Video cilj | Izmereno Mb/s | Primljeno = upisano = SRT prihvatio (B) | CPU | Vrh / anon MiB | Najduže čekanje file / media (ms) |
|---|---:|---:|---:|---:|---:|
| 8 | 8,969 | 67.117.128 | 0,0453 | 80,80 / 3,10 | 1,922 / 1,851 |
| 15 | 15,943 | 119.324.916 | 0,0507 | 133,09 / 3,63 | 1,281 / 2,172 |

Oba prolaza imaju continuity_ok=true, 0 timeout-a, 0 sender drop događaja i 0 prijavljenih nepovratnih prijemnih dropova. Zatvoreni ingest može zadržati samo poslednji uspešan uzorak. Iz ovih brojeva ne proizlazi garancija deset kanala.

## DEV, CI i spoljni dokazi

**DEV-1.** Na laptopu sam proverio odbijanje pre opt-in-a, eksplicitnu autorizaciju, režim 0600, prihvatanje, opoziv posle poređenja identiteta markera i ponovno odbijanje. `dev/local_docker.py:29–94` vezuje hash machine-id za razrešenu putanju socketa, ne za trajni identitet daemon procesa. U testovima su simulirani promena mašine i socketa, WSL, tuđi kontekst, nedozvoljeni endpointi, override promenljive, nebezbedan marker, serverski direktorijum i label-e staging/pilot kontejnera, mreža i volumena. Nijedan pravi server nije korišćen. Za WSL postoji samo simulacija. Provera je zaštita od greške operatera.

**DEV-2.** [GitHub Actions 49195486180](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49195486180) preko gh potvrđuje success za tačan SHA i sve navedene korake. `.github/workflows/gateway-ci.yml:2–7,16–21,30–47` sadrži push za fix granu, pull_request prema feature/local-media-pipeline, shell syntax, dev discovery, release, izdvojene hook i sanitizer korake. To potvrđuje konfiguraciju PR okidača, ne konkretan PR run za ovaj SHA. Lokalno nisam ponavljao ceo discovery, pilot niti sve sanitizer scenarije. Hook kod zavisi od KLIPER_TEST_HOOKS (`queue_lock.h:93–101`). Oba trigger fajla ostala su netaknuta na običnoj slici i nastavljen je upis. Hook slike su zasebno izgrađene.

**Claudeovi dokazi, odvojeno.** [Testovi](https://github.com/Hitman2002/kliper-media-engine/blob/f49dda925e2e1a7bba92a68d24906d68abbb6f7a/docs/evidence/phase1a2.1/test-results.md) navode 35 prolaza, 9 preskočenih i 1 odbijeni lokalni pilot test. [Merenja](https://github.com/Hitman2002/kliper-media-engine/blob/f49dda925e2e1a7bba92a68d24906d68abbb6f7a/docs/evidence/phase1a2.1/measurements.md) navode 2,35 GB na ranijoj verziji, HLS PTS praznine i trominutnu kalibraciju deset kanala. Ovi podaci nisu moji nezavisni rezultati. Rizici su MediaMTX OOM pri naletima, sinhroni upis health-a na isti volumen (`gateway.c:353`), nepotpuni krajnji SRT brojači i zaostali red pri nedostupnom publisher-u.

**TSan ostaje otvoren.** Nisam ponavljao TSan. Claude posle B5 navodi 67 upozorenja bez hook-ova (42 race, 25 lock-order) i 97 sa hook-ovima (63 race, 34 lock-order). Odsustvo gateway frame-a u konfliktu ne isključuje rizik u libsrt ili njegovom korišćenju. Tražiti sačuvane stekove, grupisati po uzroku i proveriti reprodukciju na pinovanoj verziji. TSan ne razrešava bezbednost između procesa. ASan/UBSan ne zatvaraju taj nalaz.

## Integracija bez dupliranja istorije

Potvrđeni su lokalni ancestry i udaljeni vrhovi 14. decembra 2026.

```text
feature/local-media-pipeline   ec8583823e7ed66052969ce17d749243e457a127
└─ dev/zorin-linux-setup       dfe90dd6a81167255011654e414a59a600991504
   ├─ remediation              9307a9fd1e05c6560746be27894f902c3d48f0b0
   │  └─ fix/media-pipeline-acceptance  f49dda925e2e1a7bba92a68d24906d68abbb6f7a
   └─ docs/project-scope-clarification  b0df942764e1d97639aa12d79df0eb6928b1bbef
```

1. Zatvoriti R01–R05 na fix grani, ponoviti ciljane regresije i novi CI. Pripremiti jedan PR iz fix grane u feature/local-media-pipeline. Time se uključuje ceo Zorin commit. [PR #1](https://github.com/Hitman2002/kliper-media-engine/pull/1) je potvrđen kao otvoren draft samo za Zorin. Posle prihvatanja zbirnog PR-a zatvoriti ga kao zamenjenog bez zasebnog spajanja.
2. Očuvati ancestry običnim merge commitom prema pravilima projekta. Tek potom proveriti da je Zorin predak cilja i otvoriti zaseban dokumentacioni PR u feature. Od zajedničkog pretka dokumentacija i fix trenutno nemaju zajedničke izmenjene putanje. Ponovo proveriti diff i CI posle ispravki. Ako se koristi squash, pre dokumentacionog PR-a posebno rešiti zajedničku osnovu.
3. Obim dokumentacije ostaje streaming, kontrola, monitoring, samostalni panel, DVR, arhiva i Live/DVR HLS. Glavna Kliper aplikacija upravlja video obradom korisničkih projekata. To ne dodaje zahteve gateway-u u ovoj reviziji.

**Pilot.** Ostaju R1–R3, N12, M1, R8, identitet za deploy, kvota i sukob ADR-011 sa AGENTS/CLAUDE oko izolacije projekta i korena. Detalji su u [prethodnoj reviziji](https://github.com/Hitman2002/kliper-media-engine/blob/f49dda925e2e1a7bba92a68d24906d68abbb6f7a/docs/reviews/phase1a2-zorin-review-2026-12-13.md). Nisu ponovo testirani na serveru.

**Završno stanje.** Klon je čist na f49dda9. Nema commita, integracije grana, izmene implementacije, pokretanja Phase 1A.3 ili intervencije na serveru. Tri revizijske slike uklonjene su po tagu bez prune-a. Privremeni opt-in opozvan je po odobrenju. Preostali gateway i MediaMTX projekta kliper-engine-dev prikazali su healthy uz deset sati neprekinutog rada. Za buduće upravljanje tim projektom sadašnji wrapper ponovo zahteva eksplicitnu autorizaciju.

