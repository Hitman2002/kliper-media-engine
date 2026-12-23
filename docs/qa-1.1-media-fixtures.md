# QA-1.1 · Deterministic Media Fixtures & Reference Validation

Odobreni QA profil je samostalan lokalni skup deset MPEG-TS izvora, `ch01`–`ch10`, za buduće integracione provere. Osnovni ugovor je [sources.json](../dev/qa_media/sources.json). PTS i identiteti su unapred definisani; oracle ne koristi Gateway, DVR, Proxy, Laravel niti rezultate tih komponenata.

## Referentni profil

- Video H.264, 256×144 YUV420p, 25/1 fps, 32 kadra (1,28 s), bez B kadrova. Pokretni `testsrc2` i dva reda binarnih oznaka. Prvi red predstavlja slot (4 bita), drugi prezentacioni redni broj 0–31 (5 bitova). Najmanje značajan bit je levo; polja su 16×16, razmak 24 piksela, prvi x=8, y=8 odnosno y=32.
- Dve mono AAC trake od 48 kHz. Za slot i, frekvencije su 400+100i Hz i 1600+100i Hz. Svaka poseduje 61 paket (60 korisnih AAC blokova od 1024 uzorka i AAC priming), odnosno 62464 dekodirana uzorka.
- MPEG-TS clock 90 kHz. Video PTS = 900000 + 3600n, n=0…31. Audio PTS = 898080 + 1920n, n=0…60, za obe trake. DTS odgovara PTS; koraci 3600/1920 su tačne celobrojne vrednosti. Manifest navodi svaki očekivani PTS.

Generator koristi postojeću konvenciju `dev/soak/media.py` za imena i clock, kao i isprobani H.264/AAC offline pristup. Fiksni TS offset, nulti mux delay i copyts slede obrazac iz `dev/dvr_v2_fixtures.py`. Stariji DVR 2C.1 manifest i artefakti ostaju referenca za wrap/restart i half-rate slučajeve; zaseban QA test proverava njihov SHA-256 i PTS modulo 2^33 preko FFprobe.

## Pokretanje

Iz korena repozitorijuma, Python 3.12.3, FFmpeg i FFprobe 6.1.1-3ubuntu5 (libx264 i AAC), bez dodatnih Python paketa. Koristi nove izlazne direktorijume.

```bash
python3 -m dev.qa_media --out /tmp/qa-media-a
python3 -m dev.qa_media --out /tmp/qa-media-b
python3 -m dev.qa_media --validate /tmp/qa-media-a --reference /tmp/qa-media-a/evidence.json
PYTHONPATH=dev:. python3 -m unittest -v dev.test_qa_media
PYTHONPATH=dev:. python3 -m unittest -v dev.test_soak dev.test_soak_acceptance proxy.test_proxy proxy.test_v2.ClockTests
```

Dekoder proverava svetlinu unutar svakog bit polja (crno <40, belo >215), slot i redni broj svakog kadra i ukupni broj kadrova. Audio validator zasebno dekodira svaku traku u PCM, proverava broj uzoraka, prisustvo signala i dominaciju očekivanog tona u celom korisnom intervalu. Od 62.464 dekodirana uzorka izostavlja prvih 1.024 uzorka AAC priminga. Preostalih 61.440 uzoraka pokriva 64 prozora od 20 ms za RMS (>100 PCM jedinica) i 12 prozora od 100 ms sa završnim prozorom od 80 ms za spektralnu proveru. Za svaki spektralni prozor računa udeo energije očekivanog tona kao `2*(I²+Q²)/(N*sum(x²))`, gde su I i Q projekcije PCM-a na kosinus i sinus očekivane frekvencije. Prag je najmanje 0,90 u svakom prozoru. Očekivani tonovi imaju celobrojni broj perioda u ovim prozorima; faza ne utiče na meru. Broj pozitivnih prolaza kroz nulu ostaje dijagnostički podatak. JSON beleži udele energije i RMS. Ovi pragovi dopuštaju ograničenu kompresionu distorziju i kratke prekide unutar prozora; važe za definisani profil od 48 kHz i zadati AAC priming, bez univerzalne garancije za druge profile ili enkodere. Vremenski validator koristi FFprobe metapodatke i pakete da proveri stream layout, kodeke, rezoluciju, FPS, sample rate, time base, PTS, DTS i duration. Samostalno se mogu pozvati `video`, `audio` i `timing` iz `dev.qa_media.validate`; svaki prima putanju i referentni zapis kanala.

