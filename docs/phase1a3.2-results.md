# Phase 1A.3.2 · Produžena kalibracija · 14. decembar 2026.

**FAIL. Jednosatni soak ostaje NO-GO.** Deset kanala je radilo 610,153 s posle zagrevanja. Vrh je ostao unutar margine, ali je apsolutna razlika krajnjih minutnih medijana bila 67,27 MiB uz granicu 64 MiB. Promena je bila naniže. Ovaj rezultat ne dokazuje curenje memorije.

## Postupak i odluka

[Nezavisna revizija](reviews/phase1a3.1-acceptance-memory-2026-12-14.md) prihvatila je H01–H05 na osnovi `692713785532e725b52ec0c6695fc0ba3ba8826a`. Na grani `feature/phase1a3-ten-channel-soak` korišćen je [44c54a53f8f5fd386128eaba07e4fe9354199e03](https://github.com/Hitman2002/kliper-media-engine/commit/44c54a53f8f5fd386128eaba07e4fe9354199e03). [GitHub CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49342767034) prošao je pre prenosa. Lokalno je prošlo 73/73 razvojnih i harness testova, sintaksa launchera, provera korisničkog scope-a, deset različitih izvora i osam offline A/V slučajeva (jedan ispravan i sedam otkrivenih grešaka).

Izvršen je jedan `dev/soak/launch.sh calibrate-extended` prema [unapred definisanom postupku](phase1a3.md). Svež preflight GO, neposredno pred start 10,084 GiB MemAvailable uz minimum 9,75 GiB, CPU zauzet 7,77%, slobodno 838,79 GiB uz minimum 150 GiB. Ostali su limiti od 7,75 GiB ukupno, 2176 MiB za MediaMTX, 2 GiB dodatne margine i 10 × 8 GiB za snimke. Najmanje slobodno tokom merenja bilo je 832,34 GiB na disku i 7,98 GiB raspoloživog RAM-a.

![Ukupna memorija, Go heap i vrh MediaMTX kontejnera](evidence/phase1a3.2/mediamtx-1a3.2.svg)

| Provera | Merenje | Ishod |
|---|---:|---|
| Uzorci na 5 s, kašnjenje <1 s | 123, najveće kašnjenje 0,250 s | PASS |
| Kernel vrh <1843,2 MiB | 1681,40 MiB | PASS |
| Apsolutni nagib ≤12 MiB/min | −0,29 MiB/min | PASS |
| Apsolutna razlika ≤64 MiB | 1458,35 → 1391,07 MiB, pad 67,27 MiB | **FAIL** |
| Raspon ≤128 MiB | 76,86 MiB | PASS |
| Bez neprekidnog rasta | padovi u uzorcima i medijanama | PASS |

Završnih 60 tačaka čini pet blokova po 12. Medijane u MiB iznose 1458,35 / 1381,49 / 1382,20 / 1392,36 / 1391,07. Račun koristi nezaokružene vrednosti. Prvi prelazak 90% završnog nivoa u 45,05 s približno opisuje punjenje bafera. Vreme stabilizacije po zadatom pravilu nije potvrđeno.

| Opseg | Prosek | Maksimum |
|---|---:|---:|
| CPU celog testa, jezgra | 2,980 | 3,506 |
| CPU MediaMTX, jezgra | 0,431 | 0,471 |
| RAM celog testa, MiB | 4084,74 | 5101,35 |
| MediaMTX memory.current, MiB | 1343,76 | 1677,38 |
| Anonimna memorija, MiB | 1339,33 | 1672,26 |
| File cache, MiB | 0 | 0 |
| Go HeapAlloc, MiB | 937,54 | 1508,29 |

CPU je izražen kao vreme procesora podeljeno proteklim vremenom. Maksimum CPU je intervalni, a zbirni RAM uzorkovan. Kernel vrh MediaMTX-a obuhvata i skokove između očitavanja. Do limita je ostalo 494,60 MiB. GC brojač je porastao sa 19 na 139, bez forsiranih ciklusa. Svih 32 intervala pada HeapAlloc pratio je porast broja GC ciklusa. To je u skladu sa periodičnim oslobađanjem memorije. Uzorci na 5 s ne razdvajaju svaki ciklus. Za kontroler nema io.stat, pa zbirni I/O nije kompletan.

## Kanali

Svih 123 očitavanja potvrđuje deset sesija i deset muxer-a na očekivanim putanjama. HLS provere su potvrdile identitet, redosled i kontinuitet obe trake, uz 3060 segmenata, 153000 video i 287606 audio jedinica. Nema otkrivenog mešanja. Najveća uzorkovana starost poslednjeg napretka je 2,20 s. Zbir primljenih bajtova je 6 924 239 844. Za svaki red važi primljeno = zapisano = veličina fajla = SRT prihvaćeno na Media Sink-u. Nula prijavljenih gubitaka, unknown i unobserved bajtova. SRT brojači sami ne potvrđuju dekodiranje, zato postoje zasebne A/V provere.

| Kanal | Segmenti | Video | Audio | Bajtovi po izlazu | Zajedno, s |
|---|---:|---:|---:|---:|---:|
| ch01 | 306 | 15300 | 28761 | 693042072 | 610,153 |
| ch02 | 306 | 15300 | 28760 | 693044892 | 610,153 |
| ch03 | 306 | 15300 | 28760 | 692459836 | 610,153 |
| ch04 | 306 | 15300 | 28762 | 692502888 | 610,153 |
| ch05 | 306 | 15300 | 28762 | 692502512 | 610,153 |
| ch06 | 306 | 15300 | 28760 | 692457956 | 610,153 |
| ch07 | 306 | 15300 | 28759 | 692459272 | 610,153 |
| ch08 | 306 | 15300 | 28761 | 691930616 | 610,153 |
| ch09 | 306 | 15300 | 28760 | 691920840 | 610,153 |
| ch10 | 306 | 15300 | 28761 | 691918960 | 610,153 |

A/V provere imaju PASS na svih deset kanala. Zbog globalnog memorijskog kriterijuma zbirni status svakog kanala ostaje `NOT VERIFIED`. Nije bilo OOM događaja, swap-a testnih procesa ili neočekivanih restartova. Kontrolisano gašenje i dvostruko čišćenje su prošli. Postojeći gateway i MediaMTX bili su running/healthy pre, tokom i posle testa sa istim ID-jevima, PID-ovima i vremenima starta, bez restarta. Stara mreža je očuvana. Privremeni opt-in je opozvan, kontrolna suma kratkog markera je nepromenjena. Jednosatni test nije pokrenut.

## Dokazi i nastavak

[Rezultat](evidence/phase1a3.2/extended-result.json), [svi uzorci](evidence/phase1a3.2/metrics.jsonl.gz), [završni brojači](evidence/phase1a3.2/final-health.json), [izvori](evidence/phase1a3.2/sources.json) i [preflight](evidence/phase1a3.2/preflight.json) omogućavaju proveru. Iz verzionisanih uzoraka i rezultata uklonjeni su PID i vreme pokretanja procesa, a identiteti prethodnih servisa su zamenjeni stabilnim oznakama. Preflight je ograničen na resurse i odluku. [SHA-256](evidence/phase1a3.2/original.sha256) se odnosi na neizmenjene privatne originale. Za ponovni obračun iz korena bez Docker-a koristi sledeće.

```sh
PYTHONPATH=dev:dev/soak python3 -B - <<'PY'
import gzip, json
from stability import analyze, observation
from monitor import balance
path = 'docs/evidence/phase1a3.2/'
with gzip.open(path+'metrics.jsonl.gz', 'rt') as f:
    rows = [json.loads(line) for line in f]
for row in rows:
    for channel in row['channels'].values():
        balance(channel)
for channel in json.load(open(path+'final-health.json')).values():
    balance(channel, True)
points = [observation(row, rows[i-1] if i else None) for i,row in enumerate(rows)]
report = json.load(open(path+'extended-result.json'))
assert points == report['media_samples'] and analyze(points) == report['stability']
print(analyze(points))
PY
```

Sledeći korak je nezavisna provera osetljivosti krajnjih medijana na GC oscilacije iz sačuvanih podataka. Zadržati ovaj FAIL i postojeće limite. Za novo merenje potrebno je novo odobrenje i svež GO. Shared-server pilot ostaje blokiran.
