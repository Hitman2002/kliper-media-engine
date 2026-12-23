# ADAPTER-1 · faza F1 — trajni dnevnik feed događaja

Implementacija prihvaćenog dizajna [`adapter1-corrected-design.md`](adapter1-corrected-design.md) (SHA `dcbdd78835ba586badf10eb14c3aab677bb8f953`, odeljci 10–16 su normativni). Dizajn i dokazi iz kojih je izveden su u ovoj grani **bajt-za-bajt isti** kao na `dcbdd78` (provereno poređenjem git objekata): [`adapter1-corrected-design.md`](adapter1-corrected-design.md), [`adapter1-nonblocking-feed.md`](adapter1-nonblocking-feed.md) (odeljci 3, 4, 11, 20 zamenjeni), [`evidence/adapter1/`](evidence/adapter1/). Ovaj dokument kaže **šta je u F1 urađeno, šta je merenjem dokazano, gde se implementacija razlikuje od teksta dizajna i šta F1 ne zatvara**.

**F1 nije potpuno zatvaranje ADAPTER-1.** Uklanja blokiranje recordera evidencijom feed događaja. Deljena SQLite brava Original kataloga i dalje zaustavlja recorderove **sopstvene** upise (zatvaranje segmenta, stanje sesije) dok F2 ne razdvoji kataloge. Produkcioni adapter, F2 i F3 **nisu** odobreni i nisu započeti.

## 1. Šta je isporučeno

| Deo | Fajl | Sadržaj |
|---|---|---|
| Dnevnik | [`dvr/feed_journal.py`](../dvr/feed_journal.py) | `JournalWriter` (jedna nit pisca, `flock`, `O_APPEND`, bez SQLite-a), čitalac `read_journal`, čista funkcija `evidence()` |
| Protokol | [`dvr/segmenter.py`](../dvr/segmenter.py) | start A1 (S1–S7, kapija), kraj A2 (E1–E5), `feed_finish`, `release_feed`; `_feed_event` je sada `note()` u memoriju |
| Katalog | [`dvr/catalog.py`](../dvr/catalog.py) | kolone `feed_expected`, `feed_token`, `feed_journal`, `feed_closed`, `feed_final_crc` (migracija bez backfill-a; `NULL` = stara sesija) |
| API | [`dvr/api.py`](../dvr/api.py) | tri nezavisna dodata polja: `original_media`, `proxy_media`, `proxy_loss_evidence` |
| Recorder | [`dvr/recorder.py`](../dvr/recorder.py) | oslobađanje dnevnika pri zameni pisca i gašenju (bez E5); `feed_wait()` za testove i pokretanje |
| Podešavanje | [`dvr/settings.py`](../dvr/settings.py) | `feed_close_seconds` (jedan rok `D`, podrazumevano 2 s) |
| Test oprema | [`dvr/failpoint.py`](../dvr/failpoint.py) | `KLIPER_FAILPOINT=<ime>` šalje procesu pravi `SIGKILL` na trajnom koraku |

Stara tabela `proxy_feed_events` se **više ne piše**. Čita se samo za sesije pre F1 (arhiva i `generations` pogled spajaju stare redove i dnevnik).

### Format

64 B zaglavlje (magija, verzija, heš `session_id`, token 16 B, `created_us`, CRC) i zapisi od 48 B povezani CRC-32 lancem: `OPEN`, `RANGE`, `ENVELOPE`, `FLAG`, `CLOSED`. Polja `RANGE`: timeline, kind, reason, `from_pts`, `to_pts`, broj događaja, `at_us`. Ograničenja: red 1024 zapisa, aktivna grupa pisca 1024, tabela envelope-a 256 timeline-ova, fajl ≤ 256 KiB (240 KiB podaci + 16 KiB rezerva za kontrolne zapise).

## 2. Protokol (kratko)

- **Start (A1):** S1 token i ime `feed-<token>.journal`; S2–S4 pisac niti: `O_EXCL` kreiranje, zaglavlje + `OPEN`, `fdatasync`, `fsync` direktorijuma; S5 `open_durable`; S6 recorder u malom commit-u upisuje `feed_expected=1, feed_token, feed_journal`; S7 kapija se otvara tek tada, posmatrač se vezuje na sledećem keyframe-u. Dok kapija nije otvorena posmatraču se **ništa** ne nudi (ni epoha ni blokovi), a Original se snima normalno.
- **Kraj (A2):** `flush_tap()` i kontrolisano odvajanje posmatrača (`_end_epoch`) pre E1; E1 zatvaranje prijema (`rejected_after_close`); E2 pisac upisuje preostalo van mutex-a; E3 `CLOSED` + `fdatasync` samo ako nema bitova, envelope-a ni odbijenih; E4 čekanje najviše do roka `D` na uslovnoj promenljivoj; E5 `feed_closed=1, feed_final_crc` u transakciji završetka sesije, **samo** ako je `CLOSED` trajan i nije istekao rok. Istek roka je konačan: pisac posle toga ne piše `CLOSED`, a ako ga je već počeo, kasniji `closed_durable` ne pokreće E5.
- **Čitalac** (`evidence()`), korak po korak: oznaka i token; CRC lanac (`torn_tail`); bilo koji bit ili envelope (`shutdown_timeout`, `overflow`, `persist_failed`, …); nema `CLOSED` (`restart`); `CLOSED` bez `feed_closed` (`close_unconfirmed`); neslaganje CRC-a ili bajtovi posle `CLOSED` (`late_write`); inače `complete`. Čitalac ništa ne piše. Moguć je lažno negativan ishod, lažno pozitivan nije.

