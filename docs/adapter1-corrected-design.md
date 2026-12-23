# ADAPTER-1 · korigovani dizajn (zamenjuje pomoćnu nit koja piše u Original katalog)

Stanje: **dizajn za nezavisnu potvrdu**, bez izmene koda. Verzija 2 (dopuna A1/A2 iz revizije `efce982`: odeljci 10–16 su normativni i **prevladavaju** nad odeljcima 2.1, 2.3 i 2.5 gde se razlikuju). Zamenjuje odeljke 3–4, 11 i 20 dokumenta [adapter1-nonblocking-feed.md](adapter1-nonblocking-feed.md) (b8e94b3 / f1d99c9); ostali odeljci ostaju osim gde je ovde navedeno. PR #16 je spojen (`b5fb75c`); implementacija počinje tek posle GO za ovaj dokument.

## 0. Zašto se menja

Revizija je odbila dizajn u kome flusher (Proxy strana) piše `proxy_feed_events` u `original.sqlite3`: to je konkurentan pisac u kritičnoj putanji Original kataloga. `busy_timeout` ograničava samo **čekanje na sticanje** brave; **već stečenu** bravu drži pisac koliko hoće, pa 50 ms rok flushera ne garantuje ništa o tome koliko dugo drži ključ. Zaključak: evidencija gubitaka Proxy grane **ne sme da prolazi kroz SQLite bravu Originala uopšte**.

## 1. Principi

1. U `original.sqlite3` pišu samo vlasnici originalnih podataka (recorder, archiver original-strane, API komande); **nijedan Proxy-vezan pisac**. Provera: `sqlite3.set_authorizer` + test.
2. Evidencija gubitaka feed-a je **odvojeni trajni dnevnik** (`feed.journal`, po sesiji) sa **jednim sopstvenim piscem** i bez ijedne SQLite brave.
3. Tvrdnja „evidencija je potpuna“ je **pozitivna i monotona**: nastaje samo iz potvrđenog `OPEN … CLOSED`, a kasniji zapis je ne može poništiti niti je dobiti.
4. Original DVR nikad ne čeka Proxy: recorder samo ubacuje u ograničen red u memoriji.

## 2. Komponente

**2.1 Oznaka u Originalu (očekivana evidencija).** Kolone `sessions.feed_expected` (`NULL` = legacy sesija, `0` = nova sesija bez aktiviranog feed-a, `1` = feed aktiviran), `feed_token` (16 B slučajno), `feed_journal` (relativna putanja), `feed_closed` (0/1) i `feed_final_crc`. **Redosled trajnih koraka, kapija i ponašanje pri padu su u odeljku 10; završetak u odeljku 11.** Oznaku upisuje recorder u transakciji koju ionako radi (zatvaranje sledećeg segmenta), bez dodatnog upisa; sesija bez oznake ima `proxy_loss_evidence = not_applicable` (nikad „complete“).

**2.2 Dnevnik `feed.journal`** (u direktorijumu sesije, pored originalnih segmenata; broji se u kvotu Originala, ograničen na 256 KiB po sesiji, od toga 16 KiB rezervisano za kontrolne zapise: odeljak 14).
- Zaglavlje: magija, `session_id`, `feed_token`, `created_us`, verzija.
- Zapisi fiksne dužine (48 B), svaki sa `crc32` ulančanim na prethodni (otkriva prekid i krnji rep): `OPEN`, `RANGE(timeline, kind, reason, from_pts, to_pts)`, `ENVELOPE(timeline, min_pts, max_pts, count)`, `FLAG(bit)`, `CLOSED(broj zapisa, crc lanca)`.
- Pisac: **jedna nit** unutar recorder procesa, drži `flock(LOCK_EX)` na fajlu (garancija jednog pisca i detekcija mrtvog pisca), `O_APPEND`, grupiše zapise i radi `fdatasync` po grupi. Nijedan drugi proces ne piše; oporavak posle pada **ne piše ništa** (odeljak 11: čitalac je samo-za-čitanje, a odsustvo `CLOSED`/`feed_closed` je samo po sebi `unverified`).

