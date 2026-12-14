# Phase 1A.3.2 · Nezavisna ocena memorijske stabilnosti

14. decembar 2026. Testirani SHA `44c54a53f8f5fd386128eaba07e4fe9354199e03`, završni `53063c48c25a417b77a67171f958b53ffe1ac840`. Isključivo offline analiza. Kod, pragovi, Docker resursi i repozitorijum nisu menjani.

## Odluke

| Oblast | Odluka |
|---|---|
| Funkcionalnost deset kanala | **APPROVED** |
| Memorijska stabilnost MediaMTX-a | **APPROVED WITH CONDITIONS** |
| Kriterijum prihvatanja | **CHANGES REQUIRED** |
| Spremnost za jednosatni soak | **APPROVED WITH CONDITIONS** |
| Shared-server pilot | **CHANGES REQUIRED** (ostaje blokiran) |

Originalna odluka **FAIL** testa 1A.3.2 ostaje na snazi. Ništa u ovom izveštaju je ne pretvara u PASS.

## 1. Provera dokaza

- SHA-256 sva četiri originala iz `phase1a3.2-original.zip` poklapaju se sa `original.sha256`.
- Javne kopije se od originala razlikuju samo po uklonjenim `pid` i `started` poljima i zamenjenim ID-jevima postojećih servisa (`service-1`, `service-2`). Merne vrednosti su iste. `final-health.json` i `sources.json` su identični. Pretraga nije našla kućne putanje, IP adrese, e-mail ni tajne.
- Ograničenje: originale i kontrolne sume napravio je isti izvršilac posle testa. Sume dokazuju slaganje javne i privatne kopije, ne i nezavisno poreklo. TS segmenti nisu u arhivi, pa A/V provere nisam ponovio nad sadržajem.
- Kriterijum je commitovan (17:03Z) i CI je prošao (17:23:52Z) pre starta merenja (oko 17:24:36Z). Pragovi nisu menjani posle testa.

## 2. Ponovljen obračun (sopstveni kod)

123 uzorka, 610,153 s, najveće kašnjenje 0,250 s.

| Veličina | Prosek | Maksimum |
|---|---:|---:|
| memory.current, MiB | 1343,76 | 1677,38 |
| anon, MiB | 1339,33 | 1672,26 |
| Go HeapAlloc, MiB | 937,54 | 1508,29 |
| Kernel vrh, MiB | | 1681,40 (t ≈ 360 s) |

- GC: 19 → 139, 120 ciklusa, nijedan forsiran, srednji period 5,40 s. Svih 32 pada HeapAlloc prati porast NumGC.
- Minutne medijane (poslednjih pet): 1458,35 / 1381,49 / 1382,20 / 1392,36 / 1391,07.
- Theil–Sen −0,29 MiB/min, raspon 76,86, razlika −67,27 MiB. Sve se poklapa sa prijavljenim.

### Osetljivost na prozor

- Pomeranje kraja prozora za 5 s daje razliku −21,1 umesto −67,3. Od 12 faza (0–55 s) prag prelazi samo originalna.
- Od 52 moguća kraja prozora posle punjenja, 9 prelazi |64|, sa razlikama od −67 do **+93** MiB. Šum može da obori test i u smeru „rasta“. Nagib prelazi |12| u 4 slučaja.
- Dva disjunktna 60-s medijana razlikuju se za više od 64 MiB u 12,3 % parova.
- Uzrok pada je neuobičajeno visok **prvi** blok (1458 naspram 1359–1400 u ostalima), ne nizak poslednji. Poslednji (1391) jednak je proseku posle punjenja (1388).

## 3. Memorijska stabilnost