## 3. Odstupanja od teksta dizajna (i zašto)

| # | Dizajn | F1 | Posledica |
|---|---|---|---|
| C1 | S6 u transakciji zatvaranja segmenta | S6 je **mali sopstveni commit** recordera čim je `open_durable` (uslovno `UPDATE … WHERE feed_expected=0`) | feed ne kasni do kraja segmenta (do 2–10 s); to je **jedan** upis po sesiji na recorder niti, pod istom deljenom bravom kao svaki drugi upis recordera (F2 ga ne menja, ali ga ne pogoršava). Nikad ne čeka na disk dnevnika |
| C2 | A2.9: `feed_closed=1` + bit | pri bitu, envelope-u ili odbijenom događaju `CLOSED` se **ne piše** | strože, isti ishod čitaoca (`unverified: overflow`); ne postoji put do `complete` |
| C3 | — | pisac drži najnoviji, još rastući opseg do 1 s u memoriji (spajanje) | pad procesa gubi najviše ~1 s nezapisanih događaja; čitalac tada daje `restart`, dakle `unverified` |
| C4 | — | sesija sa već upisanom oznakom (`feed_expected=1`) ne dobija novi feed posle restarta recordera | evidencija ostaje `unverified`; stare sesije (`NULL`) nikad ne dobijaju feed |
| C5 | — | `Channel.shutdown()` i zamena pisca zatvaraju dnevnik **bez** E5 | čitalac daje `close_unconfirmed`; samo `finalize()` sme da potvrdi |
| C6 | — | `JournalWriter` greška bilo koje vrste (ne samo `OSError`) → `PERSIST_FAILED` | niti jedna greška ne izlazi na recorder nit |
| C7 | tabela envelope-a 12 KiB | 7 KiB u `array` nizovima (28 B po timeline-u) | ukupno 109,3 KiB izmereno (granica 128 KiB) |

### Odstupanja C1 i C2 detaljno (traže izričitu odluku recenzenta)

**C1 — S6 kao sopstveni mali commit.** Dizajn: oznaka (`feed_expected=1`, token, ime) se upisuje u transakciji zatvaranja segmenta. F1: čim pisac prijavi `open_durable`, recorder nit u sopstvenoj kratkoj transakciji radi `UPDATE sessions … WHERE id=? AND feed_expected=0` (tačno jedan red, inače se feed odbija). Razlog: segment traje 2–10 s, pa bi feed počinjao tek posle prvog zatvaranja, a Proxy generacija bi ostala bez početka. Cena: **jedan** dodatni upis recordera po sesiji pod istom deljenom bravom kao zatvaranje segmenta; ne čeka na disk dnevnika (`open_durable` je već trajan) i nikad se ne ponavlja po događaju. Sigurnost je ista: kapija (S7) se otvara tek posle vraćenog commit-a, pad između S5 i S6 daje `not_applicable`, posle S6 `unverified: restart` (A1.5, A1.6). Ako recenzent zahteva dizajnersko ponašanje, promena je lokalna (`SessionWriter.feed_advance`) i kasni početak feed-a do prvog zatvaranja segmenta.

**C2 — `CLOSED` se ne piše uz bit, envelope ili odbijen događaj.** Dizajn (A2.9): uredno zatvaranje sa bitom daje `feed_closed=1` + bit. F1: kad postoji `OVERFLOW`, `SHUTDOWN_TIMEOUT`, `PERSIST_FAILED`, envelope ili `rejected_after_close`, E3 ne upisuje `CLOSED`, pa E5 nema šta da potvrdi (`feed_closed` ostaje 0). Ishod čitaoca je isti (`unverified`, razlog `overflow` i `restart`), nikad `complete`. Razlika: sa dizajnerskim ponašanjem razlog bi bio samo `overflow`; ovde se uz njega vidi i `restart`. Strože je i jednostavnije za dokaz (I3, I6). Obe izmene povećavaju samo broj lažno negativnih ishoda, nikad lažno pozitivnih.

Ostala odstupanja (C3–C7) su operativne prirode i opisana su u tabeli iznad.

## 4. Kriterijumi iz odeljka 8 usklađeni sa odeljcima 10/11