SHA-256 čuva integritet TS artefakta, dok odvojene dekodirane SHA-256 vrednosti pokrivaju grayscale video i PCM svake audio trake. `compare` poredi dva već nezavisno validirana rezultata i beleži semantičku podudarnost (markeri, validirani tonovi, broj uzoraka, PTS/FPS), identične TS bajtove i identične dekodirane bajtove. Semantička validacija ostaje primenljiva i ako se verzija enkodera ili muxera promeni i SHA-256 se razlikuje; bit-identičnost je empirijski rezultat za provereni lokalni build. `--reference` zahteva tačan SHA-256 svih datoteka.

## Izvršeni lokalni dokazi

[Dokazni paket](evidence/qa-1.1/) sadrži rezultate oba generisanja, pojedinačne SHA-256 sume, poređenje i izlaze testova. Po generisanju: 10/10 kanala, 320/320 kadrova, 20/20 audio traka, 1540/1540 PTS vrednosti. Oba ponavljanja imaju 10/10 identičnih TS artefakata i 30/30 identičnih dekodiranih tokova.

- 12 QA testova prolazi, uključujući devet negativnih kontrola: checksum, pogrešan kanal, pogrešan audio kanal, zamenjene trake, strana druga traka, nedostajuća traka, kraći video, pogrešan brojač i retiming. Retiming prolazi sadržajne provere i pada na PTS.
- 30 postojećih soak/Proxy regresija prolazi. QA dodatno potvrđuje 19 postojećih DVR 2C.1 artefakata (SHA-256 i PTS).
- DVR API/recorder integration suite nije pokrenut jer lokalni Python nema FastAPI; ovaj QA profil ne pokreće servis. Nema SRT saobraćaja, Docker-a, dugog soak-a, merenja kapaciteta niti verifikacije na radnom serveru.

Datoteke se generišu sekvencijalno, enkoder i dekoder koriste po jednu nit i svaki medijski subprocess ima timeout 30 s. Jedno generisanje zauzima približno 1,2 MiB sa dokaznim JSON-om. Ovo je kratka referenca identiteta i vremena, sa ograničenim profilom 25 fps, 32 kadra i fiksnim startom; proširene scenarije prekida, wrap-a u aktivnom toku i performansi pokrivaju druge QA faze.

## QA-1.1.1 · Lokalna korekcija QA-A

Originalna nezavisna skripta `negative.py` izvršena je iz kopije dokaznog direktorijuma. Na SHA `1941b84313bf9347c00c8fdfc36fae392572f2a2` oba audio slučaja vraćaju status 0 i `semantic_match=true` bez `--reference`. Posle korekcije, ponovljena skripta i oba originalna TS uzorka daju status 1 bez reference.

| Uzorak | Pre korekcije | Posle korekcije |
|---|---:|---|
| alternating.ts (400/600 Hz) | 0 | 1, udeo energije ciljnog tona 0,0003 u prvom prozoru |
| silent_tail.ts | 0 | 1, tih prozor na korisnom uzorku 59.520 |

Obe nezavisne referentne generacije prolaze (20/20 traka po generaciji). Najmanji spektralni udeo je 0,984587, a najmanji RMS 2.632,07. Novi testovi ponavljaju oba negativna slučaja na svakoj traci zasebno i proveravaju transkodiranje obe AAC trake svih deset kanala na 64 kbit/s uz uklanjanje starog priminga pre ponovnog kodiranja. Vremenski profil i video ostaju validni.

Lokalni rezultati na FFmpeg/FFprobe 6.1.1-3ubuntu5: 15/15 QA testova, 94/94 razvojnih testova i 30/30 ciljanih soak/Proxy testova. Skupovi se preklapaju. Prvi razvojni i ciljani prolaz imali su po dve greške otvaranja loopback HTTP socketa (`PermissionError: [Errno 1] Operation not permitted`); ponovljeni sa dozvoljenim lokalnim socketom prolaze. U ovom prethodnom audio koraku QA-V je ostao otvoren; crni video iz nezavisne reprodukcije tada je prolazio semantičku proveru. Nije pokrenut CI ni kompletan DVR integration suite u ovom koraku.

## QA-1.1.1 · Lokalna korekcija QA-V

