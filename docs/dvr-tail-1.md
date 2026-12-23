# DVR-TAIL-1 · Kraj poslednjeg segmenta na Stop-u

Zasebna ciljana korekcija. Ne dira F2 dizajn (PR #30). Polazna osnova: `origin/feature/local-media-pipeline`; nalaz N1 iz STANDALONE-LAB-1.1 (PR #40, SHA `7c27cbbd9f604a46d8fb7b90e049306b43b9bb1c`, `dev/standalone/diagnose_tail.py`, `docs/evidence/standalone-lab-1/run/tail-diagnosis.json`). Bez merge-a i deploymenta.

## Nalaz

Kad Stop stigne dok izvor šalje, recorder staje između dva TS paketa, što je skoro uvek usred PES paketa. Poslednji segment sesije se objavljivao kakav je primljen. U PR-u #40 to je šest puta izmereno: video (`corrupt decoded frame`, `rc=183`) ili druga audio traka (`corrupt input packet`, ADTS okvir 139 B nepotpun), a ostali segmenti i prethodne linije se čisto dekodiraju. Uzrok je u `dvr/segmenter.py`: `finalize()` je zvao `close_segment()` bez ikakve provere granice PES-a (granica reza je TS paket).

## Reprodukcija na stvarnom kodu (pre ispravke)

`docs/evidence/dvr-tail-1/reproduce_tail.py` šalje generisan tok (H.264 + dve AAC trake, host ffmpeg) stvarnom `Channel`/`SessionWriter` do zadatog TS paketa, traži Stop kroz API i analizira objavljeni poslednji segment (cut PES, ADTS, `ffmpeg -xerror` nad samim segmentom, broj kadrova, digest iz kataloga). Isti rezovi pre i posle (fiksno seme).

| Serija | Rezova | Oštećen poslednji segment | `-xerror` greške | `rc=183` | PES presečen / ADTS nepotpun |
|---|---|---|---|---|---|
| pre ispravke, 320×240 (`before.log`, stvaran stari kod) | 40 | **35** | 32 | 1 | 4 / 4 |
| pre ispravke, 640×360 (`before-640x360-legacy.log`, stari Stop put) | 120 | **115** | 110 | 3 | 8 / 8 |
| posle ispravke, 320×240 (`after.log`) | 40 | **0** | 0 | 0 | 0 / 0 |
| posle ispravke, 640×360 (`after-640x360.log`) | 120 | **0** | 0 | 0 | 0 / 0 |

Napomena o merenju: većina oštećenja je presečen video PES (`Invalid level prefix` i slične poruke), koje ovaj ffmpeg prijavljuje kao grešku dekodera uz `rc=0`; zato se za oštećenje računa svaka poruka grešaka, ne samo `rc`. U PR-u #40 isto stanje daje `rc=183`.

## Ispravka

`dvr/segmenter.py`:
- `Segment.follow(pid, paket)` prati PES pakete po PID-u (deklarisana dužina i primljeni bajtovi); `pes_whole()` je istina kad svaki praćeni PES ima celu deklarisanu dužinu.
- Na svakom početku video jedinice `SessionWriter._video_unit` pamti `whole_until = (pomeraj, dts)` ako su svi audio PES paketi tada celi. Jedinica koja prethodi je tada završena, jer je sledeća počela (video PES nema deklarisanu dužinu, pa je to jedini dokaz).
- `finalize()` zove `close_segment(stop=True)` → `_trim_tail`: ako je svaki PES u toku dokazano ceo, segment ostaje; inače se datoteka odseca (`truncate`) na `whole_until`, `sha256` i `bytes` se računaju iznova iz fajla, a trajanje se završava na DTS-u te tačke (isto kao na prirodnoj granici). Ako ne postoji nijedna dokazano cela video jedinica, segment se ne objavljuje nego se čuva kao `orphan…` (postojeće pravilo za nezavršene fajlove); bez ijednog segmenta sesija već danas završava kao `failed`/`no_media_recorded`.
- Ništa se ne briše; PAT/PMT, PTS, `utc_us`, sidro timeline-a i prethodni segmenti su nepromenjeni. Putanje `break_timeline` (gubitak signala, rupa, ponovno povezivanje) i gašenje recorder-a **nisu menjane** (nisu deo ovog zadatka; vidi ograničenja).

## Cena i izmereni efekat

- Po Stop-u se ne čuva najviše jedan video kadar (0,04 s pri 25 fps) i audio uz njega: najviše 19.364 B u 155 uporedivih Stop-ova; u 5 slučajeva je Stop pao odmah posle ključnog kadra pa je ceo segment od jednog kadra odbačen (`orphan…`).
- Trajanje u katalogu odgovara kadrovima u fajlu (`ffprobe -count_frames` == `round(duration·25)` u svih 160 rezova); digest iz kataloga jednak fajlu; `sessions.bytes` jednak zbiru segmenata.
- Per-paketni trošak praćenja: `bench_packet.py` — 0,74 µs po TS paketu (7,4 % puta `Channel.record`, uključujući sha256 i upis; ≈ 4 ms CPU u sekundi na kanalu od 8 Mb/s). To je merenje na ovoj mašini, ne granica.

## Promenjena očekivanja

Tri postojeća testa pretpostavljala su da se Stop nad tokom koji se završi čisto čuva do poslednjeg bajta. ffmpeg (i izvor u laboratoriji) upisuje video PES bez deklarisane dužine, pa poslednja video jedinica **ne može da se dokaže celom**; to je isti uslov koji čini rep oštećenim u PR-u #40.

| Test | Pre | Posle |
|---|---|---|
| `test_dvr.py::test_active_playlist_grows_and_ends_only_after_stop` | trajanja `[2.0, 2.0, 2.0, 2.0]` | `[2.0, 2.0, 2.0, 1.96]` |
| `test_dvr.py::test_media_packets_are_original_and_both_audio_tracks_kept` | snimak je sufiks originala | snimak je neprekidan isečak originala (isti paketi, isti redosled) kome nedostaje manje od jedne video jedinice na kraju |
| `test_contract_v2.py::WrapTest::test_pts_wrap_gives_exact_utc_and_ready` | svih 150 kadrova `READY` | 149 `READY`, poslednji `UNVERIFIED` / `frame_not_found_in_original_segment` (Original ga namerno ne čuva) |

**Treći red menja ponašanje prihvaćenog Contract v2.0 testa i traži odluku vlasnika** (ispod). Proxy je za poslednji kadar primio bajtove iz `tap`-a (uključujući nepotpun deo), pa Proxy kadar bez Original kadra sada kaže `UNVERIFIED`, a ne `READY` nad oštećenim Original-om.

## Ostalo što je provereno

- `dvr/tests/test_tail.py` (6 testova): 14 slučajnih Stop-ova (nema presečenog PES-a, nema nepotpunog ADTS-a, `-xerror` čist, digest i bajtovi, tabele na početku, sve tri trake kad je segment ≥ 0,3 s), PTS/UTC mapiranje poslednjeg segmenta (`pts_start` je PTS prve video jedinice u fajlu; `utc_us` sledi iz sidra), prethodni segmenti bajt-za-bajt isti, segment bez cele jedinice se ne objavljuje, **negativna kontrola** (isti rezovi sa starim Stop putem moraju pokazati oštećenje), jedinični test praćenja deklarisanih dužina (uključujući popunu i video bez dužine).
- Ceo `dvr/tests` (277 testova) pre izmene testova: 3 pada (gore); posle: videti izveštaj o izvršenim testovima u PR-u.

## Ograničenja (iskreno)

- Ostali putevi zatvaranja (`signal_lost`, `data_loss`, `source_reconnect`, gašenje recorder-a) i dalje objavljuju segment kakav je primljen; prekid usred PES-a je moguć i na njima. Lab ih nije pokazao (linije koje se završe gubitkom signala su čiste), ali to nije dokaz. Isti `_trim_tail` bi se mogao primeniti, uz odluku o ceni.
- Proxy dovod (`tap`) i dalje prima poslednje bajtove netaknute; Proxy segmenti ostaju posao Proxy-ja.
- Dokaz celine je deklarisana dužina (audio) i sledeći početak (video). Muksor koji video PES deklariše **sa** dužinom čuva i poslednju jedinicu; muksor koji ispunjava PES mimo deklarisane dužine nije obuhvaćen.
- Praćenje pretpostavlja da audio PES svake trake ima deklarisanu dužinu; PES bez nje (nelogično za AAC) se tretira kao nedokaziv i vraća rez na raniju tačku ili odbacuje segment.
- Provereno samo na H.264 + 1–2 AAC traka, 25 fps, 160 Stop-ova; HEVC i drugi muksori nisu merenja.

## Odluke za vlasnika

1. **Jedan kadar na Stop-u** (podrazumevano, ovde primenjeno): sigurno dekodiranje po cenu 0,04 s. Alternativa A: sačekati do sledeće video jedinice posle Stop zahteva (ograničeno, npr. 1 s) pa tada završiti, čime se ne gubi ni jedan primljeni kadar dok tok teče; menja `Channel.control`/`finalize` i trajanje Stop-a. Alternativa B: heuristika popune poslednjeg paketa (jeftina, ali nije dokaz za svaki muksor; ne preporučuje se uz strogo `-xerror`).
2. **Contract v2.0 test** (`READY` 149/150 umesto 150/150): potvrditi da je poslednji kadar posle Stop-a `UNVERIFIED` prihvatljiv, ili izabrati Alternativu A.
3. Proširiti isto pravilo na `signal_lost`/`data_loss`/gašenje recorder-a (posebna odluka i zasebna revizija).

## Izvršeno i planirano

Izvršeno: sve gore navedeno u lokalnom okruženju (host ffmpeg 7.x/8.x, Python 3.12). Nije izvršeno: stvarni SRT/Docker lab iz PR-a #40 sa 10 min toka, više kanala, HEVC, Firefox/WebKit; to ostaje planirano i traži zaseban zahtev.
