# REST API ugovor i model baze

## Implementirano u Phase 1B.1.1

| Metod i ruta pod `/api/v1/channels` | Ishod |
|---|---|
| GET zbirka i GET `/{id}` | Kanali i redigovana konfiguracija |
| POST zbirka | Kreira slobodan slot od 1 do 10, sa stabilnim UUID-em |
| GET, PATCH i PUT `/{id}/configuration` | Čitanje, parcijalna izmena i eksplicitna potpuna zamena. Mutacije zahtevaju `If-Match`. Red, rezervacija i audit menjaju se u istoj transakciji. |
| GET `/{id}/status` | Odvojeni desired state, observed state i process health |
| GET `/{id}/telemetry` | `available=false`, supervisor nije povezan |
| POST `/{id}/start`, `/stop`, `/restart` | `501`, bez promene stanja |

Bearer autentikacija koristi hashovane tokene i odvojene uloge `monitor` i `manage`. Passphrase je write-only i šifrovana je Fernet ključem iz privatnog fajla. Konflikt slota ili porta je 409, zastarela revizija 412, nedostajući If-Match 428, validacija vraća redigovani 422. Lokalni profil prihvata IPv4 loopback i UDP 12020–12029. Podrazumevani produkcioni port je 10019 + slot. PostgreSQL jedinstveni parcijalni indeks obuhvata sve omogućene bind portove, uključujući Caller lokalni bind. Rezervacija je na nivou ovog kontrolnog servisa i važi i za wildcard adresu. Provera stvarnog socket bind-a pripada supervisor-u.

PATCH menja samo dostavljena polja. Null briše samo nullable vrednosti ako konačna konfiguracija ostaje ispravna. PUT zahteva sva javna konfiguraciona polja i konkretan bind port. Izostavljena passphrase se čuva i pri PUT-u. Null je briše. Novi kanali su stopped. API konfiguracije ne prihvata desired state. Migracija 002 čuva istorijski audit i povećava reviziju za svaki migrirani kanal.

Listener prima do 32 IPv4 CIDR-a, lokalno samo loopback. Podrazumevani Listener ACL je `127.0.0.1/32`. Prazna lista odbija sve izvore. Otvaranje /0 zahteva `allow_public_cidr=true`. Caller koristi praznu izvornu listu. Lokalno Caller prihvata samo kanonski loopback IPv4 literal. Produkcioni Caller traži konfigurisane odobrene mreže i ponovnu proveru u budućem supervisor-u. API nema izlaznu DNS rezoluciju.

Autentikacija i pravo upravljanja proveravaju se pre čitanja mutacija. Telo veće od 16 KiB vraća 413 i prekida čitanje pri prvom chunk-u koji prelazi granicu. Stvarni konflikt porta ili slota je 409. Zastarela revizija je 412. Baza, timeout zaključavanja i drugi SQL kvarovi vraćaju 503, sa posebnim kodiranjem contention greške u logu i Retry-After. Readiness zahteva tačnu verziju šeme i odgovarajući Fernet ključ.

Od 003 desired_state je u lifecycle.channel_intent. [DB ugovor](phase1b2-db-permissions.md) je interni. Aktivni Disable preko PATCH/PUT i konflikt runtime porta daju 409. Start, Stop i Restart ostaju 501. Readiness proverava verzije i Fernet probe. U Phase 1B.1.1 backend koristi parametrizovani SQL sa psycopg i Fernet šifrovanje passphrase vrednosti bez ORM-a. [Dijagram sadašnje baze](diagrams/phase1b-database.mmd) · [ADR za lifecycle](adr-phase1b2-supervisor.md)

Vodič, OpenAPI i model baze opisani su u [Phase 1B.1 dokumentaciji](phase1b1-results.md).

## Ciljni API posle Phase 1B.1.1

Ovaj odeljak opisuje predloženo proširenje izvan implementiranog skupa. JSON, UUID identifikatori, RFC 3339 UTC vreme, OpenAPI specifikacija u narednoj fazi. Mutacije koriste `Idempotency-Key`, `If-Match`/verziju resursa i transakcioni lock po kanalu. Dupli zahtev vraća isti operation ID; konflikt konfiguracije `409`, nevalidan zahtev `422`, neautorizovan `401/403`.