**2.3 Memorijski red (ograničen).** Red ima najviše **1024 zapisa**; stvarna memorija (red + aktivna grupa pisca + tabela timeline-ova) je u odeljku 14 (≈110 KiB unapred zauzeto po aktivnoj sesiji, ne 48 KiB). Recorder nit radi samo `append` pod mutex-om nad memorijom, O(1), bez I/O. Spajanje je dozvoljeno **samo** (i) unutar **iste** timeline, (ii) istog `kind` i `reason`, (iii) dok se zapis još nije upisao. **Opsezi različitih timeline-ova se nikad ne spajaju.** Kad je red pun: opseg se širi samo unutar iste timeline kao `ENVELOPE` (razlog `coalesced`), trajni bit `OVERFLOW`; novi timeline za koji nema mesta (granica 256 praćenih timeline-ova) dobija samo trajni bit `UNVERIFIED` i brojač neevidentiranih događaja. Granica se širi samo u smeru „više je izgubljeno“.

**2.4 Monotona stanja.** Trajni bitovi: `OVERFLOW`, `SHUTDOWN_TIMEOUT`, `PERSIST_FAILED`, `UNVERIFIED`, `LATE_WRITE`. Čitalac računa stanje kao **OR svih FLAG zapisa** i nikad ga ne smanjuje. Pravilo potpunosti (**prečišćeno u odeljku 11, koraci čitaoca 1–7: uz `CLOSED` je obavezan i `feed_closed=1` u Originalu**) (jedino mesto gde nastaje „complete“): dnevnik ima ispravno zaglavlje čiji se `feed_token` poklapa sa Originalom, prvi zapis je `OPEN`, poslednji ispravan zapis je `CLOSED` sa tačnim lancem, iza `CLOSED` nema bajtova, nijedan bit nije postavljen, nema `ENVELOPE`. Sve ostalo je `unverified` sa razlozima. Posledice: (a) zakasneli upis posle `CLOSED` postavlja `LATE_WRITE` pri čitanju i ne može vratiti „complete“; (b) `CLOSED` koji stigne posle `SHUTDOWN_TIMEOUT` ne poništava bit; (c) nepostojanje `CLOSED` je samo po sebi `unverified`, pa ne treba ni jedan zapis da bi pad bio vidljiv.

**2.5 Zatvaranje, pad, restart.** Važi protokol iz odeljka 11: jedina tačka potvrde potpunosti je commit u Originalu (`feed_closed`), ne memorijska zastavica ni sam `CLOSED`. Pad ostavlja `unverified`, a čitalac nikad ne piše.

**2.6 Ukinuto.** Tabela `proxy_feed_events` se više ne piše; ostaje samo za čitanje starih sesija (legacy), i čitalac je prikazuje kao `unverified: legacy` osim ako ne postoji dnevnik.

## 3. API: dve odvojene činjenice

Odgovor za sesiju ima **nezavisna** polja (jedno ne zaključuje drugo):

| Polje | Vrednosti | Izvor |
|---|---|---|
| `original_media` | `available`, `expired`, `purged`, `archived_only`, `missing`; uz `reason` | Original katalog + fajlovi |
| `proxy_media` | `available`, `partial`, `expired`, `none` | Proxy katalog (RO) |
| `proxy_loss_evidence` | `reliability`: `complete` \| `unverified` \| `not_applicable`; `reasons[]`; `ranges` | Original oznaka + dnevnik |

Dostupnost medija ne govori ništa o pouzdanosti evidencije gubitaka i obrnuto. Polja su **dodata uz postojeća** (odeljak 15 o kompatibilnosti).

## 4. Kvota i Proxy accounting (iz odeljka 18, bez izmena smera)

Original ima **rezervisan** kapacitet `Q − proxy_quota_bytes` i prioritet; Proxy ima zaseban limit i **nezavisan** `proxy_accounting` u svom fajlu; recorder čita samo mali fajl `proxy_usage` (bez baze); dnevnik se računa u Original. Ukupno je meko, tvrdu granicu daje `statvfs`.

## 5. Aktivni eksport, brisanje, retencija, zakasneli Proxy upis

Prema zahtevu: **nove funkcije (retencija, zakup eksporta) su zasebna faza.** Do tada u kodu **ne postoji nijedno brisanje** (potvrđeno), pa nema trke. Invarijante koje faza ADAPTER-1 nosi: (i) Proxy prijem proverava dostupnost originala RO čitanjem i odbija `original_unavailable`; (ii) zakasneli Proxy upis za istekao original ne sme biti servisiran (API prikazuje `proxy_media` samo ako je `original_media` dostupan ili arhiviran); ostatak uklanja reconciliation; (iii) faza retencije mora uvesti `export_leases` i uslovni `UPDATE` u istoj transakciji pre prvog brisanja.

