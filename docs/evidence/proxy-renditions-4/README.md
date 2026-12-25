# PROXY-RENDITION-4 · dokazi (pre i posle)

Polazna tačka: nezavisna revizija `7989b2f` (paket `PR47v3.zip`, SHA-256 OK). Reprodukcija je izvršena **pre** izmene njegovim skriptama (`rates.py`, `republish.py`, `ts.py`; `republish.py` bez slučaja `mixed`, jer njegov DVR fixture nije u paketu) nad kodom `7989b2f`, a zatim istim skriptama nad ispravljenim kodom.

- `before-7989b2f.log` · stanje pre ispravke
- `after.log` · stanje posle ispravke (iste skripte)

| Nalaz | Pre (`7989b2f`) | Posle |
|---|---|---|
| R2 kratki završeci 4,36 / 4,52 / 4,72 s | 4423128 / 4229499 / 4136000 (nezavisno: 4148945 / 4121134 / 4103987) | 4148945 / 4121134 / 4103987 |
| R2 4,88 s i tri originalna uzorka | tačno | tačno (svih sedam uzoraka i `AVERAGE-BANDWIDTH` poklapaju račun) |
| R3-A `missing-payload`: izvor bez paketa druge audio trake | `SegmentError`, ali master ostaje i 4 audio fajla zamenjena; `a0` 880/880/880 Hz, `a1` 440/880/880 Hz | `SegmentError`, ništa zamenjeno; `a0` 440 Hz, `a1` 880 Hz u sva tri segmenta |
| R3-A `low-limit`: `bandwidth=1` | `ValueError`, ali 6 audio fajlova zamenjeno | `ValueError`, nijedan fajl promenjen |
| R3-B nestanak `index.m3u8` | 0, ali master i svih 13 izvedenih fajlova ostaje | 0, master i celo izdanje nedostupni (generacije se brišu posle `grace`) |
| TS dva programa / ponovljeni audio PID / pogrešan PMT CRC | prihvaćeno, master objavljen | `SegmentError` (jedan program; jedinstveni PID-ovi; CRC-32 PAT i PMT) |
| Live donja granica (`live` slučaj) | 6000000 | 6000000 |

Trajni regresioni testovi: `proxy/test_renditions_release.py` (16 testova) uz `proxy/test_renditions.py` i `proxy/test_renditions_integrity.py`; 41 test ukupno. Na `7989b2f` svih 10 pokrenutih testova (R2, nepodržani ulazi, nestanak indeksa) pada, 15 neuspelih provera uključujući podtestove; R3-A testovi koriste novi API (`grace=`, `.view`) pa se tamo ne mogu pokrenuti.

Jedina izmena postojećeg testa: u `proxy/test_renditions_integrity.py` test odbijanja niskog `bandwidth` je prilagođen novom ponašanju (odbijena objava ne ostavlja ništa, umesto da je ostavljala već upisane fajlove); kriterijum (odbijanje vrednosti ispod vrha) je isti i dopunjen proverom da prihvaćeno izdanje ostaje neizmenjeno. R1 je očuvan: `docs/evidence/proxy-renditions-2/repro.py` daje isti rezultat (strogi `ffmpeg -xerror` 0 za `index`, `v`, `a0`, `a1`, `master` na 25, 59,94 i Half FPS, nula prekida brojača, originali netaknuti).