| Metod i ruta | Svrha |
|---|---|
| `GET/POST /channels`, `GET/PATCH /channels/{id}` | Deset slotova, konfiguracija i opaženo stanje. |
| `POST /channels/{id}/activate\|deactivate\|restart\|test-connection` | Asinhrona operacija; `202 {operation_id}`. |
| `POST /channels/actions` | Grupna akcija sa listom ID, `dry_run`, `confirm_token` za destruktivne akcije. |
| `GET/POST /channels/{id}/outputs`, `PATCH/DELETE /outputs/{id}` | Odvojena output konfiguracija. |
| `POST /outputs/{id}/start\|stop` | Output lifecycle. |
| `GET/POST /assignments`, `POST /assignments/{id}/close` | Event veza i generacija; jedan aktivan assignment po kanalu. |
| `GET /sessions`, `GET /sessions/{id}`, `POST /channels/{id}/recording/start\|stop` | DVR stanje i sesije. |
| `GET/POST /storage-profiles`, `GET/PATCH /storage-profiles/{id}` | Odobrene lokacije snimanja, kvote, period čuvanja i arhiviranje. |
| `GET /sessions/{id}/archive` | Status arhiviranja snimljene sesije i provere integriteta. |
| `GET /channels/{id}/hls/live` | Generiše Live HLS URL za aktuelni signal kanala. |
| `GET /sessions/{id}/hls/dvr` | Generiše DVR HLS URL za dostupne segmente jedne aktivne ili završene sesije. |
| `GET /health/live`, `GET /health/ready`, `GET /metrics`, `GET /operations/{id}` | Opažanje i status. |

## Ugovor za reprodukciju

Predložene rute koriste samostalni administrativni panel Engine-a i glavna Kliper aplikacija. REST API vraća metapodatke. Player zatim preuzima HLS plejlistu i segmente direktno preko dobijenog URL-a. Video editor, sečenje i montaža videa, izdvajanje i eksport klipova i korisnički video projekti pripadaju isključivo glavnoj aplikaciji.

Oba HLS zahteva su operacije čitanja. Uspešan odgovor (`200`) sadrži `kind` (`live` ili `dvr`), `channel_id` i `playlist_url`. Za DVR su obavezni i `session_id`, `recording_state` i granice trenutno dostupnog snimka u UTC. Primer odgovora dok snimanje traje koristi ilustrativni domen.

```json
{
  "kind": "dvr",
  "channel_id": "cf73f8f7-1cdb-45f7-b9d2-b1d2594dd178",
  "session_id": "7b280379-84b2-49b2-865b-e4842ea6b716",
  "recording_state": "recording",
  "available_from": "2026-12-13T18:00:00Z",
  "available_until": "2026-12-13T18:12:05Z",
  "playlist_url": "https://media.example.test/dvr/7b280379-84b2-49b2-865b-e4842ea6b716/index.m3u8"
}
```

`available_until` označava kraj poslednjeg dostupnog segmenta u trenutku odgovora. Player može odmah da reprodukuje raniji deo i osvežava plejlistu dok snimanje traje. Prekidi unutar intervala označeni su u plejlisti. Zatvaranje sesije zaustavlja dodavanje segmenata. Nova sesija istog kanala dobija zaseban URL.

- `401/403` za neuspešnu autentikaciju ili nedostatak prava. Provera prava obuhvata i HLS segmente. URL ne sadrži lozinku, internu putanju ili tajnu za objavljivanje streama.
- `404` za nepoznat kanal ili sesiju. `409` ako signal još nije dostupan ili prvi DVR segment nije finalizovan. `410` ako je snimak uklonjen po isteku perioda čuvanja. Nijedan od tih odgovora ne vraća sadržaj druge sesije.

## Primer konfiguracije kanala

```json
{
  "slot": 1,
  "name": "Pilot",
  "enabled": true,
  "input": {
    "protocol": "srt",
    "mode": "listener",
    "bind_host": "127.0.0.1",
    "bind_port": 11020,
    "remote_host": null,
    "remote_port": null,
    "stream_id_policy": "disabled",
    "expected_stream_id": null,
    "outgoing_stream_id": null,
    "latency_ms": 120,
    "encryption": false,
    "passphrase_ref": null,
    "allowed_cidrs": ["127.0.0.1/32"],
    "reconnect_policy": {"initial_ms": 500, "max_ms": 5000},
    "configuration_revision": 1
  },
  "recording_override": "inherit",
  "storage_profile_id": "uuid"
}
```

`mode=caller` zahteva remote host/port; `listener` zahteva bind port. Caller koristi zaseban `outgoing_stream_id` i ne koristi listener politiku. Listener `disabled` prihvata efektivno prazan ID, `optional` prazan ili tačno očekivani, a `required` samo tačno očekivani. Najviše 512 UTF-8 bajtova; prazan i odsutan ID se ne razlikuju. Passphrase se čuva kao secret reference i nikada se ne vraća API-jem; runtime dobija samo putanju montiranog secret fajla. Odgovor razlikuje `desired_state`, `observed_state`, `signal_state`, `recording_state`, `outputs[]`, `last_error` i `configuration_revision`.