## 6. Migracija bez gubitka u slučaju pada (ako se menja raspored)

`LAYOUT` je dvofazan: `LAYOUT.pending` (plan, kontrolni zbirovi, korak) → izgradnja → verifikacija → atomski `rename` u `LAYOUT` + `fsync` direktorijuma. Stanje pri pokretanju: nema fajlova → legacy; samo `.pending` → **odbij start** i traži `split_catalog --resume|--abort` (ne pogađa); `LAYOUT` → razdvojeno. Svaki korak je idempotentan i beleži napredak, pa pad bilo gde nastavlja. Rollback posle novih upisa: `--merge-back` (proxy tabele nazad, bajtovi sabrani, dnevnici ostaju fajlovi; za legacy tabelu se piše konzervativan `unconfirmed/rolled_back` događaj po sesiji sa nečistim dnevnikom); odbija da prepiše noviji fajl bez `--discard-after-split`. `end_digest` se ne dira.

## 7. Faze (prioritet: izolacija snimanja Originala)

| Faza | Sadržaj | Napomena |
|---|---|---|
| **F1** | dnevnik + red + oznaka u Originalu + kapija + API polja | **uklanja blokiranje evidencijom feed događaja** (recorder nit više ne čeka zbog nje) i Proxy-vezano pisanje iz Original kataloga. **Ne zatvara ADAPTER-1 u celini**: dok `ProxyStore` deli fajl sa Originalom, njegove transakcije još mogu da drže bravu i zaustave recorder (merena kontrola `healthy`); potpuno zatvaranje zahteva **F2** |
| **F2** | razdvajanje kataloga, `proxy_accounting`, `proxy_usage`, kvota, migracija/rollback/reconciliation | pre produkcionog adaptera Detaljan dizajn (predlog, nije prihvaćen): [adapter1-f2-design.md](adapter1-f2-design.md). |
| **F3** | retencija + zakup eksporta | nova funkcija, posebna odluka i testovi |

## 8. Kriterijumi prihvatanja

**F1:**
1. **Bez pisca u Originalu:** autorizator na `original.sqlite3` ne vidi nijedan upis iz niti dnevnika ni iz Proxy koda; `proxy_feed_events` se ne piše.
2. **Izolacija recordera:** uz zaključavanje Original kataloga 0 / 350 ms / 3 s / 7 s drugom konekcijom, **nijedna** `record()` ne čeka zbog dnevnika (razlika naspram kontrole bez posmatrača ≤ 20 ms, pod istim zaključavanjem), a dnevnik ostaje potpun posle otključavanja.
3. **Brava nije garancija:** test u kome drugi pisac **drži već stečenu** bravu duže od `busy_timeout` (30 s): dnevnik se i dalje upisuje i čita bez čekanja.
4. **Memorija:** red ≤ 48 KiB; 100.000 odbijanja → ≤ 1024 zapisa u redu, `OVERFLOW`, dnevnik ≤ 256 KiB; **nijedan opseg nije spojen preko granice timeline-a** (test sa ≥ 3 timeline-a).
5. **Trajno `open` pre prvog događaja:** pad (`kill -9`) posle prvog odbijenog bloka i pre `CLOSED` → čitalac `unverified: restart`; pad pre kapije → feed nije ni počeo, sesija `not_applicable`/bez dugovanja, bez lažnog „complete“.
6. **`closed` samo posle potvrđenog pražnjenja:** `CLOSED` nikad ne prethodi poslednjem `fdatasync`; prekid pisanja usred grupe (torn tail) → `unverified`.
7. **Monotonija:** zakasneli upis posle `CLOSED`, `CLOSED` posle `SHUTDOWN_TIMEOUT`, ili obrnut redosled svih zapisa **nikad** ne vraćaju stanje u `complete` (test svih permutacija zapisa FLAG/CLOSED/RANGE iz skupa).
8. **Shutdown:** `stop()` sa blokiranim diskom vraća u roku (jedan rok), `shutdown_timeout`, bez `CLOSED`; recorder nastavlja gašenje.
9. **Greške diska:** nedostupan i stvarno pun (`ENOSPC`, izolovani `tmpfs` kao `full_disk.py`) → `PERSIST_FAILED/OVERFLOW`, `unverified`, bez izuzetka na recorder niti, bez lažnog ACK-a; ne obećava se nastavak snimanja ako Original nema prostora.
10. **API:** `original_media` i `proxy_loss_evidence` su nezavisni (test: dostupan original + `unverified` evidencija, i obrnuto).
11. **Contract v2.0 i vreme:** poruke, `proxy/contract-v2.schema.json`, UTC/PTS mapiranje i HLS izlaz bajt-za-bajt isti; segmenti originala bajt-za-bajt isti kao pre; `proxy.dvr_loss_probe` bez izmene. **API:** postojeća polja zadržavaju ime, tip i vrednost (zlatno poređenje **bez** novih polja); odgovor kao celina **nije** bajt-identičan jer dodaje `original_media`, `proxy_media` i `proxy_loss_evidence` (odeljak 15).
12. **A1 i A2:** svi scenariji iz odeljka 12 daju tačno očekivano stanje čitaoca (test pada procesa na svakom trajnom koraku); invarijante I1–I8 (odeljak 13) proverene.
13. **Rezerva i memorija:** odeljak 14 (rezerva 16 KiB na granici od 256 KiB; `tracemalloc` vrh ≤ 128 KiB po aktivnoj sesiji).

