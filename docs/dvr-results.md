# Phase 2B · DVR, rezultati od 17.12.2026

[Arhitektura i ugovor](dvr-architecture.md). Sve je izvršeno lokalno, na razvojnom računaru (8 logičkih CPU, Docker 29.1.3, FFmpeg 6.1.1), na loopback-u, sa sintetičkim izvorima. Ovo nisu merenja na serveru.

## Scenario na jednom kanalu

Pravi gateway, SRT izvor 720p25 H.264 oko 8 Mb/s sa dve AAC trake i GOP 2 s, Live kroz MediaMTX. `python3 dev/dvr_lab.py scenario --out DIR` · [rezultat](evidence/phase2b/scenario.json)

| Provera | Rezultat |
|---|---|
| Reprodukcija ranijeg dela dok snimanje traje | ffmpeg preko HTTP-a bez grešaka; za to vreme 10 → 12 segmenata; bez ENDLIST; raniji redovi nepromenjeni |
| Prekid i povratak izvora (9 s) | ista sesija, `signal_lost` i `source_reconnect`, DISCONTINUITY |
| `kill -9` recorder-a i restart | ista sesija, `recorder_restart`; nedovršeni fajl sačuvan kao `orphan*` |
| Recorder zaustavljen 15 s (zamena za disk koji stoji) | DVR grana odbacila 7.211.304 B i beleži `data_loss`; Live za to vreme predao 15.900.852 od 15.900.852 primljenih B; Live i File Sink bez gubitaka |
| Sesija A → sesija B na istom kanalu | A: 35 segmenata, 66,8 s; hash svih fajlova isti posle B; B: 19,4 s bez prekida |
| Originalni kvalitet | media paketi svih 45 segmenata nalaze se neizmenjeni u toku koji je gateway primio (File Sink) |
| Audio | obe AAC trake u segmentima |
| Arhiviranje | `archived`, SHA-256 proveren, izvor zadržan |

Stvarne plejliste: [tokom snimanja](evidence/phase2b/playlist-recording.m3u8), [posle Stop](evidence/phase2b/playlist-final.m3u8), [sesija B](evidence/phase2b/playlist-session-b.m3u8). [Detalj sesije](evidence/phase2b/session-a.json) i [segmenti za Clipper](evidence/phase2b/segments-sample.json).

Frejm iz aktivnog DVR-a (4 s od početka, dok je snimanje trajalo):

![Testni frejm iz DVR plejliste sa brojačem 00:00:04.000](evidence/phase2b/dvr-early-frame.png)

## Deset kanala, 120 s

`python3 dev/dvr_lab.py capacity [--no-dvr] --out DIR` · [bez DVR-a](evidence/phase2b/capacity-no-dvr.json) · [sa DVR-om](evidence/phase2b/capacity-dvr.json). CPU je u procentima jednog jezgra, zbir za svih deset kanala.

| Mera | Bez DVR-a | Sa DVR-om |
|---|---:|---:|
| Prijem i Live predaja, Mb/s | 85,1 / 85,1 | 85,1 / 85,1 |
| Live odbačeni bajtovi; SRT nepovratni gubici | 0; 0 | 0; 0 |
| Gateway CPU | 20,3 % | 30,6 % |
| Gateway memorija, MiB | 86,0 | 173,9 |
| MediaMTX CPU | 24,0 % | 32,5 % |
| Recorder CPU / RSS | | 25,5 % / 235 MiB |
| Upis na disk | | 10,4 MiB/s |
| DVR odbačeni bajtovi; najveći red | | 0; 346 KB od 8 MiB |
| Sesije | | 10 completed, 0 sa prekidom, 130,7–132,8 s |
| Tri gledaoca aktivnog DVR-a | | 51 čitanje, 0 grešaka |

Raniji par pokretanja istog dana dao je slične odnose (gateway 23,5 → 32,0 %, MediaMTX 29,8 → 36,8 %). MediaMTX ne učestvuje u DVR putu; razliku verovatno pravi opšte opterećenje računara, što nije posebno provereno.

## Automatski testovi

