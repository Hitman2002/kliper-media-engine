# ADAPTER-1 F2 — dizajn razdvajanja SQLite kataloga (verzija 5, ciljana korekcija B3–B6 posle revizije `ec6d002`)

**Status: PREDLOG za nezavisnu reviziju. Ništa nije implementirano; implementacija F2.1–F2.5 nije odobrena.** **Verzija 5** zamenjuje v4 na `ec6d0027` (nezavisna revizija: **B1, B2 i B7 formalno prihvaćeni na nivou dizajna; preostali blokirajući nalazi B3, B4, B5, B6** — ovde se menja samo ono što ti nalazi direktno traže). Izvršeni dokazi v5: model kvota sa stvarnom mehanikom upisa (`f2_quota_model_v5.py`), proba nad pravim `SessionWriter` (`f2_segment_cap_probe.py`), model prekida abort-a i merge-back-a sa podacima (`f2_migration_model_v5.py`), prototip HLS revizija (`f2_hls_revision_probe.py`), proširena proba okidača. Zaključna matrica kriterijuma je Dodatak C. Prethodna verzija v4 je zamenila verziju na `b26484f` (NO-GO: B2 ostaje zatvoren; otvoreni B1 i B3–B7). **Promena metodologije:** pre isporuke su izvršeni nezavisni matematički i stanjski modeli i lokalne probe nad postojećim `dvr/` kodom (`docs/evidence/adapter1-f2-v4/`, Dodatak B); svi protivprimeri recenzenta su reprodukovani, formule ispravljene i ponovo proverene na diskretnom modelu. Osnova: F1 spojen u `feature/local-media-pipeline` (`8427130`), [prihvaćeni dizajn](adapter1-corrected-design.md) (`dcbdd78`). Proxy Contract v2.0, PTS/UTC model i Original DVR ostaju neizmenjeni. Van opsega: F3, produkcioni adapter, VM, ISO, deployment, radni server, `main`. Osnovna arhitektura (Original u `catalog.sqlite3`, Proxy u `proxy.sqlite3`) i prihvaćene odluke vlasnika se ne menjaju.

Nezavisni izveštaji: `cc066f9`, `44acb59` i `b26484f` (`…/outputs/F2-v3/Izvestaj.md`, SHA-256 `f8670eed…002`). Reference na kod: `8427130`; `dvr/*` je bajt-za-bajt isti na trenutnoj osnovi (`c668e22`).

