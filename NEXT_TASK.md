# Sledeći zadatak · ciljana revizija drugog upgrade paketa

1. Nezavisna revizija alata i paketa ([plan i provere](docs/phase1b2.10-recovery-guard-upgrade.md)) i test-only PR za T-1.
2. Posle prihvatanja i posebnog odobrenja: rollback kopija, medijum i primena na VM, provere bez Start-a.
3. Zasebna bezbednosna stavka pre mrežnog povezivanja gosta. Tek zatim odluka o PR11-GW-1 i jednom Live Start-u. N-1 ostaje odvojen.

## Istorija

# Sledeći zadatak · Codex revizija 1B.2.9

1. Nezavisna revizija zaštite od automatskog recovery-ja ([rezultati](docs/phase1b2.9-results.md)).
2. Posle prihvatanja: izrada drugog ciljanog paketa (`FROM=3581146`), rollback kopija, medijum i primena uz posebno odobrenje, provere bez Start-a.
3. Zasebna bezbednosna stavka (pre mrežnog povezivanja gosta). Tek zatim odluka o PR11-GW-1 i jednom Live Start-u. N-1 ostaje zasebno.

## Istorija

# Sledeći zadatak · ciljana potvrda 1B.2.7.4

1. Nezavisna potvrda B-2 slučaja bez upisanog `start_job`, legitimnog oporavka i Stop-a ([rezultati](docs/phase1b2.7.4-results.md)).
2. Codex ocenjuje predlog uslovnog prihvatanja [B2-LAB-1](docs/risk-b2-lab-1.md). Trajno rešenje je obavezno pre produkcije.
3. Posle prihvatanja i posebnog odobrenja: [ciljana nadogradnja](docs/lab-upgrade.md), provere bez Start-a. Zatim PR11-GW-1 i eventualni Start. N-1 ostaje zasebno.

## Istorija

# Sledeći zadatak · kratka ciljana potvrda 1B.2.7.3

1. Nezavisna potvrda samo za B-1, B-2 i U-3 u draft PR #13 ([rezultati](docs/phase1b2.7.3-results.md)).
2. Posle prihvatanja i posebnog odobrenja: [ciljana nadogradnja](docs/lab-upgrade.md) postojećeg VM-a, provere bez Start-a i merenje celog authority poziva u gostu.
3. Tek zatim odluka o PR11-GW-1 i jednom novom Start-u sa markerima. N-1 ostaje zasebno.

## Istorija

# Sledeći zadatak · ciljana potvrda 1B.2.7.2

1. Nezavisna potvrda ispravki L-1 i U-1 do U-4 u draft PR #13.
2. Posle prihvatanja i posebnog odobrenja: [ciljana nadogradnja](docs/lab-upgrade.md) postojećeg VM-a, provere bez Start-a i merenje celog authority poziva u gostu.
3. Tek zatim odluka o PR11-GW-1 i jednom novom Start-u sa markerima. N-1 ostaje zasebno.

## Istorija

# Sledeći zadatak · revizija 1B.2.7.1, zatim ciljana nadogradnja

1. Jedna objedinjena nezavisna revizija draft PR-a za L-1 i L-2.
2. Posle prihvatanja i posebnog odobrenja: [ciljana nadogradnja](docs/lab-upgrade.md) postojećeg VM-a i provere bez Start-a.
3. Tek zatim odluka o PR11-GW-1 i jednom novom Start-u sa markerima. N-1 ostaje zasebno.

## Istorija

# Sledeći zadatak · dijagnostika pre novog Start-a

1. Izolovati prekid između systemd pokretanja i zapisa invokacije. Proveriti JobRemoved, Job, ListJobs, PID i cgroup sa dvojnicima.
2. Odvojeno proveriti writer_failed i incomplete_closes pri gašenju obaveznog media izlaza bez izvora. Sačuvati garancije izlaznog dokaza, zakupa i karantina.
3. N-1 ostaje zasebna provera PostgreSQL shutdown-a. [Rezultati i dokazi](docs/phase1b2.7-results.md).

Ne praviti markere i ne ponavljati Start bez nove odluke vlasnika.

## Istorija

# Sledeći zadatak · odluka o prvom stvarnom Start-u

