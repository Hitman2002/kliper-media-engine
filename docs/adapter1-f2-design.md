# ADAPTER-1 F2 — dizajn razdvajanja SQLite kataloga (verzija 2, ispravke B1–B7)

**Status: PREDLOG za nezavisnu reviziju. Ništa nije implementirano; implementacija F2.1–F2.5 nije odobrena.** Ova verzija zamenjuje verziju na `cc066f9` (NO-GO, nalazi B1–B7). Osnova: F1 spojen u `feature/local-media-pipeline` (`8427130`), [prihvaćeni dizajn](adapter1-corrected-design.md) (`dcbdd78`). Proxy Contract v2.0, PTS/UTC model i Original DVR ostaju neizmenjeni. Van opsega: F3, produkcioni adapter, VM, ISO, deployment, radni server, `main`.

Nezavisni izveštaj (NO-GO, PR #30 `cc066f9`): `/home/stankovic/Documents/Codex/2026-12-21/kliper-drugi-deo/outputs/f2-design-review/Izvestaj.md` (SHA-256 `53f23e4f7ada8a64fe971f81948c8354e2828f394d65eae31a55f3c10a298aa5`). Reference na kod: stanje na `8427130` (`dvr/*` je isti na `19c25d6`).

| Nalaz | Odeljak ovog dokumenta |
|---|---|
| B1 evidencija zauzeća | [3](#3-b1--evidencija-zauzeća-prostora) |
| B2 stvarna izolacija blokada | [4](#4-b2--granica-neblokirajućeg-puta) |
| B3 vlasništvo nad podacima | [5](#5-b3--vlasništvo-nad-podacima-i-procesima) |
| B4 migracija i crash recovery | [6](#6-b4--protokol-migracije-i-oporavak) |
| B5 merge-back | [7](#7-b5--merge-back) |
| B6 kvote i prioritet | [9](#9-b6--kvote-i-prioritet-original-dvr-a) |
| B7 API kompatibilnost i fazne kapije | [10](#10-b7--kompatibilnost-i-fazne-kapije) |
| reconciliation (dopune B3/B5/B6) | [8](#8-reconciliation) |

Potvrđene odluke vlasnika koje ostaju na snazi: **D-F2-1** Original `catalog.sqlite3`; **D-F2-2** Proxy `proxy.sqlite3`; **D-F2-3** `--merge-back` obavezan pre migracije koja dozvoljava nove upise; **D-F2-4** administrator Engine-a određuje politiku `proxy_quota_bytes`; **D-F2-5** Proxy proces samostalno sprovodi svoju kvotu; **D-F2-6** Original ima prioritet i rezervisan kapacitet; **D-F2-7** Clipper ne upravlja internim katalozima ni kvotama; **D-F2-8** bez novih REST ruta; **D-F2-9** (nova) postojeći model ukupne kvote 0,95 Q ostaje podrazumevano ponašanje u legacy režimu radi kompatibilnosti, a aktiviranje split režima zahteva eksplicitno validiranu politiku Proxy kvote i garantovanu Original rezervu (odeljak 9.1 i 10.7); F1 ostaje prihvaćen.

## 1. Zašto F2 i stanje u kodu

F1 je uklonio blokiranje recordera evidencijom feed događaja. Ostaje zajednički fajl: `Catalog.__init__` otvara `catalog.sqlite3` u WAL režimu sa `timeout=5` i izvršava šemu (`catalog.py:69–77`), `Catalog.transaction()` počinje `BEGIN IMMEDIATE` (`:109–116`), a `ProxyStore.__init__` na istoj konekciji izvršava svoju šemu i migracije (`proxy_store.py:565–610`). Proxy ingest i recorder su dakle pisci istog fajla i dele jednu pisarsku bravu. F2 razdvaja fajlove tako da nijedna Proxy transakcija ne može da uspori upis Originala.

Činjenice iz koda na kojima dizajn počiva:

| # | Činjenica | Izvor |
|---|---|---|
| K1 | `sessions.bytes` povećava recorder u istoj transakciji u kojoj upisuje `segments` red (samo Original bajtovi) | `segmenter.py:685–705` |
| K2 | `sessions.bytes` povećava i `ProxyStore._commit` za TS + mapu proxy para, i u istoj transakciji vraća `archive_state` iz `archived` u `requested` | `proxy_store.py:1469–1473` |
| K3 | `Catalog.used_bytes()` = `SUM(sessions.bytes)`, dakle Original + Proxy; koriste ga `Segmenter._open` (recorder nit), `POST …/recording/start`, `GET /api/v1/storage` i `ProxyStore` pri prijemu | `catalog.py:159`, `segmenter.py:283`, `api.py:217,646`, `proxy_store.py:1242` |
| K4 | API `size_bytes` je `totals["bytes"]` = `SUM(segments.bytes)`, **samo Original**, ne `sessions.bytes` | `api.py:156`, `catalog.py:148–156` |
| K5 | Zatečeni Proxy limit: `used_total + payload + map > 0.95 · quota_bytes` → `quota_exceeded`; pre toga `storage.refusal(used)` (`quota_exceeded` ≥ `Q`, `low_disk_space`) | `proxy_store.py:1242–1246`, `storage.py:55–62` |
| K6 | `_conflict` sme da sačuva do 8 odbijenih parova po sesiji i **ne** uvećava `sessions.bytes` | `proxy_store.py:1481–1498` |
| K7 | Zaključavanje po sesiji `_lock(sid)`; nema globalne serijalizacije prijema | `proxy_store.py` |
| K8 | `Catalog` ne uključuje `PRAGMA foreign_keys=ON`; deklarisani `REFERENCES sessions(id)` se danas ne sprovode | `catalog.py:69–77` |
| K9 | API `create_app` i `store()` konstruišu `ProxyStore` (DDL/DML u konstruktoru), archiver `run_once` isto | `api.py:67–76,118–124`, `archiver.py:116` |
| K10 | `view()`: `proxy_media` ima samo `availability` (nema `reason`); `proxy_playlist()` vraća lokalni Proxy ako postoje redovi, inače postojeći `session.proxy_dvr_url` (spoljni URL) | `api.py:130–166` |
| K11 | Arhivski `session.json` sadrži ceo red `sessions` (uključujući `bytes`, `feed_*`) | `archiver.py:99–107` |
| K12 | Kodovi odbijanja koje Proxy već koristi: `quota_exceeded`, `low_disk_space`, `session_not_found`; prolazna greška skladišta (`OSError`/`sqlite3.Error`) se ponavlja do roka, zatim `storage_unavailable` | `proxy_store.py:621,1245`, `proxy_ingest.py:367–390` |
| K13 | Recorder ima samo `run/<channel>.lock` (jedan recorder po kanalu); ne postoji globalni protokol zaključavanja kataloga | `recorder.py:137–138` |
| K14 | `ProxyStore._ingest` zadržava validan, već objavljen kompletan par; `recover()` katalogizuje validne kompletne parove i čisti `.tmp-*` | `proxy_store.py:1196–1322,1517–1615` |

Cilj F2: nijedna Proxy transakcija, njen pad ni njeno zaključavanje ne usporava ni ne zaustavlja upis Originala; Original DVR segmenti, HLS izlaz, Contract v2.0 i PTS/UTC model ostaju bajt-za-bajt isti.

## 2. Ciljni raspored

| Fajl | Sadržaj |
|---|---|
| `catalog.sqlite3` (Original) | `sessions`, `segments`, `timelines`, `events`, `operations`, `recorders`, legacy `proxy_feed_events` (samo čitanje), nova `catalog_meta`, nova `proxy_orphans` (karantin, odeljak 7.6) |
| `proxy.sqlite3` (Proxy) | `proxy_epochs`, `proxy_segments`, `proxy_conflicts` (+ `bytes`), `proxy_generations`, `proxy_losses`, `proxy_drops`, nova `proxy_accounting`, nova `recording_refs`, nova `proxy_meta` |
| `proxy_usage` (mali JSON) | izvedeni snimak Proxy upotrebe za recorder (odeljak 4.3); ne sme se čitati na recorder niti |
| `LAYOUT`, `LAYOUT.pending`, `MERGE.pending`, `catalog.lock` | trajni markeri i kooperativna brava životnog ciklusa (odeljak 6) |

Fizičko ime Originala se ne menja (D-F2-1). Strani ključevi preko fajlova se ukidaju; oni ionako nisu sprovođeni (K8). Pravila o postojanju sesije su eksplicitna u odeljku 3.5.

## 3. B1 — evidencija zauzeća prostora

**Nalaz B1** (Izvestaj §1): `sessions.bytes` danas sadrži Original + Proxy; doslovni split bi ih sabrao dvaput (primer 600 + 200 MiB → 1.000 umesto 800 MiB), a rollback mora tačno jednom dodati Proxy bajtove.

### 3.1 Definicije i autoritativni izvori

| Veličina | Definicija | Autoritativni izvor | Keš |
|---|---|---|---|
| `O(sid)` | bajtovi Original segmenata sesije | `SUM(segments.bytes)` u `catalog.sqlite3` | `sessions.bytes` posle split-a |
| `X(sid)` | bajtovi Proxy parova sesije (TS + mapa) | `SUM(ts_bytes + map_bytes)` nad **svim** redovima `proxy_segments` u `proxy.sqlite3` (listovanim i nelistovanim) | `proxy_accounting.bytes` |
| `C(sid)` | bajtovi sačuvanih konfliktnih parova | `SUM(proxy_conflicts.bytes)` (nova kolona; za stare redove izmereno po fajlu pri migraciji, nepoznato = 0 uz stavku u izveštaju) | `proxy_accounting.overhead_bytes` |
| `Q_o` | Original logička upotreba | `SUM(sessions.bytes)` posle split-a | — |
| `Q_p` | Proxy logička upotreba | `SUM(proxy_accounting.bytes + overhead_bytes)` | `proxy_usage.proxy_bytes` (izvedeno) |

Fizički neračunato u logičkim brojačima (pokriva ga `min_free_bytes`/`statvfs`): `.tmp-*` fajlovi, WAL fajlovi oba kataloga, dnevnici F1 (≤ 256 KiB po sesiji), arhivski prostor.

### 3.2 Semantika `sessions.bytes`

- **Legacy raspored (bez `LAYOUT`)**: neizmenjeno — `sessions.bytes = O + X` (K1, K2).
- **Razdvojeni raspored**: `sessions.bytes = O` (**samo Original**), povećava ga isključivo recorder u transakciji `close_segment` zajedno sa `segments` redom (K1, nepromenjeno). `ProxyStore` više ne piše u `sessions`.
- `Catalog.used_bytes()` u razdvojenom rasporedu vraća `Q_o`. Zbir `Q_o + Q_p` računa samo kod koji ga zaista traži (3.4); nijedan potrošač ne sme da sabere `sessions.bytes` sa `proxy_accounting.bytes` ako je izvor već legacy zbir.

**Invarijante B1:**
- **I-B1.1** posle split-a za svaku sesiju: `sessions.bytes = O(sid)` i `proxy_accounting.bytes = X(sid)`; nijedan bajt nije u oba brojača.
- **I-B1.2** pre split-a: `sessions.bytes = O + X` osim istorijskog odstupanja koje migracija otkriva i prijavljuje (3.3).
- **I-B1.3** ni migracija ni merge-back ne **uvećavaju** brojače nego ih **preračunavaju iz redova** (autoritativni izvor); zato ponovljen korak ne može dvaput obračunati bajtove.

### 3.3 Transformacija pri migraciji (korak M3/M5, odeljak 6)

Za svaku sesiju, pod maintenance bravom i na kopiji (ne na živom katalogu):
1. `o = SUM(segments.bytes)`, `x = SUM(ts_bytes + map_bytes)` iz redova, `observed = sessions.bytes`.
2. Očekivano `observed = o + x`. Ako jeste → novo `sessions.bytes = o`, `proxy_accounting.bytes = x`.
3. Ako `observed ≠ o + x` (istorijsko odstupanje) → **ništa se ne prepisuje tiho**: red ulazi u `split_report.json` (`sid, observed, o, x, delta`) i migracija staje u stanju `NEEDS_ACK`. Nastavlja se tek komandom `split_catalog --ack-bytes-report <sha256>` koju izdaje administrator; tada se brojači svejedno postavljaju iz redova (`o`, `x`), a staro `observed` ostaje sačuvano u `catalog_meta.pre_split_bytes` (JSON) radi revizije.
4. `proxy_conflicts.bytes` se računa `stat`-om postojećih fajlova; nedostajući fajl → 0 i stavka u izveštaju.
5. Verifikacija (M3) ponavlja račun nad rezultatom i zahteva I-B1.1 za svaku sesiju.

### 3.4 Potrošači `used_bytes`

| Potrošač | Pre (K3) | Posle (razdvojeno) |
|---|---|---|
| `Segmenter._open` (recorder nit) | `used_bytes()` ukupno → `storage.refusal` | `Q_o` iz Original kataloga + keširani snimak (9.3); bez čitanja Proxy fajla |
| `POST …/recording/start` | `storage.refusal(used_bytes())` | **isti** `original_admission()` kao recorder (9.3), da start i recorder ne daju različit odgovor |
| `GET /api/v1/storage` | `used_bytes` = ukupno | `used_bytes = Q_o + Q_p_snimak` (isto značenje „ukupno zauzeto“ kao danas; izvor `proxy_usage` ili RO čitanje van recorder niti); `accepting`/`refusal` iz `original_admission()` |
| `ProxyStore` prijem | ukupno iz `used_bytes()` | `Q_p` (svoj fajl) + `Q_o` RO (9.4) |

### 3.5 Sesija, reference i strani ključevi

Deklarisani `REFERENCES sessions(id)` nisu sprovođeni (K8) i uklanjaju se iz Proxy šeme. Pravila: (1) pri prijemu Proxy proverava postojanje sesije kratkim RO upitom na Original (autoritativno); sesija ne postoji → `session_not_found` (K12); Original nečitljiv → prolazna greška koja se ponavlja do roka pa `storage_unavailable` (K12), **nikad** prihvatanje na osnovu keša; (2) `recording_refs(session_id PK, channel_id, first_seen_us, last_checked_us, status)` je Proxy-ov keš za reconciliation i izveštaje, nikada za autorizaciju prijema; (3) red Proxy-ja čija sesija ne postoji u Originalu je **siroče**: obeležava se, prijavljuje i ostaje (odeljak 8); (4) izolacija sesije: `session_id` je UUID; svaki Proxy upit je ograničen na `session_id`, bez spajanja preko fajlova.

### 3.6 Kolone i ključevi pri kopiranju

Kopiranje je po **eksplicitnoj listi kolona** dobijenoj iz `PRAGMA table_info` oba fajla (ne `SELECT *`); skupovi kolona se moraju poklapati sa očekivanom šemom (uključujući kolone dodate migracijama: `proxy_generations.end_digest`, `proxy_segments.contract_version/original_timeline/unlisted_reason`), inače migracija staje (fail closed). Čuvaju se svi primarni ključevi, `end_digest`, `listed`/`unlisted_reason`, vremenske oznake i karantinski redovi.

### 3.7 Reconciliation brojača

`reconcile` poredi `sessions.bytes` sa `O(sid)` (Original) i `proxy_accounting.bytes` sa `X(sid)` (Proxy), svaki **unutar svog fajla**; neslaganje se **ne popravlja tiho**: izveštaj + preračun iz redova uz upis traga (`catalog_meta`/`proxy_meta`: `recount_at`, `before`, `after`). `proxy_usage` se uvek izvodi iz `proxy_accounting`.

### 3.8 Testovi i kriterijumi B1

- **Testovi:** (1) primer 600/200 MiB: pre split-a 800, posle `sessions.bytes=600`, `proxy_accounting.bytes=200`, zbir 800 (ne 1.000); (2) istorijsko odstupanje (`observed ≠ o+x`) → `NEEDS_ACK`, bez tihog prepisivanja; (3) konfliktni parovi (`C>0`) ne ulaze u `sessions.bytes`; (4) merge-back: `sessions.bytes = O + X` iz redova i tačno jednom (ponovljen korak daje isti rezultat); (5) `size_bytes` u API odgovoru se ne menja (K4); (6) `/storage` `used_bytes` pre i posle split-a jednak za isti ulaz; (7) sesija arhivirana pre split-a i nova Proxy revizija posle.
- **Merljivo:** I-B1.1 = 0 odstupanja za svaku sesiju u svakom scenariju; broj tihih prepisivanja = 0; razlika `used_bytes` pre/posle split-a = 0 B za identičan ulaz.
- **Reference nalaza:** Izvestaj §1 (B1). Kod: K1–K6, K8, K11.

## 4. B2 — granica neblokirajućeg puta

**Nalaz B2** (Izvestaj §2): `mode=ro` ne dokazuje da API/archiver ne drže Original RW transakciju dok čekaju Proxy; običan `open/read/stat` `proxy_usage` na recorder niti može čekati; logovanje na istoj niti je I/O.

### 4.1 Pravilo granice

Na **recorder/segmenter niti** (svaki put kroz `Channel.record()`, `Segmenter.packet`, `_open`, `close_segment`, `finalize`) dozvoljeno je isključivo: (a) Original katalog preko vlastite konekcije (kao danas), (b) `statvfs` Original korena (kao danas, deo F1 prihvaćenog stanja), (c) **čitanje jedne već objavljene memorijske reference** na snimak Proxy upotrebe. **Zabranjeno** na toj niti: otvaranje/čitanje/`stat` fajla `proxy_usage`, otvaranje `proxy.sqlite3` ili bilo kog `proxy_*` fajla, bilo koja Proxy brava, `fsync` Proxy-ja, soket/cev/IPC ka Proxy-ju, `ATTACH`, i logovanje prelaza svežine snimka.

### 4.2 Gde se radi pomoćni posao

Zasebna **nit uzorkovanja** (jedna po recorder procesu, `daemon`): svakih 5 s otvara `proxy_usage` sa `O_RDONLY|O_NONBLOCK`, čita ≤ 4096 B, validira (4.3) i objavljuje **nepromenjiv** snimak jednom atomskom zamenom reference. Recorder nit čita referencu **jednom** po odluci. Nit uzorkovanja ne deli nijednu bravu sa recorder niti; njeno blokiranje (zakočen disk, neobična datoteka) ne menja nijednu odluku recordera jer snimak ostaje poslednji poznat. Logovanje prelaza svežine radi isključivo nit uzorkovanja. Ako nit uzorkovanja umre, snimak ostaje poslednji poznat.

### 4.3 Sadržaj i validacija `proxy_usage`

`{schema:1, epoch, revision, proxy_bytes, proxy_quota_bytes, config_epoch, written_us}`; ≤ 4 KiB; **jedini publisher** je Proxy proces (atomski `tmp` + `rename`; trajnost nije potrebna jer se izvodi iz `proxy_accounting`). Validacija: tačan `schema`, `0 ≤ proxy_bytes ≤ 2^62`, `written_us` ne u budućnosti za više od 60 s, `(epoch, revision)` ne opada u odnosu na prethodni prihvaćen snimak; `epoch` se menja pri svakom split-u/merge-back-u i pri restartu Proxy procesa, čime se tolerišu legitimni „padovi“ revision-a posle restarta. Nevažeći fajl se **ignoriše** (snimak se ne menja).

### 4.4 Šta ne sme da radi Original-strana u API/archiver procesu

- Original RW transakcija (`Catalog.transaction()`, `BEGIN IMMEDIATE`) **ne sme obuhvatiti** Proxy upit, Proxy kopiranje, Proxy čekanje ni retry. Rukovaoci rade u koracima: kratka Original transakcija, zatim Proxy operacija, zatim (po potrebi) nova kratka Original transakcija.
- RO konekcije prema tuđem fajlu su **kratke**: jedan upit, `PRAGMA query_only=1`, zatvaranje odmah posle (nije dozvoljena dugotrajna RO konekcija koja bi držala WAL checkpoint).
- `catalog.lock` je kooperativna brava **životnog ciklusa** (6.1), nikad brava po upisu; nijedan recorder upis ne čeka na nju posle starta.
- API start (`create_app`) ne sme izvršavati Proxy DDL/migracije u razdvojenom rasporedu: koristi **read-only put** (10.3).

### 4.5 Ostali resursi

Odvojeni fajlovi ne ukidaju zajednički CPU, disk, WAL I/O ni stvarni `ENOSPC`. Garancija je zato formulisana usko: **Original recorder put nema softversku zavisnost (bravu, upit, čitanje fajla, IPC) od Proxy transakcija i Proxy brava**; fizičke latencije zajedničkog diska se mere, ne obećavaju.

### 4.6 Merljivi kriterijumi izolacije

- **Metrika:** najveće trajanje jednog `Channel.record()` poziva i trajanje `close_segment`, merenje u procesu recordera.
- **Postavka:** isti ulaz (fixture `restart`, ≥ 6 s medija), isti uslovi diska, **5 uparenih prolaza** (kontrola bez Proxy aktivnosti naspram ispitnog uslova); izveštaj sadrži hardver, jezgro, fajl-sistem i `PRAGMA` vrednosti.
- **Prag:** medijana razlike najvećih trajanja ≤ 20 ms i najgori par ≤ 50 ms (poznata greška merenja GIL-a iz F1 testa `test_feed_locks`); nula izgubljenih kadrova i segmenata; Original segmenti bajt-za-bajt isti kao u kontroli.
- **Uslovi:** Proxy brava (`BEGIN IMMEDIATE` na `proxy.sqlite3`) držana 0 / 350 ms / 3 s / 7 s / 30 s; `proxy.sqlite3` nedostaje; `proxy.sqlite3` nečitljiv (`chmod 000`) i pokvaren; `proxy_usage` nedostaje / pokvaren / cev bez pisca / nit uzorkovanja blokirana na čitanju; zagušen Proxy ingest (N paralelnih prijema); API i archiver pod opterećenjem; sve to istovremeno.
- **Statički dokaz:** (a) test u kome se na recorder niti `builtins.open`, `os.open`, `os.stat` i `sqlite3.connect` zamenjuju čuvarima koji bacaju grešku za putanje `proxy.sqlite3*` i `proxy_usage*`; (b) SQLite autorizator na Original konekciji recordera nema nijedan upis u `proxy_*` tabele; (c) autorizator na Proxy konekciji nema nijedan upis u Original tabele; (d) test koji u API/archiver rukovaocima potvrđuje da nijedan Proxy poziv nije izvršen dok je Original transakcija otvorena (`sqlite3.Connection.in_transaction`).
- **Reference nalaza:** Izvestaj §2 (B2). Kod: `segmenter.py:282–290`, `recorder.py:135–166`, `test_feed_locks.py`.

## 5. B3 — vlasništvo nad podacima i procesima

**Nalaz B3** (Izvestaj §3): „jedini pisac: `ProxyStore`“ opisuje klasu, a ne proces; konstruktor `ProxyStore` radi DDL i kada je namena samo čitanje; arhivska revizija ne obuhvata promene generacija/gubitaka; vlasnik `archive_needed` nije određen.

### 5.1 Procesi i uloge

| Proces | Original (`catalog.sqlite3`) | Proxy (`proxy.sqlite3`) | `proxy_usage` |
|---|---|---|---|
| recorder (po kanalu) | **RW** (`sessions` stanje/zdravlje/`bytes`/`feed_*`, `segments`, `timelines`, `events`, `recorders`) | **nikad** | posredno (nit uzorkovanja, 4.2) |
| API (komande i čitanje) | **RW** samo komande: `operations`, `sessions` (kreiranje sesije, `stop_requested`, `archive_state='requested'`, `proxy_dvr_url`) | **RW** kao *Proxy writer uloga* za prijem/generacije (postojeće Proxy rute); inače RO | čita za `/storage` (van recorder niti) |
| archiver | **RW** samo `archive_state`, `archive_error`, `proxy_revision_archived`, `operations` (arhiviranje) | **RO** | ne |
| Proxy writer uloga (u API procesu) | **RO** (kratke provere sesije/ankera, 4.4) | **RW** | **jedini publisher** |
| `split_catalog`, `reconcile` (offline) | RW pod maintenance bravom | RW pod maintenance bravom | piše/briše |

„Proxy writer uloga“ je funkcionalno ograničena celina (jedan proces koji drži RW konekciju na `proxy.sqlite3`); u početnom izdanju to je API proces u kome su danas Proxy rute. **Pretpostavka jednog Proxy writer procesa** je deo ugovora: ako se uvede više procesa, mora se ponovo odobriti jer `proxy_usage` ima jednog publisher-a i rezervacije prijema (9.4) su procesno-lokalne.

### 5.2 Vlasnik po tabeli i koloni (Original)

| Objekat | Vlasnik (jedini pisac) |
|---|---|
| `sessions.state, health, error, started_us, ended_us, target_duration, bytes, feed_*` | recorder |
| `sessions.id, channel_id, external_event_id, assignment_id, created_us, stop_requested, proxy_dvr_url` | API (komande) |
| `sessions.archive_state, archive_error, proxy_revision_archived` | archiver (`requested` postavlja API komanda) |
| `segments`, `timelines`, `events` | recorder |
| `operations` | API (kreiranje), recorder/archiver (završetak svako svoje vrste) |
| `recorders` | recorder |
| `proxy_feed_events` (legacy) | niko (samo čitanje) |
| `catalog_meta`, `proxy_orphans` | `split_catalog`/`reconcile` (maintenance) |

### 5.3 Vlasnik po tabeli (Proxy)

Sve tabele `proxy.sqlite3` pišu isključivo Proxy writer uloga; izuzeci su maintenance alati pod bravom.

### 5.4 Arhivska revizija (zatvara kontradikciju K2)

Problem: danas `_commit` vraća `archive_state` iz `archived` u `requested` u istoj transakciji (K2), a arhiva kopira i `epochs, generations, losses, drops, gaps, feed evidence` i indeks (K11). U razdvojenom rasporedu Proxy **ne sme** da piše `sessions`.

- **Revizija obuhvata sve što arhiva kopira:** `proxy_accounting.revision` se uvećava u **svakoj** Proxy transakciji koja menja ma koju tabelu koju `put_proxy` kopira (`proxy_segments` upis i promena `listed`/`unlisted_reason`, `proxy_epochs`, `proxy_generations` (uključujući `end_digest`, stanje), `proxy_losses`, `proxy_drops`, `proxy_conflicts`), u istoj transakciji kao sama promena. Obnova lease-a koja ne menja manifest ne menja reviziju (lista polja koja ulaze u manifest je zatvorena i testirana).
- **Protokol archiver-a (svaki prolaz):** (1) jednom kratkom RO transakcijom na Proxy-ju izvuče **dosledan skup** (redovi svih kopiranih tabela + `revision = R`) u memoriju i zatvori transakciju; (2) kopira fajlove i verifikuje SHA-256 i trajnost (`fsync`) bez ikakve otvorene transakcije; (3) u **jednoj Original transakciji** postavlja `archive_state='archived'` i `proxy_revision_archived = R` (revizija iz koraka 1, ne novija); (4) ako je tokom kopiranja stigla `R+1`, ona ostaje nekopirana i sledeći prolaz je detektuje (`revision > proxy_revision_archived`).
- **Povratak u `requested`:** pri svakom prolazu archiver poredi `proxy_revision_archived` sa tekućom `revision` (RO). Ako je Proxy noviji → postavlja `archive_state='requested'` (archiver je jedini pisac `archive_state` osim API komande). Prozor između Proxy commit-a i sledećeg prolaza (≤ interval poll-a, 1 s) je dokumentovano ograničenje; za njega važi 5.5.
- **Proxy nedostupan archiver-u:** archiver ne postavlja `archived` ako nije mogao da pročita Proxy reviziju (stanje `failed`, greška `archive_copy_failed` kao danas); Original arhiviranje i Original upisi ostaju nezavisni i nikad ne čekaju Proxy; Proxy neslaganje se **ne** prikazuje kao potvrđeno kompletno arhiviranje. Restart/retry: operacija `archive` ostaje otvorena dok ne uspe (postojeće ponašanje `finish_operations`).
- **`archive_needed`** iz ranijeg dizajna se ukida: zamenjuje ga isključivo poređenje `proxy_revision_archived` ↔ `revision` (jedan izvor istine, jedan pisac po koloni). Prioritet: archiver obrađuje `requested` sesije kao danas; nema Proxy-strane prioriteta.

### 5.5 Čitaoci

`retention_eligible_sessions` (`api.py:646+`) dodatno traži `proxy_revision_archived ≥ revision` (RO); ako Proxy nije čitljiv, sesija se **ne** prijavljuje kao podobna (izveštaj, ništa se ne briše). Manifest `session.json` (K11) posle split-a ima `bytes = O` (10.4).

### 5.6 Invarijante i testovi B3

- **Invarijante:** (I-B3.1) svaka tabela i kolona ima tačno jednog pisca iznad; (I-B3.2) nijedna transakcija ne piše u oba fajla; (I-B3.3) marker `archived` nikad ne potvrđuje reviziju koju nije kopirao; (I-B3.4) API/archiver ne izvršavaju DDL nad Proxy-jem.
- **Testovi:** autorizatori iz 4.6; promena samo generacije/gubitka (bez novog segmenta) menja reviziju; Proxy menja podatke tokom arhiviranja (trka); pad archiver-a pre/posle Original commit-a; Proxy nedostupan; `archived` → `requested` posle nove revizije; manifesti arhive (K11) bajt-za-bajt isti osim `bytes`.
- **Merljivo:** broj Proxy transakcija koje menjaju manifest bez povećanja revizije = 0 (generisani test nad svim putanjama upisa); nijedan upis u `sessions` iz Proxy koda (autorizator).
- **Reference nalaza:** Izvestaj §3 (B3). Kod: K2, K9, K11, `archiver.py:35–141`, `api.py:67–76,118–124`.

## 6. B4 — protokol migracije i oporavak

**Nalaz B4** (Izvestaj §4): nema globalnog protokola zaključavanja; nepotpun diskovni i transakcioni protokol; „pad posle koraka N“ ne pokriva pad između efekta i markera; ne pretpostavljati atomarnost dve baze; razdvojiti `SIGKILL` od gubitka napajanja.

### 6.1 Kooperativna brava životnog ciklusa

`catalog.lock` (fajl u korenu): svaki proces (recorder, API, archiver, Proxy writer, alati) pri **startu**, **pre prve operacije nad bilo kojim katalogom**, uzima `flock(LOCK_SH)` i drži ga celog života; zatim, **pod tom bravom**, čita markere (`LAYOUT*`, `MERGE.pending`) i odlučuje sme li da radi. Migracija uzima `flock(LOCK_EX | LOCK_NB)`; ako ne uspe, ne radi ništa. Posle uspešnog `LOCK_EX` migrator je jedini proces koji sme da dira katalog; novi procesi čekaju (ili odbijaju start) dok on drži bravu. **Nema brave po upisu ni po paketu.** Stari binari koji protokol ne poznaju: preduslov migracije je njihovo zaustavljanje i **onemogućavanje ponovnog starta** (administratorska radnja, potvrđena komandom `split_catalog --confirm-stopped`; alat dodatno proverava da nijedan proces ne drži `run/*.lock` i da je WAL prazan posle checkpoint-a); `catalog_meta.layout_protocol` mora biti poznat svakom novom binarnom da bi započeo rad.

### 6.2 Trajni markeri i stanja

`LAYOUT.pending` je JSON `{migration_id (UUID), plan_sha256, step, started_us, source: {catalog_sha256}, files}` koji se menja **samo** atomskom zamenom (`tmp` u istom direktorijumu + `fsync` + `rename` + `fsync` direktorijuma). `LAYOUT` je isti sadržaj sa `step=done`. Neprepisujuća imena: `proxy.sqlite3.building.<migration_id>`, `catalog.pre-split.<migration_id>.sqlite3`.

**Tabela stanja pri startu** (sve ostalo = **fail closed**: odbij start, ispiši stanje i dozvoljenu komandu):

| Stanje fajlova | Značenje | Radnja |
|---|---|---|
| nema markera, nema `proxy.sqlite3` | legacy | normalan rad (legacy) |
| `LAYOUT.pending`, bilo koji `step` | migracija u toku/prekinuta | odbij start; dozvoljeno samo `--resume` / `--abort` (ako `step < M4`) |
| `LAYOUT` i oba fajla odgovaraju planu | razdvojeno | normalan rad (samo ako je F2 omogućen, 10.6) |
| `MERGE.pending` (sa ili bez `LAYOUT`) | merge-back u toku | odbij start; samo `--resume-merge` |
| `LAYOUT` bez `proxy.sqlite3`, ili `proxy.sqlite3` bez `LAYOUT`/pending, ili nepoznato | nepoznato | odbij start, izveštaj |

### 6.3 Koraci i redosled trajnosti

Svaki korak je **idempotentan**, počinje **proverom stvarnih artefakata** (ne samo markera), i beleži napredak tek posle trajnog efekta.

- **M0 preduslovi:** svi uslovi aktivacije iz 10.7 (validiran `proxy_quota_bytes`, rezerva `R ≥ M`, `config_epoch`, prihvaćene podfaze, prostor); `LOCK_EX` na `catalog.lock`; potvrda zaustavljenosti (6.1); `PRAGMA wal_checkpoint(TRUNCATE)` mora vratiti `busy=0` (inače izlaz); `PRAGMA integrity_check`; upis `LAYOUT.pending` sa `step=M0` (`fsync` fajla i direktorijuma) **pre** bilo koje vidljive ili destruktivne promene.
- **M1 rezervna kopija:** `VACUUM INTO catalog.pre-split.<id>.sqlite3`; `fsync` kopije i direktorijuma; SHA-256 u marker (`step=M1`). Kopija se ne briše automatski.
- **M2 izgradnja:** kreira `proxy.sqlite3.building.<id>` sa ciljnom šemom, kopira `proxy_*` redove (`ATTACH` samo ovde, jedan proces, pod `LOCK_EX`), računa `proxy_accounting`, `recording_refs`, `proxy_conflicts.bytes` (3.3); `wal_checkpoint(TRUNCATE)` i `journal_mode=DELETE` na novom fajlu da ne postoje `-wal/-shm` pri imenovanju; `fsync` fajla (`step=M2`).
- **M3 verifikacija:** puna provera ključeva i vrednosti po tabeli (heš nad poretkom po PK sa **svim** kolonama), I-B1.1 za svaku sesiju (3.3), referentna provera koja je danas implicitna (svaki `proxy_*` red sa postojećom sesijom ili u karantinu, 3.5), `integrity_check` oba fajla; `NEEDS_ACK` ako postoji odstupanje (3.3). Rezultat u marker (`step=M3`).
- **M4 objavljivanje Proxy-ja:** neprepisujuće `building → proxy.sqlite3` (`link`+`unlink` ili `renameat2(RENAME_NOREPLACE)`; ako cilj postoji → fail closed), `fsync` direktorijuma (`step=M4`). Posle ovoga postoji **drugi katalog sa podacima**, ali Original još ima `proxy_*` redove; nijedan proces ne radi (brava je kod migratora).
- **M5 uklanjanje iz Originala:** jedna Original transakcija: `DROP` svih `proxy_*` tabela (bez `proxy_feed_events`), preračun `sessions.bytes = O` (3.3), `catalog_meta.layout='split'`, `layout_epoch`, `pre_split_bytes`; `COMMIT`, `wal_checkpoint(TRUNCATE)` (`step=M5`).
- **M6 finalizacija:** atomska zamena `LAYOUT.pending → LAYOUT` (`rename` + `fsync` direktorijuma). **Tek tada** su dozvoljeni novi upisi u Proxy fajl.

### 6.4 Stanje oba kataloga i oporavak za svaki prekid

`F` = Original (`catalog.sqlite3`), `P` = `proxy.sqlite3`, `B` = `proxy.sqlite3.building.<id>`; „legacy“ znači da F još ima `proxy_*` redove. Stanje se prepoznaje po **artefaktima**, ne samo po markeru.

| Prekid | F | P / B | Marker | Oporavak (`--resume`) |
|---|---|---|---|---|
| pre M0 markera | legacy, netaknut | nema | nema | ništa; normalan legacy rad |
| posle M0, pre/u toku M1 | legacy | nema | `M0` | obriši samo delimičnu kopiju sa imenom ovog `migration_id`, ponovi M1 |
| posle M1 efekta, pre `step=M1` | legacy | nema | `M0` | proveri SHA kopije; ako odgovara → upiši `M1`, inače ponovi |
| tokom M2 | legacy | delimičan B | `M1` | obriši samo B ovog `migration_id`, ponovi M2 |
| posle M2 efekta, pre `step=M2` | legacy | kompletan B | `M1` | proveri B (ključevi/heš); ako odgovara → `M2`, inače obriši B i ponovi |
| tokom/posle M3 | legacy | B | `M2` | M3 je čista provera; ponovi |
| posle M4 efekta, pre `step=M4` | legacy | P (= B), B ne postoji | `M3` | detektuj P bez B, proveri SHA P naspram plana; ako odgovara → `M4` |
| M4 završen, pre M5 | legacy | P | `M4` | izvrši M5 |
| tokom M5 transakcije | legacy **ili** split (atomski u F) | P | `M4` | SQLite vraća F ili u celosti legacy ili u celosti split; ponovi/preskoči M5 prema `catalog_meta.layout` |
| posle M5 COMMIT, pre `step=M5` | split | P | `M4` | `catalog_meta.layout='split'` i `layout_epoch=id` → upiši `M5` |
| posle M5, pre M6 | split | P | `M5` | izvrši M6 |
| posle M6 | split | P | `LAYOUT` | normalan rad |

**Granica `--abort`:** dozvoljen **samo dok je `step < M4`** (dok `proxy.sqlite3` nije objavljen); briše B i marker, F ostaje legacy. Posle M4 jedini put je `--resume`, a posle M6 uz nove upise `--merge-back` (odeljak 7).

### 6.5 Trajnost: `SIGKILL` naspram gubitka napajanja

- **`SIGKILL`/pad procesa:** oporavak iz 6.4 se zasniva na stvarnim artefaktima i trajnom markeru; ove garancije se **dokazuju testovima** (`failpoint` + pravi `SIGKILL` pre i posle svakog trajnog efekta i **između efekta i markera**), uz pretpostavku da jezgro ne gubi već vraćene `fsync`-ovane podatke.
- **Gubitak napajanja:** garancije zavise od `fsync` fajlova **i direktorijuma** i od poštovanja barijera na datom fajl-sistemu; **ne dokazuju se `SIGKILL` testovima** i nisu izmerene na ciljnom skladištu. Redosled „efekat → `fsync` → marker“ je projektovan tako da gubitak neposlednjeg koraka vodi u prethodno stanje iz 6.4, ali ponašanje diska i keša je spoljni uslov i ostaje dokumentovano ograničenje. Merenje na radnom serveru nije dozvoljeno; ponavlja se lokalno ili u našem Compose projektu.
- **Atomarnost:** ne pretpostavlja se atomarnost dve baze. Svaka ima svoju transakciju; korelaciju daju marker i plan. `rename` jednog fajla ne spaja dva fajla; M4 i M5 su dva odvojena trajna efekta sa odvojenim stanjima u tabeli.

### 6.6 Testovi i kriterijumi B4

- **Testovi:** pravi `SIGKILL` (failpoint) pre i posle **svakog** trajnog efekta M0–M6 i između efekta i markera (po jedan test po redu tabele 6.4); I/O greška i `ENOSPC` (izolovani `tmpfs`) u M1, M2, M5; start sa svakim stanjem iz 6.2 (fail closed); drugi proces drži `LOCK_SH` → migrator ne počinje; `wal_checkpoint` busy → izlaz; ponovljen `--resume` konvergira; `--abort` posle M4 odbijen.
- **Merljivo:** broj prekidnih tačaka pokrivenih testom = broj redova tabele 6.4 (100%); posle svakog oporavka heš po tabeli F i P jednak planu; nijedan red ni bajt Original ili Proxy medija nije izgubljen; vreme oporavka izmereno i prijavljeno.
- **Reference nalaza:** Izvestaj §4 (B4). Kod: K13, `recorder.py:137–138`.

## 7. B5 — merge-back

**Nalaz B5** (Izvestaj §5): nedostaju izvršivi koraci, pravila konflikata, `MERGE.pending`, oporavak od prekida i postupak sa karantinom i novim Original upisima.

### 7.1 Svojstva

Merge-back **ne gubi** nijedan validan red iz bilo kog kataloga (nove Original sesije, segmenti, operacije, F1 dnevnici; nove Proxy epohe, segmenti, generacije, gubici), sabira bajtove tačno jednom (preračunom iz redova, 3.2), može da se prekine u svakom koraku i nastavi, i **nikad ne briše izvor** dok rezultat nije proveren.

### 7.2 Koraci

Preduslovi kao M0 (6.3): `LOCK_EX`, zaustavljeni procesi, `wal_checkpoint(TRUNCATE)` bez busy, `integrity_check` oba fajla. Marker `MERGE.pending` (oblik kao 6.2: `merge_id`, `step`, `plan_sha256`, SHA-256 oba kataloga u trenutku snimka).

- **G0 snimak:** upiše `MERGE.pending` (`fsync`); od sada svaki start odbija rad (6.2).
- **G1 rezervne kopije:** `VACUUM INTO` obe baze u neprepisujuća imena `catalog.pre-merge.<id>.sqlite3` i `proxy.pre-merge.<id>.sqlite3` (SHA u marker). Ostaju do ručnog brisanja.
- **G2 priprema i validacija:** za svaku `proxy_*` tabelu skup redova po **punom ključu** klasifikuje: (a) **nov red** (ključ ne postoji u F), (b) **identičan duplikat** (isti ključ i heš kolona) → preskače, (c) **konflikt** (isti ključ, drugačiji sadržaj), (d) **siroče** (sesija ne postoji u F). Rezultat u `merge_report.json`.
- **G3 primena (jedna Original transakcija):** `BEGIN IMMEDIATE` na F; kreira `proxy_*` tabele po legacy šemi; ubaci redove klase (a); klasu (d) u `proxy_orphans` (7.6); klasu (c) u `proxy_conflicts_merge` (oba sadržaja, 7.4); preračuna `sessions.bytes = O + X` iz redova (3.2); upiše `catalog_meta.merge_epoch = merge_id` i `layout = 'legacy'`; `COMMIT`; `wal_checkpoint(TRUNCATE)`.
- **G4 verifikacija:** F posle commit-a: svaki red klase (a) prisutan sa istim hešom; `sessions.bytes = O + X` iz redova za svaku sesiju; svaka nova Original sesija/segment/operacija iz snimka F prisutna; `integrity_check`; F1 dnevnici i Original segmenti netaknuti (ime i veličina, heš).
- **G5 uklanjanje markera rasporeda:** `LAYOUT` → `LAYOUT.merged.<id>` (`rename` + `fsync` direktorijuma); `proxy.sqlite3` → `proxy.sqlite3.merged-<UTC>.<id>` (neprepisujuće, **ne briše se**); poslednje `MERGE.pending → MERGE.done.<id>` (`rename` + `fsync`).

### 7.3 Oporavak od prekida merge-back-a

Po artefaktima, kao 6.4: pre G3 COMMIT-a F je netaknut (transakcija atomska) → ponovi od G2 iz kopija; posle G3 COMMIT-a (`catalog_meta.merge_epoch = merge_id`) korak G3 se **ne ponavlja** (idempotentnost je u `merge_epoch`, a bajtovi su preračun, ne inkrement); prekid posle uklanjanja `LAYOUT` a pre `MERGE.pending → done` → `MERGE.pending` i dalje blokira start, `--resume-merge` samo doradi G5 jer su `LAYOUT.merged.<id>` i `*.merged-*` već tu; `LAYOUT` bez Proxy fajla ili obrnuto → fail closed sa tačnim opisom. Ponovljena komanda posle `MERGE.done.<id>` je no-op sa izlazom 0.

### 7.4 Konflikti identiteta, revizija i referenci

| Slučaj | Postupak |
|---|---|
| isti PK, isti sadržaj | preskoči (idempotentno) |
| isti PK, različit sadržaj | **ne prepisuje nijedan**: oba sadržaja u `proxy_conflicts_merge` (Original); izlaz iz G2 je `NEEDS_ACK`; merge nastavlja tek komandom `--ack-conflicts <sha256>`; red u F zadržava postojeće vrednosti, Proxy vrednosti ostaju sačuvane u karantinu i u izvornom fajlu |
| `proxy_segments` red za sesiju koje nema u F | siroče (7.6) |
| generacija `RUNNING` sa lease-om u budućnosti | ne menja se u G3; posle merge-a ponovo važi postojeći `recover_generations` (istek lease-a → `UNKNOWN`) |
| revizije (`proxy_revision_archived`, `revision`) | u legacy rasporedu revizija ne postoji; `proxy_revision_archived` se u G3 postavlja na `NULL`; `archive_state` se ne dira, a legacy `_commit` ponovo vraća `archived → requested` po K2 pri novom Proxy upisu; sesije čiji su Proxy redovi noviji od poslednjeg arhiviranja dobijaju `archive_state='requested'` u G3 (jedina promena `archive_state` u merge-u, zabeležena u izveštaju) |
| sesija zamenjena u F posle split-a (isti `id`, drugačiji sadržaj) | konflikt reference → `NEEDS_ACK`, ništa se ne prepisuje |

### 7.5 Dvosmerno očuvanje

Merge-back čuva: nove Original redove (F je već autoritativan, G3 ništa ne briše iz F), nove Proxy redove (G3), `proxy_feed_events` (legacy, netaknut), F1 dnevnike (fajlovi, netaknuti), `end_digest` (kolona generacije kopira se kao deo reda).

### 7.6 Karantin `proxy_orphans` i round-trip

`proxy_orphans(source_table, source_pk_json, row_json, reason, first_seen_us, merge_id)` je tabela u Originalu koja služi migraciji i merge-back-u (siročad iz legacy rasporeda, G3 klasa (d)). U razdvojenom radu siročad se obeležavaju u `proxy_accounting.orphan` (odeljak 8) i ne premeštaju u Original. Medijski fajlovi siročadi ostaju na disku netaknuti. Round-trip (split → novi upisi → merge-back → split ponovo) poredi heš po tabeli **normalnih redova** i zasebno heš skupa karantina; pri ponovnom split-u karantin se vraća u Proxy fajl kao siročad sa oznakom u `proxy_accounting.orphan`, što round-trip čini determinističkim.

### 7.7 Zabranjeno

`--discard-after-split` ne postoji; nema komande koja briše `proxy.sqlite3` ili rezervne kopije; standardni rollback je isključivo `--merge-back`. `--abort` važi samo za `step < M4` (6.4).

### 7.8 Testovi i kriterijumi B5

- **Testovi:** merge-back posle novih Proxy redova, novih Original sesija/segmenata/operacija i F1 dnevnika tokom split runtime-a; divergentan red (`NEEDS_ACK`); siroče; oštećen izvor (`integrity_check` pada → odbijeno bez izmena); neusaglašeni ključevi; prekid pre G3, usred G3 transakcije, između COMMIT-a i markera i posle uklanjanja `LAYOUT` (pravi `SIGKILL`); odbijanje prepisivanja postojećih `*.merged-*`; round-trip.
- **Merljivo:** broj izgubljenih validnih redova = 0 (heš po tabeli, oba smera); `sessions.bytes = O + X` iz redova za svaku sesiju (razlika 0 B); ponovljen `--resume-merge` posle bilo koje tačke daje isto stanje i **nikad** dvostruki obračun; rezervne kopije i `proxy.sqlite3.merged-*` prisutni posle svakog scenarija.
- **Reference nalaza:** Izvestaj §5 (B5). Kod: K2, K6, K14.

## 8. Reconciliation

`dvr reconcile` je offline alat (pod `LOCK_EX`); svaka promena je jedna transakcija **jednog** fajla, bez pretpostavke o atomarnosti oba. `recover_generations` je Proxy-only operacija (nema Original RW).

| Stanje | Postupak |
|---|---|
| validan kompletan par (TS + mapa) na disku, nema reda u `proxy_segments` | verifikuj `session_id`/PTS/UTC i heš; validan → **katalogizuj jednom** (red i `proxy_accounting`); nevalidan ili konfliktan → izveštaj i **zaštiti dokaz** (premesti u `…/proxy/quarantine/`, ne briše se); ništa se ne odbacuje automatski |
| red u `proxy_segments` bez TS ili mape ili sa pogrešnim SHA | označi `unlisted_reason='missing_or_corrupt'` po postojećem putu `restore`; idempotentan `restore` ako Proxy ponovo isporuči; inače GAP; izveštaj |
| dokazano nepotpun privremeni fajl `.tmp-*` | čisti se postojećom politikom (`recover`) |
| Proxy red za sesiju koje nema u Originalu | `orphan` u `proxy_accounting`, izveštaj, ne briše se |
| Original završen, generacija `STARTING/RUNNING` | istek lease-a → `UNKNOWN` (`recover_generations`) |
| `sessions.bytes ≠ O` ili `proxy_accounting.bytes ≠ X` | preračun iz redova uz upis traga (3.7) |
| `proxy_usage` zastareo/nedostaje | ponovo se izvodi iz `proxy_accounting` |
| `recording_refs` ≠ Original | osvežava se iz Originala |
| `proxy_accounting.revision < proxy_revision_archived` (ne bi smelo) | izveštaj; archiver ponovo kopira |
| feed dnevnik `open` posle pada | `unverified: restart` (F1, nepromenjeno) |

## 9. B6 — kvote i prioritet Original DVR-a

**Nalaz B6** (Izvestaj §7): zatečeno `QUOTA_SHARE=0.95` ograničava **ukupno**, a ne Proxy zasebno; podrazumevana `min_free_bytes` krši predloženu rezervu; admission mora biti jedna Proxy-only odluka; fallback `stale → P` može odbiti `record()` zbog zastarelosti; zajednička konfiguracija i `proxy_usage` validacija; razlika kvota/skladište/`ENOSPC`.

### 9.1 Pojmovi i konfiguracija

- `Q = quota_bytes` (postojeće, meka ukupna granica), `P = proxy_quota_bytes` (novo, gornja granica Proxy bajtova), `R = Q − P` **garantovana rezerva Originala**. `M = min_free_bytes` (podrazumevano 2 GiB) ostaje **fizički** prag `statvfs` (K5), nezavisan od logičke kvote.
- **Jedini izvor** `proxy_quota_bytes` je owner-only JSON `Settings` koji uređuje administrator Engine-a (D-F2-4); nema REST rute, CLI zastavice ni Clipper poziva (D-F2-7, D-F2-8). Menja se izmenom fajla i **restartom**; nema vrućeg učitavanja.
- **Dva režima, strogo odvojena (D-F2-9):**

| | **Legacy režim** (bez `LAYOUT`, jedan fajl) | **Split režim** (`LAYOUT`, dva fajla) |
|---|---|---|
| kvota | postojeći model **ukupne** kvote: Proxy odbija kad `Q_o + Q_p + dolazni > 0,95 · Q`, Original kad `Q_o + Q_p ≥ Q` (K5, danas) | zasebni limit Proxy-ja `P` i garantovana rezerva Originala `R = Q − P` |
| `proxy_quota_bytes` | **ignoriše se** (ako je zadat u konfiguraciji, legacy ga ne koristi i loguje jedno upozorenje pri startu) | **obavezan, eksplicitan i validiran** (9.2); bez njega split se ne aktivira i ne startuje |
| podrazumevana vrednost | da (0,95 Q ukupno), kod se **ne menja** | **ne postoji** (nema implicitnog `P`) |
| kod koji odlučuje | postojeća putanja (`Catalog.used_bytes()` = zbir, `storage.refusal`, `QUOTA_SHARE`) **bez izmene** | `original_admission()` (9.3) i `admission` Proxy-ja (9.4) |
| garancije F2 (izolacija brava, rezerva, prioritet Originala) | **ne važe**: jedan fajl, jedna pisarska brava (opis problema u odeljku 1) | važe (odeljci 4, 9.3, 9.4) |
| kompatibilnost | zlatno poređenje odluka iz K5 pre i posle isporuke F2 koda: **identične** | nove F2 garancije; poređenje sa legacy samo gde je ugovor isti (odeljak 10) |

Legacy režim ostaje podrazumevan do eksplicitne odluke administratora i zadovoljenih preduslova (10.7); isporuka F2 koda bez `LAYOUT` ne menja nijednu odluku o kvoti. Povratak iz split-a (`--merge-back`) vraća kvotu na legacy model (0,95 Q ukupno) i taj prelaz je deo kriterijuma 7.8.
- **Primer razlike (Q=100, Original=60, Proxy=35):** legacy odbija Proxy rast (ukupno 95); split sa `P=40` prihvata rast do 40 dok je ukupno ≤ 100. To je namerna vlasnička politika split režima, ne tiha promena legacy ponašanja; obe odluke su testirane.

### 9.2 Validacija politike Proxy kvote (uslov aktiviranja split-a; u split režimu nevažeće = odbij start sa jasnom greškom)

| Pravilo | Napomena |
|---|---|
| `proxy_quota_bytes` **mora postojati** i biti `int` (ne `bool`), `0 ≤ P < Q` | `P=0`: Proxy ne prima (`quota_exceeded`); odsustvo polja u split režimu = odbijen start/aktiviranje |
| fizička rezerva: `Q − P ≥ M` | logička rezerva ne sme biti manja od fizičkog praga (primer Izvestaja: Q=10 GiB, M=2 GiB → `P ≤ 8 GiB`); implicitno `0,95·Q` se u modelu sa `P` **ne** primenjuje, pa nema kršenja |
| `Q > 0`, `M ≥ 0` (postojeće) | nepromenjeno |
| `Q ≤ M` (danas moguće) | dozvoljeno samo u legacy režimu; split se ne aktivira |
| smanjenje `P` ispod `Q_p` | start dozvoljen; Proxy odbija nove prijeme (`quota_exceeded`) dok upotreba ne padne; upozorenje; podaci se ne brišu |

### 9.3 Admission Originala (jedna funkcija: recorder, `…/recording/start`, status)

`original_admission()` koriste `Segmenter._open`, `POST …/recording/start` i `GET /api/v1/storage` (`accepting`, `refusal`), tako da ne mogu dati različite odgovore. Ulazi: `Q_o` (Original katalog), `Q`, `P`, `M`, `statvfs`, **poslednji validan snimak** `Q_p_poznato` (4.2). Važi samo u split režimu:
1. `Q_o < R` → **uvek dopušteno po kvoti** (garantovana rezerva); odbija se samo fizički (`low_disk_space`/`ENOSPC`).
2. u suprotnom dopušteno dok `Q_o < Q − min(Q_p_poznato, P)`; kad nikad nije primljen validan snimak, `Q_p_poznato = P` (granica je tačno rezerva `R`).
3. **Zastarelost nikad ne pooštrava granicu.** Snimak koji stari ostaje poslednji poznat; starost služi samo dijagnostici. Zato „zastarelost ne zaustavlja `record()`“ važi doslovno: odbijanje je moguće samo ako je poslednja poznata vrednost (kad je primljena) to zahtevala, ili fizički prostor nije dostupan.
4. **Bez dinamičkog pozajmljivanja na osnovu nepouzdanih podataka:** pozajmica (iznad `R`) postoji samo do `Q − min(Q_p_poznato, P)` i samo iz validnog snimka; drugog oblika pozajmljivanja u početnom izdanju nema.

**Legacy režim ne koristi `original_admission()`**: njegova putanja ostaje postojeća (K3, K5) i nepromenjena; nikakav „podrazumevani `P`“ u split režimu ne postoji (D-F2-9).

Primer iz Izvestaja (Q=100, P=95, svež `proxy_bytes=10`, Original do 60, snimak zastari): granica ostaje `100 − 10 = 90`, naredni `record()` **nije** odbijen zbog zastarelosti. Ako Proxy zaista poraste, Proxy admission (9.4) odbija prijem kad `Q_o + Q_p + dolazni > Q`, pa Original ne gubi prostor koji već koristi. Prekoračenje `Q` je meko i ograničeno obimom upisanim između dva snimka (≤ 5 s) uz fizičku zaštitu `statvfs`.

### 9.4 Admission Proxy-ja (samostalno i serijalizovano)

Proxy writer proces drži **jednu** procesnu bravu `admission` (samo Proxy niti; recorder je ne vidi) pod kojom, **po svim sesijama**, atomski: (1) čita `Q_p_committed` (`proxy_accounting`) + `reserved_inflight` + `C` (konflikti i karantin, 3.1); (2) proverava `Q_p_committed + reserved_inflight + dolazni ≤ P`, `Q_o + Q_p_committed + reserved_inflight + dolazni ≤ Q` (`Q_o` iz kratkog RO upita na Original; ako nije čitljiv → prolazna greška, K12) i `statvfs`; (3) upiše rezervaciju u memoriju. Posle commit-a reda rezervacija prelazi u `proxy_accounting`; pri grešci/odbijanju se oslobađa. **Pad:** rezervacija je samo u memoriji; reconciliation (odeljak 8) preračunava `proxy_accounting` iz redova i katalogizuje/karantinuje validne parove; `proxy_usage` se izvodi ponovo. Dva različita `sid` više ne mogu da vide isti slobodan prostor (zatvara K7). Nema zajedničke brave koju recorder čeka.

Obračun u `P`: **logički** = `X` (listovani i nelistovani) + `C` (konflikti, karantin); **fizički** (ne računa se u `P`, pokriva ga `M`/`statvfs`): `.tmp-*`, WAL fajlovi, F1 dnevnici. Konflikti, retry, `recover`, `restore` i duplicate restore prolaze kroz isti `admission` i obračun.

### 9.5 Zajednička konfiguracija i epoha

`config_epoch` = prvih 8 bajtova SHA-256 kanonizovanih `(Q, P, M)`; Proxy ga objavljuje u `proxy_usage` i `proxy_meta`, recorder računa svoju. **Neslaganje:** (a) recorder koristi **svoju** konfiguraciju za rezervu Originala (Original ne zavisi od tuđe konfiguracije) i loguje upozorenje (nit uzorkovanja); (b) Proxy pri startu poredi `config_epoch` iz `proxy_meta` sa svojom i, ako se razlikuje, **prvo** odbija prijem (`quota_exceeded`) dok se `admission` ne reinicijalizuje sa novom epohom, tek onda prihvata; (c) smanjenje `P` ispod već zauzetog je dozvoljeno (9.2).

### 9.6 Razlikovanje uzroka odbijanja

| Uzrok | Kod (postojeći, K12) | Efekat |
|---|---|---|
| prekoračena logička kvota (Proxy `P` ili ukupno `Q`) | `quota_exceeded` | Proxy odbija prijem; **Original nastavlja** (osim kad je sam dostigao granicu 9.3) |
| greška skladišta/kataloga (Proxy DB nedostupan, Original nečitljiv za proveru sesije/upotrebe) | prolazna `OSError`/`sqlite3.Error` → ponavljanje do roka, zatim `storage_unavailable` | Proxy ne daje lažni ACK; Original nezavisan |
| `statvfs` ispod praga `M` | `low_disk_space` | obe strane odbijaju nove medije po svojoj odluci |
| stvarni `ENOSPC` pri upisu | izuzetak OS-a → `PERSIST_FAILED`/`OVERFLOW` (F1) u Originalu, `storage_unavailable` na Proxy-ju | **ne obećava se** nastavak Original snimanja ako fizičkog prostora nema; test u izolovanom `tmpfs` |

Novi kodovi se **ne uvode** (nema proširenja ugovora). Ranije korišćeni nazivi `original_unavailable`/`store_unavailable` su povučeni.

### 9.7 Kriterijumi i testovi B6

- **Testovi:** (1) validacija 9.2 (uključujući `P=0`, `Q ≤ M`, `Q=10 GiB`/`M=2 GiB`, `bool`); (2) legacy konfiguracija bez `P` daje iste odluke kao K5 za skup kombinacija `Q_o/Q_p` (uključujući 100/60/35); (3) paralelni prijem različitih `sid` (P=100, Q_p=90, dva para po 8): ukupno ≤ 100, tačno jedan prihvaćen; (4) rezervacija pa pad Proxy-ja → posle reconciliation brojači tačni; (5) snimak: svež/zastareo/nedostaje/pokvaren/`revision` unazad/`epoch` promena/skok sata/budući `written_us`/neslaganje `config_epoch`; (6) zastareo posle pozajmljenog prostora (primer Izvestaja): `record()` nije odbijen; (7) blokirano čitanje `proxy_usage` ne utiče na `record()` (4.6); (8) tri uzroka odbijanja razlikovana, `ENOSPC` u `tmpfs`; (9) `…/recording/start` i recorder daju isti odgovor za isti ulaz; (10) **legacy bez promene:** zlatna tabela odluka K5 (kombinacije `Q_o/Q_p`, uključujući 100/60/35, `Q ≤ M`) daje identične odluke pre i posle isporuke F2 koda kad nema `LAYOUT`; (11) **aktivacija split-a bez preduslova se odbija:** po jedan test za svaki preduslov iz 10.7 (nedostaje `P`, nevažeći `P`, `R < M`, nepodudarna `config_epoch`, nedostaje `layout_split_enabled`, nema prostora za rezervne kopije, nedovršena podfaza) — migracija se zaustavlja u M0 bez ikakve izmene fajlova; (12) split start bez validnog `P` (ručno postavljen `LAYOUT`) → fail closed; (13) povratak merge-back-om vraća odluke na legacy tabelu K5.
- **Merljivo:** broj odbijanja `record()` isključivo zbog starosti snimka = 0; Proxy upotreba posle N paralelnih prijema ≤ `P` (0 prekoračenja); odluke `original_admission()` i `…/recording/start` jednake u 100% kombinacija testa.
- **Reference nalaza:** Izvestaj §7 (B6). Kod: K3, K5, K6, K7, K12, `settings.py`, `storage.py`.

## 10. B7 — kompatibilnost i fazne kapije

**Nalaz B7** (Izvestaj §8–§10): kontradikcija predloženog API ponašanja i nepromenjenog ugovora; neusklađenost sa stvarnim API-jem; prerana aktivacija raspoređivanja u F2.2; potrebni merljivi kriterijumi F2.1–F2.5.

### 10.1 API: tačno postojeće ponašanje i šta se **ne** menja

Prema K4 i K10: `original_media = {availability: "available"|"none", reason: null|"no_segments"}` zavisi samo od broja Original segmenata; `proxy_media = {availability: "available"|"none"}` (**bez** `reason`) zavisi od `proxy_playlist()` — lokalnog Proxy-ja (postoje redovi `proxy_segments`) ili postojećeg `session.proxy_dvr_url` (spoljni URL, `api.py:625`). Ova verzija **povlači** raniji predlog da `proxy_media` zavisi od dostupnosti Originala i dobija `reason`; ništa od toga nije deo F2.

**Zlatni ugovor:** za svaku sesiju i režim `original_media`, `proxy_media`, `proxy_dvr_url`, `original_dvr_url`, `size_bytes`, `segment_count`, `archive`, `proxy_loss_evidence` imaju iste ključeve, tipove i vrednosti pre i posle split-a.

### 10.2 Režimi

| Režim | `proxy_media` | Napomena |
|---|---|---|
| normalan (oba fajla zdrava) | kao danas | identično |
| legacy (bez `LAYOUT`) | kao danas | identično |
| **Proxy nedostupan** (`proxy.sqlite3` nedostaje/zaključan/nečitljiv) | `availability` iz **spoljnog** `session.proxy_dvr_url` ako postoji, inače `none` | isti oblik kao danas, bez `reason`; razlog samo u dnevniku; nijedna Original ruta ne vraća grešku zbog Proxy-ja |
| **Original bez segmenata/fajlova** | računa se nezavisno (lokalni Proxy ili spoljni URL), kao danas | kombinacija „spoljni URL + Original bez segmenata“ ostaje dozvoljena |

### 10.3 Read-only put i startup

`ProxyStore` dobija **read-only konstrukciju** (`ProxyStore.open_readonly`): bez DDL/DML, `mode=ro` + `PRAGMA query_only=1`, prazno stanje kad fajl nedostaje ili je zaključan. `create_app` u razdvojenom rasporedu koristi samo to; RW `ProxyStore` (sa migracijom šeme) se konstruiše **samo** u Proxy writer ulozi i samo posle provere markera (6.1). API startup ne zavisi od Proxy fajla.

### 10.4 Ostali potrošači (inventar zlatnih odgovora)

- `POST /api/v1/channels/{id}/recording/start`: `original_admission()`; idempotentan ponovni start ostaje prihvaćen kao danas (`api.py:217–227`).
- `GET /api/v1/storage`: `used_bytes = Q_o + Q_p_snimak` (isto značenje, 3.4); `accepting`/`refusal` iz `original_admission()`; `retention_eligible_sessions` dodatno traži `proxy_revision_archived ≥ revision` (5.5).
- Arhivski `session.json` (K11): **jedina razlika** posle split-a je vrednost `bytes` (Original-only umesto Original+Proxy); dokumentovano ograničenje + zlatni test sa maskiranim `bytes`; **pretpostavka** da nijedan potrošač ne čita `bytes` iz manifesta mora se potvrditi pre F2.3.
- Legacy `proxy_feed_events`: `unverified: legacy` kao u F1.
- Zlatni scenariji: normalan, legacy, spoljni URL, prazne sesije, aktivne, arhivirane, Proxy-only degradiran, stvarno nedostupan Original.

### 10.5 Contract v2.0, PTS/UTC, Clipper

Poruke, `proxy/contract-v2.schema.json`, PTS/UTC i HLS su bajt-za-bajt isti. ACK ostaje „posle trajnog TS + mape + commit-a u **Proxy** katalog“; nikakav cross-DB commit nije potreban. Original RO provera pri prijemu čita **jedan kratak snimak** (identitet sesije, timeline sidro, PTS granice, kraj sesije), zatvara se, tek onda počinje Proxy upis. Kodovi odbijanja su postojeći (K12): `session_not_found`, `storage_unavailable` (posle roka), `quota_exceeded`, `low_disk_space`; **nema novih kodova**. `duplicate` restore, conflict/late/unlisted stanja, `end_digest`, lease i finalnost generacije, `proxy_complete` i coverage netaknuti. Original `close_segment` zadržava `durable publish → Original transaction → playlist` i F1 S6. Clipper se proverava ugovornim fixtures bez novih ruta; **kompatibilnost sa stvarnim Clipper-om ostaje neproverena** i zasebna verifikacija je zahtev pre produkcije.

### 10.6 Fazne kapije (naredna podfaza ne počinje pre ispunjenja prethodne)

**Runtime gate:** dok svih pet podfaza nije prihvaćeno, razdvojeni raspored je **zatvoren** u svim okruženjima osim izolovanih test fixture-a: (a) `split_catalog` je podrazumevano u režimu `--dry-run` (izveštaj bez efekta); (b) korak M6 (`LAYOUT`) se ne izvršava osim kad je u konfiguraciji eksplicitna zastavica `layout_split_enabled`, koja **postoji tek od F2.5** i nema podrazumevano uključenu vrednost; (c) binarni koji ne poznaje `layout_protocol` odbija start pri `LAYOUT` (6.1). Zato F2.2 ne može aktivirati raspored sa već obrisanim `proxy_*` tabelama dok API/archiver još traže Proxy tabele u Originalu. Pre prvog stvarnog split-a potrebni su prihvaćeni F2.1–F2.5 **i** `--merge-back`.

| Podfaza | Kapija (ulaz) | Merljivi kriterijumi izlaza |
|---|---|---|
| **F2.1** šema i `ProxyStore` na posebnom fajlu | nezavisno prihvaćen ovaj dizajn | odvojeni autorizatori: 0 upisa Proxy koda u Original, 0 upisa Original koda u Proxy; 0 Original transakcija otvorenih tokom Proxy čekanja; legacy bez `LAYOUT` bajt-za-bajt isti izlazi; izolovani fixture za split; ACK samo posle TS+map trajnosti + Proxy commit-a; 271 DVR testova + Contract v2.0/PTS/UTC/`end_digest` testovi |
| **F2.2** migracija i merge-back | F2.1 prihvaćen | svaka tačka tabele 6.4 pokrivena (`SIGKILL` pre/posle efekta i između efekta i markera, I/O/`ENOSPC`); `--abort` samo `step < M4`; heš po tabeli, 0 gubitaka, I-B1.1 u svakoj sesiji; merge-back po 7.8; `LAYOUT` ostaje zatvoren (runtime gate) |
| **F2.3** API/archiver | F2.2 prihvaćen | zlatni odgovori (10.4), route diff = 0; Proxy zaključan/nedostupan pri startu i zahtevima: Original rute zdrave; arhiva: nijedan marker ne potvrđuje nekopiranu reviziju (trka, pad pre/posle Original commit-a); manifest `session.json` samo `bytes` razlika |
| **F2.4** kvote | F2.3 prihvaćen | testovi 9.7 (1)–(9) prolaze; 0 odbijanja `record()` zbog starosti snimka; paralelni prijem 0 prekoračenja `P` |
| **F2.5** reconciliation i izolacija | F2.4 prihvaćen | svaka stavka odeljka 8, oba smera red/fajl, idempotentno bez gubitka; izolacija 4.6 (Proxy brava 0/350 ms/3 s/7 s/30 s/nedostupan, blokiran `proxy_usage`, zagušen ingest, API+archiver) uz medijanu razlike ≤ 20 ms i najgori par ≤ 50 ms, 0 izgubljenih kadrova; 271 DVR + 102 F1 crash probe + Contract v2.0 + memorija ≤ 131.072 B; sva tri CI posla (`dvr`, `postgres`, `integration`) zelena na prihvaćenom SHA; tek tada se uvodi `layout_split_enabled` |

Svaka podfaza je zaseban draft PR sa pre/posle dokazom; nijedna se ne aktivira bez nezavisnog prihvatanja prethodne.

### 10.7 Preduslovi aktivacije split režima (D-F2-9)

Korak M0 (6.3) i svaki naredni start u split režimu **proveravaju sve** sledeće uslove; ako ijedan nije ispunjen, migracija se ne počinje (ništa se ne menja na disku, izlaz sa nenultim kodom i imenom neispunjenog uslova), a postojeći `LAYOUT` odbija start (fail closed):

1. **Politika Proxy kvote:** `proxy_quota_bytes` je eksplicitno zadat i prolazi validaciju 9.2 (nema podrazumevane vrednosti).
2. **Garantovana Original rezerva:** `R = Q − P ≥ M` i vrednosti `(Q, P, M)` zapisane u `LAYOUT.pending` (`config_epoch`); svi procesi koji se pokreću posle migracije moraju računati isti `config_epoch`, inače odbijaju start.
3. **Prihvaćen dizajn i podfaze:** nezavisno prihvaćene F2.1–F2.5 i `--merge-back` (10.6); zastavica `layout_split_enabled` postavljena u konfiguraciji.
4. **Potvrđene pretpostavke iz odeljka 12:** jedan Proxy writer proces, inventar potrošača `bytes` iz arhivskog manifesta, podrška `renameat2(RENAME_NOREPLACE)` i `flock` (provera sposobnosti izvršena alatom, ne pretpostavkom).
5. **Prostor za rezervne kopije:** slobodno mesto ≥ 2 × veličina `catalog.sqlite3` plus rezerva `M` (merenje `statvfs`).
6. **Zaustavljeni procesi** i prazan WAL (6.1, M0).
7. **Odsustvo nerešenih stanja:** nema `LAYOUT.pending`/`MERGE.pending` iz ranije migracije; nema neprihvaćenog `split_report` (`NEEDS_ACK`).

Legacy režim ne zahteva nijedan od ovih uslova i ostaje potpuno podržan.

## 11. Invarijante koje implementacija mora očuvati (zbirno)

| ID | Invarijanta |
|---|---|
| I-B1.1–3 | brojači bez dvostrukog obračuna; preračun iz redova, ne inkrement |
| I-B2.1 | recorder nit nikad ne dodiruje Proxy fajl, bravu ni IPC; čita samo memorijsku referencu snimka |
| I-B2.2 | nijedna Original RW transakcija ne obuhvata Proxy operaciju |
| I-B3.1–4 | jedan pisac po tabeli/koloni; nijedna transakcija u oba fajla; `archived` samo za pročitanu reviziju; nema DDL nad Proxy-jem u API/archiver-u |
| I-B4.1 | pri svakom prekidu stanje je prepoznatljivo po artefaktima i deterministički oporavljivo ili fail closed |
| I-B4.2 | izvor se ne briše pre verifikovanog rezultata; rezervne kopije se ne brišu automatski |
| I-B5.1 | merge-back ne gubi validan red i ne obračunava bajtove dvaput |
| I-B6.1 | Original rezerva `R = Q − P` je uvek dostupna; zastarelost ne pooštrava granicu |
| I-B6.2 | zbir Proxy prijema ≤ `P` pod konkurentnim `sid` |
| I-B6.3 | legacy režim: odluke o kvoti identične zatečenim (K5), bez obzira na isporučeni F2 kod |
| I-B6.4 | split režim nikad nije aktivan bez validiranog `P` i rezerve `R ≥ M`; nema podrazumevanog `P` |
| I-B7.1 | postojeća API polja zadržavaju ključ, tip i vrednost; 0 novih ruta; Contract v2.0, PTS/UTC, HLS i Original segmenti bajt-za-bajt isti |

## 12. Ograničenja i otvorena pitanja

- **Brojke:** 5 s (uzorkovanje), 4 KiB (veličina `proxy_usage`), 60 s (tolerancija budućeg vremena), 5 uparenih prolaza, medijana ≤ 20 ms / najgori ≤ 50 ms su **predlozi** i važe tek kad ih nezavisni recenzent prihvati; nijedna nije izmerena na ciljnom skladištu.
- **Trajnost:** dokazi su `SIGKILL`; nestanak napajanja je spoljni uslov (6.5).
- **Clipper:** nije proveren sa stvarnim klijentom (10.5).
- **Pretpostavke za potvrdu pre F2.1:** jedan Proxy writer proces (5.1); nijedan potrošač ne čita `bytes` iz arhivskog manifesta (10.4); `renameat2(RENAME_NOREPLACE)` ili ekvivalent i `flock` na ciljnom fajl-sistemu (nije mereno, ne meriti na radnom serveru).
- **Zatvoreno odlukama vlasnika:** ime Original fajla, obaveznost `--merge-back`, vlasnik `proxy_quota_bytes`, Proxy samostalno sprovodi kvotu, Original prioritet, bez novih ruta.
- **Zatvoreno (D-F2-9):** legacy režim zadržava ukupnu kvotu 0,95 Q kao podrazumevano ponašanje; split režim zahteva eksplicitno validiran `proxy_quota_bytes` i garantovanu rezervu `R`, bez podrazumevane vrednosti (9.1, 10.7).
- **Otvoreno za vlasnika:** nema; preostale su samo pretpostavke i predložene brojke iz ovog odeljka koje potvrđuje nezavisna revizija.