| Nalaz | Odeljak | Šta je ispravljeno u v4 (prethodna kontradikcija je u svakom odeljku i u Dodatku A) |
|---|---|---|
| B1 obračun prostora | [3](#3-b1--obračun-prostora) | potpun skup kategorija (`X_s`, `X_o`, `C`, `L`), javni zbir vs osnovica, snimak schema 3, znak `delta`, jedna korekcija pri restore-u, tabela S1–S6 |
| B2 izolacija | [4](#4-b2--granica-neblokirajućeg-puta) | zatvoren; samo usklađen sadržaj snimka (schema 3) |
| B3 arhiva, playlist, operater | [5](#5-b3--vlasništvo-arhiviranje-finalizacija-playliste-i-pristup-operatera) | `proxy_conflicts` u reviziji, poređenje arhive umesto slepe revizije 1, UPSERT okidači, zamrznuti Original dokazi, tačno ponašanje posle latch-a, izvor latch-a pri svakom prelazu, pristup operatera (5.9, 5.10: `include_unlisted=1`) |
| B4 migracija i oporavak | [6](#6-b4--migracija-i-oporavak) | odvojeni preduslovi fresh/resume/abort/merge, `LAYOUT.aborted.<id>`, `.partial` pa objava, šema markera po fazi, formule prostora iz merenja, model stanja (31 + 15, 0 nepokrivenih) |
| B5 merge-back | [7](#7-b5--merge-back) | G5 u tri reda, dovršetak posle COMMIT-a G3, arhivsko pravilo samo za `archived`, zamrznut identitet, trajan karantin, G4 samo trenutni `merge_id`, per-fajl G1 |
| B6 kvote | [9](#9-b6--kvote-zastareli-snimak-i-prioritet-originala) | teorema TG (zamena T1–T3), knjiga obaveza `L`, procedura za započet segment, durable `K`/bootstrap `K=0`, model: 89 narušenja negativne kontrole, 0 u 6 konfiguracija |
| B7 start i kapije | [10](#10-b7--start-restart-i-fazne-kapije) | R samo lokalni dokaz, politika iz trajne datoteke, arhiva bez P → `failed`, A1 na izlazu F2.1, A3 po `st_dev`, A4, mapa testova 1–21 → faza, zastavica ≠ prihvatanje ≠ dozvola |
| reconciliation | [8](#8-reconciliation) | usklađeno |

Potvrđene odluke vlasnika koje ostaju na snazi: **D-F2-1** Original `catalog.sqlite3`; **D-F2-2** Proxy `proxy.sqlite3`; **D-F2-3** `--merge-back` obavezan pre migracije koja dozvoljava nove upise; **D-F2-4** administrator Engine-a određuje `proxy_quota_bytes`; **D-F2-5** Proxy samostalno sprovodi svoju kvotu; **D-F2-6** Original ima prioritet i rezervisan kapacitet; **D-F2-7** Clipper ne upravlja katalozima ni kvotama; **D-F2-8** bez novih REST ruta; **O-1, O-2, O-3** (odeljak 0) su potvrđene; **D-F2-9** legacy režim zadržava ukupnu kvotu 0,95 Q kao podrazumevano ponašanje, a split režim zahteva eksplicitno validiran `P` i rezervu `R ≥ M` bez podrazumevanog `P`. **O-4** je potvrđena kao projektni pravac, opcija B (0.2, 5.10); konačna promena API ugovora čeka bilateralno prihvatanje sa Clipper Quick timom. **Nove alternative koje v5 iznosi vlasniku i Clipper Quick timu:** O-5a–d (HLS ugovor, 5.10.7) i O-6 (napušteni segmenti, 9.10); **nijedna nije odlučena**, podrazumevane vrednosti su označene.

## 0. Odluke vlasnika i izvršljiva provera dizajna

### 0.1 Potvrđene odluke vlasnika O-1, O-2, O-3

Vlasnik je potvrdio O-1, O-2 i O-3 (uz navedene uslove). Odluke su **potvrđene vlasničke odluke**; ne menjaju D-F2-1…D-F2-9 niti zatvoreni nalaz B2. **Potvrda nije formalno prihvatanje kompletnog F2 dizajna**; F2.1–F2.5 nisu odobreni.

| ID | Odluka (potvrđena) | Uslovi vlasnika | Gde su sprovedeni |
|---|---|---|---|
| **O-1** | ENDLIST je **monoton i trajno evidentiran**; posle finalizacije playlista ne prelazi u nezavršeno stanje | definisano ponašanje prema naknadnim validnim podacima, novim generacijama i oporavku; nijedan validan snimak se ne gubi tiho | 5.7, 5.7a, 5.9 |
| **O-2** | Original DVR ima prioritet i ne zaustavlja se **isključivo** zbog zastarelosti snimka ili nedostupnosti Proxy procesa; prihvaćeno je matematički ograničeno prekoračenje **meke logičke** kvote | granica precizna i nezavisno proverljiva; bajtovi u letu, paralelni kanali, oporavak, nasleđeni višak; nikakva vremenska granica bez dokaza; logička rezerva nije garancija fizičkog prostora; fizička zaštita i `ENOSPC` eksplicitni | 9.3, 9.6, 9.10, 9.11 |
| **O-3** | Pri smanjenju `P` postojeći snimci se ne brišu; Proxy odbija nove prijeme dok zauzetost ne dozvoli prijem po novoj kvoti; Original zadržava **novu** logičku rezervu | precizne granice ukupnog prekoračenja; TG (zamena T1–T3) primenljiva pri paralelnim upisima, restartu, oporavku, promeni konfiguracije i otvorenim segmentima; bajtovi u letu uključeni | 9.5, 9.6, 9.11 |

### 0.2 Potvrđena odluka vlasnika O-4 (opcija B, projektni pravac)

Vlasnik je potvrdio **opciju B** kao **projektni pravac**: Proxy DVR je poslovno kritičan (operateri gledaju prenos, premotavaju, označavaju IN/OUT i pripremaju klipove za eksport iz Original DVR-a), pa validan Proxy materijal ne sme ostati nedostupan samo zato što je pristigao posle ENDLIST-a. **Ovo nije formalno prihvatanje kompletnog F2 dizajna.** **Konačna promena API ugovora zahteva bilateralno prihvatanje sa Clipper Quick timom** (5.10, uslov kapije F2.3); do tog prihvatanja izmena je predlog, ne ugovor. Opcija A (dokumentovani put preko postojećih ruta, 5.9) ostaje **obavezno važeća** u svakom slučaju i kao rezerva. **v5:** ugovor 5.10 je preoblikovan u **nepromenljive revizije** jer v4 pod istom adresom menjao sadržaj, što RFC 8216 §6.2.1 ne dopušta; svi uslovi vlasnika (nepromenjena podrazumevana ruta, `include_unlisted=1`, bez nove rute, VOD, monotonost ENDLIST-a, UTC/PTS, konflikti, scenariji 0+3 i 1+2, kriterijumi) su očuvani.

Uslovi vlasnika i gde su sprovedeni: postojeća HLS ruta i podrazumevano ponašanje nepromenjeni (5.10.1); opcioni `include_unlisted=1` na **postojećoj** ruti, bez nove rute, D-F2-8 očuvano (5.10.1); stabilna, verzionisana, **nepromenljiva** VOD revizija sa svim validnim segmentima (5.10.2–5.10.3); monotonost ENDLIST-a, UTC/PTS (5.10.4–5.10.5); naknadni segmenti, diskontinuiteti, praznine, revizije, keširanje, autorizacija i ponašanje klijenta (5.10.2, 5.10.5–5.10.6); konfliktni i nevalidni segmenti nisu validan materijal (5.10.9); scenariji 0+3 i 1+2 (5.10.9); merljivi kriterijumi 150/150, premotavanje, označavanje i Clipper Quick (5.10.8).

### 0.3 Izvršljiva provera dizajna (`docs/evidence/adapter1-f2-v4/`)

Ovaj dokument se oslanja na **izvršene** nezavisne modele i lokalne probe nad postojećim kodom; nijedan produkcioni F2 kod ne postoji. Rezultati su u odeljku 12.1 i u Dodatku B (spisak artefakata, naredbe, SHA-256).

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
| `catalog.sqlite3` (Original) | `sessions` (+ `proxy_revision_archived`), `segments`, `timelines`, `events`, `operations`, `recorders`, legacy `proxy_feed_events` (samo čitanje), nova `catalog_meta`, nove `catalog_quarantine_orphans` i `catalog_quarantine_conflicts` (7.5) |
| `proxy.sqlite3` (Proxy) | `proxy_epochs`, `proxy_segments`, `proxy_conflicts` (+ `bytes`), `proxy_generations`, `proxy_losses`, `proxy_drops`, nove `proxy_accounting` (+ okidači revizije), `recording_refs` (zamrznut identitet), `proxy_meta`, `proxy_playlist_state` |
| `proxy_usage` | izvedeni snimak Proxy upotrebe za recorder (4.3); ne čita se na recorder niti |
| `run/<channel>.proxy_snapshot` | poslednji validan snimak koji je recorderov **sopstveni** uzorkivač sačuvao radi bootstrap-a posle restarta recordera (9.3) |
| `LAYOUT` (+ dokazi `LAYOUT.aborted.<id>`, `LAYOUT.merged.<id>`) | **jedan** trajni marker rasporeda i migracije (6.2) i trajni dokazi njegovog povlačenja |
| `catalog.lock`, `proxy.writer.lock` | kooperativna brava životnog ciklusa (6.1) i brava jedinog Proxy writer-a (5.1) |

Tabele Originala čije ime počinje sa `proxy_` su samo `proxy_feed_events`; ostale `proxy_*` tabele u Originalu postoje samo u legacy rasporedu. Uklanjanje u M5 radi se po **izričitoj listi od šest tabela** (`proxy_epochs, proxy_segments, proxy_conflicts, proxy_generations, proxy_losses, proxy_drops`), nikad po prefiksu. Strani ključevi preko fajlova se ukidaju (K8); pravila o postojanju sesije su u 3.6.


## 3. B1 — obračun prostora

**Prethodna kontradikcija (v3):** snimak je nosio samo `x_bytes` i `c_bytes`; `k_boot` iz zbira `X` je propuštao `C`; javni zbir i osnovica kvote nisu mogli biti izvedeni iz istog para brojeva (primer u 3.1); restore iste mape veće za 1.516 B nije menjao `sessions.bytes` ni jednom korekcijom (`delta_map=1516`, `delta_sessions=0`).

### 3.1 Potpun skup kategorija bajtova, vlasnici i osnovice

**Prethodna kontradikcija (v3):** snimak je nosio samo `x_bytes` i `c_bytes`. Za dva kataloga sa istim `O=600`, ukupnim `X=250` i `C=10` — u prvom sve pripada sesijama (javno 850), u drugom je 50 siroče (javno 800) — osnovica kvote je 260 u oba, ali javni zbir iz jednog para brojeva ne može da se izvede (`O + x` greši u drugom; `x + c` gubi 50). `k_boot` iz zbira `X` je propuštao `C`.

| ID | Kategorija | Autoritativni izvor | U javnom zbiru `U` | U kvotnoj osnovici `Z` | Pisac |
|---|---|---|---|---|---|
| `O` | Original segmenti postojećih sesija | `SUM(segments.bytes)` | da | — (Original ima svoju granicu, 9.3) | recorder |
| `X_s` | Proxy parovi (TS + mapa) sesija koje **postoje** u Originalu, listovani i nelistovani | `SUM(ts_bytes+map_bytes)` nad `proxy_segments` sa `orphan=0` | da | da | Proxy writer |
| `X_o` | Proxy parovi **siročadi** (sesija ne postoji) | isto, `orphan=1` | ne | da | Proxy writer |
| `C` | sačuvani konfliktni parovi | `SUM(proxy_conflicts.bytes)` | ne | da | Proxy writer |
| `L` | obaveze u letu: rezervacije + objavljeni a neusklađeni parovi (9.5) | memorija writer-a + sken diska pri oporavku | ne (nisu uknjiženi) | da | Proxy writer |
| `Kq` | karantin u Originalu (`catalog_quarantine_*`) | samo `row_json`, **bez brojanih bajtova**; fajlovi ostaju na disku | ne | ne | maintenance |
| `N` | fizički nebrojano: `.tmp-*`, WAL, F1 dnevnici, arhivski prostor | `statvfs` | ne | ne | — pokriva `M` (9.10) |

- **Javni zbir:** `U = O + X_s` (= legacy `used_bytes()`; ne uključuje `X_o`, `C`, `L`). Koriste ga `GET /api/v1/storage → used_bytes` i poređenje pre/posle split-a.
- **Kvotna osnovica Proxy-ja:** `Z = X_s + X_o + C + L`. Koriste je Proxy admission i `K` (snimak za Original). **Jedina** dozvoljena razlika `Z` prema `U − O` je `X_o + C + L`; legacy ih ne broji (K6), pa split-admission sme biti **stroži** od legacy za taj iznos (nova F2 garancija; legacy režim ostaje nepromenjen, D-F2-9).
- **Snimak `proxy_usage` (schema 3) nosi sve kategorije:** `{schema, epoch, revision, x_sessions, x_orphan, c_bytes, l_bytes, proxy_quota_bytes, config_epoch, written_us}`. Iz njega: `U = O + x_sessions` (API/`/storage`), `K = x_sessions + x_orphan + c_bytes + l_bytes` (Original, 9.3). Publisher, bootstrap, API i promena pripadnosti koriste **iste** polja.
- **Bootstrap `catalog_meta.k_boot`** je objekat `{x_sessions, x_orphan, c_bytes, l_bytes=0, at_us}` koji upisuje migrator u M5 (isti zbir `K`), ne goli zbir `X`.
- **Promena pripadnosti** (`orphan` 0↔1, samo reconcile posle odobrene popravke Originala): jedna Proxy transakcija pomera bajtove između `X_s` i `X_o` i uvećava reviziju; `U` se menja za taj iznos; događaj se loguje (`membership_change`), nikad tiho.
- **Bez svežeg izvora:** `/storage.used_bytes = O + x_sessions` iz poslednjeg snimka (zastarelost samo loguje); bez ijednog snimka: `x_sessions` iz `catalog_meta.k_boot`; bez toga `x_sessions = 0` uz upozorenje `used_bytes_lower_bound` u dnevniku (**donja granica samo za ovaj fallback; stari snimak posle smanjenja `X_s` može i preceniti javni zbir** — test sa svežim i zastarelim presekom). Original admission ne zavisi od ovoga (9.3).

### 3.2 Semantika `sessions.bytes`

- **Legacy:** neizmenjeno `sessions.bytes = O + X` (K1, K2); `C` nije u njemu (K6).
- **Split:** `sessions.bytes = O`; povećava ga isključivo recorder u transakciji `close_segment` (K1). `ProxyStore` ne piše u `sessions`. `Catalog.used_bytes()` vraća `Q_o`.

**Invarijante B1:**
- **I-B1.1** posle M5 za svaku sesiju: `sessions.bytes = O`, `x_bytes = X`, `c_bytes = C` (po pripadnosti `X_s`/`X_o`); nijedan fajl nije u dva brojača (preseci skupova imena fajlova Original i Proxy pari su prazni).
- **I-B1.2** pre M5: `sessions.bytes = O + X` osim istorijskog odstupanja (3.3).
- **I-B1.3** migracija i merge-back **preračunavaju iz redova**, nikad ne inkrementiraju; ponovljen preračun daje 0 B dodatka.
- **I-B1.4** `U(split) = U(legacy)` za iste podatke, osim potvrđenog (`--ack-bytes-report`) odstupanja, koje je razlika **tačno** jednaka zabeleženom `delta`.
- **I-B1.5** `Z = X_s + X_o + C + L`; `U = O + X_s`; razlika `Z − (U − O) = X_o + C + L` u svakom stanju.


### 3.3 Transformacija pri migraciji (M3 projekcija, M5 stvarno stanje)

Za svaku sesiju (`o`, `x` iz redova; `observed = sessions.bytes`; **`delta = observed − (o + x)`**, znak je fiksiran):
1. `delta = 0` → ciljno `sessions.bytes = o`, `x_bytes = x` (po pripadnosti `X_s`/`X_o`), `c_bytes = Σ stat(konflikt fajlova)`.
2. `delta ≠ 0` (istorijsko odstupanje) → **ništa se ne prepisuje tiho**: red u `split_report.json` (`sid, observed, o, x, delta`), stanje `NEEDS_ACK`; nastavak tek komandom `--ack-bytes-report <sha256>`; tada se brojači postavljaju iz redova, a `observed` ostaje u `catalog_meta.pre_split_bytes`. **Posle potvrde javni zbir se menja za `−delta`** (negativan `delta` = legacy je potcenio → `U` raste; S3 i S6 ispod).
3. **M3** proverava **planiranu projekciju** u izgrađenom `B` i izveštaju (Original još ima `O + X`); **M5** proverava **stvarno stanje** posle COMMIT-a i checkpoint-a (I-B1.1, I-B1.4). Dve provere se ne mešaju.

### 3.4 Tačne očekivane vrednosti (vrednosti se proveravaju istim presekom: katalog → izvedene veličine)

| Scenario | legacy `sessions.bytes` | legacy `U` | M3 projekcija (`sessions.bytes`; `x_s`,`x_o`,`c`) | posle M5 (`sessions.bytes`; `U`; `Z`; `K`) | posle merge-back-a (`sessions.bytes`; `U`; razlika) |
|---|---|---|---|---|---|
| **S1** `O/X/C = 600/200/10` (konflikt 8 B + mapa 2 B) | 800 | 800 | 600; 200,0,10 | 600; **800**; **210**; 210 | 800; 800; **0 B** |
| **S2** prazna sesija `0/0/0` | 0 | 0 | 0; 0,0,0 (revizija 0, bez reda) | 0; 0; 0; 0 | 0; 0; 0 |
| **S3** odstupanje: `observed=790`, `o+x=800`, `delta=−10` | 790 | 790 | `NEEDS_ACK` | posle ACK: 600; **800** (`U` raste za `−delta = +10`); 200; 200 | 800; 800; 0 |
| **S4** katalog A: `O=600, X=250` svi uz sesije, `C=10` | 850 | 850 | 600; 250,0,10 | 600; **850**; **260**; 260 | 850; 850; 0 |
| **S5** katalog B: `O=600`, `X_s=200`, siroče `X_o=50`, `C=10` | 800 | 800 | 600; 200,50,10 | 600; **800**; **260**; 260 | 800 za sesije; 800; 0 (siroče → `catalog_quarantine_orphans`, 7.5) |
| **S6** restore iste mape veće za 1.516 B (`reviewer_operator_check…log`: `delta_map=1516`, `delta_sessions=0`) | `o+x−1516` (legacy je potcenio) | isto | `delta = −1516` → `NEEDS_ACK` | posle ACK: `U` veći za 1.516; `Z` isto toliko | `o + x` iz redova; 0 B prema splitu |

S4 i S5 daju **istu** kvotnu osnovicu (260) i **različite** javne zbirove (850/800) iz **istog** skupa kategorija; snimak ih razlikuje poljima `x_sessions`/`x_orphan`. Ponovljen preračun (`reconcile`) nad S1–S6: **0 B** dodatka i 0 duplo obračunatih fajlova (presek skupova imena fajlova Original i Proxy pari = ∅). Povratak (merge-back) posle odobrene korekcije daje `sessions.bytes = o + x_s` iz redova, tj. isti `U` kao split: razlika **0 B**.

### 3.5 Potrošači obračuna

| Potrošač | Pre (K3) | Posle (split) |
|---|---|---|
| `Segmenter._open` i provera na svakih `SPACE_CHECK_BYTES` (recorder nit, K22) | `storage.refusal(used_bytes())` | `original_admission(O, K)` (9.3); `K` iz memorijske reference |
| `POST …/recording/start` | `storage.refusal(used_bytes())` | **isti** `original_admission` |
| `GET /api/v1/storage` | `used_bytes` = ukupno | `used_bytes = U = O + x_sessions` (3.1); `accepting`/`refusal` iz `original_admission` |
| Proxy prijem | ukupno | `Z` (svoj fajl) + `O` (RO) (9.4) |

### 3.6 Identitet sesije, restore i ponovljeni prijem

**Identitet.** Pri prijemu Proxy proverava sesiju kratkim RO upitom na Original; sesija ne postoji → `session_not_found`; Original nečitljiv → prolazna greška do roka, zatim `storage_unavailable`; **nikad** prihvatanje po kešu. `recording_refs(session_id PK, channel_id, created_us, first_seen_us, last_checked_us, status, identity_conflict)` **zamrzava identitet `(channel_id, created_us)` pri prvom prijemu**; identitet se **nikad ne osvežava** iz Originala (osvežavaju se samo `last_checked_us`, `status`); neslaganje postavlja `identity_conflict=1` i obustavlja prijem za tu `sid` (`session_not_found`). Red Proxy-ja bez sesije je siroče (`orphan=1`). Svaki upit je ograničen na `session_id`.

**Restore i ponovljen prijem — tačno jedna korekcija razlike (S6).** `X` se uvek izvodi iz redova (`ts_bytes + map_bytes`). Za par `(sid, epoch, seq)` koji već postoji:
- **identičan ponovljeni prijem** (isti hash i bajtovi): bez naplate, ACK `duplicate`, `Z` nepromenjen;
- **restore sa različitim bajtovima** (validan): `Δ = (novi ts+map) − (stari)` izračunat u istoj Proxy transakciji u kojoj se red menja; `Δ > 0` prolazi **ceo** admission kao `b = Δ` (`Z + Δ ≤ P` i `O + Z + Δ ≤ Q`), inače `quota_exceeded` bez ACK-a i bez zamene fajla; `Δ < 0` smanjuje `x_bytes` za `|Δ|`; `Δ = 0` bez promene;
- brojač se menja **samo** ovom transakcijom, a `reconcile` ga proverava preračunom iz redova (S6: legacy `sessions.bytes` je ostao isti uz `map` veći za 1.516 B — dokumentovano odstupanje legacy-ja, ne očuvava se).

### 3.7 Kolone pri kopiranju i reconciliation brojača

Kopiranje je po **eksplicitnoj listi kolona** iz `PRAGMA table_info` oba fajla (ne `SELECT *`); skupovi kolona moraju odgovarati očekivanoj šemi (K18), inače fail closed. `reconcile` poredi `sessions.bytes` sa `O` i `x_bytes`/`c_bytes` sa `X`/`C`, svaki **unutar svog fajla**; neslaganje se ne popravlja tiho: izveštaj + preračun uz trag (`recount_at`, `before`, `after` u `catalog_meta`/`proxy_meta`).


### 3.8 Kriteriji B1

- **Testovi:** tabela 3.4 (S1–S6, oba kataloga S4/S5) pre M3, posle M5 i posle merge-back-a, istim presekom (`O, X_s, X_o, C, L` → `U, Z, K`); `_conflict` 8 B + 2 B (10 B na disku: legacy `U` nepromenjen, `Z` +10, `U` nepromenjen); restore `Δ>0` (prijem na punoj kvoti → odbijanje), `Δ<0`, `Δ=0`, identičan ponovljeni prijem (0 B, ACK `duplicate`); `NEEDS_ACK` i znak `delta`; promena pripadnosti; `/storage` bez svežeg izvora; `size_bytes` nepromenjen (K4); `k_boot` iz `{x_s,x_o,c}`.
- **Merljivo:** odstupanje `U` pre/posle = 0 B ili tačno `−delta` potvrđenog izveštaja; 0 tihih prepisivanja; 0 duplo obračunatih fajlova; ponovljen preračun i povratak posle odobrene korekcije 0 B; `Z − (U − O) = X_o + C + L` u svakom stanju.


## 4. B2 — granica neblokirajućeg puta

**Status:** zatvoren na nivou dizajna (revizija `44acb59`). Ostaju dopune merenja i ograničen uvodni iskaz (odeljak 1).

### 4.1 Pravilo granice

Na **recorder/segmenter niti** (`Channel.record()`, `Segmenter.packet`, `_open`, `close_segment`, `finalize`) dozvoljeno je isključivo: (a) Original katalog preko vlastite konekcije, (b) `statvfs` Original korena, (c) čitanje **jedne već objavljene memorijske reference** na snimak. **Zabranjeno:** otvaranje/čitanje/`stat` `proxy_usage`, otvaranje `proxy.sqlite3`/`proxy_*`, bilo koja Proxy brava, `fsync` Proxy-ja, soket/cev/IPC ka Proxy-ju, `ATTACH`, logovanje prelaza svežine.

### 4.2 Nit uzorkovanja

Zasebna `daemon` nit (jedna po recorder procesu) svakih 5 s otvara `proxy_usage` (`O_RDONLY|O_NONBLOCK`, ≤ 4096 B), validira (4.3) i objavljuje **nepromenjiv** snimak jednom atomskom zamenom reference; recorder nit čita referencu jednom po odluci. Ista nit (nikad recorder nit) čuva poslednji validan snimak u `run/<channel>.proxy_snapshot` (**trajno**: `tmp` + `fsync` datoteke + `rename` + `fsync` direktorijuma, najviše jednom u 60 s ili pri promeni; samo nit uzorkovanja) i jedina loguje svežinu. 5 s je **period pokušaja**, ne granica zastarelosti (9.6).

### 4.3 Sadržaj i validacija `proxy_usage`

`{schema:3, epoch, revision, x_sessions, x_orphan, c_bytes, l_bytes, proxy_quota_bytes, config_epoch, written_us}`; ≤ 4 KiB; jedini publisher je Proxy writer (atomski `tmp` + `rename`, trajnost nije potrebna jer se izvodi iz `proxy_accounting`). Validacija: tačan `schema`, `0 ≤ x_sessions, x_orphan, c_bytes, l_bytes ≤ 2^62`, `(epoch, revision)` ne opada u odnosu na prethodni prihvaćeni; `epoch` se menja pri svakom restartu Proxy writer-a, split-u i merge-back-u. `written_us` služi **samo dijagnostici** (nikad odluci). Nevažeći fajl se ignoriše (snimak ostaje poslednji poznat).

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


## 5. B3 — vlasništvo, arhiviranje, finalizacija playliste i pristup operatera

**Prethodna kontradikcija (v3):** (1) revizija je izuzimala `proxy_conflicts`, iako `complete()` zavisi od konflikata; (2) početna revizija 1 za legacy `archived` sesije proglašavala je zastarelu kopiju ažurnom; (3) `UPDATE` okidač ne pogađa red za sesiju bez brojača; (4) Original dokazi nisu bili zamrznuti pri objavi; (5) tvrdnja da se nova generacija posle latch-a upisuje normalno (kod vraća `session_not_active`); (6) izvor latch-a pri prvoj migraciji, merge-back-u i ponovnom split-u nije bio ugovoren; (7) pristup operatera posle ENDLIST nije bio obrađen.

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

### 5.4 Arhivski ugovor: zavisnosti manifesta, `failed`/retry, revizije i snimak

**Prethodna kontradikcija (v3):** revizija je izuzimala `proxy_conflicts`, iako `complete()` (a time `catalog.json`) zavisi od konflikata (K19); početna revizija 1 za svaku legacy `archived` sesiju proglašavala je staru kopiju ažurnom, iako legacy ne vraća `archive_state` pri završetku generacije (K20, reprodukovano: kopija `RUNNING`, živa `COMPLETED` sa drugim `end_digest`, stanje i dalje `archived`); okidač `UPDATE` ne pogađa nijedan red za sesiju bez brojača; dokazi iz Originala nisu bili zamrznuti.

**Očuvana semantika (K15):**
1. Svaka greška arhiviranja (`OSError`, `Conflict`, nečitljiv Proxy ili njegova revizija, neslaganje verzije Original dokaza posle ponovnog pokušaja) → `archive_state='failed'`, `archive_error='archive_copy_failed'`, operacija `failed` sa istom greškom.
2. Archiver **ne ponavlja** `failed` sam. Ponovno zakazivanje je isključivo API komanda: **novi** idempotency ključ → `requested`, greška obrisana; **isti** ključ → ista neuspela operacija.
3. Pad archiver-a u `archiving` ostavlja `archiving`; sledeći `run_once` ga preuzima.
4. `failed` se ne pretvara u `archived` ni `requested` zbog revizije; samo `archived` se ponovo otvara.
5. Nedostupan Proxy nije „nema Proxy redova“: `open_readonly` razlikuje `Unavailable` (→ tačka 1) od praznog skupa uz uspešno čitanje.

**Popis zavisnosti manifesta (zatvoren):**

| Polje | Izvor | Pokriveno revizijom? |
|---|---|---|
| `catalog.json.epochs/segments/drops/losses` | `proxy_epochs`, `proxy_segments`, `proxy_drops`, `proxy_losses` | da |
| `catalog.json.generations` | `proxy_generations` (sve kolone osim `lease_until_us`, uključujući `state`, `end_digest`, `confirmed_end`) | da; `lease_until_us` je informativna „vrednost u trenutku snimka“, maskirana u poređenjima |
| `catalog.json.gaps/time_gaps` | izvedeno iz segmenata, generacija i gubitaka | da (izvedeno) |
| `catalog.json.complete` | `session.state ∈ ENDED` (Original), dokazi generacija, `status(r)=READY` (**stanje fajlova na disku u trenutku kopiranja**), gaps, time_gaps i **`proxy_conflicts`** | da za Proxy tabele (**uključujući `proxy_conflicts`**); Original deo kroz proveru verzije; disk stanje se ne vidi revizijom — kopija je sama verifikovana heševima pri kopiranju |
| `catalog.json.feed_events/feed_evidence` | `proxy_feed_events` (Original, samo čitanje) i F1 dnevnik (nepromenljiv posle kraja sesije) | proverom verzije Original dokaza |
| `index.m3u8` | listovani redovi, `target_seconds`, **latch** `proxy_playlist_state` | da |
| `session.json` | **izričita lista kolona K17** bez `proxy_revision_archived`; `bytes` je Original-only | proverom verzije |

**Pokrivene tabele:** `proxy_epochs`, `proxy_segments`, `proxy_generations` (bez `lease_until_us`), `proxy_losses`, `proxy_drops`, **`proxy_conflicts`**, `proxy_playlist_state`. Nisu pokrivene: `proxy_accounting`, `recording_refs`, `proxy_meta`, `proxy_playlist_revisions` (izvedena; pokrivanje bi stvorilo petlju).

**Revizija se uvećava okidačima u Proxy šemi, a brojač postoji pre prvog događaja:** za svaku pokrivenu tabelu `AFTER INSERT`, `AFTER DELETE` i `AFTER UPDATE OF <sve kolone osim isključenih>` izvršavaju `INSERT INTO proxy_accounting(session_id,revision) VALUES(…,1) ON CONFLICT(session_id) DO UPDATE SET revision=revision+1` u istoj transakciji (UPSERT: nema „UPDATE nad 0 redova“; S2 bez događaja ima implicitnu reviziju 0). Probano: `evidence/…/f2_trigger_probe.log` (prvi događaj stvara brojač = 1; lease-only izmena +0; `state+end_digest+lease` +1; svih 20 kolona generacija izmenjenih pojedinačno +1; `DELETE` +1; `ROLLBACK` ne ostavlja trag). Test šeme obavezno uparuje kolone: svaka kolona dodata u pokrivenu tabelu mora biti u listi okidača.

**Zamrzavanje Original dokaza:** archiver pre Proxy snimka čita Original red sesije (**V1**: `state, ended_us, feed_closed, feed_final_crc, feed_journal, bytes`) i ponovo u Original transakciji objave (**V2**); različito `V1 ≠ V2` → **ponovni pokušaj u istom prolazu (najviše 3 pokušaja)**; posle trećeg neslaganja `archive_state='failed'`, `archive_error='archive_copy_failed'` (razlog `proofs_unstable` samo u dnevniku); nikad se ne piše `archived`. Legitimna promena Original dokaza posle kraja sesije je najviše jedna (`feed_closed`/`feed_final_crc` u završetku), pa su 3 pokušaja dovoljna. **`archiving` ostaje samo posle pada procesa** (sledeći prolaz ga preuzima); konačan status je uvek `archived` ili `failed` (test: konkurentna promena pri svakom pokušaju).

**Protokol (po sesiji):** (1) V1; (2) **jedna kratka RO transakcija na Proxy-ju** izvuče sve pokrivene redove, latch i `R = revision` i zatvori se; (3) kopiranje i `fsync` bez otvorenih transakcija; (4) **jedna Original transakcija:** V2 provera, zatim `archive_state='archived'`, `proxy_revision_archived = R` (pročitana, ne novija) uz CAS nad prethodnom vrednošću; (5) `R+1` ostaje za sledeći prolaz.

**Početna revizija i legacy arhive (bez slepe pretpostavke):** `proxy_revision_archived` je `NULL` dok archiver ne dokaže poklapanje. Za sesiju sa `archive_state='archived'`, `NULL` i `revision > 0` archiver **poredi** kopiju sa tekućim stanjem (kanonski `catalog.json` sa maskiranim lease-om i `index.m3u8`, skup parova i heševa fajlova); poklapanje → CAS upis `R`; razlika ili nepostojeća kopija → `archive_state='requested'` (ponovo kopiranje). Isto za `revision ≠ proxy_revision_archived` u **oba** smera (uključujući regresiju). Sesije bez Proxy redova: `revision = 0` i `proxy_revision_archived = 0` važi samo uz uspešno čitanje Proxy-ja. Time se u split režimu zatvara i legacy slučaj K20; sam legacy režim se **ne menja** (D-F2-9), a vlasniku se prijavljuje kao postojeći nedostatak.

### 5.5 Čitaoci

`retention_eligible_sessions` (`api.py:646+`) dodatno zahteva čitljiv Proxy i **jednakost** `proxy_revision_archived = revision` (nenulta, ili `0 = 0`); `NULL`, regresija i nečitljiv Proxy nikad ne daju podobnost (izveštaj, ništa se ne briše).

### 5.6 Granice transakcija (zbirno)

(1) Recorder: jedna Original transakcija po `close_segment` (nepromenjeno). (2) API komanda: jedna Original transakcija. (3) Proxy prijem: kratko RO čitanje Originala (zatvoreno) → admission lock → Proxy transakcija (par + brojač + revizija okidačem) → oslobađanje rezervacije. (4) archiver: RO Proxy, RO Original, kopiranje, jedna Original transakcija. (5) finalizacija: kratko RO čitanje Originala → jedna Proxy transakcija (5.7). Nijedna transakcija ne obuhvata dva fajla.


### 5.7 Finalizacija Proxy playliste (latch) — potvrđeno O-1

**Problem (K16):** `final` je čista funkcija koju svaki čitalac računa iznova; u split-u bi pisac odlučivao po starom snimku Originala.

**Rešenje:** trajno stanje u **Proxy** fajlu `proxy_playlist_state(session_id PK, closed_us, original_ended_us, basis)`; jedan red = „lista je zatvorena“.
1. **Jedini postavljač** je Proxy writer: (a) kratko RO čitanje Originala `(state, ended_us)` (zatvoreno); (b) u **Proxy transakciji** (`BEGIN IMMEDIATE`): ako red latch-a postoji → par se upisuje nelistovan (`playlist_closed`); inače računa `F(sid) = state∈ENDED ∧ ((postoji bar jedna generacija ∧ sve su terminalne) ∨ now − ended_us > DRAIN_US)` iz pročitanih vrednosti i **Proxy** generacija; ako je `F` istinit → upisuje latch i par (ako ga ima) nelistovan.
2. **Monotonost:** `ENDED` je monoton, pa zastareo snimak Originala daje samo `F=False` (odlaže latch); nikad lažno `True`.
3. **Tik:** writer svakih ≤ 1 s postavlja latch za sesije sa završenim Originalom bez latch-a (ENDLIST ne zavisi od dolaska para).
4. **Čitaoci** (API, archiver, `render_proxy`) uzimaju **članstvo u listi i latch iz istog Proxy snimka** (ista RO transakcija) i prikazuju ENDLIST **isključivo** ako red latch-a postoji; ne računaju `final` sami.
5. **Poredak:** latch i `_commit` su Proxy transakcije serijalizovane jednim fajlom i jednim writer-om: posle COMMIT-a latch-a nijedan par nije listovan. Pre COMMIT-a nijedan čitalac ne vidi novi ENDLIST.
6. **Razlika prema legacy (potvrđeno O-1):** ENDLIST kasni najviše jedan tik; legacy „treperenje“ (`True → False` pri novoj generaciji) ne postoji.
7. Latch je pokriven revizijom (5.4).

**Poreklo latch-a pri prelazima (jedan ugovoren izvor u svakoj tački):**
- **prva migracija (M2):** latch se postavlja za sesije za koje `F(sid)` važi **u trenutku M2** pod `LOCK_EX` (mirni fajlovi); `basis='migration'`. Legacy lista je do tada računata lazno i nema trajan zapis: monotonost važi **od latch-a**, ne unazad.
- **merge-back (G3):** skup `sid` sa latch-om upisuje se u `catalog_meta.playlist_closed` (JSON) u istoj Original transakciji; **G4** proverava jednakost skupa.
- **ponovni split (M2):** latch se **seje iz `catalog_meta.playlist_closed` ∪ `F(sid)` u M2**, pre prvog čitanja iz `B`; skup se ne računa ponovo samo uslovom `F`.
- **legacy posle merge-back-a:** F2 kod računa `final()` kao `final_legacy ∨ sid ∈ catalog_meta.playlist_closed` (monoton). Čitaoci koji poštuju trajni dokaz: svi čitaoci F2 binara (API, archiver, `render_proxy`). **Ne važi** za sesije koje nikad nisu imale latch upisan F2 kodom (legacy `final()` zadržava postojeće treperenje) ni za pre-F2 binar; tačan obim garancije je u 5.10.4 (odluka O-5a: L1 predloženo / L2).

### 5.7a Ponašanje posle latch-a: naknadni podaci, generacije, oporavak

**Prethodna kontradikcija (v3):** „nova generacija posle latch-a upisuje se normalno“. Postojeći kod to **ne** radi: nova rezervacija generacije posle kraja sesije vraća `session_not_active` (K21, `proxy_store.py:689`, reprodukovano). Razdvojeni slučajevi:

| Situacija posle trajnog latch-a | Ponašanje (jedno) | Gubitak? |
|---|---|---|
| **već odobrena generacija** (red postoji) isporučuje validan par | isti ingest, hash, `duplicate`/`conflict`, admission (9.4); par `listed=0`, `unlisted_reason='playlist_closed'`; TS+mapa na disku, u `X`, u `catalog.json.segments` i arhivi; ACK po istom pravilu trajnosti | ne (vidljivo preko 5.9) |
| **nova rezervacija generacije** posle kraja sesije | `session_not_active` — **nepromenjeno** (legacy i split); latch se ne dira | ne: nema novih podataka za prihvatanje |
| **`restore` ranije nelistovanog para** | po postojećem putu; ostaje van liste; `Δ` po 3.6 | ne |
| pad pre COMMIT-a latch-a | latch ne postoji; ENDLIST nije bio vidljiv; tik ga postavlja; parove koje `recover()` nađe listaju se normalno | ne |
| pad posle COMMIT-a latch-a | latch trajan; `recover()` katalogizuje parove kao `playlist_closed` | ne |
| pad između objave fajlova para i Proxy COMMIT-a | `recover()` katalogizuje validan par (K14) po istom pravilu; obaveza je u `L` do uknjižbe (9.5) | ne |
| latch bez Original sesije ili bez generacija | latch ostaje; izveštaj reconciliation | ne |
| izmena GAP pri oštećenju ili popravci para | **članstvo u listi** (`listed`) i **GAP** se računaju odvojeno (`playlist.py`): oštećenje/popravka menja `status`/GAP, ne članstvo; nijedna se ne vraća u listu posle latch-a | ne |
| merge-back i ponovni split | `listed=0` trajno; latch iz `catalog_meta.playlist_closed` (5.7) | ne |

### 5.8 Invarijante i testovi B3

- **Invarijante:** I-B3.1 jedan pisac po (kolona, operacija); I-B3.2 nijedna transakcija ne piše u oba fajla; I-B3.3 `archived` nikad ne potvrđuje reviziju koju archiver nije kopirao niti poklopio; I-B3.4 nema DDL nad Proxy-jem u reader putanji; I-B3.5 nijedna pokrivena promena bez porasta revizije; I-B3.6 posle latch-a nijedan par nije listovan; I-B3.7 nijedan validan par nije izgubljen zbog latch-a.
- **Testovi (planirani):** oba slučaja iz `reviewer_recovery_check.reproduced.log` (konflikt menja `complete`; `RUNNING→COMPLETED` + `end_digest` posle arhiviranja) → u split-u 0 lažno `archived`, u legacy-u opisani nedostatak ostaje; trka `R`/`R+1`; neuspeh kopiranja; ponavljanje istog i novog ključa; `NULL` i regresija revizije; legacy arhiva sa poklapanjem i bez; V1≠V2; UPSERT brojač (S2); okidači (probe); lease-only; svaka kolona generacije; latch trka (injektovana) i pad pre/posle COMMIT-a; matrica **0/1 prethodno listovanih × kasni prijem × već odobrena generacija × nova rezervacija × restore × pad pre/posle latch-a i objave para × dva ciklusa** (5.7a) — svako validno mapiranje sačuvano (`resolve` 150/150), lista se ne produžava posle latch-a, pokriće se ne prikazuje lažno potpuno.
- **Merljivo:** 0 lažno `archived`/retention odluka; 0 prepisanih novijih potvrda; 0 promena liste posle ENDLIST; 0 pokrivenih promena bez revizije (generisan test nad putanjama upisa i šemom); 0 izgubljenih validnih parova.

### 5.9 Pristup operatera posle ENDLIST (poslovno kritično; opcija A kao rezerva)

**Činjenice (izvršena proba nad postojećim kodom, `reviewer_operator_check.reproduced.log`):** Contract v2.0 uzorak „wrap“, dva redosleda prijema, terminalna generacija pre kasnih prijema.

| Već listovano | Kasno | `GET /proxy/{id}/index.m3u8` | Mapiranje na Original | Van HLS liste |
|---:|---:|---|---:|---:|
| 0 | 3 | **409 `no_segment_available`** | 150/150 | 150 |
| 1 | 2 | 200 sa ENDLIST, ostaje 1 par | 150/150 | 100 |

U oba slučaja: `proxy_media.availability = available`, `proxy_complete = true`, arhiviranje uspeva, PTS/UTC mapiranje nije pogrešno. Nova rezervacija posle kraja sesije vraća `session_not_active`.

**Pravilo dizajna.** Posle latch-a HLS lista se **ne produžava** (O-1), a validni kasni parovi **nikad nisu nedostupni**. Operater i Clipper do njih dolaze **postojećim** rutama (bez novih ruta i bez novih polja): (1) `GET /api/v1/sessions/{id}/availability` prikazuje `proxy` opsege svih READY parova (listovanih i nelistovanih), `proxy_gaps`, `proxy_time_gaps`, `proxy_complete`, `proxy_conflicts`; (2) `GET …/proxy/segments` vraća **svaki** par sa `in_event_playlist`, `unlisted_reason`, `status`, `media_url`, `map_url`, UTC i tikovima; (3) `GET …/proxy/segments/{epoch}/{seq}/resolve?proxy_pts=` mapira kadar na Original; (4) `GET /proxy/{id}/{epoch}/{seq}.ts` isporučuje TS; (5) Original ostaje autoritet za PTS/UTC. HTTP 409 na HLS ruti bez listovanih parova je **dokumentovano postojeće ponašanje**, ne gubitak podataka.

**Granice garancije.** Opcija A ne dokazuje da operaterski alat tim putem premotava i označava; zato je potvrđena opcija B (5.10), a opcija A ostaje rezerva i važi bez ikakve promene ugovora. F2 ne sme da ukine nijednu od pet ruta niti da promeni njihov sadržaj.

### 5.10 Opcija B (potvrđena O-4): `include_unlisted=1` — ugovor v2 (nepromenljive revizije)

**Prethodna kontradikcija (v4):** proxy-all lista je bila „stabilna“ samo kao funkcija tekućih redova pod **istom** adresom. RFC 8216 §6.2.1 / §4.3.3.5 (tekst preuzet i pročitan u ovoj reviziji): *„PLAYLIST-TYPE VOD indicates that the Playlist file MUST NOT change“*, *EVENT: „server MUST NOT change or delete any part of the Playlist file; it MAY append lines“*, a `TARGETDURATION` se ne sme menjati. v4 je pod istom adresom (a) ubacivao kasni par sa nižim `seq` usred postojeće liste, (b) menjao `GAP`, (c) dodavao komentar sa `revision` koji nije davao prethodnoj verziji sopstvenu adresu. Nezavisni primer (`independent.py`, šest `.m3u8`): `[0] → [0,2] → [0,1,2]` menja telo i **poziciju** postojećeg segmenta. Takođe `dvr/playlist.py:11–13` odbacuje ostatak ispod milisekunde (`1700000000000123 → .000Z`, gubitak 123 µs), a v4 je tvrdila „tačan `utc_us`“. v5 ne obećava nepromenljivost bilo čega što može da se promeni pod istim identitetom.

**Status ugovora (nepromenjen):** projektni pravac je opcija B; **konačna promena API ugovora zahteva bilateralno prihvatanje sa Clipper Quick timom (A4)**; dok se to ne desi, važi samo opcija A (5.9) i **kod rute se ne menja**. Nema nove rute, novog polja u JSON odgovorima ni nove šeme poruka Contract v2.0.

#### 5.10.1 Dva dokumenta, jedna ruta

| Zahtev na postojećoj ruti `GET /proxy/{id}/index.m3u8` | Ponašanje |
|---|---|
| bez parametra (ili `include_unlisted=0`) | **Postojeće ponašanje, bajt-za-bajt** (EVENT, `listed=1` redovi, 409 kad ih nema). Posle ENDLIST-a se ne menja ni jedan bajt. |
| `include_unlisted=1`, sesija **bez** trajnog latch-a (uživo) | **Isti bajtovi kao podrazumevana ruta** (ni jedan nelistovan red se ne umeće u već objavljenu EVENT listu). `Cache-Control: no-store`. Klijent koji prati uživo koristi podrazumevanu rutu; prelazak na `include_unlisted=1` je dozvoljen **tek pošto je video ENDLIST** ili po izričitoj radnji operatera posle kraja sesije. |
| `include_unlisted=1`, latch **postoji** | **HTTP 302** na `…/index.m3u8?include_unlisted=1&playlist_revision=<id>` (najnovija revizija), `Cache-Control: no-store`. Preusmeravanje je dozvoljeno za listu (RFC 8216 §6.3.x: klijent prati redirekciju, a relativni URI-ji `epoch/seq.ts` se razrešavaju prema putanji `/proxy/{id}/`, koja se ne menja). |
| `…&playlist_revision=<id>` | **Tačno sačuvani nepromenljivi VOD dokument** te revizije (200), ili `404` ako ne postoji. |

Parametar `playlist_revision` važi samo uz `include_unlisted=1`; vrednost van `[0-9a-f]{16}` → postojeća validaciona greška (422). Nepoznata/uklonjena revizija: 404 sa **postojećim** kodom `segment_not_found` (konačni izbor koda potvrđuje bilateralni ugovor; novi kod se ne uvodi bez odluke).

#### 5.10.2 Nepromenljiva revizija (identitet = sadržaj)

- **Čuvanje:** Proxy writer (ne HTTP čitalac) tiku ≤ 1 s, **samo kad latch postoji**, računa kanonski dokument iz redova i, ako se razlikuje od poslednje sačuvane revizije, upisuje red u `proxy_playlist_revisions(session_id, rev_no, rev_id, body, created_us)` u istoj Proxy transakciji (čitaoci su RO i ništa ne upisuju: I-B3.4). `rev_id` = prvih 16 hex SHA-256 **tačnog sačuvanog tela**; telo se čita kao sačuvano, ne računa ponovo. Isti sadržaj → ista revizija (idempotentno); sačuvano telo se **nikad** ne menja ni ne briše dok sesija postoji (osim brisanja sesije po retention-u). Pri čitanju se proverava `sha256(body) == rev_id`; neslaganje = revizija nepostojeća (404), ne tiho popravljena.
- **Dokument:** `#EXTM3U`, `#EXT-X-VERSION:6` (8 ako ima `GAP`), `#EXT-X-INDEPENDENT-SEGMENTS`, `#EXT-X-TARGETDURATION:max(proxy_target_seconds, max zaokružen EXTINF)` — **fiksiran u telu te revizije**, `#EXT-X-MEDIA-SEQUENCE:0`, `#EXT-X-PLAYLIST-TYPE:VOD`, svi redovi `proxy_segments` u poretku `(epoch, seq)` (ne uključuje konflikte), pa `#EXT-X-ENDLIST`. Komentar `# KLIPER-PLAYLIST v1 rev=<rev_id> seq=<rev_no>` je **deo sačuvanog tela** (ne računa se u `rev_id`).
- **Nepromenljivost:** `ETag: "<rev_id>"` (jak), `Cache-Control: private, max-age=31536000, immutable`; `If-None-Match` → 304. Dok revizija postoji, svaki odgovor je **identičan bajt-za-bajt** (test: N čitanja pre i posle novih kasnih parova, restarta, oporavka, merge-back-a i ponovnog split-a).
- **Gubitak ili ograničenje:** najviše `R_max = 64` revizija po sesiji (predlog, nije izmereno). Posle ograničenja nove revizije se ne materijalizuju; **to ne sme da sakrije materijal** — operater ima rutu A (5.9), a pojava se prijavljuje u dnevniku i izveštaju reconciliation. Ograničenje je otvoreno pitanje za vlasnika (alternativa 5.10.7).
- **Prenosivost:** `proxy_playlist_revisions` je izvedena Proxy tabela koja se pri merge-back-u (7.2) i ponovnom split-u prenosi po ključu `(session_id, rev_id)` (stabilna polja), jer identitet revizije mora preživeti prelaze; ako se ne prenese, revizija se **ne rekonstruiše** pod istim `rev_id`.

#### 5.10.3 EVENT pravila (podrazumevana ruta i uživo)

Svaka objavljena EVENT lista se menja **samo dodavanjem redova** na kraju; `TARGETDURATION`, ranije tagove i redosled ne dira. **Zabrana:** umetanje nelistovanog ili kasnog para usred ili na kraj već objavljene EVENT liste pod istom adresom. Novi listovani parovi se i dalje dodaju na kraj po postojećem pravilu; ENDLIST se dodaje na kraj (dozvoljeno §6.2.1). Posle ENDLIST-a podrazumevana lista se **ne menja**; kasni parovi idu isključivo u revizije 5.10.2.

#### 5.10.4 Monotonost ENDLIST-a (tačan obim garancije)

- **Šta važi:** od trenutka kad F2 kod upiše trajni latch za sesiju, nijedan čitalac koji poštuje F2 ne prikazuje ENDLIST→bez-ENDLIST: u split rasporedu latch je trajan (5.7); **u legacy rasporedu posle merge-back-a** F2 kod `final()` računa kao `final_legacy ∨ (sid ∈ catalog_meta.playlist_closed)` (G3 izvozi skup, 5.7), pa je i taj čitalac monoton; skup se seje nazad pri ponovnom split-u.
- **Šta ne važi (eksplicitno):** (i) pre prvog latch-a upisanog F2 kodom (legacy sesije koje nikad nisu bile u split-u) legacy `final()` zadržava postojeće ponašanje, uključujući `True→False` pri novoj generaciji — **nije uključeno u obećanje**; (ii) pre-F2 binar posle merge-back-a ne poznaje `playlist_closed`. Zato kriterijum „0 prelaza `true→false`“ važi u opsegu: sesija sa latch-om upisanim F2 kodom, svi prelazi split ↔ legacy, F2 binar. Ovo je odluka **O-5a** (5.10.7); alternativa je garancija samo u split-u.

#### 5.10.5 Vreme (PDT), PTS/UTC i kontinuitet

- **Podrazumevana ruta:** `utc_text` ostaje (milisekunda, odsecanje); **ne menja se**.
- **Revizije (v1), alternativa P1 (podrazumevana):** `#EXT-X-PROGRAM-DATE-TIME` sa milisekundom (RFC: „SHOULD … millisecond accuracy“; `date-time-msec`), a **tačna vrednost u mikrosekundama** u komentaru neposredno ispred: `# KLIPER-UTC-US:<ceo broj>`. Merilo: `|PDT − utc_us| < 1000 µs` (odsecanje naniže, isto kao danas), 0 pogrešnih kadrova, jer je najkraći period kadra ≫ 1 ms; izbor kadra/IN/OUT je isključivo `…/resolve` i `…/map`. **Alternativa P2:** šest decimala u PDT (ISO 8601 dozvoljava; RFC traži ≥ ms, ne zabranjuje više) — rizik: parseri klijenata; odlučuju vlasnik i Clipper Quick.
- **Kontinuitet:** uzastopni `seq` u istoj epohi bez prekida; rupa ili nova epoha → `DISCONTINUITY`; praznina se ne popunjava. Nepromenljivi položaji unosa važe **unutar** revizije; između revizija indeksi se mogu pomeriti, pa klijent pozicionira po **UTC (komentar µs) / `resolve`**, nikad po indeksu.
- **Audio trake:** vidi 5.10.8 (izvršna kapija).

#### 5.10.6 Ponašanje klijenta pri promeni revizije (protokol za bilateralni ugovor)

1. Klijent uživo koristi **podrazumevanu rutu**; kad vidi ENDLIST, prestaje da je ponovo učitava (RFC).
2. Za potpunu sliku (kasni parovi) otvara `include_unlisted=1` → 302 → revizija `R_k`; učitava je kao **novi dokument** (VOD).
3. Posle kraja sesije proverava (HEAD/GET na `include_unlisted=1`, najviše jednom u 5 s; predlog) da li je `Location` promenjen; ako jeste, učitava `R_{k+1}` kao novi dokument i **ponovo pozicionira po UTC**, ne po indeksu.
4. Prethodna revizija ostaje validna (nepromenljiva) dok postoji; igrač koji je započeo reprodukciju na `R_k` je ne prekida zbog nove revizije.
5. Autorizacija: isti `Reader` token (bearer, `compare_digest`) za sve četiri adrese; **u `dvr/` ne postoji sloj potpisanih URL-ova** (pretraga: nema `sign`); ako ga gateway ili Clipper Quick uvodi, **potpisani materijal mora da obuhvata punu putanju i ceo query (`include_unlisted`, `playlist_revision`)**, a token izdat za podrazumevanu adresu ne važi za druge (pretpostavka **A6**, test pri integraciji).
6. Keš: revizije `immutable` (privatni keš klijenta), alias i podrazumevana ruta `no-store`/`no-cache`; nema deljenih keševa.

#### 5.10.7 Alternative za vlasnika i Clipper Quick (nije odlučeno)

| ID | Pitanje | Alternative (podrazumevana prva) |
|---|---|---|
| **O-5a** | obim monotonosti ENDLIST-a | **L1:** F2 kod u legacy posle merge-back-a poštuje `playlist_closed` (ovde predloženo) / L2: garancija samo u split-u, legacy zadržava treperenje |
| **O-5b** | vremenska preciznost | **P1:** ms PDT + `KLIPER-UTC-US` komentar / P2: šest decimala u PDT |
| **O-5c** | granica broja revizija | **R:** `R_max=64`, iznad toga rută A / N: bez granice (neograničen rast tabele) / S: umesto tela čuvati samo skup ključeva (rekonstrukcija; ne može da zameni telo bez istorije statusa pa je neprikladna za `GAP`) |
| **O-5d** | model klijenta | **A:** alias + 302 + nepromenljive revizije (ovde) / B: novi dokument pod novim *putem* (nova ruta; **protivno D-F2-8**, zato nije predloženo) / C: klijent prima obaveštenje van HLS-a (npr. `availability`) o novoj reviziji — traži novo polje i odluku o ugovoru |

#### 5.10.8 Merljivi kriterijumi, audio kapija i planirani testovi (F2.3; nijedan nije izvršen nad implementacijom)

1. **Podrazumevana ruta:** zlatno bajt-za-bajt (200/409; sa i bez kasnih parova; legacy i split; pre i posle F2 koda) = 0 razlika.
2. **RFC:** za svaku adresu koja je ikad vraćena: dva čitanja u bilo kom razmaku daju iste bajtove (revizija, 5.10.2); EVENT: svaki novi odgovor ima prethodni kao prefiks (samo dodavanje) i isti `TARGETDURATION`; VOD: nepromenljiv; ENDLIST se ne gubi. Test generiše nizove {kasni par sa nižim/višim `seq`, promena `GAP`, promena epohe, restore, pad, restart} i proverava **0 kršenja** po svakom koraku.
3. **Dostupnost:** 150/150 validnih kadrova kroz reviziju u scenarijima 0+3 i 1+2 (dekodiranjem TS + `map`); 0 validnih kadrova izvan revizije; konflikt/oštećen par nikad kao validan unos.
4. **Premotavanje i IN/OUT:** N ciljeva po segmentu uključujući granice listovan/naknadni i epohe; 0 kadrova odstupanja od Originala; klip za eksport iz Original DVR-a jednak **kadar-za-kadar**; pri promeni revizije klijent zadržava poziciju po UTC.
5. **Vreme:** `|PDT − utc_us| < 1000 µs` za P1 i **tačan** `KLIPER-UTC-US`; 0 pogrešnih kadrova.
6. **Revizije i keš:** `ETag`/304; isti ulaz → isti `rev_id`; prenos revizija kroz merge-back i ponovni split bez promene `rev_id`; granica `R_max` ne sakriva materijal (ruta A).
7. **Autorizacija:** neovlašćen = isti odgovor kao podrazumevana ruta; (A6) opseg potpisa.
8. **Audio identitet (obavezna izvršna kapija, bez nje F2.3 ne počinje):** fixture sa **dve prepoznatljive audio trake** (npr. različiti tonovi/jezici) kroz: promenu epohe, restart, premotavanje, IN/OUT i eksport iz Original DVR-a. Zahtev: **0 zamena**, **0 nestalih traka**, namerna zamena redosleda se **detektuje**, promena rasporeda traka bez diskontinuiteta se **detektuje kao greška**. Contract v2.0 fixture-i **nemaju audio** (`docs/dvr-contract-v2.md:242`), pa **nijedna tvrdnja o audio identitetu ne postoji u ovom dizajnu**. Referentni QA materijal iz **PR #34** se koristi tek **posle njegovog prihvatanja**; do tada kapija ostaje otvorena (A5).
9. **Clipper Quick:** ugovorni testovi sa njihovim fixture-ima (VOD učitavanje, 302, ponovno učitavanje pri novoj reviziji, komentari, `GAP`/`DISCONTINUITY`, seek, IN/OUT) **i** pisano bilateralno prihvatanje (A4).
10. **Opterećenje (predlog, nije izmereno):** proxy-all za 10.000 redova i `R_max` revizija unutar granice koju F2.3 izmeri.

#### 5.10.9 Obavezni scenariji i nevalidan materijal

| Scenario | Podrazumevana ruta (nepromenjena) | `include_unlisted=1` |
|---|---|---|
| **0 listovanih + 3 naknadna** | 409 pre i posle kasnih parova | 302 → revizija sa 3 unosa, VOD + ENDLIST, 0 diskontinuiteta, **150/150** kadrova; svaki redosled dolaska daje najviše 3 revizije (probano: 6 redosleda), svaka nepromenljiva |
| **1 listovan + 2 naknadna** | 200 sa 1 unosom; bajtovi pre i posle identični | 302 → revizija sa 3 unosa (podrazumevana lista je njen podniz), **150/150** |
| 1 + 2 + 1 oštećen | kao gore | oštećeni par → `GAP`, nije predstavljen kao validan; 100 validnih kadrova |
| konflikt (`proxy_conflicts`) | nije u listi | **nikad** u reviziji |

**Nikad validan materijal:** parovi iz `proxy_conflicts`; redovi sa `status ≠ READY` (samo `GAP`); fajlovi bez reda (`.tmp-*`, nekatalogizovani — tek posle `recover` i validacije); redovi sesije sa `identity_conflict` ili siročadi (404 kao danas).

**Izvršeno u ovoj reviziji (prototip tela, nije kod rute):** `f2_include_unlisted_probe.py` (v4 telo) i `f2_hls_revision_probe.py` (v5: nizovi `[0]→[0,2]→[0,1,2]` sa i bez zatvaranja; EVENT = prefiks, VOD = nepromenljiv po revizijama, ETag, PDT ms + µs komentar, 150/150).

## 6. B4 — migracija i oporavak

**Prethodna kontradikcija (v3):** (1) M0a je tražio „nema `LAYOUT`“ i pri `--resume`, pa je odbijao sopstveni marker (izvršen model, negativna kontrola: **26 od 31** dostižnih stanja bi v3 pravilo odbilo); (2) `--abort` je uklanjao `LAYOUT` iako završene rezervne kopije ostaju bez ikakvog trajnog traga → sledeći start vidi nepoznat artefakt (`UNKNOWN`; model: **6** takvih stanja); (3) imena `B`/kopija nisu razlikovala delimičnu od objavljene, a pre-zapisani SHA nije postojao pre izgradnje; (4) nije postojala šema markera po fazi; (5) prostor `WAL ≤ F` nije garantovan: izmereno `DROP` daje WAL 1.062.992 B na izvoru od 1.056.768 B (`reviewer_storage_facts.reproduced.log`, SQLite 3.45.1, strana 4096, `secure_delete=1`).

### 6.1 Kooperativna brava životnog ciklusa

`catalog.lock`: svaki proces pri startu, **pre prve operacije nad katalozima**, uzima `flock(LOCK_SH)` i drži ga celog života; zatim čita marker i odlučuje (6.3). Migrator uzima `flock(LOCK_EX|LOCK_NB)`; ako ne uspe, ne radi ništa. `LOCK_SH` je deljen. Stari binari koji ne poznaju protokol: preduslov migracije je njihovo zaustavljanje i onemogućen ponovni start (`--confirm-stopped`). Lokalna proba semantike (dva `SH` koegzistiraju, `EX` je blokiran dok postoji `SH`, `SH` je blokiran pod `EX`): `evidence/…/f2_capability_probe.log`; **to je dokaz samo za lokalni fajl-sistem, ne za ciljni (A3)**.

### 6.2 Jedan marker `LAYOUT`, klase efekata, šema po fazi

`LAYOUT` je JSON, menja se **samo** atomskom zamenom (`tmp` u istom direktorijumu + `fsync` + `rename` + `fsync` direktorijuma); svaka zamena uvećava `seq`. Ne postoje `LAYOUT.pending`/`MERGE.pending`. **Klase efekata:** (1) izvorni podaci (redovi i mediji oba kataloga, `sessions.bytes`); (2) tehničke promene (`wal_checkpoint`, `-wal/-shm`, privremeni fajlovi sa `layout_id` ili `.f2-probe.*`); (3) markeri (`LAYOUT*`, `catalog_meta`, `proxy_meta`).

**Verzionisana šema** `{marker_schema:1, protocol, layout_id, kind:'split'|'merge', seq, phase, plan_sha256, policy:{Q,P,M,config_epoch}, artifacts, history:[…]}`; obavezna polja po fazi (polje koje fali u fazi → `UNKNOWN`, ne „podrazumevano“):

| `phase` | obavezna `artifacts` polja | značenje faze (svi efekti zaključno sa njom trajni i proveravani) |
|---|---|---|
| M0 | — | priprema (M0b) gotova, `LOCK_EX` držan |
| M1 | `backup_f:{name, sha256_logical}` | rezervna kopija `F` objavljena **i** logički jednaka `F` |
| M2 | + `building:{name, sha256}` | `B` objavljen **i** zapisan SHA fajla |
| M3 | + `verified:{plan_sha256, report_sha256}` | čista provera projekcije prošla |
| M4 | + `proxy:{sha256 = SHA(B)}` | `B` preimenovan u `proxy.sqlite3` |
| M5 | + `catalog_commit:{layout_id}` | COMMIT u `F` **i** checkpoint potvrđeni |
| active | + `activated_us` | tri `layout_id` jednaka |
| G0 | `merge_id`, `policy` | merge pokrenut (`kind='merge'`) |
| G1 | `backup_f`, `backup_p` (ime + `sha256_logical` svake) | **obe** kopije objavljene i zapisane |
| G2 | + `report_sha256`, `ack?` | klasifikacija gotova (G2 `NEEDS_ACK` → ack) |
| G3 | + `merge_commit:{merge_id}` | COMMIT merge-a + checkpoint potvrđeni |
| G4 | + `verify_sha256` | provera partitiona `merge_id` prošla |
| G5 | + `p_merged:{name}` | `proxy.sqlite3` preimenovan u `*.merged-*` |
| (abort) | `abort_intent`, `abort_artifacts` | `abort_intent=1` posle a1; `abort_artifacts` (objavljene kopije i `*.rejected.*`) posle a3 (6.5) |

**Nepromenjeni dokazi koji ostaju posle povlačenja markera:** `LAYOUT.aborted.<id>` (abort migracije), `LAYOUT.merged.<id>` (završen merge), `catalog_meta.history`, `LAYOUT.history` (abort merge-a). **Beli spisak poznatih artefakata** je tačno: `catalog.pre-split.<id>.sqlite3`, `catalog.pre-merge.<id>.sqlite3`, `proxy.pre-merge.<id>.sqlite3`, `proxy.sqlite3.merged-*.<id>` čiji je `<id>` zapisan u nekom od ova četiri dokaza. Svaki drugi artefakat je `UNKNOWN`.

**Trajno aktivna konfiguracija** je isključivo `phase='active'` sa jednakim `layout_id` u `LAYOUT`, `catalog_meta.layout_id` i `proxy_meta.layout_id`. Politika u markeru je informativna i ne poredi se pri redovnom startu (9.7); heševi sadržaja služe samo migratoru pod `LOCK_EX`.

### 6.3 Funkcija `layout_state()` (totalna)

Izlaz je tačno jedno od `LEGACY`, `MIGRATING(phase)`, `ACTIVE`, `ACTIVE_PROXY_MISSING`, `MERGING(phase)`, `UNKNOWN`; svako stanje van tabele 6.5/7.3 je `UNKNOWN` (nijedna uloga ne startuje; izlaz sa opisom; nikad automatsko brisanje ili pravljenje fajla). **Proveren totalitet:** izvršen model `f2_migration_model.py` prolazi sve dostižne kombinacije (marker × `F` × `P` × `B` × kopija) sa prekidom na svakoj granici atomskog efekta i unutar oporavka: **0** stanja `UNKNOWN` bez spoljne smetnje, **0** stanja bez dozvoljenog sledećeg koraka, **0** nesigurnih (podaci uvek u bar jednom autoritativnom fajlu), **0** obrisanih završenih kopija; svih 31 stanja migracije i 15 stanja merge-a konvergira.

### 6.4 Četiri odvojena preduslova i koraci

| Preduslov | Kada | Proverava | **Ne** proverava |
|---|---|---|---|
| **M0a fresh** | nova migracija | 10.7 (politika, rezerva, prihvaćenost, A3 po `st_dev`, prostor 6.7), `LOCK_EX\|LOCK_NB`, **nema** `LAYOUT`, nema stranih artefakata (poznati se tolerišu) | — |
| **resume** | `--resume` | marker validan po 6.2 za svoju `phase`, `layout_id` poznat, `LOCK_EX`, prostor za **preostale** korake (6.7), artefakti koje faza zahteva | **ne** „nema LAYOUT“; ne proverava ponovo A3/politiku osim ako je prostor |
| **abort** | `--abort` | `phase ≤ M3`, `P` ne postoji, `F` je legacy (`catalog_meta.layout` odsutan) | prostor |
| **merge fresh / resume-merge / abort-merge** | 7.3 | slično, nad `phase=active` odnosno `G*` | — |

Neuspeh M0a (fresh) = **0 izmena bilo koje klase**. M0b (priprema) piše klasu 2 i marker: potvrda zaustavljenosti, `wal_checkpoint(TRUNCATE)` (busy ≠ 0 → izlaz), `integrity_check`, `LAYOUT phase=M0`.

**Imenovanje i objava (isti protokol za svaku kopiju i `B`):** artefakat se gradi kao `<ime>.<id>.partial`, `fsync` fajla, **objava** `renameat2(RENAME_NOREPLACE)` u `<ime>.<id>`, `fsync` direktorijuma, **tek tada** logička provera i upis u marker. **Nema unapred zapisanog SHA:** objavljen a nezapisan artefakat se pri oporavku proverava **logički prema svom izvoru** (kopija `F` prema `F`; `B` prema planu M3; backup `P` prema `P`, nikad prema logičkom heš-u `F`), pa se SHA zapisuje; neslaganje → artefakat se, ako je naš (`<id>`), preimenuje u `*.rejected.<id>` (ne briše) i korak se ponavlja.

- **M1:** rezervna kopija `VACUUM INTO` → `…partial` → objava → logički heš (po tabeli, redosled PK, sve kolone) jednak `F` → `phase=M1`.
- **M2:** `B`: ciljna šema, kopiranje redova (`ATTACH` samo ovde), `proxy_accounting` (+ revizije okidačima), `recording_refs` (identitet zamrznut iz `sessions` u M2), `proxy_conflicts.bytes`, **latch iz `F(sid)` ∪ `catalog_meta.playlist_closed`** (5.7), `proxy_meta`; `journal_mode=DELETE` bez `-wal/-shm`; objava; SHA → `phase=M2`.
- **M3 (čista provera):** po tabeli heš PK-redosleda, skup PK-ova, projekcija I-B1.1 (3.3), referentne provere, `integrity_check`, `NEEDS_ACK`; `phase=M3`.
- **M4:** `renameat2(RENAME_NOREPLACE) B → proxy.sqlite3` (jedno ime); `fsync` direktorijuma; `phase=M4`.
- **M5:** jedna Original transakcija: `DROP` šest tabela po izričitoj listi, `sessions.bytes = O`, `proxy_revision_archived` (NULL), `catalog_meta` (`layout='split'`, `layout_id`, `layout_protocol`, `schema_version`, `policy`, `k_boot` = `{x_sessions,x_orphan,c_bytes,l_bytes=0}`, `pre_split_bytes`, `playlist_closed`, `history`); `COMMIT`; **zatim** `wal_checkpoint(TRUNCATE)` i provera praznog `-wal`; tek tada `phase=M5`.
- **M6:** tri `layout_id` jednaka → `phase=active`.

### 6.5 Tabela stanja i oporavka (potpuna; izvedena modelom)

Oznake: `F` legacy / split-WAL (COMMIT trajan, checkpoint neizvršen) / split; kopija `k` ∈ {—, `.partial`, objavljena}; `B` ∈ {—, `.partial`, objavljen}; `P` ∈ {—, postoji}. **Autoritet:** do COMMIT-a M5 jedino `F`; posle: `F` za Original, `P` za Proxy domen; kopija je izvor oporavka. Svaki start svake uloge u redovima 3–12 je **odbijen**.

| # | `phase` | F | P | B | `k` | Stanje | Dozvoljeno | Ishod (jedan) |
|---|---|---|---|---|---|---|---|---|
| 1 | — | legacy | — | — | — | `LEGACY` | legacy rad; M0a fresh | — |
| 1a | — | legacy | — | — | **poznata** (u `LAYOUT.aborted.*`) | `LEGACY` | isto | nova migracija dobija **novi** `<id>`; stara kopija se ne koristi i ne briše |
| 2 | — | bilo | P/B/kopija van belog spiska | | | `UNKNOWN` | izveštaj | 0 izmena |
| 3 | M0 | legacy | — | — | — | `MIGRATING` | resume, abort | kreiraj kopiju (M1) |
| 3a | M0 | legacy | — | — | `.partial` | `MIGRATING` | resume, abort | preimenuj u `*.rejected.<id>` (naše), ponovi M1 |
| 3b | M0 | legacy | — | — | objavljena nezapisana | `MIGRATING` | resume, abort | logička provera prema `F` → zapiši `M1`; neslaganje → `*.rejected`, ponovi |
| 4 | M1 | legacy | — | — | zapisana | `MIGRATING` | resume, abort | gradi `B` |
| 4a | M1 | legacy | — | `.partial` | zapisana | `MIGRATING` | resume, abort | `B.partial` → `*.rejected.<id>`, ponovi M2 |
| 4b | M1 | legacy | — | objavljen nezapisan | zapisana | `MIGRATING` | resume, abort | puna provera M3 prema planu; prošla → zapiši `M2`; inače `*.rejected`, ponovi |
| 5 | M2 | legacy | — | zapisan | zapisana | `MIGRATING` | resume, abort | M3 → `phase=M3` |
| 6 | M3 | legacy | — | zapisan | zapisana | `MIGRATING` | resume, abort | M4 (objava) |
| 7 | M3 | legacy | **P** | — | zapisana | `MIGRATING` | **samo resume** | `SHA(P) = SHA(B)` zapisan → `phase=M4`; nejednak → `UNKNOWN`; **abort odbijen** |
| 8 | M3 | legacy | P **i** B | | | `UNKNOWN` | izveštaj | spoljna smetnja |
| 9 | M4 | legacy | P | — | zapisana | `MIGRATING` | resume | M5 |
| 10 | M4 | **split-WAL** | P | — | zapisana | `MIGRATING` | resume | `catalog_meta.layout_id=layout_id` → checkpoint → provera praznog `-wal` |
| 10a | M4 | split (checkpoint izvršen) | P | — | zapisana | `MIGRATING` | resume | zapiši `M5` |
| 11 | M5 | split | P | — | zapisana | `MIGRATING` | resume | M6 |
| 12 | active | split, `layout_id` jednak | P jednak | — | | `ACTIVE` | redovan rad | — |
| 13 | active | split jednak | **nema P** | | | `ACTIVE_PROXY_MISSING` | R, A rade; W ne pravi prazan P | 10.5 |
| 14 | active | `layout_id` različit/odsutan | bilo | | | `UNKNOWN` | izveštaj | 0 izmena |
| 15 | G0…G5, `LAYOUT.merged.*` | | | | | `MERGING`/`LEGACY` | 7.3 | 7.3 |

Dodatni redovi 10b/10c: pad **unutar** oporavka (checkpoint ili provera) vraća u red 10/10a — oporavak je idempotentan (model: svaki red ima tačno jedan sledeći korak i ponovljen `--resume` ostaje u istom redu).

**`--abort` (višekoračni, restartabilni protokol; v4 je bio jedan skok).** Dozvoljen da **počne** samo kad je `F` legacy, **P ne postoji** i `phase ∈ {M0…M3}`; posle objave P jedini put je `--resume`, posle aktivacije samo `--merge-back`. Koraci (svaki je jedan atomski efekat; pad između bilo koja dva daje stanje iz tabele 6.5a):

| Korak | Efekat | Posle koraka (trajno) |
|---|---|---|
| **a1** | atomska zamena markera: `abort_intent=1` | od sada `--resume` je **odbijen** (`ABORTING`); jedino se nastavlja `--abort` |
| **a2** | `B` (`.partial`, objavljen nezapisan ili zapisan) → `proxy.sqlite3.building.<id>.rejected`; delimična rezervna kopija (`.partial`) → `*.rejected.<id>`; ponavlja se dok nijedan `.partial`/`B` ne postoji | scratch je **preimenovan, ne obrisan** |
| **a3** | atomska zamena markera: `abort_artifacts` = spisak **objavljenih** rezervnih kopija (zapisanih **i** objavljenih-nezapisanih; svaka logički proverena prema `F`; neuspela provera → `*.rejected.<id>`) i `*.rejected.*` | spisak je trajan pre nego što marker nestane |
| **a4** | `LAYOUT → LAYOUT.aborted.<id>` (jedno atomsko preimenovanje, `fsync` direktorijuma) | **dokaz** (bela lista 6.2); sledeći start je `LEGACY` (red 1a) |

**Jedna šema imena:** gradnja `<ime>.<id>.partial` → objava `<ime>.<id>` → odbačeno `<ime>.<id>.rejected`; nema drugih oblika (v4 je mešao `<ime>.<id>.partial` i `*.partial.<id>`). **Objavljena nezapisana kopija u M0** se obrađuje u a3 (logička provera prema `F`, upis u spisak). `abort` nikad ne menja `F` i ne briše završenu kopiju; ponovljen `--abort` iz bilo kog od stanja 6.5a daje isto konačno stanje (idempotentno).

### 6.5a Tabela stanja `ABORTING` (izvedena modelom `f2_migration_model_v5.py`, deo 1)

`ab` = 1 posle a1, 2 posle a3; `bk` kopija, `B` izgradnja: — / `.partial` / objavljen / `.rejected`.

| # | marker | `ab` | `B` | `bk` | `F`/`P` | Stanje | Dozvoljeno | Sledeći korak |
|---|---|---|---|---|---|---|---|---|
| A1 | M0…M3 | 1 | `.partial` ili objavljen | bilo koja | legacy / nema P | `ABORTING` | samo `--abort` | a2: `B → .rejected` |
| A2 | M0…M3 | 1 | — ili `.rejected` | `.partial` | legacy / nema P | `ABORTING` | samo `--abort` | a2: `bk → .rejected` |
| A3 | M0…M3 | 1 | — ili `.rejected` | —, objavljena, `.rejected` | legacy / nema P | `ABORTING` | samo `--abort` | a3: upiši spisak |
| A4 | M0…M3 | 2 | — ili `.rejected` | —, objavljena, `.rejected` | legacy / nema P | `ABORTING` | samo `--abort` | a4: `LAYOUT → LAYOUT.aborted.<id>` |
| A5 | — (`LAYOUT.aborted.<id>` postoji) | — | — ili `.rejected` | —, objavljena (u spisku), `.rejected` | legacy / nema P | `LEGACY` | redovan rad; nova migracija sa novim `<id>` | — |
| A6 | `ab ≥ 1` a `P` postoji ili `F` nije legacy | | | | | `UNKNOWN` | izveštaj | 0 izmena (nedostižno po protokolu; samo spoljna smetnja) |

**Izvršeno:** model (114 stanja migracije sa prekidom na svakoj granici, 57 `ABORTING`) — **0** neobjašnjenih stanja, **0** stanja bez sledećeg koraka, **0** izgubljenih završenih kopija, **`F` nepromenjen u svakom stanju**, svako stanje konvergira u `LEGACY` ili `ACTIVE`; abort je odbijen u 15 stanja sa objavljenim `P`. **Negativne kontrole:** pravilo v4 (B → odbačen pa zaseban korak uklanjanja `LAYOUT`, bez namere i bez dokaza) daje **6** stanja `UNKNOWN` (reprodukcija recenzentovih `('M2',…)`/`('M3',…)`); abort bez trajnog spiska kopija daje **2** stanja `UNKNOWN`.

### 6.6 Trajnost: `SIGKILL` naspram gubitka napajanja

`SIGKILL`/pad procesa: garancije se dokazuju testovima (`failpoint` + pravi `SIGKILL` pre i posle svakog efekta, između efekta i markera i u toku `--resume`). Gubitak napajanja zavisi od `fsync` fajlova i direktorijuma i barijera fajl-sistema; **nije dokazan** i ostaje ograničenje; merenje na radnom serveru nije dozvoljeno. Ne pretpostavlja se atomarnost dve baze.

### 6.7 Prostor (formula iz merenja, ne iz pretpostavke)

Izmereno (`evidence/…/f2_space_probe.log`, SQLite 3.45.1, strana 4096, `secure_delete=1`, stvarna legacy šema): odnos `WAL(M5)/size(F)` = 0,74 / 0,97 / 0,98 / 0,72 za četiri veličine (2.000–60.000 Proxy redova, 50–2.000 sesija); `size(B)/size(F)` ≤ 0,97; `WAL(G3)/size(B)` ≤ 1,18. Nezavisno merenje recenzenta: `WAL(M5)` = 1,006·`size(F)`. **Zato `WAL ≤ size(F)` nije garantovano**; dizajn koristi faktor sigurnosti `φ = 1,25` i fiksnu maržu `μ = 1 MiB`:

- **M1…M5 (pre prve izmene):** slobodno ≥ `size(F)` (kopija) + `size(B)` (≤ `size(F)`) + `φ·size(F) + μ` (WAL M5) + `M` = **`(2+φ)·size(F)` = 3,25·`size(F)` + μ + `M`**.
- **Ponovo pre svakog koraka** sa stvarnim vrednostima: pre M2 `size(F)+size(B_procena)+φ·size(F)+μ+M`; **pre M5** (kad kopija i `B` već postoje): slobodno ≥ `φ·size(F) + μ + M`.
- **Merge-back:** pre G1 `size(F)+size(P)+μ+M` (obe kopije) plus rezerva za G3; **pre G3:** slobodno ≥ `size(P)` (rast `F`) + `φ·size(P)` (WAL) + `μ + M`; ukupno u G0a: **`size(F) + (2+φ)·size(P) + μ + M = size(F) + 3,25·size(P) + μ + M`** (kopije `F` i `P`, rast `F`, WAL).
- `φ` je **izveden iz četiri merenja i jednog nezavisnog**, ne iz dokaza; F2.2 meri na stvarnoj šemi i veličini testnog kataloga, prijavljuje najveći odnos i taj izveštaj je uslov izlaza F2.2. Nedovoljno mesta = bezbedno odbijanje pre efekta; **`ENOSPC` usred koraka** → korak se ponavlja po tabeli 6.5/7.3 posle oslobađanja (test: `ENOSPC` u M1, M2, M5, G1, G3, pa `--resume`).

### 6.8 Kriterijumi i testovi B4

- **Planirani testovi (nad F2 kodom, još ne postoje):** pravi `SIGKILL` za **svaki** red 6.5 i oba prelaza (efekat→marker, marker→sledeći efekat); **ponovno prekinut oporavak** (SIGKILL u toku `--resume`, više puta); `--abort` iz redova 3–6, odbijen iz reda 7; **abort pa uspešan legacy start** (prepoznata kopija, 0 `UNKNOWN`) **pa nova migracija sa novim `<id>`**; `UNKNOWN` redovi (2, 8, 14) → 0 promena stabla pre/posle; start svake uloge u svakom stanju; `ENOSPC` u M1, M2, M5 (izolovani `tmpfs`) + `--resume`; drugi `LOCK_SH` → migrator ne počinje; M0a neuspeh = 0 izmena; fresh vs resume preduslovi (resume ne traži „nema LAYOUT“); poređenje logičkih heševa po tabeli.
- **Izvršeno u ovoj reviziji (dizajn):** `f2_migration_model.py` (31 + 15 stanja, 0 nepokrivenih; negativna kontrola v3) i `f2_space_probe.py` (6.7), `f2_capability_probe.py`; sve su dokazi **dizajna**, ne implementacije.
- **Merljivo:** pokrivenost redova 6.5 = 100%; tačno jedan ishod po stanju; 0 startova nad nepotpunom migracijom; 0 izgubljenih redova/medija; skup PK-ova i heš, ne broj redova.

## 7. B5 — merge-back

**Prethodna kontradikcija (v3):** (1) G5 nije imao zaseban red: posle koraka (1) postoji stanje „`phase=G4`, P pod novim imenom“ koje je tabela tretirala kao nepoznato; (2) pad odmah posle COMMIT-a G3 nije imao dovršetak sa proverom i bez drugog `INSERT`-a; (3) arhivsko pravilo G3 je „vraćalo u `requested`“ i sesije u `failed`/`none`/`archiving` (v3 7.4 nije ograničio na `archived`); (4) `recording_refs` je osvežavao identitet iz Originala, pa zamenjena sesija postaje „ista“; (5) karantin nije sprečavao ponovni uvoz posle ponovnog split-a; (6) G4 je poredio ceo karantin, ne samo trenutni `merge_id`; (7) G1 nije razlikovao stanja svake kopije posebno (pad posle prve objavljene); (8) potvrda kopije `P` zavisila je od logičkog heša `F`; (9) restore nije bio vezan za zamrznuti identitet.

### 7.1 Svojstva

Merge-back **ne gubi** nijedan validan red iz bilo kog kataloga, sabira bajtove tačno jednom (preračunom), može da se prekine u svakom koraku i nastavi, i **nikad ne briše izvor ni završenu kopiju**. Standardni rollback je isključivo merge-back (D-F2-3); destruktivni rollback ne postoji (7.7).

### 7.2 Mapiranje šeme u oba smera

(nepromenjeno u odnosu na v3; tabela u nastavku)

| Tabela | Ključ identiteta | Stabilna polja | Promenljiva polja | Samo split | Smer nazad (legacy) |
|---|---|---|---|---|---|
| `proxy_epochs` | `session_id, epoch` | `fps, original_pts, elapsed_us, frame_step, mux_offset` | `finished, last_sequence, failure` | — | iste kolone |
| `proxy_segments` | `session_id, epoch, seq` | sve osim donjih | `listed, unlisted_reason` | — | iste kolone (uklj. `contract_version`, `original_timeline`) |
| `proxy_conflicts` | `id` | svih 7 | — | **`bytes`** | **7 kolona**, `bytes` se ne prenosi (ostaje u `*.merged-*`; pri sledećem split-u `stat`) |
| `proxy_generations` | `session_id, generation` | `contract_version, original_timeline, start_original_pts, backend, active_backend, device, profile, fps, owner, reserved_us, started_us` | `state, lease_until_us, finished_us, last_sequence, dropped, last_range, exit_code, failure, confirmed_end, end_digest` | — | iste kolone |
| `proxy_losses`, `proxy_drops` | PK | sve | — | — | iste |
| `proxy_accounting`, `recording_refs`, `proxy_meta`, `proxy_playlist_state` | — | — | — | izvedene/tehničke | ne prenose se osim: **skup latch-eva** → `catalog_meta.playlist_closed` (5.7) i **zamrznuti identiteti** → `catalog_meta.identity_frozen` (7.5); ostalo ostaje u `proxy.sqlite3.merged-*` |

Kanonski heš `H_t` po legacy kolonama; `H_bytes` posebno. Umetanje po **izričitoj listi kolona**. `proxy_feed_events` ostaje u Originalu u oba rasporeda.

### 7.3 Koraci, per-fajl stanja kopija i oporavak

Preduslovi: **merge-fresh** (`phase=active`, tri `layout_id` jednaka, `LOCK_EX`, zaustavljeni procesi, prostor 6.7, A3 po `st_dev`), **resume-merge** (marker `G*` validan po 6.2; ne traži „active“), **abort-merge** (`Fm=0` i `P` postoji; vidi niže). **Jedinica klasifikacije je sesija** (sve redove jedne `sid` iz šest tabela razmatra se zajedno).

- **G0:** `phase=G0, kind='merge', merge_id` (iz `active`; `fsync`). Od sada svaki start odbijen.
- **G1 — per-fajl:** za **svaku** od dve kopije (`catalog.pre-merge.<id>.sqlite3` iz `F`, `proxy.pre-merge.<id>.sqlite3` iz `P`) važi isto: nema → kreiraj `.partial` → objavi (`RENAME_NOREPLACE`) → proveri **prema svom izvoru** (`F`-kopija prema `F`, `P`-kopija prema `P`; **nikad** `P`-kopija prema `F`) → zapiši. Oporavak razlikuje četiri stanja **za svaku kopiju zasebno**: nema / `.partial` (→ `*.rejected.<id>`, ponovi) / objavljena nezapisana (provera prema izvoru → zapis) / zapisana; pad posle prve objavljene a pre druge je obuhvaćen (model: svih 3×3 kombinacija `bkF×bkP` u G0 konvergira). `phase=G1` tek kad su **obe** zapisane (jedan atomski upis markera sa obe vrednosti).
- **G2 — klasifikacija i odobrenje (dva različita stanja):** `F` mora biti `layout='split'` bez šest tabela (inače `UNKNOWN`). Za svaku `sid` iz `P`: **(a) uključi** — sesija postoji i zamrznuti identitet jednak je; **(c) konflikt identiteta**; **(d) siroče**. Izlaz je `merge_report.json` sa **digestom izveštaja** `D`. **Neodobren G2** (`needs_ack = postoji (c)` i nema zapisanog `ack_digest = D`) je stanje **`MERGING_NEEDS_ACK`**: dozvoljeno je samo `--ack-conflicts <D>` ili `--abort-merge`; **G3 se ne sme pokrenuti**. **Odobren G2** (`ack_digest == D`, zapisan atomskom zamenom markera) → G3. Ako se `P` ili `F` promene posle izveštaja (spoljna smetnja), `D` se razlikuje: odobrenje nevažeće, ponovo `NEEDS_ACK`. Grupa (d) (siroče) ne traži odobrenje (ide u karantin sa izveštajem), grupa (a) ne traži. Nema automatskog rešavanja.
- **G3 — primena (jedna Original transakcija):** šest tabela po legacy DDL-u; umetanje grupe (a) po izričitim kolonama; (c)/(d) u karantin sa `merge_id`; `sessions.bytes = O + X` za grupe (a); **arhivsko pravilo (7.4)**; `catalog_meta` (`layout='legacy'`, `merge_id`, `playlist_closed`, `identity_frozen`, `history`); `COMMIT`.
  **Pad odmah posle COMMIT-a:** `F` je legacy-merged (`catalog_meta.merge_id = marker.merge_id`, šest tabela postoje), marker je `G2`, `Fm=1` → oporavak **dovršava** `wal_checkpoint(TRUNCATE)` i **proverava** (ne ponavlja `INSERT`; presek `merge_id` je dokaz) → zapisuje `G3`. Pad posle checkpoint-a a pre markera: ista provera → `G3`.
- **G4 — provera (samo particija trenutnog `merge_id`):** (i) po tabeli `H_t(P ∩ grupe a) = H_t(F)` i skup PK digesta; (ii) `count(P_t) = count(F_t restricted) + count(karantin[merge_id])`; (iii) `row_json` karantina `merge_id` jednak izvornim redovima; ranije particije karantina se **ne porede** (ostaju netaknute); (iv) `sessions.bytes = O + X`; (v) F1 tragovi i `end_digest` nepromenjeni; (vi) Original segmenti netaknuti; (vii) `integrity_check`; `phase=G4`.
- **G5 — tri trajna koraka, tri reda tabele:** (1) `proxy.sqlite3 → proxy.sqlite3.merged-<UTC>.<id>` (`RENAME_NOREPLACE`, `fsync` dir.); (2) `phase=G5` (`artifacts.p_merged`); (3) `LAYOUT → LAYOUT.merged.<id>` (završetak). Posle koraka (1) a pre (2): **`phase=G4`, F legacy-merged, P pod novim imenom** (red 16h); posle (2) a pre (3): **`phase=G5`, F legacy-merged, P pod novim imenom** (red 16i); posle (3): `LEGACY`.

**Tabela stanja merge-back-a** (svaki start odbijen u redovima 16a–16j; `Fm`: 0 split, 1 merged-WAL, 2 merged-checkpoint):

| # | `phase` | F | P | Kopije | Dozvoljeno | Ishod (jedan) |
|---|---|---|---|---|---|---|
| 16a | G0 | split | P | bilo koja kombinacija {nema, `.partial`, objavljena-nezapisana} × 2 | resume-merge, abort-merge | postupak G1 po fajlu |
| 16b | G1 | split | P | obe zapisane | resume-merge, abort-merge | G2 |
| 16c | G2 `NEEDS_ACK` (nema `ack_digest = D`) | split | P | obe | **samo** `--ack-conflicts <D>` ili abort-merge | čeka; **`F_commit` zabranjen** |
| 16d | G2 odobren (`ack_digest = D` ili nema grupe (c)) | split bez šest tabela | P | obe | resume-merge, abort-merge | G3 (transakcija atomska: pad = ništa) |
| 16e | G2 | **merged-WAL** (`Fm=1`) | P | obe | resume-merge (**abort odbijen**) | checkpoint + provera → `G3` |
| 16f | G2 | merged-checkpoint (`Fm=2`) | P | obe | resume-merge | provera → `G3` |
| 16g | G3 | merged | P | obe | resume-merge | G4 → `phase=G4` |
| 16h | G4 | merged | P (staro ime) | obe | resume-merge | G5 (1) |
| 16h′ | G4 | merged | **nema P, `*.merged-*.<id>`** | obe | resume-merge | `phase=G5` |
| 16i | G5 | merged | nema P, `*.merged-*` | obe | resume-merge | (3) `LAYOUT → LAYOUT.merged.<id>` |
| 16j | — (`LAYOUT.merged.<id>`) | legacy | nema P | | — | `LEGACY`; ponovljeno = no-op, izlaz 0 |

**`abort-merge` i istorija kopija:** dozvoljen samo dok je `Fm=0` i `P` postoji (redovi 16a–16d). Koraci kao a1–a4 (6.5a): namera (`abort_intent`), `.partial` → `*.rejected.<id>`, **upis svih objavljenih kopija (`catalog.pre-merge.<id>`, `proxy.pre-merge.<id>`) u `LAYOUT.history` zajedno sa `merge_id`**, tek tada marker `phase=active` sa novim `seq`. Istorija **nikad ne odbacuje** kopiju; novi merge dobija novi `merge_id` i **ne troši** ranije kopije. Ponovljeni prekidi (abort, nastavak, novi abort, novi merge) ne gube nijedan prethodno sačuvan validan red: svaki validan red je u `P` do `F_commit`, a posle u `F`; kopije su dodatno sačuvane. **Model (`f2_migration_model_v5.py`, deo 2):** 1.216 stanja (svi početni skupovi redova `{a1,a2,c1,d1}`, kasni upis `l1`, dva ciklusa, 576 `abort-merge` prelaza, 16 stanja `NEEDS_ACK`), **0** `UNKNOWN`, **0** stanja bez koraka, invarijante V (validan red uvek u `P` ili `F`), C (konflikt/siroče nikad u legacy tabelama sesija), A (nikad `F_commit` bez odobrenja), H (svaka završena kopija imenovana), Q (karantin se ne uvozi ponovo) — **0 narušenja**. **Negativne kontrole (svaka detektovana):** merge bez odobrenja (A: 112), istorija odbačena (H: 80 + 80 `UNKNOWN`), gubitak validnog reda u G3 (V: 16), konflikt pripisan sesiji (C: 336), ponovni uvoz karantina (Q: 36).

### 7.4 Prelaz: arhiva i revizije (precizno)

U G3, za svaku grupu (a), jedino pravilo: **ako je `archive_state='archived'` i `proxy_revision_archived = revision` (poslednja revizija `P`) → ostaje `archived`**; ako je `archived` a revizija se razlikuje ili `proxy_revision_archived IS NULL` → `archive_state='requested'` (jedina promena `archive_state`, zapisana u izveštaju). **Stanja `failed`, `none`, `requested`, `archiving` se ne diraju** (v3 ih je mogao ponovo otvoriti bez ključa; `failed` se po K15 ponovo zakazuje samo komandom sa novim ključem). `proxy_revision_archived` ostaje kolona u `F`.

### 7.5 Zamrznut identitet, karantin i ponovni uvoz

- **Zamrzavanje:** `recording_refs(session_id, channel_id, created_us)` se upisuje **pri prvom prijemu** za tu `sid` i **nikad se ne osvežava iz Originala**; osvežavaju se samo `status` i `last_checked_us`. Neslaganje identiteta sa Originalom → `identity_conflict=1` i obustava prijema (`session_not_found`). Pri merge-back-u se zamrznuti identiteti izvoze u `catalog_meta.identity_frozen`, pri ponovnom split-u (M2) vraćaju u `recording_refs` pre klasifikacije.
- **Karantin je trajan blok:** `catalog_quarantine_*` (`source_table, sid, source_pk_json, row_json, merge_id, f_identity_json, p_identity_json, first_seen_us`) ostaje u `F` u svakom rasporedu. **Ponovni split (M2), `reconcile` i `recover` konsultuju karantin po `(sid, identitet)`**: red čiji `(sid, identitet)` je u karantinu se **ne uvozi automatski** ni posle ponovnog split-a (ostaje u karantinu dok operater ne odluči); `reconcile` ga prijavljuje, ne katalogizuje.
- **Restore** za `(sid, epoch, seq)` vezuje se za `sid` + zamrznuti identitet; neslaganje → `session_not_found`.
- Karantin nema brojane bajtove (3.1); fajlovi ostaju na disku.

### 7.6 Zabranjeno

`--discard-after-split` ne postoji; ne postoji komanda koja briše `proxy.sqlite3`, rezervne kopije, `*.rejected.*` ili `*.merged-*`.

### 7.7 Prostor, testovi i kriterijumi B5

- **Prostor:** 6.7 (G1/G3 formule), proverava se u G0a i ponovo pre G1 i G3.
- **Testovi (planirani; dve pune iteracije):** split → upisi na **obe** strane (novi parovi, nova sesija, novi konflikt, **promena identiteta sesije**, siroče) → merge-back → split → merge-back; svaka iteracija proverava skupove PK digesta u oba smera, `U` pre/posle, latch skup, zamrznute identitete, karantin (`merge_id` particije i nepromenjenost ranijih); prekidi oko **svakog** efekta: G1 (svih 4 stanja svake kopije, uključujući pad posle prve objavljene), G3 (pre, usred, **odmah posle COMMIT-a**, posle checkpoint-a pre markera), G5 (1), (2), (3); `abort-merge` pa novi merge; odbijanje prepisivanja `*.merged-*`; nedovoljan prostor; oštećen izvor; `failed` arhiva ostaje `failed`.
- **Izvršeno (dizajn):** `f2_migration_model.py` (15 stanja G), `f2_trigger_probe.py`.
- **Merljivo:** 0 izgubljenih validnih ključeva i sadržaja konflikata; 0 B dupliranja; iste F1 tragove i `end_digest`; ponovljen `--resume-merge` posle bilo koje tačke daje isto stanje; kopije i `*.merged-*` prisutne posle svakog scenarija; 0 ponovnih uvoza iz karantina.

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
| `recording_refs` ≠ Original | osvežavaju se samo `status`/`last_checked_us`; **identitet se ne osvežava** (7.5), neslaganje → `identity_conflict` |
| sesija u karantinu (po `(sid, identitet)`) | ne uvozi se automatski; izveštaj (7.5) |
| `revision ≠ proxy_revision_archived` ili `NULL` | izveštaj; archiver poredi pa ponovo kopira; retention nije podoban (5.4) |
| feed dnevnik `open` posle pada | `unverified: restart` (F1) |


## 9. B6 — kvote, zastareli snimak i prioritet Originala

**Prethodna kontradikcija (v3), svaka reprodukovana nad pravilima v3 (`f2_quota_model.py`, `reviewer_quota_review.reproduced.jsonl`):**
- **T1** je uzimao `S` kao bajtove *trenutno otvorenih* segmenata, a pravilo kraja segmenta je „proveri na ~1 MiB“: segment otvoren na `O=99` sme da naraste za još najviše `cap_g`, pa `Q=100, P=40, K=0, O=99, S=1` daje ukupno **140**, ne 139.
- **T2** (formula) je tvrdio `Z ≤ max(P, Z0) + N_inflight·b_max`; pri zastarelom `K=0`, `P` 40→10, `Z0=40`: `O` do 94, ukupno **135** (v3: 130); sa `K=40` je `89+1+40 = 130`, pa je „strogo manje od 130“ netačno.
- **T3** (rolling restart): `P` 60→10, pa do 70 sa recorder-om prvim: ukupno **150** (striktna desna strana sa tekućom politikom: 101).
- **Tri kanala × 5** istovremeno prođu isti `_open`: `O=89` → ukupno 144.
- **Bootstrap:** `O=75, Q=100, P=40`: poslednji `K=0` (memorija) i bootstrap `K=40` daju različite odluke; v3 `K=P` bi zaustavio Original zbog nedostatka telemetrije (suprotno O-2).
- **Oporavak:** v3 `recover` je granicu vezivao za broj istovremenih prijema u trenutku pada; postojeći kod pri izuzetku posle objave **oslobađa rezervaciju** a objavljeni par ostaje nevidljiv za admission (reprodukovano: 88.679 / 93.794 / 84.820 B objavljeno bez redova, 0 ACK, 0 aktivnih poziva; `recover` kasnije usvaja +267.293 B).

Nezavisni model (negativna kontrola sa pravilima postojećeg koda): **89 narušenja** TG; sa ispravljenim pravilima 6 konfiguracija, ukupno **~6,9 miliona stanja, 0 narušenja** (9.11).

### 9.1 Pojmovi, režimi i konfiguracija

`Q = quota_bytes`, `P = proxy_quota_bytes`, `R = Q − P`, `M = min_free_bytes` (podrazumevano 2 GiB, fizički prag `statvfs`). Izvor `P` je isključivo owner-only JSON `Settings` (D-F2-4); nema REST rute ni Clipper poziva (D-F2-7/8); promena = izmena fajla + restart procesa.

| | **Legacy** (bez `LAYOUT`) | **Split** (`phase=active`) |
|---|---|---|
| kvota | postojeći model ukupne kvote: Proxy odbija kad `Q_o + Q_p + dolazni > 0,95·Q`, Original kad `Q_o + Q_p ≥ Q` (K5) | zasebna granica Proxy-ja `P`, rezerva Originala `R = Q − P` |
| `proxy_quota_bytes` | **ignoriše se** (jedno upozorenje pri startu) | **obavezan i validiran** (9.2) |
| podrazumevana vrednost | da (0,95 Q ukupno); kod se **ne menja** | **ne postoji** |
| F2 garancije | ne važe | važe |

Legacy ostaje podrazumevan; povratak merge-back-om vraća legacy tabelu K5 (test 13).

### 9.2 Validacija politike

`proxy_quota_bytes` je `int` (ne `bool`), `0 ≤ P < Q`; `Q > M`; `R = Q − P ≥ M`; `M ≥ 0`. `P = 0` je logička rezerva; `ENOSPC` ostaje moguć. Nevažeći JSON u split-u: **samo writer uloga odbija start**; recorder i API koriste poslednju potvrđenu politiku (10.2, B7).

### 9.3 Admission Originala (jedna čista funkcija)

`original_admission(O, Q, P_r, M, K, statvfs)`: **dozvoljeno po kvoti ⇔ `O < Q − min(K, P_r)`**; `P_r` je politika recorder procesa, `K` ∈ [0,Q] **proizvoljan**: poslednji validan snimak, bootstrap ili izgubljen; TG važi za **svaku** vrednost `K`. `K = x_sessions + x_orphan + c_bytes + l_bytes` iz snimka (3.1).

**Bootstrap (redom, bez čekanja na Proxy):** (1) memorijska referenca; (2) trajna datoteka `run/<channel>.proxy_snapshot` (piše je **isključivo nit uzorkovanja recordera**, `fsync` datoteke i direktorijuma); (3) `catalog_meta.k_boot`; (4) **`K = 0`** (najpermisivnije; v3 `K = P` je ukinut jer bi zaustavio Original zbog nedostatka telemetrije). Izbor `K=0` je bezbedan jer TG ne zavisi od `K`; starost snimka nikad ne ulazi u odluku (O-2). Gubitak izvora `K` (brisanje datoteke, nečitljiv katalog) povećava samo dozvoljeni prostor do granice iz TG.

**Tačna granica bajtova jednog segmenta — izvedena iz zatečenog koda (`segmenter.py` 186–232, 282–320), ne iz modela.** v4 je tvrdio `cap_g = Q − U_g + Δ` sa `Δ = I + 188`. Stvarni `SessionWriter` (probano nad pravim `_open`, `packet`, `Storage.refusal`, `f2_segment_cap_probe.py`) ne poštuje to: `_open` odmah upisuje `T` bajtova PAT/PMT (**376 B** za fixture; više uz dodatne trake) i **ne uračunava ih u `unchecked`**; `unchecked` se **ne resetuje pri otvaranju** (prenosi se iz prethodnog segmenta); provera `refusal(used + segment.bytes)` radi tek kad `unchecked ≥ I`, **posle** upisa paketa. Reprodukovano: `O=18.800.000, Q=18.800.001`: pre prve provere fajl ima **1.048.852 B**, v4 cap je 1.048.765 → **prekoračenje 87 B** (tačno kao u izveštaju recenzenta).

Oznake: `I = SPACE_CHECK_BYTES = 1.048.576`; `C = 188·⌈I/188⌉ = 1.048.664` (najviše bajtova između dve provere, jer se proverava tek kad `unchecked ≥ I`); `T = len(program.tables())` pri otvaranju (meri se i beleži; fixture 376 B); `U_g = used_bytes()` pri otvaranju; `Q_g` politika recordera. **Ispravljena granica:**

> **`cap'_g = C + max(T, Q_g − U_g − 1)`**

*Zašto:* prva provera se desi tek posle `T + (≤ C)` bajtova (`T` je upisan bez provere, `unchecked` počinje od `u0 ≥ 0`, pa je prvi korak do provere ≤ `C`); svaka sledeća provera dolazi ≤ `C` posle prethodne, a prethodna koja je prošla ima `U_g + w < Q_g − min(K,P)`, dakle `w ≤ Q_g − U_g − 1`; zato najviše bajtova bilo kog segmenta u trenutku odbijanja ili zatvaranja je `< C + max(T, Q_g − U_g − 1)`. Dobrovoljno zatvaranje na ključnom kadru ne dodaje bajtove. **Empirijska potvrda (nije dokaz za sve ulaze):** recenzentov slučaj (korigovan cap: 0 prekoračenja) + 400 nasumičnih pokretanja pravog koda sa `U ∈ {0…2·10⁶}`, slackom `Q−U ∈ {1…2,5·10⁶}`, prenosom `u0 ∈ [0, I)` i `T` do 7 paketa: v4 formula narušena u 1 slučaju (do +466 B), ispravljena u 0 (rezerva ≥ 376 B).

**Šta je još fizički upisano, a nije u `O`** (granice zasebno, bez obećanja nad zbirom):
- **Napušteni (orphan) segmenti `Fo`.** Pri odbijanju segment se **ne briše**: `_fail → _set_aside_leftovers` preimenuje `.seg_*.partial` u `orphan<n>_…` i **ostavlja ga zauvek**; nije u `sessions.bytes`, pa ga ni `used_bytes()` ni `original_admission` ne vide (probano: 3 ciklusa → 3 orphan fajla, 3.147.120 B, 0 u `used_bytes`). Svaki ≤ `cap'_g`. Kad je `U ≈ Q`, `_open` proverava samo `used`, pa se posle `RETRY_AFTER_ERROR_US = 1 s` i sledećeg ključnog kadra ciklus ponavlja: **`Fo` raste po jedan `cap'_g` po kanalu i ciklusu**. To je **zatečeni nedostatak** (važi i u legacy-u); dizajn ne tvrdi nikakvu granicu `Fo` osim fizičkog pragu `M` (9.10) i izvedene **brzine** rasta (≤ `cap'_g` po `max(1 s, interval ključnih kadrova)` po kanalu — izvedeno iz konstante u kodu, ne iz merenja). Odluka vlasnika **O-6** (9.10): prihvatiti kao fizički rizik ograničen sa `M` / brojati orphan fajlove u `used` / brisati ih posle karantina.
- **Feed dnevnik F1 (`_tap`), `.tmp-*` Proxy fajlovi, WAL:** fizički, nisu u logičkim kvotama; pokriva ih `M`.
- **Kontejnerski overhead:** TS segment je goli niz paketa od 188 B plus `T`; nema dodatnog kontejnera ni paddinga; bafer 64 KiB ne menja gornju granicu (fizički upis ≤ logički upisano).

### 9.4 Admission Proxy-ja i obaveze (`L`)

Proxy writer drži procesnu bravu `admission` i `proxy.writer.lock` (5.1). `Z = X_s + X_o + C + L` (3.1), svaki bajt tačno jednom. Pod bravom, atomski: (1) čita `Z`; (2) kratko RO čitanje `O` (**committed**); (3) odbija ako **`Z + b > P_w` ili `O + Z + b > Q_w`** ili `statvfs` ispod `M`; (4) dodaje `b` u `L`. Za primer `X=90, C=8, P=100, b=4`: `Z = 98`, `98 + 4 > 100` ⇒ odbijanje.

**Knjiga obaveza (obligation ledger).** `L` = rezervacije + objavljeni a neusklađeni parovi. Pravila (svako je test):
1. **Obaveza se oslobađa samo na trajnom ishodu:** (i) Proxy COMMIT para (prenos `L → X` u istoj transakciji i istom kritičnom odeljku admission brave) ili (ii) trajno odbijanje pre objave (fajlovi uklonjeni). **Izuzetak posle objave** (npr. `OperationalError` u `_commit` kad je par već objavljen) **ne oslobađa** obavezu: ostaje u `L`, `reconcile_required=true`, **admission je zatvoren** (`storage_unavailable`) dok `recover(sid)` ne katalogizuje par (`L → X`) ili ne dokaže da je nevažeći. (Zatečeni kod ovde greši: reprodukovano.)
2. **Pad writer-a:** obaveze u memoriji nestaju, objavljeni parovi ostaju; writer startuje u stanju **`recovering`**: `proxy.writer.lock`, `recover()` nad svim sesijama (katalogizuje validne parove: `X += pub`, **bez** provere `P`, jer to nije novi prijem), preračun iz redova, objava snimka; **dok se ne završi, svaki prijem se odbija**. Granica **ne zavisi od broja prijema u trenutku pada**, nego od činjenice da je svaki objavljeni par prošao admission (`Z + b ≤ P_w`) i da `recover` samo pomera `L → X` (Z se ne povećava).
3. **Restore:** pozitivno `Δ` (3.6) prolazi admission kao prijem; negativno smanjuje `X`.
4. Konflikti, retry, `recover` i duplicate restore prolaze kroz isti obračun; fizički se ne računaju `.tmp-*`, WAL, F1 dnevnici (pokriva ih `M`).

### 9.5 Promena konfiguracije i nasleđeni višak (potvrđeno O-3)

**Nasleđeni višak** `E = max(0, Z0 − P_w)`. Dok je `Z + b > P_w`, Proxy ne prima ništa (`quota_exceeded`); postojeći snimci se **ne brišu**. Original odmah (posle restarta recordera) koristi novu rezervu `R' = Q − P'`. **Postupak promene politike:** administrator restartuje procese po „strani koja gubi“ — **smanjenje `P`: prvo Proxy writer, zatim recorderi; povećanje `P`: prvo recorderi, zatim Proxy writer**. Writer drži **jednu** politiku po životu procesa; pri startu, pod `admission` bravom, **pre prvog prijema**: validira (9.2), preračuna `Z` iz redova, upiše `config_epoch`/politiku u `proxy_meta`, objavi snimak, tek tada otvara prijem. `config_epoch` je dijagnostika; recorder pri nepodudaranju samo loguje i koristi svoju politiku. U prozoru mešovitih politika važi TG.

### 9.6 Teorema TG v5 (granica ukupne logičke i otvorene upotrebe) — ispravka T1, T2, T3 i granice segmenta

**Oznake.** `O` = committed Original bajtovi. Otvoreni segment `g` ima `w_g` upisanih bajtova i granicu **`cap'_g = C + max(T, Q_g − U_g − 1)`** (9.3; ne nameće se modelu, **proverava** se). Za odobrenje otvaranja `a`: `K_a`, `P_a`, `Q_a`; **`B_a = Σ cap'_g` po svim segmentima otvorenim u trenutku `a`, uključujući novi** (kanali ne vide tuđe otvorene bajtove). Proxy: `Z = X + C_k + L` (X_s, X_o u `X`; `C_k` konflikti; 3.1); `Zcap = max(Z0_početno, max P_w)` po svim politikama **writer-a** u sili. `Fo` = bajtovi napuštenih segmenata (9.3). Pravila: (a) Original odobrava ⇔ `O < Q − min(K,P_r)`, `K` proizvoljan; (b) Proxy admission 9.4; (c) obaveza se oslobađa samo po 9.4/1; (d) `recovering` blokira prijem.

> **TG-a.** U svakom trenutku: `O + Σ w_g + Z ≤ max( O_0 + B_0 , max po odobrenjima a od ( Q_a − min(K_a,P_a) − 1 + B_a ) ) + Zcap`.
> **TG-b.** Svaki otvoreni segment ima `w_g ≤ cap'_g`, i svaki napušteni segment pri nastanku ima `w ≤ cap'_g`.
> **Fizički zbir** = TG-a zbir + `Fo` + (F1 dnevnik, `.tmp-*`, WAL). **`Fo` nije ograničen TG-om.**

*Skica dokaza TG-a/b.* (i) `Z ≤ Zcap` kao u v4 (admission, `L → X`, pad ne smanjuje obavezu). (ii) TG-b: izvedeno iz koda u 9.3 (prva provera posle `≤ T + C`, svaka sledeća posle `≤ C`; prošla provera daje `w ≤ Q_g − U_g − 1`). (iii) Za poslednje odobrenje `a`: `O ≤ Q_a − min(K_a,P_a) − 1`; otvoreni segmenti dodaju najviše `Σ cap'_g = B_a`; zatvaranje samo prenosi `w → O`; neuspeh prenosi `w → Fo` (izlazi iz TG-a); retention smanjuje. **Dokaz je skica; ne zamenjuje model ni test.**

**Specijalizacije (jedinični model `C=1, T=0`; numerički potvrđeno):** T1 `Q=100,P=40,K=0,O=99` → najgori **140** (TG 141; v3: 139 narušeno); T2 stale `P` 40→10, `Z0=40`, `K=0` → **135** ≤ TG 140 (v3: 130 narušeno); T3 recorder prvi, `P` 60→10 → **150** = TG 150; oporavak: `Z = 12` samo pod `P ≥ 12` pre smanjenja (**pod stalnim `P=4` tri para ne mogu nastati ispravnim prijemom — to je nasleđeni višak ili narušeno pravilo; v4 primer je bio pogrešno postavljen**). **Realne vrednosti:** `C = 1.048.664 B`, `T = 376 B` → `cap'_g ≤ 1.049.040 + (Q_g − U_g − 1)` kad je `Q−U ≥ 376`; granica po kanalu ≈ 1 MiB iznad praga.

**Uslovi primenljivosti i pretpostavke (izričito):** (c1) jedan Proxy writer; (c2) admission čita svež committed `O`; (c3) `M`/`statvfs` nezavisno; (c4) mehanika provere kao u `c668e22` (`SPACE_CHECK_BYTES`, `unchecked` ne resetuje pri otvaranju, provera posle upisa, tabele pri otvaranju) — **svaka promena segmentera zahteva ponovno izvođenje `cap'`**; (c5) `Z` raste samo prijemom/restore-om; (c6) retention samo smanjuje; (c7) obaveze po 9.4/1; (c8) `T` se meri pri otvaranju i ne prelazi najveću izmerenu vrednost (7 paketa u probi). **Granice dokaza:** modeli pokrivaju male parametre (`Q ≤ 7`, 1–3 kanala, `T ≤ 4`, `p ≤ 3`, `I ≤ 4`) i **ne dokazuju** stanja koja ne pokrivaju; stvarne `I`, `p=188`, `T`, broj kanala i vrednosti kvote dolaze iz koda i probe, ne iz modela. `S_o`, brzina prijema `ρ_p`, `M` se mere (F2.4) i objavljuju; **izmereni maksimum nije tvrda granica**; nikakva vremenska granica ukupne upotrebe se ne tvrdi.

### 9.7 Redovan start i politika

`config_epoch` nije uslov redovnog starta (6.2); proveravaju se samo 9.2 (writer) i `layout_id`.

### 9.8 Prioritet Originala i nezavisnost

Original (a) ima `R` uvek dostupno po kvoti, (b) ne čeka nijednu Proxy bravu ni proces, (c) radi i kad `proxy.sqlite3` ne postoji ili je nečitljiv, (d) pri `O ≥ Q − min(K,P)` odbija samo **otvaranje novog segmenta** po postojećoj semantici. Original se sme zaustaviti jedino zbog **sopstvene** kvote ili **fizičkih** razloga (9.10). Zajednička brava ne postoji.

### 9.9 Razlikovanje uzroka, testovi i kriterijumi

| Uzrok | Kod (K12) | Efekat |
|---|---|---|
| logička kvota | `quota_exceeded` | Proxy odbija; Original po 9.3 |
| greška skladišta, `recovering`, `reconcile_required`, neusklađen start politike | prolazna greška → `storage_unavailable` do roka | bez lažnog ACK; Original nezavisan |
| `statvfs` < `M` | `low_disk_space` | obe strane po svojoj odluci |
| stvarni `ENOSPC` | izuzetak → `PERSIST_FAILED`/`OVERFLOW` (F1) / `storage_unavailable` | nastavak Originala se **ne** obećava |

Novi kodovi se ne uvode. **Planirani testovi (1–21), ispravljeni:** (1) validacija 9.2; (2) legacy zlatna tabela K5 (ispod/na/iznad `0,95·Q` i `Q`, nizak prostor, zadat `P`); (3) paralelni prijem različitih `sid` (`P=100, Z=90`, dva po 8: tačno jedan); (4) `X=90, C=8, P=100, b=4` odbijeno; (5) rezervacija pa pad → posle `recovering` `Z` tačno, 0 prijema u `recovering`, validan objavljen par sačuvan; **(5a) izuzetak posle objave ne oslobađa obavezu, admission zatvoren do `recover`** (3 injektovana `OperationalError`); (6) snimak: svež/zastareo/nedostaje/pokvaren/`revision` unazad/`epoch`/budući `written_us`/neslaganje `config_epoch`/**sve kategorije** (3.1); (7) **protivprimer T1 — ispravljen:** `Q=100,P=40,K=0,O=99,S=1` → ukupno 140, **dostignuto i ne premašeno**, `record()` nije odbijen zbog starosti (**test 7 u v3 je tvrdio 139**); (8) **T2 ispravljen:** `P` 40→10, `Z0=40`, `K=0` i `K=40` → 135 i 130 ≤ TG, 0 novih prijema; (9) `…/recording/start`, recorder i `/storage` isti odgovor za isti ulaz; (10) legacy zlatna tabela pre/posle isporuke; (11) negativni preduslovi aktivacije (10.7); (12) split bez validnog `P` → writer fail closed, **R/A nastavljaju sa poslednjom potvrđenom politikom**; (13) merge-back vraća K5; (14) promena politike redosledom 9.5 u oba smera, 0 prijema pod dve politike, ukupno ≤ TG; (15) bootstrap: restart recordera sa `O > R` ne odbija `_open`; (16) razlikovanje uzroka + `ENOSPC` na `tmpfs` posebno za Original i Proxy; (17) iscrpan model 9.11 (v5) + poređenje implementacije: maksimalna viđena upotreba ≤ TG iz istih ulaza **i** `w_g ≤ cap'_g` za svaki segment uz PAT/PMT pri otvaranju, prenos `unchecked`, višepaketne tabele i neuspele upise (**test koji vraća 87 B mora padati na v4 formuli**); (18) **T1 sa tri kanala istovremeno kroz `_open`** (`ΣB_a`); (19) **oporavak posle više uzastopnih padova** (granica ne zavisi od broja prijema u letu; primer `Z=12` samo pod `P ≥ 12` pre smanjenja); (20) **otvoreni segmenti pri promeni `P` i restartu recordera/writer-a** (9.3, `cap'_g`); **(20a) napušteni segmenti**: ponovljeni ciklus otvaranje/odbijanje uz `U ≈ Q` — `Fo` izmeren i prijavljen (O-6), `used` neizmenjen; (21) **grep zabranjenih tvrdnji** o vremenskoj granici u dokumentaciji i testovima.

**Merljivo:** 0 odbijanja `record()` isključivo zbog starosti; 0 novih prekoračenja `P` pri N paralelnih prijema; 0 izgubljenih validnih parova; isti rezultat za iste ulaze na tri potrošača; 0 lažnih ACK; `S_o`, `ρ_p`, `M` objavljeni kao merenja, ne granice.

### 9.10 Fizička zaštita diska i `ENOSPC` (eksplicitno)

1. **`R`, `Q`, `P` su meke logičke granice, ne garancija fizičkog prostora.** Nijedna tvrdnja ne garantuje da će `R` bajtova zaista biti slobodno.
2. Fizički prag `M` preko `statvfs`: ispod `M` obe strane odbijaju nove medije (`low_disk_space`) po **svojoj** odluci, nezavisno od `K`, `P` i starosti.
3. **Stvarni `ENOSPC`:** Original → postojeće F1 stanje `PERSIST_FAILED`/`OVERFLOW`, bez lažnog `complete`; Proxy → `storage_unavailable` bez ACK-a i bez delimično objavljenog para. **Nastavak snimanja Originala se ne obećava** bez fizičkog prostora.
4. Zajednički disk: Proxy `ENOSPC` može da zaustavi Original samo fizički; `M` mora biti ≥ očekivanog vrha Proxy upisa između dva `statvfs` čitanja (F2.4 prijavljuje izmereno; **merenje nije tvrda granica**).
5. Rezervisani fizički prostor za Original zahteva zaseban fajl-sistem/kvotu OS-a: van opsega F2.
6. **Napušteni segmenti (`Fo`, 9.3) — odluka O-6, nije doneta.** Zatečeno ponašanje (legacy i split): odbijeni segment ostaje kao `orphan<n>_…` van `used_bytes`; pri `U ≈ Q` ciklus se ponavlja svake sekunde po kanalu. **O-6a (podrazumevano, bez izmene koda):** prihvatiti kao fizički rizik ograničen sa `M`, uz izmerenu brzinu i alarm. **O-6b:** `used_bytes` uključuje orphan fajlove (menja semantiku kvote i Original kod). **O-6c:** orphan se briše posle isteka karantina. F2 ne menja `segmenter.py`; izbor O-6b/c zahteva novu odluku i novu reviziju granice (9.6).

### 9.11 Nezavisna provera granica (izvršena; model v5 sa stvarnom mehanikom upisa)

Dva dokaza različite prirode: (1) **stvarni izvršni kod** — `f2_segment_cap_probe.py` (9.3: pravi `SessionWriter._open/packet` i `Storage.refusal`; reprodukcija 87 B, ispravljena granica, orphan fajlovi); (2) **diskretni model v5** `f2_quota_model_v5.py` (bez uvoza `dvr/`) koji **ne nameće** granicu segmenta, nego piše paket po paket kao kod: `T` bajtova pri otvaranju van `unchecked`, `unchecked` se prenosi između segmenata, provera posle upisa sa protivničkim `K`, odbijen segment postaje orphan, dobrovoljno zatvaranje u bilo kom trenutku, uz sve iz v4 (obaveze `L`, `recovering`, pad writer-a, promena `(Q,P)`, restart recordera, nasleđeno `X0`). Proverava se u **svakom** stanju TG-a, TG-b (svaki otvoreni `w ≤ cap'_g`) i granica pri nastanku svakog orphan-a.

| Konfiguracija (`p` paket, `I` interval provere, `T` tabele, `C=p⌈I/p⌉`) | Stanja | TG-a | TG-b | Orphan |
|---|---|---|---|---|
| Q6 P2 n2 p2 I3 T2 (C=4) | 336.144 | 0 | 0 | 0 |
| Q7 P2 n1 p3 I4 T3 (C=6) | 5.392 | 0 | 0 | 0 |
| Q6 P2 n3 p2 I2 T2 (C=2) | 621.264 | 0 | 0 | 0 |
| Q6 P2 n2 T4 long tables. carry u0 | 679.600 | 0 | 0 | 0 |
| P2<->P1 n2 inherited X0=2 | 4.381.668 | 0 | 0 | 0 |
| Q6P2<->Q5P1 n2 X0=2 | 3.882.276 | 0 | 0 | 0 |

**Negativne kontrole (svaka MORA da padne; padaju):** (1) cap iz v4 (`Q−U+I+p`): **25.080** orphan-a premašuje granicu (v4 formula narušena); (2) cap bez početnih tabela: **2.280** otvorenih segmenata i **69.960** orphan-a premašuje; (3) obaveza oslobođena pri izuzetku posle objave (zatečen kod): **189** narušenja TG-a. Stari model v4 (`f2_quota_model.py`, granica nametnuta uslovom `w < cap`) je ostavljen radi poređenja, ali **više nije dokaz**: nije obuhvatao upis tabela pri otvaranju ni prenos `unchecked`.

**Šta ovi dokazi NE pokrivaju:** parametre izvan malih vrednosti (vidi 9.6, granice dokaza); stvarni `ENOSPC` i ponašanje fajl-sistema; `Fo` (nije ograničen); više od jednog writer-a; izmenjen segmenter; saobraćaj F1 dnevnika. Model je dokaz o **pravilima koja implementira**, kod je dokaz o **zatečenoj mehanici**; veza između njih je izvedena granica `cap'_g` koju proba potvrđuje na pravom kodu.

## 10. B7 — start, restart i fazne kapije

**Prethodna kontradikcija (v3):** (1) restart recordera kad `proxy.sqlite3` postoji a nečitljiv: v3 je tražio proveru `proxy_meta.layout_id`, što recorder ne sme da čita; (2) nevažeći JSON politike je obarao sve uloge; (3) arhivar bez `P` nije znao da li Proxy podaci postoje (lažno kompletna arhiva); (4) A1 je bila preduslov F2.1 iako je dokaz tek izlaz F2.1; A2 je pokrivao i pristup operatera, što je zasebna pretpostavka; (5) testovi 1–21 nisu bili preslikani na faze, a §10.6 i §10.7 su se razlikovali; (6) zastavica `layout_split_enabled` je mešala isporuku, prihvatanje i dozvolu migracije.

### 10.1 API: tačno postojeće ponašanje

`original_media = {availability, reason}` zavisi samo od broja Original segmenata; `proxy_media = {availability}` zavisi od `proxy_playlist()`. **Redosled prioriteta URL-a ostaje** (`api.py` 130–135): (1) lokalni Proxy redovi → lokalni HLS; (2) inače spoljni `session.proxy_dvr_url`; (3) inače `none`. Ništa novo se ne uvodi. **Zlatni ugovor (I-B7.1):** za isto ulazno stanje podataka polja `original_media`, `proxy_media`, `proxy_dvr_url`, `original_dvr_url`, `size_bytes`, `segment_count`, `archive`, `proxy_loss_evidence` imaju iste ključeve, tipove i vrednosti pre i posle split-a. **Matrica ulaza (test, svaka kombinacija):** Proxy {zdrav sa redovima, zdrav bez redova, nedostupan, zatvorena lista bez ijednog listovanog reda} × spoljni URL {postoji, ne postoji} × Original segmenti {ima, nema}; očekivana vrednost je funkcija ulaza (10.3), ne „ista kao zdravo“.

### 10.2 Dve grupe uslova i uloge pri restartu

| Grupa | Kada | Šta |
|---|---|---|
| **M0a fresh / resume / abort** (6.4) | migracija | po 6.4/10.7 |
| **Redovan start uloge** (10.5) | svaki start u `ACTIVE`/`ACTIVE_PROXY_MISSING` | samo uslovi te uloge |

**Recorder (R) — samo lokalni dokaz:** `LOCK_SH`, `layout_state()` iz `LAYOUT` i `catalog_meta.layout_id == LAYOUT.layout_id` (oba u Originalu). **R nikad ne čita `proxy.sqlite3` ni `proxy_meta`**; restart R sa nečitljivim ili postojećim P prolazi isto kao sa zdravim P. **Poređenje `proxy_meta.layout_id` radi samo W:** neslaganje → stanje `proxy_layout_mismatch`: W odbija start, R i A nisu pogođeni.

**Politika (JSON):** R i A koriste poslednju **potvrđenu** politiku: pri svakom uspešnom čitanju validnog JSON-a R upisuje (`fsync`) `run/<channel>.policy`; pri nevažećem JSON-u koristi tu datoteku, a ako ne postoji — `catalog_meta.policy` (upisan pri aktivaciji, uvek postoji u split-u). **Nema podrazumevanog `P`.** Samo **W** odbija start pri nevažećem JSON-u. Posledica: nevažeći JSON ne zaustavlja snimanje.

**„Restart API“:** u početnom izdanju API proces sadrži ulogu W (5.1), pa je **restart API ≡ restart A+W**. Restart samo A postoji samo ako se procesi razdvoje (novo odobrenje).

### 10.3 Degradirani režimi

| Ulaz | `proxy_media` |
|---|---|
| zdrav Proxy, ima redova | `available` |
| zdrav, nema redova, nema spoljnog URL-a | `none` |
| spoljni URL postavljen (bez obzira na Proxy) | `available` iz spoljnog URL-a (lokalni redovi imaju prednost ako postoje) |
| Proxy nedostupan, bez spoljnog URL-a | `none` (razlog samo u dnevniku) |
| lokalna lista zatvorena bez listovanih redova | HLS 409 `no_segment_available` (postojeće, 5.9) |

Nijedna Original ruta ne vraća grešku zbog Proxy-ja.

### 10.4 Read-only putevi i DDL

Tri putanje: (1) `ProxyStore.open_readonly` (`mode=ro`, `query_only=1`, bez DDL/DML; ishod `Unavailable` ili prazan); (2) `ProxyStore.open_writer(layout_proof)` samo W posle `layout_state()=ACTIVE` i `proxy.writer.lock`; jedina sa DDL-om; `mode=rw` bez `create`; (3) maintenance. `create_app` nikad ne zove `open_writer`.

### 10.5 Tabela ishoda po stanju i ulozi

**R** recorder, **A** API Original rute, **W** Proxy writer, **V** archiver, **T** alati.

| Stanje / situacija | R | A | W | V | T |
|---|---|---|---|---|---|
| `LEGACY` | ✔ | ✔ | ✔ (legacy) | ✔ | M0a fresh |
| `MIGRATING` / `MERGING` | ✘ | ✘ | ✘ | ✘ | samo resume/abort (6.5, 7.3) |
| `ACTIVE` | ✔ | ✔ | ✔ | ✔ | `--merge-back` |
| restart samo R (jedan kanal) | ✔ po 9.3 + bootstrap; samo lokalni dokaz | ✔ | ✔ | ✔ | — |
| restart A+W (API) | ✔ | start: `LOCK_SH`, `layout_state`, RO provera; bez checkpoint-a/`integrity_check`; neprazan WAL dozvoljen | `recovering` (9.4), prijemi → `storage_unavailable` | ✔ | — |
| restart samo V | ✔ | ✔ | ✔ | ✔ | — |
| **P postoji ali nečitljiv** (R se restartuje) | ✔ (ne čita P) | ✔ (10.3) | prijemi → prolazna greška → `storage_unavailable` | `failed` (niže) | — |
| **`proxy_layout_mismatch`** | ✔ | ✔ | ✘ ne startuje | `failed` za sesije sa Proxy-jem | izveštaj |
| `ACTIVE_PROXY_MISSING` | ✔ | ✔ (10.3) | ✘ ne pravi prazan P | `failed`: `archive_copy_failed`, razlog `proxy_unavailable` | izveštaj; oporavak ručan iz kopije |
| nevažeća politika u JSON-u | ✔ poslednja potvrđena | ✔ | ✘ ne startuje | ✔ | — |
| promena politike (9.5) | restart sa novim JSON-om | ✔ | restart, preračun pre prvog prijema | ✔ | — |
| `UNKNOWN` | ✘ | ✘ | ✘ | ✘ | izveštaj, 0 izmena |

**Arhiver bez P:** ne može da zna da li Proxy podaci postoje; **svaka sesija koja bi se arhivirala dobija `archive_state='failed'`, `archive_error='archive_copy_failed'`** (postojeći kod; razlog `proxy_unavailable` samo u dnevniku/operaciji) **dok se P ne vrati** (ručno iz kopije). Nikad se ne piše lažno kompletna arhiva. Original snimak nije pogođen. Posle povratka P: komanda sa **novim** ključem (K15) ponovo zakazuje.

### 10.6 Fazne kapije

**Runtime gate — tri nezavisna uslova** za prvi split u nekom okruženju: (1) **isporučena sposobnost** (build sadrži F2.2 alat; zastavica `layout_split_enabled` je samo oznaka isporuke: **ne** dokaz prihvatanja i **ne** dozvola migracije); (2) **dokaz prihvatanja:** `accepted_f2_ref` ove build oznake navedena u `docs/adapter1-f2-acceptance.md` koji se isporučuje sa build-om (zapisuje ljudska odluka); (3) **eksplicitna dozvola po okruženju:** `--execute` i `layout_split_enabled=true` u konfiguraciji tog okruženja. Bez sva tri: `split_catalog` je `--dry-run` (samo M0a). `layout_split_enabled` nikad nije podrazumevano uključena i postoji tek od F2.5; negativne kapije (11) i (12) se testiraju pre uvođenja zastavice. Binarni koji ne poznaje `layout_protocol` odbija start pri `LAYOUT`.

| Podfaza | Ulaz | Izlaz (merljivo) | Testovi 9.9 (odgovorna faza) |
|---|---|---|---|
| **F2.1** šema, `ProxyStore` na posebnom fajlu | nezavisan GO dizajna | autorizatori (0 upisa preko granice fajla), `proxy.writer.lock` + **dvoprocesni negativni test A1**, latch (5.7) i trka, okidači revizije (5.4), ACK posle TS+map+commit-a, legacy bajt-za-bajt isti; 271 DVR + Contract v2.0/PTS/UTC/`end_digest` | (2), (10) |
| **F2.2** migracija i merge-back | F2.1 prihvaćen; A3 po `st_dev` (M0a) | matrica 6.5 i 7.3, dva ciklusa, `ENOSPC`, abort pa legacy, nijedno uklanjanje iz živog Originala; `LAYOUT` zatvoren | (11), (13) |
| **F2.3** API/archiver | F2.2 prihvaćen; **A2**, **A4** (bilateralno prihvatanje 5.10), **A5** (izvršna audio kapija 5.10.8/8, QA materijal PR #34 tek posle njegovog prihvatanja) i **A6** potvrđeni; opcija A ostaje rezerva | tabela 10.5, route diff = 0, zlatni odgovori 10.1/10.3, matrica 5.8, trke arhive, projekcije | — |
| **F2.4** kvote | F2.3 prihvaćen | `quota_model` nad implementacijom, `S_o`/`ρ_p`/`M` mereni | (1)–(10), (12), (14)–(21) |
| **F2.5** reconciliation i izolacija | F2.4 prihvaćen | odeljak 8; 4.6; 271 DVR, 102 F1 crash probe, memorija F1 ≤ 131.072 B; sva tri CI posla na istom SHA; tek tada `layout_split_enabled` | ponovo (11), (12) pre zastavice |

Svaka podfaza je zaseban draft PR; nijedna se ne aktivira bez nezavisnog prihvatanja prethodne. **A1 nije preduslov F2.1:** dokazuje se na izlazu F2.1 negativnim testom sa dva procesa.

### 10.7 Jednokratni M0a preduslovi (fresh) i pretpostavke

Proveravaju se samo u M0a fresh (pri `--resume` samo ono iz 6.4). Neispunjen uslov → nenulti izlaz sa imenom uslova, 0 izmena. (1) Politika validna (9.2); (2) rezerva `R ≥ M`; (3) isporučena sposobnost, dokaz prihvatanja i `--execute` (10.6); (4) pretpostavke; (5) prostor 6.7; (6) nema `LAYOUT` ni stranih artefakata; nema neprihvaćenog izveštaja.

| ID | Pretpostavka | Mehanizam | Izvor dokaza | Rok |
|---|---|---|---|---|
| A1 | jedan Proxy writer | `proxy.writer.lock` (sprovedeno) | **dvoprocesni negativni test** | **izlaz F2.1** |
| A2 | nijedan potrošač ne čita `bytes` iz arhivskog manifesta | inventar u repou + pisana potvrda vlasnika potrošača | `docs/` zapis sa SHA | ulaz F2.3 |
| A3 | `renameat2(RENAME_NOREPLACE)` i `flock` na ciljnom fajl-sistemu | `--probe-capabilities` u našem korenu, `capabilities.json` vezan za `st_dev`, ponavlja se pri **svakoj** aktivaciji | izlaz alata po `st_dev` | **M0a, svaka aktivacija** (lokalna proba u ovom PR-u: samo lokalni dokaz) |
| **A4** | Clipper Quick i operaterski alat prihvataju ugovor 5.10 (parametar `include_unlisted=1`, VOD playlista, verzionisanje); do tada opcija A (5.9) | **bilateralno prihvatanje sa Clipper Quick timom** (potpisan zapis sa SHA ugovora 5.10 i rezultatom ugovornih testova 5.10.8), zasebno od A2 | `docs/` zapis | ulaz F2.3 (bez njega se ruta ne menja) |
| **A5** | identitet audio traka očuvan kroz epohu, restart, seek, IN/OUT i eksport (**izvršna kapija 5.10.8/8**: 2 prepoznatljive trake, 0 zamena, 0 nestalih, detekcija namerne zamene i promene rasporeda) | fixture sa dve audio trake; QA referentni materijal iz **PR #34** posle njegovog prihvatanja | izvršen test + zapis | ulaz F2.3 (otvoreno; nema tvrdnje o audio identitetu u ovom dizajnu) |
| **A6** | sloj potpisanih URL-ova (van `dvr/`) obuhvata putanju i ceo query (`include_unlisted`, `playlist_revision`) | integracioni test gateway/Clipper Quick | zapis | ulaz F2.3 |

### 10.8 Contract v2.0, PTS/UTC, Clipper

Poruke, `proxy/contract-v2.schema.json`, PTS/UTC i HLS bajt-za-bajt isti. ACK ostaje „posle trajnog TS + mape + commit-a u **Proxy** katalog“; nema cross-DB commit-a. Original RO provera pri prijemu je kratak snimak koji se zatvara pre Proxy upisa. Kodovi odbijanja postojeći. **Kompatibilnost sa stvarnim Clipper-om ostaje neproverena** (ugovorni fixtures bez novih ruta).

## 11. Invarijante (zbirno)

| ID | Invarijanta |
|---|---|
| I-B1.1–5 | brojači bez dvostrukog obračuna; preračun iz redova; `U = O + x_sessions`; `Z = X_s+X_o+C+L`, razlika `Z − (U−O) = X_o+C+L`; jedna korekcija razlike pri restore-u; `U` pre/posle = 0 B ili tačno `−delta` |
| I-B2.1–2 | recorder nit ne dodiruje Proxy fajl/bravu/IPC; nijedna Original RW transakcija ne obuhvata Proxy operaciju |
| I-B3.1–7 | jedan pisac po (kolona, operacija); nijedna transakcija u oba fajla; `archived` samo za pročitanu ili poklopljenu reviziju; nema DDL nad Proxy-jem u reader putanji; nijedna pokrivena promena (uključujući `proxy_conflicts` i `generations`) bez porasta revizije; posle latch-a nijedan novi listovan par; nijedan validan par nije izgubljen; **I-B3.8** podrazumevana HLS ruta bajt-za-bajt nepromenjena; svaka revizija (`include_unlisted=1`) je nepromenljiva pod svojim `rev_id`, svaka sledeća je nadskup prethodne, ENDLIST monoton u obećanom opsegu (5.10.4), EVENT samo dodavanje; konflikt/oštećen par nikad validan unos |
| I-B4.1–4 | svako stanje prepoznatljivo: tačno jedan ishod ili `UNKNOWN`; izvor i završene kopije se ne brišu; `--abort` samo dok je P neobjavljen i uz trajan dokaz `LAYOUT.aborted.<id>`; fresh/resume/abort preduslovi odvojeni |
| I-B5.1–3 | merge-back ne gubi red/konflikt, ne obračunava bajtove dvaput; identitet zamrznut pri prvom prijemu i nikad osvežen; karantin trajno blokira automatski ponovni uvoz |
| I-B6.1–6 | Original: `O < Q − min(K,P_r)`, `K` proizvoljan, starost ne ulazi; Proxy: `Z + b ≤ P_w` i `O + Z + b ≤ Q_w`; obaveza se oslobađa samo na trajnom ishodu; ukupno ≤ TG; legacy K5 nepromenjen; split nikad bez validiranog `P` i `R ≥ M`; nikakva vremenska granica |
| I-B7.1–3 | za isto ulazno stanje postojeća API polja zadržavaju ključ/tip/vrednost, 0 novih ruta; nijedna uloga ne pravi prazan P niti prelazi u legacy samoinicijativno; R čita samo lokalni dokaz; flag ≠ prihvatanje ≠ dozvola migracije |

## 12. Ograničenja, otvorena pitanja i izvršeno naspram planirano

- **O-4** (0.2) je potvrđena kao projektni pravac, ali **bilateralno prihvatanje ugovora 5.10 sa Clipper Quick timom nije dato**; do tada važi opcija A. **Pretpostavke A2, A3, A4, A5** nisu potvrđene; A1 se dokazuje na izlazu F2.1.
- **Zatečeni nedostaci legacy koda (prijavljeni, ne popravljaju se u F2):** (a) arhiva ostaje `archived` iako se `complete` promeni (konflikt) ili generacija `RUNNING→COMPLETED` sa novim `end_digest` posle arhiviranja; (b) HLS 409 kad nijedan par nije listovan (rešava se opcijom B, 5.10, uz bilateralno prihvatanje); (c) izuzetak posle objave oslobađa rezervaciju (leak do `recover`). F2 u split-u zatvara (a) i (c), (b) postoji kao opisano ponašanje; legacy režim ostaje nepromenjen (D-F2-9).
- **Brojke** (4 KiB, 5 uparenih prolaza, medijana ≤ 20 ms / najgori ≤ 50 ms, tik ≤ 1 s, φ = 1,25, μ = 1 MiB) su **predlozi**; nijedna nije izmerena na ciljnom skladištu; nijedna se ne koristi kao dokaz granice kvote.
- **Trajnost:** dokazi su `SIGKILL`; nestanak napajanja je spoljni uslov (6.6).
- **Clipper** nije proveren sa stvarnim klijentom (10.8).
- **Modeli** pokrivaju male parametre i apstrakciju efekata; dopunjuju, ne zamenjuju planirane testove nad implementacijom.
- **v5 granice dokaza:** modeli pokrivaju male parametre i ne dokazuju stanja koja ne pokrivaju (9.6); `cap'_g` je izvedena iz koda `c668e22` i potvrđena probom, ne dokazana za sve ulaze; `Fo` nije ograničen (O-6); nepromenljivost revizija važi samo uz sačuvano telo (5.10.2); audio identitet nije dokazan (A5).
- **Izvršeno u ovoj reviziji (dizajn, bez F2 koda):** `f2_quota_model.py` (9.11), `f2_migration_model.py` (6.3), `f2_space_probe.py` (6.7), `f2_trigger_probe.py` (5.4), `f2_capability_probe.py` (6.1, lokalno), `f2_include_unlisted_probe.py` (5.10, v4 telo), `f2_hls_revision_probe.py`, `f2_segment_cap_probe.py`, `f2_quota_model_v5.py`, `f2_migration_model_v5.py` (v5), reprodukcija recenzentovih skripti nad našim `dvr/` (Dodatak B), postojeći DVR testovi `test_contract_v2` + `test_proxy_store` (38 OK). **Planirano (nije izvršeno):** svi testovi iz odeljaka 3.8, 5.8, 6.8, 7.7, 9.9, 10; F2.1–F2.5 nisu implementirani i nisu odobreni.

## Dodatak A — prethodna kontradikcija → korekcija (po nalazu)

| Nalaz | Prethodna kontradikcija (`b26484f`, v3) | Korekcija u v4 | Dokaz / kriterijum |
|---|---|---|---|
| B1 | snimak samo `x_bytes`+`c_bytes`; `k_boot` bez `C`; S4/S5 (`O=600,X=250,C=10` vs siroče 50) daju istu osnovicu 260 a javno 850/800; restore +1.516 B bez korekcije | kategorije `X_s, X_o, C, L`; snimak schema 3; `U = O + x_sessions`; `delta = observed − (o+x)`; jedna korekcija pri restore-u (pozitivna = prijem) | 3.1–3.8; I-B1.1–5 |
| B3 | `proxy_conflicts` van revizije; revizija 1 za legacy `archived`; `UPDATE` bez reda; Original dokazi nezamrznuti; „nova generacija posle latch-a normalno“; izvor latch-a neugovoren | `proxy_conflicts` u reviziji; poređenje arhive; UPSERT okidači (probano); V1/V2; `session_not_active` ostaje; latch iz `F(sid)`/`playlist_closed`; 5.9 pristup operatera | 5.4, 5.7, 5.7a, 5.9; `f2_trigger_probe`; I-B3.1–7 |
| B4 | M0a pri `--resume`; abort bez trajnog dokaza; `partial` i objava bez imena; SHA unapred; WAL ≤ F | fresh/resume/abort odvojeni; `LAYOUT.aborted.<id>`; `.partial` → `NOREPLACE`; provera prema izvoru; φ = 1,25 iz merenja | 6.2–6.8; `f2_migration_model`, `f2_space_probe`; I-B4.1–4 |
| B5 | nedostajući G5 red; dvostruki INSERT posle COMMIT-a; arhivsko pravilo otvara `failed`; identitet osvežavan; karantin bez blokade; G4 ceo karantin | G5 tri reda; dovršetak provere; samo `archived`; zamrznut identitet; blok po `(sid, identitet)`; particija `merge_id`; per-fajl G1 | 7.3–7.5; model G; I-B5.1–3 |
| B6 | T1 sa trenutno otvorenim `S`; T2 formula; T3 sa tekućom politikom; `K = P` bootstrap; oporavak vezan za broj prijema u letu; izuzetak posle objave oslobađa obavezu | TG sa `B_a` i `Zcap`; knjiga obaveza; `recovering`; `K = 0` bootstrap; trajan `K`; `cap_g` | 9.3–9.6, 9.11; `f2_quota_model` (89 → 0); I-B6.1–6 |
| B7 | R čita `proxy_meta`; nevažeći JSON obara sve; arhiva bez P nejasna; A1 kao ulaz; A2 meša operatera; testovi bez faze; zastavica = prihvatanje | R lokalni dokaz; `run/<channel>.policy`; `failed` bez P; A1 izlaz F2.1; A3 po `st_dev`; A4; mapa testova; tri uslova za prvi split | 10.2–10.7; I-B7.1–3 |
| B3 (v5) | v4 proxy-all pod istom adresom menja sadržaj (RFC 8216 §6.2.1/§4.3.3.5); komentar sa `revision` ne daje adresu; PDT gubi µs; legacy treperenje; V1≠V2 neodređen; probe okidača samo jedna tabela | nepromenljive revizije po `rev_id`; uživo = podrazumevana ruta; EVENT samo dodavanje; ms PDT + µs komentar; L1/L2; 3 pokušaja pa `failed`; trigger probe po svakoj tabeli i koloni; audio kapija | 5.4, 5.7, 5.10, Dodatak C |
| B4 (v5) | abort je jedan skok; pad posle preimenovanja `B`, pre `LAYOUT` → `UNKNOWN` (6 stanja) | a1–a4 sa namerom, spiskom i `LAYOUT.aborted.<id>`; jedna šema imena; tabela 6.5a; model 114 stanja | 6.5, 6.5a |
| B5 (v5) | `NEEDS_ACK` i odobren G2 isti ulaz; istorija kopija se gubi bez posledice u modelu; model ne prati redove | `ack_digest`; `LAYOUT.history`; model sa skupovima redova (V,C,A,H,Q) i 5 negativnih kontrola | 7.3 |
| B6 (v5) | PAT/PMT + prenos `unchecked` → +87 B iznad `cap_g`; orphan fajlovi; `Z=12` pod `P=4` | `cap'_g = C + max(T, Q−U−1)`; TG-a/TG-b; `Fo` odvojen (O-6); model v5 bez nametnutog limita; primer ispravljen | 9.3, 9.6, 9.11 |

## Dodatak B — izvršeni dokazi dizajna (`docs/evidence/adapter1-f2-v4/`)

Sve naredbe se izvršavaju iz korena repozitorijuma sa `PYTHONPATH=<koren> PYTHONDONTWRITEBYTECODE=1` i izolovanim venv-om (fastapi, httpx, jsonschema, pydantic, uvicorn). Piše se samo u privatne privremene direktorijume. **Ovo su dokazi dizajna; nijedna datoteka nije F2 produkcioni kod.**

| Artefakt | Šta dokazuje | Rezultat | SHA-256 |
|---|---|---|---|
| `f2_quota_model.py` / `.log` | TG (9.6, 9.11); negativna kontrola | 89 narušenja v3-pravila; 0 u 6 konfiguracija (~6,9 M stanja) | `a76b9f377c01421e22cfb3f69939ecc3dfe1b8403d26d6a5b7d7a756db420198` |
| `f2_migration_model.py` / `.log` | potpunost tabela 6.5 i 7.3 | 31 + 15 stanja, 0 `UNKNOWN`, 0 bez koraka, 0 obrisanih kopija; v3: 26 odbijenih resume, 6 abort artefakata | `9fb44828b95ad4e5095f10f044e81ac8c3415cb6f543adda0dd6c65e3fd5f8fe` |
| `f2_space_probe.py` / `.log` | prostor 6.7 | `WAL(M5)/F` 0,72–0,98; `B/F` ≤ 0,97; `WAL(G3)/B` ≤ 1,18 | `7011f00e259a0f24d5cc825d875e752b9ba45e47bc93b092035f77f7db067673` |
| `f2_trigger_probe.py` / `.log` | okidači revizije (5.4) | UPSERT stvara brojač; lease-only +0; **svih 7 pokrivenih tabela, svaka kolona pojedinačno, INSERT/UPDATE/DELETE**; ROLLBACK 0 | `68ab732b845eb01db55767c24a1abc34c7a1977c6c0e86dc1609e93116dde120` |
| `f2_capability_probe.py` / `.log` | `renameat2` i `flock` (samo lokalno) | EEXIST bez gubitka; SH/EX po očekivanju; **ne važi za ciljni fajl-sistem (A3)** | `a1068fa8d07c52e0e17cdb48e91a8b8a684b50d44f96ccc3621f9904eb8f16d7` |
| `reviewer_*.reproduced.*`, `reviewer_scripts.sha256` | reprodukcija recenzentovih skripti nad našim `dvr/` | svi protivprimeri reprodukovani (140/135/150, 850/800/260, 409, `delta_map=1516`, stale arhiva) | `reviewer_scripts.sha256` |
| `existing_code_facts.log` | reference u zatečenom kodu | `file:line` pregled | — |
| `f2_include_unlisted_probe.py` / `.log` | prototip tela playliste za O-4 (5.10): 0+3, 1+2, 1+2+oštećen, konflikt | 3/3 unosa, VOD+ENDLIST, 0 diskontinuiteta, 150/150 kadrova, 0 tikova greške IN/OUT, default nepromenjen; oštećen par → GAP, 100/100 | `df75c0a184f2b078f1cbce0322684951c11bf172d00988ef43e98a133d281b48` |
| `f2_quota_model_v5.py` / `.log` | TG-a/TG-b sa stvarnom mehanikom (9.11) | 6 konfiguracija, 0 narušenja; 3 negativne kontrole padaju | `eb2ab5e24ca666c1f901c77f3438b3f081e78651d0077a6a81344aeb657f87c0` |
| `f2_segment_cap_probe.py` / `.log` | granica bajtova pravog `SessionWriter` (9.3) | 87 B reprodukovano; ispravljena granica 0/400 narušenja; orphan 3 × ~1 MiB | `d1dd2651929d36b5debe494171bd9a0c693033acad3cd4e02fdbfdae5e109438` |
| `f2_migration_model_v5.py` / `.log` | abort (6.5a) i merge sa podacima (7.3) | 114 + 1.216 stanja, 0 narušenja; 7 negativnih kontrola padaju | `d931dd951301d2ac5f6b2a331e5eab3ba590aef82100248fde548376f5e787e1` |
| `f2_hls_revision_probe.py` / `.log` | prototip nepromenljivih revizija (5.10.2) | 8 redosleda, 150/150, v4 negativna kontrola 6/8, PDT µs | `a361afedaaa55351f3cd62c0ef309930858aa0edac61696e27f2b12de7d64040` |
| `reviewer_independent.py` / `.reproduced.log` | recenzentov nezavisni skript v4 (**stanje PRE korekcije**: +87 B, `UNKNOWN` abort, `F_merge_commit` bez odobrenja, `[0]→[0,2]→[0,1,2]`) pokrenut nad našim `dvr/` i v4 modelima; v5 logovi iznad su stanje **POSLE** | 87 B, 2 `UNKNOWN`, 6 neprihvatljivih HLS promena — reprodukovano | — |
| `README.md` | naredbe za ponavljanje | — | — |

## Dodatak C — matrica zatvaranja B3–B6 (v5)

Kolona „Izvršeno“ je dokaz **dizajna** (model/proba, bez F2 koda); „Planirano“ je test nad implementacijom (F2.x). Nalaz je zatvoren za reviziju dizajna kad su ispunjeni **svi** kriterijumi iz kolone „Zatvaranje“ uz navedene dokaze; ništa u ovoj tabeli nije prihvatanje dizajna.

| Nalaz | Zahtev recenzenta (v4) | Odeljak | Zatvaranje (kriterijum) | Izvršeno (dokaz) | Planirano | Otvoreno |
|---|---|---|---|---|---|---|
| **B3-1** | nepromenljiva zatvorena VOD | 5.10.2 | isti bajtovi na svakom čitanju revizije do brisanja sesije; `rev_id` = SHA-256 sačuvanog tela | `f2_hls_revision_probe` (8 redosleda, 3 revizije, R1) | F2.3 test 5.10.8/2,6 | `R_max` (O-5c) |
| **B3-2** | zabrana umetanja u objavljenu EVENT | 5.10.1, 5.10.3 | uživo `include_unlisted=1` = bajtovi podrazumevane rute; EVENT samo dodavanje; `TARGETDURATION` fiksan | `independent.py` primer `[0]→[0,2]→[0,1,2]` reprodukovan kao v4 greška (6/8 redosleda); v5 prototip bez nje | F2.3 5.10.8/2 | klijent mora koristiti podrazumevanu rutu uživo (A4) |
| **B3-3** | stabilan identitet revizije | 5.10.2 | identitet = SHA-256 sačuvanog tela; ista građa → isti id; prenos kroz merge-back/re-split | probe (idempotentan tick) | test prenosa (7.2) | O-5d |
| **B3-4** | pristup kasnom materijalu | 5.9, 5.10 | 150/150 kroz reviziju; ruta A kao rezerva | `f2_include_unlisted_probe`, `f2_hls_revision_probe` (8/8 sa 150) | F2.3 | A4 |
| **B3-5** | monotonost ENDLIST | 5.7, 5.10.4 | 0 prelaza true→false u **obećanom** opsegu; granica obećanja eksplicitna | v4 `operator_check` (legacy treperenje reprodukovano); dizajn definiše opseg | F2.1/F2.3 sekvence | O-5a (L1/L2) |
| **B3-6** | tačan PDT | 5.10.5 | `|PDT−utc_us| < 1000 µs` + tačan µs komentar; 0 pogrešnih kadrova | probe: `1700000000000123 → .000Z` + komentar 1700000000000123 | F2.3 | O-5b (P1/P2) |
| **B3-7** | autorizacija, keš, ETag, klijent | 5.10.6 | tabela ponašanja; A6 opseg potpisa | — (dizajn) | F2.3 7/6 | A4, A6 |
| **B3-8** | V1≠V2 konačno | 5.4 | najviše 3 pokušaja u jednom prolazu, zatim `failed`; `archiving` samo posle pada | — | F2.3 trka | — |
| **B3-9** | trigger pokrivenost | 5.4 | svaka pokrivena tabela, svaka kolona, INSERT/UPDATE/DELETE | `f2_trigger_probe` (7 tabela × sve kolone) | F2.1 test šeme | — |
| **B3-10** | audio identitet | 5.10.8/8 | izvršna kapija: 2 prepoznatljive trake kroz epohu, restart, seek, IN/OUT, eksport; 0 zamena | — (fixture nema audio) | F2.3 ulaz; PR #34 QA posle prihvatanja | A5 |
| **B4-1** | prekid tokom abort-a | 6.5, 6.5a | svako stanje `ABORTING` ima jedan sledeći korak; 0 neobjašnjenih `UNKNOWN`; 0 izgubljenih kopija; `F` nepromenjen | `f2_migration_model_v5` deo 1: 114 stanja, 57 `ABORTING`, 0/0/0; neg. kontrole: 6 + 2 `UNKNOWN` | pravi `SIGKILL` svaki korak a1–a4 | napajanje (6.6) |
| **B4-2** | jedna šema imena i bela lista | 6.2, 6.4 | `<ime>.<id>.partial → <ime>.<id> → .rejected`; bela lista iz markera/`LAYOUT.aborted.<id>` | model (bk/B 0–3) | test belih lista | — |
| **B5-1** | neodobren vs odobren G2 | 7.3 | `NEEDS_ACK` zabranjuje G3; `ack_digest` vezan za izveštaj | model deo 2: 16 `NEEDS_ACK` stanja, 0 narušenja A; neg. kontrola 112 | F2.2 | — |
| **B5-2** | istorija kopija i prekidi | 7.3 | svaka završena kopija imenovana; abort čuva; novi merge novi id | model: H 0; neg. 80 + 80 `UNKNOWN` | F2.2 | — |
| **B5-3** | nijedan validan upis ne nestaje | 7.3, 7.5 | V invarijanta u svakom stanju, 2 ciklusa, kasni upis | model V 0; neg. (gubitak reda) 16 | F2.2 dva ciklusa sa stvarnim redovima i hešovima | — |
| **B5-4** | konflikt ne pripisan sesiji; karantin se ne uvozi | 7.5 | C i Q invarijante | model: C 0, Q 0; neg. 336 i 36 | F2.2/F2.5 | verzija legacy procesa koja poštuje karantin (7.5) |
| **B6-1** | stvarni SessionWriter, +87 B | 9.3 | `cap'_g = C + max(T, Q−U−1)`; 0 prekoračenja u pravom kodu | `f2_segment_cap_probe`: 87 B reprodukovano; 400 nasumičnih: v4 narušen 1, v5 0 | F2.4 test 17/20 nad implementacijom | granica dokaza (9.6) |
| **B6-2** | svi stvarno upisani bajtovi | 9.3 | `T`, `C`, orphan `Fo`, F1 dnevnik, `.tmp-*` razdvojeni | probe (orphan 3 × ~1 MiB, 0 u `used`) | F2.4 | **O-6** (`Fo`) |
| **B6-3** | model sa stvarnom mehanikom | 9.11 | TG-a, TG-b bez nametnutog limita; negativne kontrole padaju | `f2_quota_model_v5`: 6 konfiguracija, 0 narušenja; 3 neg. kontrole padaju | F2.4 17 | male vrednosti (9.6) |
| **B6-4** | oporavak i promena politike | 9.4–9.6 | obaveza u `Z`; primer 3×4 ispravljen | model v5 (restart, `recovering`, promena (Q,P), `X0`) | F2.4 19 | — |

Cross-check bez ponovnog otvaranja B1, B2, B7: B1 (kategorije i S1–S6) i B7 (R lokalni dokaz, kapije) nisu menjani osim: (i) napomena u 3.1 da je „donja granica“ tačna samo za fallback `x_sessions = 0`, a posle pada `X_s` stari snimak može i **preceniti** javni zbir (test sa svežim i zastarelim presekom); (ii) A5/A6 u 10.7 i audio kapija u 10.6. B2 netaknut.
