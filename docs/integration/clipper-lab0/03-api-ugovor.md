# 3. API ugovor za LAB-0A: šest GET endpointa

Sve rute osim zdravlja traže `Authorization: Bearer <token>`. Uloga `monitor` je dovoljna za sve ovde.

## 4. Šest endpointa (pretpostavljeni skup, vidi [README](README.md#pretpostavke-koje-treba-potvrditi))

| # | Ruta | Auth | Telo | Napomena |
|---|---|---|---|---|
| 1 | `GET /health/live` | ne | `{"status":"ok"}` | proces živ, ne dira bazu |
| 2 | `GET /health/ready` | ne | `{"status":"ready"}` | proverava bazu i tačan skup migracija. 503 ako ne |
| 3 | `GET /api/v1/channels` | monitor | lista `Channel` | slot 01 se bira po `slot == 1` |
| 4 | `GET /api/v1/channels/{id}` | monitor | `Channel`, zaglavlje `ETag` | isti sadržaj vraća `/configuration` |
| 5 | `GET /api/v1/channels/{id}/status` | monitor | `Status` | jedini izvor pouzdanosti |
| 6 | `GET /api/v1/channels/{id}/telemetry` | monitor | `{"available":false,"reason":"supervisor_not_connected"}` | uvek ovako u ovoj verziji. **Ne znači nulu.** |

Izvan LAB-0A: `/configuration` (duplikat 4), `/api/v1/operations/{id}` (vraća 501 van laboratorijskog gosta), sve rute koje menjaju stanje.

## 5. Odgovori

Fajlovi u [examples/](examples/) generisani su **stvarnim kodom aplikacije** (`control_plane.app`, pravi PostgreSQL 18.7 u privremenom kontejneru, lokalno, test `test_clipper_lab0a.py`), sa lažnim fixture-om: dva kanala, slot 1 i 2, bez izvora i bez gateway-a. To **nisu** odgovori iz laboratorijskog gosta. Oni se dobijaju tek u LAB-0A (korak 7 plana) istim alatom i objavljuju redigovano.

Redakcija: bilo koji `session=`, `token=`, `secret=`, `passphrase=` u tekstu se menja u `<redacted>`. UUID-ovi u primerima su fixture vrednosti.

Stvarno stanje gosta, iz dokaza Listener testa (20.12.2026), potvrđuje oblik istog odgovora: stopped, pouzdan, bez zakupa:

```
stopped reliable=True quar=False age=4.0 inactive pid=0 lease=0 ops=0 jobs=0 udp=0
{'desired_state': 'running', 'observed_state': 'listening', 'reliable': True, 'quarantined': False, 'process_health': 'healthy', 'runtime_generation': 3}
```

Primer `status` bez posmatranja (kanal nikad nije posmatran): [examples/status.json](examples/status.json). Polja: `desired_state`, `observed_state`, `process_health`, `source`, `reliable`, `age_seconds`, `runtime_generation`, `applied_revision`, `last_confirmed_*`, `quarantined`, `quarantine_*`, `exit_confirmed`.

## 6. Pravila pouzdanosti i zastarelosti

Engine sam odlučuje i Clipper to ne pogađa. Status je **pouzdan** samo ako je posmatranje sveže (poslednjih 15 s), pripada trenutnoj generaciji i hostu, Authority sesija drži bravu i nema karantina. U suprotnom Engine vraća `reliable=false`, `observed_state="unknown"`, `process_health="unknown"`, `applied_revision=null`.

Pravilo na strani Clipper-a (`classify` u probe-u, pokriveno testom):

| Uslov | Prikaz |
|---|---|
| `reliable=false` | **UNKNOWN**. Prikazati samo „nepoznato“. `last_confirmed_*` je istorija, ne trenutno stanje |
| `quarantined=true` | **UNKNOWN** (Engine već daje `observed_state="orphaned"`) |
| `age_seconds` je `null`, negativan ili > 15 | **STALE** |
| `reliable=true`, nije karantin, `age_seconds` ≤ 15 | **OK**, prikazati `observed_state` i `process_health` |

