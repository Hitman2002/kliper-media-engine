# Admin panel · API ugovor (Phase 2D.1)

Ugovor između Admin panela i Media Engine-a. Prvi deo opisuje ono što **već postoji** i što panel koristi. Drugi i treći deo su **predlog** za ono što backend još nema; panel ga nigde ne poziva u stvarnom režimu. Ovaj dokument ne menja Gateway, Authority, lifecycle ni DVR kod.

Izvor istine za postojeći API je [openapi.json](openapi.json) (proverava ga `frontend/tests/contract.test.ts`). Osnova: `39c73a1`; REST API se u odnosu na prethodnu osnovu nije menjao.

## 1. Postojeći API koji panel koristi

| Metod i putanja | Upotreba u panelu |
|---|---|
| `GET /api/v1/channels` | Lista deset slotova, polling na 4 s |
| `POST /api/v1/channels` | Kreiranje kanala (`slot` 1–10) |
| `PUT /api/v1/channels/{id}/configuration` | Izmena; sva javna polja, `If-Match: "<revision>"` |
| `POST /api/v1/channels/{id}/start`, `/stop` | Namera operatera; `Idempotency-Key`, `If-Match`; odgovor 202 |
| `GET /api/v1/operations/{id}` | Praćenje operacije, polling na 1,5 s |
| `GET /api/v1/channels/{id}/telemetry` | Danas uvek `available=false`, razlog `supervisor_not_connected` |
| `GET /health/live`, `/health/ready` | System health |

Pravila koja panel poštuje:

- **202 nije dokaz.** Odgovor 202 znači „operacija primljena“. Ishod se vidi tek iz operacije i opaženog stanja.
- **Željeno i opaženo stanje su odvojena polja** (`desired_state`, `observed_state`, `reliable`, `age_seconds`, karantin). Zastareo ili nepouzdan prikaz se označava, a kontrole se gase.
- **Nepoznat ishod** (nema odgovora, timeout, 5xx osim 501, nečitljivo telo) se nikad ne ponavlja automatski. Operater bira „Ponovi isti zahtev“ (isti ključ i revizija) ili „Proverio sam stanje“.
- **4xx i 501** su odbijeni zahtevi: ništa nije pokrenuto.
- **Tajne:** passphrase je write-only; API token ide samo u `Authorization` zaglavlje REST poziva i nikad u player, URL ili medijski zahtev.

## 2. Monitoring (predlog)

Princip: svako polje je ili vrednost, ili izričito `unavailable` sa razlogom. Panel ne zamenjuje nedostajuću vrednost nulom ni procenom. U kodu je to tip `Reading<T>` u `frontend/src/api/monitoring.ts`.

```json
{ "available": true,  "value": 5980 }
{ "available": false, "reason": "supervisor_not_connected" }
```

Razlozi koje panel prikazuje: `supervisor_not_connected`, `no_endpoint` (backend nema endpoint), `unsupported_payload`, `request_failed`, `signal_absent`. Svaki ima tekst za operatera.

### 2.1 `GET /api/v1/monitoring/channels`

Zamenjuje 10 poziva `/telemetry`. Dok ne postoji, panel poziva postojeći `/telemetry` po kanalu i prikazuje njegov odgovor.

```json
{
  "generated_at": "2026-12-19T10:00:00Z",
  "channels": [{
    "slot": 1,
    "signal": { "available": true, "value": "present" },
    "input_bitrate_kbps":  { "available": true, "value": 5980 },
    "output_bitrate_kbps": { "available": true, "value": 318 },
    "rtt_ms":              { "available": true, "value": 17.5 },
    "loss_percent":        { "available": true, "value": 0.03 },
    "retransmissions":     { "available": true, "value": 14 },
    "video": { "available": true, "value": { "width": 1920, "height": 1080, "fps": 25, "codec": "H.264" } },
    "audio_tracks": { "available": true, "value": [{ "index": 0, "codec": "AAC", "channels": 2, "language": "srp" }] },
    "uptime_seconds": { "available": true, "value": 3737 },
    "reconnects":     { "available": true, "value": 1 },
    "dvr":   { "available": true, "value": "recording" },
    "proxy": { "available": true, "value": "ready" },
    "alarms": { "available": true, "value": [
      { "code": "stale_telemetry", "severity": "warning", "message": "Telemetrija je zastarela.", "since": "2026-12-19T09:59:12Z" }
    ] }
  }]
}
```

Jedinice: bitrate u kb/s, RTT u ms, gubitak u procentima (0–100), `uptime_seconds` od početka tekuće sesije kanala, `reconnects` od početka sesije. `severity`: `warning` ili `critical`.

### 2.2 `GET /api/v1/monitoring/host`

```json
{
  "generated_at": "2026-12-19T10:00:00Z",
  "cpu_percent": { "available": true, "value": 34.2 },
  "ram_bytes":   { "available": true, "value": { "used": 32212254720, "total": 68719476736 } },
  "gpu_percent": { "available": true, "value": 22.0 },
  "vram_bytes":  { "available": true, "value": { "used": 5368709120, "total": 17179869184 } },
  "disk_bytes":  { "available": true, "value": { "used": 4100000000000, "total": 8000000000000 } }
}
```

`disk_bytes` je disk za DVR snimke. Za grafikone istorije predlog je `GET /api/v1/monitoring/host/history?metric=cpu&window=1h` sa nizom `{at, value}`; do tada su grafikoni samo u demo režimu.

### 2.3 `GET /api/v1/monitoring/sessions`

