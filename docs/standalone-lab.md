# STANDALONE-LAB-1 · izolovani laboratorijski test sa jednim SRT signalom

Priprema, ne izvršenje. Okruženje je spremno za izvršenje posle zatvaranja CI-ja za PR #37 i posebnog odobrenja. Sve se pokreće lokalno (`dev/standalone/`), bez radnog servera, VM-a, ISO-a i izlaganja portova van `127.0.0.1`.

## Šta se tačno ispituje

```mermaid
flowchart LR
  S["sintetički SRT pošiljalac<br/>FFmpeg image, 720p25 8 Mb/s, 2 AAC trake"] -->|SRT caller, interna mreža| G["Gateway (image iz PR #37)<br/>libsrt 1.5.7"]
  G --> M[MediaMTX Live HLS]
  G -->|Unix socket| R["lab recorder = dvr.recorder + Proxy branch"]
  R --> D[(Original DVR + katalog)]
  R --> P[(Proxy segmenti + mape)]
  D --> A[DVR API :18880]
  P --> A
  C["stvarni Control Plane API :18081<br/>PostgreSQL, tmpfs"] --> F["admin frontend :15173<br/>režim stvarnog API-ja"]
```

Koristi se postojeći prihvaćeni DVR režim i Proxy grana iz ovog repozitorijuma; `dvr/` i `proxy/` nisu menjani. Recorder se pokreće kroz `dev/standalone/lab_recorder.py`, koji samo daje `Channel`-u isti `ProxyBridge` koji koristi `dev/dvr_proxy_lab.py`. To je laboratorijski spoj, ne produkcioni koordinator.

## Izolacija

- Compose projekat `kliper-standalone-lab`, sopstvena mreža `lab` sa `internal: true` (bez rute ka LAN-u i internetu) i potpodmrežom `172.30.77.0/24` (preflight proverava da je slobodna).
- Jedini objavljeni port kontejnera je PostgreSQL na `127.0.0.1:15442` (tmpfs). DVR API (`18880`), Control Plane API (`18081`) i frontend (`15173`) slušaju samo na `127.0.0.1`.
- Svi kontejneri: `cap_drop ALL`, `no-new-privileges`, `read_only` (osim PostgreSQL-a koji inicijalizuje tmpfs), granice CPU/RAM/pids, korisnik pozivaoca. Bez `privileged`, bez `network_mode: host` (osim kratkotrajnog pomoćnog FFmpeg čitanja DVR API-ja na loopback-u).
- Izvor se pravi unutar pinovanog FFmpeg image-a, ne host `ffmpeg`-om.
- Sve tajne su sintetičke i nastaju pri svakom pokretanju. Stanje je u `~/.cache/kliper-standalone-lab/<id>` (0700).
- `lab.py down` uklanja samo kontejnere sa labelom `io.kliper.standalone-lab=1`, svoj Compose projekat i svoj direktorijum. Nema globalnog prune-a.
- Ne dira se ništa pod `kliper-engine-staging`, `kliper-engine-dev`, `/srv/...`, VM-ovima i tuđim image-ima.

## Pokretanje i gašenje

```bash
# 1. preflight: guard lokalnog Docker-a, portovi, podmreža, disk, image, inventar SRT artefakata
python3 dev/standalone/lab.py preflight --gateway-image <image iz PR #37> --out evidence/lab-preflight

# 2. izvršenje (600 s ravnomernog toka, zatim prekid izvora 10 s, restart Gateway-a i restart recorder-a), sa frontendom
python3 dev/standalone/lab.py run --gateway-image <image iz PR #37> --out evidence/lab-run --steady-seconds 600 --frontend

# 3. gašenje (izvršenje samo gasi pri izlasku; down je za slučaj prekida)
python3 dev/standalone/lab.py down
```

Preflight sam gradi pošiljaoca `kliper-lab-ffmpeg:1.5.7` (`Dockerfile.ffmpeg`, libsrt 1.5.7) ako ga nema. Opcije: `--hls-variant mpegts|fmp4|lowLatency` (podrazumevano `fmp4`), `--skip-disturbances` (samo ravnomeran tok i Stop, za ciljane reprodukcije), `--keep` (zadržava snimke za ručnu analizu, npr. `diagnose_tail.py`).

Izlaz: `report.json` (sve izmereno), `checks.json` (svaka provera sa detaljem), `summary.json` (`PASS` samo ako nijedna blokirajuća provera ne padne), `samples.jsonl` (CPU i RAM na 5 s), logovi kontejnera i procesa, playliste. `--keep` zadržava snimke za ručni pregled. Šta lab ne prijavi, nije provereno.