- **Kontinuiran rast: nema dokaza.** Posle 60 s nagib `current` je +2,45 (Theil–Sen), procene živog heapa `NextGC/2` +1,08 MiB/min. Razlika medijana druge i prve polovine je +1,25 i +4,48 MiB.
- Donja omotnica živog heapa po minutu je ravna: 490, 466, 466, 465, 480, 466, 482, 491, 464 MiB.
- Kernel vrh posle 360 s (još 250 s) nije porastao. Pre toga je skočio sa 1606 na 1681, pa ređi ekstremi na dužem testu nisu isključeni.
- **Curenje: nema dokaza, ali ga deset minuta ne isključuje.** 95 % interval (blok bootstrap) nagiba živog heapa je −2,15 do +5,57 MiB/min. Gornja granica bi za sat bila stotine MiB.
- Naivni trend HeapAlloc u poslednjih 5 min je +24 MiB/min. To je posledica faze GC testere. `NextGC/2` u istom prozoru daje +3,4 (interval −9 do +16). Navodim da ne bi ostalo skriveno.
- **Oscilacije odgovaraju radu Go GC-a i vraćanja memorije OS-u.** `current` slabo prati trenutni HeapAlloc (r = −0,23), jer je to otisak runtime-a, ne živi objekti. Period GC-a (5,4 s) blizu perioda uzorkovanja (5 s) daje fazne komponente u spektru (19,8 i 69 s). To drugo je zaključak iz podataka, ne direktno merenje.

## 4. Funkcionalnost

Iz sirovih podataka: nula povreda bilansa, nula dropped/unknown, nula repova na kraju, 6 924 239 844 B, 3060 segmenata, 153000 video i 287606 audio jedinica, sekvence bez rupa, 10/10 sesija i muxer-a u sva 123 uzorka, 0 grešaka dijagnostike, 0 OOM/swap/throttle, postojeći servisi nepromenjeni. Najmanje MemAvailable 7,98 GiB.

**Može li pad memorije da sakrije gubitak funkcije?** U sadašnjem kodu gubitak muxer-a hvataju HLS sonde (rupa, rewind, zastoj ≥ 9 s), ne memorijski kriterijum. Ali broj sesija i muxer-a se samo beleži: `analyze()` ga ne proverava, a greška dijagnostike ne obara test. Zamena sesije novom sa istim brojem ne vidi se (ID-jevi se odbacuju). To treba zatvoriti.

## 5. Ocena kriterijuma

1. **Simetrična granica nije opravdana.** Rast ugrožava limit, pad ne. Pad može značiti gubitak funkcije, a to treba proveriti direktno (sesije, muxer-i, sonde), ne kroz bajtove.
2. **Granica 64 MiB je unutar šuma** ovako uzorkovane `memory.current`.
3. **Istovremeno je preblaga za spor rast.** Nagib ≤ 12 MiB/min dozvoljava 720 MiB/h, a do limita od 2176 ima 495 MiB preko izmerenog vrha.
4. Provera „neprekidnog rasta“ praktično nikad ne može da se aktivira uz ovaj šum, jer je jedan pad dovoljan.
5. Trend, raspon i prag zajedno štite od velikog skoka preko praga, ali ne od sporog curenja ni od skoka od 130 MiB.
6. **Soak režim nema zaštitu od 1,8 GiB.** Ceiling, anon/peak i dijagnostika uključeni su samo za `calibrate-extended`. Soak bi imao jedino cgroup OOM na 2176 MiB.

## 6. Predlog kriterijuma

Uslovi (svi), analiza od t ≥ 60 s nad sirovim uzorcima:

| Uslov | Vrednost | Izvor vrednosti |
|---|---|---|
| Kernel vrh (prekid odmah) | < 1843,2 MiB | postojeći prag |
| Sesije/muxer-i u svakom uzorku | 10/10, tačne putanje; dijagnostika obavezna | broj kanala |
| Theil–Sen rast `current` | ≤ +5,5 MiB/min | (2176 − 1843,2) / 60 min |
| Theil–Sen rast `NextGC/2` | ≤ +2,75 MiB/min | isto, uz GOGC=100 |
| Medijan `NextGC/2`, druga minus prva polovina | ≤ +65 MiB | jedan HLS prozor (izmereno u 1A.3.1) |
| Pad | ne obara; beleži se i objašnjava | |