| # | Kriterijum | Ishod | Dokaz |
|---|---|---|---|
| 1 | bez pisca u Originalu | **delimično, po dizajnu F1:** nit dnevnika nema SQLite (modul ne sadrži `sqlite`), `proxy_feed_events` se ne piše (autorizator ne vidi `INSERT`). Odvojen `original.sqlite3` je F2 | `NoSqliteInTheFeedPathTest` |
| 2 | izolacija pod bravom 0 / 350 ms / 3 s / 7 s | razlika `record()` naspram kontrole bez odbijanja ≤ **7,1 ms** (po apsolutnoj vrednosti) (granica 20 ms; test koristi 50 ms zbog 8 niti na jednom GIL-u); isti broj segmenata; nijedan opseg ne nestaje | [`lock_record_gap_vs_control.json`](evidence/adapter1-f1/lock_record_gap_vs_control.json) |
| 3 | brava nije garancija (30 s > `busy_timeout`) | put događaja 0,054 ms maks. pod bravom od 30 s; stara sinhrona verzija 5005 ms (istek `busy_timeout`) i gubi događaj | [`lock_feed_event_path.json`](evidence/adapter1-f1/lock_feed_event_path.json) |
| 4 | memorija i opseg | ≤ **111 936 B** po sesiji (granica 131 072); 202 048 događaja kroz pun red, punu aktivnu grupu i envelope-e → 2047 tačnih zapisa + 7 envelope-a (jedan po timeline-u), dnevnik 98 752 B; nijedan opseg nije spojen preko timeline-a | `memory.json`, `maximum_load.json` |
| 5 | trajno `OPEN` pre događaja | pad pre S6 → `not_applicable`, ništa nuđeno; pad posle S6 → `unverified: restart` | A1.1–A1.7 |
| 6 | `CLOSED` posle poslednjeg `fdatasync` | `e3.closed_half` daje stvaran krnji rep (`torn_tail`) | A2.2 |
| 7 | monotonija | svih 64 permutacija `RANGE/FLAG/ENVELOPE/CLOSED` (do 4 elementa) i 24 redosleda sa lošim potvrdama: `complete` samo kad je `CLOSED` poslednji i nema bita | `MonotonyTest` |
| 8 | shutdown | `close(0.4)` vraća za 0,35–1,0 s, `abandoned`, nikad potvrda | `WriterNeverBlocksTest`, A2.6, A2.7 |
| 9 | greške diska | stvaran `ENOSPC` (`unshare -Urm` + `tmpfs`): `broken`, `PERSIST_FAILED`, `unverified [torn_tail, restart]`, bez izuzetka | A2.10, `enospc.json` |
| 10 | nezavisna API polja | original bez dokaza i dokaz bez originala | `IndependentFactsTest` |
| 11 | Contract v2.0, vreme, bajtovi | segmenti bajt-za-bajt isti sa 4 vrste feed-a (nema, zdrav, odbija, blokiran disk dnevnika); `proxy.dvr_loss_probe` OK; postojeća polja API-ja isti skup imena i vrednosti (dodata tačno 3) | `OriginalIsUntouchedTest`, `test_existing_api_fields_keep_name_type_and_value` |
| 12 | A1/A2 i I1–I8 | svih 20 scenarija i svih 8 invarijanti | odeljak 5, `InvariantsTest` |
| 13 | rezerva i memorija | fajl 245 824 B pri 336 KB zapisa (granica 262 144), rezerva očuvana | `journal_size.json` |

## 5. Scenariji pada procesa (stvaran `SIGKILL` u podprocesu)

`KLIPER_FAILPOINT` ubija dete signalom 9 na navedenom koraku; roditelj čita katalog i dnevnik. Svaki red je test u `A1CrashTest` / `A2CrashTest` ([`test_feed_journal.py`](../dvr/tests/test_feed_journal.py)).

| Scenarij | Tačka | Izmereno stanje čitaoca |
|---|---|---|
| A1.1 | `s1.token` | `not_applicable`, bez fajla, 0 ponuđenih poziva |
| A1.2 | `s2.created`, `s2.header_written` | `not_applicable`; fajl postoji, **nije usvojen** |
| A1.3 | `s3.file_synced` | `not_applicable` |
| A1.4 | `s4.dir_synced` | `not_applicable`; valjan dnevnik bez oznake se ne prihvata |
| A1.5 | `s6.before_mark` / `s6.mark_committed` | `not_applicable` / `unverified: restart`; 0 ponuđenih |
| A1.6 | `s6.mark_committed` (kapija zatvorena) | `unverified: restart`, 0 ponuđenih |
| A1.7 | `w.batch_durable` (sredina feed-a) | `unverified: restart`, ponuđeno > 0, trajni opsezi vidljivi |
| A1.8 | dnevnik obrisan | `unverified: journal_missing` |
| A1.9 | dnevnik druge sesije pod našim imenom | `unverified: token_mismatch` |
| A1.10 | `feed_expected=NULL` | `unverified: legacy` |
| A2.1 | `e1.intake_closed`, `e3.before_closed_write` | `unverified: restart` |
| A2.2 | `e3.closed_half` | `unverified: torn_tail` |
| A2.3 | `e3.closed_written`, `e3.closed_durable` | `unverified: close_unconfirmed`, `feed_closed=0` |
| A2.4 | `e5.before_commit` / `e5.committed` | `close_unconfirmed` / **`complete`** |
| A2.5 | bez pada | **`complete`**, `feed_closed=1` |
| A2.6 | rok istekao, kasniji `CLOSED` trajan, pad | `unverified: close_unconfirmed`, `feed_closed=0` |
| A2.7 | rok istekao sa nezapisanim opsezima | `unverified: shutdown_timeout`, bez `CLOSED` |
| A2.8 | bajtovi posle `CLOSED` | `unverified: late_write` |
| A2.9 | `OVERFLOW` pa uredno zatvaranje | `unverified: overflow` |
| A2.10 | stvaran `ENOSPC` | `unverified: torn_tail, restart`, `PERSIST_FAILED` u memoriji |

