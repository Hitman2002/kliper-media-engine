# Phase 1A.3 · Operativni vodič za lokalni test

**Status** · [Kratka kalibracija 1A.3.1](phase1a3.1-results.md) uspešno je proverila svih deset HLS izlaza. [Produžena kalibracija](phase1a3.2-results.md) ima FAIL po kriterijumu krajnjih medijana. Uslovi za odobrenje jednosatnog testa opisani su u [Phase 1A.3.3](phase1a3.3-results.md). Svaki aktivan prenos zahteva svež GO, uključujući jedan kanal. [Osnovni kriterijumi](../NEXT_TASK.md) i [prihvaćena revizija](reviews/phase1a2.3-final-review.md) ostaju merodavni.

![Tok jednog kanala i nadzor](diagrams/phase1a3.svg)

[Mermaid izvor](diagrams/phase1a3.mmd) · [SVG](diagrams/phase1a3.svg)

## Topologija i identitet

Svako pokretanje dobija privatan direktorijum u `/tmp/kliper-soak-<uid>/kliper-soak-<16 hex>`. Docker CLI kreira projekat sa oznakama `com.docker.compose.project` i `io.kliper.soak.owner` (putanja alata i ID pokretanja). Jedan interni bridge `<projekat>-net` ne objavljuje portove na hostu. Sender `tx-chNN` šalje na `gw-chNN`. Zasebna lozinka za objavu ograničava svaki gateway na sopstvenu putanju zajedničkog MediaMTX procesa `media`. SRT koristi 8890/UDP. HLS sonda na hostu pristupa IP adresi tog bridge-a na 8888/TCP. Čitanje je otvoreno na izolovanoj mreži. Koristi samo sintetički sadržaj.

| ID | Sender → Listener | UDP | Oznaka x / ton Hz | File Sink | Live HLS |
|---|---|---:|---:|---|---|
| ch01 | tx-ch01 → gw-ch01 | 11020 | 100 / 500 | ch01/out/record.ts | /ch01/index.m3u8 |
| ch02 | tx-ch02 → gw-ch02 | 11021 | 200 / 600 | ch02/out/record.ts | /ch02/index.m3u8 |
| ch03 | tx-ch03 → gw-ch03 | 11022 | 300 / 700 | ch03/out/record.ts | /ch03/index.m3u8 |
| ch04 | tx-ch04 → gw-ch04 | 11023 | 400 / 800 | ch04/out/record.ts | /ch04/index.m3u8 |
| ch05 | tx-ch05 → gw-ch05 | 11024 | 500 / 900 | ch05/out/record.ts | /ch05/index.m3u8 |
| ch06 | tx-ch06 → gw-ch06 | 11025 | 600 / 1000 | ch06/out/record.ts | /ch06/index.m3u8 |
| ch07 | tx-ch07 → gw-ch07 | 11026 | 700 / 1100 | ch07/out/record.ts | /ch07/index.m3u8 |
| ch08 | tx-ch08 → gw-ch08 | 11027 | 800 / 1200 | ch08/out/record.ts | /ch08/index.m3u8 |
| ch09 | tx-ch09 → gw-ch09 | 11028 | 900 / 1300 | ch09/out/record.ts | /ch09/index.m3u8 |
| ch10 | tx-ch10 → gw-ch10 | 11029 | 1000 / 1400 | ch10/out/record.ts | /ch10/index.m3u8 |

## Preduslovi i redosled

Radi iz korena čistog klona ove grane, kao običan korisnik. Potrebni su Python 3.11+, Git, GitHub CLI, ss, FFmpeg sa libx264 i AAC, ffprobe, systemd korisnička sesija, cgroup v2 sa systemd Docker drajverom, lokalni Engine i Compose. Za verzije slika pogledaj [resurse](../dev/soak/resources.py). FFmpeg i MediaMTX slike po digest-u moraju biti u lokalnom kešu. Gateway se gradi iz prihvaćenog Dockerfile-a posle provere budžeta. Ne koristi SSH, udaljeni daemon, CI izuzetke ili stare dev resurse.

```bash
git status --short --branch
git rev-parse HEAD
python3 -B -m unittest discover -s dev -v
dev/soak/launch.sh sources
dev/soak/launch.sh preflight
```

