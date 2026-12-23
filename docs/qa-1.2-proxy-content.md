# QA-1.2 · Provera referentnog sadržaja kroz stvarni Proxy

Odobreni lokalni obim koristi prihvaćeni QA-1.1 skup iz integracionog merge commit-a `0d16d52b470e38afea8c239d710e7f1fbc62cc65`. [PR #34](https://github.com/Hitman2002/kliper-media-engine/pull/34) je integrisan nakon [PR #28](https://github.com/Hitman2002/kliper-media-engine/pull/28), sa uspešnim post-merge Gateway, Channel Manager, DVR i Admin Frontend workflow-ima. Ovaj QA-1.2 je nova lokalna implementacija za nezavisnu reviziju i ne menja nijedan prihvaćeni QA-1.1 fajl ili produkcioni modul.

## Pokretanje

Python 3.12, FFmpeg/FFprobe 6.1.1-3ubuntu5, libx264, lokalni CPU. Iz korena repozitorijuma koristiti novi izlazni direktorijum. Ulaz se po potrebi generiše postojećim generatorom u `out/input`; alternativno čita postojeću odobrenu generaciju bez izmene.

```sh
python3 -m dev.qa_proxy --out /tmp/qa12-media
python3 -m dev.qa_proxy --input /tmp/qa-media-a --out /tmp/qa12-existing
python3 -m unittest -v dev.test_qa_proxy
python3 -m unittest discover -s dev -v
```

`verified_input` proverava manifest SHA-256, svih deset odobrenih TS otisaka, svih 30 dekodiranih otisaka i precizne PTS vrednosti prema prethodno objavljenom `run-a.json`. Zatim stvarni [Proxy 2.0](proxy-contract-v2.md) `Generation` otvara po jednu odvojenu sesiju za svaki kanal i svaki profil, predaje lokalne TS blokove, završava FFmpeg i proverava zatvoreni segment, mapu i outbox predaju. Potvrda ACK je lokalna testna potvrda, bez DVR servisa. Završni događaj mora biti COMPLETED, sa jednim potvrđenim segmentom i bez gubitaka. Kratki ulaz od 1,28 s je kraći od HLS cilja 2 s, tako da se očekuje jedan zatvoreni segment. Proverava se i stvarna objavljena HLS lista, sequence 0, ENDLIST, segment, EXTINF i PROGRAM-DATE-TIME.

Podržani profil: CPU H.264 libx264, `medium`, 3500 kbit/s sa postojećim VBV, GOP 25, visina 144 i YUV420p. Source profil čuva 25/1 fps i sve originalne kadrove. Half profil čuva 25/2 fps i ordinal 0, 2, …, 30. Stvarni Proxy može proizvesti B kadrove. Zato se nezavisno čita prezentacioni redosled i odvojeno sortira PTS video paketa; njihov broj i vrednosti moraju biti identični. Rawvideo se dekodira uz `-fps_mode passthrough`, bez umetanja kadrova da se popune rupe.

## Nezavisna validacija

- Slot i ordinal proveravaju se iz centralnih polja markerâ (crno <40, belo >215). Svaki stvarni video kadar poredi se sa nekodiranim `testsrc2` kadrom tačnog originalnog ordinala. Y, U i V porede se ispod redova oznaka, y=56–143. Isti prostorni pragovi kao QA-1.1: MAE ravni ≤4, MAE svakog prostornog 8×8 bloka Y (4×4 U/V) ≤25. Promena luma vrednosti prema prethodnom prikazanom ordinalu deli se odgovarajućom promenom nekodirane reference, u source i half režimu. Odnos mora biti 0,65–1,50. Ovo omogućava legitimno ponovno kodiranje uz proveru sadržaja i kretanja.
- Svaki audio tok validira postojeći QA-1.1 spektralni i vremenski oracle bez izmene. Zahtevaju se obe odvojene AAC mono trake sa istim 61 paketom, 62.464 dekodirana uzorka i 1.024 AAC priming uzorka. Korisnih 61.440 uzoraka mora zadovoljiti RMS >100 u 64 prozora po 20 ms i ≥0,90 udela ciljnog tona u 12 prozora po 100 ms i završnih 80 ms. Za `audio=copy` izdvojeni ADTS AAC podaci i dekodirani PCM otisci moraju biti identični originalu. Video SHA-256 identičnost se ne zahteva.
- Nezavisno poređenje očekivane originalne PTS serije, dekodiranih prezentacionih PTS, video paketa, redosleda i stvarne mape `frames`. Mapa mora imati identičnu trojku [ordinal, originalni PTS, Proxy PTS] za svaki prikazani kadar. Proxy PTS može imati konstantan mux offset u odnosu na original. Svaki audio paket mora očuvati odgovarajući PTS/DTS i trajanje, uz isti offset. Sva tri toka moraju imati time base 1/90000.
- Sesija, origin timeline, proxy generation i sequence moraju biti ispravni. Poluotvoreni originalni interval `[900000,1015200)` traje 1,28 s; Proxy interval mora biti isti sa primenjenim mux offsetom. UTC sidro je 2026-01-01T00:00:00Z (1767225600000000 µs), prvi PTS 900000, elapsed_us=0. Nezavisna UTC formula iz ugovora koristi racionalno `(PTS-original_pts)*100/9` µs. Krajnja UTC granica je 1,28 s posle sidra. Mapa i stvarna HLS lista moraju odgovarati tim vrednostima.

## Rezultati

[Rezultati po kanalu i profilu](evidence/qa-1.2/summary.json) sadrže otiske, brojeve mapiranja i izmerene ekstreme; detaljan izlaz `evidence.json` i originalni Proxy segmenti/mape mogu se reprodukovati komandama iznad.

| Profil | Kanali | Video kadrovi i PTS | Audio trake / PTS | Najveći MAE ravni | Najveći MAE bloka | Odnos kretanja |
|---|---:|---:|---:|---:|---:|---:|
| source | 10/10 | 320/320 | 20/20 · 1220/1220 | 1,4728 | 5,7500 | 0,9828–1,1302 |
| half | 10/10 | 160/160 | 20/20 · 1220/1220 | 1,4677 | 5,8125 | 0,9901–1,0654 |

U oba profila minimalni spektralni udeo je 0,984587, RMS 2632,07. Svih 40 izlaznih audio traka je AAC/PCM identično odgovarajućim originalima; svih 20 dekodiranih video otisaka razlikuje se od odgovarajućeg skupa originalnih kadrova. Mux offset je 0 za svih 20 sesija. Izvorni skup i prihvaćene kontrolne sume se nisu promenili. Source ukupno proverava 1540, a half 1380 PTS vrednosti po deset kanala.

Novi testovi proveravaju celu pozitivnu matricu i odbijaju stvarni strani kanal, izmenjeni originalni/Proxy PTS ili izostavljeno mapiranje, zamenjene audio tokove, crni i zamrznuti vizuelni region, nedostajući segment ili stvarno izostavljen kadar, retimovani TS i pogrešan UTC/PDT. Odbijanje nedostajućeg kadra se proverava direktnim brojem dekodiranih prezentacija; FFmpeg implicitno popunjavanje vremenskih rupa je isključeno. [Dnevnik](evidence/qa-1.2/qa-tests.txt).

## Granice

Ovo je 20 malih sekvencijalnih lokalnih QA sesija, bez dokaza istovremenog kapaciteta ili prijema stvarnog SRT saobraćaja. Potvrđeni su samo navedeni CPU profil, source/half, AAC copy, kratki signal i lokalna zatvorena HLS lista. Nisu potvrđeni NVENC, HEVC, AAC transcode stvarnog Proxy-ja, druga rezolucija ili FFmpeg verzija, višesegmentna rotacija, restart/reconnect/wrap sa ovim novim sadržajem, HLS player, DVR trajna predaja, F2/F3, rezovi i eksport. Postojeće referentne wrap/restart/half-rate fixture-e QA-1.1 i dalje koristi. DVR-T ostaje zaseban otvoren nalaz; kriterijum 50 ms ostaje isti. Bez izmene produkcije, VM-a, deploymenta ili radnog servera.

## Lokalne regresije i negativni rezultati

Na završnoj lokalnoj implementaciji: novi QA-1.2 9/9 (31,923 s), development 109/109 (63,621 s, uključuje QA-1.1 i QA-1.2), ciljani soak/Proxy 30/30 (3,776 s), kompletni Proxy v2 20/20 (7,432 s), DVR 271/271 (186,679 s). Skupovi se preklapaju. Svi završni prolazi izlaz 0, bez preskakanja. DVR je izvršen serijski, uključujući postojeći test sa pragom 50 ms. U DVR logu ostaju ranija ResourceWarning upozorenja. Prva dva razvojna QA-1.2 prolaza koja su proveravala izostavljen kadar otkrila su da neispravan tok može prijaviti FFprobe FPS `0/0` i da podrazumevani rawvideo sync može umetnuti kadar. Oracle sada nezavisno broji prezentacije i koristi `passthrough` dekodiranje. Test kontrolisanog izostavljanja kadra potvrđuje 31 stvarnu prezentaciju i odbijanje zbog broja kadrova.

[Negativni rezultati](evidence/qa-1.2/negative-results.json) potvrđuju konkretna odbijanja na stvarnom Proxy segmentu i njegovim izmenjenim mapama. Dodatne potvrde UTC/PDT i HLS liste pokrivaju stvarno objavljene podatke. Nema promene postojećih testova, pragova, produkcionog koda ili prihvaćenih fixture-a.