Skup scenarija: [`evidence/adapter1-f1/crash_scenarios.json`](evidence/adapter1-f1/crash_scenarios.json).

## 6. Merenja

Izvršena na razvojnoj mašini (ext4, Python 3.12), ne na radnom serveru. Brojevi su iz [`evidence/adapter1-f1/`](evidence/adapter1-f1/).

| Veličina | Vrednost |
|---|---|
| Memorija dnevnika po sesiji, pun red + 256 envelope-a (`tracemalloc`) | 111 936 B (limit 131 072) |
| Isto, 202 048 događaja kroz pun red i punu aktivnu grupu | vrh 54 754 B u `feed_journal.py` |
| `note()` pri punom redu | 10,1 µs po pozivu |
| `note()` dok je `fdatasync` blokiran | maks. 0,18 ms u 20 000 poziva; mutex slobodan (pri ranijim pokretanjima do 3 ms, raspoređivanje niti) |
| `_feed_event`, brava 0,35 / 3 / 7 / 30 s | maks. 0,056 / 0,053 / 0,073 / 0,054 ms (stara sinhrona verzija: 434 / 3047 / 5005 / 5005 ms) |
| `record()` maks., bez brave, odbijanje vs kontrola | 40,9 vs 39,4 ms (+1,5 ms; zatvaranje segmenta sa `fsync` Originala) |
| `record()` maks., brava 0,35 s | 467,9 vs 466,1 ms (+1,8 ms) |
| `record()` maks., brava 3 s | 3070,6 vs 3074,9 ms (−4,3 ms) |
| `record()` maks., brava 7 s | 7101,1 vs 7094,0 ms (+7,1 ms); **oba** gube po jedan segment (2 umesto 3; deljena brava, F2) |
| `record()` p50 / p99 / maks. sa odbijanjem, bez brave | 0,19 / 23,1 / 23,8 ms (p99 je zatvaranje segmenta, ne dnevnik) |
| Disk dnevnika, 6 s odbijanja | 208 B, 3 `fdatasync` u 3 grupe |

Dve stvari su namerno **odvojene**: (a) put feed događaja je od brave nezavisan (µs); (b) kad drugi pisac drži bravu preko zatvaranja segmenta, recorder čeka na **sopstveni** commit, jednako sa zdravim posmatračem i sa posmatračem koji odbija. Prilikom 7 s (preko `busy_timeout` 5 s) Original gubi segment i bez ikakvog feed događaja; to je ostatak ADAPTER-1 za F2 i **nije** posledica dnevnika.

## 7. Testovi

DVR skup: **247 testova** (175 ranije + 72 novih u `test_feed_journal.py` i `test_feed_locks.py`), svi prolaze ([log](evidence/adapter1-f1/dvr-tests.log)). Tri ranija testa u `test_reliability.py` čitaju evidenciju iz dnevnika umesto iz tabele; `Player.play` čeka kapiju (`feed_wait`) da bi testovi bili determinističke, produkcija ne čeka nikad.

### Ispravke posle prvog CI-ja (SHA `fbc353c`)

