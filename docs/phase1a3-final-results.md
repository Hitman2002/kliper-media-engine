# Phase 1A.3 · Završni lokalni soak · PASS

Jedan odobreni pokušaj na grani `feature/phase1a3-ten-channel-soak`. Testirani SHA `54f1515bcd57250a501fbb5cf139b48d6b782cf9` imao je [zeleni CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49362686538), čisto stablo i kratki PASS od 35,130 s sa istih deset izvora. Dokumentacioni commit sledi posle merenja. [Istorijski FAIL 1A.3.2](phase1a3.2-results.md) ostaje zabeležen prema tadašnjem kriterijumu. Za sat rada primenjen je [postupak 1A.3.3](phase1a3.md).

**Potvrđeno najmanje 3.609,600 s na svih deset kanala.** Kontroler je merio 3.610,194 s, a na ch01 i ch02 trajanje potvrđeno A/V jedinicama iznosi 3.609,600 s. Zagrejavanje i pražnjenje su van intervala. U 723 uzorka na 5 s, sa najvećim kašnjenjem 0,251 s zaokruženim naviše, bilo je po deset HLS sesija i muxer-a na očekivanim putanjama. Svih 18.018 segmenata, 900.900 video i 1.693.651 audio jedinica prošlo je proveru. Uzastopni pomaci sekvenci jednaki su broju novih segmenata. Nema otkrivenog mešanja sadržaja.

| Kanal | Pokriće s | RX B | File Sink B | SRT accepted B | HLS | A/V |
|---|---:|---:|---:|---:|---:|---|
| ch01 | 3609,600 | 4068784736 | 4068784736 | 4068784736 | 1801 | PASS |
| ch02 | 3609,600 | 4068783044 | 4068783044 | 4068783044 | 1801 | PASS |
| ch03 | 3610,194 | 4068200996 | 4068200996 | 4068200996 | 1802 | PASS |
| ch04 | 3610,194 | 4068246116 | 4068246116 | 4068246116 | 1802 | PASS |
| ch05 | 3610,194 | 4068243672 | 4068243672 | 4068243672 | 1802 | PASS |
| ch06 | 3610,194 | 4067525324 | 4067525324 | 4067525324 | 1802 | PASS |
| ch07 | 3610,194 | 4067649404 | 4067649404 | 4067649404 | 1802 | PASS |
| ch08 | 3610,194 | 4067685688 | 4067685688 | 4067685688 | 1802 | PASS |
| ch09 | 3610,194 | 4067074688 | 4067074688 | 4067074688 | 1802 | PASS |
| ch10 | 3610,194 | 4067074688 | 4067074688 | 4067074688 | 1802 | PASS |

Zbir RX, zbir zapisanih bajtova i zbir SRT accepted iznose svaki po **40.679.268.356 B**. Deset snimaka zauzima 37,886 GiB po dužini fajlova. Svaki fajl odgovara prijemu. Provera svakog sink-a uključuje queued, in-flight, unobserved, dropped i unknown. Završni dodatni brojači su nula. Nula prijavljenih nepovratnih transportnih gubitaka, sink gubitaka i nepotvrđenih zatvaranja. Kontinuitet HLS-a potvrđen je i proverom audio/video otisaka.

## Nezavisno prihvatanje · APPROVED

Pri prvom prijemu izvora svaki Media Sink izvršio je jedan očekivani reconnect pre merenja. Brojač `reconnects` iznosio je 1 u svih 7230 očitavanja. Tokom potvrđenog intervala nije bilo neočekivanih reconnect događaja. Svaki izvor imao je jednu vezu.

Na vezi gateway → MediaMTX retransmitovano je 68.388 od 31.428.084 paketa (približno 0,22%). Uzrok retransmisija nije utvrđen. Transport ih je nadoknadio bez prijavljenih nepovratnih gubitaka.

Claude je dodatno pročitao svih deset snimaka u celosti i uporedio sadržaj, redosled i PTS/DTS sa izvornim petljama. Svih 901.578 video i 1.694.916 audio jedinica prošlo je proveru, sa maksimalnim odstupanjem od nula otkucaja. Ovi brojevi pokrivaju cele snimke. HLS statistika iznad potiče iz sondi tokom testa. Zbog vremenskih razmaka na granicama petlji minimalno trajanje samih HLS video frejmova iznosi 3602 s.

