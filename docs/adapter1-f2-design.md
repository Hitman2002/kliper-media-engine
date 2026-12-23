# ADAPTER-1 F2 — dizajn razdvajanja SQLite kataloga (verzija 3, ispravke posle revizije `44acb59`)

**Status: PREDLOG za nezavisnu reviziju. Ništa nije implementirano; implementacija F2.1–F2.5 nije odobrena.** Ova verzija zamenjuje verziju na `44acb59` (NO-GO: B2 zatvoren, B1 i B3–B7 imali preostale kontradikcije). Osnova: F1 spojen u `feature/local-media-pipeline` (`8427130`), [prihvaćeni dizajn](adapter1-corrected-design.md) (`dcbdd78`). Proxy Contract v2.0, PTS/UTC model i Original DVR ostaju neizmenjeni. Van opsega: F3, produkcioni adapter, VM, ISO, deployment, radni server, `main`. Osnovna arhitektura (Original u `catalog.sqlite3`, Proxy u `proxy.sqlite3`) i prihvaćene odluke vlasnika se ne menjaju.

Nezavisni izveštaji: `cc066f9` (SHA-256 `53f23e4f…aa5`) i `44acb59` (`/home/stankovic/Documents/Codex/2026-12-17/files-pasted-by-the-user-kliper/outputs/F2-30/Izvestaj.md`, SHA-256 `7c2c97df…f72`). Reference na kod: stanje na `8427130`; `dvr/*` je bajt-za-bajt isti na trenutnoj osnovi (`c668e22`).