1. **ENOSPC test u GitHub CI.** Na `ubuntu-24.04` kernel zabranjuje neprivilegovane user namespace-ove (`unshare: write failed /proc/self/uid_map`). `A2.10` sada bira izolaciju redom: `unshare -Urm` (razvojna mašina), pa `sudo -n unshare -m` (runner; **samo** privatni mount namespace u kome se montira `tmpfs`, ništa globalno). Stvaran `ENOSPC` je sačuvan; nema mock zamene. Ako nijedan način nije dostupan, test je **preskočen i zabeležen u `NOT_RUN`**, nikad uspešan. `ScenarioTable` pod `CI=true` pada ako makar jedan od 20 scenarija nije reprodukovan; lokalno ga preskače sa spiskom šta fali. Korišćeni način se upisuje u `evidence/adapter1-f1/enospc.json` (`isolation`). Raniji `test_really_full_disk_keeps_the_session_and_recovers` (`test_dvr.py`) i dalje preskače bez user namespace-a; to je ranije ponašanje i nije menjano.
2. **Tri gateway `test_dvr_sink` testa, uzrok.** Lokalno su padala jer je podrazumevana slika `kliper-gateway:phase1a1-test` stara (napravljena 2026-12-14), pre `gateway/dvr_sink.c` (2026-12-17); gejtvej iz stare slike ne podržava DVR sink pa `health.json` nikad ne dostiže očekivano stanje (`gateway did not reach the expected state`). CI uvek gradi sliku iz grane. Ponovljeno u izolovanom okruženju sa **novim, našim tagovima** (`kliper-gateway:f1-ci-check`, `kliper-gateway:f1-asan-check`, izgrađeni iz `gateway/` ove grane, lokalni Docker, bez dodira tuđih resursa): oba (običan i ASan/UBSan) **4/4 prolaze** ([log](evidence/adapter1-f1/gateway-dvr-sink.log)). Nijedan gateway fajl nije menjan u ovom PR-u.

Nije izvršeno: GPU, VM, ISO, staging, radni server, produkcioni adapter.

## 7a. Potrošači novih API polja

Nova polja su dodata na `GET /api/v1/sessions`, `/{id}` i `active_session` (`view()`); nijedno postojeće polje ne menja ime, tip ni vrednost (test na tačan skup imena). Odgovori sesije nemaju `response_model`, pa se `docs/dvr-openapi.json` ne menja.

| Potrošač | Nalaz u ovoj bazi | Ishod |
|---|---|---|
| Admin frontend (`frontend/`) | koristi isključivo mock sloj (`src/api/mock/*`) i sopstvene tipove; nema HTTP poziva ka DVR API-ju ni parsiranja `/api/v1/sessions` | nema dodira; **nije moguća regresija u ovoj bazi** |
| Channel Manager (`control_plane/`) | nema nijedne reference na DVR HTTP API; njegovi `extra="forbid"` modeli opisuju sopstveni API, ne DVR odgovore | nema dodira |
| Clipper backend | **nije u ovom repozitorijumu**; postoji samo ugovor (`dvr-proxy-contract.md`) | **tolerancija ne može da se potvrdi odavde**; mora je potvrditi vlasnik Clipper-a pre uključivanja novih polja u njegov tok |
| `dev/dvr_lab.py`, DVR testovi | čitaju pojedinačna polja po imenu | prolaze (247/247) |

Dodatna mera: polja su aditivna i zlatno poređenje starih polja je test (`test_existing_api_fields_keep_name_type_and_value`). Preporuka recenzentu: PR ostaje draft dok vlasnik Clipper-a ne potvrdi da ignoriše nepoznata polja.

## 8. Šta F1 ne zatvara

- Deljeni SQLite pisac (F2): `ProxyStore` i Original dele fajl; brava zaustavlja recorderove sopstvene upise.
- Kvota i `used_bytes()` (F2), retencija i zakup eksporta (F3).
- **Tolerancija Clipper-a na nova API polja nije potvrđena** (nije u repozitorijumu); Admin frontend i Channel Manager nemaju dodira sa DVR API-jem (odeljak 7a).
- Produkcioni adapter: uslovi (usklađivanje `end_digest` za stare redove, deljeni budžet memorije, završni Proxy ugovor) ostaju.

## 9. F1.1 — ispravke posle nezavisne revizije (B-1…B-4)

Cilj: zatvoriti nalaze revizije PR #26 na `3962b45`. Ovo **nije** potpuno zatvaranje ADAPTER-1: deljena SQLite brava ostaje predmet F2.

