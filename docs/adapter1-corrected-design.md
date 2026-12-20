# ADAPTER-1 · korigovani dizajn (zamenjuje pomoćnu nit koja piše u Original katalog)

Stanje: **dizajn za nezavisnu potvrdu**, bez izmene koda. Zamenjuje odeljke 3–4, 11 i 20 dokumenta [adapter1-nonblocking-feed.md](adapter1-nonblocking-feed.md) (b8e94b3 / f1d99c9); ostali odeljci ostaju osim gde je ovde navedeno. PR #16 je spojen (`b5fb75c`); implementacija počinje tek posle GO za ovaj dokument.

## 0. Zašto se menja

Revizija je odbila dizajn u kome flusher (Proxy strana) piše `proxy_feed_events` u `original.sqlite3`: to je konkurentan pisac u kritičnoj putanji Original kataloga. `busy_timeout` ograničava samo **čekanje na sticanje** brave; **već stečenu** bravu drži pisac koliko hoće, pa 50 ms rok flushera ne garantuje ništa o tome koliko dugo drži ključ. Zaključak: evidencija gubitaka Proxy grane **ne sme da prolazi kroz SQLite bravu Originala uopšte**.

## 1. Principi

1. U `original.sqlite3` pišu samo vlasnici originalnih podataka (recorder, archiver original-strane, API komande); **nijedan Proxy-vezan pisac**. Provera: `sqlite3.set_authorizer` + test.
2. Evidencija gubitaka feed-a je **odvojeni trajni dnevnik** (`feed.journal`, po sesiji) sa **jednim sopstvenim piscem** i bez ijedne SQLite brave.
3. Tvrdnja „evidencija je potpuna“ je **pozitivna i monotona**: nastaje samo iz potvrđenog `OPEN … CLOSED`, a kasniji zapis je ne može poništiti niti je dobiti.
4. Original DVR nikad ne čeka Proxy: recorder samo ubacuje u ograničen red u memoriji.

## 2. Komponente

**2.1 Oznaka u Originalu (očekivana evidencija).** Kolone `sessions.feed_expected` (0/1), `feed_token` (16 B slučajno), `feed_journal` (relativna putanja). Upisuje ih **recorder u transakciji koju ionako radi** (zatvaranje sledećeg segmenta): bez dodatnog upisa i bez čekanja. **Kapija početka feed-a:** posmatraču se ne nudi nijedan blok dok nisu istovremeno tačni (a) oznaka potvrđena u commit-u i (b) `OPEN` u dnevniku trajan (fsync). Do tada ostaje postojeće stanje `attach_pending`; epoha za Proxy počinje na prvom ključnom kadru **posle** kapije, pa pre toga Proxy ništa ne duguje, a ništa se ne gubi. Sesija bez oznake ima `proxy_loss_evidence = not_applicable` (nikad „complete“).

**2.2 Dnevnik `feed.journal`** (u direktorijumu sesije, pored originalnih segmenata; broji se u kvotu Originala, ograničen na 256 KiB po sesiji).
- Zaglavlje: magija, `session_id`, `feed_token`, `created_us`, verzija.
- Zapisi fiksne dužine (48 B), svaki sa `crc32` ulančanim na prethodni (otkriva prekid i krnji rep): `OPEN`, `RANGE(timeline, kind, reason, from_pts, to_pts)`, `ENVELOPE(timeline, min_pts, max_pts, count)`, `FLAG(bit)`, `CLOSED(broj zapisa, crc lanca)`.
- Pisac: **jedna nit** unutar recorder procesa, drži `flock(LOCK_EX)` na fajlu (garancija jednog pisca i detekcija mrtvog pisca), `O_APPEND`, grupiše zapise i radi `fdatasync` po grupi. Nijedan drugi proces ne piše, osim oporavka posle pada (odeljak 2.5), koji dobija bravu tek kad je stari pisac mrtav.