**F2** (dodatno): migracija sa padom posle svakog koraka (`kill -9`) konvergira; `LAYOUT.pending` bez `LAYOUT` odbija start; rollback posle novih upisa (merge-back) čuva sve; reconciliation za svako stanje iz odeljka 12 starog dokumenta; zaključavanje **Proxy** baze 350 ms / 3 s / 7 s / 30 s / nedostupna → Original bez gubitka kadrova i segmenata; razlika Proxy kvote, izolovane greške Proxy baze i stvarnog `ENOSPC`; zlatni izlaz.

## 9. Šta je potvrđeno, a šta nije

**Potvrđeno (kod i merenja):** `_feed_event` je sinhron upis na recorder niti (čekanja 0,005 / 0,436 / 3,04 / 5,008 s); tiha lažna kompletnost pri 7 s (≈0,92 s bez traga); zajednički katalog zaustavlja original koliko traje tuđa brava; ne postoji brisanje snimaka ni zakup eksporta.
**Nije potvrđeno (obaveza F1 da izmeri):** cena `fdatasync` grupe i ponašanje pod opterećenjem diska (nema uticaja na recorder nit po dizajnu, ali se meri); `flock` na ciljnom fajl-sistemu; da 256 KiB / 256 timeline-ova pokriva realne sesije.
**Granica:** dnevnik ne može dokazati da je Proxy *primio* podatke, samo šta Original *nije uspeo da ponudi ili je Proxy odbio*; potvrda prijema ostaje u Proxy `ACK` evidenciji (`proxy_losses`).

## 10. A1 — crash konzistentnost početka feed-a

**Redosled trajnih koraka** (svaki sledeći počinje tek kad je prethodni trajan; **dnevnik pre oznake**, jer tada ne postoji stanje „oznaka kaže da dnevnik postoji, a on ne postoji“):

| Korak | Radnja | Trajnost |
|---|---|---|
| S1 | recorder generiše `token` (16 B) i ime `feed-<token_hex>.journal` | samo memorija |
| S2 | pisac kreira fajl sa `O_CREAT\|O_EXCL`, upiše zaglavlje (`session_id`, `token`, verzija) i `OPEN` | fajl, još nije trajan |
| S3 | `fdatasync(fd)` | sadržaj trajan |
| S4 | `fsync(dirfd)` direktorijuma sesije | **ime u direktorijumu trajno** (bez ovoga posle pada fajl može nestati) |
| S5 | pisac javlja `open_durable` recorderu (bez čekanja recordera: samo zastavica pod mutex-om) | memorija |
| S6 | recorder u svojoj transakciji zatvaranja segmenta upiše `feed_expected=1, feed_token, feed_journal` i **COMMIT** (`synchronous=FULL`) | **oznaka trajna** |
| S7 | **kapija**: posmatraču se nude blokovi tek kad su istovremeno `open_durable` (S5) i commit S6 vraćen; epoha za Proxy počinje na prvom ključnom kadru posle kapije | — |

Pre S7 se ništa ne nudi, pa ništa nije dugovano. Ako S1–S6 ne uspe (greška diska, baze), feed se ne aktivira (`attach_pending` ostaje; greška se broji), a sesija ostaje `feed_expected=0`.

