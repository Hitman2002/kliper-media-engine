# Phase 1A.3 · Završna nezavisna revizija

14. decembar 2026. Testirani SHA `54f1515bcd57250a501fbb5cf139b48d6b782cf9` ([CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49362686538), uspešan), dokumentacioni SHA `92b340a3d587948821e135ede775d91e55809b2f` ([CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49382634375), uspešan).

Isključivo offline: bez streamova, bez Docker daemon-a, bez izmena koda, commita i merge-a. Izvršen je `git fetch` (osvežene udaljene reference).

## 1. Odluke

| Oblast | Odluka |
|---|---|
| Phase 1A.3 lokalni desetokanalni soak | **APPROVED** |
| Streaming pipeline (lokalno, ovaj profil) | **APPROVED** |
| File Sink | **APPROVED** |
| Live HLS | **APPROVED** |
| MediaMTX memorijska stabilnost (1 h, ovaj profil) | **APPROVED** |
| Testni harness i bezbednost | **APPROVED WITH CONDITIONS** |
| Spremnost za integraciju grane | **APPROVED WITH CONDITIONS** |
| Spremnost za Phase 1B | **APPROVED WITH CONDITIONS** |
| Shared-server pilot | **CHANGES REQUIRED** (blokiran) |

Istorijski FAIL 1A.3.2 ostaje na snazi. Kriterijumi nisu menjani.

## 2. Dokazi i sanitizacija

- SHA-256 sva četiri originala iz ZIP-a poklapaju se sa `original.sha256`. `report.json`, `metrics.jsonl` i `final-health.json` identični su fajlovima u direktorijumu pokretanja.
- Javne kopije razlikuju se samo po uklonjenim `pid`/`started` i oznakama `service-1/2`. Vrednosti servisa su inače iste. Nema kućnih ni privremenih putanja, IP adresa, e-maila ni tajni (`sources.json` sadrži 10 SHA-256 izvora).
- `54f1515..92b340a` menja samo `docs/`, `PROJECT_STATUS.md` i `NEXT_TASK.md`. Implementacija je ista. `gateway/`, `staging/` i `poc/` nisu menjani na celoj grani.
- Kriterijumi su commitovani i CI je završen (18:58:59Z) pre prvog uzorka (19:13:47Z). Kratka kalibracija na istom SHA: PASS, 35,130 s, 190 segmenata.

## 3. Funkcionalnost

723 uzorka, 3610,194 s, najveće kašnjenje 0,250 s.

| Provera | Rezultat |
|---|---|
| Pokriće po kanalu (PTS, A/V minimum) | 3609,600 – 3611,600 s |
| HLS sesije / muxer-i | 10/10 u svakom uzorku, tačne putanje, 0 grešaka dijagnostike |
| HLS | 18 018 segmenata, 900 900 video, 1 693 651 audio; sekvence bez rupa; najstariji napredak 2,49 s |
| Bilans po sink-u i uzorku | 0 povreda |
| RX = File = SRT accepted | 40 679 268 356 B, jednako po kanalu |
| Dropped / unknown / unobserved / queued / in-flight posle pražnjenja | 0 |
| Nepotvrđena / nepotpuna SRT zatvaranja | 0 |
| Source konekcija | 1 po kanalu, bez reconnect-a |

### Potpuna provera snimaka (novo, nezavisno od sonde)

Harness proverava samo poslednjih 25 000 TS paketa snimka (oko 4 s na svakih 5 s), i to samo identitet, ne redosled. Snimci su još na disku, pa sam svih deset (37,886 GiB, veličine jednake `received_bytes`, izvori jednaki manifestu) pročitao cele, stream copy, i svaku pristupnu jedinicu uporedio po rednom broju i vremenu sa izvornom petljom (`full.py`).

- **901 578 video i 1 694 916 audio jedinica, 0 pogrešnih, otklon PTS/DTS 0 tikova**, ffmpeg bez grešaka.
- Video sadržaj po kanalu: 3605,56 – 3607,08 s. Kontinuitet i izolacija File Sink izlaza su time direktno potvrđeni.

### Reconnect: dokumentacija nije tačna u jednoj rečenici

`phase1a3-final-results.md` navodi nula ponovnih povezivanja. **Svaki Media Sink ima `reconnects = 1` i `confirmed_closes = 1` već u prvom uzorku.** To je predviđeni reconnect na granici izvora (`gateway.c:912` → `media_sink_source_boundary`), pre merenja, i ne raste tokom sata (7230/7230 očitavanja). **Neočekivanih reconnect-a je nula**, ali rečenicu treba ispraviti.

### SRT retransmisije (nisu navedene u izveštaju)

Na internom linku gateway → MediaMTX detektovano je i retransmitovano 68 388 od 31 428 084 paketa (0,22 %; po kanalu 2 548 – 12 518), ravnomerno tokom sata. Nema sender drop-a ni gubitka. Uzrok nije utvrđen.

### Ograničenja

- HLS segmenti su bili u RAM-u i nisu sačuvani. Za HLS se oslanjam na sondu harness-a (proverava svaki segment redom) i njene zapise. Nije testiran pravi player ni više gledalaca.
- Izvor je petlja od 8 s, konstantnih 9 Mb/s. Svaka petlja ima razmak od 21 ms u vremenskim oznakama, pa PTS pokriće uključuje oko 9,6 s razmaka. HLS video sadržaj je najmanje 3602 s po kanalu (90 050 × 40 ms).
- Interna Docker mreža, bez WAN gubitka, prekida izvora i promene konfiguracije.