## Faze i provere

| Faza | Šta se radi | Provere (blokirajuće osim ako je navedeno) |
|---|---|---|
| Preflight | inventar SRT artefakata | Gateway ima samo libsrt ≥ 1.5.7 |
| Pokretanje | MediaMTX, Gateway, PostgreSQL, recorder + Proxy, DVR API, Control Plane API | spremnost procesa |
| Ravnomeran tok | start snimanja, 1 pošiljalac | brzina ulaza Gateway-a ≈ 8 Mb/s (±30 %), faza po minutima (stanje, broj segmenata, `overall_ready`) |
| Live i plejer | HLS iz kontejnera na lab mreži; panelov plejer u Chromium-u | jedan video i obe audio trake u playlisti; identitet traka (440/880 Hz) na izvoru, Original-u, Proxy-ju i Live-u; **posmatranja:** plejer prikazuje video, čuje li se obe trake (N2) |
| Poremećaji | izvor nestaje 10 s; restart Gateway kontejnera; restart recorder procesa | svaki se beleži kao diskontinuitet (`signal_lost`, `recorder_restart`); snimanje se nastavlja; Proxy nastavlja posle prekida izvora i restarta Gateway-a (posle restarta recorder-a: posmatranje, N3) |
| Stop i završetak | Stop snimanja | stanje `completed` |
| Original DVR | katalog + disk | svaki segment ima SHA-256 jednak katalogu, uzastopni redni brojevi, kontinuitet po vremenskoj liniji, obe audio trake, dekodiranje `-xerror` tela svake linije, reprodukcija dok snimanje traje; **posmatranje:** striktno dekodiranje celog segmenta repa (N1) |
| Proxy | playlist sa DVR API-ja | playlist postoji, reprodukcija se dekodira sa `-xerror` |
| Resursi | Gateway, MediaMTX, recorder+Proxy | CPU i RAM u granicama; rast RAM-a poslednje u odnosu na drugu četvrtinu ≤ 25 % (samo za tok ≥ 300 s) |
| Control Plane | stvarni API | `/health/ready`; kanal se kreira; `GET /api/v1/channels/{id}/telemetry` vraća `available=false` + razlog, bez izmišljenih polja |
| Frontend (`--frontend`) | Vite u režimu stvarnog API-ja | stranica se servira i dostiže stvarni API |

## Rezultat probnog izvršenja (STANDALONE-LAB-1.1)

Skraćen tok (steady 60 s, ne zamenjuje izvršenje od 600 s): **31 blokirajuća provera prošla, 0 pala; 3 posmatranja ne prolaze** (dole). Dokazi: [docs/evidence/standalone-lab-1/run](evidence/standalone-lab-1/run/summary.json). Image-i: Gateway `kliper-sec1:release` (libsrt 1.5.7), pošiljalac `kliper-lab-ffmpeg:1.5.7` (libsrt 1.5.7).

Šta je dokazano: SRT od pošiljaoca do Gateway-a; ulaz ≈ 8,48 Mb/s u fazi ravnomernog toka (cilj 8 Mb/s, ±30 %); Original DVR sa SHA-256 svakog segmenta jednakim katalogu i uzastopnim brojevima; kontinuitet po vremenskoj liniji; obe audio trake u segmentima; reprodukcija Original-a dok snimanje traje (rani deo, `-xerror`); Proxy snimanje bez gubitka dovoda i reprodukcija sa `-xerror`; oporavak posle prekida izvora i posle restarta Gateway-a (snimanje i Proxy nastavljaju); oporavak Original snimanja posle restarta recorder-a; stvarni Control Plane (kanal se kreira, telemetrija ostaje nedostupna bez izmišljenih polja); frontend se servira i dostiže stvarni API. Resursi u probnom prolazu: Gateway ≈ 7,7 % jednog jezgra i 18 MiB, recorder + Proxy ≈ 1,7 % i 83 MiB (jedan kanal; ovo su uzorci, ne granice).

## Nalazi

### N1 · Poslednji segment na Stop-u je presečen usred PES paketa (dijagnoza gotova, ne ublažavam `-xerror`)
Reprodukovano šest puta u labu. Kad snimanje završi Stop-om dok izvor šalje, **poslednji segment poslednje vremenske linije završava usred jednog PES paketa**. Prethodni segmenti i telo svih linija se čisto dekodiraju sa `-xerror`; linije koje se završavaju gubitkom signala (izvor nestaje na granici paketa) su čiste.

