# ADAPTER-1 F2 — predlog dizajna (razdvajanje SQLite kataloga)

**Status: PREDLOG za nezavisnu reviziju (dopunjen odlukama vlasnika, odeljak 11), ništa nije implementirano; implementacija F2 nije odobrena.** F2 se ne implementira do nezavisnog prihvatanja ovog dizajna. Osnova: [adapter1-corrected-design.md](adapter1-corrected-design.md) (prihvaćen na `dcbdd78`, odeljci 4, 6, 7, 8) i F1 spojen u `feature/local-media-pipeline` (`8427130`). Van opsega: F3 (retencija, zakup eksporta), produkcioni adapter, VM, ISO, deployment, radni server, `main`.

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

Pad posle koraka N: `--resume` nastavlja od N+1 (dokaz `kill -9` posle svakog koraka konvergira, uključujući pad usred koraka 6). Pad pre koraka 5: Original je netaknut, legacy raspored radi posle `--abort`.

**Rollback je `--merge-back` i obavezan je u prvom prihvaćenom F2 izdanju** (odluka vlasnika 3 i 4): `split_catalog` ne sme da izvrši korak 7 (marker `LAYOUT`, posle kog su dozvoljeni novi upisi u Proxy fajl) u izdanju u kome `--merge-back` nije implementiran, testiran i nezavisno prihvaćen. `--abort` važi samo **pre** koraka 5 (nema novih upisa). Destruktivan rollback nije standardna procedura: `--discard-after-split` **ne postoji** u prvom izdanju. Kriterijumi rollbacka su u odeljku 11.4.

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

Osnovni model: Original ima **rezervisan** kapacitet `Q − P` i prioritet (`Q` = `quota_bytes`, `P` = `proxy_quota_bytes`); Proxy sprovodi sopstvenu kvotu `P` samostalno; recorder čita samo mali fajl `proxy_usage`; dnevnik se računa u Original (F1). Ukupno je meko, tvrdu granicu daje `statvfs`. Mora se razlikovati: (a) Proxy kvota premašena → Proxy odbija prijem (`quota_exceeded`), Original nastavlja; (b) greška Proxy baze → Proxy odbija prijem (`store_unavailable`), Original nastavlja; (c) stvarni `ENOSPC` → izolovani `tmpfs` test, ponašanje po F1 (dnevnik `PERSIST_FAILED`, bez lažnog ACK-a). Ne obećava se nastavak snimanja ako Original nema prostora. Ugovor vlasništva, validacije, zastarelih podataka i rollbacka je u odeljku 11.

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
8. **Ugovor kvote (odeljak 11.1–11.3):** validacija pragova odbija svaki nevažeći skup vrednosti pri učitavanju; test zastarelog/nedostajućeg/oštećenog `proxy_usage` (0 s / 30 s / 5 min / nema fajla / pokvaren sadržaj / `revision` unazad): Original nikad ispod rezerve `Q − P`, nijedna `record()` ne čeka zbog `proxy_usage`; Proxy sa nečitljivim Originalom odbija prijem, ne snimanje.
9. **Rollback (odeljak 11.4):** svi kriterijumi 11.4 uključujući round-trip i pad (`kill -9`) posle svakog koraka `--merge-back`.
10. **Bez novih REST ruta:** razlika skupa ruta pre/posle je prazna; Clipper ne dobija put do kataloga ni kvota.
11. **CI:** `dvr`, `postgres`, `integration` zeleni na prihvaćenom SHA.

## 9. Rizici i otvorena pitanja

- **R1** `ATTACH`/`DROP` u koraku 6 je jedini destruktivni korak; zato rezervna kopija (korak 2) i redosled 5 → 6 → 7.
- **R2** Strane ključeve nema ko da proveri; reconciliation ih zamenjuje, ali dozvoljava kratak prozor siročadi (označava se, ne briše).
- **R3** API čita dva fajla bez zajedničke transakcije: odgovor može videti Proxy red za sesiju koja se menja u međuvremenu; prihvatljivo jer su polja nezavisna (`proxy_media` ≠ `original_media`).
- **R4** SQLite WAL na ciljnom fajl-sistemu (`flock`, `fsync` direktorijuma) nije izmeren na radnom serveru i ne sme se meriti tamo; merenje lokalno ili u našem Compose projektu.
- **Zatvorena pitanja:** ime Original fajla (D-F2-1), obaveznost `--merge-back` i vlasnik `proxy_quota_bytes` (odluke vlasnika, odeljak 11). **Otvoreno:** tačni podrazumevani brojevi iz 11.2 (podrazumevana vrednost `P`, minimalna rezerva Originala, rokovi svežine `proxy_usage`) predloženi su ovde i čekaju potvrdu pri reviziji.