Dodatna pravila:

- Čitati najviše na 5 s i nikad češće od 2 s. Izmerena starost u Listener testu je bila 2 do 4 s, pa brže čitanje ne daje ništa novo (nije posebno merena učestalost osvežavanja).
- Dva uzastopna `STALE`/`UNKNOWN` čitanja ne smeju se pretvoriti u „zaustavljeno“. Odsustvo dokaza nije dokaz zaustavljenosti.
- 401, 403, 5xx i prekid veze su **greška čitanja**, nikad stanje kanala. Prikaz ostaje poslednji pouzdani sa oznakom starosti, pa posle 15 s postaje STALE.
- `telemetry.available=false` se prikazuje kao „nema telemetrije“, nikad kao 0 bitrate ili 0 gubitaka.
- `exit_confirmed=true` je jedini dokaz da je proces završen. `observed_state="stopped"` sam po sebi nije dovoljan za odluke o brisanju ili sličnom.

## 7. Matrica HTTP odgovora

Izvršeno lokalno (36 provera, sve OK; ćelije označene sa † važe po konstrukciji koda, jer je `identify` prva zavisnost svake rute, i nisu posebno probane; [matrix.json](examples/matrix.json) i [log testa](evidence/test-clipper-lab0a.log)). 

| Zahtev | Bez tokena | Pogrešan token | `monitor` |
|---|---|---|---|
| `GET /health/live` | 200 | 200 | 200 |
| `GET /health/ready` | 200 (503 ako baza/šema nisu spremne) | isto | isto |
| `GET /api/v1/channels` | 401 | 401 | 200 |
| `GET /api/v1/channels/{id}` | 401 | 401 | 200 |
| `GET .../status` | 401 | 401 | 200 |
| `GET .../telemetry` | 401 | 401 | 200 |
| isti, nepoznat UUID | 401† | 401† | **404** |
| isti, neispravan UUID (`not-a-uuid`) | 401† | 401† | **422** |
| `POST /api/v1/channels` | 401 | 401 | **403** |
| `PUT`/`PATCH .../configuration` | 401 | 401 | **403** |
| `POST .../start`, `/stop`, `/restart` | 401 | 401 | **403** |
| `DELETE .../{id}` | n/a | n/a | **405** (ruta ne postoji) |

401 nosi `WWW-Authenticate: Bearer` (po kodu, nije posebno proveravano). Ne postoji 403 za GET sa `monitor` tokenom, jer `monitor` sme sve GET rute. 403 na GET nije predviđen i smatra se kvarom konfiguracije. 503 ima telo `{"detail": "..."}` bez internih podataka (baza nedostupna, sukob transakcija ili nečitljiva sačuvana konfiguracija). Test `test_ready_is_503_when_the_database_is_unreachable` dokazuje 503 za `/health/ready` i za čitanje liste, dok `/health/live` ostaje 200.

Napomena (po kodu, nije posebno probano): mutacija na nepoznatom UUID-u sa `monitor` tokenom vraća isto 403, jer se uloga proverava pre pretrage.

## 8. Negativne autorizacione probe mutacija

Šest mutirajućih ruta × tri identiteta (monitor, bez tokena, pogrešan token) = 18 zahteva i DELETE. Očekivano: 403/401/401 i 405. **Ni jedna mutacija ne sme biti poslata tokenom koji sme da menja.** Probe koristi samo `monitor` token. Posle probe se `GET /channels/{id}` poredi sa stanjem pre probe: telo mora biti identično (revision, konfiguracija) i status čitljiv. Odstupanje je prekid LAB-0A i incident.

U LAB-0A se probe još dopunjuje čitanjem iz gosta: broj redova u `lifecycle.operations` ostaje isti (nema nove operacije), `schema_migrations` neizmenjen, zakup 0.
