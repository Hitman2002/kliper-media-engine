# Phase 2B · DVR snimanje i arhiva

Original DVR snima primljeni MPEG-TS bez ponovnog kodiranja i bez remuksiranja, sa svim audio trakama. Engine ne seče i ne montira klipove. [Rezultati i merenja](dvr-results.md) · [OpenAPI](dvr-openapi.json) · [Primer konfiguracije](../dvr/config.example.json)

Status: funkcionalno na lokalnom računaru. Nije deployovano i nije povezano sa lifecycle modulima.

## Arhitektura

```mermaid
flowchart LR
    S[SRT izvor] --> G[native gateway, 1 po kanalu]
    G -->|bounded red + writer| F[File Sink, test]
    G -->|bounded red + writer| M[MediaMTX, Live]
    G -->|bounded red + writer, Unix socket| R[dvr.recorder, 1 po kanalu]
    R --> D[(sessions/ID/*.ts)]
    R --> C[(catalog.sqlite3)]
    A[dvr.api] --> C
    A --> D
    W[dvr.archiver] --> D
    W --> Z[(lokalna arhiva)]
    P[player / Clipper backend] --> A
```

Gateway dobija treću nezavisnu granu, `dvr_sink`. Ingest nikad ne čeka recorder: red je ograničen (1, 4, 8 ili 32 MiB, podrazumevano 8), a upis u socket radi zaseban proces. Kada recorder kasni, ne postoji ili mu disk stoji, pune se samo taj red i njegovi brojači gubitaka. `dvr_sink` nema opciju `required`, ne utiče na `overall_ready` ni na izlazni kod.

Svaka poruka na socketu nosi redni broj, generaciju izvora i UTC vreme prijema u gateway-u. Redni broj raste i za odbačene poruke, pa recorder svaki gubitak vidi kao rupu.

```mermaid
sequenceDiagram
    participant O as Operater
    participant A as DVR API
    participant R as recorder kanala
    participant G as gateway
    O->>A: POST recording/start (Idempotency-Key)
    A-->>O: 202 operation_id, session_id
    R->>A: preuzima sesiju (waiting_signal)
    G->>R: TS poruke
    R->>R: prvi keyframe, segment 0 (recording)
    loop na keyframe posle 2 s
        R->>R: fsync, link, red u katalogu, playlista
    end
    O->>A: GET index.m3u8 i segmenti (snimanje traje)
    O->>A: POST recording/stop
    R->>R: poslednji segment, ENDLIST (completed)
```

## Sesije

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> waiting_signal: recorder preuzeo
    waiting_signal --> recording: prvi objavljen segment
    pending --> stopping
    waiting_signal --> stopping
    recording --> stopping: Stop
    stopping --> completed
    stopping --> failed: nijedan segment
```

Sesija ima `recording_session_id` (UUID), `channel_id`, opcione `external_event_id` i `assignment_id`, vremena, `state`, `health`, trajanje, veličinu, storage ključ, Original i opcioni Proxy DVR URL, listu diskontinuiteta, grešku i status arhive. Po kanalu postoji najviše jedna aktivna sesija (jedinstveni parcijalni indeks). Identitet se ne menja: reconnect, restart recorder-a i pun disk ostaju unutar iste sesije. Jedini način da nastane nova sesija je eksplicitan Start posle Stop-a.

`health`: `ok`, `low_disk_space`, `quota_exceeded`, `write_error`, `catalog_error`.

## Segmenti i vreme

- H.264/AAC u MPEG-TS, cilj 2 s. Rez je samo na video keyframe-u (random access zastavica ili SPS/IDR). Zato trajanje zavisi od GOP-a: GOP 2 s daje 2 s, GOP 4 s daje 4 s.
- `TARGETDURATION` određuje prvi objavljeni segment i više se ne menja. Ako GOP kasnije poraste, segment se preseca bez keyframe-a (`independent=false`) da pravilo HLS-a ne bude prekršeno. Pre prvog segmenta granica je `max_segment_seconds` (10 s). Ako prvi segment bude kratak zbog ranog prekida, a GOP je duži od 2,5 s, cela sesija dobija takve nezavisno nedekodabilne rezove; to je poznato ograničenje.
- PAT i PMT se kopiraju na početak svakog segmenta. Menja se samo njihov continuity counter; media paketi su bajt u bajt primljeni paketi.
- Objavljivanje: `.seg_N.ts.partial`, `fsync`, `link` (ne prepisuje), red u katalogu, atomska zamena `index.m3u8`. Segment koji se upisuje nije u katalogu ni u plejlisti.
- Timeline je neprekinut niz vremenskih oznaka. Sidro je UTC prijema prvog keyframe-a i njegov PTS. Upisuje se u katalog čim taj kadar stigne, pre zatvaranja segmenta. `utc = anchor_utc + (pts − anchor_pts) / 90000`. PTS se odmotava preko 33-bitne granice. `utc_us` i `ingest_us` čuvaju se za svaki segment, pa se drift sata izvora može meriti.

### Prekidi

Prekid nikad nije skriven: otvoreni segment se objavljuje, beleži se razlog, a sledeći segment dobija `#EXT-X-DISCONTINUITY` i novo sidro.