**2.3 Memorijski red (ograničen).** Najviše **1024 zapisa × 48 B ≈ 48 KiB** po sesiji. Recorder nit radi samo `append` pod mutex-om nad memorijom, O(1), bez I/O. Spajanje je dozvoljeno **samo** (i) unutar **iste** timeline, (ii) istog `kind` i `reason`, (iii) dok se zapis još nije upisao. **Opsezi različitih timeline-ova se nikad ne spajaju.** Kad je red pun: opseg se širi samo unutar iste timeline kao `ENVELOPE` (razlog `coalesced`), trajni bit `OVERFLOW`; novi timeline za koji nema mesta (granica 256 praćenih timeline-ova) dobija samo trajni bit `UNVERIFIED` i brojač neevidentiranih događaja. Granica se širi samo u smeru „više je izgubljeno“.

**2.4 Monotona stanja.** Trajni bitovi: `OVERFLOW`, `SHUTDOWN_TIMEOUT`, `PERSIST_FAILED`, `UNVERIFIED`, `LATE_WRITE`. Čitalac računa stanje kao **OR svih FLAG zapisa** i nikad ga ne smanjuje. Pravilo potpunosti (jedino mesto gde nastaje „complete“): dnevnik ima ispravno zaglavlje čiji se `feed_token` poklapa sa Originalom, prvi zapis je `OPEN`, poslednji ispravan zapis je `CLOSED` sa tačnim lancem, iza `CLOSED` nema bajtova, nijedan bit nije postavljen, nema `ENVELOPE`. Sve ostalo je `unverified` sa razlozima. Posledice: (a) zakasneli upis posle `CLOSED` postavlja `LATE_WRITE` pri čitanju i ne može vratiti „complete“; (b) `CLOSED` koji stigne posle `SHUTDOWN_TIMEOUT` ne poništava bit; (c) nepostojanje `CLOSED` je samo po sebi `unverified`, pa ne treba ni jedan zapis da bi pad bio vidljiv.

**2.5 Zatvaranje, pad, restart.** `stop()` ima **jedan rok**: pisac prazni red; `CLOSED` se piše tek kad je red prazan, nijedan bit nije postavljen i poslednji `fdatasync` je potvrđen. Istek roka → pisac (ako može) upiše `SHUTDOWN_TIMEOUT`, **ne piše `CLOSED`**, i posle toga ne sme da ga napiše (zastavica pod istom bravom); gašenje se nastavlja. Pad procesa: dnevnik ostaje `OPEN` bez `CLOSED` → `unverified: restart`; oporavak (novi proces, `flock` uspeo) dodaje `FLAG(restart)`. Nedostupan ili pun disk: pisac broji `PERSIST_FAILED`, ostaje u memoriji do limita, zatim `OVERFLOW`; recorder to ne oseća.

**2.6 Ukinuto.** Tabela `proxy_feed_events` se više ne piše; ostaje samo za čitanje starih sesija (legacy), i čitalac je prikazuje kao `unverified: legacy` osim ako ne postoji dnevnik.

## 3. API: dve odvojene činjenice

Odgovor za sesiju ima **nezavisna** polja (jedno ne zaključuje drugo):

| Polje | Vrednosti | Izvor |
|---|---|---|
| `original_media` | `available`, `expired`, `purged`, `archived_only`, `missing`; uz `reason` | Original katalog + fajlovi |
| `proxy_media` | `available`, `partial`, `expired`, `none` | Proxy katalog (RO) |
| `proxy_loss_evidence` | `reliability`: `complete` \| `unverified` \| `not_applicable`; `reasons[]`; `ranges` | Original oznaka + dnevnik |

Dostupnost medija ne govori ništa o pouzdanosti evidencije gubitaka i obrnuto.

## 4. Kvota i Proxy accounting (iz odeljka 18, bez izmena smera)

Original ima **rezervisan** kapacitet `Q − proxy_quota_bytes` i prioritet; Proxy ima zaseban limit i **nezavisan** `proxy_accounting` u svom fajlu; recorder čita samo mali fajl `proxy_usage` (bez baze); dnevnik se računa u Original. Ukupno je meko, tvrdu granicu daje `statvfs`.

## 5. Aktivni eksport, brisanje, retencija, zakasneli Proxy upis