## 10. Plan isporuke (posle prihvatanja dizajna)

F2.1 šema i `ProxyStore` na posebnom fajlu iza `LAYOUT` (legacy ostaje podrazumevan) → F2.2 `split_catalog` **sa `--merge-back`** (bez njega korak 7 se ne izvršava) + testovi pada → F2.3 API/archiver čitanje iz dva fajla + zlatno poređenje → F2.4 kvote i `proxy_usage` → F2.5 reconciliation i merenje izolacije. Svaka podfaza je zaseban draft PR sa pre/posle dokazom.

## 11. Dopuna: odluke vlasnika i ugovori

### 11.0 Odluke vlasnika (potvrđene)

| # | Odluka |
|---|---|
| D-F2-1 | Original zadržava `catalog.sqlite3`; Proxy koristi zaseban `proxy.sqlite3` |
| D-F2-2 | `--merge-back` je obavezan u prvom prihvaćenom F2 izdanju, pre odobravanja migracije koja dozvoljava nove upise |
| D-F2-3 | Rollback čuva sve validne nove upise; destruktivni rollback nije standardna procedura |
| D-F2-4 | Vlasnik konfiguracione politike `proxy_quota_bytes` je administrator Engine-a |
| D-F2-5 | Proxy proces samostalno sprovodi svoju kvotu |
| D-F2-6 | Original DVR ima rezervisani kapacitet i prioritet |
| D-F2-7 | Clipper ne upravlja internim SQLite katalozima niti direktno menja kvote |
| D-F2-8 | Bez novih REST ruta u okviru ove dopune (ni u F2 dizajnu) |

### 11.1 Vlasništvo konfiguracije kvote

- **Jedini izvor** je owner-only JSON fajl `Settings` (`dvr/settings.py`, `private_file`) koji uređuje administrator Engine-a. Novo polje `proxy_quota_bytes` (ceo broj bajtova). Ne postoji REST ruta, CLI zastavica ni Clipper poziv koji ga menja (D-F2-4, D-F2-7, D-F2-8).
- Menja se samo izmenom fajla i **restartom** procesa; vruće ponovno učitavanje nije deo F2 (jedan trenutak važenja po procesu, manje stanja za proveru).
- Recorder, API, archiver i Proxy učitavaju isti fajl. Proxy objavljuje vrednost koju koristi u `proxy_usage` (polje `proxy_quota_bytes`); recorder pri neslaganju upisuje upozorenje i **koristi svoju** vrednost za rezervu Originala (Original ne zavisi od tuđe konfiguracije).
- Ako polje nedostaje, važi **zatečeno ponašanje**: `P = floor(0.95 · Q)` (postojeći `QUOTA_SHARE` u `proxy_store.py`), pa postojeće instalacije i testovi rade bez izmene konfiguracije.
- Clipper ne vidi i ne menja kvote; kvota nije deo Contract v2.0 poruka.

### 11.2 Validacija pragova (pri učitavanju; nevažeće vrednosti odbijaju start sa jasnom greškom)

| Pravilo | Obrazloženje |
|---|---|
| `proxy_quota_bytes` je `int`, ne `bool`, `0 ≤ P < Q` | `P = Q` ukinuo bi rezervu Originala; `P = 0` znači da Proxy ne prima ništa (dozvoljeno, eksplicitno) |
| rezerva Originala `Q − P ≥ max(min_free_bytes, 5% Q)` (predlog) | Original uvek ima prostor za svoj rad; dno 5% Q poklapa se sa zatečenim ponašanjem |
| `min_free_bytes ≥ 0`, `Q > 0` (postojeće) | nepromenjeno |
| `P` se ne sme smanjiti ispod trenutne Proxy upotrebe bez upozorenja | start je dozvoljen (Proxy samo odbija nove prijeme dok upotreba ne padne); upozorenje u dnevniku |
| ostala polja i dalje prolaze postojeće provere | bez izmene |

Predložene brojke (5% Q, rokovi u 11.3) su **predlog** za reviziju.

### 11.3 Ponašanje pri zastarelim `proxy_usage` podacima