1. Vlasnik pisano odlučuje o PR11-GW-1 i posebno odobrava (ili ne) jedan Start i markere.
2. Ako odobri: izvršiti [proceduru prvog Live testa](docs/first-live-procedure.md) na sačuvanom overlay-u, jednom.
3. Odvojeno odlučiti o N-1 (`KillMode=mixed` za `kliper-db`); traži izmenu unit-a, regresiju i novi APP ISO, pa nije preduslov za prvi test.

Bez odobrenja: ne praviti markere, ne slati Start, ne pokretati gateway ni SRT izvor.

# Prethodni zadaci

## Nezavisna revizija R-2 do R-4 · završena

Pregledati draft PR, posebno izmenu provere tajni (`secret_file.py`), i novi APP ISO. Zatim odluka o merge-u i ponovljena instalacija od čistog overlay-a bez korekcija. PR11-GW-1 zatvoriti ili dobiti pisanu odluku pre prvog Start-a. Prvi Start ostaje neodobren.

Proveriti diff od c12b606, matricu u guard_probe.sh i novi KLIPER_APP (SOURCE_SHA jednak završnom SHA). Bez merge-a i bez pokretanja gosta.

Proveriti diff od 2b7d6fc, regresije u test_installation.py i novi KLIPER_APP (SOURCE_SHA jednak završnom SHA). Bez merge-a i bez pokretanja gosta.