| Mera | Rezultat |
|---|---|
| Dekodiranje celog segmenta repa, po tokovima | ponekad video (`corrupt decoded frame`), ponekad druga audio traka (`corrupt input packet in stream 2`); ostali tokovi 0 |
| Video: poslednji PES | bez popune (`last_ts_packet_padded=false`), primeri 906 B, 3.482 B, 34.770 B naspram oko 39.000 B tipičnog kadra; srednji segmenti se završavaju popunjeno |
| Audio: poslednji PES | deklarisano 2.655 B, primljeno 1.280 B, ADTS okvir nepotpun (139 B) |
| Početak segmenata | nema nastavaka PES-a bez početka (0 u svakom toku) |

Alat: `dev/standalone/diagnose_tail.py` (čita fajlove, ništa ne piše). Uzrok je u putanji Stop/zatvaranje poslednjeg segmenta u `dvr/` (granica reza je TS paket, ne granica PES-a). Zadatak je vlasnika DVR-a: pri Stop-u završiti segment na granici poslednjeg potpunog PES-a svakog toka (nepotpun rep ionako nije dekodabilan), ili dokumentovati da poslednji segment može imati presečen kadar. **Nisam menjao `dvr/`.** Lab drži oba kriterijuma: telo mora da se dekodira (blokirajuće), cela linija sa repom je posmatranje.
Ovo je istog tipa kao neobjašnjeni `decode_rc=183` iz ranijih serija (tok presečen usred paketa), ali **to nije dokazano za taj istorijski slučaj**.

### N2 · Live: MediaMTX čuva obe audio trake, ali panel ih ne čuje
- Identitet traka je dokazan na svim putanjama merenjem tona: izvor traka 0 = 440 Hz, traka 1 = 880 Hz; Original DVR 439,9/880,0; Proxy 440,0/880,0; Live HLS (fMP4) 439,9/880,0.
- `hlsVariant: mpegts` pada na izvoru sa dve trake (`supports a single audio track only`, HLS 5xx). `fmp4` radi: master playlist ima **`#EXT-X-MEDIA:TYPE=AUDIO` alternativne audio renditione** (`audio2` DEFAULT, `audio3`), vidi `evidence/standalone-lab-1/run/live-master.m3u8`. Lab podrazumeva `fmp4`.
- Panelov plejer je `hls.js/light`. Isti plejer u pinovanom Playwright Chromium-u (`dev/standalone/player_probe.js`): Live fMP4 prikazuje video 1280×720 i napreduje, ali je **nečujan** (alternativni audio renditioni nisu podržani u light build-u). Merenja na statičkim HLS uzorcima istog izvora: TS sa dve audio trake → čuje se samo traka 0 (440 Hz); fMP4 sa jednom trakom → čuje se; fMP4 sa dve muksovane trake → fatalna `bufferAppendingError`. **Nijedan oblik ne daje obe trake u panelu.** Odluka (frontend/Proxy vlasnici): puštati jednu traku u panelu (npr. traku 0) ili preći na pun `hls.js` build i alternativne renditione. Snimci (Original, Proxy) imaju obe trake.

**Odluka vlasnika:** Live ide preko punog `hls.js` sa alternativnim audio renditionima i izborom trake kod operatera; Original i Proxy čuvaju sve ugovorene trake. Ispravka plejera je u zasebnom PR-u (frontend, `feat/player-audio-tracks`). Lab sada meri istim punim `hls.js` build-om: posmatranje `panel_player_each_audio_track_selectable_and_audible` bira svaku traku zasebno i meri ton (440 / 880 Hz); još nije izvršeno na stvarnom MediaMTX Live-u (čeka pun test).

### N3 · Proxy posle restarta recorder-a
Posle restarta recorder procesa Original sesija se nastavlja, a Proxy ne (`no proxy feed`), jer `dvr/segmenter.py` namerno ne daje dovod sesiji koja ga je već imala u ranijem pokretanju, a dokaz kaže zašto. To je projektovano ponašanje; Proxy nastavlja u novoj sesiji. Posmatranje u labu, ne greška. Posle prekida izvora i posle restarta Gateway-a Proxy nastavlja.

### N4 · Lab Proxy spoj zahteva dublji red
Laboratorijski `ProxyBridge` (iz `dev/dvr_proxy_lab.py`) ima red od 256 blokova; na 720p 8 Mb/s se prepunio posle ≈ 10 s, recorder je skinuo posmatrača (`observer_failed`) i DVR je to zabeležio kao nepotvrđen gubitak. `lab_recorder.py` koristi red od 4096 (`LAB_PROXY_QUEUE`) i proverava da se skidanje ne dešava (`proxy_feed_never_dropped_by_recorder`). Produkcioni dovod (ograničen FIFO iz `docs/proxy-integration.md`) nije ovaj spoj, ali merenje brzine Proxy-ja na 720p treba ponoviti na dugom toku.

