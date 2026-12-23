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

# 2. izvršenje (600 s ravnomernog toka + prekid izvora 10 s + oporavak), sa frontendom
python3 dev/standalone/lab.py run --gateway-image <image iz PR #37> --out evidence/lab-run --steady-seconds 600 --frontend

# 3. gašenje (izvršenje samo gasi pri izlasku; down je za slučaj prekida)
python3 dev/standalone/lab.py down
```

Izlaz: `report.json` (sve izmereno), `checks.json` (svaka provera sa detaljem), `summary.json` (`PASS` samo ako nijedna blokirajuća provera ne padne), `samples.jsonl` (CPU i RAM na 5 s), logovi kontejnera i procesa, playliste. `--keep` zadržava snimke za ručni pregled. Šta lab ne prijavi, nije provereno.

## Faze i provere

| Faza | Šta se radi | Provere (blokirajuće osim ako je navedeno) |
|---|---|---|
| Preflight | inventar SRT artefakata | Gateway ima samo libsrt ≥ 1.5.7 |
| Pokretanje | MediaMTX, Gateway, PostgreSQL, recorder + Proxy, DVR API, Control Plane API | spremnost procesa |
| Ravnomeran tok | start snimanja, 1 pošiljalac | brzina ulaza Gateway-a ≈ 8 Mb/s (±30 %), faza po minutima (stanje, broj segmenata, `overall_ready`) |
| Live | čitanje HLS-a iz kontejnera na lab mreži | jedan video i obe audio trake |
| Poremećaj | izvor nestaje 10 s i vraća se | tačno `signal_lost` + `source_reconnect` kao diskontinuitet, ništa drugo |
| Stop i završetak | Stop snimanja | stanje `completed` |
| Original DVR | katalog + disk | svaki segment ima SHA-256 jednak katalogu, uzastopni redni brojevi, kontinuitet po vremenskoj liniji, obe audio trake, dekodiranje `-xerror` tela svake linije; **posmatranje:** striktno dekodiranje celog segmenta repa |
| Proxy | playlist sa DVR API-ja | playlist postoji, reprodukcija se dekodira sa `-xerror` |
| Resursi | Gateway, MediaMTX, recorder+Proxy | CPU i RAM u granicama; rast RAM-a poslednje u odnosu na drugu četvrtinu ≤ 25 % (samo za tok ≥ 300 s) |
| Control Plane | stvarni API | `/health/ready`; telemetrija nepostojeća i prijavljena kao nedostupna, bez izmišljenih brojeva |
| Frontend (`--frontend`) | Vite u režimu stvarnog API-ja | stranica se servira i dostiže stvarni API |

## Dokazano pripremom (smoke od 45–60 s, ne zamenjuje izvršenje)

Cela putanja radi od početka do kraja na image-u `kliper-sec1:release` (libsrt 1.5.7): Gateway prima SRT od FFmpeg pošiljaoca, Live i DVR rade, poremećaj daje tačno `signal_lost` + `source_reconnect`, segmenti se poklapaju sa katalogom, Proxy se reprodukuje, Control Plane i frontend rade. Nalazi ispod su nastali iz tih probnih izvršenja.

## Nalazi koji važe i pre izvršenja

1. **MediaMTX HLS `mpegts` podržava jednu audio traku.** U MediaMTX 1.21.2 sa `hlsVariant: mpegts` (varijanta u `dev/compose.yaml`) muxer pada na izvoru sa dve trake: `the MPEG-TS variant of HLS supports a single audio track only`, a HLS vraća 5xx. Sa `hlsVariant: fmp4` ista dva-audio izvor radi. Lab podrazumeva `fmp4`; `--hls-variant mpegts` reprodukuje pad. Za Live prikaz sa obe trake treba odluka o varijanti pre bilo kakvog produkcionog izlaganja. Original DVR i Proxy nisu pogođeni (obe trake su snimljene).
2. **Striktno dekodiranje (`-xerror`) pada na poslednjem segmentu vremenske linije**, ne u telu snimka: bez poslednjeg segmenta linija se čisto dekodira (`corrupt input packet in stream 2`, exit 183 samo sa poslednjim segmentom). Recorder tu seče tamo gde je Stop ili gubitak signala zatekao tok. Ovo je u skladu sa neobjašnjenim `decode_rc=183` iz ranijih serija, ali **to nije potvrđen uzrok** istorijskog slučaja; potrebno je izmeriti na stvarnom toku i na ponavljanju.
3. **Pun HLS ulaz DVR-a ne prelazi diskontinuitet pod `-xerror`** (exit 183 u HLS demuxer-u). Zato lab dekodira po vremenskoj liniji, a ceo HLS dekodira samo informativno.
4. **Stvarni Control Plane API ne servira telemetriju ni playback.** Panel u režimu stvarnog API-ja zato prikazuje „n/d" za Gateway, DVR, Proxy, CPU/RAM itd. Lab to proverava (`/api/v1/telemetry` nepostoji) i ne prikazuje mock kao stvarno. Prikaz DVR/Proxy playback-a u panelu nije moguć dok ne postoje ti endpointi; lab ga meri direktno preko DVR API-ja.

## Inventar SRT artefakata

`dev/standalone/inventory.py` čita iz samih image-a: fajlove libsrt, vlasničke pakete, verziju iz fajla (ne samo iz paketa), a za Go binarni fajl modul iz build informacija. Ocena prema tri advisory-ja (GHSA-m96h-3rc9-xx6h ≤1.5.6, CVE-2026-55869 ≤1.5.5, CVE-2026-55868 ≤1.5.5).

| Artefakt | SRT implementacija | Ocena |
|---|---|---|
| Gateway (PR #37) | libsrt 1.5.7, `/usr/local/lib`, bez paketa | zatvoreno |
| ASan/UBSan i peer test image-i (PR #37) | libsrt 1.5.7 iz istog recepta | zatvoreno |
| **FFmpeg pošiljalac** (`bluenviron/mediamtx:1.21.2-ffmpeg`, Alpine 3.24.2) | **libsrt 1.5.3-r1 (distributivni paket)** | **preostalo ranjivo** (sva tri advisory-ja) |
| MediaMTX (`bluenviron/mediamtx:1.21.2`) | Go `github.com/datarhei/gosrt v0.12.0`, bez libsrt (zvanično je izdanje 0.14.0) | nije libsrt; status gosrt-a nije obuhvaćen ovim advisory-jima i treba ga zasebno oceniti |
| Host `ffmpeg`/`ffprobe` | ne učestvuje u SRT-u u ovom labu (izvor, čitanje i dekodiranje rade u FFmpeg kontejneru) | nije u putanji |

**Preostalo ranjivo i zašto je ovde prihvatljivo:** FFmpeg pošiljalac je samo SRT *caller* ka Gateway-u iz PR #37, na `internal` mreži bez rute van laba i bez nepouzdanog peer-a; ranjivosti se iskorišćavaju slanjem namenskih handshake/KMREQ poruka protiv strane koja ih prima. To je mitigacija izolacijom, ne popravka. Za svako izlaganje FFmpeg-a stvarnom ili nepouzdanom SRT peer-u potreban je sopstveni FFmpeg image sa libsrt 1.5.7 (ovde ne pravljen: izvan opsega GATEWAY-SEC-1).

## Plan izvršenja (kapije)

1. **Kapija 0:** PR #37 CI zelen, uključujući `test_pilot_isolation` na GitHub runneru, i prihvaćen PR #37. Lab koristi image izgrađen iz tog SHA-a (po digest-u).
2. **Kapija 1:** posebno odobrenje za pokretanje laba (lokalno, jedna mašina, bez servera/VM-a).
3. Preflight → odluka na osnovu inventara.
4. Run: 600 s toka + poremećaj, `--frontend`. Očekivano trajanje ~20 min uključujući `npm ci`.
5. Ponavljanje 3 puta radi varijanse (posebno nalaz 2) pre nego što se išta zaključi o `decode_rc=183`.
6. Dokazi (`evidence/lab-run*`) na ciljanu bezbednosnu reviziju. Tek posle toga odluka o sledećem koraku (npr. Phase 2D.3 sa deset sintetičkih kanala).

## Ograničenja pripreme

- Smoke je trajao 45–60 s; rast RAM-a, dugoročni CPU i kontinuitet na 600 s nisu izmereni.
- Frontend je proveren samo da se servira i dostiže stvarni API; Playwright u režimu stvarnog API-ja nije izvršen.
- Recorder + Proxy spoj je laboratorijski (`lab_recorder.py`); produkcioni koordinator nije deo ovoga.
- Jedan kanal. Deset kanala je zasebna faza.
- Dokazi probnog izvršenja (60 s, ne zamenjuje pun run): [docs/evidence/standalone-lab-1/smoke](evidence/standalone-lab-1/smoke/summary.json)