| Nalaz | Ispravka | Dokaz |
|---|---|---|
| B-1 zakasnela potvrda | `closed_at` je monotoni trenutak kada je **pisac** video da se `fdatasync` CLOSED-a vratio; `close()` i `confirm()` traže `closed_at <= deadline`. Trenutak buđenja recordera više ne utiče. | `DeadlineTest` (D=50 ms, pauza 10 ms, sync 104 ms, nastavak 190 ms): `feed_closed=0`, posle ponovnog otvaranja baze i dnevnika `unverified/close_unconfirmed` |
| B-2 trka confirm/E5 | **Korektivni upis je uklonjen** (nema `release`/`linger`/povlačenja). Konačna odluka je ograda bez kasnijeg upisa, vidi §10. | `FinalBoundaryTest`, `test_B2_crash_right_after_e5_with_a_late_event` (SIGKILL na `e5.committed`) |
| B-3 memorija | zapisi se pečate **na mestu** u grupnom baferu i pišu iz `memoryview`; nema `out`, `bytes(out)`, `spilled` liste ni isečaka; višak ide u envelope u `_take`. Limit 131 072 B nepromenjen. | od konstrukcije do kraja pisca (blokiran upis, 100 000 događaja, 300 timeline-ova): **123 426 B** (pre: 252 666 B) — `memory_f11.txt`, `MemoryTest` |
| B-4 / C1 | **C1 je povučen.** S6 ponovo ide u transakciju zatvaranja segmenta (`close_segment`); kapija S7 se otvara tek posle tog commit-a. `feed_advance(wait>0)` (sopstveni commit) postoji samo za start-up i testove. Feed počinje na prvom ključnom kadru posle prvog zatvorenog segmenta (po dizajnu, odeljak 10). | `MarkInSegmentTransactionTest`: razlika `record()` prema kontroli < 20 ms pod bravom 350 ms i 3 s; kapija zatvorena do commit-a |
| 1 nepoznati bitovi | svaki nepoznat FLAG bit → `unverified` (`unknown_flag`) | `FlagTest` (0x10, 0x80, poznati) |
| 2 `feed_events[].at` | envelope čuva stvarno vreme prvog spojenog događaja; `api.py` vraćen na `utc_text(at_us)` (nema `null`) | `test_envelope_keeps_a_real_timestamp` |
| 3 fsync roditelja | S4 sada sinhronizuje i direktorijum sesije (roditelj) | kod `_create` |
| 4 Clipper | i dalje **neproverena** tolerancija na nova polja | — |

Napomena o ponašanju: posledica B-4 je da feed i Proxy epoha počinju najkasnije na prvom ključnom kadru posle prvog segmenta (2–10 s), a ne odmah. Testovi koji traže feed od prvog kadra koriste `feed_wait()` (start-up put).


## 10. B-2: konačna ograda prijema (dopuna dizajna za odobrenje)

Verzija F1.1 iz §9 imala je korektivni upis (flag iza CLOSED-a) i zato prozor pada procesa. Ta mogućnost je **uklonjena**. Nova garancija: potvrda `feed_closed=1` nastaje samo ako su, **u jednom atomskom koraku pod `cv` bravom** (čista memorija, bez I/O, bez recorder mutex-a), istovremeno tačni uslovi: CLOSED trajan i pre roka, `rejected_after_close==0`, `inflight==0`, nije napušten ni pokvaren. Taj korak (`confirm(seal=True)`) se izvršava **unutar E5 transakcije**, posle dobijene SQLite brave i neposredno pre COMMIT-a, i postavlja `sealed`.

Ograđivanje redom:
1. **Producenti u letu.** Lanac `observer callback -> note` na recorder niti ulazi sa `enter()` i izlazi sa `leave()` (`SessionWriter._observe`). E1 zatvara prijem; pisac ne piše CLOSED dok je `inflight>0`, a rok E4 važi i za to čekanje. Ako je producent zaglavljen duže od roka, `abandoned`: bez CLOSED, bez E5.
2. **Događaj posle E1, pre pečata:** `rejected_after_close>0` -> CLOSED se ne piše, ili `confirm` odbija -> E5 se ne izvršava (`close_unconfirmed`).
3. **Poziv posle pečata:** nijedan proizvođač više ne postoji (zaustavljeni su u 1.), pa to nije događaj sesije; broji se kao `stale_after_seal`, ne menja evidenciju, i ništa ga ne može naknadno „ispraviti“. Poredak je ograda -> COMMIT, nikad obrnuto.

Ostaje samo ono što je logički neizbežno: događaj koji nije proizvod ove sesije, a stigne posle odluke, ne može se razlikovati od događaja posle kraja sesije. Proizvođači događaja su isključivo nit recordera (isti poziv koji izvršava `finalize`), pa redosled je programski.

Ovo je pojašnjenje A2 koraka E5 (dodata je klasifikacija poziva posle pečata i praćenje producenata u letu), pa tražim odobrenje dopune pre nego što se F1.1 prihvati.


## 11. F1.2 — konkurentni callback i memorijski limit

**B-2 (konkurentni callback).** Uzrok: `_feed_event` je proveravao `feed_phase == "active"`, a nit završetka ga je već postavila na `closed`; rezultat callback-a koji je počeo pre E1 (`enter()`) pa vratio `False` posle E1 bio je tiho odbačen, i `SIGKILL` posle E5 ostavljao je `complete` bez opsega. Ispravka (bez korektivnih upisa, bez držanja recorder mutex-a tokom I/O):
- `_observe` pre poziva beleži opseg (`timeline, low, high`) i prosleđuje ga uz `admitted=True`; `_feed_event` ne proverava fazu za primljenog producenta.
- `note(..., admitted=True)` prihvata događaj posle E1 dok je `inflight>0` (producent je ušao pre ograde); pisac ne završava (ni CLOSED ni E5) dok `inflight>0`, pa događaj uvek stigne u red pre završnog pražnjenja. Tek posle `leave()` važi stara ograda i `stale_after_seal`.
- Dokaz: `test_B2_concurrent_callback_result_survives_sigkill_after_e5` (pravi `flush_tap()` na niti A u `data()` pre E1, završetak na drugoj niti, `False` posle E1, `SIGKILL` na `e5.committed`). Pre: `complete`, `ranges=[]`. Posle: opseg `offer_refused` prisutan.