Pratiti [korake ponavljanja](docs/phase1b2.5-results.md#nezavisno-ponavljanje). Uporediti šest proba, oba medijuma, izolaciju, bazu i odbijanje promenjenog runtime-a. Bez merge-a ili instalacije. Za gostujući OS tražiti posebno odobrenje. Pre prvog Start-a potrebni su gateway provenance ili pisani izuzetak, odluka GW-SRT-1, negativne OS probe i saglasnost vlasnika.

[GW-SRT-1](docs/phase1b2.3-results.md) ostaje otvoren. Pri ponavljanju sačuvati stderr, mode, indeks, health i logove i primeniti instrumentisanu kampanju po §4 i §8 revizije. Pre izgradnje artefakta za prvo paljenje zahtevati zatvaranje nalaza ili posebno formalno prihvatanje rizika.

Proveriti [rezultate](docs/phase1b2.4-results.md), SQL 005, prava, karantin i dokaz izlaza za sve načine oslobađanja porta, prekid sesije, ponovljene i zastarele zahteve, JobRemoved, TOCTOU, pad između dispatch-a i evidencije, oporavak posle promene boot-a i interval osvežavanja. Proveriti [paket](lab/review/README.md) za jedan slot i svih sedam unit-a. Bez merge-a, izgradnje artefakta, promena hosta, VM-a i stvarnog Start-a. Naknadno posebno odobriti laboratorijski REST adapter i proveriti njegovo odbijanje van gosta.

## Prvi sintetički Listener, tek po odobrenju

1. Posle potvrde R-1–R-3 popuniti potpisani inventar, dokazati poreklo Alpine rootfs-a i MediaMTX-a. Uz odobrenje napraviti zaseban VM i početni snapshot. Primeniti pregledanu proceduru i proveriti rollback. Zabranjeno je korišćenje postojećeg dev stack-a.
2. Pre prvog paljenja implementirati i nezavisno dokazati R-4 i R-5, uključujući stvarni autoritet, manifest na disku, broker, ugovorne testove i S-1–S-6. Proveriti negativne UID, mount, polkit, IPC, netns, egress, tajne i resursne limite. Potvrditi da ostalih devet jedinica nije aktivno. Posebno odobriti jedno paljenje.
3. Samo u VM-u odabrati slot 01, potvrditi da je 127.0.0.1 UDP 12020 slobodan u kl-gw01, koristiti stvarni UUID i reviziju vezane za snapshot, ACL 127.0.0.1/32, latency 120 ms, Stream ID disabled i File Sink isključen. Proveriti privatnu MediaMTX putanju ch01. U ovoj verziji API komande vraćaju 501. Buduću aktivaciju omogućiti samo u laboratorijskom profilu.
4. Poslati jedan autorizovan Start sa idempotency ključem. Potvrditi tačan InvocationID, cgroup, UID, generaciju, applied revision, bind i listening bez izvora. Tek potom sintetički MPEG-TS Caller na loopback-u i proverljiv A/V marker. Tražiti napredovanje RX i Media Sink brojača bez gubitaka, privatni SRT 10.63.1.1:8890 i autentikovan HLS 10.63.2.1:8888/ch01/index.m3u8 sa rastućim sekvencama.
5. Prekinuti pri neslaganju identiteta, tajni u logu, neočekivanoj mrežnoj dostupnosti, gubitku paketa, OOM-u ili restartu. Ne gasiti nepoznat proces. Potvrđenom vlasniku poslati Stop, proveriti prazan cgroup i oslobođen runtime port. Konfiguraciona rezervacija ostaje do Disable. Proveriti odsustvo spontanog recovery-ja i sačuvati redigovane dokaze. Dalje pokušaje posebno odobriti.

Završna revizija, refactoring, optimizacija i dokumentovanje ostaju obavezni po [roadmap-u](docs/roadmap.md). Shared-server pilot je blokiran.

## Redosled i kriterijumi prihvatanja

1. Uskladiti [API ugovor](docs/api-contract.md) i OpenAPI sa modelom deset nezavisnih kanala. Definisati autentikaciju, prava čitanja i upravljanja, validaciju zahteva i greške. Testirati odbijanje neovlašćenog pristupa i neispravnog unosa pre promene stanja.
2. Uvesti perzistenciju konfiguracije i željenog stanja. Za SRT Listener proveriti lokalnu adresu, dodelu i jedinstvenost portova, uključujući konkurentne zahteve. Za Caller proveriti remote host i remote port. Validirati opseg portova, režim, Stream ID politiku, passphrase i SRT latency sa eksplicitnom jedinicom. Tajne čuvati zaštićeno, izostaviti ih iz odgovora i logova. Proveriti oporavak posle restarta i odbijanje nevažeće izmene bez gubitka prethodne konfiguracije.
3. Uvesti Start, Stop i Restart za pojedinačni kanal. Serijalizovati operacije po kanalu, obezbediti idempotentnost ponovljenog zahteva i sprečiti duple procese. Supervisor prati identitet procesa, izlazni kod i vreme promene, uz ograničene pokušaje oporavka. Proveriti izolaciju ostalih devet kanala.
4. Prikazati tri odvojena stanja prema matrici ispod. Centralni monitoring prikazuje sve kanale, starost telemetrije, signal, bitrate, transport, oba sink-a i Live HLS URL kada je putanja spremna. Očekivani reconnect na granici izvora voditi zasebno od neočekivanog prekida. Razlikovati retransmisije od nepovratnog gubitka.
5. Pokriti testovima konfiguraciju deset kanala, oba SRT režima, konflikte portova, restart kontrolera, pad procesa, zastareli health i namerni Stop. Ažurirati OpenAPI, operativni vodič, troubleshooting i dijagrame zajedno sa implementacijom prema [planu dokumentacije](docs/documentation-plan.md).

## Obavezna semantika stanja

| Događaj | desired_state | observed_state | process_health | Akcija |
|---|---|---|---|---|
| Uredan Stop završen | stopped | stopped | inactive | Ne restartovati |
| Proces neočekivano izašao | running | failed | exited | Zabeležiti uzrok i primeniti ograničeni oporavak |
| Listener čeka signal | running | listening | healthy | Prikazati odsustvo signala |
| Zastarela telemetrija | running | unknown | unknown | Proveriti proces i vreme poslednjeg zapisa |

Ovo su predložene vrednosti za API. Posle urednog gašenja writer-i mogu ostaviti sink health `Error` i raniju vrednost `signal_present=true`. Pre ocene kvara uporediti poslednju komandu, identitet i životni ciklus procesa sa svežinom telemetrije. Namerno zaustavljanje mora biti vidljivo bez lažnog alarma.

File Sink ostaje testni izlaz. DVR sesije i retencija zahtevaju zaseban plan. Sečenje, montaža i eksport klipova pripadaju glavnoj aplikaciji. Shared-server pilot je blokiran prema [otvorenim rizicima](PROJECT_STATUS.md).

## Arhivirani kriterijumi Phase 1A.3 za završeni pokušaj

## Preflight i odluka o startu

1. Zabeleži integrisani SHA, čistoću radnog stabla, uspešan GitHub CI za taj SHA, verzije OS-a, Docker Engine-a, Compose-a i digest-e slika. Proveri lokalni socket i guard. Ne podešavaj CI promenljive za zaobilaženje lokalnih provera. Privremeni opt-in opozovi na kraju samo ako ga je ovaj test napravio.
2. Napravi manifest jedinstvenog projekta sa oznakom vlasništva, identifikatorom pokretanja, zasebnim mrežama, kanalima, slobodnim portovima, procesima, putanjama i imenima plejlista. Popiši postojeće resurse radi poređenja. Ne koristi aktivni dev projekat niti njegovu staru mrežu. Pre dugog rada kratko proveri gašenje, očuvanje podataka i ponovljeni cleanup samo nad testnim ID-jevima.
3. Koristi 10 različitih unapred enkodiranih izvora sa proverljivim audio i video oznakama. Zabeleži kontrolne sume i mapiranje izvor → SRT kanal → fajl → HLS. Koristi stream copy, bez transkodovanja tokom prenosa. Proveri trajanje, vremenske oznake, eventualne granice ponavljanja i očekivani obim sa MPEG-TS overhead-om.
4. Postavi 8 GiB po File Sink-u i najmanje 80 GiB zajedničkog recording budžeta. Podrazumevanih 20 GiB nije dovoljno. Na lokalnom testnom disku zahtevaj najmanje 150 GiB slobodno pre starta. Za svaki filesystem proveri preostali rast svih fajlova, izvore, HLS, health, logove i rezervu. Ako račun zahteva više prostora, primeni viši uslov. Aplikativna provera nije kvota.
5. Početni zbirni RAM limit svih testnih procesa je 7,75 GiB. Neposredno pre starta očitaj MemAvailable, swap i cgroup limite. Obavezno ostaviti najmanje 2 GiB preko budžeta za OS i postojeće procese, više ako bazna merenja pokazuju veće oscilacije. Zabeleži dogovorenu marginu. Bez pokrića za limit i marginu odloži test. Ne oslobađaj RAM prekidanjem tuđih procesa.
6. Ako neki uslov nije potvrđen, zabeleži NO-GO i razlog. Za GO sačuvaj manifest, plan prekida i rezultate kratke provere. Ne menjaj gateway radi prolaza.

## Merenje i prolaz

- Najmanje 60 minuta neprekidnog istovremenog rada od trenutka kada poslednji od deset kanala potvrdi signal, oba sink-a i Live HLS. Zagrejavanje i završno pražnjenje ne ulaze u period.
- Na svakih 5 s prikupi vreme, CPU i throttling, RAM i swap, OOM, disk I/O i slobodan prostor, PID i restarte, starost health zapisa, bitrate, transportne gubitke, redove i brojače po kanalu i sink-u. Čuvaj originalne uzorke i maksimalne vrednosti.
- Za svaki sink zasebno važi `received_bytes = rezultat + queue_occupancy_bytes + in_flight_bytes + dropped_bytes + unknown_bytes + unobserved_bytes`. Rezultat je `written_bytes` ili `srt_accepted_bytes`. Ne sabiraj ponovo gubitke iz lock statistike. Pri završetku posle pražnjenja zahtevaj nulu za sve dodatke, bez gubitaka i nepotvrđenih zatvaranja. Proveri stvarni rast fajla. SRT prihvatanje samo po sebi ne dokazuje prijem.
- Pri svakom osvežavanju HLS-a proveri napredovanje sekvenci, dostupnost novih segmenata, vremenske oznake, odsustvo neočekivanih prekida i reprodukciju. Proveri da audio i video oznake u snimku i HLS-u odgovaraju isključivo izvoru tog kanala.
- PASS zahteva deset potpunih intervala sa zajedničkih 60 minuta, neprekinutu evidenciju, tačan bilans, izolaciju i uredno gašenje. Izveštaj treba da sadrži rezultate za svaki kanal, zbirne vršne vrednosti, događaje, uzrok odstupanja i stanje pre i posle testa.

## Kada i kako prekinuti

Odmah prekini pri mešanju sadržaja, prekidu HLS-a, gubitku, unknown bajtovima, netačnom bilansu, padu ili restartu procesa, OOM događaju, dostizanju limita ili opasnosti po rezervu, RAM marginu i postojeće servise. Za prolazno unobserved stanje ili zastarelu telemetriju predlog praga je tri uzastopna uzorka od 5 s. Zabeleži prvi događaj i ne proglašavaj nepotpun interval uspešnim.

Zaustavi testne izvore, ograničeno sačekaj pražnjenje redova, sačuvaj poslednji health, statistiku i logove. Ponovo potvrdi vlasništvo, zaustavi samo sopstvene procese i proveri da su originalni resursi očuvani. Ako je identitet nejasan, obustavi automatsko uklanjanje. Ne koristi globalni prune. Sačuvaj rezultate bez tajni i ažuriraj [status](PROJECT_STATUS.md).