**Čitalac (bez pisanja):**
- nikad ne traži dnevnik pretragom direktorijuma; otvara **samo** putanju iz oznake i proverava `zaglavlje.session_id == id sesije` i `zaglavlje.token == feed_token`. **Nepridružen dnevnik se ne prihvata automatski**: prijavljuje se kao `orphan_journal` u dijagnostici, bez uticaja na rezultat bilo koje sesije i bez automatskog brisanja u F1.
- `feed_expected IS NULL` → **`unverified: legacy`** (sesija iz doba pre ove kolone; migracija dodaje kolonu **bez** popunjavanja). `feed_expected = 0` → `not_applicable` (nova sesija, feed nikad aktiviran). Nova sesija se upisuje sa `0` eksplicitno, pa `NULL` ne može nastati u novoj sesiji.
- `feed_expected = 1`: dnevnik ne postoji → `unverified: journal_missing`; zaglavlje ili token ne odgovaraju → `unverified: token_mismatch`; dalje pravilo iz odeljka 11.

## 11. A2 — crash konzistentnost završetka

**Problem:** memorijska zastavica „istekao rok“ ne preživljava pad. Ako pisac posle isteka roka ipak trajno upiše `CLOSED` i proces odmah padne, dnevnik sam izgleda potpun.

**Rešenje (minimalna dopuna protokola): tačka konačne potvrde je commit u Originalu.** `CLOSED` u dnevniku više **nije dovoljan** za „complete“; potrebno je i `sessions.feed_closed = 1` sa `feed_final_crc = crc lanca iz CLOSED`. Tu kolonu postavlja **jedino** recorder, u transakciji završetka sesije koju ionako radi (bez dodatnog upisa), i **samo ako je `CLOSED` već trajan** u trenutku početka te transakcije. Obrazloženje: odluka „stigli smo u roku“ postaje **trajni commit**, a ne zastavica; posle isteka roka recorder tu kolonu nikad ne upisuje, pa zakasneli `CLOSED` ne može proizvesti „complete“ ni ako proces odmah padne.

**Protokol `stop()` (jedan rok `D`, odnos prema upisu je definisan korakom E5):**

| Korak | Radnja |
|---|---|
| E1 | **zatvaranje prijema:** `intake_closed = true` pod mutex-om; svaki kasniji `note()` samo povećava brojač `rejected_after_close` (bez I/O, bez čekanja). Posmatrač je već odvojen (`_switch(None)`), pa novih događaja ne bi trebalo da bude |
| E2 | pisac **zamenjuje** red praznim (pod mutex-om samo promena reference, O(1)) i **izvan mutex-a** upisuje grupu i radi `fdatasync` |
| E3 | kad je red prazan i nijedan bit nije postavljen, a `rejected_after_close == 0`: pisac upisuje `CLOSED(broj zapisa, crc lanca)` i radi `fdatasync` → **CLOSED trajan**; javlja `closed_durable` |
| E4 | recorder čeka na `closed_durable` **najviše do roka `D`** (uslovna promenljiva, bez držanja mutex-a) |
| E5 | **ako `closed_durable` stigao u roku:** u transakciji završetka sesije upiše `feed_closed=1, feed_final_crc` (commit je **tačka konačne potvrde**). Rok `D` ograničava samo *čekanje na pisca*; commit u Originalu je sopstveni upis recordera i ne meri se rokom. Tačnost zavisi od redosleda (E3 pre E5), ne od vremena |
| E6 | **ako rok istekao:** recorder **ne upisuje** `feed_closed`; pokuša `FLAG(SHUTDOWN_TIMEOUT)` (best effort); gašenje se nastavlja. Pisac, ako se kasnije oporavi, sme da upiše `CLOSED`, ali to više ne menja ishod |

**Čitalac posle pada** (sesija završena, pravilo se primenjuje redom):
1. oznaka i dnevnik prema odeljku 10;
2. zaglavlje/token/`OPEN` ispravni; lanac `crc` ispravan do kraja; **krnji rep** (nedovršen zapis) → `torn_tail`;
3. bilo koji `FLAG` bit → `unverified` sa tim razlogom; bilo koji `ENVELOPE` → `unverified: overflow`;
4. nema `CLOSED` → `unverified: restart` (ili `shutdown_timeout` ako je taj bit trajan);
5. `CLOSED` postoji, a `feed_closed ≠ 1` → `unverified: close_unconfirmed` (pad između E3 i E5, ili istekao rok: konzervativno, nikad „complete“);
6. `feed_closed = 1`, a `feed_final_crc ≠ crc iz CLOSED` ili iza `CLOSED` ima bajtova → `unverified: late_write`;
7. inače **`complete`**.
Sesija koja još traje: `pending` (nikad „complete“).