| Nalaz | Odeljak | Šta je ispravljeno u v3 (prethodna kontradikcija je u Dodatku A) |
|---|---|---|
| B1 obračun prostora | [3](#3-b1--obračun-prostora) | dve izričite osnovice (javni zbir, osnovica Proxy kvote), jedan vlasnik za `C`, tačne očekivane vrednosti |
| B2 izolacija | [4](#4-b2--granica-neblokirajućeg-puta) | zatvoren; samo ograničen uvodni iskaz i dopune merenja |
| B3 vlasništvo, arhiva, playlist | [5](#5-b3--vlasništvo-arhiviranje-i-finalizacija-playliste) | matrica po operaciji, `failed`/retry, zatvoreni manifesti, okidači revizije, latch finalizacije |
| B4 migracija i oporavak | [6](#6-b4--migracija-i-oporavak) | jedan marker, ukinuta alternativa link/unlink, potpuna tabela stanja, M0a/M0b |
| B5 merge-back | [7](#7-b5--merge-back) | mapiranje po tabelama, jedinica klasifikacije = sesija, G1/G5 međustanja, prostor |
| B6 kvote | [9](#9-b6--kvote-zastareli-snimak-i-prioritet-originala) | matematički dokazane granice, nasleđeni višak, promena politike, rezervacije |
| B7 start i kapije | [10](#10-b7--start-restart-i-fazne-kapije) | jednokratni M0a uslovi odvojeni od starta uloga, tabela ishoda, kapije F2.1–F2.5 |
| reconciliation | [8](#8-reconciliation) | usklađeno |

Potvrđene odluke vlasnika koje ostaju na snazi: **D-F2-1** Original `catalog.sqlite3`; **D-F2-2** Proxy `proxy.sqlite3`; **D-F2-3** `--merge-back` obavezan pre migracije koja dozvoljava nove upise; **D-F2-4** administrator Engine-a određuje `proxy_quota_bytes`; **D-F2-5** Proxy samostalno sprovodi svoju kvotu; **D-F2-6** Original ima prioritet i rezervisan kapacitet; **D-F2-7** Clipper ne upravlja katalozima ni kvotama; **D-F2-8** bez novih REST ruta; **O-1, O-2, O-3** (odeljak 0) su potvrđene; **D-F2-9** legacy režim zadržava ukupnu kvotu 0,95 Q kao podrazumevano ponašanje, a split režim zahteva eksplicitno validiran `P` i rezervu `R ≥ M` bez podrazumevanog `P`.

## 0. Potvrđene odluke vlasnika O-1, O-2, O-3

Vlasnik je potvrdio O-1, O-2 i O-3 (uz navedene uslove). Odluke su **potvrđene vlasničke odluke**; ne menjaju D-F2-1…D-F2-9 niti zatvoreni nalaz B2. **Potvrda ovih odluka nije formalno prihvatanje kompletnog F2 dizajna**; F2.1–F2.5 nisu odobreni.

| ID | Odluka (potvrđena) | Uslovi vlasnika | Gde su sprovedeni |
|---|---|---|---|
| **O-1** | ENDLIST je **monoton i trajno evidentiran**; posle finalizacije playlista ne prelazi u nezavršeno stanje | definisano ponašanje prema naknadno pristiglim validnim podacima, novim generacijama i oporavku posle pada; nijedan validan snimak se ne gubi tiho | 5.7, 5.7a, testovi 5.8 |
| **O-2** | Original DVR ima prioritet i ne zaustavlja se **isključivo** zbog zastarelosti snimka ili nedostupnosti Proxy procesa; prihvaćeno je matematički ograničeno prekoračenje **meke logičke** kvote | granica precizna i nezavisno proverljiva; obuhvaćeni bajtovi u letu, paralelni kanali, oporavak i nasleđeni višak; **nikakva** vremenska granica bez dokaza; logička rezerva nije garancija fizičkog prostora; fizička zaštita i `ENOSPC` eksplicitni | 9.8 (T1–T3), 9.10, 9.11 |
| **O-3** | Pri smanjenju `P` postojeći validni snimci se ne brišu; Proxy odbija nove prijeme dok zauzetost ne dozvoli prijem po novoj kvoti; Original zadržava **novu** logičku rezervu | precizne granice ukupnog prekoračenja; T1, T2, T3 primenljivi pri paralelnim upisima, restartu, oporavku, promeni konfiguracije i otvorenim segmentima; T2 uključuje sve bajtove u letu | 9.6, 9.8, 9.11 |

Ranije razmatrane alternative (legacy „treperenje“ ENDLIST-a, vraćanje granice Originala na `R` posle zastarevanja, umanjenje garancije Originala za `E`) su **odbačene** ovim odlukama i ne postoje u dizajnu.

## 1. Zašto F2 i stanje u kodu

F1 je uklonio blokiranje recordera evidencijom feed događaja. Ostaje zajednički fajl: `Catalog.__init__` otvara `catalog.sqlite3` u WAL režimu sa `timeout=5` i izvršava šemu (`catalog.py:69–77`), `Catalog.transaction()` počinje `BEGIN IMMEDIATE` (`:109–116`), a `ProxyStore.__init__` na istoj konekciji izvršava svoju šemu i migracije (`proxy_store.py:565–610`). Proxy ingest i recorder su dakle pisci istog fajla i dele jednu pisarsku bravu.

**Cilj F2 (usko):** Original recorder put nema **softversku zavisnost** (SQLite brava, upit, čitanje fajla, IPC) od Proxy transakcija, Proxy brava i dostupnosti Proxy procesa. Zajednički CPU, GIL, disk, WAL I/O, `statvfs` i fizički prostor i dalje utiču na latenciju i ne obećavaju se; mere se (4.6). Original DVR segmenti, HLS izlaz, Contract v2.0 i PTS/UTC model ostaju bajt-za-bajt isti.

| # | Činjenica | Izvor |
|---|---|---|
| K1 | `sessions.bytes` povećava recorder u istoj transakciji u kojoj upisuje `segments` red (samo Original bajtovi) | `segmenter.py:685–705` |
| K2 | `sessions.bytes` povećava i `ProxyStore._commit` za TS + mapu proxy para, i u istoj transakciji vraća `archive_state` iz `archived` u `requested` | `proxy_store.py:1469–1473` |
| K3 | `Catalog.used_bytes()` = `SUM(sessions.bytes)` (Original + Proxy); koriste ga `Segmenter._open`, `POST …/recording/start`, `GET /api/v1/storage` i `ProxyStore` pri prijemu | `catalog.py:159`, `segmenter.py:283`, `api.py:217,646`, `proxy_store.py:1242` |
| K4 | API `size_bytes` = `SUM(segments.bytes)`, **samo Original** | `api.py:156`, `catalog.py:148–156` |
| K5 | Zatečeni Proxy limit: `used_total + payload + map > 0.95 · quota_bytes` → `quota_exceeded`; pre toga `storage.refusal(used)` (`quota_exceeded` ≥ `Q`, `low_disk_space`) | `proxy_store.py:1242–1246`, `storage.py:55–62` |
| K6 | `_conflict` čuva do 8 odbijenih parova po sesiji i **ne** uvećava `sessions.bytes`; bajtovi konflikta nigde nisu u bazi | `proxy_store.py:1475–1498` |
| K7 | Zaključavanje po sesiji `_lock(sid)`; nema globalne serijalizacije prijema | `proxy_store.py` |
| K8 | `Catalog` ne uključuje `PRAGMA foreign_keys=ON`; deklarisani `REFERENCES sessions(id)` se ne sprovode | `catalog.py:69–77` |
| K9 | API `create_app`/`store()` i archiver `run_once` konstruišu `ProxyStore` (DDL/DML u konstruktoru) | `api.py:67–76,118–124`, `archiver.py:116` |
| K10 | `proxy_media` ima samo `availability` (bez `reason`); `proxy_playlist()` vraća lokalni Proxy ako postoje redovi, inače `session.proxy_dvr_url` | `api.py:130–166` |
| K11 | `session.json` je ceo red `sessions` (`SELECT *`, uključujući `bytes`, `feed_*`); `catalog.json` sadrži `epochs`, `generations` (`SELECT *`, uključujući `lease_until_us`), `segments`, `gaps`, `time_gaps`, `drops`, `losses`, `feed_events`, `feed_evidence`, `complete`; konflikti se **ne** arhiviraju | `archiver.py:36–76,99–107` |
| K12 | Kodovi odbijanja: `quota_exceeded`, `low_disk_space`, `session_not_found`; prolazna greška skladišta se ponavlja do roka, zatim `storage_unavailable` | `proxy_store.py:621,1245`, `proxy_ingest.py:367–390` |
| K13 | Recorder ima samo `run/<channel>.lock`; ne postoji globalni protokol zaključavanja | `recorder.py:137–138` |
| K14 | `_ingest` zadržava validan objavljen par; `recover()` katalogizuje validne parove i čisti `.tmp-*` | `proxy_store.py:1196–1322,1517–1615` |
| K15 | `run_once` bira samo `archive_state IN ('requested','archiving')`; greška daje `failed` + `archive_copy_failed` za sesiju **i** operaciju (`finish_operations`); archiver sam ne ponavlja `failed`. Nova komanda sa **novim** ključem postavlja `requested` i briše grešku; isti ključ vraća istu (neuspelu) operaciju | `archiver.py:114–141`, `catalog.py:236–250` |
| K16 | `final(session)` je **čista funkcija bez trajnog stanja** koju svaki čitalac računa iznova (ENDED ∧ (sve generacije terminalne ∨ `now − ended_us > DRAIN_US`)); `_commit` je poziva u istoj transakciji u kojoj upisuje par. Nova generacija posle terminalnih može da vrati `final` na `False` | `proxy_store.py:1407,1498–1506` |
| K17 | Kolone `sessions` u `8427130`: `id, channel_id, external_event_id, assignment_id, state, health, created_us, started_us, ended_us, stop_requested, target_duration, error, archive_state, archive_error, proxy_dvr_url, bytes, feed_expected, feed_token, feed_journal, feed_closed, feed_final_crc` | `catalog.py:16–23` |
| K18 | Proxy tabele: `proxy_epochs` (PK `session_id,epoch`), `proxy_segments` (PK `session_id,epoch,seq`), `proxy_conflicts` (PK `id`, 7 kolona), `proxy_generations` (PK `session_id,generation`, uključuje `end_digest`), `proxy_losses`, `proxy_drops`; migracijom dodate `proxy_segments.contract_version/original_timeline/unlisted_reason` | `proxy_store.py:63–106,592–600` |

## 2. Ciljni raspored

| Fajl | Sadržaj |
|---|---|
| `catalog.sqlite3` (Original) | `sessions` (+ `proxy_revision_archived`), `segments`, `timelines`, `events`, `operations`, `recorders`, legacy `proxy_feed_events` (samo čitanje), nova `catalog_meta`, nove `catalog_quarantine_orphans` i `catalog_quarantine_conflicts` (7.6) |
| `proxy.sqlite3` (Proxy) | `proxy_epochs`, `proxy_segments`, `proxy_conflicts` (+ `bytes`), `proxy_generations`, `proxy_losses`, `proxy_drops`, nove `proxy_accounting`, `recording_refs`, `proxy_meta`, `proxy_playlist_state` |
| `proxy_usage` | izvedeni snimak Proxy upotrebe za recorder (4.3); ne čita se na recorder niti |
| `run/<channel>.proxy_snapshot` | poslednji validan snimak koji je recorderov **sopstveni** uzorkivač sačuvao radi bootstrap-a posle restarta recordera (9.3) |
| `LAYOUT` | **jedan** trajni marker rasporeda i migracije (6.2) |
| `catalog.lock`, `proxy.writer.lock` | kooperativna brava životnog ciklusa (6.1) i brava jedinog Proxy writer-a (5.1) |

Tabele Originala čije ime počinje sa `proxy_` su samo `proxy_feed_events`; ostale `proxy_*` tabele u Originalu postoje samo u legacy rasporedu. Uklanjanje u M5 radi se po **izričitoj listi od šest tabela** (`proxy_epochs, proxy_segments, proxy_conflicts, proxy_generations, proxy_losses, proxy_drops`), nikad po prefiksu. Strani ključevi preko fajlova se ukidaju (K8); pravila o postojanju sesije su u 3.6.

## 3. B1 — obračun prostora

**Prethodna kontradikcija (v2):** §3.1 je uključivao `C` (konflikte) u `Q_p`, §3.4 je takav zbir izjednačavao sa legacy `used_bytes`, a §3.8 je tražila razliku 0 B; zatim je §9.4 dodavao i karantin u `C`. Poziv zatečene `_conflict` (8 B + mapa 2 B) ostavlja legacy `used_bytes` na 0 uz 10 B na disku, pa formula za svež snimak daje 10, a ne 0. M3 je tražio I-B1.1 nad Originalom koji do M5 još sadrži `O + X`.

### 3.1 Veličine, vlasnici i osnovice

| Veličina | Definicija | Jedini autoritativni izvor | Vlasnik zapisa |
|---|---|---|---|
| `O(sid)` | bajtovi Original segmenata | `SUM(segments.bytes)` | recorder (keš `sessions.bytes`) |
| `X(sid)` | bajtovi Proxy parova (TS + mapa), **svi** redovi `proxy_segments` (listovani i nelistovani) | `SUM(ts_bytes+map_bytes)` nad `proxy_segments` | Proxy writer (keš `proxy_accounting.x_bytes`) |
| `C(sid)` | bajtovi sačuvanih konfliktnih parova | `SUM(proxy_conflicts.bytes)`; kolona `bytes` se upisuje u istoj transakciji u kojoj nastaje red; za redove iz migracije `stat` po fajlu (nedostajući fajl = 0 uz stavku u izveštaju) | Proxy writer (keš `proxy_accounting.c_bytes`) |
| `K(q)` karantin | redovi u `catalog_quarantine_*` (Original) imaju samo `row_json`; **ne nose brojane bajtove** (fizički ih pokriva `M`/`statvfs`) | — | `split_catalog`/`merge-back` |

Redovi `proxy_segments` i `proxy_conflicts` čija sesija ne postoji u Originalu (siročad, 3.6) i dalje pripadaju `X`, odnosno `C` **svoje** `sid` u `proxy_accounting` (oznaka `orphan=1`). Treća klasa ne postoji: bajt pripada tačno jednoj od `O`, `X`, `C`, a klasifikacija ide po izvornoj tabeli.

Dve **izričite** osnovice (nijedna se ne izvodi iz druge pretpostavkom):

| Osnovica | Formula | Gde se koristi |
|---|---|---|
| **Javni zbir** `U` | `Σ O + Σ X_sesija_koje_postoje` (isključuje `C` i siročad) = legacy `used_bytes()` | `GET /api/v1/storage` → `used_bytes`; poređenje pre/posle split-a |
| **Osnovica Proxy kvote** `Q_p` | `Σ (x_bytes + c_bytes)` po **svim** `sid` u `proxy_accounting`, uključujući siročad | Proxy admission i snimak `proxy_usage` (9) |

Dozvoljena razlika je tačno jedna i izričita: `Q_p − X_ukupno_postojećih = C_ukupno + X_siročadi`. Legacy ne broji `C` (K6) ni siročad; zato split-admission može biti **stroži** od legacy za iznos `C + X_siročadi` (nova F2 garancija, ne regresija legacy režima, koji ostaje nepromenjen — D-F2-9). Snimak `proxy_usage` nosi **oba** broja `x_bytes` i `c_bytes`, tako da `/storage` ostaje `U = Q_o + x_bytes_poznato` čak i kad Proxy nije čitljiv.

### 3.2 Semantika `sessions.bytes`

- **Legacy:** neizmenjeno `sessions.bytes = O + X` (K1, K2); `C` nije u njemu (K6).
- **Split:** `sessions.bytes = O`; povećava ga isključivo recorder u transakciji `close_segment` (K1). `ProxyStore` ne piše u `sessions`. `Catalog.used_bytes()` vraća `Q_o`.

**Invarijante B1:**
- **I-B1.1** posle M5 za svaku sesiju: `sessions.bytes = O`, `x_bytes = X`, `c_bytes = C`; nijedan fajl nije u dva brojača (preseci skupova imena fajlova Original i Proxy pari su prazni).
- **I-B1.2** pre M5: `sessions.bytes = O + X` osim istorijskog odstupanja (3.3).
- **I-B1.3** migracija i merge-back **preračunavaju iz redova**, nikad ne inkrementiraju; ponovljen preračun daje 0 B dodatka.
- **I-B1.4** `U(split) = U(legacy)` za iste podatke, osim potvrđenog (`--ack-bytes-report`) odstupanja, koje je razlika **tačno** jednaka zabeleženom `delta`.
- **I-B1.5** `Q_p = Σ X + Σ C` (po svim `sid`); razlika prema `U` je tačno zbir iz 3.1.

### 3.3 Transformacija pri migraciji

Za svaku sesiju (`o`, `x` iz redova; `observed = sessions.bytes`):
1. Očekivano `observed = o + x` → ciljno `sessions.bytes = o`, `x_bytes = x`, `c_bytes = Σ stat(konflikt fajlova)`.
2. `observed ≠ o + x` (istorijsko odstupanje) → **ništa se ne prepisuje tiho**: red u `split_report.json` (`sid, observed, o, x, delta = observed − (o+x)`), stanje `NEEDS_ACK`; nastavak tek komandom `--ack-bytes-report <sha256 izveštaja>`; tada se brojači postavljaju iz redova, a `observed` ostaje u `catalog_meta.pre_split_bytes` radi revizije.
3. **M3** proverava **planiranu projekciju** u izgrađenom fajlu `B` i izveštaju (Original još ima `O + X`; zahteva se `o + x + 0 = observed` ili stavka izveštaja). **M5** proverava **stvarno stanje** posle COMMIT-a (I-B1.1, I-B1.4). Dve provere se ne mešaju.

### 3.4 Tačne očekivane vrednosti (testovi)

| Scenario | legacy `sessions.bytes` | legacy `U` | M3 projekcija | stanje posle M5 (`sessions.bytes`; `x`; `c`; `U`; `Q_p`) | posle merge-back-a (`sessions.bytes`; `U`; razlika) |
|---|---|---|---|---|---|
| S1: `O/X/C = 600/200/10` (konflikt 8 B + mapa 2 B) | 800 | 800 | isto kao desno | 600; 200; 10; **800**; **210** | 800; 800; **0 B** |
| S2: prazna sesija `0/0/0` | 0 | 0 | 0 | 0; 0; 0; 0; 0 (red `proxy_accounting` nije obavezan) | 0; 0; 0 |
| S3: odstupanje `observed = 790`, `o+x = 800` | 790 | 790 | `delta = −10`, `NEEDS_ACK` | posle ACK: 600; 200; 0; **800**; 200 (`U` veći za tačno 10 = zabeleženi `delta`) | 800; 800; 0 |
| S4: siroče `X=50` bez sesije | — | — | red u izveštaju | `x_bytes=50, orphan=1`; `U` bez nje; `Q_p` +50 | red ide u `catalog_quarantine_orphans`; `U` bez nje |
| S5: zastareo snimak (`x_bytes=100` stariji od istine 200) | — | — | — | `/storage.used_bytes = Q_o + 100` (označeno zastarelim u dnevniku); brojači u katalozima su i dalje tačni; snimak nikad nije autoritativan | — |

Ponovljen preračun (`reconcile`) nad svakim scenarijem: 0 B dodatka, 0 duplo obračunatih fajlova (presek skupova imena fajlova Original i Proxy parova = ∅).

### 3.5 Potrošači obračuna

| Potrošač | Pre (K3) | Posle (split) |
|---|---|---|
| `Segmenter._open` (recorder nit) | `used_bytes()` ukupno | `original_admission()` (9.3): `Q_o` iz Originala + poslednja poznata vrednost iz memorije |
| `POST …/recording/start` | `storage.refusal(used_bytes())` | **isti** `original_admission()` |
| `GET /api/v1/storage` | `used_bytes` = ukupno | `used_bytes = Q_o + x_bytes` (`U`); `accepting`/`refusal` iz `original_admission()` |
| `ProxyStore` prijem | ukupno | Proxy admission (9.4): `Q_p` + `Q_o` (RO) |

### 3.6 Sesija, reference i strani ključevi

(1) Pri prijemu Proxy proverava sesiju kratkim RO upitom na Original; sesija ne postoji → `session_not_found`; Original nečitljiv → prolazna greška do roka, zatim `storage_unavailable`; **nikad** prihvatanje na osnovu keša. (2) `recording_refs(session_id PK, channel_id, created_us, first_seen_us, last_checked_us, status)` je Proxy keš **stabilnog identiteta sesije** (`channel_id`, `created_us`) za reconciliation i merge-back; nikad za autorizaciju prijema. (3) Red Proxy-ja čija sesija ne postoji je **siroče**: obeležava se, prijavljuje i ostaje. (4) Svaki Proxy upit je ograničen na `session_id`.

### 3.7 Kolone pri kopiranju i reconciliation brojača

Kopiranje je po **eksplicitnoj listi kolona** iz `PRAGMA table_info` oba fajla (ne `SELECT *`); skupovi kolona moraju odgovarati očekivanoj šemi (K18), inače fail closed. `reconcile` poredi `sessions.bytes` sa `O` i `x_bytes`/`c_bytes` sa `X`/`C`, svaki **unutar svog fajla**; neslaganje se ne popravlja tiho: izveštaj + preračun uz trag (`recount_at`, `before`, `after` u `catalog_meta`/`proxy_meta`).

### 3.8 Kriterijumi B1

- **Testovi:** tabela 3.4 (S1–S5) pre M3, posle M5 i posle merge-back-a; `_conflict` sa 8 B + 2 B (10 B na disku, legacy `U` nepromenjen, split `Q_p` +10, `U` nepromenjen); `NEEDS_ACK`; siroče; ponovljen `reconcile`; `size_bytes` nepromenjen (K4); `/storage.used_bytes` pre/posle jednak za isti ulaz; sesija arhivirana pre split-a.
- **Merljivo:** odstupanje `U` pre/posle = 0 B (ili tačno potvrđeni `delta`); 0 tihih prepisivanja; 0 duplo obračunatih fajlova; ponovljen preračun 0 B.

## 4. B2 — granica neblokirajućeg puta

**Status:** zatvoren na nivou dizajna (revizija `44acb59`). Ostaju dopune merenja i ograničen uvodni iskaz (odeljak 1).

### 4.1 Pravilo granice

Na **recorder/segmenter niti** (`Channel.record()`, `Segmenter.packet`, `_open`, `close_segment`, `finalize`) dozvoljeno je isključivo: (a) Original katalog preko vlastite konekcije, (b) `statvfs` Original korena, (c) čitanje **jedne već objavljene memorijske reference** na snimak. **Zabranjeno:** otvaranje/čitanje/`stat` `proxy_usage`, otvaranje `proxy.sqlite3`/`proxy_*`, bilo koja Proxy brava, `fsync` Proxy-ja, soket/cev/IPC ka Proxy-ju, `ATTACH`, logovanje prelaza svežine.

### 4.2 Nit uzorkovanja

Zasebna `daemon` nit (jedna po recorder procesu) svakih 5 s otvara `proxy_usage` (`O_RDONLY|O_NONBLOCK`, ≤ 4096 B), validira (4.3) i objavljuje **nepromenjiv** snimak jednom atomskom zamenom reference; recorder nit čita referencu jednom po odluci. Ista nit (nikad recorder nit) čuva poslednji validan snimak u `run/<channel>.proxy_snapshot` (atomski `tmp` + `rename`, najviše jednom u 60 s ili pri promeni) i jedina loguje svežinu. 5 s je **period pokušaja**, ne granica zastarelosti (9.8).

### 4.3 Sadržaj i validacija `proxy_usage`

`{schema:2, epoch, revision, x_bytes, c_bytes, proxy_quota_bytes, config_epoch, written_us}`; ≤ 4 KiB; jedini publisher je Proxy writer (atomski `tmp` + `rename`, trajnost nije potrebna jer se izvodi iz `proxy_accounting`). Validacija: tačan `schema`, `0 ≤ x_bytes, c_bytes ≤ 2^62`, `(epoch, revision)` ne opada u odnosu na prethodni prihvaćeni; `epoch` se menja pri svakom restartu Proxy writer-a, split-u i merge-back-u. `written_us` služi **samo dijagnostici** (nikad odluci). Nevažeći fajl se ignoriše (snimak ostaje poslednji poznat).

### 4.4 Šta Original-strana u API/archiver procesu ne sme

- Original RW transakcija (`BEGIN IMMEDIATE`) **ne sme obuhvatiti** Proxy upit, kopiranje, čekanje ni retry; rukovaoci rade u koracima (kratka Original transakcija → Proxy operacija → po potrebi nova kratka Original transakcija).
- Pravilo RO snimaka: **jedna kratka RO transakcija po fajlu**, zatvorena pre bilo kog kopiranja ili čekanja; unutar nje je dozvoljeno više `SELECT` (SQLite WAL daje dosledan snimak više tabela jednog fajla). Snimci **dva fajla nisu atomski jedan prema drugom** i dizajn nigde ne pretpostavlja suprotno (5.4).
- `PRAGMA query_only=1` na svakoj RO konekciji; nikad dugotrajna RO konekcija.
- `catalog.lock` je brava **životnog ciklusa** (6.1), nikad brava po upisu.
- API u split rasporedu ne izvršava Proxy DDL: koristi `ProxyStore.open_readonly` (10.4).

### 4.5 Ostali resursi

Odvojeni fajlovi ne ukidaju zajednički CPU, disk, WAL I/O ni `ENOSPC`. Garancija je ona iz odeljka 1: nema softverske zavisnosti recorder puta od Proxy-ja; fizičke latencije se mere.

### 4.6 Merljivi kriterijumi izolacije

- **Metrika:** najveće trajanje jednog `Channel.record()` poziva i trajanje `close_segment` u procesu recordera; **apsolutne** razlike se prijavljuju pored medijane.
- **Postavka:** isti ulaz (fixture `restart`, ≥ 6 s medija), 5 uparenih prolaza (kontrola bez Proxy aktivnosti naspram ispitnog uslova); izveštaj sadrži hardver, jezgro, fajl-sistem, `PRAGMA` vrednosti. Zadati **vremenski prozor držanja brave mora preklapati ceo ispitivani interval** (posebno za 30 s), što test sam potvrđuje merenjem trenutaka početka/kraja.
- **Prag (predlog, minimum za obe metrike):** medijana razlike ≤ 20 ms i najgori par ≤ 50 ms; nula izgubljenih kadrova i segmenata; Original segmenti bajt-za-bajt isti kao u kontroli; nula zabranjenih poziva (uključujući blokiran sampler, API i archiver).
- **Uslovi:** Proxy brava držana 0 / 350 ms / 3 s / 7 s / 30 s; `proxy.sqlite3` nedostaje / nečitljiv / pokvaren; `proxy_usage` nedostaje / pokvaren / cev bez pisca / sampler blokiran; zagušen ingest; API i archiver pod opterećenjem; sve istovremeno.
- **Statički dokaz:** čuvari nad `open`/`os.open`/`os.stat`/`sqlite3.connect` za `proxy.sqlite3*` i `proxy_usage*` na recorder niti; SQLite autorizator Original konekcije bez upisa u `proxy_*`; autorizator Proxy konekcije bez upisa u Original tabele; test koji u API/archiver rukovaocima potvrđuje `in_transaction == False` pri svakom Proxy pozivu.

## 5. B3 — vlasništvo, arhiviranje i finalizacija playliste

**Prethodna kontradikcija (v2):** matrica je dodeljivala `state` samo recorderu, iako API start/stop piše `pending`/`stopping`, a komanda arhive piše `archive_state`/`archive_error`; §5.4 je tvrdio da operacija `archive` „ostaje otvorena dok ne uspe“, a kod je ostavlja `failed` bez automatskog ponavljanja (K15); `generations()` je `SELECT *` sa `lease_until_us`; `SELECT *` za `sessions` bi izvezao novu kolonu; nije bilo početne revizije; `retention` je dopuštao `≥`, a §8 je tražio ponovno kopiranje kad je tekuća revizija niža; revizija je navođena za `proxy_conflicts` iako se ne arhivira; §10.5 je zatvarao Original snimak pre Proxy upisa, ali `_commit` danas proverava `final` u istoj transakciji (K16).

### 5.1 Procesi i uloge

| Proces | Original | Proxy | Napomena |
|---|---|---|---|
| recorder (po kanalu) | RW (po matrici 5.2) | **nikad** | nit uzorkovanja čita `proxy_usage` |
| API (komande, čitanje) | RW samo komande (5.2) | RO (`open_readonly`) | |
| Proxy writer uloga | **RO** (kratke provere, 4.4) | **RW** | jedina uloga sa `open_writer`; drži `proxy.writer.lock`; jedini publisher `proxy_usage` |
| archiver | RW samo `archive_state`, `archive_error`, `proxy_revision_archived`, `operations`(archive) | **RO** | |
| `split_catalog`, `reconcile` | RW pod `LOCK_EX` | RW pod `LOCK_EX` | offline |

**Jedan writer je proverljiv, ne pretpostavljen:** Proxy writer uloga pri startu uzima `flock(LOCK_EX|LOCK_NB)` na `proxy.writer.lock`; ako ne uspe, ne startuje kao writer (`proxy_missing`/`proxy_writer_busy`, 10.5) i **ne prima** pare. U početnom izdanju writer uloga je deo API procesa; više procesa zahteva novo odobrenje.

### 5.2 Matrica vlasništva po operaciji i koloni (Original)

| Operacija | Proces | Šta piše (jedna Original transakcija) |
|---|---|---|
| kreiranje sesije (`start`) | API | `sessions` INSERT (`state='pending'`, `feed_expected=0`, `created_us`, identitet) + `operations` |
| zahtev za zaustavljanje (`stop`) | API | `sessions.stop_requested=1`, `state='stopping'` (ako nije ENDED) + `operations` |
| životni ciklus snimanja | recorder | `sessions.state` (osim vrednosti iz prethodna dva reda), `health`, `error`, `started_us`, `ended_us`, `target_duration`, `bytes`, `feed_*`; `segments`, `timelines`, `events`, `recorders` |
| komanda `archive` | API | `sessions.archive_state='requested'`, `archive_error=NULL` (samo ENDED i ne `archived`); `archived` → operacija odmah `succeeded`; + `operations` |
| izvršenje arhiviranja | archiver | transakcija 1: `archive_state='archiving'`; transakcija 2: `archive_state∈{archived,failed}`, `archive_error`, `proxy_revision_archived`, `finish_operations(archive)` |
| ponovno otvaranje | archiver | CAS `UPDATE … SET archive_state='requested' WHERE archive_state='archived' AND proxy_revision_archived IS <pročitana vrednost>` kad se Proxy revizija razlikuje (5.4) |
| `catalog_meta`, `catalog_quarantine_*` | maintenance alat | samo pod `LOCK_EX` |
| `proxy_feed_events` (legacy) | niko | samo čitanje |

`state` i `archive_state` imaju **više pisaca po operaciji** (kao danas); jedinstvenost pisca važi za **(kolona, operacija)**, ne za kolonu. Postojeće trke legacy ponašanja (npr. komanda `requested` u toku `archiving`) se ne menjaju i nisu deo F2.

### 5.3 Proxy tabele

Sve tabele `proxy.sqlite3` pišu isključivo Proxy writer uloga i maintenance alati pod bravom. Sve Proxy transakcije su **jedna transakcija jednog fajla**; nijedna ne piše u oba fajla.

### 5.4 Arhivski ugovor: `failed`, retry, revizije i snimak

**Očuvana semantika (K15):**
1. Svaka greška arhiviranja (`OSError`, `Conflict`, **i nečitljiv Proxy ili njegova revizija**) → `archive_state='failed'`, `archive_error='archive_copy_failed'`, operacija `failed` sa istom greškom.
2. Archiver **ne ponavlja** `failed` sam. Vlasnik ponovnog zakazivanja je isključivo API komanda: **novi** idempotency ključ → `requested`, greška obrisana; **isti** ključ → ista (neuspela) operacija, bez novog zakazivanja.
3. Pad archiver-a u `archiving` ostavlja `archiving`; sledeći `run_once` ga preuzima.
4. `failed` se **ne** pretvara u `archived` niti `requested` zbog promene Proxy revizije; samo `archived` se ponovo otvara.
5. **Nedostupan Proxy nije „nema Proxy redova“:** `open_readonly` vraća različite ishode (`Unavailable` naspram praznog skupa); samo prazan skup uz uspešno čitanje znači „sesija nema Proxy podataka“ (`put_proxy` kao danas); `Unavailable` podiže `OSError` → tačka 1.

**Revizija.** `proxy_accounting.revision(sid)` raste **uvek**, i to **okidačima u samoj Proxy šemi** (ne disciplinom koda): `AFTER INSERT/UPDATE/DELETE` okidači na pokrivenim tabelama izvršavaju `UPDATE proxy_accounting SET revision = revision + 1 WHERE session_id = …` u istoj transakciji; za `proxy_generations` okidač je `AFTER UPDATE OF <sve kolone osim lease_until_us>`. **Pokrivene tabele (zatvorena lista, podudara se sa K11):** `proxy_epochs`, `proxy_segments` (redovi, `listed`, `unlisted_reason`), `proxy_generations` (sve kolone osim `lease_until_us`, uključujući `end_digest` i `state`), `proxy_losses`, `proxy_drops`, `proxy_playlist_state`. **Nisu pokrivene:** `proxy_conflicts` (ne arhiviraju se), `proxy_accounting`, `recording_refs`, `proxy_meta`.

**Zatvorena lista polja manifesta:**
- `catalog.json`: ključevi iz K11. Sve vrednosti koje potiču iz Proxy fajla pokrivene su revizijom, **osim** `generations[].lease_until_us`: ta vrednost je „vrednost u trenutku snimka“, informativna, **izričito izuzeta** iz poređenja (zlatni testovi je maskiraju); obnova lease-a ne menja reviziju, a prelaz generacije u terminalno stanje (promena `state`) menja. `feed_events` i `feed_evidence` potiču iz Originala (`proxy_feed_events` je samo za čitanje, F1 dnevnik je nepromenljiv posle kraja sesije).
- `index.m3u8`: funkcija listovanih redova, `target_seconds` i **latch-a** `proxy_playlist_state` (5.7), dakle isključivo Proxy snimka.
- `session.json`: **izričita lista kolona K17 bez `proxy_revision_archived`** (nikad `SELECT *`); posle split-a jedina razlika prema legacy je vrednost `bytes` (Original-only).

**Protokol archiver-a (po sesiji):** (1) **jedna kratka RO transakcija na Proxy-ju** izvuče sve pokrivene redove, latch i `R = revision`, zatvori se; (2) Original snimak sesije (zasebna kratka RO transakcija); (3) kopiranje fajlova i `fsync` bez otvorenih transakcija; (4) **jedna Original transakcija:** `archive_state='archived'`, `proxy_revision_archived = R` (revizija iz koraka 1, ne novija); (5) ako je stigla `R+1`, ona ostaje nekopirana i sledeći prolaz je otkriva. Manifesti zavise od dva snimka samo preko `session.id`; ništa iz `catalog.json`/`index.m3u8` ne zavisi od Original snimka.

**Početna revizija i regresija:**
- `proxy_revision_archived` je „nepoznata“ (`NULL`) dok je archiver ne upiše. Za sesije sa `archive_state='archived'` važi legacy garancija K2 (svaki kasniji Proxy commit je vratio `requested`): M2 u `B` postavlja `revision = 1`, a M5 u `F` postavlja `proxy_revision_archived = 1`; za ostale sesije sa Proxy redovima `revision = 1`, `proxy_revision_archived = NULL`. Sesije bez Proxy redova: `revision = 0`, `proxy_revision_archived = 0`.
- Archiver otvara ponovo (`archived → requested`) kad je `proxy_revision_archived IS NULL` uz `revision > 0`, ili kad je `proxy_revision_archived ≠ revision` (u **oba** smera, uključujući regresiju).
- **Retention** (5.5) traži **jednakost** `proxy_revision_archived = revision`, ne `≥`. Nepoznata ili regresirana revizija nikad ne daje podobnost.

### 5.5 Čitaoci

`retention_eligible_sessions` (`api.py:646+`) dodatno zahteva čitljiv Proxy i `proxy_revision_archived = revision` (nenulta jednakost ili `0 = 0`); nečitljiv Proxy → sesija se **ne** prijavljuje (izveštaj; ništa se ne briše).

### 5.6 Granice transakcija (zbirno)

(1) Recorder: jedna Original transakcija po `close_segment` (nepromenjeno). (2) API komanda: jedna Original transakcija. (3) Proxy prijem: kratko RO čitanje Originala (zatvoreno) → admission lock → Proxy transakcija (par + brojač + revizija okidačem) → oslobađanje rezervacije. (4) archiver: RO Proxy, RO Original, kopiranje, jedna Original transakcija. (5) finalizacija: kratko RO čitanje Originala → jedna Proxy transakcija (5.7). Nijedna transakcija ne obuhvata dva fajla.

### 5.7 Finalizacija Proxy playliste (latch)

**Problem (K16):** `final` je čista funkcija koju svako računa iznova. U split-u pisac bi odlučivao po starom snimku Originala: snimak `recording` → Original završi → protekne drain → ENDLIST je već objavljen → pisac po starom snimku lista još jedan par.

**Rešenje:** trajno stanje u **Proxy** fajlu, `proxy_playlist_state(session_id PK, closed_us, original_ended_us, basis)`, jedan red = „playlista je zatvorena“.
1. **Jedini postavljač** je Proxy writer. Redosled: (a) kratko RO čitanje Originala `(state, ended_us)` (zatvoreno); (b) u **Proxy transakciji** (`BEGIN IMMEDIATE`): ako red latch-a postoji → par se upisuje kao `unlisted_reason='playlist_closed'` (kao legacy za `final`); inače se računa `F(sid) = state∈ENDED ∧ ((postoji bar jedna generacija ∧ sve su terminalne) ∨ now − ended_us > DRAIN_US)` iz pročitanih vrednosti i **Proxy** generacija; ako je `F` istinit → upisuje latch i, ako je u toku prijem, par se u istoj transakciji upisuje **nelistovan** (`playlist_closed`, kao legacy).
2. **Monotonost:** `ENDED` je monotono (sesija se ne „odzavršava“), pa je zastareo snimak Originala bezbedan: daje samo `F=False`, tj. **odlaže** latch; nikad ne daje lažno `True`. Pogrešan lista par je moguć samo dok latch ne postoji, a tada ENDLIST nije objavljen.
3. **Tik:** Proxy writer svakih ≤ 1 s prolazi sesije sa završenim Originalom bez latch-a i postavlja latch kad je `F` istinit (bez para), da ENDLIST ne zavisi od dolaska novog para. Ako writer nije aktivan, ENDLIST se ne pojavljuje (u početnom izdanju je writer u API procesu, pa je dostupnost ista kao danas).
4. **Čitaoci** (API, archiver, `render_proxy`) prikazuju ENDLIST **isključivo** ako red latch-a postoji u njihovom Proxy snimku; ne računaju `final` sami.
5. **Poredak:** i latch i `_commit` su Proxy transakcije serijalizovane `BEGIN IMMEDIATE`-om nad jednim fajlom (jedan writer); posle COMMIT-a latch-a nijedan kasniji `_commit` ne može da liste par. **Nula promena liste posle ENDLIST-a** je posledica poretka, ne vremena.
6. **Razlika prema legacy (potvrđeno O-1):** (i) ENDLIST kasni najviše jedan tik; (ii) „treperenje“ legacy `final` (`True → False` kad se doda nova generacija posle terminalnih) više ne postoji; ponašanje posle latch-a je u 5.7a.
7. Latch je pokriven revizijom (5.4); archive kopija bez latch-a se posle postavljanja latch-a ponovo otvara.

### 5.7a Ponašanje posle latch-a: naknadni podaci, nove generacije, oporavak

| Situacija posle trajnog latch-a | Ponašanje (jedno) | Gubitak? |
|---|---|---|
| validan par stigne naknadno (isti ili raniji `(epoch,seq)` ili novi) | prolazi **isti** ingest, hash, `duplicate`/`conflict` i admission (9.4) kao i pre; upisuje se kao `listed=0`, `unlisted_reason='playlist_closed'` (kao legacy za `final`); TS + mapa ostaju na disku, broje se u `X`, ulaze u `catalog.json.segments` i arhivu (revizija raste); **ACK** se šalje po istom pravilu trajnosti kao za nelistovan par | **ne**: snimak je trajno sačuvan i vidljiv u dokazima; samo nije u HLS listi |
| nova generacija (`proxy_generations` red) | red se upisuje normalno (stanje, lease, `end_digest`), revizija raste; njeni parovi su nelistovani; latch se **ne** menja; `proxy_complete`/coverage/gaps se računaju po postojećim pravilima iz redova | ne |
| `restore` ranije nelistovanog para (`missing_or_corrupt`) | po postojećem putu; restaurirani par ne ulazi u listu posle latch-a | ne |
| pad pre COMMIT-a latch-a | latch ne postoji; ENDLIST nije bio dostupan nijednom čitaocu (čitaoci čitaju samo trajni latch); tik ga ponovo postavlja kad je `F` istinit; parovi koje `recover()` nađe na disku listaju se normalno | ne |
| pad posle COMMIT-a latch-a | latch je trajan (Proxy transakcija); parovi koje `recover()` katalogizuje posle pada upisuju se kao `playlist_closed` | ne |
| pad između objave fajlova para i Proxy COMMIT-a | `recover()` katalogizuje validan par (K14) uz isto pravilo (listovan samo ako latch ne postoji) | ne |
| nepodudarna ili oštećena stanja (latch bez Original sesije, latch bez generacija) | latch ostaje; izveštaj reconciliation; ništa se ne briše | ne |
| merge-back i ponovni split | `listed=0` redovi su trajni u tabeli `proxy_segments` pa lista nikad ne raste; sesije sa latch-om se upisuju u `catalog_meta.playlist_closed` (JSON lista `sid`) pri G3 i **ponovo seme-uju** latch pri M2 sledećeg split-a; u legacy rasporedu (između) važi legacy `final` (D-F2-3), pa je monotonost ENDLIST-a **garantovana samo u split rasporedu** | ne |

Nijedan validan snimak ne postaje nepostojeći zbog latch-a: razlika je samo u `listed`.

### 5.8 Invarijante i testovi B3

- **Invarijante:** I-B3.1 svaki par (kolona, operacija) ima jednog pisca iz 5.2; I-B3.2 nijedna transakcija ne piše u oba fajla; I-B3.3 `archived` nikad ne potvrđuje reviziju koju archiver nije kopirao; I-B3.4 API/archiver ne izvršavaju DDL nad Proxy-jem; I-B3.5 nijedna pokrivena promena bez porasta revizije (okidači); I-B3.6 posle latch-a nijedan par nije listovan.
- **Testovi:** promena samo generacije/gubitka menja reviziju; promena samo `lease_until_us` ne menja; Proxy se menja tokom arhiviranja (trka); pad pre/posle potvrde Original commit-a; Proxy nedostupan → `failed` (ne `archived`); isti ključ ponovljen posle `failed` vraća istu operaciju; novi ključ ponavlja; `archived` + nova revizija → `requested`; `NULL` i regresirana revizija → ne-podoban retention, ponovno kopiranje; latch između provere i commit-a (injektovana trka) → 0 parova posle ENDLIST; (5.7a) svaka vrsta kasnog para i nove generacije posle latch-a ostaje sačuvana, nelistovana, arhivirana i ACK-ovana; `SIGKILL` pre/posle COMMIT-a latch-a i između objave fajlova i commit-a; merge-back/ponovni split ne vraćaju ENDLIST unazad u split rasporedu; manifest `session.json` bajt-za-bajt isti osim `bytes`; `catalog.json` isti osim maskiranog `lease_until_us`.
- **Merljivo:** 0 lažno potvrđenih arhiva; 0 promena liste posle ENDLIST; 0 nedozvoljenih upisa (autorizatori); generisan test nad svim putanjama upisa: 0 pokrivenih promena bez porasta revizije.

## 6. B4 — migracija i oporavak

**Prethodna kontradikcija (v2):** posle M4 `rename`, a pre markera, `P` postoji uz `step=M3`; pravilo `step < M4` je dozvoljavalo `--abort`, što bi ostavilo `P` bez markera; alternativa `link`+`unlink` daje stanje u kome su `B` i `P` isti inode; M1 prekid pre upisa SHA nije imao pravilo; `VACUUM INTO` ne garantuje fizičku jednakost; M5 COMMIT je izjednačen sa završenim checkpoint-om; M6 preimenuje marker, a §6.2 traži `step=done`; marker ne određuje kada su trajno upisani `config_epoch` i `Q/P/M`; start je tražio jednakost sa istorijskim hešom živog fajla; M0 je pisao WAL, a 10.7 obećavao 0 izmena.

### 6.1 Kooperativna brava životnog ciklusa

`catalog.lock`: svaki proces pri startu, **pre prve operacije nad katalozima**, uzima `flock(LOCK_SH)` i drži ga celog života; zatim čita marker i odlučuje (6.3). Migrator uzima `flock(LOCK_EX|LOCK_NB)`; ako ne uspe, ne radi ništa. `LOCK_SH` je deljen: drugi proces **sme** da startuje dok prvi radi (10.5). Nema brave po upisu. Stari binari koji ne poznaju protokol: preduslov migracije je njihovo zaustavljanje i onemogućen ponovni start (administratorska radnja, komanda `--confirm-stopped`); `catalog_meta.layout_protocol` mora biti poznat svakom novom binarnom.

### 6.2 Jedan marker `LAYOUT` i klase efekata

`LAYOUT` je JSON `{protocol, layout_id (UUID), seq, phase, plan_sha256, policy:{Q,P,M,config_epoch}, artifacts:{backup_f:{name,sha256_logical}, building:{name,sha256}, proxy:{sha256}}, history:[…]}` koji se menja **samo** atomskom zamenom (`tmp` u istom direktorijumu + `fsync` + `rename` + `fsync` direktorijuma); svaka zamena uvećava `seq`. **Postoji jedan marker**; ne postoje `LAYOUT.pending` ni `MERGE.pending`. `phase ∈ {M0..M5, active, G0..G5}` znači „svi efekti **zaključno sa ovim korakom** su trajni i verifikovani“; sledeći efekat može biti odsutan, delimičan ili završen (tabela 6.5). Terminalni dokaz merge-back-a je preimenovanje u `LAYOUT.merged.<layout_id>`; legacy = nema `LAYOUT`.

**Klase efekata** (koriste se u M0a/M0b i 10.7):
1. **izvorni podaci:** redovi i mediji oba kataloga, `sessions.bytes`;
2. **tehničke promene:** `wal_checkpoint`, `-wal`/`-shm`, privremeni fajlovi sa imenom koje sadrži `layout_id` ili `.f2-probe.*`;
3. **markeri:** `LAYOUT*`, `catalog_meta`, `proxy_meta`.

**Trajno aktivna konfiguracija** je isključivo `LAYOUT.phase='active'` sa `layout_id` jednakim u `LAYOUT`, `catalog_meta.layout_id` (Original) i `proxy_meta.layout_id` (Proxy), uz poznate `protocol` i `schema_version`. `policy` u markeru je **informativna** (stanje pri aktivaciji); politika se **ne** poredi pri redovnom startu (9.7). Pri redovnom startu se **ne** porede heševi sadržaja živih fajlova; heševi služe samo migratoru pod `LOCK_EX` nad mirnim fajlovima (M3, G4).

### 6.3 Funkcija `layout_state()` (totalna)

Ulaz: `LAYOUT` (odsutan | `phase`), prisustvo `proxy.sqlite3` (P), `proxy.sqlite3.building.<id>` (B), `catalog_meta` u Originalu (`layout`, `layout_id`), artefakti (rezervne kopije, `*.merged-*`). Izlaz je tačno jedno od: `LEGACY`, `MIGRATING(phase)`, `ACTIVE`, `ACTIVE_PROXY_MISSING`, `MERGING(phase)`, `UNKNOWN`. Svako stanje koje nije u tabeli 6.5 je `UNKNOWN` (fail closed: nijedna uloga ne startuje; izlaz sa opisom; nikad automatsko brisanje ni pravljenje fajla). Poznati završeni artefakti (rezervne kopije i `*.merged-*` čiji je `layout_id` u `catalog_meta.history` ili u `LAYOUT.merged.*`) ne dovode do `UNKNOWN`.

### 6.4 Koraci

**M0a — čista provera (nula izmena bilo koje klase; ni WAL, ni privremeni fajl):** konfiguracija i validacija politike (9.2), `layout_split_enabled` i `accepted_f2_ref` (10.6), podfaze i pretpostavke (10.7), `capabilities.json` (dokaz sposobnosti `renameat2(RENAME_NOREPLACE)` i `flock` za **ovaj** `st_dev`/fajl-sistem, nastao komandom `--probe-capabilities` koja je zasebna tehnička radnja klase 2 u sopstvenom direktorijumu `.f2-probe.<pid>` koji briše), prostor (6.7), `LOCK_EX|LOCK_NB`, nepostojanje `LAYOUT` i stranih artefakata. **Neuspeh u M0a: 0 izmena bilo koje klase.**

**M0b — priprema (klasa 2 i marker):** potvrda zaustavljenosti (`--confirm-stopped`, `run/*.lock` slobodni), `wal_checkpoint(TRUNCATE)` (busy ≠ 0 → izlaz; ostaju samo tehničke izmene), `integrity_check`, upis `LAYOUT phase=M0` (`fsync` fajla i direktorijuma). Neuspeh u M0b: 0 izmena klase 1 i 3 (osim eventualno već upisanog `M0`).

- **M1 rezervna kopija:** `VACUUM INTO catalog.pre-split.<id>.partial` → `fsync` → objava neprepisujućim imenom → **logički heš** (po tabelama, redosled po PK, sve kolone) kopije i izvora u marker (`phase=M1`). Fizička jednakost se **ne** zahteva; poređenje je logičko. Završena kopija se ne briše automatski.
- **M2 izgradnja:** `proxy.sqlite3.building.<id>`: ciljna šema, kopiranje redova (`ATTACH` samo ovde, jedan proces, `LOCK_EX`), `proxy_accounting`, `recording_refs`, `proxy_conflicts.bytes`, početna revizija (5.4), `proxy_meta` (`layout_id`, `schema_version`, `policy`); `wal_checkpoint(TRUNCATE)`, `journal_mode=DELETE`, **bez** `-wal/-shm`; `fsync` fajla i direktorijuma; SHA-256 fajla u marker (`phase=M2`).
- **M3 provera (čista):** po tabeli heš nad redosledom PK sa **svim** kolonama; skup PK-ova (ne samo broj redova); I-B1.1 projekcija (3.3); referentne provere (3.6); `integrity_check`; `NEEDS_ACK` ako treba; SHA `B` mora odgovarati upisanom (`phase=M3`, `artifacts.proxy.sha256 = SHA(B)`).
- **M4 objava Proxy-ja:** **isključivo** `renameat2(RENAME_NOREPLACE)` `B → proxy.sqlite3` (jedno ime, jedan inode); ako nije podržano → M0a nije prošao (nema `link`+`unlink` alternative); `fsync` direktorijuma; (`phase=M4`).
- **M5 uklanjanje iz Originala:** jedna Original transakcija: `DROP` šest tabela po izričitoj listi (2), `sessions.bytes = O`, dodavanje kolone `proxy_revision_archived` (ako već ne postoji) i njena početna vrednost (5.4), `catalog_meta` (`layout='split'`, `layout_id`, `layout_protocol`, `schema_version`, `policy`, `k_boot = Σ x_bytes`, `pre_split_bytes`, `history`); `COMMIT`; **zatim** `wal_checkpoint(TRUNCATE)` sa `busy=0` i proverom da je `-wal` prazan; tek tada `phase=M5`.
- **M6 aktivacija:** provera: `layout_id`, `schema_version`, `protocol` jednaki u `LAYOUT`, `catalog_meta`, `proxy_meta`; `phase=active`. **Tek tada** su dozvoljeni novi upisi u Proxy fajl i start ostalih uloga.

### 6.5 Tabela stanja i oporavka (ulaz za svaki prekid)

`F` = Original, `P` = `proxy.sqlite3`, `B` = building, „kopija“ = `catalog.pre-split.<id>`. Autoritativan podatak: **do COMMIT-a M5 jedini autoritativan je F** (P i B su izvedeni); od COMMIT-a M5 je F autoritativan za Original domen, P za Proxy domen; kopija je samo izvor oporavka. „Dozvoljeno“ = jedine operacije koje alat sme da izvrši; svaki start svake uloge je u ovim stanjima **odbijen**.

| # | `phase` | F | P | B / kopija | Stanje | Dozvoljeno | Ishod (jedan) |
|---|---|---|---|---|---|---|---|
| 1 | — | legacy, bez `catalog_meta.layout` | — | — | `LEGACY` | redovan legacy rad | — |
| 2 | — | bilo koje | P ili B ili kopija koje `history` ne poznaje | | `UNKNOWN` | izveštaj | ništa se ne menja |
| 3 | M0 | legacy | — | kopija: nema / delimična (`.partial`) / objavljena a ne zapisana | `MIGRATING` | `--resume`, `--abort` | objavljena kopija: logički heš jednak izvoru → zapiši `M1`; delimična (naše ime): obriši **samo** `.partial.<id>`, ponovi M1 |
| 4 | M1 | legacy | — | B: nema / delimičan / kompletan a ne zapisan | `MIGRATING` | `--resume`, `--abort` | delimičan: obriši `B.partial.<id>`, ponovi M2; kompletan: puna M3 provera, odgovara → zapiši `M2`, inače obriši B i ponovi |
| 5 | M2 | legacy | — | B zapisan | `MIGRATING` | `--resume`, `--abort` | M3 (čista) → `M3` |
| 6 | M3 | legacy | — | B prisutan, P ne postoji | `MIGRATING` | `--resume`, `--abort` | M4 |
| 7 | M3 | legacy | **P prisutan**, B ne postoji | | `MIGRATING` | `--resume` **samo** | SHA(P) = `artifacts.proxy.sha256` → zapiši `M4`; nejednak → `UNKNOWN`. **`--abort` odbijen jer je P objavljen** |
| 8 | M3 | legacy | P **i** B prisutni | | `UNKNOWN` | izveštaj | spoljna smetnja; ništa se ne menja |
| 9 | M4 | legacy | P | | `MIGRATING` | `--resume` | M5 |
| 10 | M4 | **split** (COMMIT M5 trajan) | P | | `MIGRATING` | `--resume` | `catalog_meta.layout_id = layout_id` → checkpoint(TRUNCATE) → provera praznog `-wal` → zapiši `M5` |
| 11 | M4 | **split** (WAL commit, checkpoint nezavršen) | P | | isto kao 10 | | isti ishod; checkpoint je potvrđen tek proverom, ne pretpostavkom |
| 12 | M5 | split | P | | `MIGRATING` | `--resume` | M6 → `active` |
| 13 | active | split, `layout_id` jednak | P, `layout_id` jednak | | `ACTIVE` | redovan rad uloga (10.5) | — |
| 14 | active | split, `layout_id` jednak | **nema P** | | `ACTIVE_PROXY_MISSING` | Original uloge rade; writer uloga **ne** pravi prazan P | — (10.5) |
| 15 | active | `layout_id` različit/odsutan | bilo | | `UNKNOWN` | izveštaj | ništa |
| 16 | G0–G5, `LAYOUT.merged.*` | videti 7.3 | | | `MERGING` / `LEGACY` | `--resume-merge`, `--abort-merge` (samo pre G3 COMMIT-a; briše samo sopstvene scratch fajlove i vraća `phase=active`) | 7.3 |

**`--abort`:** dozvoljen **po stvarnom odsustvu objavljenog P** (i `F.layout` legacy, `phase ≤ M3`), ne po vrednosti polja `step`. Postupak: obriši **samo** sopstvene `.partial.<id>` i `B` (nezapisane/skriptne); **završene** rezervne kopije ostaju; poslednje uklanja `LAYOUT`. Za objavljeni P jedini put je `--resume`; posle aktivacije jedini put unazad je `--merge-back`.

**Idempotentnost:** svaki red ima tačno jedan dozvoljen ishod; ponovljen `--resume` iz istog stanja daje isto stanje; prekid samog oporavka vraća u isti red tabele.

### 6.6 Trajnost: `SIGKILL` naspram gubitka napajanja

- `SIGKILL`/pad procesa: garancije iz 6.5 se **dokazuju testovima** (`failpoint` + pravi `SIGKILL` pre i posle svakog efekta i **između efekta i markera**, i u toku samog `--resume`).
- Gubitak napajanja: zavisi od `fsync` fajlova **i direktorijuma** i od barijera fajl-sistema; **nije dokazan** `SIGKILL` testovima i nije izmeren na ciljnom skladištu; ostaje dokumentovano ograničenje. Merenje na radnom serveru nije dozvoljeno.
- Ne pretpostavlja se atomarnost dve baze; M4 i M5 su dva odvojena trajna efekta sa različitim redovima u 6.5. Gubitak `P` posle M5 (kvar medija) je van modela `SIGKILL`; kopija i `LAYOUT` ostaju, a oporavak je ručan.

### 6.7 Prostor

Potrebno slobodno mesto za M1–M5: `size(F) + size(B) + WAL_M5 + M ≤ 3·size(F) + M` (kopija ≤ `size(F)`, `B` ≤ veličina `proxy_*` redova u F ≤ `size(F)`, WAL za `DROP` ≤ `size(F)`); proverava se u M0a **i ponovo** pre M1, M2 i M5. Za merge-back: 7.8. Nedovoljan prostor = bezbedno odbijanje pre efekta; posle oslobađanja `--resume`.

### 6.8 Kriterijumi i testovi B4

- **Testovi:** pravi `SIGKILL` za **svaki** red tabele 6.5 i oba prelaza (efekat→marker, marker→sledeći efekat); `--abort` iz redova 3–6 uspeva, iz reda 7 odbijen; `UNKNOWN` redovi (2, 8, 15) ne menjaju nijedan fajl; start svake uloge u svakom stanju; `ENOSPC` u M1, M2, M5 (izolovani `tmpfs`); drugi proces drži `LOCK_SH` → migrator ne počinje; checkpoint busy → izlaz sa samo tehničkim izmenama; M0a neuspeh = 0 izmena (poređenje stabla pre/posle); ponovljen `--resume`, prekinut `--resume`; stvarno poređenje logičkih heševa po tabeli.
- **Merljivo:** pokrivenost redova tabele 6.5 = 100%; tačno jedan dozvoljen ishod po stanju; 0 startova nad nepotpunom migracijom; 0 izgubljenih redova ili medija; broj redova nije imenilac pokrića — poredi se skup PK-ova i heš.

## 7. B5 — merge-back

**Prethodna kontradikcija (v2):** G3 je zahtevao legacy šemu a G4 identičan heš svih kolona, iako `proxy_conflicts` ima 7 (legacy) naspram 8 (split) kolona; za `proxy_accounting`, `recording_refs`, `proxy_meta` nije postojao legacy ekvivalent; klasifikacija „identičan duplikat/konflikt“ pretpostavlja da F ima `proxy_*` redove, a M5 ih uklanja; karantinske tabele su nosile prefiks `proxy_` pa ih je M5 brisao; nije definisano kako razlikovati legitimnu promenu od zamene identiteta sesije; pad posle G0 pre kraja G1 nije imao nastavak; u G5 je postojao `LAYOUT.merged` dok je P imao staro ime; preduslov prostora `2·F+M` ne pokriva veliki P.

### 7.1 Svojstva

Merge-back **ne gubi** nijedan validan red iz bilo kog kataloga, sabira bajtove tačno jednom (preračunom), može da se prekine u svakom koraku i nastavi, i **nikad ne briše izvor**. Standardni rollback je isključivo merge-back (D-F2-3); destruktivni rollback ne postoji (7.7).

### 7.2 Mapiranje šeme u oba smera

| Tabela | Ključ identiteta | Stabilna polja | Promenljiva polja | Samo split | Smer nazad (legacy) |
|---|---|---|---|---|---|
| `proxy_epochs` | `session_id, epoch` | `fps, original_pts, elapsed_us, frame_step, mux_offset` | `finished, last_sequence, failure` | — | iste kolone |
| `proxy_segments` | `session_id, epoch, seq` | sve osim donjih | `listed, unlisted_reason` | — | iste kolone (uključujući `contract_version`, `original_timeline`) |
| `proxy_conflicts` | `id` | svih 7 | — | **`bytes`** | **7 kolona**, `bytes` se ne prenosi (ostaje u `*.merged-*` i izveštaju; pri sledećem split-u se računa `stat`-om) |
| `proxy_generations` | `session_id, generation` | `contract_version, original_timeline, start_original_pts, backend, active_backend, device, profile, fps, owner, reserved_us, started_us` | `state, lease_until_us, finished_us, last_sequence, dropped, last_range, exit_code, failure, confirmed_end, end_digest` | — | iste kolone |
| `proxy_losses` | `session_id, generation, seq_from` | sve | — | — | iste |
| `proxy_drops` | `session_id, generation, seq` | sve | — | — | iste |
| `proxy_accounting`, `recording_refs`, `proxy_meta`, `proxy_playlist_state` | — | — | — | **izvedene/tehničke** | nemaju legacy ekvivalent; **ne prenose se**; ostaju u `proxy.sqlite3.merged-*`; pri sledećem split-u se izvode iz redova (latch se ponovo postavlja kad je `F` istinit) |

**Kanonski heš** tabele `H_t` = SHA-256 nad redovima u poretku PK-a, svaki red kao kanonski JSON nad **legacy kolonama** (znači `bytes` je izuzet iz `H_t`; zaseban `H_bytes` pokriva `bytes`). Umetanje je po **izričitoj listi kolona** (ne pozicioni `INSERT`), pa legacy tabela od 7 kolona i zatečeni `INSERT` sa 7 vrednosti ostaju ispravni. `proxy_feed_events` ostaje u Originalu u oba rasporeda i merge-back ga ne dira.

### 7.3 Koraci i oporavak

Preduslovi kao M0a/M0b (6.4), uz prostor 7.8. **Jedinica klasifikacije je sesija:** sve redove jedne `sid` iz šest tabela razmatra se zajedno, pa zavisni segmenti, gubici i generacije nikad ne ostaju razdvojeni.

- **G0:** `LAYOUT.phase=G0` (marker iz `active`; `fsync`). Od sada svaki start je odbijen.
- **G1:** `VACUUM INTO` **obe** baze u `catalog.pre-merge.<id>.sqlite3` i `proxy.pre-merge.<id>.sqlite3` (isti `partial` → objava → logički heš protokol kao M1); `phase=G1` tek kad su **obe** objavljene i zapisane.
- **G2 priprema i klasifikacija:** F **mora** biti `layout='split'` i **ne sme** imati nijednu od šest tabela (inače `UNKNOWN`: F nije split katalog). Za svaku `sid` iz P: **(a) uključi** — sesija postoji u F i identitet `(channel_id, created_us)` iz `recording_refs` se poklapa sa `sessions`; **(c) konflikt identiteta** — sesija postoji sa različitim identitetom (zamenjena sesija); **(d) siroče** — sesija ne postoji u F. Rezultat je `merge_report.json`; ako postoji (c) → `NEEDS_ACK` (`--ack-conflicts <sha256>`; potvrda ovlašćuje nastavak **bez** tih grupa, one ostaju u karantinu; odbijanje = `--abort-merge`). Ne postoji automatsko rešavanje.
- **G3 primena (jedna Original transakcija):** kreira šest tabela po legacy DDL-u; umeće grupe (a) po izričitim kolonama; grupe (c) i (d) ide u `catalog_quarantine_conflicts` / `catalog_quarantine_orphans` (`merge_id`, `sid`, `source_table`, `row_json`, oba identiteta za (c)); preračuna `sessions.bytes = O + X` za grupe (a) (3.2); arhivska pravila (7.5); `catalog_meta` (`layout='legacy'`, `merge_id`, `history`); `COMMIT`; `wal_checkpoint(TRUNCATE)`.
- **G4 provera:** (i) po tabeli `H_t(P ∩ grupe a) = H_t(F)` i skup PK-ova (digest svakog PK-a) jednak; (ii) `count(P_t) = count(F_t) + count(karantin_t)` **i** multiskup PK digesta `P_t = F_t ⊎ karantin_t`; (iii) `row_json` karantina se heš-poklapa sa izvornim redovima; (iv) `sessions.bytes = O + X` iz redova; (v) F1 tragovi: fajlovi dnevnika (ime, veličina, heš), `feed_final_crc` i `end_digest` (kolona) nepromenjeni; (vi) Original segmenti netaknuti; (vii) `integrity_check`. Tek tada `phase=G4`.
- **G5:** (1) `proxy.sqlite3 → proxy.sqlite3.merged-<UTC>.<id>` neprepisujuće (`renameat2`, `fsync` direktorijuma); (2) `phase=G5`; (3) `LAYOUT → LAYOUT.merged.<id>` (jedno atomsko preimenovanje je **završetak**). Redosled je namerno takav da `LAYOUT` ostane do poslednjeg koraka, pa nema stanja u kome `LAYOUT.merged` postoji a `P` ima staro ime.

**Tabela stanja merge-back-a** (svaki start odbijen u svim redovima 16a–16h osim završnog):

| # | `phase` | F | P | Ishod |
|---|---|---|---|---|
| 16a | G0 | split | P | kopije: nema/delimične/objavljene-nezapisane → postupak iz reda 3 za obe; `--abort-merge` dozvoljen |
| 16b | G1 | split | P | G2 |
| 16c | G1/G2 sa `NEEDS_ACK` | split | P | samo `--ack-conflicts` ili `--abort-merge` |
| 16d | G2 ack | split (nema šest tabela) | P | G3 (transakcija atomska: pad = ništa) |
| 16e | G2 | **legacy-merged** (`catalog_meta.merge_id = merge_id`) | P | zapiši `G3`; G3 se **ne** ponavlja; `--abort-merge` **odbijen** |
| 16f | G3 | legacy-merged | P | G4 → `G4` |
| 16g | G4 | legacy-merged | P (staro ime) | G5 (1) |
| 16h | G4 | legacy-merged | nema P; `*.merged-*.<id>` postoji | `G5` pa preimenovanje markera |
| 16i | — (`LAYOUT.merged.<id>`) | legacy | nema P | `LEGACY`; ponovljena komanda je no-op sa izlazom 0 |

### 7.4 Prelaz: arhiva i revizije

Za svaku grupu (a): `proxy_revision_archived` se u F **zadržava kolonom** (legacy ga ne koristi), ali se pravilo K2 ponovo primenjuje ovako: ako je `archive_state='archived'` **i** `proxy_revision_archived = revision` (poslednja revizija P) → ostaje `archived` (legacy garancija: nema novijeg od kopije); inače → `archive_state='requested'` (jedina promena `archive_state` u merge-u, zapisana u izveštaju). `session.json` se i u legacy rasporedu piše po izričitoj listi kolona K17 (5.4), pa postojeća kolona ne menja izlaz.

### 7.5 Dvosmerno očuvanje

Nove Original redove F već ima (G3 ništa ne briše iz F); nove Proxy redove umeće G3; `proxy_feed_events` ostaje; F1 dnevnici su fajlovi; `end_digest` ide kao kolona reda generacije.

### 7.6 Karantin

`catalog_quarantine_orphans(source_table, sid, source_pk_json, row_json, merge_id, first_seen_us)` i `catalog_quarantine_conflicts(source_table, sid, source_pk_json, row_json, f_identity_json, p_identity_json, merge_id, first_seen_us)` su **tabele dokaza u Originalu** i **ostaju u F** u svakom rasporedu (M5 ih ne dira, ne vraćaju se u P pri ponovnom split-u). Ne nose brojane bajtove (3.1); fajlovi siročadi ostaju na disku netaknuti. Round-trip poredi `H_t` normalnih redova **i** zaseban heš karantina; pošto karantin ostaje u F, ishod je deterministički.

### 7.7 Zabranjeno

`--discard-after-split` ne postoji; ne postoji komanda koja briše `proxy.sqlite3`, rezervne kopije ili `*.merged-*`; standardni rollback je isključivo `--merge-back`.

### 7.8 Prostor, testovi i kriterijumi B5

- **Prostor:** `size(F) + 3·size(P) + M` (kopije `F` i `P`, rast `F` do `size(P)`, WAL do `size(P)`); proverava se u M0a i pre G1 i G3; nedovoljno = bezbedno odbijanje, nastavak posle oslobađanja.
- **Testovi (dva uzastopna ciklusa split → upisi na obe strane → merge-back → split):** novi upisi na **obe** strane; novi legacy konflikt posle povratka; konflikt identiteta (odbijen i odobren/ACK); siroče; prekidi oko **oba** backupa i **svakog** rename-a (G1, G5(1), G5(3)); pad pre G3, usred, između COMMIT-a i markera; odbijanje prepisivanja postojećeg `*.merged-*`; nedovoljan prostor; oštećen izvor.
- **Merljivo:** 0 izgubljenih validnih ključeva i 0 izgubljenih sadržaja konflikata (skup PK digesta, oba smera); 0 B dupliranja; iste F1 tragove i `end_digest`; ponovljen `--resume-merge` posle bilo koje tačke daje isto stanje; rezervne kopije i `*.merged-*` prisutne posle svakog scenarija.

## 8. Reconciliation

`dvr reconcile` je offline alat (pod `LOCK_EX`); svaka promena je jedna transakcija **jednog** fajla. `recover_generations` je Proxy-only (nema Original RW).

| Stanje | Postupak |
|---|---|
| validan kompletan par na disku, nema reda | verifikuj `session_id`/PTS/UTC i heš; validan → **katalogizuj jednom** (to **nije** novi prijem: ne prolazi kroz Proxy admission, ali se broji, 9.5); nevalidan → izveštaj i zaštita dokaza (`…/proxy/quarantine/`), ništa se ne briše |
| red bez TS ili mape ili sa pogrešnim SHA | `unlisted_reason='missing_or_corrupt'` po postojećem `restore`; inače GAP; izveštaj |
| `.tmp-*` | čisti se postojećom politikom |
| Proxy red za sesiju koje nema u Originalu | `orphan` u `proxy_accounting`, izveštaj, ne briše se |
| Original završen, generacija `STARTING/RUNNING` | istek lease-a → `UNKNOWN` (`recover_generations`) |
| `sessions.bytes ≠ O` ili `x_bytes/c_bytes ≠ X/C` | preračun iz redova uz trag (3.7) |
| `proxy_usage` zastareo/nedostaje | ponovo se izvodi |
| `recording_refs` ≠ Original | osvežava se iz Originala |
| `revision < proxy_revision_archived` ili `NULL` | izveštaj; archiver ponovo kopira; retention nije podoban (5.4) |
| feed dnevnik `open` posle pada | `unverified: restart` (F1) |

## 9. B6 — kvote, zastareli snimak i prioritet Originala

**Prethodna kontradikcija (v2):** §9.3 je tvrdio da je prekoračenje „ograničeno obimom upisanim između dva snimka (≤ 5 s)“, a istovremeno je dopuštao da zastareli snimak traje zauvek; pri `Q=100, P=40, R=60, M=10, O=50` i snimku `0` Proxy zakonito primi 40, sampler stane, Original raste do 99 (granica `100 − 0`), ukupno **139**. §9.2 je dopuštao smanjenje `P` ispod `Q_p` (`Q=100`, `P` 40→10, `Q_p=40`, `R=90` → ukupno do 130), pa su I-B6.2 i test `ukupno ≤ P` neostvarivi. §9.4 nije rekao da li `C` već jeste u `Q_p_committed` u oba izraza ni kako se izbegava dvostruko računanje rezervacije i commit-a; zaostali fajl posle pada nije bio pokriven.

### 9.1 Pojmovi, režimi i konfiguracija

`Q = quota_bytes`, `P = proxy_quota_bytes`, `R = Q − P`, `M = min_free_bytes` (podrazumevano 2 GiB, fizički prag `statvfs`, nezavisan od logičke kvote). Izvor `P` je isključivo owner-only JSON `Settings` (D-F2-4); nema REST rute ni Clipper poziva (D-F2-7/8); promena = izmena fajla + restart procesa (nema vrućeg učitavanja).

| | **Legacy** (bez `LAYOUT`) | **Split** (`phase=active`) |
|---|---|---|
| kvota | postojeći model ukupne kvote: Proxy odbija kad `Q_o + Q_p + dolazni > 0,95·Q`, Original kad `Q_o + Q_p ≥ Q` (K5) | zasebna granica Proxy-ja `P` i rezerva Originala `R = Q − P` |
| `proxy_quota_bytes` | **ignoriše se** (jedno upozorenje pri startu) | **obavezan i validiran** (9.2) |
| podrazumevana vrednost | da (0,95 Q ukupno); kod se **ne menja** | **ne postoji** |
| kod odluke | postojeća putanja bez izmene | `original_admission()` (9.3), Proxy admission (9.4) |
| F2 garancije | ne važe | važe |

Legacy režim ostaje podrazumevan; povratak merge-back-om vraća legacy tabelu K5 (test 9.9 (13)). Dokaz istih odluka: za skup kombinacija neposredno **ispod, na i iznad** `0,95·Q` i `Q`, pri niskom slobodnom prostoru i pri zadatom `P` u legacy režimu, odluka i kod odbijanja su isti pre i posle isporuke F2 koda.

### 9.2 Validacija politike (uslov aktivacije; nevažeće u split-u = odbij start uloge)

`proxy_quota_bytes` postoji i je `int` (ne `bool`), `0 ≤ P < Q`; `Q > M`; `R = Q − P ≥ M`; `M ≥ 0`. `P = 0`: Proxy ne prima (`quota_exceeded`), što je **logička** rezerva; fizički `ENOSPC` ostaje moguć. Smanjenje `P` ispod `Q_p` je dozvoljeno i opisano u 9.6.

### 9.3 Admission Originala (jedna čista funkcija)

`original_admission(Q_o, Q, P, M, K, statvfs)` je **čista** funkcija; koriste je `Segmenter._open`, `POST …/recording/start` i `/storage`. Ulazi: `Q_o` (Original), `K` = poslednji **validan** `Q_p` iz snimka (`x_bytes + c_bytes`), a bez ijednog validnog snimka u memoriji: **bootstrap** redom: `run/<channel>.proxy_snapshot` → `catalog_meta.k_boot` → `K = P`. Pravilo (samo split):

> dozvoljeno po kvoti ⇔ `Q_o < Q − min(K, P)`

Jedno pravilo obuhvata garantovanu rezervu: `min(K,P) ≤ P` ⇒ desna strana ≥ `R`, pa je `Q_o < R` **uvek** dozvoljeno po kvoti; iznad `R` se „pozajmljuje“ samo koliko poslednji validan snimak dokazuje da Proxy nije zauzeo. `statvfs` (`M`) odbija fizički. Svojstva:
1. **Starost snimka ne ulazi u odluku.** Zastarelost nikad ne pooštrava ni ne popušta granicu (O-2); starost je samo dijagnostika. Zato je odbijanje `record()` zbog starosti nemoguće po konstrukciji. Kad ne postoji nijedan izvor za `K` (ni memorija, ni `run/…proxy_snapshot`, ni `k_boot`), `K = P` i granica je `R`; to je odsustvo dokaza o pozajmljivanju, ne starost, i traje najviše do prvog validnog uzorka (≤ 1 period uzorkovanja posle starta).
2. **Zavisnost samo od lokalnih resursa recordera:** Original katalog, `statvfs`, memorijska referenca. Dostupnost Proxy procesa ne ulazi u odluku.
3. API proces (writer uloga) koristi isti `original_admission` sa `K` iz **sopstvenog** `proxy_accounting` (svež); „isti ulazi → isti izlaz“ važi za sve potrošače (test), a različiti `K` su različiti ulazi.

### 9.4 Admission Proxy-ja (jedan writer, jedna brava, tačan zbir)

Proxy writer drži **procesnu** bravu `admission` (samo Proxy niti; recorder je ne vidi) i `proxy.writer.lock` (5.1). Definicije bez dvostrukog računanja: `Q_p = Σ(x_bytes + c_bytes)` (`C` je u `Q_p` **tačno jednom**, u oba izraza ispod); `Rsv` = zbir nepotvrđenih rezervacija (samo memorija). Pod bravom, atomski: (1) čita `Q_p`, `Rsv`; (2) kratko RO čitanje `Q_o`; (3) odbija ako `Q_p + Rsv + b > P` **ili** `Q_o + Q_p + Rsv + b > Q` **ili** `statvfs` ispod `M`; `b` = TS + mapa dolaznog para (i za konfliktni par: on se **na commit-u prevodi u `C`**, ne u `X`); (4) upisuje rezervaciju. Za primer `X=90, C=8, P=100, b=4`: `Q_p = 98`, `98 + 0 + 4 = 102 > 100` ⇒ **odbijanje**.

**Rezervacija** nastaje u koraku (4); prestaje: (i) posle Proxy COMMIT-a, u **istom** kritičnom odeljku admission brave u kome se `Q_p` povećava (drugi prijem nikad ne vidi i rezervaciju i commit), (ii) pri odbijanju/izuzetku u `finally`, (iii) pri padu procesa nestaje (memorija). **Posle pada:** writer startuje u stanju `recovering`: `proxy.writer.lock`, `recover()` nad svim sesijama (katalogizuje validne objavljene parove — **bez** provere `P`, jer nije novi prijem), preračun `x_bytes/c_bytes` iz redova, objava snimka; **dok se to ne završi, svaki prijem se odbija** sa `storage_unavailable` (ponavlja se do roka). Validan objavljen par se uvek zadržava (K14), čak i ako `Q_p > P` posle obnove (9.6).

Konflikti, retry, `recover`, `restore` i duplicate restore prolaze kroz isti obračun; **fizički** ne računati (pokriva ih `M`): `.tmp-*`, WAL, F1 dnevnici.

### 9.5 Rezervacije i bajtovi u letu

Red zaostalih fajlova posle pada (objavljen par bez reda) ulazi u `Q_p` obnovom (9.4); najviše `N_inflight · b_max` iznad `P` (`N_inflight` = istovremeni prijemi u trenutku pada). Ovo je jedini put kojim `Q_p` može da poraste preko `P` bez novog prijema.

### 9.6 Promena konfiguracije i nasleđeni višak

**Nasleđeni višak** `E = max(0, Q_p − P)` (npr. posle smanjenja `P`, ili posle 9.5). Pravila (potvrđeno O-3):
1. **Proxy:** dok je `Q_p + b > P`, ništa se ne prima (`quota_exceeded`); `Q_p` je tada **nerastuće** (osim 9.5). Podaci se ne brišu. Postojeći višak se **ne računa** kao novi prijem i ne aktivira nikakav ACK.
2. **Original:** pravilo 9.3 sa novim `P`; `R = Q − P` je garantovano (D-F2-6); ukupno `< Q + E`.
3. **Primer iz revizije:** `Q=100`, `P` 40→10, `Q_p=40`: `R=90`, `E=30`; Original raste do 89, ukupno ≤ `89 + 40 = 129 < 130 = Q + E`; I-B6.2 se zato formuliše kao „**nijedan novi prijem kad `Q_p + b > P`**“, ne kao „ukupna upotreba ≤ `P`“.

**Postupak promene politike** (bez vrućeg učitavanja, bez paralelnog prijema pod dve politike): (i) administrator menja JSON i restartuje procese **redom po „strani koja gubi“**: kad se **`P` smanjuje** — prvo Proxy writer (prestaje da prima iznad novog `P`), zatim recorderi; kad se **`P` povećava** — prvo recorderi (Original ne računa više na staru rezervu), zatim Proxy writer. (ii) **Proxy writer drži jednu politiku za ceo život procesa**; pri startu, pod `admission` bravom, **pre prvog prijema**: validira (9.2) (nevažeće → writer uloga ne startuje, Original uloge nisu pogođene), preračuna `Q_p` iz redova, upiše novi `config_epoch`/politiku u `proxy_meta` (Proxy transakcija), objavi snimak i tek tada otvori prijem; do tada svaki prijem → `storage_unavailable`. (iii) `config_epoch` u snimku je dijagnostika: recorder pri nepodudaranju samo loguje (iz niti uzorkovanja) i **koristi svoju** politiku (Original ne zavisi od tuđe konfiguracije). (iv) U prozoru dok procesi rade pod različitim politikama važi T3 (9.8).

### 9.7 Redovan start i politika

`config_epoch` nije uslov redovnog starta (6.2); proveravaju se samo validnost 9.2 (writer uloga) i `layout_id`. Time se ne blokira legitimna promena politike niti restart pojedinačne uloge.

### 9.8 Granice prekoračenja (matematika)

**Oznake.** `Q_o` = committed Original bajtovi (`SUM(sessions.bytes)`); `Q_p^c` = committed Proxy (`x_bytes + c_bytes`); `Rsv` = Proxy rezervacije u letu (admission lock); `Q_p = Q_p^c + Rsv` (**svi** Proxy bajtovi u letu su uračunati; Proxy admission odbija kad `Q_p + b > P`). `S` = bajtovi **svih** Original segmenata koji su otvoreni ili se otvaraju, **svih kanala** (`N_ch` kanala): `S ≤ N_ch · S_o`, gde je `S_o` najveći bajt-obim jednog segmenta (**nije konfigurisan; ne obećava se**; F2.4 meri i prijavljuje). Provera `original_admission` čita samo committed `Q_o`, pa **svaki** kanal (ili više kanala istovremeno) može da prođe istu proveru; zato `S` sabira kanale, ne uzima maksimum. `a` = trenutak poslednjeg odobrenja otvaranja segmenta, `K_a` = `K` u tom odobrenju.

**T1 (zastareo ili bilo kakav `K`; bez vremena).** Ako Proxy admission održava `Q_p ≤ P` (uključujući `Rsv`) i Original odobrava otvaranje samo kad `Q_o < Q − min(K_a, P)`, tada u svakom trenutku
`Q_o + S_zatvoreno_posle_a + Q_p < Q − min(K_a,P) + S + P`, tj. **ukupno (committed + u letu) ≤ Q + (P − min(K_a,P)) + S − 1** ≤ `Q + P + S − 1`.
*Dokaz.* Odobrenje daje `Q_o(a) ≤ Q − min(K_a,P) − 1`; committed `Q_o` posle `a` raste samo zatvaranjem već otvorenih segmenata, najviše za `S`; `Q_p ≤ P`. `Q_o` je nerastuće samo brisanjem (retention), što bound ne pogoršava. ∎
*Tačnost:* `Q=100, P=40, K_a=0, Q_o(a)=50, S=0`: Proxy zakonito primi 40 (`50 + 40 ≤ 100`), uzorkovanje stane, Original raste po 1 do `Q_o=99`; ukupno **139 = 100 + 40 − 0 + 0 − 1**. Granica je dostignuta; T1 ne zavisi od vremena i **nije** „5 sekundi“.

**T1′ (svež snimak).** Ako je `K_a` pročitan u `t_k`, višak je najviše `Δ_p` = bajtovi koje je Proxy prihvatio posle `t_k`; `Δ_p ≤ ρ_p · (a − t_k)` samo uz `ρ_p` = najveća brzina prijema Proxy-ja. **`ρ_p` nije konfigurisan ni izmeren**; period 5 s je period pokušaja i **ne** dokazuje vremensku granicu. T1 važi uvek; T1′ je samo uslovno poboljšanje i ne tvrdi se.

**T2 (nasleđeni višak, uključujući bajtove u letu i oporavak).** Neka je `Q_p^0 = Q_p^c` izmeren **posle** `recovering` (9.4) i **posle** promene `P` (9.6), kad nema rezervacija (`Rsv = 0`, proces je svež). Proxy ne prima dok `Q_p + b > P`, pa `Q_p` ne raste osim obnovom (9.5): `Q_p ≤ max(P, Q_p^0) + N_inflight · b_max`, gde je `N_inflight` broj istovremenih prijema u trenutku eventualnog novog pada, a `b_max` najveći par (TS + mapa). Original zadržava `R = Q − P` (O-3): committed `Q_o ≤ R − 1 + S` ako je poslednje odobrenje bilo u zoni garancije (`Q_o < R`), a iznad `R` važi T1. Zato
**ukupno ≤ (Q − P − 1 + S) + max(P, Q_p^0) + N_inflight·b_max**, a za `Q_p^0 > P`: **< Q + E + S + N_inflight·b_max**, `E = Q_p^0 − P`.
*Primer:* `Q=100, P` 40→10, `Q_p^0=40`, `S=0`, `N_inflight=0`: `E=30`, ukupno ≤ `89 + 40 = 129`. Sa `S=5, N_inflight=2, b_max=3`: ≤ `134 + 6 = 140` (`89+5+40+6`).
Bajtovi u letu su uključeni u **tri** člana: `S` (Original), `Rsv` kroz `Q_p` (Proxy, T1) i `N_inflight·b_max` (zaostali objavljeni parovi posle pada).

**T3 (mešovite politike: rolling restart, promena konfiguracije).** Ako Original proces koristi `(Q', P')` a Proxy writer `(Q'', P'')`: ukupno `< Q' − min(K_a,P') + S + max(P'', Q_p^0)`; za nepromenjen `Q`: `< Q + max(P', P'', Q_p^0) + S + N_inflight·b_max`. Redosled restarta iz 9.6 ne menja granicu, nego skraćuje prozor. Pri `Q' ≠ Q''` važi veći od dva `Q` u prvom članu. Proxy writer drži **jednu** politiku za ceo život procesa (9.6), pa nikad ne prima pod dve.

**Primenljivost (uslovi):** (c1) jedan Proxy writer (`proxy.writer.lock`); (c2) Proxy admission čita svež `Q_o` pri svakom prijemu; (c3) `statvfs`/`M` radi nezavisno; (c4) `S` ograničeno (`N_ch · S_o`); (c5) `Q_p` raste samo prijemom ili obnovom (9.5); (c6) restart recordera ne briše `K` (bootstrap 9.3); (c7) retention/brisanje samo smanjuje `Q_o` ili `Q_p`. Ako je uslov narušen (npr. drugi writer), nijedna granica se ne tvrdi.

**Zastarelost i ponašanje kad uzorkovanje stane:** Original nastavlja po poslednjem `K` (O-2) i važi T1; Proxy nastavlja po svežem `Q_o`; nijedna strana ne zavisi od svežine. `K` se **nikad ne smanjuje** zbog starosti; bootstrap bez izvora daje `K = P` (granica `R`).

**Prioritet Originala i nezavisnost:** Original (a) ima `R` uvek dostupno po kvoti, (b) ne čeka nijednu Proxy bravu ni proces, (c) radi i kad `proxy.sqlite3` ne postoji ili je nečitljiv, (d) pri `Q_o ≥ Q − min(K,P)` odbija samo **otvaranje novog segmenta** po postojećoj semantici (`OVERFLOW`/granica) — nikad isključivo zbog starosti snimka ili nedostupnosti Proxy-ja. Original se sme zaustaviti jedino zbog **sopstvene** kvote (T1) ili **fizičkih** razloga (9.10). Zajednička writer brava ne postoji.

### 9.10 Fizička zaštita diska i `ENOSPC` (eksplicitno)

1. **Logička rezerva `R` i kvote `Q`, `P` su meke logičke granice. Ne predstavljaju garanciju fizičkog prostora na disku.** Nijedna tvrdnja ovog dokumenta ne garantuje da će `R` bajtova zaista biti slobodno.
2. Fizički prag je `M = min_free_bytes` preko `statvfs` korena (K5): ispod `M` obe strane odbijaju nove medije (`low_disk_space`) po **svojoj** odluci, nezavisno od `K`, `P` i starosti snimka. `statvfs` se čita na recorder niti kao danas (4.1 (b)), bez Proxy zavisnosti.
3. **Pri stvarnom `ENOSPC`:** Original → izuzetak OS-a prelazi u postojeće F1 stanje `PERSIST_FAILED`/`OVERFLOW` (nepromenjeno), bez lažne potvrde `complete`; Proxy → `storage_unavailable` bez ACK-a i bez delimično objavljenog para (`.tmp-*` se čisti). **Nastavak snimanja Originala se ne obećava** ako fizičkog prostora nema, bez obzira na logičku rezervu.
4. Zajednički disk: Proxy `ENOSPC` može da zaustavi Original samo fizički (isti fajl-sistem), nikad softverskom zavisnošću; zato `M` mora biti ≥ očekivanom vrhu Proxy upisa između dva `statvfs` čitanja (F2.4 prijavljuje izmereno).
5. Rezervisani fizički prostor za Original zahteva zaseban fajl-sistem/kvotu OS-a: **van opsega F2**, preporuka administratoru.

### 9.11 Nezavisna provera granica

Granice T1–T3 se proveravaju **bez poverenja u implementaciju**: (a) **diskretan model** (`dvr/tests/quota_model.py`, planirano F2.4) koji implementira samo pravila 9.3–9.6 i **iscrpno** prolazi male parametre (`Q ≤ 12`, svi `P`, `K`, `S`, `N_ch ≤ 3`, `N_inflight ≤ 2`, sve redosledne kombinacije korak-po-korak uključujući pad uzorkovanja, restart recordera i writer-a, promenu `P`, obnovu), i potvrđuje da (i) nijedno stanje ne prelazi T1/T2/T3 granicu i (ii) granica je **dostignuta** (tačnost) za protivprimer 9.8; (b) isti scenariji nad pravom implementacijom beleže **maksimalnu viđenu ukupnu upotrebu** i upoređuju je sa izračunatom granicom iz istih ulaza; (c) recenzent može ponoviti model bez koda produkcije.

### 9.9 Razlikovanje uzroka, testovi i kriterijumi

| Uzrok | Kod (postojeći, K12) | Efekat |
|---|---|---|
| logička kvota (Proxy `P` ili ukupno `Q`) | `quota_exceeded` | Proxy odbija; Original nastavlja po 9.3 |
| greška skladišta/kataloga, `recovering`, neusklađen start politike | prolazna greška → ponavlja se do roka, zatim `storage_unavailable` | bez lažnog ACK; Original nezavisan |
| `statvfs` ispod `M` | `low_disk_space` | obe strane po svojoj odluci |
| stvarni `ENOSPC` | izuzetak OS-a → `PERSIST_FAILED`/`OVERFLOW` (F1) / `storage_unavailable` | nastavak Originala se **ne** obećava |

Novi kodovi se ne uvode.

- **Testovi:** (1) validacija 9.2 (`P=0`, `Q ≤ M`, `Q=10 GiB`/`M=2 GiB`, `bool`, odsustvo polja); (2) legacy: zlatna tabela K5 ispod/na/iznad `0,95·Q` i `Q`, nizak prostor, zadat `P` — iste odluke i kodovi; (3) paralelni prijem različitih `sid` (`P=100, Q_p=90`, dva para po 8): ukupno ≤ 100, tačno jedan prihvaćen; (4) `X=90, C=8, P=100, b=4` → odbijeno; (5) rezervacija pa pad → posle obnove brojači tačni, 0 prijema u `recovering`, validan objavljeni par sačuvan iznad `P`; (6) snimak: svež/zastareo/nedostaje/pokvaren/`revision` unazad/`epoch` promena/budući `written_us`/neslaganje `config_epoch`; (7) **protivprimer T1** (`Q=100,P=40,M=10,O=50,K=0`, sampler stane): ukupno 139 **dostignuto i ne premašeno**, `record()` nije odbijen zbog starosti; (8) **T2** (`P` 40→10, `Q_p=40`): 0 novih prijema, `Q_p` nerastuće, ukupno `< 130`; (9) `…/recording/start`, recorder i `/storage` isti odgovor za isti ulaz; (10) legacy bez promene (zlatna tabela pre/posle isporuke koda); (11) negativni preduslovi aktivacije (10.7), po jedan; (12) split start bez validnog `P` → fail closed; (13) merge-back vraća odluke na legacy tabelu; (14) promena politike redosledom 9.6 (oba smera), 0 prijema pod dve politike, mešovit prozor ≤ T3; (15) bootstrap: restart recordera sa `Q_o > R` ne odbija `_open` zbog nepostojanja snimka (fajl/`k_boot`); (16) tri uzroka odbijanja razlikovana, `ENOSPC` u `tmpfs` za Original i Proxy posebno (9.10); (17) iscrpan model 9.11 i poređenje sa implementacijom; (18) T1 sa više kanala koji istovremeno prolaze `_open` proveru (suma `S`); (19) T2 sa rezervacijama u letu u trenutku pada pa obnova (`N_inflight·b_max`); (20) otvoreni segmenti pri promeni `P` i restartu recordera/writer-a; (21) nijedna tvrdnja o vremenskoj granici (revizija teksta testa: grep zabranjenih tvrdnji u dokumentaciji).
- **Merljivo:** 0 odbijanja `record()` isključivo zbog starosti; 0 novih prekoračenja `P` posle N paralelnih prijema; 0 izgubljenih validnih parova; isti rezultat za iste ulaze na tri potrošača; 0 novih prijema pri neusklađenom startu politike; 0 lažnih ACK; izmerene vrednosti `ρ_p` i `S_o` objavljene (ne ugovorne); postojeći višak ne ulazi u „nove“ prekoračenja.

## 10. B7 — start, restart i fazne kapije

**Prethodna kontradikcija (v2):** 10.7 je tražio **sve** M0 uslove pri **svakom** startu (zaustavljeni procesi, prazan WAL, prostor za dve kopije, odsustvo markera), pa ni uredan restart samog API-ja nije bio moguć dok recorder radi; uslov 2 se pozivao na marker koji uslov 7 zabranjuje; `LAYOUT` bez `P` je §6.2 odbijao, a F2.3 je tražio da Original API radi bez `P`; `proxy_media` je u degradiranom režimu davao `none`, a I-B7.1 je tražio identičnu vrednost u svakom režimu; API proces ima writer ulogu pa „bez DDL“ nije bilo moguće.

### 10.1 API: tačno postojeće ponašanje

`original_media = {availability, reason}` zavisi samo od broja Original segmenata; `proxy_media = {availability}` (bez `reason`) zavisi od `proxy_playlist()` (lokalni Proxy ili `session.proxy_dvr_url`). Ništa novo se ne uvodi. **Zlatni ugovor (I-B7.1):** za **isto ulazno stanje podataka** (isti redovi, isti spoljni URL, zdrav Proxy) `original_media`, `proxy_media`, `proxy_dvr_url`, `original_dvr_url`, `size_bytes`, `segment_count`, `archive`, `proxy_loss_evidence` imaju iste ključeve, tipove i vrednosti pre i posle split-a. Degradirani ulazi (Proxy nedostupan) su **novi ulazi** koje legacy nije imao (zajednički fajl) i imaju definisanu funkciju (10.3), ne „istu vrednost“.

### 10.2 Dve odvojene grupe uslova

| Grupa | Kada | Šta se proverava | Ko ne sme da blokira |
|---|---|---|---|
| **M0a** (jednokratni migracioni preduslovi) | samo pri prvoj migraciji i `--resume` | sve iz 10.7 | — |
| **Redovan start/restart uloge** (10.5) | svaki start procesa u stanju `ACTIVE`/`ACTIVE_PROXY_MISSING` | samo uslovi te uloge: `LOCK_SH`, `layout_state()`, `layout_id`, `schema_version`, validnost politike (samo writer) | zaustavljeni procesi, prazan WAL, prostor za kopije, odsustvo markera, zastavica, hash fajlova **nisu** uslovi redovnog starta |

### 10.3 Degradirani režimi

| Ulaz | `proxy_media` | Napomena |
|---|---|---|
| zdrav Proxy, ima redova | `available` | kao danas |
| zdrav Proxy, nema redova, nema spoljnog URL-a | `none` | kao danas |
| zdrav ili ne, `session.proxy_dvr_url` postavljen | `available` iz spoljnog URL-a | kao danas |
| Proxy nedostupan (`proxy.sqlite3` nedostaje/zaključan/nečitljiv/pokvaren), bez spoljnog URL-a | `none` | nova kombinacija; razlog samo u dnevniku |
| Proxy nedostupan, spoljni URL postoji | `available` | isto kao spoljni URL danas |
| Original bez segmenata | računa se nezavisno | kombinacija „spoljni URL + Original bez segmenata“ ostaje dozvoljena |

Nijedna Original ruta ne vraća grešku zbog Proxy-ja. Prelaz na spoljni URL menja vrednost isto kao danas.

### 10.4 Read-only putevi i DDL

Tri odvojene putanje u kodu: (1) `ProxyStore.open_readonly` (API, archiver, `/storage`): `mode=ro`, `query_only=1`, bez DDL/DML, ishod `Unavailable` ili prazan; (2) `ProxyStore.open_writer(layout_proof)`: samo Proxy writer uloga, samo posle `layout_state()=ACTIVE` i uzete `proxy.writer.lock`; **jedina** putanja sa DDL-om (migracija šeme `proxy_meta.schema_version`), `mode=rw` **bez** `create` (nikad ne pravi prazan fajl); (3) maintenance alati. API proces tako ima writer ulogu, ali **ovlašćenje za writer inicijalizaciju je odvojeno od zabrane DDL u reader/startup putanji**: autorizator SQLite-a na reader putanji odbija svaki DDL/DML. `create_app` nikad ne zove `open_writer`; writer uloga se pokreće zasebno posle provere stanja.

### 10.5 Tabela ishoda po stanju i ulozi

Oznake: **R** recorder, **A** API Original rute, **W** Proxy writer uloga, **V** archiver, **T** alati. ✔ = radi; ✘ = odbijen start/operacija; opis u ćeliji = ponašanje.

| Stanje / situacija | R | A | W | V | T (`split_catalog`/`reconcile`) |
|---|---|---|---|---|---|
| `LEGACY` | ✔ | ✔ | ✔ (legacy) | ✔ | M0a dozvoljen |
| prvi M0a (neispunjen uslov) | ✔ nepromenjen | ✔ | ✔ | ✔ | izlaz sa imenom uslova; **0 izmena bilo koje klase**; **0 novih split aktivacija** |
| `MIGRATING(M0…M5)` | ✘ | ✘ | ✘ | ✘ | samo `--resume`/`--abort` (6.5) |
| `ACTIVE` | ✔ | ✔ | ✔ | ✔ | `--merge-back` (zaustavljeni procesi) |
| `ACTIVE`, restart samo **A** (R i W rade) | ✔ nesmetano | start: `LOCK_SH` (ne smeta `LOCK_SH`), `layout_state`, RO provera `catalog_meta`; bez checkpoint-a, bez `integrity_check`, WAL neprazan je dozvoljen | ✔ | ✔ | — |
| `ACTIVE`, restart samo **W/Proxy** | ✔ nesmetano | ✔; `proxy_media` po 10.3 do povratka | `recovering` (9.4), prijemi → `storage_unavailable` do kraja obnove | ✔ | — |
| `ACTIVE`, restart samo **V** | ✔ | ✔ | ✔ | ✔ | — |
| `ACTIVE`, restart samo **R** (jedan kanal) | ✔ nastavlja po 9.3 + bootstrap | ✔ | ✔ | ✔ | — |
| `ACTIVE_PROXY_MISSING` (Proxy nestao posle aktivacije) | ✔ | ✔ (`proxy_media` 10.3) | ✘ ne pravi prazan P, prijemi → `storage_unavailable` | arhivira Original; sesije sa Proxy podacima → `failed` (5.4) | izveštaj; oporavak ručan iz kopije (6.6) |
| `ACTIVE`, Proxy zaključan/nečitljiv/pokvaren **tokom rada** | ✔ | ✔ (10.3) | prijemi → prolazna greška → `storage_unavailable` | `failed` za sesije sa Proxy-jem | — |
| `ACTIVE`, nevažeća politika u JSON-u | ✔ | ✔ | ✘ ne startuje | ✔ | — |
| promena politike (9.6) | restart sa novim JSON-om; koristi svoju politiku | ✔ | restart, preračun pre prvog prijema | ✔ | — |
| `MERGING` | ✘ | ✘ | ✘ | ✘ | samo `--resume-merge`/`--abort-merge` |
| `UNKNOWN` | ✘ | ✘ | ✘ | ✘ | izveštaj; nijedan efekat |
| `LAYOUT` ili `proxy.sqlite3` bez poznatog `layout_id` | ✘ | ✘ | ✘ | ✘ | `UNKNOWN` |

Nijedna uloga ne pravi samoinicijativno prazan `proxy.sqlite3` i nijedna ne prelazi samoinicijativno u legacy.

### 10.6 Fazne kapije

**Runtime gate:** dok svih pet podfaza nije prihvaćeno, split je **zatvoren** u svim okruženjima osim izolovanih fixture-a: (a) `split_catalog` je podrazumevano `--dry-run` = samo M0a; (b) svaki korak iza M0a (M0b, M1–M6, G0–G5) zahteva `layout_split_enabled: true` **i** `accepted_f2_ref` jednak build oznaci izvršnog fajla (zaštita od nehotične aktivacije; nezavisno prihvatanje i dalje je ljudska odluka zapisana u `docs/adapter1-f2-acceptance.md`, a **sama prisutnost zastavice u kandidatu ništa ne potvrđuje**); (c) zastavica **postoji tek od F2.5** i nikad nije podrazumevano uključena; (d) binarni koji ne poznaje `layout_protocol` odbija start pri `LAYOUT`. Zaštita važi **od M0b**, ne tek od M6; destruktivni M5 se na živom Originalu ne izvršava pre odobrenja.

| Podfaza | Ulaz | Izlaz (merljivo) |
|---|---|---|
| **F2.1** šema i `ProxyStore` na posebnom fajlu | nezavisan GO ovog dizajna, A1 (10.7) dokazan kodom | autorizatori za sve writer putanje (0 upisa Proxy koda u Original i obrnuto); `proxy.writer.lock` + protokol jednog pisca; latch finalizacije (5.7) i test trke; 0 Original transakcija tokom Proxy čekanja; ACK samo posle TS+map trajnosti + Proxy commit-a; legacy bez `LAYOUT` bajt-za-bajt isti (zlatni test (10)); 271 DVR + Contract v2.0/PTS/UTC/`end_digest` testovi |
| **F2.2** migracija i merge-back | F2.1 prihvaćen; A3 (renameat2/flock) dokazan alatom na našem projektu | cela matrica 6.5 i 7.3 (pre i posle svakog efekta i između efekta i markera, oba rename-a); dva ciklusa bez gubitka; testovi (11) negativnih preduslova i (13) merge-back → legacy; nijedno uklanjanje iz **živog** Originala; `LAYOUT` ostaje zatvoren |
| **F2.3** API/archiver | F2.2 prihvaćen; **A2** (potrošači `bytes` iz manifesta) potvrđen (bez potvrde F2.3 ne počinje) | tabela 10.5 (restart pojedinačnih uloga uz aktivan recorder i neprazan WAL), route diff = 0, zlatni odgovori 10.3, trke arhive, `failed`/retry, retention, projekcija `session.json`/`catalog.json` |
| **F2.4** kvote | F2.3 prihvaćen | testovi 9.9 (1)–(10), (12), (14)–(16); matematički protivprimeri T1/T2; 0 odbijanja `record()` zbog starosti; 0 prekoračenja `P` pri paralelnom prijemu; izmerene `ρ_p`, `S_o` |
| **F2.5** reconciliation i izolacija | F2.4 prihvaćen i svi raniji dokazi | odeljak 8; izolacija 4.6; 271 DVR, 102 F1 crash probe, Contract v2.0, F1 memorija ≤ 131.072 B (granica feed-bafera po sesiji, `docs/adapter1-f1.md` §14, ista probna metoda); sva tri CI posla (`dvr`, `postgres`, `integration`) zelena na istom SHA; **negativne kapije (11) i (12) se testiraju pre uvođenja zastavice**; tek tada se uvodi `layout_split_enabled` |

Svaka podfaza je zaseban draft PR sa pre/posle dokazom; nijedna se ne aktivira bez nezavisnog prihvatanja prethodne.

### 10.7 Jednokratni M0a preduslovi aktivacije split režima (D-F2-9)

Proveravaju se **samo** u M0a (pre prve migracije i pri `--resume`), ne pri redovnom startu. Neispunjen uslov → izlaz sa nenultim kodom i imenom uslova; **0 izmena bilo koje klase** (6.2) i 0 novih split aktivacija.

1. **Politika:** `proxy_quota_bytes` eksplicitan i validan (9.2).
2. **Rezerva:** `R = Q − P ≥ M`; `(Q,P,M)` se upisuju u `LAYOUT.policy` pri M0b (informativno) i u `catalog_meta.policy`/`proxy_meta.policy`; nikad se ne porede pri redovnom startu.
3. **Prihvaćene podfaze:** F2.1–F2.5 i `--merge-back`; `layout_split_enabled` i `accepted_f2_ref` (10.6).
4. **Pretpostavke (svaka sa izvorom dokaza, rokom i mehanizmom):**

| ID | Pretpostavka | Mehanizam | Izvor dokaza | Rok |
|---|---|---|---|---|
| A1 | jedan Proxy writer | `proxy.writer.lock` (5.1) — sprovedeno, ne pretpostavljeno | test dva writer-a | F2.1 izlaz |
| A2 | nijedan potrošač ne čita `bytes` iz arhivskog manifesta | inventar potrošača u repou + pisana potvrda vlasnika potrošača (Clipper) | `docs/` zapis sa SHA | F2.3 ulaz (bez potvrde F2.3 ne počinje) |
| A3 | `renameat2(RENAME_NOREPLACE)` i `flock` na ciljnom fajl-sistemu | `--probe-capabilities` na **našem** projektnom korenu (ne na radnom serveru), `capabilities.json` vezan za `st_dev` | izlaz alata | F2.2 ulaz, ponovo pri svakoj aktivaciji (M0a) |

Lokalni test `link` nije dokaz sposobnosti ciljnog sistema.
5. **Prostor** za kopije i izgradnju: `3·size(F) + M` (6.7).
6. **Odsustvo nerešenih stanja:** nema `LAYOUT` ni stranih artefakata; nema neprihvaćenog `split_report` (`NEEDS_ACK`).

Zaustavljenost procesa i prazan WAL su uslovi **M0b** (6.4), ne M0a ni redovnog starta. Legacy ostaje potpuno podržan bez ijednog od ovih uslova.

### 10.8 Contract v2.0, PTS/UTC, Clipper

Poruke, `proxy/contract-v2.schema.json`, PTS/UTC i HLS bajt-za-bajt isti. ACK ostaje „posle trajnog TS + mape + commit-a u **Proxy** katalog“; nema cross-DB commit-a. Original RO provera pri prijemu čita jedan kratak snimak i zatvara se pre Proxy upisa. Kodovi odbijanja postojeći; `duplicate` restore, conflict/late/unlisted, `end_digest`, lease i finalnost, `proxy_complete`, coverage netaknuti. `close_segment` zadržava `durable publish → Original transaction → playlist` i F1 S6. **Kompatibilnost sa stvarnim Clipper-om ostaje neproverena** (ugovorni fixtures bez novih ruta).

## 11. Invarijante (zbirno)

| ID | Invarijanta |
|---|---|
| I-B1.1–5 | brojači bez dvostrukog obračuna; preračun iz redova; `U(split)=U(legacy)` do potvrđenog `delta`; `Q_p = ΣX + ΣC` |
| I-B2.1 | recorder nit ne dodiruje Proxy fajl, bravu ni IPC; čita samo memorijsku referencu |
| I-B2.2 | nijedna Original RW transakcija ne obuhvata Proxy operaciju |
| I-B3.1–6 | jedan pisac po (kolona, operacija); nijedna transakcija u oba fajla; `archived` samo za pročitanu reviziju; nema DDL nad Proxy-jem u reader putanji; nijedna pokrivena promena bez porasta revizije; posle latch-a nijedan listovan par |
| I-B4.1 | pri svakom prekidu stanje je prepoznatljivo po artefaktima: tačno jedan dozvoljen ishod ili `UNKNOWN`; 0 startova nad nepotpunom migracijom |
| I-B4.2 | izvor se ne briše pre verifikovanog rezultata; završene rezervne kopije se ne brišu |
| I-B4.3 | `--abort` samo dok je P neobjavljen; objavljeni P → samo `--resume` |
| I-B5.1 | merge-back ne gubi validan red, ne gubi konflikt, ne obračunava bajtove dvaput |
| I-B6.1 | `Q_o < Q − min(K,P)` je jedino pravilo Originala; starost ne ulazi |
| I-B6.2 | **nijedan novi prijem** kad `Q_p + b > P`; `Q_p` nerastuće u višku (osim 9.5) |
| I-B6.3 | legacy: odluke o kvoti identične zatečenim (K5) |
| I-B6.4 | split nikad bez validiranog `P` i `R ≥ M`; nema podrazumevanog `P` |
| I-B6.5 | ukupna upotreba zadovoljava T1/T2/T3 pod navedenim uslovima; nikakva vremenska granica se ne tvrdi |
| I-B7.1 | za isto ulazno stanje postojeća API polja zadržavaju ključ, tip i vrednost; 0 novih ruta; Contract v2.0, PTS/UTC, HLS i Original segmenti bajt-za-bajt isti |
| I-B7.2 | nijedna uloga ne pravi prazan P niti prelazi u legacy samoinicijativno; redovan restart jedne uloge ne zahteva zaustavljanje ostalih |

## 12. Ograničenja i otvorena pitanja

- **Brojke:** 5 s (period uzorkovanja), 4 KiB, 5 uparenih prolaza, medijana ≤ 20 ms / najgori ≤ 50 ms, tik ≤ 1 s i 3·size(F)+M su **predlozi** i važe tek kad ih nezavisni recenzent prihvati; nijedna nije izmerena na ciljnom skladištu. Nijedna se ne koristi kao dokaz granice kvote (9.8).
- **Trajnost:** dokazi su `SIGKILL`; nestanak napajanja je spoljni uslov (6.6).
- **Clipper:** nije proveren sa stvarnim klijentom (10.8).
- **Pretpostavke A2, A3** (10.7) nisu potvrđene; A1 je sprovedena kodom (F2.1).
- **Odluke vlasnika O-1, O-2, O-3** su potvrđene (odeljak 0); sve odluke vlasnika su zatvorene. Potvrda odluka nije prihvatanje dizajna: čeka se nezavisna revizija.
- **Izvršeno naspram planirano:** u ovom PR-u nijedan test nije izvršen nad F2 (kod ne postoji); postojeći DVR testovi (271) i CI se vezuju za F1 kod; svi testovi iz ovog dokumenta su **planirani**.

## Dodatak A — prethodna kontradikcija → korekcija (po nalazu)

| Nalaz | Prethodna kontradikcija (`44acb59`) | Korekcija u v3 | Invarijante / kriterijumi |
|---|---|---|---|
| B1 | `Q_p` uključuje `C`, `U` ga izjednačava sa legacy zbirom, a traži se razlika 0 B; `_conflict` 8+2 B daje legacy 0, a formula 10; karantin u `C` a izvor samo `proxy_conflicts.bytes`; M3 traži I-B1.1 nad `O+X` | dve izričite osnovice `U` i `Q_p` sa tačno jednom dozvoljenom razlikom; jedan vlasnik `C`; karantin nema brojane bajtove; M3 = projekcija, M5 = stvarno stanje; tabela S1–S5 sa tačnim vrednostima | I-B1.1–5, 3.4, 3.8 |
| B3 | `state` samo recorder; `archive` „ostaje otvorena“; `lease_until_us` izvezen bez projekcije; `SELECT *` izvozi novu kolonu; bez početne revizije; `≥` vs ponovno kopiranje; revizija na `proxy_conflicts`; `final` po starom snimku | matrica po operaciji; `failed`/retry po K15; zatvoreni manifesti sa izuzetkom `lease_until_us`; okidači revizije; inicijalizacija i jednakost; latch finalizacije; transakciona granica po fajlu | I-B3.1–6, 5.8 |
| B4 | P bez markera posle M4 + `abort` po `step`; link/unlink; M1 bez SHA; fizička jednakost `VACUUM INTO`; COMMIT = checkpoint; M6 vs `done`; politika bez trajnog upisa; hash živog fajla; M0 piše, a „0 izmena“ | jedan marker; abort po odsustvu objavljenog P; samo `renameat2`; logički heš; M5 COMMIT ≠ checkpoint; `active` kao faza; politika u tri mesta i nikad poređena pri startu; M0a/M0b i klase efekata; tabela 6.5 (16 redova) | I-B4.1–3, 6.8 |
| B5 | 7 vs 8 kolona; izvedene tabele bez ekvivalenta; klase (b)/(c) bez F redova; karantin sa prefiksom `proxy_` briše M5; G1/G5 međustanja; prostor `2F+M` | mapiranje po tabelama i kanonski heš; jedinica = sesija; klasifikacija po identitetu sesije; `catalog_quarantine_*`; tabela 16a–16i; `3·size(P)` | I-B5.1, 7.8 |
| B6 | „≤ 5 s“ bez dokaza; zastareo snimak → 139; smanjenje `P` → 130; `C` u izrazima; rezervacija+commit dvostruko; zaostali fajl posle pada | T1–T3 sa dokazom i protivprimerom; jedno pravilo `Q_o < Q − min(K,P)`; nasleđeni višak; postupak promene politike; tačan `Q_p+Rsv+b`; `recovering`; `proxy.writer.lock` | I-B6.1–5, 9.9 |
| B7 | svi M0 uslovi pri svakom startu; P nedostaje: odbij vs radi; `proxy_media` identično u svakom režimu; API writer vs bez DDL; F2.1–F2.5 kapije i A1–A3 u različitim fazama | M0a/M0b odvojeni od redovnog starta; `ACTIVE_PROXY_MISSING`; funkcija po ulazu; tri putanje `ProxyStore`; tabela ishoda po ulozi; ulaz/izlaz po podfazi i jedan rok/mehanizam po pretpostavci; zastavica od M0b | I-B7.1–2, 10.5–10.7 |