## 4. MediaMTX memorija

| Kriterijum (1A.3.3, t ≥ 60 s, 711 uzoraka) | Izmereno | Granica |
|---|---:|---:|
| Kernel vrh | 1690,62 MiB | < 1843,2 |
| Rast `memory.current` | +0,2505 MiB/min | ≤ 5,5 |
| Rast NextGC/2 | +0,0851 MiB/min | ≤ 2,75 |
| Skok medijane heapa | +2,084 MiB | ≤ 65 |

- Sve četiri vrednosti dobijene su sopstvenim računom i poklapaju se.
- 95 % intervali nagiba (blok bootstrap): `current` −0,33 do +0,77, heap −0,14 do +0,37 MiB/min. Po blokovima od 10 min medijane i minimumi su ravni. Vrh: 1667,8 → 1689,7 (posle 20. min) → 1690,6 (posle 40. min).
- GC 19 → 672 (653), nijedan forsiran; 230/230 padova HeapAlloc prati NumGC.
- Gubitak HLS funkcije nije prikrio rast: 10/10 sesija i muxer-a i napredak svih kanala u svakom uzorku.
- **Napomena o kriterijumu (ne menjam ga):** klizni prozori od 10 min iz ovog stabilnog sata prelaze granicu `current` u 8/50, a heap u 5/50 slučajeva; prozori od 20 min nijednom. Moja simulacija u 1A.3.2 potcenila je lažne FAIL-ove na 10 min. Za sat rada kriterijum je pouzdan; rezultat `calibrate-extended` ne treba tumačiti strogo.
- Informativno: staro pravilo 1A.3.2 dalo bi na ovom satu razliku −90 MiB (FAIL), što potvrđuje da je merilo šum.
- Zaključak važi za 1 h i ovaj profil (90 Mb/s ukupno, segmenti 2 s, 10 gledalaca). Do preventivnog praga ima 152,58 MiB; veći bitrate ili duži GOP mogu ga preći.

## 5. Resursi i bezbednost

| Stavka | Potvrđeno |
|---|---|
| CPU | prosek 3,519, maksimum 4,020 jezgra |
| RAM testnih procesa | maksimum 5154 MiB |
| MemAvailable / disk | minimum 7,843 GiB / 793,97 GiB |
| Snimci | 37,886 GiB |
| OOM, swap (cgroup), throttling, restarti, promene PID-a | 0 |
| Postojeći servisi | isti ID, PID, start, healthy pre/tokom/posle; procesi i sada rade od 13.12. |
| Gašenje | gateway logovi: jedan prijem, `source_lost` posle gašenja izvora, `shutdown`; `media.log` prazan |
| Cleanup | izveštaj: „verified twice“, `cleanup.json` complete (nisam proveravao preko Docker-a) |
| Autorizacija | `~/.config/kliper-engine` je prazan |

**Uslovi za harness (ne blokiraju 1B):**
1. Ispraviti rečenicu o reconnect-ima i navesti retransmisije.
2. Dodati potpunu proveru snimka posle testa umesto samo repa (`full.py`, oko 2 min za 38 GiB).
3. Odlučiti o `/tmp/kliper-soak-1000` (38 GiB snimaka i konfiguracije sa testnim ključevima ostaju posle cleanup-a). `/tmp` može biti obrisan pri restartu; ništa nisam brisao.

## 6. Integracija i Phase 1B

- `origin/feature/local-media-pipeline` je i dalje `9a2e783`, merge-base grane. Spajanje je bez konflikta. PR za ovu granu još ne postoji.
- **Uslov za integraciju:** ispravka dokumentacije, PR sa zelenim CI i tvoje posebno odobrenje.
- **Uslov za 1B:** početi od integrisanog commita.

### Blokirajuće za Phase 1B

Tehničkih blokada nema. Jedino gore navedena integracija.

### Ulaz za dizajn 1B (ne blokira početak)

- Posle urednog gašenja health oba sink-a je `Error` (writer više ne radi), a `signal_present` još `true`. REST API mora razlikovati željeno zaustavljanje od greške.
- `reconnects` uključuje predviđene granične reconnect-e; API/panel to ne sme prikazati kao kvar.
- File Sink je testni izlaz, nije DVR (limit 8 GiB po kanalu).

### Obavezno pre server deployment-a

- Raniji otvoreni nalazi iz `PROJECT_STATUS.md`: TSan upozorenja i oporavak mutex-a, filesystem kvota, deploy identitet, ADR-011, R1–R3, N12, M1, R8.
- Uzrok i praćenje SRT retransmisija; UDP baferi (globalni sysctl se na zajedničkom serveru ne sme menjati).
- Dimenzionisanje MediaMTX RAM-a za stvarni bitrate, GOP i broj gledalaca; više istovremenih gledalaca.
- WAN gubitak, prekidi i ponovna povezivanja izvora, rad duži od 1 h (npr. 24 h).
- Disk i retencija: ovaj profil piše oko 38 GiB/h, približno 0,9 TiB/dan.

## Dokazi

`phase1a3-final-evidence/`: `v.py`, `verify.log`, `full.py`, `recordings-full-check.jsonl`, `original-verified.sha256`. Jedinične testove nisam ponovo pokretao; oslanjam se na CI.