Prema zahtevu: **nove funkcije (retencija, zakup eksporta) su zasebna faza.** Do tada u kodu **ne postoji nijedno brisanje** (potvrđeno), pa nema trke. Invarijante koje faza ADAPTER-1 nosi: (i) Proxy prijem proverava dostupnost originala RO čitanjem i odbija `original_unavailable`; (ii) zakasneli Proxy upis za istekao original ne sme biti servisiran (API prikazuje `proxy_media` samo ako je `original_media` dostupan ili arhiviran); ostatak uklanja reconciliation; (iii) faza retencije mora uvesti `export_leases` i uslovni `UPDATE` u istoj transakciji pre prvog brisanja.

## 6. Migracija bez gubitka u slučaju pada (ako se menja raspored)

`LAYOUT` je dvofazan: `LAYOUT.pending` (plan, kontrolni zbirovi, korak) → izgradnja → verifikacija → atomski `rename` u `LAYOUT` + `fsync` direktorijuma. Stanje pri pokretanju: nema fajlova → legacy; samo `.pending` → **odbij start** i traži `split_catalog --resume|--abort` (ne pogađa); `LAYOUT` → razdvojeno. Svaki korak je idempotentan i beleži napredak, pa pad bilo gde nastavlja. Rollback posle novih upisa: `--merge-back` (proxy tabele nazad, bajtovi sabrani, dnevnici ostaju fajlovi; za legacy tabelu se piše konzervativan `unconfirmed/rolled_back` događaj po sesiji sa nečistim dnevnikom); odbija da prepiše noviji fajl bez `--discard-after-split`. `end_digest` se ne dira.

## 7. Faze (prioritet: izolacija snimanja Originala)

| Faza | Sadržaj | Napomena |
|---|---|---|
| **F1** | dnevnik + red + oznaka u Originalu + kapija + API polja | rešava ADAPTER-1; uklanja Proxy-vezano pisanje iz Original kataloga i sa recorder niti. Dok ProxyStore deli fajl sa Originalom, njegove transakcije još mogu da drže bravu (to rešava F2) |
| **F2** | razdvajanje kataloga, `proxy_accounting`, `proxy_usage`, kvota, migracija/rollback/reconciliation | pre produkcionog adaptera |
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
11. **Contract v2.0 i vreme:** poruke, `proxy/contract-v2.schema.json`, UTC/PTS mapiranje i HLS/API izlaz bajt-za-bajt isti; `proxy.dvr_loss_probe` bez izmene; segmenti originala bajt-za-bajt isti kao pre.

**F2** (dodatno): migracija sa padom posle svakog koraka (`kill -9`) konvergira; `LAYOUT.pending` bez `LAYOUT` odbija start; rollback posle novih upisa (merge-back) čuva sve; reconciliation za svako stanje iz odeljka 12 starog dokumenta; zaključavanje **Proxy** baze 350 ms / 3 s / 7 s / 30 s / nedostupna → Original bez gubitka kadrova i segmenata; razlika Proxy kvote, izolovane greške Proxy baze i stvarnog `ENOSPC`; zlatni izlaz.

## 9. Šta je potvrđeno, a šta nije

**Potvrđeno (kod i merenja):** `_feed_event` je sinhron upis na recorder niti (čekanja 0,005 / 0,436 / 3,04 / 5,008 s); tiha lažna kompletnost pri 7 s (≈0,92 s bez traga); zajednički katalog zaustavlja original koliko traje tuđa brava; ne postoji brisanje snimaka ni zakup eksporta.
**Nije potvrđeno (obaveza F1 da izmeri):** cena `fdatasync` grupe i ponašanje pod opterećenjem diska (nema uticaja na recorder nit po dizajnu, ali se meri); `flock` na ciljnom fajl-sistemu; da 256 KiB / 256 timeline-ova pokriva realne sesije.
**Granica:** dnevnik ne može dokazati da je Proxy *primio* podatke, samo šta Original *nije uspeo da ponudi ili je Proxy odbio*; potvrda prijema ostaje u Proxy `ACK` evidenciji (`proxy_losses`).