Prva priprema enkodira deset osamsekundnih testnih TS fajlova 720p25 sa promenljivom bojom, belim kvadratom i različitim tonom. Naknadni pozivi proveravaju SHA-256 i audio/video otiske. Manifest je u `sources/sources.json`. Izvori se ponavljaju lokalno uz `-stream_loop -1 -re -c copy`. Muxrate od 9 Mb/s daje oko 3,77 GiB po kanalu za sat. Provera uključuje 3800 s i dodatnih 10% za odstupanja. Enkodovanje je završeno pre merenja. Sonde dekodiraju HLS radi provere reprodukcije.

Sačekaj GO. Proveri lokalni opt-in prema [lokalnom vodiču](local-media-pipeline.md). Ako marker ne postoji, autorizuj samo za ovu sesiju. Ne menjaj postojeći ili neispravan marker. Sledeći primer važi samo za prethodno neautorizovan računar.

```bash
(
  set -e
  marker="$HOME/.config/kliper-engine/dev-host.json"
  test ! -e "$marker" && test ! -L "$marker" || exit 1
  python3 dev/local_docker.py authorize
  stamp=$(stat -c '%i %a %Y' "$marker")
  trap 'test "$stamp" = "$(stat -c "%i %a %Y" "$marker")" && python3 dev/local_docker.py revoke' EXIT
  dev/soak/launch.sh calibrate
)
```

Ako već imaš važeći marker, pokreni samo `dev/soak/launch.sh calibrate`. Kalibracija zahteva najmanje 30 zajedničkih sekundi posle zagrevanja i potvrdu sledećeg segmenta na svakoj putanji. Zato merenje tipično traje 35–40 s. Pre narednog koraka pregledaj report, očuvanost postojećeg stack-a i uspešno dvostruko čišćenje. Samo posle posebnog odobrenja za puni test, PASS kalibracije na istom SHA i izvorima, zelenog CI-ja i svežeg GO, komanda uz važeći opt-in je `dev/soak/launch.sh soak --approve-soak`. Za privremeni marker primeni isti obrazac opoziva. Merenje traje najmanje 3600 s od spremnosti svih kanala. Trenutna faza ne pokreće ovu komandu.

## Produžena kalibracija 1A.3.2

| Komanda iz korena | Minimum posle zagrevanja | Namena |
|---|---:|---|
| `dev/soak/launch.sh calibrate` | 30 s | Kratka provera. Jedina može zapisati zajednički marker `calibration.json`. |
| `dev/soak/launch.sh calibrate-extended` | 600 s | Stabilnost deset istovremenih čitalaca. Zaseban `extended-result.json` u direktorijumu pokretanja. |
| `dev/soak/launch.sh soak --approve-soak` | 3600 s | Dugotrajni test. Zahteva zasebno odobrenje vlasnika i kratki PASS na istom SHA sa istim izvorima. |

Za produženi režim prvo potvrdi uspeh gateway CI na istom SHA i ponovi preflight. Tek za GO upotrebi gornji postupak za privremeni opt-in sa komandom iz drugog reda umesto kratke provere. Režim ponovo proverava CI i resurse, čeka sve putanje, zatim meri zajednički interval i narednu granicu segmenta. Važe iste provere, prekid i dvostruko čišćenje. Ni PASS ni neuspeh ne menjaju kratki marker. Produženi PASS nije dozvola za soak.

### Kriterijum 1A.3.3

[Originalni FAIL](phase1a3.2-results.md) ostaje odluka za merenje pod prethodnim pravilima. [Nezavisna revizija](reviews/phase1a3.2-memory-acceptance-2026-12-14.md) preporučuje kratku proveru na novom SHA-u i zasebno odobrenje za sat rada. Novi desetominutni test nije preduslov.

| Provera | Granica i osnova |
|---|---|
| MediaMTX kernel vrh | Strogo ispod 1843,2 MiB. Hard limit je 2176 MiB. |
| Rast ukupne memorije | Theil–Sen najviše +5,5 MiB/min. Od 2176 − 1843,2 = 332,8 MiB raspoložive margine kroz 60 min dobijamo 5,547 MiB/min, zaokruženo naniže. |
| Rast procene živog heapa | Theil–Sen nad NextGC/2 najviše +2,75 MiB/min, polovina prethodne granice za podrazumevani GOGC=100. |
| Trajniji skok živog heapa | Medijana druge polovine minus medijana prve najviše +65 MiB, otprilike jedan HLS prozor iz merenja 1A.3.1. |

