# PROXY-RENDITION-15 — završetak prema nezavisnoj analizi (kandidat 3a661ea, lokalno, bez GitHub CI)

Sve je izvršeno lokalno: bez push-a, GitHub CI-ja, merge-a, deploymenta i pristupa serveru. `derive()` i MPEG-TS
algoritam, DVR i drugi moduli nisu menjani; N2, N3, N6 očuvani (njihovi testovi prolaze nepromenjeni).

Ulaz: paket `PR47-CHATGPT-PROBE-FIX` (patch, README, 5 probnih skripti). Patch je primenjen kao polazna tačka, pa
dopunjen i ispitan; probne skripte su u `reviewer-probes/` (bez izmena) i izvršavaju se na novom kodu.

## Šta je prihvaćeno iz probne korekcije i šta je dodato

| Tačka | Rešenje |
|---|---|
| 1 jedna validacija | Pisac pre potvrde proverava isti `_valid_body` kao čitalac (`SegmentError`, prethodno stanje ostaje); strogi redosled `ENDLIST`/`DISCONTINUITY`/`EXTINF` |
| 2 nepromenljivi URI, potpun prozor | Zapis važi samo uz oznaku == `seq` ili `seq`+1; prva epoha dobija oznaku 1 pre pomeranja `.view`; oporavak trajno podiže oznaku zbog novije knjige PRE `_prune`; potpunost prozora (`_window_complete`) u oporavku/objavi i pri `serve` playlisti (master samo za zapis neizvesne potvrde) |
| 3 retention, redosled, greške | `.retired` uvek od stvarnog povlačenja (nikad od starije najave, posle prekida od oporavka), `.view` se uklanja tek posle `_retire`; oznaka koja ne može da se pročita/razume je `RecoveryError`, epoha se ne briše; greška `rmtree` se prijavljuje |
| 4 trajnost (dodato) | `.retiring` trajan pre pomeranja `.view`; `.retired` trajan pre uklanjanja najave i uklanjanje trajno; direktoriji staged epohe i `v/aN` trajni pre potvrde (korak pre potvrde: obična `OSError`, sve se poništava) |
| 5 tri pada | v. dole |
| 6 izvršenje | v. dole |

## Tri testa koja su padala (odluka, ne slabljenje)

1. `Closure.test_an_epoch_is_not_continued…` (slučaj „pre `_mark`"): ostatak više knjige se ne razlikuje od koherentno vraćenog starog stanja, pa je odluka: nova epoha (jednokratna promena URI-ja), nastavlja se samo potvrđeno izvršena potvrda. Očekivanje promenjeno `True` → `False`, uz obrazloženje u testu.
2. `RecordIntegrity.test_a_record_one_below_its_mark…`: test je pravio nemoguće stanje (stari zapis vraćen posle brisanja njegovih segmenata). Zamenjen poštenim: proces ubijen pre `_commit` (zapis ispod oznake, prozor ceo → služi se, ne nastavlja) i novim `test_an_old_record_whose_segments_are_gone_is_not_served` (nepotpun prozor se odbija).
3. `Withdrawal.test_the_retention_of_a_withdrawn_epoch_counts_from_the_recorded_withdrawal`: retention se računa od upisa `.retired` (oporavak ili povlačenje), ne od zapisanog vremena namere; nikad kraće od `grace`. Test sada to tvrdi (0/29 s ostaje, 31 s uklonjeno); negativno vreme namere je nečitljiva namera.

## Dokazi

- `reviewer-probes/reviewer-before-3a661ea.log`: 1/18 na 3a661ea; `after-check_state.log`: 18/18; `after-coherent_restore.log`: URI se ne menja (pre: menja). `after-semantic.log`, `after-retain.log`: ponašanje kao u prototipu. `verify.py` pada na novom kodu zbog sopstvene pretpostavke (čita master posle vraćanja, a pogled je tada povučen); pokrivaju ga `IndependentFindings.test_an_older_record_put_back…` i `transitions-after.log`.
- `repro13-after.log`: 0 PROBLEM. `transitions-after.log`: 284 tačke prekida (13 primitiva, 4 scenarija), 12167 provera, 0 problema.
- `mutations.log`: 15 izvornih mutacija, svaka obara bar jedan test (tri su prvo preživele: trajnost direktorija i `rmtree` greške; dodati testovi ih sada obaraju).
- Novi testovi: `IndependentFindings` (12), `RecordIntegrity.test_an_old_record_whose_segments_are_gone…`, `Withdrawal.test_an_intent_with_a_negative_time…`.

## Granica garancije

Potpuno koherentno vraćanje svih trajnih metapodataka (zapis, knjiga, oznaka i svaki trag novije knjige) ne može se
otkriti bez spoljnog monotoničkog svedoka; to je van modela kvara (prekid, delimičan upis, greška U/I). Stvarni
nestanak struje nije ispitan (samo ubijeni procesi i ubrizgane greške).
