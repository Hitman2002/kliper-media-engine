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

## 6. Otvoreno (odluka vlasnika, nije deo minimalne ispravke)

- **Zajednički SQLite katalog.** Dok Proxy i original pišu u istu bazu, bilo koja duga transakcija bilo kog pisca zaustavlja original (kontrola `healthy`). B3 je ograničio Proxy transakcije (≈32 ms za 1024 opsega), pa to nije aktuelni rizik, ali je ugovorna zavisnost. Opcija: odvojen fajl `proxy.sqlite3` za `proxy_*` tabele (original se tada ne deli ni sa kim). Preporuka: odvojiti pre produkcionog adaptera.
- Uslovi koji ostaju: legacy `end_digest` reconciliation, zajednički memorijski budžet (ovde 25 KB po sesiji), završni ugovor sa Proxy modulom.
