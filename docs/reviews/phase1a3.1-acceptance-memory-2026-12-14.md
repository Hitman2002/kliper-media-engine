# Phase 1A.3.1 · prihvatanje H01–H05 i memorija MediaMTX-a

- **SHA:** `692713785532e725b52ec0c6695fc0ba3ba8826a` (od `5493f6a`, na kome je Codex kalibrisao, razlikuje se samo dokumentacija i dokazi)
- **CI:** https://github.com/Hitman2002/kliper-media-engine/actions/runs/49331058729 (success)
- Kod nije menjan, ništa nije commitovano ni mergeovano. Jednosatni soak nije pokrenut.

## Odluka

| Stavka | Odluka |
|---|---|
| H01 HLS redirect | **APPROVED** |
| H02 `io.stat` | **APPROVED** |
| H03 kontinuitet audio/video | **APPROVED** |
| H04 rezultati po kanalu, bez lažnog PASS-a | **APPROVED** |
| H05 nadzor postojećih servisa | **APPROVED** |
| Memorijska stabilnost, 10 kanala | **nije izmerena preko 37 s** |
| Spremnost za jednosatni soak | **APPROVED WITH CONDITIONS** |

## Nezavisni testovi

Svaki aktivni test imao je svež GO preflight (10,1 GiB) i privremeni opt-in, posle opozvan.

| Provera | Rezultat |
|---|---|
| `unittest discover -s dev` | 64/64 |
| `check_loss.py`, `check_scope.py` | svi oštećeni ulazi odbijeni; bez `io.stat` obavezne metrike dostupne |
| Moj originalni test gubitaka | sada odbija 2 i 4 video frejma, pola audija, prekinut audio i zamenu kanala |
| Originalna redirect proba na dev MediaMTX | redirect se prati; zatim 401 jer dev traži lozinku za čitanje (očekivano) |
| Moja originalna proba sa jednim kanalom, bez zaobilaženja | PASS, 35,1 s, 18 segmenata |
| Ista proba uz zaustavljanje mog probnog kontejnera | prekid `existing service … changed status`, bez PASS-a, čišćenje uspešno |
| H04: 17 namernih izmena stvarnog PASS zapisa | nijedna nije ostala PASS |
| 3600 s petljanja izvora, ffmpeg 8.1.2 sendera, offline | 90.000 video i 169.200 audio jedinica, odstupanje 0 taktova |
| Desetokanalni `calibrate`, neizmenjen | **PASS**, zajednički interval **35,12 s** |

### Deset kanala (moja kalibracija)

Svih deset: PASS, 19 segmenata, 950 video i 1783–1786 audio jedinica, 1 redirect po kanalu. RX = File = SRT accepted = veličina fajla (44,3 do 45,5 MB; zbir 449.556.504 B). Gubici i unknown 0. CPU 0,047–0,050 jezgra i oko 72 MiB po paru sender/gateway. Zbir kontejnera: vrh 1913 MiB (anon 1374), 0,8 jezgra; sa kontrolerom i sondama 2,49 jezgra i 1,94 GiB (harness). OOM, swap i throttling 0. Najniži MemAvailable 8,57 GiB. Postojeći servisi nepromenjeni. Puna tabela: `phase1a3.1-evidence/calibrate-report.md`.

## Memorija MediaMTX-a

Grafikon: `phase1a3.1-evidence/media-memory.svg`.

### Desetominutna kalibracija nije izvodljiva bez izmene koda

Harness ima samo `calibrate` (30 s, `dev/soak/run.py:139`) i `soak` (3600 s). Nisam pokretao `soak` uz ABORT niti patchovao trajanje, niti radio desetokanalni test van harness-a.

### Komponentna dijagnostika (nije produžena kalibracija)

Dva MediaMTX-a, po jedan kanal, ista slika i HLS podešavanja, sender direktno (bez gateway-a), limit 512 MiB, 603 s. A sa harness `HLS` čitaocem, B bez čitaoca. Uključene metrike i pprof samo na internoj mreži.

| | A, sa čitaocem | B, bez čitaoca |
|---|---|---|
| anon 60–300 s, min/prosek/max MiB | 142 / 163 / 179 | 139 / 163 / 187 |
| anon 300–600 s | 141 / 159 / 184 | 141 / 164 / 182 |
| živi heap posle prinudnog GC | 68 MiB | 69 MiB |
| od toga baferi HLS segmenata | 65 MiB | 66 MiB |
| HLS sesije / muxeri | 1 / 1 | 0 / 1 |
| file cache | ≤ 1 MiB | ≈ 0 |