U kliznim desetominutnim prozorima ovog sata prag nagiba ukupne memorije prekoračen je u 8/50 slučajeva, a procene živog heapa u 5/50. U dvadesetominutnim prozorima nije zabeleženo prekoračenje. Kratki prozori su osetljivi na fazu GC ciklusa. Sat rada potvrđuje samo lokalni profil od 10 × 9 Mb/s sa po jednim čitaocem. [Originalna nezavisna revizija](reviews/phase1a3-final-acceptance-2026-12-14.md)

## Resursi i sigurnost

Svež GO, neposredno pred start 10,170 GiB MemAvailable i 831,887 GiB slobodnog diska. Minimum tokom rada 7,843 GiB MemAvailable i 793,969 GiB slobodnog diska. Budžet 7,75 GiB RAM-a uz dodatna 2 GiB, 80 GiB za snimke i 8 GiB po kanalu. Početni minimumi 9,75 GiB RAM-a i 150 GiB diska. Swap testnih procesa, OOM, throttling i neočekivani restartovi su nula. Kontroler nema io.stat pa zbir brojača I/O pokriva samo dostupne grupe.

| Metrika | Prosek | Maksimum |
|---|---:|---:|
| CPU svih testnih procesa, jezgra | 3,519 | 4,020 |
| RAM svih testnih procesa, MiB | 4766,88 | 5154,00 |
| CPU MediaMTX, jezgra | 0,531 | 0,594 |
| MediaMTX memory.current, MiB | 1431,31 | 1687,29 |
| Anonimna memorija, MiB | 1426,56 | 1682,29 |
| Go HeapAlloc, MiB | 963,48 | 1569,22 |

CPU je proteklo CPU vreme podeljeno stvarnim trajanjem. Vrh CPU predstavlja interval, RAM je uzorkovan. Kernel memory.peak je **1690,62 MiB**, sa 152,58 MiB prostora do preventivnog praga 1843,2 MiB i 485,38 MiB do hard limita 2176 MiB.

Od t ≥ 60 s Theil–Sen rast memory.current iznosi +0,2505 MiB/min uz granicu +5,50. Procena živog heapa NextGC/2 raste +0,0851 MiB/min uz granicu +2,75. Medijana druge polovine viša je 2,084 MiB uz granicu +65. Sve tri provere prolaze. GC brojač je porastao sa 19 na 672, odnosno 653 ciklusa bez forsiranja. Svih 230 intervala sa padom HeapAlloc prati porast GC brojača. NextGC/2 zavisi od GOGC i predstavlja procenu. Zaključak o stabilnosti važi za izmereni sat i ovu konfiguraciju.

![Memorija](evidence/phase1a3-final/memory.svg)
![CPU](evidence/phase1a3-final/cpu.svg)
![Snimci](evidence/phase1a3-final/disk.svg)

## Gašenje i dokazi

Izvori su kontrolisano zaustavljeni, redovi ispražnjeni i završne dužine potvrđene. Dve uzastopne provere čišćenja su prošle. Posle testa ostali su originalni gateway i MediaMTX, oba running/healthy, sa istim ID-jevima, PID-ovima, vremenima pokretanja i nulom restarta pre i posle. Razvojna mreža zadržala je isti ID. Privremena autorizacija je opozvana.

[Izveštaj](evidence/phase1a3-final/report.json), [uzorci](evidence/phase1a3-final/metrics.jsonl.gz), [health](evidence/phase1a3-final/final-health.json), [manifest izvora](evidence/phase1a3-final/sources.json) i [izvod preflight-a](evidence/phase1a3-final/preflight.json) čuvaju merne vrednosti. Iz javnih kopija uklonjeni su PID i vremena starta procesa. ID-jevi postojećih kontejnera zamenjeni su stabilnim oznakama. [SHA-256 originala](evidence/phase1a3-final/original.sha256) odnosi se na privatnu ZIP arhivu pre sanitizacije. Iz javnih uzoraka ponovo su potvrđeni trendovi, HLS sekvence i bilans svakog sink-a.

Odobrenje za jedan pokušaj je iskorišćeno. Shared-server pilot ostaje blokiran.