Fajl `proxy_usage` (mali JSON, ≤ 4 KiB, upis `tmp` + `rename`, trajnost nije potrebna jer se izvodi iz `proxy_accounting`): `{schema, revision, proxy_bytes, proxy_quota_bytes, written_us}`. Proxy ga osvežava posle commit-a ingesta (najviše jednom u sekundi) i najmanje svakih 5 s u mirovanju. Recorder ga čita **neblokirajuće**, keširano, u već postojećoj periodičnoj proveri prostora (ne po paketu), nikad ne drži bravu i ne otvara bazu.

| Stanje fajla | Tumačenje (recorder) | Efekat na Original |
|---|---|---|
| svež (`age ≤ 30 s`), `revision` ne opada | `proxy_bytes` je mera | Original sme da pozajmi neiskorišćeni deo `P` (do `Q − proxy_bytes`), nikad ispod `Q − P` |
| zastareo (`age > 30 s`), nedostaje, nečitljiv, pokvaren, nepoznata `schema`, ili `revision` opada | **konzervativno**: pretpostavi se `proxy_bytes = P` | Original ima tačno rezervu `Q − P`; nema pozajmice, **ali ni blokade**: rezerva je uvek njegova |
| Proxy proces ne radi | isto kao zastareo | isto |

Pravila: (1) zastarelost **nikad** ne smanjuje Originalu kapacitet ispod `Q − P` i nikad ne zaustavlja `record()`; (2) čitanje nikad ne baca izuzetak ka recorder niti (greška = zastareo); (3) prelazak svež↔zastareo se beleži u dnevnik najviše jednom po prelazu; (4) **Proxy se ponaša suprotno (odbija pri sumnji):** pre prijema proverava `proxy_bytes + dolazni ≤ P`, ukupno `proxy_bytes + original_bytes (RO čitanje) + dolazni ≤ Q` i `statvfs`; ako Original nije čitljiv ili podatak o njegovoj upotrebi je stariji od 30 s, odbija `store_unavailable`. Time Original ima prioritet (D-F2-6), a Proxy sprovodi sopstvenu kvotu samostalno (D-F2-5).

### 11.4 Kriterijumi rollbacka (`--merge-back`)

Rollback je prihvatljiv samo ako ispunjava **sve**:
1. **Bez gubitka:** svaki red `proxy_epochs`, `proxy_segments`, `proxy_generations`, `proxy_losses`, `proxy_drops`, `proxy_conflicts` upisan posle koraka 7 postoji u Originalu posle povratka; poređenje po heš-u reda po tabeli, broj redova i ključevi isti.
2. **Bajtovi:** zbir `proxy_segments` (TS + mapa) jednak je `proxy_accounting.bytes` pre povratka i izračunatoj vrednosti posle.
3. **Nevažeći redovi se ne gube tiho:** red bez sesije u Originalu (siroče) prelazi u karantin tabelu `proxy_orphans` u Originalu i prijavljuje se u izveštaju; ništa se ne briše.
4. **Fajl se ne uništava:** `proxy.sqlite3` se premešta u `proxy.sqlite3.merged-<UTC>` i ostaje do ručnog brisanja administratora; alat ga nikad ne briše.
5. **Pad-bezbedno i idempotentno:** `MERGE.pending` marker, svaki korak beleži napredak, `--resume` konvergira posle `kill -9` u svakom koraku; `LAYOUT` se uklanja tek posle verifikacije.
6. **Isključivost:** radi samo dok nijedan proces ne drži katalog (`flock` na `catalog.lock`), inače odbija.
7. **Round-trip:** razdvajanje → novi upisi → `--merge-back` → ponovno razdvajanje daje isto stanje (heš po tabeli) kao pre povratka.
8. **Kompatibilnost posle povratka:** API odgovori i HLS izlaz za sesije sa Proxy podacima bajt-za-bajt isti pre i posle; legacy raspored radi.
9. **Original DVR segmenti i feed dnevnici** (`feed-*.journal`) se ne diraju; za legacy tabelu `proxy_feed_events` ponašanje je kao u prihvaćenom dizajnu (konzervativan `unconfirmed/rolled_back`).
10. **Bez destruktivnog puta:** nema `--discard-after-split`; jedini destruktivni korak celog toka je korak 6 migracije, koji ide posle verifikovane kopije (korak 2) i atomske zamene (korak 5).

### 11.5 Bez novih REST ruta

Ova dopuna i F2 uvode nula novih ruta. Postojeće rute i polja ostaju (zlatno poređenje); kvota i stanje kataloga se ne izlažu novim putem, a Clipper (D-F2-7) komunicira samo postojećim API-jem i Contract v2.0.