Za režime od 600 i 3600 s račun koristi sva periodična očitavanja od t ≥ 60 s posle zagrevanja. Theil–Sen je medijana svih parnih nagiba po stvarno proteklom vremenu i ublažava fazni šum GC-a. Granice su jednostrane. Kratak režim proverava funkciju, telemetriju i vrh tokom najmanje 30 s. Procena NextGC/2 je aproksimacija i zavisi od GC konfiguracije.

U sva tri režima zahtevamo tačno deset HLS sesija i deset muxer-a, po jedan na svakoj očekivanoj putanji, uz napredak i A/V proveru. Potvrđen gubitak odmah prekida test. Tri uzastopna izostanka dijagnostike prekidaju test kao FAIL sa razlogom NOT VERIFIED. Svaka rupa u evidenciji sprečava završni PASS. Metrics i pprof koriste privremeni nalog na privatnoj mreži bez objave portova i bez forsiranja GC-a.

Kontroler proverava `memory.current` i `memory.peak` tokom zagrevanja i približno svakih 250 ms u petlji merenja, uz dodatnu proveru pri uzorkovanju na 5 s i pri gašenju. I/O, sonde i raspoređivač mogu produžiti razmak. Kernel peak zadržava skokove između očitavanja, ali periodični polling ne garantuje sprečavanje naglog OOM-a. Pri dostizanju praga kontroler zaustavlja izvore, ograničeno čeka pražnjenje, čuva health i logove i uklanja resurse uz proveru vlasništva.

## Budžet i odluka

| Resurs | Granica |
|---|---|
| File Sink | 10 × 8 GiB, 80 GiB ukupno |
| Disk | najmanje 150 GiB slobodno, ili veći izračunati zbir snimaka, izvora, 2 GiB za HLS, 4 GiB za evidenciju i 2 GiB rezerve |
| RAM sender-i | 10 × 128 MiB |
| RAM gateway-i | 10 × 320 MiB |
| RAM MediaMTX | 2176 MiB sa HLS prozorom u memoriji |
| RAM kontroler i sonde | 1280 MiB u systemd scope-u |
| Ukupno | 7936 MiB = 7,75 GiB bez dodatnog swap-a za testne procese |
| Slobodna margina | 2048 MiB preko budžeta, početni MemAvailable ≥ 9984 MiB |

Preflight beleži MemAvailable, swap, CPU hosta tokom jedne sekunde, cgroup limite, portove, broj procesa, aktivne kontejnere, disk i verzije. Jedan privatni koren sadrži sve snimke i rezultate. Obezbedi trajnu kopiju dokaza pre restarta računara. Ne deli tajne, konfiguracije ili privatni inventar. Provera slobodnog prostora nije kvota.

- **NO-GO (2)** pri nedovoljnom kapacitetu, nečistom checkout-u, izmenjenim izvorima ili neispunjenim preduslovima. Ne oslobađaj resurse gašenjem postojećih procesa.
- **GO (0)** potvrđuje trenutnu proveru resursa. Pri startu se dodatno proveravaju ovlašćenje i preduslovi režima. Ako se uslovi promene, ponovi preflight.
- **FAIL (1)** pri gubitku, neispravnom bilansu, nepoznatom sadržaju, prekidu HLS-a, izostanku napretka, padu, OOM-u, restartu, gubitku RAM ili disk margine, grešci gašenja ili prekidu operatora. Za zastareo health ili unobserved primenjuju se tri uzastopna uzorka.
- **PASS (0)** važi samo za izabrano trajanje, uz potpun zajednički interval, uredno pražnjenje, konačnu proveru dužina i uspešan cleanup.

## Metrike i dokazi

Na svakih 5 s `metrics.jsonl` čuva brojače CPU, throttling, memoriju sa page cache-om, swap, OOM, I/O, PID, restart, prostor, kompletan health i poslednju HLS sekvencu. CPU cores je razlika zbirnih CPU sekundi kroz proteklo vreme. Zbir uključuje posmatrača. Peak vrednosti su maksimum uzoraka. Brojači i transportna statistika po kanalu tumače se prema [pravilu bilansa](../NEXT_TASK.md). SRT prihvatanje se proverava odvojeno od reprodukcije.

### HTTP i kontinuitet

