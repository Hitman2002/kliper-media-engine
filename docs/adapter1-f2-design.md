# ADAPTER-1 F2 — predlog dizajna (razdvajanje SQLite kataloga)

**Status: PREDLOG za nezavisnu reviziju, ništa nije implementirano.** F2 se ne implementira do nezavisnog prihvatanja ovog dizajna. Osnova: [adapter1-corrected-design.md](adapter1-corrected-design.md) (prihvaćen na `dcbdd78`, odeljci 4, 6, 7, 8) i F1 spojen u `feature/local-media-pipeline` (`8427130`). Van opsega: F3 (retencija, zakup eksporta), produkcioni adapter, VM, ISO, deployment, radni server, `main`.

## 1. Zašto F2 (stanje u kodu, F1 spojen)

F1 je uklonio blokiranje recordera evidencijom feed događaja. Ostaje **zajednički fajl**: `catalog.sqlite3` (WAL, `synchronous=FULL`, `busy_timeout` 5 s) otvaraju recorder (`recorder.py:139`), API (`api.py:70,76`) i archiver (`archiver.py:116,153`), a `ProxyStore` radi na istoj konekciji kao `Catalog` i u istom fajlu drži `proxy_epochs`, `proxy_segments`, `proxy_conflicts`, `proxy_generations`, `proxy_losses`, `proxy_drops`. Transakcija Proxy strane (ingest, `BEGIN IMMEDIATE`) drži jedinu pisarsku bravu fajla, pa upis segmenta Originala čeka koliko ona traje (kontrola `test_the_shared_lock_stalls_both_observers_alike_F2_remains`). Dodatno: `proxy_*` tabele imaju strane ključeve na `sessions(id)`, a API (`api.py:133,422,497,590`) spaja ih sa `sessions` u istoj konekciji.

**Cilj F2:** nijedna Proxy transakcija, ni njen pad ni njeno zaključavanje, ne može da uspori ili zaustavi upis Originala. Original DVR segmenti, HLS izlaz, Contract v2.0 i PTS/UTC model ostaju bajt-za-bajt isti.

## 2. Ciljni raspored

| Fajl | Jedini pisac | Sadržaj |
|---|---|---|
| `catalog.sqlite3` (Original; logički „`original.sqlite3`“ iz prihvaćenog dizajna) | recorder, archiver (strana Originala), API komande | `sessions`, `segments`, `timelines`, `events`, `operations`, `recorders`, legacy `proxy_feed_events` (samo čitanje), nova `catalog_meta` |
| `proxy.sqlite3` (novo) | samo `ProxyStore` | `proxy_epochs`, `proxy_segments`, `proxy_conflicts`, `proxy_generations`, `proxy_losses`, `proxy_drops`, nova `proxy_accounting` (bajtovi, `revision`, `archive_needed`, `orphan`), nova `recording_refs` (keš identiteta sesije) |
| `proxy_usage` (mali fajl) | `ProxyStore` (atomski `rename`) | ukupni Proxy bajtovi i `revision`; recorder čita samo ovaj fajl, ne bazu |
| `LAYOUT`, `LAYOUT.pending` | alat `split_catalog` | marker rasporeda (odeljak 4) |

**Odluka D-F2-1 (POTVRĐENA od vlasnika):** Original DVR katalog zadržava fizičko ime `catalog.sqlite3`; Proxy dobija zaseban `proxy.sqlite3`. „`original.sqlite3`“ u prihvaćenom dizajnu je samo logičko ime. Fizičkog preimenovanja nema, pa ni koraka migracije za njega.

Pravila: (1) niko ne piše u tuđ fajl; (2) tuđ fajl se čita samo `mode=ro`; (3) recorder nit nikad ne otvara `proxy.sqlite3` i ne koristi `ATTACH`; (4) `ATTACH` samo u offline alatima (migracija, reconciliation), jedan proces; (5) strani ključevi preko fajlova se ukidaju, a zamenjuju ih provera postojanja sesije pri prijemu (RO), `recording_refs` i reconciliation.

## 3. Izmene koda po komponentama