Ograničenje nezavisnosti: predlog je nastao pošto sam video podatke. Vrednosti su izvedene iz limita i trajanja, ne podešene, ali postojeći zapis se **ne sme** naknadno oceniti kao PASS. Informativno: taj zapis ne bi aktivirao nijedan uslov.

### Offline simulacije

Sintetički trend + blokovi stvarnog šuma (2 min), 300 ponavljanja po scenariju. `sim.py`, provera sa blokovima od 1 i 4 min daje iste zaključke (`sim-blocks.log`).

| Scenario | PASS postojeći | PASS predlog |
|---|---:|---:|
| A stabilno + GC oscilacije | 76 % | 98 % |
| B rast 1 / 2 / 3 MiB/min | 74 / 75 / 76 % | 95 / 87 / 78 % |
| B rast 5 / 8 / 12 MiB/min | 74 / 60 / 41 % | 49 / 1 / 0 % |
| C skok +65 / +130 / +260 MiB | 79 / 76 / 0 % | 1 / 0 / 0 % |
| D rast 8 / 20 MiB/min uz GC padove | 44 / 11 % | 0 / 0 % |
| E niži nivo posle 300 s, −70 / −200 MiB | 77 / 39 % | 100 / 53 % |
| F gubitak sesije / muxer-a | 77 / 74 % | 0 / 0 % |

- E −200: pad od 200 MiB znači da je početni nivo bio toliko viši, pa u 47 % slučajeva vrh prelazi prag. To je ispravan FAIL.
- F: postojeći procenat se odnosi samo na `analyze()`. HLS sonde bi stvarni gubitak muxer-a verovatno uhvatile.
- Predlog ne razlikuje pouzdano rast manji od oko 5 MiB/min za 10 minuta. To je granica merenja, ne pragova.

## 7. Da li treba nov desetominutni test?

**Ne kao preduslov.** Postojeći podaci odgovaraju na pitanje za koje je test uveden: sa deset čitalaca memorija se posle punjenja (oko 45 s) ustali i ostaje ispod praga. Nov test od 10 min imao bi istu rezoluciju. Spor rast pouzdanije otkriva sam sat rada, ako ima iste zaštite (uz sličan šum interval nagiba je višestruko uži).

Ovo **menja moj uslov iz 1A.3.1** („10-min PASS sa ravnom krivom“). PASS nije ostvaren; odstupanje je stručna ocena na osnovu analize, i vlasnik ga može odbiti i tražiti ponovljeni test sa unapred zapisanim novim kriterijumom.

### Uslovi za soak

1. Minimalna izmena ispod, commitovana pre merenja, sa zelenim CI.
2. Kratka `calibrate` PASS na novom SHA sa istim izvorima.
3. Svež preflight GO i nepromenjeni limiti.
4. Posebno odobrenje vlasnika.

## 8. Minimalni zadatak za Codex

> Na grani `feature/phase1a3-ten-channel-soak`, bez promena streaming jezgra i resursnih limita:
> 1. U režimu `soak` uključi iste metrics/pprof dijagnostike, `anon`/`file`/`memory.peak` uzorke i trenutni prekid na `memory.peak ≥ 1,8 GiB` kao u `calibrate-extended`.
> 2. U oba režima u svakom uzorku zahtevaj 10 sesija i 10 muxer-a na tačnim putanjama. Tri uzastopne greške dijagnostike prekidaju test kao NOT VERIFIED.
> 3. Simetrični uslov krajnjih medijana i nagiba zameni jednostranim uslovima iz odeljka 6 (od t ≥ 60 s). Pragove zapiši u `docs/phase1a3.md` pre merenja.
> 4. Dodaj testove za scenarije A–F.
> 5. Zapis i ocenu FAIL testa 1A.3.2 ne menjaj. Ne pokreći soak.

## Dokazi

`phase1a3.2-evidence/`: `an.py`, `osc.py`, `fun.py`, `san.py`, `sim.py` sa izlazima i kontrolnim sumama. Sirovi uzorci ostaju u originalnoj arhivi.