Semantička provera video sadržaja koristi nekodirane `testsrc2` kadrove (256×144, 25 fps, 32 kadra) iz posebnog FFmpeg lavfi procesa. Referenca se dobija direktno iz specifikacije sintetičkog signala i kešira za ovaj profil. Ne zavisi od TS datoteka kandidata, njihovih SHA-256 vrednosti ili poziva generatora. Oznake slota i ordinala se i dalje proveravaju u grayscale dekodiranju i stari grayscale otisak se zadržava. Dodatno YUV420p dekodiranje proverava svaki uzorak u vidljivom regionu od y=56 do y=143, ispod oznaka.

- Za svaki ordinal i svaku ravan (Y, U i V) računa se MAE (srednja apsolutna razlika vrednosti uzoraka) između dekodiranog i odgovarajućeg nekodiranog kadra. Maksimum je 4 jedinice 8-bitne vrednosti uzorka po ravni.
- Region se deli na prostorne blokove 8×8 u Y i odgovarajuće blokove 4×4 u U i V. Najveća MAE bilo kog bloka sme biti 25. Time se detektuje i lokalna greška čiji je uticaj na prosečnu grešku celog regiona mali.
- Za svaki prelaz između susednih kadrova računa se odnos apsolutne promene luma uzoraka kandidata prema promeni nekodirane reference. Dozvoljen je odnos od 0,65 do 1,50. Zamrznuta slika ima odnos blizu nule. Poređenje prostornih uzoraka za odgovarajući ordinal dodatno proverava redosled i sadržaj, uključujući zamenjeni kadar sa sačuvanim oznakama.
- JSON rezultat sadrži `picture_frames` za svaki validirani kadar, `mae` i `max_tile_mae` po ravni i `luma_motion_ratio` nakon prvog kadra. Postojeće PTS/DTS, FPS, broj kadrova, marker i audio validacije ostaju na snazi.

Podržani obim proveren je na FFmpeg/FFprobe 6.1.1-3ubuntu5. U oba pozitivna nezavisna referentna skupa svih 320 kadrova prolazi. Ponovno kodiranje svih deset kanala u H.264 libx264, preset medium, CRF 18 i CRF 28, 256×144 YUV420p 25 fps, GOP 25, bez B kadrova, uz kopirane audio tokove i očuvane PTS, takođe prolazi. U svakoj transkodiranoj generaciji svih deset TS otisaka i grayscale otisaka se razlikuje, uz 10/10 semantičkih podudarnosti.

| Pozitivna kontrola | Kadrovi | Najveća MAE ravni | Najveća MAE bloka | Opseg odnosa kretanja |
|---|---:|---:|---:|---:|
| Nezavisna A | 320 | 1,4730 | 5,750 | 0,9838–1,1302 |
| Nezavisna B | 320 | 1,4730 | 5,750 | 0,9838–1,1302 |
| CRF 18 | 320 | 1,5403 | 8,625 | 0,9607–1,1204 |
| CRF 28 | 320 | 2,4473 | 22,500 | 0,8324–1,1924 |

Pragovi su izabrani na osnovu merenja nekodirane reference, originalnih izvora i legitimnih transkodiranja. Dopuštaju ograničeno odstupanje od kompresije. Nije potvrđena proizvoljna rezolucija, FPS, format boje, skaliranje, promena matrice ili opsega boja, drugi video obrazac, B kadrovi, viši CRF ili druge verzije biblioteka. Lokalno oštećenje koje ostane ispod svih pragova može proći. Izvor i oracle dele FFmpeg implementaciju `testsrc2`; ugovor je vezan za taj sintetički profil i promene obrasca između verzija zahtevaju novu proveru. Za bit-identičnost služi opcioni `--reference`.

Neizmenjena nezavisna skripta `negative.py` ponovljena je pre i posle video korekcije iz kopije dokaznog direktorijuma. Originalni `black.ts`, sa 100% crnih piksela referentnog regiona, pre izmene je imao CLI izlaz 0 i `semantic_match=true`. Četiri obavezna negativna testa sa ispravnim markerima, audio sadržajem i PTS pre izmene nisu izazvala očekivani `ValueError`. Posle izmene direktne CLI kontrole bez `--reference` daju sledeće rezultate.