| Skup | Rezultat |
|---|---|
| `dvr/tests` (16): rast plejliste, bajt identičnost, gubitak, reconnect, skok vremena, restart, nedostajući segment, dugačak GOP, dve sesije, dva kanala, pun disk (i stvarni ENOSPC na tmpfs-u), greška upisa, idempotency, autorizacija, segmenti za Clipper, arhiva | prolaze |
| `gateway/tests/test_dvr_sink.py` (4): bajt identičnost, odsutan i blokiran recorder, konfiguracija; običan i ASan/UBSan image | prolaze |
| Postojeći `gateway/tests` (68) sa novim gateway-em | 10 preskočeno, 4 testa pala |

**Naknadno razjašnjeno (Phase 2B.1):** vidi [dvr-proxy-contract.md](dvr-proxy-contract.md#ci-i-lokalni-padovi). Tri pada izazvala je zastarela lokalna slika test klijenta; na svežoj slici prolaze.

Padovi: `test_100_synchronized_handshakes_no_payload_mixing`, `test_aborted_and_rapid_disconnect_recovery` i `test_race_rejects_hostname_and_reports_failed_connect` (testni peer izlazi pre `ready`) daju **iste poruke i na slici izgrađenoj iz neizmenjene ab09fc3** na ovom računaru. `test_pilot_operations_preserve_staging_fixture` zahteva Docker Desktop ili GitHub runner. Nisu ispravljani.

## Poznata ograničenja

- Segment presečen prekidom ili Stop-om može završiti nepotpunim frejmom. U scenariju je ffmpeg prijavio grešku dekodiranja u dva takva segmenta od 35 (ukupno 4 linije), sa izlaznim kodom 0.
- Posle pada recorder-a nedovršeni segment (do oko 2 s) ne ulazi u plejlistu, iako ostaje na disku.
- Dok je recorder ugašen, gateway čuva samo ono što stane u red (8 MiB, oko 8 s pri 8 Mb/s).
- Samo H.264 je testiran. HEVC i drugi audio kodeci nisu. Ulaz bez video toka se ne snima.
- Kvota nije tvrda i nije filesystem kvota. Nema automatskog brisanja.
- Promena vremenskih oznaka i nedostajući segment testirani su direktno na recorder-u, bez SRT-a. Spor disk je simuliran zaustavljenim procesom, ne sporim uređajem.
- Nisu mereni: višesatni rad, drift sata, seek u browser playeru (hls.js, Safari), WAN gubici, serverski disk, više od tri gledaoca.
- Drift: PDT sledi PTS izvora od sidra; duge sesije mogu odstupati od UTC-a. `ingest_utc_us` omogućava merenje.
- Reprodukcija traži Bearer zaglavlje; browser player bez mogućnosti zaglavlja čeka odluku o potpisanim URL-ovima.
- Plejlista za sat snimka ima oko 1800 stavki i pravi se pri svakom zahtevu, uz proveru svakog fajla. Pod velikim brojem gledalaca treba keš.
- Lab gateway artefakt (`lab/review`) pinuje hash starog binarnog fajla i spisak izvora bez `dvr_sink.c`. Ovde nije menjan; potrebna je nova revizija artefakta pre bilo kakve upotrebe u gostu.

## Phase 2B.2

Contract v2.0 i prijemni rezultati: [dvr-contract-v2.md](dvr-contract-v2.md#13-rezultati-lokalno-17122026-i-ogranicenja). Dokazi: [evidence/phase2b2](evidence/phase2b2).

## Phase 2B.3

Ispravke D1–D5 i kontrolisano odvajanje: [dvr-contract-v2.md, odeljak 14](dvr-contract-v2.md#14-phase-2b3--ispravke-nezavisne-revizije-d1d5). Dokazi: [evidence/phase2b3](evidence/phase2b3).

| Provera | Ishod |
|---|---|
| `python3 -m unittest discover -s dvr/tests -t .` | **90/90** (54 ranijih + 36 u `test_reliability.py`) |
| isti novi testovi na osnovi `6aed0c8` | 29 od 36 padaju ([log](evidence/phase2b3/baseline-failures.log)) |
| `ruff check`, `ruff format --check dvr` | prolaze |
| Proxy 2C.2 (`1f53a48`, neizmenjen) uz novi DVR | `proxy.test_proxy` + `proxy.test_v2` 19/19 (1 preskočen); `replay.py` 150/150 `READY`, najveća UTC greška 0 µs; [provera šeme i fixtures](evidence/phase2b3/proxy-compat-check.log): `DIFFERENCES: []` |
| `restart.py` (sa `flush_tap`) i `no_flush.py` (bez poziva) | generacija 1 = **100** kadrova u oba ([sa](evidence/phase2b3/proxy-restart-with-flush.json), [bez](evidence/phase2b3/proxy-restart-without-caller-flush.json)); osnova je bez poziva davala 89; generacija 2 = 150 |
| Gateway `test_dvr_sink.py` (slika `kliper-gateway:dvr-dev`) | 4/4 ([log](evidence/phase2b3/gateway-dvr-sink.log)) |
| Pravi gateway, SRT, 720p25 sa 2 AAC trake (`dvr_lab.py scenario`) | 45/45 segmenata bajt-identično, 2 audio trake, DVR odbacuje samo svoju granu pri zastoju (7,6 MB), Live 0 odbačenih, arhiva uspela ([json](evidence/phase2b3/gateway-scenario.json)) |
| Proxy FFmpeg `SIGKILL` / `SIGSTOP` usred prenosa (pravi gateway + SRT) | original 8.617.732 i 8.639.728 B, 0 gubitaka DVR-a, 0 rupa, 2 segmenta, original nastavlja; Proxy `FAILED` (`broken_pipe`, `input_overflow_or_invalid_chunk`) ([log](evidence/phase2b3/proxy-kill-stall.log)) |
| Merenje D4 ([skripta](../dev/dvr_reliability_probe.py), [rezultat](evidence/phase2b3/reliability-probe.json)) | 4 reda × 2000 poziva uz potrošača koji ne odgovara: najduži `submit` **0,3 ms** (osnova 300 ms), 32 prihvaćena (4 × 8), vrh `Budget`-a 2,9 MB od 8 MiB, evidencija ≤ 1 opseg; tap pre FPS-a najviše 4.193.904 B uz granicu 4 MiB (osnova 345 MB), original nastavio da piše; vrh RSS 51,6 MiB |
| Zatečena merenja na osnovi | [baseline-measurements.txt](evidence/phase2b3/baseline-measurements.txt) |

Nije izvršeno: GPU, VM, ISO, staging, radni server, produkcioni adapter; nema promena u PR #14 niti PR #13. Dve probe iz izvornog izveštaja (`edges.py`, `extra.py` test_hold) opisuju zatečeno ponašanje pa na novom kodu padaju namerno; zamenjuju ih regresioni testovi.

## Phase 2B.3.1

Četiri otvorena nalaza (D3, D4a, D4b, D5) i usaglašavanje završne evidencije: [dvr-contract-v2.md, odeljak 15](dvr-contract-v2.md#15-phase-2b31--četiri-otvorena-nalaza-d3-d4a-d4b-d5). Dokazi: [evidence/phase2b31](evidence/phase2b31).

| Provera | Ishod |
|---|---|
| `python3 -m unittest discover -s dvr/tests -t .` | **139/139** (90 ranijih + 49 u `test_final_fixes.py`; jedan stari test prilagođen) ([log](evidence/phase2b31/dvr-tests.log)) |
| novi testovi na osnovi `5df1335` | 27 pada i 53 greške (nedostaje API ili staro ponašanje) ([log](evidence/phase2b31/baseline-new-tests.log)) |
| ponovljene reprodukcije revizije | osnova: [log](evidence/phase2b31/repro-baseline-5df1335.log); novi kod: [log](evidence/phase2b31/repro-fixed.log) |
| `ruff check`, `ruff format --check dvr` | prolaze |
| Proxy 2C.2 (`1f53a48`, neizmenjen) uz novi DVR | 19/19 (1 preskočen) ([log](evidence/phase2b31/proxy-tests.log)); `replay.py` 150/150 `READY`, UTC greška 0 µs; šema i fixtures `DIFFERENCES: []`; `restart.py` i `no_flush.py`: generacija 1 = 100 kadrova, generacija 2 = 150 |
| Gateway | nije menjan; testovi i izolovani CI rade u radnom toku (nisu ponovo pokretani lokalno) |

Nije izvršeno: GPU, VM, ISO, staging, radni server, produkcioni adapter; PR #14 i PR #13 nisu menjani.

## Phase 2B.3.2

B1–B3 i usklađivanje sa osnovom `22dabd8`: [dvr-contract-v2.md, odeljak 16](dvr-contract-v2.md#16-phase-2b32--b1b3-i-usklađivanje-sa-integracionom-osnovom). Dokazi: [evidence/phase2b32](evidence/phase2b32).

| Provera | Ishod |
|---|---|
| DVR skup | **163/163** (139 ranijih + 24 u `test_phase232.py`) ([log](evidence/phase2b32/dvr-tests.log)) |
| B1 `stop(30 ms)`, baza zaključana 450 ms | osnova 474 ms; sada **31 ms**, `False`, budžet drži samo aktivni par, razlozi upisani posle otključavanja ([osnova](evidence/phase2b32/repro-baseline-b9cb441.log), [sada](evidence/phase2b32/repro-fixed.log)) |
| B2 nepotvrđeni parovi (`max_pairs=8`) | osnova 9 (1 + 8); sada 8 (1 + 7) |
| B3 `end` | osnova: 1024 → 571 ms, 4096 → 13,5 s, 16384 → 250 s (sa posmatračem), čitalac vidi `COMPLETED` bez razloga; sada 1024 → 32 ms bez nedoslednog stanja, 4096 i 16384 → `invalid_status` za 0,1 ms bez promene |
| `proxy.dvr_loss_probe` (zajednički test) | pada na `b9cb441`, prolazi |
| Proxy testovi (`proxy.test_proxy`, `proxy.test_v2`) | 23/23 (1 preskočen); `replay.py` 150/150 `READY`, UTC 0 µs; `restart.py` i `no_flush.py` 100 / 150 kadrova; `bridge.py` OK |
| `ruff check`, `ruff format --check dvr` | prolaze |

Nije izvršeno: GPU, VM, ISO, staging, radni server, produkcioni adapter; PR #14 i #13 nisu menjani.

## Phase 2B.3.3

Identitet završnog izveštaja: [dvr-contract-v2.md, odeljak 17](dvr-contract-v2.md#17-phase-2b33--identitet-završnog-izveštaja-b3).

| Provera | Ishod |
|---|---|
| DVR skup | **171/171** (163 + 8 u `test_phase233.py`) ([log](evidence/phase2b33/dvr-tests.log)) |
| Nova ispitivanja na `4b6050a` | 7 od 8 pada (jedan je provera nasleđenog stanja) |
| Reprodukcija revizije `conflict.py` | original `rejected`, identičan `rejected`, izmenjen `Conflict generation_already_finished`, posle ponovnog otvaranja `rejected` ([log](evidence/phase2b33/conflict-fixed.log)) |
| Proxy testovi, `proxy.dvr_loss_probe`, `replay`/`restart`/`no_flush`/`bridge` | prolaze ([proxy](evidence/phase2b33/proxy-tests.log), [probe](evidence/phase2b33/p232-probes.log)) |

Nije izvršeno: GPU, VM, ISO, staging, radni server, produkcioni adapter; PR #14 i #13 nisu menjani.

## Phase 2B.3.4

Digest bez gubitka: [dvr-contract-v2.md, odeljak 18](dvr-contract-v2.md#18-phase-2b34--digest-bez-gubitka-ispravka-odeljka-17).

| Provera | Ishod |
|---|---|
| DVR skup | **175/175** (163 + 12 u `test_phase233.py`) ([log](evidence/phase2b34/dvr-tests.log)) |
| Reprodukcija preklopljenih razloga (`repro.py`), COMPLETED i FAILED, ista i ponovo otvorena baza | `9d78bca`: prihvaćen, `mixed` ([log](evidence/phase2b34/repro-baseline-9d78bca.log)); sada `Conflict generation_already_finished`, evidencija nepromenjena ([log](evidence/phase2b34/repro-fixed.log)) |
| `conflict.py` revizije, Proxy testovi (23/23, 1 preskočen), `proxy.dvr_loss_probe` | prolaze ([conflict](evidence/phase2b34/conflict.log), [proxy](evidence/phase2b34/proxy-tests.log)) |

Nije izvršeno: GPU, VM, ISO, staging, radni server, produkcioni adapter; PR #14 i #13 nisu menjani.

## Phase 2B.3.5

Usklađivanje sa integracionom osnovom `840d538` (PR #22): običan merge `28f34ec`, bez konflikata, bez funkcionalnih izmena. `dvr/`, `proxy/`, `gateway/` nepromenjeni; DVR skup 175/175. Jedan pali posao Channel Manager CI (`launchpad.net` nedostupan na runneru) ponovo pokrenut jednom; potom svi uspešni. Dokazi: [evidence/phase2b35](evidence/phase2b35/README.md).

## Phase 2B.3.6 — deo A: usklađivanje sa `0bdcd64`

Običan merge `b5a5434` (jedini konflikt `docs/source-code-reference.md`, zadržane obe strane, provereno skupom linija); novi SHA `33c84fd`. `dvr/`, `gateway/`, `proxy/`, `control_plane/` identični `af4f5c5`. DVR skup 175/175, Proxy testovi 28 (1 preskočen), `proxy.dvr_loss_probe`, `ruff` prolaze; B3 reprodukcija 4× `Conflict`. CI na `33c84fd`: 4/4 uspešno. Dokazi: [evidence/phase2b36](evidence/phase2b36/README.md).

## Phase 2B.3.6 — ACCEPTED

Formalna nezavisna revizija je prihvaćena; vlasnik je odobrio merge.

| Stavka | Vrednost |
|---|---|
| Prihvaćeni SHA PR #16 | `33c84fd67ce6594a4bcc2b940e2b39d7ce6a58f1` |
| Osnova pri merge-u | `0bdcd64e7c2f13eec10a4ab8451135d6020a76f6` |
| Merge SHA (obični merge commit, bez force push-a) | `b5fb75cb2431ca5a80f8a4d3757e78ea02238777` |
| CI pre merge-a | 4/4 uspešno (DVR ×2, Channel Manager, Native gateway isolated); `MERGEABLE`/`CLEAN` |
| Post-merge CI na `b5fb75c` | Channel Manager CI i Native gateway isolated CI uspešni |
| Razvojna grana | `feature/dvr-recording-engine` sačuvana |
| Zatvoreni nalazi | B1, B2, B3 (v2 digest); PTS model i ranije prihvaćeni nalazi nisu otvarani |

**Neblokirajući dokumentacioni nalaz.** Revizija je uočila manji nedostatak popisa tri putanje u dokumentaciji (popis nije potpun). Ne utiče na ponašanje koda i ne blokira merge; evidentiran je ovde i ispravlja se dopunom dokumentacije. *Beleška:* tekst nalaza nije priložen uz zadatak, pa se tri putanje ovde ne navode; treba ih preuzeti iz izveštaja revizije pri ispravci.

**ADAPTER-1 (dizajn, bez koda):** grana `design/adapter1-nonblocking-feed`, najnoviji dizajn `dcbdd78835ba586badf10eb14c3aab677bb8f953` (`docs/adapter1-corrected-design.md`, dopuna A1/A2 u odeljcima 10–16). Čeka nezavisnu potvrdu A1/A2; F1 se ne implementira pre toga.

Nije izvršeno ni započeto: produkcioni adapter (ostaje NO-GO), ADAPTER-1 implementacija, VM, ISO, staging, GPU, radni server.

## Šta nije dirano

PR #13, lifecycle moduli, migracije, laboratorijski VM, staging, serveri i postojeći servisi. ISO nije pravljen. `PROJECT_STATUS.md` i `NEXT_TASK.md` nisu menjani, da se izbegne konflikt sa PR #13.