**Zabrana držanja mutex-a tokom I/O:** mutex štiti **samo** memorijski red i zastavice. Recorder drži mutex u `note()` (O(1), memorija). Pisac ga drži samo da zameni referencu reda, i **ne** pri `write`, `fdatasync`, `fsync` direktorijuma niti pri čekanju. Test: sa veštački blokiranim `fdatasync` (hook), `note()` iz recorder niti traje ≤ 1 ms, a pokušaj preuzimanja mutex-a iz druge niti uspeva dok je I/O blokiran.

**Posledica po sigurnost:** moguć je lažno negativan ishod (`unverified` iako je evidencija zapravo potpuna, npr. pad između E3 i E5), **nikad lažno pozitivan**.

## 12. Tabela crash scenarija

Test ubija proces (`os._exit(137)`) na imenovanoj tački (failpoint) i čitalac se pokreće nad ostatkom.

| # | Tačka pada | Trajno stanje posle | Rezultat čitaoca | Napomena |
|---|---|---|---|---|
| A1.1 | posle S1/pre S2 | ništa | `not_applicable` (`feed_expected=0`) | nikad nuđeno |
| A1.2 | posle S2, pre S3 | fajl možda postoji (krnji/prazan) | `not_applicable`; fajl = `orphan_journal` | ne usvaja se |
| A1.3 | posle S3, pre S4 | sadržaj trajan, ime možda nije | `not_applicable` | oznake nema |
| A1.4 | posle S4, pre S6 | valjan dnevnik, bez oznake | `not_applicable`; `orphan_journal` | nepridružen se ne prihvata |
| A1.5 | usred S6 (commit nije vraćen) | ili stara, ili nova oznaka (atomski commit) | `not_applicable` ili (nova oznaka, `OPEN`, bez `CLOSED`) `unverified: restart` | ništa nije nuđeno pre vraćenog commit-a (kapija) |
| A1.6 | posle S6, pre S7 | oznaka + dnevnik sa `OPEN` | `unverified: restart` | kapija nije bila otvorena, ali evidencija je nepotvrđena: konzervativno |
| A1.7 | posle S7, usred feed-a | oznaka + `OPEN` + deo zapisa | `unverified: restart` | |
| A1.8 | dnevnik obrisan spolja | oznaka, nema fajla | `unverified: journal_missing` | |
| A1.9 | dnevnik druge sesije/tokena | neslaganje | `unverified: token_mismatch` | |
| A1.10 | stara sesija (`NULL`) | — | `unverified: legacy` | |
| A2.1 | posle E1, pre E3 | nema `CLOSED` | `unverified: restart` | |
| A2.2 | usred upisa `CLOSED` (krnji) | krnji rep | `unverified: torn_tail` | |
| A2.3 | posle E3, pre E5 | `CLOSED` trajan, `feed_closed=0` | `unverified: close_unconfirmed` | lažno negativan, dozvoljen |
| A2.4 | usred E5 (commit nije vraćen) | `feed_closed` 0 ili 1 (atomski) | `close_unconfirmed` ili `complete` | oba bezbedna |
| A2.5 | posle E5 | `CLOSED` + `feed_closed=1` | **`complete`** (ako nema bitova) | jedino mesto „complete“ |
| A2.6 | **rok istekao (E6)**, pisac kasnije upiše trajan `CLOSED`, **proces odmah padne** | `CLOSED` trajan, `feed_closed=0` | **`unverified: close_unconfirmed`** | ključni test A2: nema lažnog complete |
| A2.7 | rok istekao, `SHUTDOWN_TIMEOUT` trajan, kasnije `CLOSED` | bit + `CLOSED`, `feed_closed=0` | `unverified: shutdown_timeout` | bit je trajan i monoton |
| A2.8 | posle E5, naknadni upis u dnevnik | bajtovi posle `CLOSED` | `unverified: late_write` | |
| A2.9 | `OVERFLOW`/`ENVELOPE` pa uredno zatvaranje | `feed_closed=1` + bit | `unverified: overflow` | potpunost nikad ne briše bit |
| A2.10 | `ENOSPC` pri pisanju | nepotpun dnevnik | `unverified: persist_failed` / `restart` | bez izuzetka na recorder niti |