Sonda prati najviše tri relativna preusmerenja samo na istom resursu kanala i fiksnom lokalnom endpoint-u, bez proksija i Cookie zaglavlja. MediaMTX može vratiti 302 sa upitom cookieCheck=1. Pri grešci proveri poslednji HTTP status u razlogu pada. Ne uključuj slanje delimičnog cookie-ja. Apsolutne destinacije, promena putanje ili porta i ponavljanje iste destinacije se odbijaju.

Za svaku novu HLS sekvencu posle prvog uzorka proveravaju se dostupnost, dekodiranje, ordinal svakog H.264 i AAC otiska i PTS/DTS na zajedničkom satu od 90 kHz. Video nema B frejmove. Korak je 3600 za video i 1920 za AAC. Petlja sadrži 200 video i 376 audio jedinica. AAC počinje jednu jedinicu ranije i određuje ciklus od 721920 otkucaja. Proverava se prelaz preko 33-bitnog MPEG-TS brojača. Dva otkucaja dozvoljena su za zaokruživanje PTS/DTS i EXTINF. Pojedinačni video paket traje 3600 i kada je razmak do prvog frejma sledeće petlje 5520.

AAC se grupiše po PES paketima. U stvarnoj probi segmenti su imali 88–97 AAC jedinica. Granica sme odstupati od video granice do 10 audio jedinica, ali naredni paket mora imati tačno sledeći ordinal i vreme. Kontinuitet se ne resetuje između segmenata. Ovaj model važi samo za generisane izvore. File Sink se uzorkuje na poslednjih 25.000 TS paketa svakih 5 s uz izostavljanje graničnih jedinica. Konačna dužina mora odgovarati prijemu.

### Nadzor i ponavljanje provera

Postojeći kontejneri se prate bez izmene preko početnog inventara. Nestanak ID-ja, promena health-a, PID-a ili vremena starta, restart ili OOM prekidaju test. Prekid cilja isključivo sopstveni manifest. Ako label provera posle čišćenja prijavi ostatak, ručno proveri vlasništvo. Ne uklanjaj resurse samo na osnovu imena. Disk I/O je opcioni podatak po cgroup-u. Kada io.stat nije dostupan, JSON beleži null, a zbir I/O pokriva samo dostupne grupe. RAM, CPU, stanje procesa, OOM i prostor na disku ostaju obavezni.

Za offline probe posle pripreme izvora pokreni sledeće komande. Poslednja zahteva stvarni korisnički scope bez io.stat. Ako je kontroler delegiran, taj slučaj nije reprodukovan.

```bash
python3 -B -m unittest discover -s dev -v
python3 -B dev/soak/check_loss.py
systemd-run --user --scope --quiet -p MemoryMax=1280M -p MemorySwapMax=0 python3 -B dev/soak/check_scope.py
```

`preflight.json` beleži ulazne uslove. `ids.json`, `images.json`, `sources.json` i `urls.json` služe identifikaciji. `final-health.json`, ograničeni logovi procesa i `cleanup.json` dokumentuju završetak. `report.json` i `report.md` daju odluku i rezultate po kanalu. Izveštaj razlikuje PASS, FAIL i NOT VERIFIED, čuva poslednje brojače, stanje okruženja i krivu MediaMTX memorije. Bez potvrđena oba traga na svim putanjama kalibracija ne prolazi. Primer skraćenog izveštaja bez merenja prenosa je:

```json
{"mode":"preflight","status":"NO-GO","reason":"MemAvailable below 9.75 GiB","samples":0,"seconds":0}
```

## Gašenje i oporavak

Pritisni Ctrl+C jednom ili u drugom terminalu kreiraj prazan fajl `ABORT` u direktorijumu pokretanja koji je kontroler ispisao. Ne šalji signal celom Docker daemon-u. Kontroler zaustavlja sendere, do 12 s čeka pražnjenje redova, zaustavlja gateway-e i MediaMTX, čuva dokaze i uklanja proverene ID-jeve. Posle prinudnog prekida proveri da kontroler ne radi. Iz istog checkout-a pozovi `dev/soak/launch.sh cleanup --run kliper-soak-<16-hex>` sa stvarnim imenom iz ispisa. Kontroler proverava oznake i ID-jeve iz manifesta. Ako se identitet ne poklapa ili postoji strani priključak, sačuvaj resurse i proveri manifest. Bez globalnog prune-a, ručnog brisanja starih mreža i menjanja aktivnog pipeline-a.
