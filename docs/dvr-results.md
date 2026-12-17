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

## Šta nije dirano

PR #13, lifecycle moduli, migracije, laboratorijski VM, staging, serveri i postojeći servisi. ISO nije pravljen. `PROJECT_STATUS.md` i `NEXT_TASK.md` nisu menjani, da se izbegne konflikt sa PR #13.