### N5 · Veze Control Plane / telemetrija / playback
Vidi [standalone-lab-integration-gaps.md](standalone-lab-integration-gaps.md): tri nepovezana identifikatora kanala, nema sakupljača telemetrije, nema tiketa za reprodukciju bez `Authorization`, nema posluživanja Proxy Live-a.

## Inventar SRT artefakata

`dev/standalone/inventory.py` čita iz samih image-a fajlove libsrt, vlasničke pakete i verziju iz fajla, a za Go binarni fajl modul iz build informacija. Ocena prema tri advisory-ja (GHSA-m96h-3rc9-xx6h ≤1.5.6, CVE-2026-55869 ≤1.5.5, CVE-2026-55868 ≤1.5.5).

| Artefakt | SRT implementacija | Ocena |
|---|---|---|
| Gateway (PR #37) | libsrt 1.5.7, `/usr/local/lib`, bez paketa | zatvoreno |
| ASan/UBSan i peer test image-i (PR #37) | libsrt 1.5.7 iz istog recepta | zatvoreno |
| **Pošiljalac laba** `kliper-lab-ffmpeg:1.5.7` (`dev/standalone/Dockerfile.ffmpeg`) | libsrt 1.5.7 iz istog pinovanog recepta; Alpine 3.24.4 `ffmpeg-8.1.4-r0`; distributivni libsrt 1.5.3 uklonjen (fajlovi i zapis u bazi paketa); build pada ako ostane trag | zatvoreno |
| MediaMTX (`bluenviron/mediamtx:1.21.2`) | Go `github.com/datarhei/gosrt v0.12.0`, bez libsrt (zvanično je izdanje 0.14.0) | nije libsrt; status gosrt-a nije obuhvaćen ovim advisory-jima i treba ga zasebno oceniti |
| Host `ffmpeg`/`ffprobe` | ne učestvuje u SRT-u (izvor, čitanje i dekodiranje rade u kontejneru) | nije u putanji |
| Stari pošiljalac `bluenviron/mediamtx:1.21.2-ffmpeg` | libsrt 1.5.3-r1 | **ranjiv; lab ga više ne koristi** (`--inventory-legacy` ga i dalje skenira) |

**Preostalo:** MediaMTX gosrt (ocena izvan opsega). Tranzitivne zavisnosti `ffmpeg` paketa dolaze iz repozitorijuma pinovane Alpine osnove u trenutku izgradnje; stvarni spisak je u `/etc/kliper-packages.txt` image-a. Sama `ffmpeg` verzija i libsrt su pinovani. Za pravi budući signal (stvarni enkoder umesto sintetičkog izvora) ovaj image nije potreban; potreban je samo ako se FFmpeg koristi kao SRT strana prema stvarnoj mreži.

## Plan izvršenja (kapije)

1. **Kapija 0:** PR #37 CI zelen, uključujući `test_pilot_isolation` na GitHub runneru, i prihvaćen PR #37. Lab koristi image izgrađen iz tog SHA-a (po digest-u).
2. **Kapija 1:** posebno odobrenje za pokretanje laba (lokalno, jedna mašina, bez servera/VM-a).
3. Preflight → odluka na osnovu inventara.
4. Run: 600 s toka + poremećaj, `--frontend`. Očekivano trajanje ~20 min uključujući `npm ci`.
5. Ponavljanje 3 puta radi varijanse (posebno N1) pre nego što se išta zaključi o `decode_rc=183`.
6. Dokazi (`evidence/lab-run*`) na ciljanu bezbednosnu reviziju. Tek posle toga odluka o sledećem koraku (npr. Phase 2D.3 sa deset sintetičkih kanala).

## Ograničenja pripreme

- Probni prolaz je trajao 60 s ravnomernog toka; rast RAM-a, dugoročni CPU i kontinuitet na 600 s nisu izmereni (provera rasta se uključuje tek od 300 s).
- Frontend je proveren samo da se servira i dostiže stvarni API; Playwright u režimu stvarnog API-ja nije izvršen.
- Recorder + Proxy spoj je laboratorijski (`lab_recorder.py`); produkcioni koordinator nije deo ovoga (N3, N4).
- Preglednik je Chromium iz pinovanog Playwright image-a; Firefox i WebKit nisu probani (WebKit je ranije poznat kao otvoren rizik panela).
- Jedan kanal. Deset kanala je zasebna faza.