| Razlog | Kada |
|---|---|
| `source_reconnect` | gateway je prihvatio novu konekciju izvora |
| `signal_lost` | 5 s bez podataka (`idle_close_seconds`) |
| `data_loss` | rupa u rednim brojevima: spor disk, pun red, prekid socketa |
| `timestamp_jump` | DTS unazad više od 1 s ili unapred više od 10 s |
| `recorder_restart` | recorder je nastavio postojeću sesiju |
| `low_disk_space`, `quota_exceeded`, `write_error`, `catalog_error` | storage je odbio upis |

**Stop (DVR-TAIL-1).** Prekidi iznad završavaju segment onako kako je primljen. Stop je jedini kraj kad izvor još šalje, pa pisac staje između dva TS paketa, a to je obično usred PES paketa. Zato `finalize` završava poslednji segment na granici celih PES paketa: ako svaki PES paket u toku ima deklarisanu dužinu i primljen je do kraja, segment ostaje kakav jeste; inače se odseca na početku poslednje video jedinice ispred koje nijedan audio PES nije u toku (video PES bez deklarisane dužine ne može se dokazati celim, pa se ta jedinica i audio noviji od te tačke ne čuvaju). Trošak je izmeren: jedan video kadar (0,04 s pri 25 fps) i audio uz njega, najviše 19,4 KB u 155 uporedivih probnih Stop-ova; u 5 slučajeva je odbačen ceo segment od jednog kadra ([dvr-tail-1.md](dvr-tail-1.md)). Segment bez ijedne dokazano cele video jedinice se ne objavljuje (ostaje kao `orphan…`). PTS, `utc_us` i sidro se ne menjaju; `duration`, `bytes` i `sha256` opisuju bajtove koji su zaista u fajlu. Putanje `signal_lost`, `data_loss`, `source_reconnect` i gašenje recorder-a **nisu izmenjene**.

Obrisan ili skraćen fajl segmenta ostaje na svom mestu u plejlisti sa `#EXT-X-GAP` (verzija 8), a sam segment vraća 410. Podrška playera za GAP nije testirana.

### Plejlista

`EVENT`, `MEDIA-SEQUENCE:0`, `PROGRAM-DATE-TIME` za svaki segment, `ENDLIST` tek po finalizaciji. Redovi se samo dodaju. API plejlistu pravi iz kataloga u jednoj read transakciji; kopija `index.m3u8` uz segmente služi arhivi.

## Storage model

```text
<root>/catalog.sqlite3
<root>/run/<channel_id>.sock, .lock
<root>/sessions/<session_id>/seg_00000000.ts, index.m3u8, orphan0_*
<archive_root>/<session_id>/seg_*.ts, index.m3u8, session.json
```

- Kvota (`quota_bytes`) i rezerva (`min_free_bytes`) proveravaju se na Start, na početku svakog segmenta i na svaki MiB. Ovo nije tvrda kvota filesystem-a; na serveru je i dalje potrebna ([resource-limits.md](resource-limits.md)). Više kanala može zajedno preći kvotu za po jedan otvoren segment.
- Nedovršen fajl posle pada ili greške preimenuje se u `orphan*` i ostaje na disku. Ne ulazi u plejlistu.
- **Nijedan kod ne briše snimke.** Retencija je samo izveštaj (`GET /api/v1/storage`): kandidati su završene, arhivirane sesije starije od `retention_days`. Aktivne i nearhivirane nikad nisu kandidati.
- Arhiviranje kopira, proverava SHA-256 i zadržava izvor. `LocalArchive.put` je jedina implementacija; udaljeni storage i Storage Box dobijaju istu metodu. Nema konekcije na produkcioni Storage Box.

## REST API

Zasebna FastAPI aplikacija `dvr.api`, isti `/api/v1` prostor i Bearer uloge kao [predlog ugovora](api-contract.md). Kanali se za sada navode u DVR konfiguraciji, jer se bazu kontrolnog servisa ne dira.

