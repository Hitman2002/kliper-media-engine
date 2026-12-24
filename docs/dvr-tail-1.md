# DVR-TAIL-1 / 1.1 · Kraj segmenta: Stop, gubitak signala, gubitak podataka, novi izvor, gašenje

Zasebna ciljana korekcija, nezavisna od F2 dizajna (PR #30). Nalaz N1 iz STANDALONE-LAB-1.1 (PR #40, SHA `7c27cbbd9f604a46d8fb7b90e049306b43b9bb1c`, `dev/standalone/diagnose_tail.py`). PR #45 je draft; bez merge-a i deploymenta.

**1.1 menja odluku iz prve verzije:** Contract v2.0 ostaje 150/150 (originalni test, bez ijedne izmene tvrdnji), a Stop ne gubi kompletno primljenu jedinicu. Prva verzija je uvek odbacivala poslednju video jedinicu i zato je spuštala v2.0 na 149/150; to je povučeno.

## Nalaz

Kad izvor šalje, recorder staje između dva TS paketa, što je skoro uvek usred PES paketa. Segment se objavljivao kakav je primljen: poslednji segment Stop-a, ali i segment zatvoren zbog `signal_lost`, `data_loss`, `source_reconnect` i gašenja recorder-a. U PR-u #40 je šest puta izmereno da video (`corrupt decoded frame`, `rc=183`) ili druga audio traka (ADTS okvir 139 B nepotpun) ne prolaze strogo `-xerror` dekodiranje.

## Pravilo (šta je „cela” jedinica)

`Segment.follow` prati PES paket po PID-u (video i obe audio trake). PES je **ceo** kad je:
1. stigla deklarisana dužina (audio uvek; video kad je deklariše), ili
2. počeo sledeći PES istog toka (jedini dokaz za video bez deklarisane dužine; to je granica na kojoj Stop sme da završi), ili
3. poslednji TS paket mu je **samo popuna** (adaptation field bez ijedne zastavice: bez PCR, RAI, privatnih podataka). To je **dokaz po svedočenju, ne po definiciji**: muksor popunjava samo paket koji završava PES. Zato se proverava u hodu: ako posle popunjenog paketa stigne još paketa istog PES-a, `padding_broken` se trajno upisuje za sesiju i ovaj dokaz se više ne koristi. Preostali rizik: muksor koji popuni usred PES-a, a prekid padne baš tada, pre prvog takvog primerka. Ostaje dokumentovan.

PAT/PMT, PTS, `utc_us`, sidro, prethodni segmenti: nepromenjeni. Strogo `-xerror` nije ublaženo nigde.

## Stop (`stop_wait`, ograničeno čekanje)

`Channel.control` više ne zatvara odmah. Ako je sve u toku dokazano celo (tačka 1–3), Stop se završava odmah (čist kraj toka: nulta čekanja, 150/150). Inače sačeka **najviše `stop_wait_seconds` (podrazumevano 1,0 s, opseg 0–5, 0 = ne čekaj)** da počne sledeća video jedinica uz sve audio PES-ove celim: tada se segment zatvara tačno tu (`close_segment(next_dts=dts)`, isto kao prirodna granica), `stop_boundary` se postavlja i sve primljeno posle toga se ne čuva. Čekanje se prekida i ranije kad nema paketa 250 ms (ili 3 kadra): signal je nestao. Zatim `close_segment(seal=True)`.

Nema neograničenog blokiranja: `control` se samo vraća (nikad ne spava), `record` nastavlja da prima. Posle granice `Channel.record` odmah završava sesiju.

## Svi ostali putevi zatvaranja

`break_timeline` (`signal_lost`, `data_loss`, `source_reconnect`, `timestamp_jump`) i gašenje recorder-a zovu `close_segment(seal=True)`. `_trim_tail` ostavlja segment ako je sve celo, inače ga odseca na poslednjoj početnoj granici video jedinice sa celim audio PES-ovima (`whole_until`), a ako takve nema, segment se ne objavljuje nego ostaje kao `orphan…`. Svaki odsečeni bajt (ili odbačen segment) se **eksplicitno beleži** događajem `tail_incomplete` u `events` (API: `gaps[]`, `has_gaps`), uz postojeći razlog prekida. Prirodne granice (ključni kadar) nisu menjane; njih proveravaju testovi preko svih objavljenih segmenata.

## Dokazi

**Šta granica PES-a znači za dekodirani sadržaj** (`proof_boundary.py`, bez menjanja koda): za SVAKI TS-paketni rez generisanog toka, `follow`/`pes_whole` se poredi sa nezavisnom istinom iz celog izvora.

| Tok | Rezova | tvrdi „celo” | istina „celo” | lažno „celo” | propušteno (tačan pogodak popune) |
|---|---|---|---|---|---|
| 320×240, 8 s | 5.309 | 407 | 410 | **0** | 3 |
| 640×360, 12 s | 16.793 | 612 | 614 | **0** | 2 |

Dekodiranje (`ffmpeg -xerror`) 60+60 nasumičnih rezova po toku: **60/60 „celih” rezova je čisto**, broj dekodiranih video kadrova jednak broju video PES-ova i svi ADTS okviri celi; **60/60 „nije celo” rezova je oštećeno** (granica je bitna). Dokazi: `proof_boundary-*.log`. Ograničenje: ovo je dokaz za muksor ffmpeg-a; preostali rizik opisan gore.

**160 ciljnih kontrola** (`controls_160.py`; isti rezovi kao u v1: 40 × 320×240/8 s + 120 × 640×360/12 s, seme 40; pravi `Channel`/`SessionWriter`, API, katalog):

| Režim | Oštećen segment | Izgubljena kompletna jedinica | `tail_incomplete` | Stop (rig, bez takta) p50 / p95 / max |
|---|---|---|---|---|
| **v1 (staro, pre DVR-TAIL-1)** | **150 / 160** | — | 0 | — |
| 1.1, izvor nastavlja posle Stop-a (`continue`) | **0 / 160** | **0** | 0 | 0,033 / 0,048 / 0,059 s |
| 1.1, signal nestaje pri rezu (`gone`) | **0 / 160** | 0 | 150 (10 rezova su pali tačno na granicu) | 0,286 / 0,308 / 0,320 s |

Za svaki rez: `-xerror` nad samim poslednjim segmentom čist, bez presečenog PES-a i nepotpunog ADTS-a, `sha256` i `bytes` u katalogu jednaki fajlu, `ffprobe` kadrovi == `round(duration·25)`, snimljeni media paketi su **neprekinut isečak izvora**, i svaka jedinica koju je Stop potpuno primio je sačuvana (nezavisni računski oracle nad izvorom).

**Contract v2.0:** `WrapTest::test_pts_wrap_gives_exact_utc_and_ready` prolazi **bez ijedne izmene tvrdnji**: 150/150 `READY`.

**Drugi putevi** (`test_tail.py`): za `signal_lost`, `data_loss`, `source_reconnect` i gašenje recorder-a × 5 rezova: svi objavljeni segmenti čisto dekodiraju, `sha256` jednak, sesija `completed`, `tail_incomplete` zabeležen; negativna kontrola bez pečata pokazuje oštećenje.

**Stop latencija** (`latency_stop.py`; izvor 6,95 Mb/s 1280×720 u realnom vremenu, takt `control` 200 ms kao u `serve`, 20 Stop-ova po režimu; vreme od API zahteva do završene sesije):

| Režim | p50 | p95 | max |
|---|---|---|---|
| staro (odmah, bez pečata) | 0,150 s | 0,224 s | 0,224 s |
| 1.1, izvor nastavlja | 0,285 s | 0,388 s | 0,388 s |
| 1.1, signal nestaje | 0,364 s | 0,471 s | 0,471 s |

Gornja granica po konstrukciji: `stop_wait_seconds` + jedan takt (1,2 s); izmereno ≤ 0,47 s. Dodatno ≈ 0,14 s u odnosu na staro: čeka se granica sledećeg kadra (≤ 40 ms) i celina audio PES-a, a idle prag od 250 ms važi kad signala nema.

**Performanse** (`bench.log`): praćenje po paketu nije merljivo iznad šuma ove mašine (±0,5–1,6 µs po TS paketu u tri uzastopna A/B poređenja sa nepromenjenom osnovom); najgore uočeno 1,6 µs = 0,85 % jednog jezgra pri 5,3k paketa/s (8 Mb/s). To su uzorci, ne granice.

## Promene postojećih testova

Samo pomoćna funkcija `stop()` u `test_dvr.py` i `V2Case.stop` u `test_contract_v2.py`: posle API Stop-a zove `control()` u petlji (do 4 s) dok sesija ne završi, jer Stop sada ograničeno čeka. **Nijedna tvrdnja nije menjena** (trajanja `[2.0, 2.0, 2.0, 2.0]`, sufiks originala i 150/150 su kao u osnovi). Ceo `dvr/tests`: 281/281 lokalno (271 postojeći + 10 novih u `test_tail.py`).

## DVR-TAIL-1.3 — ciljane korekcije T1 i T2

**T1 (izgubljene kompletne jedinice).** Revizija je našla 12 slučajeva u 160 kontrola režima „signal nestao” u kojima je pečat odbacio kompletan video kadar (8 uz izgubljen i kompletan audio sadržaj); log pre ispravke: `evidence/dvr-tail-1/v1_1/controls-gone.t1-before-fix.log`. Uzrok: verzija 1.1 je pri nepotpunom repu odsecala segment na poslednjoj video granici na kojoj su svi audio PES-ovi celi, pa je odbacivala i celu video jedinicu i sve što je posle nje, iako je sam taj video PES bio dokazan kao ceo (sledeći je počeo) ili je audio posle te granice bio ceo. Ispravka: pečat sada izbacuje isključivo pakete **nedovršenog PES-a, poslednjeg svog PID-a** (`Segment.unfinished`), a svi celi paketi svih tokova ostaju, pa se nijedna dokazano cela jedinica ne gubi, a brojači kontinuiteta ostaju uzastopni. Segment se i dalje završava na `dts` poslednje odbačene video jedinice samo ako je ona odbačena; bez cele video jedinice se i dalje izdvaja kao `orphan…`. Nezavisni orakl u testovima i kontrolama (`tailcheck.provable_units`, čita samo izvor) traži: režim „signal nestao” zadržava svaku dokazano celu jedinicu, a režim „nastavlja” svaku započetu.

Rezultat 160 kontrola (isti 40 + 120 rezova, seme 40): **oba režima 0 oštećenih, 0 izgubljenih jedinica** (`controls-gone.log`: 150 `tail_incomplete`, `controls-continue.log`: 0). Contract v2.0 `WrapTest` 150/150 i ceo suite 283/283 bez izmene tvrdnji. Dokaz granice ponovljen (`proof_boundary-320x240.log`): 0 lažno „celih”, 3 promašaja tačnog pristajanja, 60/60 čisto, 60/60 nepotpunih oštećeno.

**T2 (dekodiranje svake trake).** `tailcheck.decode_streams` strogo (`-xerror`) dekodira video i **svaku audio traku zasebno** za poslednji segment i za celu sesiju. Traka koju PMT objavljuje, a u segmentu nema nijedan njen paket, vodi se kao `empty` (nije oštećena, nije „prošla”): kratak završni segment bez novih audio paketa je prihvaćen samo ako je orakl zadovoljen (nijedna kompletno primljena audio jedinica nije izgubljena), ako se cela sesija dekodira sa obe audio trake bez greške i ako video ima celu jedinicu. Ništa se ne dodaje veštački i nijedan validan video kadar se ne odbacuje radi prolaska: test `test_a_last_segment_with_video_only_…` (rez 2653, oba režima) i raspon `test_a_short_last_segment_…`. Kontrole 160 sada uključuju ovaj uslov u `damaged`.

Ograničeno Stop čekanje i `tail_incomplete` evidencija su nepromenjeni.

## Opseg dokaza (testirani tokovi)

Svi dokazi važe za: **H.264** (`libx264 -preset ultrafast`, 25 fps, GOP 25, bez B-kadrova po podrazumevanim podešavanjima), **AAC** (ADTS, 48 kHz, jedna ili dve trake), muksor **ffmpeg mpegts** (host ffmpeg 6.1.1-3ubuntu5, Python 3.12.3), rezolucije 320×240, 640×360 i 1280×720 (latencija). Ništa od ovoga ne dokazuje ponašanje za HEVC, MPEG-2, drugi audio kodek, drugi muksor ili hardverski enkoder; za njih važi samo deklarisana dužina i sledeći početak (tačke 1–2), a dokaz „samo popuna” (tačka 3) nije proveren.

## Ograničenja (iskreno)

- Dokaz celine po popuni (tačka 3) je svedočenje muksora, proveren u hodu; dokazan nad ffmpeg tokom (0 lažnih u svim rezovima), ne nad svim muksorima/enkoderima. HEVC, drugi muksori i hardverski enkoderi nisu izmereni.
- Pri gubitku podataka (`data_loss`, `source_reconnect`) bajtovi posle rupe ionako ne postoje; zapis `tail_incomplete` kaže da je i rep pre rupe odsečen.
- Proxy dovod (`tap`) i dalje prima poslednje bajtove netaknute; granica Stop-a se poklapa sa njim jer posle granice ništa ne ide ni u `tap`.
- Nije izvršen: stvarni SRT/Docker lab (PR #40) sa 10 min toka, više kanala, HEVC. To je ulaz ENGINE-E2E (ispod).

## Istorija: verzija 1 (sačuvano)

Prva verzija (uvek odbacuje poslednju video jedinicu) i njeni dokazi su sačuvani u `docs/evidence/dvr-tail-1/v1/`: 150 od 160 rezova oštećeno pre ispravke (`before*.log`), 0 od 160 posle, ali uz cenu od jednog kadra i 149/150 u Contract v2.0 testu, što je odbačeno. Strogo `-xerror` i svi raniji DVR dokazi su nepromenjeni.

## CI napomena

Korak „Gateway images with the DVR branch” pada i na nepromenjenoj osnovi (nepodudaranje apt pinova posle novog `libc6` u `noble-security`); uzrok i dokaz u [ci-gateway-apt-pin.md](evidence/dvr-tail-1/ci-gateway-apt-pin.md). Ruff, format i DVR testovi u istom jobu prolaze.

## Sledeći, zaseban zadatak (ne ovde): DVR audio rendition rute

Posle prihvatanja PR-a #45 i uz odobrenje vlasnika: zasebna grana i PR za rute `/proxy/{session}/…` (master playlista i rendition-i izvedeni pomoću `proxy/renditions.py` druge sesije). Ne dele se fajlovi sa #45 (`dvr/api.py` i `proxy/` nisu u ovom PR-u), a rendition-i se izvode iz Proxy segmenata, ne iz Original-a koji ovaj PR menja.

## Uključivanje u zajednički ENGINE-E2E laboratorijski test

Konačni kandidat je SHA grane `fix/dvr-tail-1-stop-final-segment` (u izveštaju PR-a). Promena je samo u `dvr/` (+ dokumentacija): **nema novih ruta, šeme baze ni izmena API ugovora**; nova opcija `stop_wait_seconds` (podrazumevano 1,0) u DVR konfiguraciji; novi razlog `tail_incomplete` u `gaps[]` kataloga. Prijemni kriterijumi za E2E: (1) Stop na živom SRT toku daje poslednji segment koji prolazi `ffmpeg -xerror`; (2) nijedan `tail_incomplete` pri Stop-u dok signal postoji; (3) `/recording`, `/api/v1/sessions/{id}` i `/proxy/...` odgovori nepromenjeni; (4) latencija Stop-a ≤ 1,2 s.