- **`dvr/catalog.py`:** `proxy_*` SCHEMA/MIGRATION izlaze iz Originala; pri otvaranju posle razdvajanja Original nema nijednu `proxy_*` tabelu osim legacy `proxy_feed_events`.
- **`dvr/proxy_store.py`:** otvara sopstvenu konekciju na `proxy.sqlite3`; Original čita preko RO konekcije (postojanje sesije, granice originala i UTC kotva pri prijemu, kao i danas). Ingest je **jedna** transakcija jednog fajla: `proxy_segments` + `proxy_accounting(bytes += n, revision += 1, archive_needed = 1)`. ACK ostaje „posle trajnog TS + mape + kataloga“, samo što je katalog Proxy fajl. Prijem odbija `original_unavailable` ako je Original nedostupan (RO).
- **`dvr/api.py`:** upiti koji spajaju `proxy_*` i `sessions` postaju dva upita (Original RW/RO, Proxy RO) sastavljena u kodu. `proxy_media` se prikazuje samo ako je `original_media` dostupan ili arhiviran. Nedostupna Proxy baza daje `proxy_media: none` uz razlog, nikad grešku za Original polja. Postojeća polja zadržavaju ime, tip i vrednost (zlatno poređenje).
- **`dvr/archiver.py`:** poredi `proxy_accounting.revision` (RO) sa vlastitim `sessions.proxy_revision_archived` i sam menja `archive_state` u Originalu; ne piše u Proxy fajl.
- **`dvr/recorder.py` / `segmenter.py`:** čita samo `proxy_usage` (bez SQLite). Nijedna druga promena na recorder niti.
- **Novo:** `dvr/split_catalog.py` (migracija, `--resume`, `--abort`, `--merge-back`), `dvr/reconcile.py`.

## 4. Migracija bez gubitka (sa padom u svakom koraku)

`LAYOUT` je dvofazan (prihvaćen dizajn, odeljak 6). Stanje pri startu: nema fajlova → legacy (jedan fajl, današnje ponašanje); samo `LAYOUT.pending` → **odbij start** i traži `--resume` ili `--abort` (ne pogađa); `LAYOUT` → razdvojeno.

Koraci (svaki idempotentan, napredak se beleži u `LAYOUT.pending` sa kontrolnim zbirovima; **recorder je zaustavljen** za vreme migracije, nema onlajn migracije):
1. **Zaključaj i potvrdi:** nijedan proces ne drži katalog (`flock` na `catalog.lock`), `PRAGMA wal_checkpoint(TRUNCATE)`, `integrity_check`.
2. **Rezervna kopija:** `VACUUM INTO` ili `sqlite3 .backup` u `catalog.pre-split.sqlite3` + SHA-256 (ostaje do ručnog brisanja).
3. **Izgradnja** `proxy.sqlite3.building`: kopija `proxy_*` redova (`ATTACH` samo ovde), izračun `proxy_accounting` iz `proxy_segments`, `recording_refs`.
4. **Verifikacija:** broj redova i zbirovi po tabeli, `bytes` = zbir `proxy_segments`, `integrity_check` oba fajla.
5. **Zamena:** atomski `rename` `proxy.sqlite3.building` → `proxy.sqlite3`, `fsync` direktorijuma.
6. **Uklanjanje `proxy_*` iz Originala** (`DROP TABLE` u jednoj transakciji, `foreign_keys` isključeni) tek posle koraka 5.
7. **Marker:** `LAYOUT.pending` → `LAYOUT` (`rename` + `fsync` direktorijuma). Tek tada start radi u razdvojenom rasporedu.

Pad posle koraka N: `--resume` nastavlja od N+1 (dokaz `kill -9` posle svakog koraka konvergira, uključujući pad usred koraka 6). Pad pre koraka 5: Original je netaknut, legacy raspored radi posle `--abort`. **Rollback `--merge-back`** (i posle novih upisa): `proxy_*` redovi vraćaju se u Original, `proxy_accounting` se odbacuje (bajtovi se sabiraju), dnevnici ostaju fajlovi; za legacy tabelu se piše konzervativan `unconfirmed/rolled_back` događaj po sesiji sa nečistim dnevnikom; odbija da prepiše noviji fajl bez `--discard-after-split`. `end_digest` se ne dira.

## 5. Crash recovery i reconciliation

`dvr reconcile` (idempotentan, nikad ne briše bez izveštaja, jedan proces, `ATTACH` samo ovde):

| Stanje | Postupak |
|---|---|
| Proxy red za sesiju koje nema u Originalu | `orphan` u `proxy_accounting`, izveštaj, bez automatskog brisanja |
| Original završen, Proxy generacija `STARTING/RUNNING` | postojeći put: istek zakupa → `UNKNOWN` (`recover_generations`) |
| `archive_needed = 1`, archiver pao | archiver pri startu čita zastavicu; idempotentno |
| `proxy_accounting.bytes` ≠ zbir `proxy_segments` | preračun iz `proxy_segments` (jedna transakcija) |
| `proxy_usage` zastareo ili nedostaje | ponovo se izvodi iz `proxy_accounting` |
| `recording_refs` razlikuje se od Originala | osvežava se iz Originala |
| Feed dnevnik `open` posle pada | `unverified: restart` (F1, ne menja se) |