| Metod i ruta | Svrha |
|---|---|
| `POST /api/v1/channels/{id}/recording/start` | `external_event_id`, `assignment_id` opcioni; 202 |
| `POST /api/v1/channels/{id}/recording/stop` | `session_id` obavezan, da zakasneli Stop ne ugasi noviju sesiju; 202 |
| `GET /api/v1/channels/{id}/recording` | recorder, signal, aktivna sesija |
| `GET /api/v1/sessions`, `GET /api/v1/sessions/{id}` | lista (filteri `channel_id`, `external_event_id`, `state`) i detalj |
| `GET /api/v1/sessions/{id}/hls/dvr` | Original i Proxy URL, dostupni UTC opseg |
| `GET /api/v1/sessions/{id}/segments?start=&end=` | samo potrebni završeni originalni segmenti, sa SHA-256 i vremenima |
| `PUT /api/v1/sessions/{id}/proxy` | Proxy modul upisuje svoj DVR URL |
| `POST`, `GET /api/v1/sessions/{id}/archive` | zahtev i status |
| `GET /api/v1/storage`, `GET /api/v1/dvr/operations/{id}` | prostor i operacije |
| `GET /dvr/{session_id}/index.m3u8`, `/seg_N.ts` | reprodukcija, sa autorizacijom |

Start, Stop i arhiva traže `Idempotency-Key` (UUID). Ponovljen zahtev vraća istu operaciju. Operacija je `pending`, `succeeded` ili `failed`; Start uspeva kada recorder preuzme sesiju, Stop kada je sesija finalizovana. Bez živog recorder-a operacija ostaje `pending`.

| Kod | `detail.code` |
|---|---|
| 401, 403 | `unauthenticated`, `forbidden` |
| 404 | `channel_not_found`, `session_not_found`, `segment_not_found`, `operation_not_found` |
| 409 | `recording_already_active`, `idempotency_key_reused`, `recording_active`, `no_segment_available`, `archive_not_configured` |
| 410 | `segment_missing` |
| 422 | neispravan zahtev, `time_zone_required` |
| 507 | `quota_exceeded`, `low_disk_space` |

## Proxy DVR i Clipper

Trajni Proxy DVR, zajednički vremenski ugovor i API za Clipper opisani su u [dvr-contract-v2.md](dvr-contract-v2.md) (Contract v2.0, Phase 2B.2). Legacy 1.0 je u [dvr-proxy-contract.md](dvr-proxy-contract.md).

## Predlog za zajedničku šemu i API

Ništa iz PostgreSQL migracija i lifecycle modula nije menjano. Za integraciju predlažem:

1. `recording_sessions`, `segments`, `timelines`, `events`, `operations` iz [`dvr/catalog.py`](../dvr/catalog.py) kao nova migracija, ili da SQLite katalog ostane uz storage (preporuka: ostaje, jer snimanje tada ne zavisi od dostupnosti PostgreSQL-a).
2. `channel_id` i `assignment_id` validirati prema Channel Manager-u umesto DVR konfiguracije.
3. Spojiti `/api/v1/dvr/operations` sa `/api/v1/operations`.
4. Supervisor pokreće `dvr.recorder` po kanalu i dodaje `dvr_sink` u gateway konfiguraciju.

## Pokretanje

```sh
python3 -m dvr.recorder --config /etc/kliper/dvr.json --channel <UUID>
KLIPER_DVR_CONFIG=/etc/kliper/dvr.json uvicorn --factory dvr.api:create_app --host 127.0.0.1 --port 18880
python3 -m dvr.archiver --config /etc/kliper/dvr.json
```

Konfiguracija mora biti `0600`. U gateway konfiguraciju dodati `"dvr_sink": {"enabled": true, "socket_path": "<root>/run/<UUID>.sock"}`. Socket je `0600`, pa gateway i recorder moraju imati isti UID, ili treba uvesti zajedničku grupu. `root` je najviše 60 bajtova zbog granice adrese Unix socketa. Zavisnosti API-ja su iz `control_plane/requirements.txt`; recorder i archiver koriste samo standardnu biblioteku (Python 3.11+).

## Novi i izmenjeni fajlovi