**B-3 (memorija).** Uzrok: `sorted(range(n), key=...)` u `_finish` (lista + celobrojni ključevi van keša malih brojeva). Zamena: `_env_order()` — redom bira najmanji sledeći timeline skeniranjem (≤256×256 poređenja, jednom, na niti pisca), bez kopije i ključeva; redosled zapisa je isti (rastući timeline). Metodologija nepromenjena (od pre konstruktora do `thread.join()`, 100 000 događaja, blokiran upis, završna serijalizacija).

| slučaj (vrh, B) | pre (0813de3) | posle |
|---|---|---|
| timeline 0..299 | 123 450 | 118 953 |
| 256 timeline-ova > keša | 129 583 | 118 366 |
| 300 timeline-ova > keša | 129 539 | 118 330 |
| pun dnevnik, 0..299 | 121 975 | 118 406 |
| pun dnevnik, > keša | 129 551 | 118 390 |

Tri ponavljanja, maksimum posle: **118 953 B** (limit 131 072; rezerva ≥ 12 KB). Dokazi: `memory_matrix_before_F12.txt`, `memory_matrix_after_F12.txt`, `MemoryMatrixTest` (rezerva 125 000 B).

## 12. F1.3 — pokriće celog odbijenog bloka

**Uzrok.** `flush_tap()` je resetovao `tap`/`tap_from` pre isporuke, pa je `_span()` pri odbijanju davao tačku `[unit, unit]` (u reprodukciji samo PTS 1 080 000 od 18 vrednosti), a neisporučeni chunk-ovi posle greške nisu imali traga.

**Ispravka** (`dvr/segmenter.py`): `flush_tap()` fiksira `(timeline, tap_from, unit)` **pre** resetovanja i prosleđuje ga svakom `_observe` pozivu. Odbijanje (`False`), izuzetak i neisporučen ostatak (observer uklonjen drugom niti) beleže ceo opseg bloka (više odbijenih chunk-ova se spaja u jedan opseg). Guard `enter()`/`leave()` obuhvata ceo flush. `_feed_event` više ne odbacuje tiho gubitak posle zatvaranja faze: faze `off/opening/refused` (ništa nije nuđeno) se preskaču, a `closed` ide u dnevnik, gde ga broji `rejected_after_close`/`stale` i ne može dati `complete` bez dokaza.

**Dokaz** (pravi `SIGKILL` na `e5.committed`, blok PTS 1 018 800 … 1 080 000 = 18 vrednosti, 3 chunk-a): `test_B2_whole_refused_block_is_covered_after_sigkill_at_e5` (serijski: odbijanje, izuzetak, odbijanje od drugog chunk-a) i `test_B2_concurrent_callback_result_survives_sigkill_after_e5` (konkurentno) proveravaju da **svaka** od 18 vrednosti leži u zabeleženom opsegu. Pre: jedan opseg 1 080 000–1 080 000 (`f13_before.txt`). Posle: svi prolaze. Memorijski limit i lifecycle zaštite su netaknuti (`MemoryMatrixTest`, 259/259).

**Vremenska trka `test_a_stalled_proxy_store_never_blocks_the_original`.** Posle `gate.set()` test je čekao `queued == 0`, ali `queued` ne broji upravo upisivani par (`active`), pa je petlja mogla da izađe pre poslednjeg ack-a. Ispravka čeka `queued==0 and not writing and acknowledged==3`; asercije (3 primljena, 6 odbijenih, `[0,1,2]`, `queue_overflow`, `recording`) su nepromenjene. 8/8 uzastopnih pokretanja prolaze.

## 13. F1.4 — PTS pokriće odbijenog bloka sa B-kadrovima

**Uzrok.** F1.3 je za opseg bloka uzimao `[PTS prve jedinice, PTS poslednje jedinice]` **u redosledu dekodiranja**. Kod B-kadrova to nije `[min, max]`: poslednja jedinica bloka može imati niži PTS od najvišeg (nezavisna revizija: blok 12.972 B, 16 PTS vrednosti, min 158.400, max 219.600, poslednji u redosledu dekodiranja 212.400, zabeleženo 158.400–212.400 uz `complete`).