| Negativna kontrola | Status | Razlog |
|---|---:|---|
| Originalni `black.ts` | 1 | kadar 0, Y MAE 106,778, blok 194,000 |
| Horizontalno preslikan region | 1 | kadar 0, Y MAE 92,983, blok 169,047 |
| Zamrznut region sa ažuriranim oznakama | 1 | kadar 1, odnos kretanja 0,001 |
| Region pomeren za jedan kadar | 1 | kadar 0, Y MAE 2,507, blok 35,828 |
| Oštećen blok 32×32 samo u kadru 17 | 1 | Y MAE 2,853, blok 83,547 |
| Originalni `alternating.ts` | 1 | QA-A, pogrešan ton |
| Originalni `silent_tail.ts` | 1 | QA-A, tih prozor |

PTS, audio validacija i ispravne oznake su očuvani u svim novim video negativnim testovima. Granice semantičkog poređenja i striktna provera SHA-256 ostaju odvojene.

Završne lokalne regresije QA-V: 21/21 QA testova (39,318 s), 100/100 development testova (39,633 s) i 30/30 ciljanih soak/Proxy testova (3,867 s), svi izlaz 0 bez preskakanja. Testovi se preklapaju. Development i ciljani prolaz koriste dozvoljeni lokalni loopback HTTP listener unutar postojećih testova. Ovaj korak ne obuhvata kompletan DVR integration suite ili GitHub CI.

### Završna lokalna verifikacija QA-1.1.1 pre usklađivanja osnove

Na korekcijama iznad SHA `1941b84313bf9347c00c8fdfc36fae392572f2a2` izvršeni su QA 21/21 (43,156 s), development 100/100 (35,709 s), DVR 271/271 (203,206 s), ciljani soak/Proxy 30/30 (3,756 s) i kompletni Proxy v2 20/20 (10,959 s). Svi završni prolazi imaju izlaz 0 i nema preskočenih testova. Skupovi se preklapaju. Prvi DVR pokušaj sa sistemskim Python-om nije učitao 11 modula zbog izostalog FastAPI paketa; postojeće izdvojeno QA okruženje sa FastAPI 0.128.0, httpx 0.28.1 i jsonschema 4.23.0 omogućilo je kompletan prolaz. Postojeća DVR upozorenja o nezatvorenim privremenim datotekama zabeležena su u dnevniku. Test punog diska izvršen je u privatnom mount namespace-u.

Dva nova generisanja prošla su nezavisnu proveru PES/PTS, oznaka, PCM i spektralne energije (AAC i AAC fixed dekoderi). Oba imaju po 10/10 identiteta, 20/20 audio traka, 320/320 kadrova i 1.540/1.540 PTS vrednosti. Svih deset originalnih TS otisaka i svih 30 originalnih dekodiranih otisaka jednaki su prethodno prihvaćenim referentnim otiscima u svakoj generaciji. Svi ciklični parovi (10/10) odbijeni su zasebno po audio i video identitetu, kao i 10/10 izmenjenih pojedinačnih SHA-256 vrednosti. Svih 19 starijih DVR TS fajlova, 1.560 kadrova i 846 mapiranja ostaju ispravni. Sva tri originalna negativna uzorka odbijena su bez `--reference`, i u ponovljenoj nezavisnoj skripti i u direktnom CLI pozivu sa sačuvanim TS datotekama.

Pored obe CRF video generacije, zasebna generacija sa AAC 64 kbit/s i uklonjenim prethodnim primingom prolazi 10/10 kanala, 20/20 audio traka, 320/320 kadrova i 1.540/1.540 PTS. Svih 20 dekodiranih audio otisaka se razlikuje, uz očuvanu semantičku podudarnost. Minimalni spektralni udeo je 0,904864, minimalni RMS 2.470,32. Rezultat ograničava podržani audio transcode na provereni AAC profil i navedeni build; drugi bit rate, enkoder, faza priminga i kraći prekidi nemaju univerzalnu garanciju.

Generator, manifest (SHA-256 `b21d5a11c6c7fc13612ec0b8d4c18dde0f4f5b923c573d6f9c99040486b166db`), raniji dokazi, produkcioni kod i postojeće CI definicije nisu promenjeni u QA korekciji. Svih 12 prethodnih testova zadržava asercije, timeout-e i vremenske budžete; `test_repeat` dobija dodatne provere kadrova, a dodato je devet novih testova. Aktuelna integraciona osnova je `02923eaf48383b68972ab7d3484769d58afbd85b` (PR #23); između stare i nove osnove nema promena u development, Gateway, DVR, Proxy, Control Plane ili CI putanjama. Završni dokazni paket beleži ponavljanje regresija nakon usklađivanja.