```json
{
  "dvr":   { "available": true, "value": [{ "id": "dvr-0001", "slot": 1, "started_at": "2026-12-19T08:58:00Z" }] },
  "proxy": { "available": true, "value": [{ "id": "proxy-1", "slot": 1, "started_at": "2026-12-19T09:30:00Z" }] }
}
```

### 2.4 Ostalo što panel traži od backend-a

| Potreba | Predlog | Stanje u panelu |
|---|---|---|
| Istorija grešaka i alarma | `GET /api/v1/monitoring/alerts?since=` | Prazno, „Nije dostupno“ |
| Audit log | `GET /api/v1/audit?limit=` (audit se već upisuje u bazu) | „Nije dostupno“ |
| Mreža (Mbit/s) | polje `network` u `monitoring/host` | Samo demo |
| Zdravlje supervisora, media servera, skladišta | `GET /health/components` | „Nema health API“ |
| Uloga prijavljenog korisnika | `GET /api/v1/me` | Saznaje se tek iz 403 |

## 3. Playback (predlog)

Player prima samo kratkotrajan URL („tiket“), nikad administratorski token. Traži se isključivo **Proxy** prikaz; originalni video se u pregledaču ne koristi.

### 3.1 `POST /api/v1/channels/{id}/playback`

Telo: `{ "kind": "proxy-live" }` ili `{ "kind": "proxy-dvr", "session_id": "dvr-0001" }`. Zahteva administratorski token (`Authorization`).

```json
{
  "url": "https://engine.example/play/1797712404.9e502b3d/ch01/live.m3u8",
  "expires_at": "2026-12-19T10:01:00Z",
  "live": true
}
```

Zahtevi koje backend treba da ispuni da bi panel radio:

1. **Potpis u putanji, ne u upitu.** Segmenti se razrešavaju relativno u odnosu na playlist; potpis u putanji (`/play/<expiry>.<sig>/…`) nasleđuju svi segmenti. Potpis u `?query` ne bi stigao do segmenata.
2. **Rok trajanja** reda minuta (panel obnavlja kad ostane 25 % roka, najmanje 3 s ranije). Istek se prijavljuje kao HTTP 403 ili 410.
3. **Bez kolačića i bez `Authorization`** za medijske zahteve. Isto poreklo kao panel ili tačno podešen CORS za `GET`.
4. `Cache-Control: no-store` za live playlist.
5. Greške tiketa: `404` nepoznat kanal ili snimak, `409` Proxy nije spreman (`proxy_not_ready`), `503` privremeno. Panel ih prikazuje kao „nije dostupno“ bez automatskog ponavljanja, osim za mrežne greške i 5xx (ograničeno ponavljanje).

### 3.2 Ponašanje playera

```mermaid
stateDiagram-v2
    [*] --> loading: otvaranje
    loading --> connecting: tiket izdat
    loading --> unavailable: no_endpoint / proxy_not_ready / not_found
    loading --> reconnecting: zahtev za tiket nije uspeo
    connecting --> playing: prvi kadar
    playing --> buffering: waiting
    buffering --> playing: playing
    playing --> paused: pause
    paused --> playing: play
    playing --> playing: obnova tiketa (bez promene stanja)
    playing --> reconnecting: mrežna greška ili 401/403/410
    connecting --> reconnecting: mrežna greška
    reconnecting --> connecting: novi tiket, back-off 1/2/4/8 s
    reconnecting --> error: više od 4 uzastopna neuspeha
    playing --> error: nepopravljiva greška medija
    error --> loading: Pokušaj ponovo
    unavailable --> loading: Pokušaj ponovo
```

Obnova tiketa za live zamenjuje HLS instancu; za snimak čuva poziciju. Izmereno u Chromium-u sa rokom od 12 s kroz više obnova: najduže zamrzavanje slike 96 ms, bez 403 odgovora.

### 3.3 Mock adapter

`MockPlaybackApi` izdaje potpisane URL-ove nad sintetičkim HLS-om. Dev server (`scripts/synthetic-live.ts`) proverava potpis i rok, pa su istek i obnova stvarni, a ne simulirani u pregledaču. Označen je izvorom `fixture` i player prikazuje „SINTETIČKI SIGNAL“. `?fixture-ttl=<s>` skraćuje rok (5–600 s) za posmatranje obnove.

Stvarni režim koristi `UnavailablePlaybackApi`: ne šalje nikakav zahtev, a pločica kaže „Preview nije dostupan“. Test signal se prikazuje samo na izričit klik i uvek je označen.

## 4. Mermaid · tok podataka

```mermaid
flowchart LR
    subgraph Browser
        Pages[Stranice] --> Engine[EngineProvider]
        Engine --> Control[ControlApi]
        Engine --> Mon[MonitoringApi]
        Engine --> Play[PlaybackApi]
        Pages --> Player[Player + hls.js]
        Play -- samo URL, bez tokena --> Player
    end
    Control -->|REST API| Http[HttpControlApi]
    Control -->|DEMO| MockC[MockControlApi]
    Mon -->|REST API| HttpM[HttpMonitoringApi<br/>telemetry po kanalu,<br/>ostalo: unavailable]
    Mon -->|DEMO| MockM[MockMonitoringApi]
    Play -->|REST API| Un[UnavailablePlaybackApi<br/>nema endpointa]
    Play -->|DEMO i test signal| MockP[MockPlaybackApi<br/>potpisani fixture URL]
    Http --> API[Control plane]
    HttpM --> API
    Player -->|potpisani URL| Media[Proxy HLS<br/>predlog, ne postoji]
    Player -->|fixture| Synth[Sintetički HLS + provera potpisa]
```
