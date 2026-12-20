# ADAPTER-1 · neblokirajuće evidentiranje gubitaka Proxy grane (priprema)

Stanje: **dizajn i merenja**, bez izmene koda. Osnova: `33c84fd` (kandidat PR #16). Implementacija ide u zasebnu granu posle prihvatanja PR #16.

*Napomena o terminu.* Tekst revizije PR #22 sa definicijom ADAPTER-1 nije u repou; ovde se ADAPTER-1 tumači iz zadatka: **recorder nit čeka upis Proxy grešaka u SQLite** (`dvr/segmenter.py`, `_feed_event`, pozvan iz `_observe`). Ako je definicija šira, ovo je potrebno uskladiti.

## 1. Nalaz

`SessionWriter._observe` poziva `_feed_event(...)` sinhrono na recorder niti kad posmatrač odbije blok (`offer_refused`), padne (`observer_failed`) ili kasni (`announce_timeout`, `detached_before_announce`). `_feed_event` otvara `catalog.transaction()` (`BEGIN IMMEDIATE`) na konekciji sa `busy timeout` 5 s (`dvr/catalog.py`). Ako neko drugi drži pisanje, recorder čeka do 5 s **po odbijenom bloku**, a posle isteka `sqlite3.Error` se guta uz `log.warning("feed event not stored")`.

Dve posledice, obe izmerene:
1. **Zastoj recorder niti** zbog Proxy greške (original čeka Proxy).
2. **Tiha lažna kompletnost:** događaj koji nije upisan ne postoji; kasniji događaj upisan posle otključavanja pokriva samo uži opseg.

## 2. Merenje (lokalno, CPU; `docs/evidence/adapter1/probe.py`)

Posmatrač odbija blok od trećeg nadalje; u trenutku prvog odbijanja drugi proces-konekcija drži `BEGIN IMMEDIATE` zadato vreme. Tri varijante: **osnova** (kod `33c84fd`), **proto** (prototip sa memorijskim registrom, ispod), **healthy** (posmatrač nikad ne odbija, isto zaključavanje: kontrola).

| Probe (zaključavanje ms, varijanta) | `_feed_event` max s | `_feed_event` ukupno s | najduži `record()` s | segmenata | zapisani opsezi (PTS) |
|---|---|---|---|---|---|
| none | 0.005 | 0.026 | 0.026 | 3 | [1184400, 1526400] |
| none proto | 0 | 0 | 0.025 | 3 | [1184400, 1526400] |
| none healthy | 0 | 0 | 0.023 | 3 | — |
| 350 | 0.436 | 0.457 | 0.436 | 3 | [1184400, 1526400] |
| 350 proto | 0 | 0 | 0.452 | 3 | [1184400, 1526400] |
| 350 healthy | 0 | 0 | 0.455 | 3 | — |
| 3000 | 3.036 | 3.059 | 3.037 | 3 | [1184400, 1526400] |
| 3000 proto | 0 | 0 | 3.156 | 3 | [1184400, 1526400] |
| 3000 healthy | 0 | 0 | 3.061 | 3 | — |
| 7000 | 5.008 | 7.067 | 5.008 | 3 | [1267200, 1526400] |
| 7000 proto | 0 | 0 | 7.069 | 2 | [1184400, 1350000], [1378800, 1526400] |
| 7000 healthy | 0 | 0 | 7.062 | 2 | — |

Šta tabela pokazuje:

- **Čekanje recorder niti zbog odbijenog bloka** (`_feed_event`): bez zaključavanja 5 ms (ukupno 26 ms za 6 odbijanja); sa 350 ms zaključavanja **436 ms**; sa 3 s **3,04 s**; sa 7 s **5,008 s** (istek `busy timeout`), ukupno 7,07 s. Sa prototipom je to **0**.
- **Tiha lažna kompletnost (osnova, 7 s):** prvo odbijanje (od PTS 1.184.400) nije upisano (`busy timeout` istekao, upozorenje progutano); jedini zapis počinje od 1.267.200. **82.800 ticks (≈0,92 s) odbijenog toka nema traga.** Sa 350 ms i 3 s zapis je potpun, jer je zaključavanje kraće od 5 s.
- **Šta prototip ne rešava (važno):** i kontrola `healthy` ima najduži `record()` jednak zaključavanju (0,455 / 3,06 / 7,06 s), a sa 7 s gubi i segment (2 umesto 3). To je **sopstveni upis segmenta originala** u isti katalog: dok neko drugi drži pisanje, original čeka bez obzira na Proxy posmatrača. Dakle ADAPTER-1 (upis grešaka) je izmeren i otklonjiv; **zajednički katalog kao spojna tačka ostaje**, vidi odeljak 6.
- U 7 s prototipu zapis je podeljen u dva opsega sa prazninom (1.350.000–1.378.800) koja se poklapa sa gubitkom segmenta (prekid vremenske linije); nije dalje analizirano, jer je prototip grub. Ne uzima se kao dokaz.

## 3. Predložena arhitektura

**Recorder nit nikad ne dodiruje bazu zbog Proxy grane.** `_feed_event` postaje `FeedLedger.note(...)`:

| Deo | Odluka |
|---|---|
| Struktura | registar po sesiji: sortirani, spojeni opsezi `(timeline, kind, reason, from_pts, to_pts)`, **≤ 256** (kao sada `FEED_EVENTS_PER_SESSION`). Memorija ≈ 256 × ~100 B ≈ 25 KB po sesiji, fiksno; ne zavisi od broja odbijenih blokova |
| Cena `note` | O(1), jedan mutex samo nad memorijom (mikrosekunde), bez I/O, bez čekanja baze |
| Pun registar | ne odbacuje: novi opseg se **širi** u poslednji (opseg se samo proširuje, nikad sužava), razlog postaje `coalesced`, postavlja se trajni `overflow`. Pokrivenost se tako precenjuje u smeru „više je izgubljeno“, nikad „manje“ |
| Pisanje | zasebna nit (flusher) sa **sopstvenom konekcijom**, kratke transakcije, ponavljanje sa pauzom; pišu se spojeni opsezi (idempotentno: zamena stanja sesije), ne pojedinačni događaji |
| Baza nedostupna / zaključana | registar ostaje u memoriji i raste samo do limita; flusher ponavlja; recorder ne primećuje. Stanje `persist_failed` se broji i izlaže u zdravlju kanala |
| Kontrolisan shutdown | `stop()` pokreće poslednje pražnjenje sa **rokom** (isti obrazac kao `IngestWorker.stop`, 2B.3.2): ne čeka beskonačno; ako ne uspe, sesija se označava `feed_unverified` (ispod) i gašenje se nastavlja |
| Restart / pad procesa | registar u memoriji je izgubljen. Zato svaka sesija pri otvaranju dobija trajnu oznaku `feed_ledger = open`, a pri čistom zatvaranju sa potvrđenim pražnjenjem `closed`. Pri oporavku sesija sa `open` dobija `feed_unverified: restart` |

## 4. Zašto ne nastaje tiha lažna kompletnost

Tvrdnja „Proxy grana je primila sve“ sme da postoji samo kao **pozitivna** potvrda, nikad kao odsustvo zapisa:

1. Odsustvo događaja znači „nema zapisa“ samo ako je sesija `feed_ledger = closed` **i** `overflow = false` **i** `persist_failed` nije ostavio neupisano. U svim ostalim slučajevima API vraća `proxy_feed: "unverified"` sa razlogom (`restart`, `shutdown_timeout`, `persist_failed`, `overflow`).
2. Svaka putanja gubitka bez upisa vodi u `unverified`, ne u `complete`: pun registar (`overflow`), neuspeo upis (`persist_failed`), istek roka pri gašenju, pad procesa (oznaka `open`).
3. Opsezi se samo šire, nikad ne sužavaju (nema prepisivanja užim opsegom, što je upravo greška iz tabele iznad).
4. Probe prihvatanja (plan, odeljak 5) uključuju „odbijanje + zaključana baza duže od 5 s“ i traže da opseg po otključavanju bude **jednak** opsegu bez zaključavanja.

Granica dokaza: ovo je argument iz dizajna plus prototip za scenarije 350 ms i 3 s (zapis identičan referentnom). Za 7 s ostaje neraspoložen deo (sopstveni upis segmenta). Nije formalni dokaz; potvrđuju ga probe iz plana tek kad se implementira.

## 5. Plan minimalne ispravke (posebna grana, posle PR #16)

1. `dvr/feed_ledger.py` (nov, ~150 linija): `FeedLedger.note/close`, flusher nit, limit 256, `overflow`, `persist_failed`.
2. `dvr/segmenter.py`: `_feed_event` poziva `note` (potpis i spajanje `merge` isti); ostalo bez izmene. `finalize()` / `close` pozivaju `ledger.close(deadline)`.
3. `dvr/catalog.py`: kolone/oznake `feed_ledger` (`open|closed`) i `feed_unverified` na sesiji; migracija sa `ALTER TABLE`; API prikaz `proxy_feed`.
4. Oporavak: sesije sa `open` → `unverified: restart`.
5. Testovi (prihvatanje): (a) `record()` max < 50 ms uz zaključavanje 0 / 350 ms / 3 s / 7 s **za deo koji zavisi od posmatrača** (razlika naspram kontrole `healthy` ≤ 20 ms); (b) opseg po otključavanju identičan referentnom; (c) 7 s: zapis nije uži od referentnog; (d) pun registar (1000 odvojenih odbijanja): ≤ 256 redova, `overflow`, opseg pokriva sve; (e) pad pre pražnjenja → `unverified: restart`; (f) `stop()` sa zaključanom bazom vraća u roku, `unverified: shutdown_timeout`; (g) sadržaj segmenata bajt-za-bajt isti kao pre (postojeći test „original je isti“).
6. Proba iz `docs/evidence/adapter1/probe.py` ostaje kao regresiona.

## 6. Odluka vlasnika (prihvaćeno)

Vlasnik je arhitekturno prihvatio razdvajanje kataloga: Original DVR ne sme biti blokiran Proxy transakcijama. Detalji su u odeljcima 7–15. Uslovi koji ostaju: legacy `end_digest` reconciliation, zajednički memorijski budžet, završni ugovor sa Proxy modulom.

## 7. Potvrđene činjenice i pretpostavke

**Potvrđeno (kod `33c84fd`, merenja ovde):**

| # | Činjenica | Izvor |
|---|---|---|
| F1 | Jedan fajl `catalog.sqlite3` drži sve: original (`sessions`, `segments`, `timelines`, `events`, `operations`, `recorders`) i Proxy (`proxy_epochs`, `proxy_segments`, `proxy_conflicts`, `proxy_generations`, `proxy_losses`, `proxy_drops`), plus `proxy_feed_events` (piše recorder) | `dvr/catalog.py`, `dvr/proxy_store.py` |
| F2 | Pisac koji drži `BEGIN IMMEDIATE` zaustavlja sve druge pisce na istom fajlu do `busy timeout` 5 s; posle toga original gubi segment | merenje odeljka 2, kontrola `healthy` (7 s: 2 umesto 3 segmenta) |
| F3 | `ProxyStore.ingest_ack` u istoj transakciji upisuje `proxy_segments` **i** menja `sessions.bytes` / `archive_state` originala | `proxy_store.py:1422–1453` |
| F4 | `ProxyStore` **čita** originalne `segments` i `timelines` (granice originala za proveru para, pokrivenost) | `proxy_store.py:1325, 1714` |
| F5 | `proxy_*` tabele imaju `REFERENCES sessions(id)`; preko dva fajla strani ključ ne postoji | `proxy_store.py:64, 70, 87` |
| F6 | `dvr/api.py` i `dvr/archiver.py` otvaraju `ProxyStore` nad istim `Catalog`-om; `dvr/recorder.py` otvara samo `Catalog` | `api.py:69–119`, `archiver.py:111`, `recorder.py:131` |
| F7 | Ugovor v2.0 i HLS/API izlaz ne zavise od toga u kom su fajlu tabele | `docs/dvr-contract-v2.md` |
| F8 | Dva SQLite fajla na istom disku: Proxy teret od ~600 fsync-ovanih commit-a/s (64 KiB) podiže commit originala sa p99 8–11 ms na 10–12 ms, max 13,6 / 36,7 ms (dva izvršavanja); dug `BEGIN IMMEDIATE` na **svom** Proxy fajlu ne utiče na original (max 12–13 ms) | `docs/evidence/adapter1/storage-sharing-*` |

**Pretpostavke (nisu dokazane; svaka ima proveru u odeljku 13):**

| # | Pretpostavka | Provera |
|---|---|---|
| A1 | Proxy obrada (validacija, SHA, upis) radi u zasebnom procesu od recorder niti; ako je ista JVM/Python nit-grupa, GIL može da uspori recorder bez ikakvog SQLite zaključavanja | još ne postoji produkcioni adapter; zahtev za adapter: poseban proces ili merenje |
| A2 | Merenje F8 važi za ovaj disk; sporiji disk ili RAID sa drugim žurnalom može dati veće vrednosti | ponoviti probu na ciljnom skladištu (bez dodira radnog servera: lokalno ili u našem Compose projektu) |
| A3 | Kvota (`sessions.bytes`) i retencija čitaju samo `sessions.bytes`/`archive_state` | popis mesta (`grep`) kao prvi korak faze II |
| A4 | Vlasnik želi da retencija briše Proxy podatke zajedno sa sesijom originala | pitanje vlasniku (odeljak 15) |

## 8. Vlasništvo podataka

| Fajl | Vlasnik (jedini pisac) | Tabele |
|---|---|---|
| `original.sqlite3` | recorder, archiver (original strana), API (komande) | `sessions`, `segments`, `timelines`, `events`, `operations`, `recorders`, **`proxy_feed_events`** (feed ledger flusher; evidencija šta original nije predao Proxy-ju), nova `catalog_meta`, oznake `feed_ledger` |
| `proxy.sqlite3` | `ProxyStore` (jedini pisac) | `proxy_epochs`, `proxy_segments`, `proxy_conflicts`, `proxy_generations`, `proxy_losses`, `proxy_drops`, nova `proxy_accounting` (bajtovi i `archive_needed` po sesiji), nova `recording_refs` (keš identiteta) |

Pravila: (1) **niko ne piše u tuđ fajl**; (2) čitanje tuđeg fajla samo preko `mode=ro` konekcije (u WAL režimu čitaoci ne blokiraju pisca i ne mogu biti blokirani pisanjem); (3) original **nikad** ne otvara `proxy.sqlite3`; (4) `proxy_feed_events` ostaje u originalu jer ga piše recorder strana, a original ne sme da zavisi od Proxy baze.

## 9. Identitet, UTC/PTS i ugovor

- Ključ veze: `recording_session_id` (= postojeći `sessions.id`, UUID), `original_timeline_id` (= `timelines.timeline`, ceo broj po sesiji), `proxy_generation` (= postojeće `generation`/`epoch`). Ista tri polja već nosi Contract v2.0; **nazivi i poruke ugovora se ne menjaju**.
- `proxy_segments` već čuva sopstvene `utc_us`, `utc_end_us`, `original_start/end`, `proxy_start/end`, pa UTC/PTS mapiranje ne zavisi od čitanja originala u trenutku upita. Granice originala (F4) čitaju se kroz RO konekciju pri prijemu para, kao i danas, samo iz drugog fajla.
- Strani ključevi preko fajlova se **ukidaju** (F5); zamenjuje ih (a) provera postojanja sesije pri prijemu (RO čitanje), (b) `recording_refs` keš, (c) reconciliation (odeljak 12).
- Zlatni test: HLS (`index.m3u8`, `proxy/*.m3u8`), mapa vremena i API odgovori pre i posle razdvajanja su **bajt-za-bajt isti** na istom ulazu; šema `proxy/contract-v2.schema.json` i `proxy.dvr_loss_probe` prolaze bez izmene.

## 10. Bez sinhronih cross-database transakcija

- Recorder nit piše **samo** `original.sqlite3` (segmenti, događaji) i ubacuje u memorijski ledger; nikad ne otvara drugi fajl i ne koristi `ATTACH`.
- `ProxyStore` piše **samo** `proxy.sqlite3`. F3 se razdvaja: ingest upisuje `proxy_segments` i `proxy_accounting(bytes += n, archive_needed = 1)` u **jednoj** transakciji jednog fajla. `sessions.bytes` originala ne menja Proxy; kvota sabira `sessions.bytes + proxy_accounting.bytes` (A3), a archiver periodično čita `archive_needed` (RO) i sam menja `archive_state` u originalu. ACK ostaje „posle trajnog TS + mape + kataloga“, samo što je katalog proxy fajl.
- `ATTACH` se koristi **jedino** u alatima za migraciju i reconciliation (offline, jedan proces, nikad na recorder niti).

## 11. Feed ledger (ADAPTER-1) u razdvojenom rasporedu

Kao odeljci 3–4, uz izmene: flusher upisuje u `original.sqlite3` sopstvenom konekcijom, `busy_timeout` 50 ms, transakcije do 256 redova, ponavljanje sa rastućom pauzom; ne drži zaključavanje duže od jednog commit-a, pa recorderov upis segmenta čeka najviše jedan njegov commit (merenje ~5–10 ms). Stanja i oznake (`feed_ledger = open|closed`, `feed_unverified` sa razlogom `overflow`, `persist_failed`, `shutdown_timeout`, `restart`) ostaju. **Nedostupnost Proxy baze više ne utiče na ledger ni na original**; nedostupnost *originalne* baze je poseban slučaj: ledger ostaje u memoriji do limita, zatim `overflow` → `unverified`.

## 12. Reconciliation, pad procesa i delimičan upis

Alat/pri-startu proveru `dvr reconcile` (idempotentan, čita drugi fajl samo preko RO/ATTACH offline, nikad ne briše bez izveštaja):

| Stanje | Nastaje kad | Postupak |
|---|---|---|
| Proxy red za `recording_session_id` kojeg nema u originalu | sesija obrisana ili pogrešan ID | označi `orphan` u `proxy_accounting`, izvesti; **ne briši automatski** |
| Original sesija završena, Proxy generacija `STARTING/RUNNING` | pad Proxy strane | postojeći put: istek zakupa → `UNKNOWN` (`recover_generations`), bez izmene |
| `proxy_accounting.archive_needed = 1`, archiver pao | pad pre arhiviranja | archiver pri startu čita zastavicu; idempotentno |
| Retencija obrisala original, a Proxy ostao | pad između dva brisanja | redosled brisanja je **Proxy pa original**: pad ostavlja original bez Proxy-ja (bezbedno); obrnut redosled bi proizveo `orphan` |
| Ledger `open` u originalu posle pada | pad recorder procesa pre pražnjenja | sesija postaje `feed_unverified: restart` |
| `proxy_accounting.bytes` ≠ zbir `proxy_segments` | pad usred upisa je nemoguć (jedna transakcija); razlika samo posle ručne izmene | `reconcile` preračuna iz `proxy_segments` |

Nema delimičnog upisa između fajlova jer nijedna operacija ne piše u oba (odeljak 10); delimično stanje može nastati samo između **nezavisnih** operacija (brisanje, arhiviranje), i za svaku je gore definisan postupak.

## 13. Migracija, legacy i rollback

Alat `dvr/split_catalog.py` (offline: recorderi i API zaustavljeni, što alat proverava preko `recorders`/`operations` i lock-fajla).

1. **Preduslovi:** `PRAGMA integrity_check`; slobodan prostor ≥ 2 × veličina kataloga; nema aktivne sesije.
2. **Rezervna kopija:** SQLite backup API → `catalog.sqlite3.pre-split` + SHA-256; ne dira se do kraja.
3. **Izgradnja:** `original.sqlite3` = kopija sa uklonjenim `proxy_*` (osim `proxy_feed_events`); `proxy.sqlite3` = `proxy_*` tabele (preko `ATTACH`, jedan proces); `proxy_accounting.bytes` = zbir `ts_bytes + map_bytes`; `sessions.bytes` umanjen za isti iznos (**invarijanta: zbir se ne menja**, proverava se po sesiji).
4. **Verifikacija:** broj redova i kontrolni zbir po tabeli, nepromenjena kolona `end_digest` (legacy digest se **prenosi bez izmene**; njegova reconciliation je poseban uslov), `integrity_check` oba fajla.
5. **Prelaz:** tačka potvrde je atomski `rename` oznake `LAYOUT = split-1`. Dok oznake nema, kod radi u **legacy rasporedu** (`proxy_catalog_path == catalog_path`, ista konekcija = današnje ponašanje); isti kod, bez grananja logike u `ProxyStore`.
6. **Rollback:** (a) pre oznake: obriši nove fajlove. (b) posle oznake, bez novih upisa: zaustavi servise, vrati `catalog.sqlite3.pre-split`, ukloni oznaku. (c) posle novih upisa: **ne vraćati kopiju** (izgubila bi nove podatke); alat `--merge-back` vraća `proxy_*` u jedan fajl i dodaje bajtove nazad u `sessions.bytes`; odbija da prepiše noviji fajl bez `--discard-after-split`.
7. Dve verzije koda: jedno izdanje čita oba rasporeda; uklanjanje legacy puta tek posle potvrde na pravoj instalaciji (van opsega ove faze).

## 14. Testovi i kriterijumi prihvatanja

**Faza I — `impl/adapter1-feed-ledger` (nezavisna od razdvajanja):**
- (a) razlika `record()` max naspram kontrole `healthy` ≤ 20 ms uz zaključavanje 0 / 350 ms / 3 s / 7 s;
- (b) zapis posle otključavanja jednak referentnom opsegu; (c) 7 s: nije uži od referentnog; (d) 1000 odvojenih odbijanja: ≤ 256 redova, `overflow`, opseg pokriva sve; (e) pad pre pražnjenja → `unverified: restart`; (f) `stop()` sa zaključanom bazom vraća u roku, `unverified: shutdown_timeout`; (g) bajtovi segmenata isti kao pre.

**Faza II — `impl/split-catalogs` (posle prihvatanja PR #16 i potvrde dizajna):**
- **Zaključavanje Proxy baze** (probe nad `proxy.sqlite3`, original snima kontinuirano): 350 ms, 3 s, 7 s, 30 s, „nedostupna“ (fajl izbrisan / `chmod 000` / `PRAGMA max_page_count` za pun disk / RO), svaki sa i bez aktivnog ingest-a. **Prihvatanje:** broj kadrova i segmenata originala **identičan kontroli**; bajtovi segmenata identični; `record()` max ≤ 50 ms iznad kontrole; nula grešaka upisa u `original.sqlite3`; `ProxyStore` pri problemu vraća grešku producer-u i **ne šalje ACK** (nikad ACK bez trajnog upisa); posle oporavka Proxy baze isti par prolazi idempotentno.
- **Pad procesa:** `kill -9` Proxy strane usred transakcije (stanje = pre ili posle, nikad pola); `kill -9` recordera usred pražnjenja ledgera (→ `unverified`).
- **Migracija:** nad kopijom pravog oblika (generisani katalog sa Proxy podacima): invarijanta bajtova, `end_digest` nepromenjen, ponovno pokretanje alata je bezbedno, rollback (a), (b), (c), legacy raspored daje iste odgovore kao danas.
- **Zlatni test** (odeljak 9) i `proxy.dvr_loss_probe`, kompletan DVR i Proxy skup, CI.
- **Granice zajedničkog fizičkog skladišta (dokumentovati, ne zaobilaziti):** (i) fsync žurnal istog diska: izmereno +1–25 ms na commit originala pod opterećenjem od ~600 fsync/s (F8), ponoviti na ciljnom disku; (ii) **pun disk je zajednički**: kada Proxy popuni skladište, `ENOSPC` pogađa i original; zato postoji `QUOTA_SHARE = 0.95` (original zadržava deo kvote) i test punog diska je obavezan; (iii) isti inode/FD limiti i isti proces ako A1; (iv) odvajanje fajlova **ne štiti** od otkaza celog diska. Tvrdnja koju plan daje: Proxy *transakcije i greške baze* ne zaustavljaju original; ne tvrdi se da je original nezavisan od istog hardvera.

## 15. Minimalni implementacioni plan i otvorena pitanja

1. **Faza I** (feed ledger, bez promene rasporeda): `dvr/feed_ledger.py`, izmena `_feed_event`, oznake i oporavak; testovi (a)–(g). Rešava ADAPTER-1 odmah.
2. **Faza II** (razdvajanje): `Storage.original_catalog_path` / `proxy_catalog_path` (isti u legacy), `ProxyStore` sa sopstvenim `Catalog` + RO konekcija ka originalu, `proxy_accounting`, izmene `api.py` / `archiver.py` / kvote, `split_catalog.py`, `reconcile`, testovi iznad.
3. **Faza III:** zajedničke probe sa Proxy modulom, dokumentacija i CI.

Redosled: I pa II; svaka u zasebnoj grani posle prihvatanja PR #16. Nijedna izmena nije u PR #16.

**Pitanja za vlasnika:** (1) potvrda da `sessions.bytes` + `proxy_accounting.bytes` sme da zameni jedinstveno brojanje kvote (A3); (2) retencija briše Proxy podatke zajedno sa originalom (A4); (3) `proxy_feed_events` ostaje u `original.sqlite3` (preporuka) ili ide u Proxy fajl (tada original zavisi od Proxy baze, što je suprotno cilju); (4) zahtev da Proxy ingest radi u zasebnom procesu (A1).

Granica ovog dokumenta: dizajn i merenja; **nijedna promena koda nije izvršena**, a kriterijumi iz odeljka 14 su obaveze buduće implementacije, ne rezultati.