| Fajl | Uloga, glavne funkcije |
|---|---|
| `gateway/dvr_sink.h`, `dvr_sink.c` | bounded red i writer proces: `dvr_sink_start`, `_enqueue`, `_source_boundary`, `_snapshot`, `_check`, `_stop` |
| `gateway/gateway.c` | konfiguracija `dvr_sink`, predaja poruka, `sinks.dvr` u health-u |
| `gateway/Dockerfile`, `tests/Dockerfile.sanitizer` | prevođenje novog izvora |
| `dvr/wire.py` | format poruke: `Record`, `pack`, `Decoder` |
| `dvr/mpegts.py` | `Splitter`, `Program` (PAT/PMT), `pes_times`, `is_keyframe` |
| `dvr/segmenter.py` | `SessionWriter`: segmenti, timeline-ovi, prekidi, finalizacija |
| `dvr/recorder.py` | `Channel.record/control`, `serve` |
| `dvr/catalog.py` | SQLite šema, `Catalog.request` (idempotentne operacije) |
| `dvr/storage.py` | `write_atomic`, `publish`, `Storage.refusal` |
| `dvr/playlist.py` | `render` |
| `dvr/api.py` | `create_app` |
| `dvr/archiver.py` | `LocalArchive.put`, `run_once` |
| `dvr/settings.py`, `config.example.json` | konfiguracija |
| `dvr/timebase.py` | `lift`, `lift_stream`: odmotavanje 33-bitnog sata (v2.0) |
| `dvr/proxy_store.py`, `dvr/proxy_ingest.py` | trajni Proxy DVR, registar generacija, ACK; ograničen red bez blokiranja |
| `dvr/tests/`, `gateway/tests/test_dvr_sink.py` | testovi; `dvr/tests/fixtures/dvr-2c1` su zajednički fixtures |
| `dev/dvr_lab.py` | izolovani scenario i merenje deset kanala |
| `.github/workflows/dvr-ci.yml` | CI |

### Phase 2B.1

| Fajl | Odgovornost i javni interfejs | Testovi |
|---|---|---|
| `dvr/proxy_store.py` (nov) | `ProxyStore`: `ingest`, `finish_epoch`, `recover`, `read`, `resolve`, `gaps`, `final`; `validate`, `Rejected` | `test_proxy_store.py` |
| `dvr/segmenter.py`, `recorder.py` | sidro pri prvom kadru, `frame_rate`, priključak `observer` | `EarlyAnchorTest` |
| `dvr/api.py`, `playlist.py` | rute za Clipper, `render_proxy` | `test_proxy_store.py` |
| `dvr/archiver.py`, `settings.py` | `put_proxy`, timeline-i u `session.json`, `proxy_target_seconds` | `test_archive_keeps_every_map_and_epoch_reference` |
| `dev/dvr_proxy_lab.py`, `dev/dvr_pts_probe.py` (novi) | integracija sa Proxy modulom, merenje PTS kroz MediaMTX | ručno pokretanje |
| `dvr/tests/fixtures/dvr-2c/` (novo) | 14 mapa i popis iz Proxy predaje | |

### DVR-TAIL-1

| Fajl | Promena |
|---|---|
| `dvr/segmenter.py` | `Segment.follow/pes_whole` (praćenje PES paketa po PID-u), `whole_until`, `SessionWriter._trim_tail`, `close_segment(stop=True)` iz `finalize` |
| `dvr/tests/test_tail.py`, `tailcheck.py`, `tailrig.py` | regresioni testovi Stop-a, provera PES/ADTS/`-xerror`, rig sa pravim `Channel` |
| `dvr/tests/test_dvr.py`, `test_contract_v2.py` | tri očekivanja prilagođena odseku od jednog kadra (vidi [dvr-tail-1.md](dvr-tail-1.md#promenjena-očekivanja)) |

### Phase 2B.3

| Fajl | Promena |
|---|---|
| `dvr/proxy_store.py` | provera fajlova pri `ack`/`status`, obnova i prva isporuka posle prekida; keš originala po potpisu fajla; trajanje u oba domena; prelazi generacija (`_touch`), `renew`, `losses`, `proof` |
| `dvr/proxy_ingest.py` | `Budget`, stvarna naplata, bez I/O pod zaključavanjem, ograničen registar gubitaka |
| `dvr/segmenter.py`, `dvr/mpegts.py` | kontrolisano odvajanje na granici kadra, ograničen bafer pre FPS-a, `proxy_feed_events`, kopija PAT/PMT bez trošenja brojača originala |
| `dvr/catalog.py`, `dvr/api.py`, `dvr/archiver.py` | tabela `proxy_feed_events`; `proof`, `losses`, `feed_events` u API-ju i arhivi |
| `dvr/tests/test_reliability.py`, `dev/dvr_reliability_probe.py` | regresije D1–D5 i merenje |