- **Sesije:** za 10 minuta, 301 segment i stalno ponavljane zahteve nastala je jedna sesija (log i metrike). Sonda ne pravi nove.
- **Page cache:** nije uzrok; praktično sva memorija je anon.
- **Uzrok:** RAM baferi HLS prozora (`mediacommon … seekablebuffer.(*Buffer).Write`, 16 bafera po 4 MiB i jedan od 1 MiB) i Go GC rezerva (NextGC do oko 2× živog heapa, testerasti oblik, GC na 5–6 s).
- **Rast u prvih ~50 s** je punjenje prozora; posle toga nema trenda. Ne postoji dokaz o curenju.
- Zašto je bafera 16 uz `hlsSegmentCount: 10` nisam proveravao u izvornom kodu.

### Šta to znači za deset kanala

| Merenje | Vrh | Napomena |
|---|---:|---|
| moja ranija kalibracija (`333b453`), bez čitalaca, ~70 s | **1505 MiB** (69% od 2176) | najviše izmereno; posle vrha pad na 1244 |
| Codex, `5493f6a` | 1299 MiB | 35 s, još raslo |
| danas, `6927137` | 1200 MiB | 37 s, poslednja dva uzorka ravna |

Procena, **ne merenje**: 10 × 66 MiB živog heapa uz 2× GC daje oko 1,3–1,5 GiB, što odgovara vrhu od 1505 MiB. Važi samo za ovaj profil (~9 Mb/s, segment 2 s). Segment veći od bafera udvostručuje kapacitet bafera, pa veći bitrate ili duži GOP može brzo probiti 2176 MiB.

## Uslovi za jednosatni soak

1. Codex dodaje ograničeno produženo merenje (predlog ispod); zelen CI.
2. Na novom SHA: svež GO i desetominutni PASS sa ravnom krivom; preporučeni prag vrha oko 1,8 GiB (~83% limita).
3. Posebno odobrenje vlasnika.

Vlasnik može i izričito da prihvati rizik i ide pravo na soak: prekoračenje bi oborilo samo testni MediaMTX (cgroup limit bez swap-a), a test bi bio FAIL. Ne preporučujem.

**Napomena:** moj PASS je upisao `/tmp/kliper-soak-1000/calibration.json` za `6927137`, pa `soak` na ovoj mašini tehnički više nije blokiran tom proverom. Prethodni zapis je sačuvan u dokazima.

### Predlog minimalne izmene

- `run.py`: režim `extended` sa fiksnim trajanjem 600 s (`monitor(..., 600, ...)`); isti preflight, limiti i abort pravila. Ne sme brisati ni upisivati `calibration.json` i ne otključava `soak`.
- `results.py:42`: cilj trajanja po režimu (`calibrate` 30, `extended` 600, `soak` 3600); inače bi `extended` PASS tražio samo 30 s.
- `launch.sh`: dodati `extended` u granu sa `systemd-run`.
- U uzorak dodati `anon` i `file` iz `memory.stat` za `media`, a u `report.md` i krivu (sada je samo u JSON-u).
- Opciono: kontrolisan prekid kada `media` pređe ~85% limita, pre OOM-a.
- `api`, `metrics` i `pprof` ostaju isključeni u harness konfiguraciji.

## Napomene koje ne blokiraju

- H05 prati samo kontejnere aktivne na početku; procese van Docker-a ne. Tokom builda (do 300 s) nema nadzora, samo provera posle. Prekid i kada nestane bezazlen kratkotrajni kontejner.
- H03 model važi samo za generisane izvore; do ~10 AAC jedinica na kraju poslednjeg segmenta ostaje nepotvrđeno.
- MediaMTX dugotrajni drift timestamp-a potvrđen je do 603 s (1 kanal); jedan sat samo za sender ffmpeg, offline.

## Stanje posle testova

Dev stack healthy, bez restarta. Nema testnih kontejnera, mreža ni novih slika. Opt-in opozvan. Codex worktree čist. Testni run direktorijumi ostaju u `/tmp/kliper-soak-1000/` (dijagnostika i probe u scratchpad-u).