**Ispravka** (`dvr/segmenter.py`, `dvr/feed_journal.py`):
- Pokriće bafera su **četiri broja**: `tap_from` (najniži PTS), `tap_high` (najviši PTS), `tap_exact` i `unit_known`. Nema liste PTS vrednosti, pa memorija ne zavisi od dužine bloka. Svaka pristupna jedinica koja uđe u bafer (`_video_unit`) širi `[min, max]`; prva jedinica bafera (i jedinica kojoj pripadaju pristigli nastavci podeljene pristupne jedinice, `_tap`/`_try_attach`) postavlja početak. `_tap_forget()` je jedino mesto resetovanja.
- `flush_tap()` i dalje fiksira `_span()` pre resetovanja i prosleđuje ga svakom pozivu (odbijanje, izuzetak, neisporučen ostatak), sada kao `(timeline, min, max, exact)`.
- **Kada pokriće nije dokazivo** (jedinica bez čitljivog PTS u baferu ili kao poslednja poznata jedinica), `exact=False`: `note(..., exact=False)` upisuje opseg kao najbolje znanje, ali postavlja `FLAG_UNVERIFIED`, pa je rezultat `unverified` (`unverified_events`), nikad `complete`.
- Timeline identitet, diskontinuiteti (`break_timeline` prazni bafer) i PTS/UTC model su netaknuti; API i Proxy Contract v2.0 nepromenjeni.

**Dokaz** (nezavisni oracle: observer parsira bajtove koje je DOBIO i izvlači PTS svake video PES jedinice; evidencija mora da pokrije svaku):
- `dvr/tests/test_feed_pts_cover.py` (11 testova): ffmpeg H.264 (`bf=0/2/4` piramida, open GOP) i HEVC (`bframes=3/4`, piramida, open GOP); sintetički tok sa tačnim redosledom dekodiranja (`ipp`, `ibbp`, `pyramid`, `hierarchical`) za H.264 i HEVC; pomeranje granica chunk-ova 0–7 paketa; podeljene pristupne jedinice (500–5700 B kroz više TS paketa); odbijanje, izuzetak; jedinice bez PTS → `unverified`; zdrav tok → `complete` bez opsega; blok koji se završava nižim PTS-om od maksimuma.
- `test_B2_real_b_frame_blocks_are_covered_after_sigkill_at_e5` (`test_feed_journal.py`): pravi `SIGKILL` na `e5.committed`, H.264 piramida i HEVC hijerarhijski tok, svi blokovi odbijeni; svaka PTS vrednost koju je observer dobio leži u opsegu. Serijski/konkurentni scenariji F1.3 sada koriste oblik `tap_high=1 080 000 > poslednja jedinica 1 062 000`.
- **Pre/posle** (isti testovi na `fd6af49` i na F1.4): pre: neuspesi u 7 od 11 testova `test_feed_pts_cover` (log skracen) i u oba podtesta SIGKILL scenarija (npr. PTS 1 810 800 van opsega 1 011 600–1 803 600); posle sve prolazi (`docs/evidence/adapter1-f1/f14_before.txt`; posle: ceo DVR paket 271/271 OK, `f14_after.txt`, memorija `MemoryMatrixTest` ostaje u okviru 125 000 B).

## 14. Konačno prihvatanje ADAPTER-1 F1

- Nezavisna funkcionalna revizija F1.4: **GO** na `2765b3a2ca1ea60480a2dbf2d2ad637eb6bf1389` (B-1…B-4 zatvoreni; 271/271 DVR testova; 102 crash probe; pokriće svih 1.192 posmatranih odredivih PTS vrednosti; maksimalna izmerena memorija 120.760 B uz limit 131.072 B; GitHub CI 3/3; Original DVR i Proxy Contract v2.0 očuvani).
- Integraciona osnova u trenutku merge-a: `927b2843e4c371a8a74d50c5e2efa91d3612ba8f`; bez konflikata.
- **Merge** PR #26 (običan merge commit, bez squash-a, razvojna grana sačuvana): `8427130545685baf211b963eedc750a2cdfa4d30` u `feature/local-media-pipeline`.
- **Post-merge CI na `8427130` (svi `success`):** Native gateway isolated CI (push, run 50849309875), Channel Manager CI (push, run 50849310209), Channel Manager CI (`workflow_dispatch`, run 50849552453) i DVR CI (`workflow_dispatch`, run 50849545228; `dvr-ci.yml` ne reaguje na push u ovu granu, pa je pokrenut ručno).

**Preostala ograničenja (F1 NE zatvara ADAPTER-1 u celini):**
1. **Zajednička SQLite brava** između Originala i `ProxyStore` ostaje do F2 (dizajn: [adapter1-f2-design.md](adapter1-f2-design.md), verzija 4 posle NO-GO revizije `b26484f` i izvršene provere dizajna, predlog, nije prihvaćen ni implementiran).
2. Kompatibilnost sa Clipper-om nije proverena.
3. `SIGKILL` ne simulira nestanak struje; trajnost se oslanja na `fdatasync`/`fsync` direktorijuma.
4. Produkcioni adapter, F3 (retencija, zakup eksporta) i raspoređivanje nisu odobreni.
5. Lokalni test `test_the_shared_lock_stalls_both_observers_alike_F2_remains` je vremenski osetljiv (8 niti, jedan GIL); prag nije menjan.