## Ciljni relacioni model (PostgreSQL)

| Tabela | Ključna polja i ograničenja |
|---|---|
| `channels` | `id UUID PK`, `slot smallint UNIQUE CHECK 1..10`, name, enabled, input JSONB uz schema validaciju, desired/observed state, recording_override, revision. |
| `outputs` | `id UUID PK`, channel_id FK, protocol, mode, endpoint, enabled, desired/observed state, retry metadata. |
| `assignments` | `id UUID PK`, channel_id FK, external_event_id text, generation bigint, start/end; partial UNIQUE active per channel. |
| `recording_sessions` | `id UUID PK`, assignment_id FK, storage_profile_id FK, state, started/ended, generation, last_segment_at; UNIQUE active per assignment. |
| `segments` | `id UUID PK`, session_id FK, sequence bigint, relative_path, start/end, bytes, sha256, discontinuity, archive_state; UNIQUE(session_id, sequence). |
| `storage_profiles` | `id UUID PK`, kind, approved_mount, quota, min_free, retention, archive_secret_ref, enabled. |
| `archive_jobs` | session_id FK, status, retries, checksum, jedinstveni ključ za ponavljanje istog posla arhiviranja. |
| `operations`, `idempotency_keys`, `audit_events` | actor, target, request hash, result/state, timestamps; unique actor+key. |

Port rezervacije su posebna tabela `listener_bindings` sa `transport`, `bind_address`, `port`, channel/output owner i partial unique aktivnim ključem; wildcard konflikte proverava aplikacija pod transakcionim lock-om. Baza je izvor desired stanja, ne dokaz da proces zaista radi. Webhook događaji imaju event ID, potpis i retry; Laravel može i da poll-uje. Video nikada ne prolazi kroz Laravel/PHP.

## Phase 1B.2.3 · GET /api/v1/channels/{id}/status

Bearer sa monitor ili manage pravom. Bez njega 401. Isto redigovano stanje uključeno je u prikaz kanala. source je simulation ili none. reliable zahteva važeću generaciju, epoch i boot, pouzdan health, odsustvo karantina i age_seconds između 0 i 15 uključivo. Prag od 15 sekundi je lokalni izbor za testove. Starost se odnosi na poslednji zapis opažanja. confirmed_at i confirmed_generation pripadaju istorijskoj potvrdi. Posle neuspelog preuzimanja applied_revision je null, exit_confirmed je false. Primer izvoda odgovora za simulaciju u karantinu

```json
{"desired_state":"running","observed_state":"orphaned","process_health":"unknown",
 "source":"simulation","reliable":false,"age_seconds":1.5,"runtime_generation":1,
 "applied_revision":null,"last_confirmed_state":"listening","last_confirmed_health":"healthy",
 "confirmed_at":"2026-12-15T12:00:00Z","confirmed_generation":1,"quarantined":true,
 "quarantine_reason":"identity","quarantine_since":"2026-12-15T12:00:04Z",
 "quarantine_generation":1,"exit_confirmed":false}
```

Razlozi su identity, backend, unconfirmed ili boot. OpenAPI generiše FastAPI iz Status modela. Start, Stop i Restart ostaju 501 za ovlašćene zahteve.

### 1B.2.4 · Izvor potvrde

Status.source može biti none, simulation ili systemd. Poslednji označava opažanje u epoch-u authority servisa, uključujući testove sa dvojnikom. Period je 5 s. Bez svežeg opažanja unutar 15 s status gubi reliable i exit_confirmed. Prethodna potvrda ostaje u last_confirmed poljima. POST start, stop i restart i dalje vraćaju HTTP 501 autorizovanom upravljaču. Nema javnog poziva za izdavanje dokaza ili prisilno oslobađanje karantina.

## Lab-only lifecycle (1B.2.5)

Samo u potvrđenom lab gostu: `POST /api/v1/channels/{id}/start|stop` vraća 202 `{operation_id, status_url}`. `Idempotency-Key` (UUID) je obavezan, `If-Match` za Start. 403 za slot različit od 01, 409 za nedozvoljen prelaz, 412 za staru reviziju, 428 bez zaglavlja. `GET /api/v1/operations/{id}` za status. Svuda drugde i za Restart ostaje 501. [OpenAPI](openapi.json).