Pad Proxy procesa usred ingesta: transakcija jednog fajla je ili cela ili je nema; parovi na disku bez reda se čiste po postojećem pravilu (ACK tek posle trajnog kataloga).

## 6. Kvote

Original ima **rezervisan** kapacitet `Q − proxy_quota_bytes` i prioritet. Proxy ima sopstveni limit i **nezavisan** `proxy_accounting`. Recorder čita samo `proxy_usage`; ako je fajl star ili nedostaje, računa konzervativno (poslednja poznata vrednost + rezerva), nikad ne blokira. Dnevnik se računa u Original (F1). Ukupno je meko; tvrdu granicu daje `statvfs`. Mora se razlikovati: (a) Proxy kvota premašena → Proxy odbija prijem (`quota`), Original nastavlja; (b) greška Proxy baze → Proxy odbija prijem (`store_unavailable`), Original nastavlja; (c) stvarni `ENOSPC` → izolovani `tmpfs` test, ponašanje po F1 (dnevnik `PERSIST_FAILED`, bez lažnog ACK-a). Ne obećava se nastavak snimanja ako Original nema prostora.

## 7. Kompatibilnost

Contract v2.0 poruke i `proxy/contract-v2.schema.json` bez izmene; UTC/PTS mapiranje i HLS izlaz bajt-za-bajt isti; Original segmenti bajt-za-bajt isti; `proxy.dvr_loss_probe` bez izmene; API polja zadržavaju ime, tip i vrednost; legacy sesije (jedan fajl, bez dnevnika) čitaju se kao `unverified: legacy`. Raspored bez `LAYOUT` radi kao danas (kompatibilnost unazad dok vlasnik ne odluči o migraciji).

## 8. Kriterijumi prihvatanja F2

1. **Izolacija:** zaključavanje **Proxy** baze 0 / 350 ms / 3 s / 7 s / 30 s / nedostupna → Original bez gubitka kadrova i segmenata; razlika naspram kontrole ≤ 20 ms; test „zajednička brava“ iz F1 prelazi iz „F2 ostaje“ u „zatvoreno“.
2. **Autorizator:** na Original fajlu nijedan upis iz `ProxyStore` koda; `ProxyStore` nikad ne otvara Original RW.
3. **Migracija:** `kill -9` posle svakog koraka 1–7 konvergira (`--resume`), `LAYOUT.pending` bez `LAYOUT` odbija start, `--abort` pre koraka 5 vraća legacy, zbirovi redova i bajtova isti pre i posle.
4. **Rollback:** `--merge-back` posle novih Proxy upisa čuva sve; odbija prepisivanje novijeg fajla.
5. **Reconciliation:** svaki red tabele iz odeljka 5.
6. **Kvote:** razlikovanje (a)/(b)/(c); `ENOSPC` u izolovanom `tmpfs`.
7. **Kompatibilnost:** zlatno poređenje HLS/mape/API (bez novih polja bajt-za-bajt), šema ugovora, `dvr_loss_probe`, 271 postojeći DVR testovi, A1/A2 dnevnik (102 crash probe iz revizije F1.4) bez regresije, memorija ≤ 131.072 B.
8. **CI:** `dvr`, `postgres`, `integration` zeleni na prihvaćenom SHA.

## 9. Rizici i otvorena pitanja

- **R1** `ATTACH`/`DROP` u koraku 6 je jedini destruktivni korak; zato rezervna kopija (korak 2) i redosled 5 → 6 → 7.
- **R2** Strane ključeve nema ko da proveri; reconciliation ih zamenjuje, ali dozvoljava kratak prozor siročadi (označava se, ne briše).
- **R3** API čita dva fajla bez zajedničke transakcije: odgovor može videti Proxy red za sesiju koja se menja u međuvremenu; prihvatljivo jer su polja nezavisna (`proxy_media` ≠ `original_media`).
- **R4** SQLite WAL na ciljnom fajl-sistemu (`flock`, `fsync` direktorijuma) nije izmeren na radnom serveru i ne sme se meriti tamo; merenje lokalno ili u našem Compose projektu.
- **Pitanja za vlasnika:** da li je `--merge-back` obavezan u prvom izdanju ili samo `--abort`; ko je vlasnik pragova `proxy_quota_bytes`.

## 10. Plan isporuke (posle prihvatanja dizajna)

F2.1 šema i `ProxyStore` na posebnom fajlu iza `LAYOUT` (legacy ostaje podrazumevan) → F2.2 `split_catalog` + testovi pada → F2.3 API/archiver čitanje iz dva fajla + zlatno poređenje → F2.4 kvote i `proxy_usage` → F2.5 reconciliation i merenje izolacije. Svaka podfaza je zaseban draft PR sa pre/posle dokazom.