## 13. Invarijante protokola

- **I1** Nijedan podatak se ne nudi posmatraču pre nego što su trajni: dnevnik sa `OPEN` (fajl + direktorijum) **i** oznaka u Originalu.
- **I2** Dnevnik se uvek otkriva isključivo preko oznake; nepridružen dnevnik nikad ne menja rezultat.
- **I3** `complete` zahteva sve: oznaku, ispravan dnevnik sa istim tokenom, `OPEN…CLOSED` sa ispravnim lancem, `feed_closed=1` sa istim `crc`, nijedan bit, nijedan `ENVELOPE`, nijedan bajt posle `CLOSED`.
- **I4** `feed_closed=1` se upisuje samo posle trajnog `CLOSED` i samo jednom, iz `stop()` na recorder niti; nijedan drugi proces ga ne piše (oporavak ne piše ništa).
- **I5** Bitovi se samo dodaju (OR); nijedan zapis ni redosled zapisa ne smanjuje stanje.
- **I6** Greška, pad i istek roka daju samo `unverified`; „complete“ nikad ne nastaje odsustvom informacije.
- **I7** Mutex štiti samo memoriju; nikada se ne drži tokom I/O niti čekanja.
- **I8** Svaki trajni upis dnevnika je dopisivanje (`O_APPEND`) jednog pisca pod `flock`; bez izmene već upisanih bajtova.

## 14. Memorija i rezerva prostora

**Stvarna memorija po aktivnoj sesiji** (unapred zauzeto, bez Python objekata po zapisu; zapisi su `struct`-pakovani u `bytearray`):

| Deo | Veličina |
|---|---|
| red (ring) 1024 × 48 B | 48 KiB |
| **aktivna grupa pisca** (zamenjeni red u upisu) 1024 × 48 B | 48 KiB |
| tabela envelope-a, 256 timeline-ova × 48 B | 12 KiB |
| brojači, zastavice, mutex, uslovne promenljive | < 1 KiB |
| **ukupno** | **≈ 109 KiB, granica 128 KiB** |

Zato je ranija cifra od 48 KiB netačna i ovim je zamenjena. Test: `tracemalloc` vrh ≤ 128 KiB po aktivnoj sesiji pri 100.000 odbijanja i 300 timeline-ova.

**Rezerva na granici od 256 KiB:** zapisi podataka (`RANGE`, `ENVELOPE` iz reda) smeju do **240 KiB**; poslednjih **16 KiB** je rezervisano za kontrolne zapise (`FLAG`, `ENVELOPE` iz tabele pri zatvaranju do 12 KiB, `CLOSED`). Kad se dostigne 240 KiB: postavlja se `OVERFLOW` (upisuje se u rezervu), dalji događaji ostaju samo u tabeli envelope-a u memoriji. Ako ni rezerva ne može da se upiše (pun disk), odsustvo `CLOSED`/`feed_closed` daje `unverified` (I6).

## 15. Kompatibilnost API polja

Nova polja su **dodata** uz postojeća; nijedno postojeće se ne preimenuje, ne uklanja i ne menja tip ni vrednost. **Odgovor kao celina nije bajt-identičan** nakon dodavanja (netačna ranija tvrdnja je ispravljena u kriterijumu 11). Provera: zlatno poređenje postojećih polja uz izuzimanje novih. **Nije potvrđeno** da svi potrošači (Clipper, Channel Manager, administratorski frontend) tolerišu nepoznata polja u odgovoru (`extra="forbid"` postoji u kontrolnom sloju za sopstvene modele, ne dokazano za DVR odgovore): popis potrošača i provera tolerancije su deo F1 pre uključivanja.

## 16. Dodatni testovi pada procesa (F1)

Failpoint hook (`KLIPER_FAILPOINT=<ime>` samo u test sklopu, `os._exit(137)`) na svakom trajnom koraku: S2, S3, S4, S6 (pre i posle commit-a), E1, E3 (pre i posle `fdatasync`), E5 (pre i posle commit-a), plus „rok istekao pa `CLOSED` pa pad“ (A2.6) uz veštački blokiran `fdatasync`. Svaki red tabele iz odeljka 12 je jedan test; očekivano stanje čitaoca se poredi tačno. Nad svakim ostatkom čitalac se pokreće dvaput (rezultat je isti: čitalac ne piše).
