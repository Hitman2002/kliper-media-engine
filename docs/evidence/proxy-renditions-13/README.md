# PROXY-RENDITION-13 — zatvaranje N1, N4, N5 (kandidat c432846, lokalno, bez GitHub CI)

Sve je izvršeno lokalno. Nije bilo push-a, GitHub CI-ja, merge-a, deploymenta ni pristupa serveru. `derive()` i
MPEG-TS algoritam nisu menjani; N2, N3 i N6 iz PROXY-RENDITION-11 su očuvani (njihovi testovi prolaze).

## Šta je promenjeno (samo `proxy/renditions.py`, testovi, dokumentacija, `proxy-ci.yml`)

| Tačka | Rešenje |
|---|---|
| 1 N1 | Oznaka `.renditions.seq` se podiže **pre** zamene `.window` (korak transakcije, poništava se istim bajtovima). Nema više prozora „potvrđeno, a oznaka niža". Posle prekida: zapis == oznaka (potvrđeno), zapis == oznaka − 1 (nepouzdano: servira se, ali se epoha **nikad ne nastavlja**), manji (zastareo: odbijen). Oštećena oznaka povlači pogled. `_mark` posle potvrde je uklonjen, nema novih oznaka |
| 2 N5 | Eksplicitni URI epohe odgovara samo ako je epoha trenutna ili je bila trenutna (`.retired`/`.retiring`). Pre pomeranja `.view` stara epoha dobija `.retiring` (korak sa poništavanjem); oporavak ga pretvara u `.retired` ili uklanja. Nikad potvrđena epoha se uklanja prvim `reap`-om bez zadržavanja |
| 3 N4 | `_fsync_dir` više ne guta greške: `DurabilityError` (nije `OSError`). Pre zamene je obična greška i sve se poništava; posle zamene (`.window`, `.view`, namera povlačenja) ništa se ne poništava, pozivalac dobija grešku, a sledeći `reap`/`publish` ponovo potvrđuje trajnost (`RecoveryError` ako ne uspe) |
| 4 | `_valid_body` traži isti `MEDIA-SEQUENCE`, `DISCONTINUITY-SEQUENCE`, `TARGETDURATION`, `ENDLIST`, i na svakom mestu isti `EXTINF` i `DISCONTINUITY` u svim playlistama |
| 5 | Tri neefikasne kontrole popravljene: „wrong checksum" (menja `seq` u sadržaju), „another epoch's record" (zapis druge epohe sa ispravnom sumom), „different windows" (ime iz stvarnog prozora); svaki slučaj sada tvrdi da je evidencija zaista promenjena i da `_committed` više ne veruje u nju; dodat test imena koje je davno napustilo prozor |
| 6 | Dokumentacija: autoritativan je uspešan `serve(…, "master.m3u8")`, ne postojanje fajla |
| 7 | `proxy.test_renditions_commit` dodat u listu u `.github/workflows/proxy-ci.yml` (CI nije pokretan); test `test_the_ci_runs_this_module` to proverava |

Isto ostalo: pored toga ledger se proverava i pri `serve` i pri oporavku (nalaz iz `ledger_read.py`), uz keš provere po
(uređaj, inode, veličina, mtime, SHA-256); `_finish_withdrawal` sa nečitljivom namerom povlači epohu koja je trenutna.

## Dokazi

- `repro13.py` na c432846 (`repro-before-c432846.log`: 12 PROBLEM) i na ovom kandidatu (`repro-after.log`: 0): prekid oko potvrde + delimično vraćanje, nikad potvrđena epoha, prethodna epoha tokom zadržavanja, neuspeh `fsync`, vremenska konzistentnost, oštećena knjiga.
- `transitions13.py`: dijete se ubija pre/posle n-tog poziva 12 primitiva u 4 scenarija; posle prekida (bez oporavka), posle `reap` i posle vraćanja starog zapisa + `publish` proveravaju se I1–I4. Na c432846: 202 tačke, 134 problema (`transitions-before-c432846.log`, ispisano prvih 20, svi I3). Na ovom kandidatu: 210 tačaka, 8961 provera, 0 problema (`transitions-after.log`).
- `mutations.log`: 14 izvornih mutacija (jedna po mehanizmu), svaka obara bar jedan test; jedna je preživela dok test zastarelog zapisa nije pojačan (sada pada). Pokrenute su na 38 testova modula (pre dodavanja `test_a_record_one_below_its_mark_is_served_but_never_continued`).
- `after-tests.log`: 150 testova (proxy_proxy, v2, bench, renditions, integrity, release, epochs, live, commit) OK, 1 preskočen (`external legacy samples`, od ranije).
- `seeds-1-120.log`: nasumični nizovi 1–120.
