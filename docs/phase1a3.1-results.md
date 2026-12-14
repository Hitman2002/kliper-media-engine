# Phase 1A.3.1 · Ispravke merenja i kratka kalibracija

[Originalna Claude revizija](reviews/phase1a3-harness-acceptance-2026-12-14.md) odnosi se na bazu `333b453de175a0f693efea055a0b1bf69833c790`. Original je kopiran bez izmene posle provere poverljivosti. Sledeći rezultati su razvojna validacija ispravki, bez nezavisnog ponovnog prihvatanja.

**GO i PASS za kratku kalibraciju** na `5493f6afb5f5ca0fcba3320b8dc98c9194a1d85c`. Preflight pre starta je izmerio 10,18 GiB MemAvailable i oko 840 GiB slobodnog diska. Test je koristio 10 aktivnih izvora i 10 HTTP čitaoca, 8 uzoraka u 35,046 s nakon zagrevanja. Traženo je najmanje 30 s, pa je sledeća granica segmenta dodatno proverena. Nije izvršen jednosatni test.

## Nalazi i dokazi

| Nalaz | Provera |
|---|---|
| H01 | MediaMTX 1.21.2 je na stvarnom internom HTTP endpoint-u vratio 302 za index.m3u8 uz cookieCheck=1, potom 200 bez Cookie zaglavlja. Svih deset sondi zabeležilo je redirect i uspešno čitanje. Na jednokanalnoj proveri posle GO, podplejlista je dala 200 i sa pojedinačnim cookieCheck kolačićem. Raniji 401 nije ponovljen. Klijent uvek koristi režim bez kolačića. Loopback HTTP test odbija strane hostove i portove, promenu kanala i petlje. |
| H02 | [Stvarni systemd scope](evidence/phase1a3.1/scope.log) ima CPU, memory i pids bez io.stat. I/O posmatrača je neizmeren. CPU, memorija, OOM, disk i procesi ostaju obavezni. |
| H03 | [Originalni test gubitaka](evidence/phase1a3.1/loss.log) i [dodatne izmene stvarnog TS-a](evidence/phase1a3.1/negative.log) odbijaju gubitke i zamenu samo jednog traga. Jedinični testovi dodatno pokrivaju duplikate, promenu redosleda, trajanja, PTS/DTS, prekid plejliste i preskok segmenta. Prošlo je svih 190 stvarnih HLS segmenata. |
| H04 | [Izveštaj po kanalu](evidence/phase1a3.1/calibration.json) beleži bilans, potvrđeno vreme, audio, video, HLS, CPU, RAM, razloge i ograničenja. Test eksplicitno sprečava PASS bez HLS dokaza. |
| H05 | Read-only poređenje prethodno zatečenih servisa u zagrevanju, tokom merenja i posle cleanup-a potvrdilo je iste ID-jeve, vreme starta, PID, health, restarte i OOM. Promene su simulirane u testovima bez prekidanja postojećih servisa. U javnoj evidenciji uklonjeni su identifikatori servisa, PID i vreme starta. |

## Rezultati po kanalu

Bajtovi obuhvataju rad od priključenja do pražnjenja. Vreme potvrđenog rada meri se tek posle zagrevanja. Za svaki kanal su RX, File, SRT accepted i dužina snimka jednaki. Gubici i unknown su nula. CPU i RAM su maksimumi za par sender i gateway, bez zajedničkih procesa.

| Kanal | Rezultat | Bajtovi | HLS segmenti | Video / audio jedinice | Jezgra | MiB |
|---|---|---:|---:|---:|---:|---:|
| ch01 | PASS | 45.484.156 | 19 | 950 / 1786 | 0.055 | 71.8 |
| ch02 | PASS | 45.498.256 | 19 | 950 / 1784 | 0.054 | 72.0 |
| ch03 | PASS | 45.495.436 | 19 | 950 / 1784 | 0.055 | 72.0 |
| ch04 | PASS | 45.489.044 | 19 | 950 / 1786 | 0.055 | 72.5 |
| ch05 | PASS | 44.893.084 | 19 | 950 / 1786 | 0.059 | 72.1 |
| ch06 | PASS | 44.847.588 | 19 | 950 / 1784 | 0.060 | 72.3 |
| ch07 | PASS | 44.894.212 | 19 | 950 / 1783 | 0.057 | 71.7 |
| ch08 | PASS | 44.893.084 | 19 | 950 / 1785 | 0.056 | 71.5 |
| ch09 | PASS | 44.847.588 | 19 | 950 / 1784 | 0.055 | 71.3 |
| ch10 | PASS | 44.305.584 | 19 | 950 / 1785 | 0.056 | 70.8 |

MediaMTX sa čitaocima, uzorci približno svakih 5 s u MiB — 167 → 317 → 496 → 644 → 820 → 970 → 1138 → 1299.

Ukupno 450.648.032 B. Maksimum zbirne potrošnje je 2,56 CPU jezgara i 2,04 GiB. Nije bilo OOM-a, swap-a testnih procesa ili prijavljenog throttling-a. Obe provere čišćenja su prošle. Dodatni upit po oznaci otkriva preostale kontejnere i mreže u trenutku provere. Posle provere image ID-ja uklanja se samo privremeni tag bez prune-a.

## Granice

MediaMTX je još rastao na poslednjem uzorku. Kratka proba ne dokazuje stabilan nivo memorije ispod 2176 MiB. Pre prihvatanja punog testa preporučuje se zasebno odobrena proba od 5–10 minuta i nezavisna provera. File Sink se uzorkuje, dok se HLS analizira po segmentu. Redosled i vremenski model odgovaraju tačno definisanim testnim izvorima. Provere postojećih servisa su periodične. Privremeno usporenje bez promene stanja između dva očitavanja može ostati neprimećeno. Deljeni server ostaje blokiran.

Ponoviti prema [operativnom vodiču](phase1a3.md) na željenom SHA-u. Rezultat CI-ja proveriti za taj isti SHA. Preflight i ranija kalibracija nisu trajna dozvola za prenos.
