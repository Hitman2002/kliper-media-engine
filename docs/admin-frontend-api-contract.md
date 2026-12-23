# Admin panel · API ugovor (Phase 2D.1 i 2D.2)

Ugovor između Admin panela i Media Engine-a. Prvi deo opisuje ono što **već postoji** i što panel koristi. Drugi i treći deo su **predlog** za ono što backend još nema; panel ga nigde ne poziva u stvarnom režimu. Ovaj dokument ne menja Gateway, Authority, lifecycle ni DVR kod.

Izvor istine za postojeći API je [openapi.json](openapi.json) (proverava ga `frontend/tests/contract.test.ts`). Osnova: `0bdcd64` (PR #15 mergeovan); REST API se u odnosu na `ab09fc3` nije menjao.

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
- **Granica odgovora (Phase 2D.2.3).** Svaki uspešan odgovor kontrolnog sloja prolazi strogu runtime validaciju u `api/validate.ts` pre nego što uđe u aplikacioni model (TypeScript tipovi se ne uzimaju kao dokaz). `channel.id`, `operation_id`, `operation.id` i `operation.channel` moraju biti UUID; demo i fixture identifikatori (`op-123`, `ch-1`) se u API režimu odbijaju. Provera ostalih polja: `slot` 1–10, `revision` ceo broj ≥ 0, `configuration` (ime ≤ 80 bez kontrolnih znakova, `mode`/`stream_id_policy` iz liste, IPv4 `bind_host`, portovi i `latency_ms` u opsegu, CIDR liste), `status` (stanja kao kratki kodovi, `desired_state` i `source` iz liste, vremena ISO, `quarantine_reason` samo kratak kod), stanje operacije iz `queued/claimed/running/failed/succeeded/superseded`, `action` `start|stop`. Lista kanala se odbacuje u celini ako je jedna stavka neispravna ili se ponavlja `id`/`slot`; odgovor za drugi `id` nego što je traženo se odbacuje. `status_url` se ne koristi (gradi se iz UUID-a). Neispravan odgovor postaje kontrolisana greška „Odgovor servisa nije prepoznat." sa ishodom `unknown`; Start čiji odgovor nema ispravan `operation_id` ostaje u stanju „ishod nepoznat" bez automatskog ponavljanja, bez praćenja i bez identifikatora u storage-u. U `sessionStorage` (samo API režim) ključ kanala, `key` (Idempotency-Key) i `operationId` moraju biti UUID; ostalo se pri učitavanju uklanja, a prihvaćena operacija sa neispravnim identifikatorom ostaje kao „ishod nepoznat".
- **Serverske greške su fail-closed** (Phase 2D.2.2). Telo odgovora se ne prikazuje i ne čuva. Na ekran i u `sessionStorage` ide samo tekst sa zatvorene liste: (1) poznata `detail` poruka kontrolnog sloja (tačno poklapanje) kao fiksni prevod, (2) stavka validacije kao `<poznato polje>: <kategorija>` (polja i kategorije su fiksne liste; `msg`, `input` i nepoznati elementi putanje se odbacuju), (3) opšta poruka statusa (`Greška servisa (HTTP n).` ili fiksni tekst za 4xx/5xx koje panel poznaje). JSON, i više puta serijalizovan ili ugnježden, parsira se samo da bi se našle ove stavke; nepoznat, nevalidan ili neproverljiv sadržaj (jednostruki navodnici, Python repr, običan tekst, URL, Bearer, passphrase) se odbacuje bez pokušaja prepoznavanja tajne. 401 nikad ne prikazuje telo. Greška koja nije `ApiError` prikazuje se kao „Neočekivana greška.". `ApiError` čiji tekst nije sa liste dobija opštu poruku statusa. Sačuvana operacija (`sessionStorage`) gradi se samo od poznatih polja: stanje iz `queued/claimed/running/failed/succeeded/superseded`, UUID identifikator i poruka koja prolazi `isControlled`; stariji snapshot se pri učitavanju isto čisti.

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
2. **Rok trajanja** ne kraći od 5 s u trenutku prijema, a razumno reda minuta (panel obnavlja kad ostane 25 % roka, najmanje 3 s ranije, ali nikad ređe od jednog zahteva u sekundi). Tiket sa kraćim rokom panel odbija kao `too_short` (vidi 3.2). Istek se prijavljuje kao HTTP 403 ili 410.
   - **Sat:** `expires_at` je apsolutno vreme, a panel ga poredi sa satom pregledača. Pomeren sat pregledača može istinit tiket da prikaže kao istekao ili prekratak. Predlog je da odgovor nosi i relativni rok (`expires_in_s`) ili trenutak izdavanja na strani servera, da panel ne zavisi od sinhronizacije satova. Dok toga nema, panel ne pretpostavlja nikakav podrazumevani TTL: veruje samo `expires_at`.
3. **Bez kolačića i bez `Authorization`** za medijske zahteve. Isto poreklo kao panel ili tačno podešen CORS za `GET`.
4. `Cache-Control: no-store` za live playlist.
5. **Tiket je tajna.** URL i parametri sesije (npr. MediaMTX `session`) mogu biti prenosiva dozvola: ko ih ima, može da preuzme tok. Zato panel tiket ne upisuje u `sessionStorage`/`localStorage`, URL i potpis uklanja iz poruka o grešci, i ne pretpostavlja da je sesija vezana za klijenta ni da ima određen TTL, dok backend ne potvrdi stvarni ugovor (TTL, vezivanje, opoziv). Backend treba da potvrdi da li je sesija jednokratna, vezana za IP ili ponovo upotrebljiva i da li se može opozvati.
6. Greške tiketa: `404` nepoznat kanal ili snimak, `409` Proxy nije spreman (`proxy_not_ready`), `503` privremeno. Panel ih prikazuje kao „nije dostupno“ bez automatskog ponavljanja, osim za mrežne greške i 5xx (ograničeno ponavljanje).

### 3.2 Ponašanje playera

Životni ciklus vodi `PlaybackSession` (`frontend/src/components/playbackSession.ts`), obična klasa bez Reacta, pa se celo stanje testira determinističkim satom. `Player` samo prikazuje stanje.

Pravila (Phase 2D.2, zatvaraju nalaze UI-1 i UI-2):

| Pravilo | Vrednost | Test |
|---|---|---|
| Najmanji dozvoljeni rok tiketa pri prijemu | 5 s (`MIN_TICKET_MS`); kraći, istekao ili neispravan tiket se odbija i ne kači se na HLS | `playback-reliability.test.tsx`, `playback.spec.ts` |
| Najmanji razmak između dva zahteva za URL | 1 s (`RENEW.minGapMs`) | isto |
| Najviše jedan zahtev u letu | tiha obnova ne pokreće drugi zahtev; ponovno povezivanje zamenjuje tihu obnovu i prekida je | isto |
| Rok jednog zahteva | 8 s; tiha obnova odustaje 0,5 s pre isteka važećeg URL-a | isto |
| Ponovni pokušaji | najviše 4, back-off 1/2/4/8 s; važi i za tihu obnovu i za ponovno povezivanje | isto |
| Neuspela tiha obnova | stari stream se zadržava dok je njegov URL važeći; obnova se ponavlja unutar tog roka | isto |
| Istek bez zamene | tek tada se stream gasi: stanje „Ponovno povezivanje", pa „Greška" posle 4 neuspeha | isto |
| Zatvaranje ili promena kanala | prekida zahtev, briše sve tajmere, uništava stream, `removeAttribute('src')`, `load()` | `player.test.tsx`, `playback-reliability.test.tsx`, `playback.spec.ts` |

Neispravan tiket (`invalid`), već istekao (`expired`) i prekratak (`too_short`) tretiraju se kao neuspeo zahtev sa porukom koja ne sadrži URL.

```mermaid
stateDiagram-v2
    [*] --> loading: otvaranje
    loading --> connecting: tiket važi (>= 5 s)
    loading --> unavailable: no_endpoint / proxy_not_ready / not_found
    loading --> reconnecting: zahtev nije uspeo, istek vremena ili neispravan, istekao, prekratak tiket
    connecting --> playing: prvi kadar
    playing --> buffering: waiting
    buffering --> playing: playing
    playing --> paused: pause
    paused --> playing: play
    playing --> playing: tiha obnova uspela (zamena streama)
    playing --> playing: tiha obnova nije uspela, stari URL još važi (ponovni pokušaj unutar roka)
    playing --> reconnecting: stari URL istekao bez zamene, ili mrežna greška 401/403/410
    connecting --> reconnecting: mrežna greška
    reconnecting --> connecting: novi tiket, back-off 1/2/4/8 s
    reconnecting --> error: više od 4 neuspeha
    playing --> error: nepopravljiva greška medija
    error --> loading: Pokušaj ponovo
    unavailable --> loading: Pokušaj ponovo
```

Obnova uspešnog tiketa za live zamenjuje HLS instancu; za snimak čuva poziciju. Izmereni rezultati su u [admin-frontend.md](admin-frontend.md#phase-2d2--pouzdanost-playbacka).

### 3.3 Budući stvarni Playback API: relativni TTL (zahtev, nije implementirano)

Trenutni fixture ugovor nosi apsolutno `expires_at`, a panel ga poredi sa satom pregledača (`Date.now()`). To je **poznato ograničenje**: pomeren sat pregledača može da prikaže važeći tiket kao istekao ili prekratak, i obrnuto. Panel zato ne pretpostavlja nikakav TTL. Ovaj odeljak opisuje šta stvarni API treba da pruži; ne uvodi novi endpoint, a kod se menja tek kad endpoint postoji.

Zahtev prema odgovoru za izdavanje tiketa (dodatna polja uz postojeći `url` i `live`):

| Polje | Značenje |
|---|---|
| `ttl_ms` | preostalo vreme važenja u trenutku kad je server poslao odgovor, ceo broj milisekundi |
| `max_ttl_ms` | gornja granica koju backend garantuje za ovu vrstu tiketa; klijent odbija tiket čiji je `ttl_ms` veći od nje ili nije ceo broj > 0 |

Pravila klijenta:

1. **Monotona lokalna referenca.** Rok se računa od `performance.now()` (ne menja se kad se promeni sat), a `Date.now()` ostaje samo za prikaz.
2. **Konzervativno uračunavanje trajanja zahteva.** Klijent uzima trenutak slanja zahteva `t_sent`, a ne trenutak prijema odgovora. Server je izdao tiket posle `t_sent`, pa je `valid_until = t_sent + min(ttl_ms, max_ttl_ms) − sigurnosna_rezerva` uvek najviše onoliko koliko tiket zaista traje. Trajanje zahteva (i mrežno kašnjenje u oba pravca) tako ulazi u račun bez pretpostavke o njegovoj dužini.
3. **Sigurnosna rezerva** (predlog 500 ms) pokriva razliku u brzini sata i zaokruživanje.
4. Ostala pravila ostaju: tiket sa preostalim rokom pod 5 s se odbija (`too_short`), najmanji razmak zahteva 1 s, jedan zahtev u letu, najviše 4 pokušaja.
5. `expires_at` se i dalje može slati za prikaz i dijagnostiku, ali se ne koristi za odluke.

Backend treba da potvrdi: vrednosti `ttl_ms` i `max_ttl_ms`, da li je sesija vezana za klijenta, da li je jednokratna i da li se može opozvati. Isti problem sata važi za `observed_at_us` u monitoring snapshot-u (odeljak 4); stoga i za njega treba relativno `age_ms`.

Promena u panelu kad API postoji je na jednom mestu: `checkTicket` (`api/ticket.ts`) pretvara tiket u `validUntil` na monotonoj skali, a `PlaybackSession` koristi samo tu vrednost.

### 3.4 Mock adapter

`MockPlaybackApi` izdaje potpisane URL-ove nad sintetičkim HLS-om. Dev server (`scripts/synthetic-live.ts`) proverava potpis i rok, pa su istek i obnova stvarni, a ne simulirani u pregledaču. Označen je izvorom `fixture` i player prikazuje „SINTETIČKI SIGNAL“. Za posmatranje u **demo režimu** (u API režimu se ovi parametri ignorišu i nema test kuke na `window`): `?fixture-ttl=<s>` skraćuje rok (1–600 s; ispod 5 s player tiket odbija), `?fixture-fail-after=<n>` čini da svaki zahtev posle n-tog tiketa ne uspe, `?fixture-delay=<ms>` usporava odgovor. To je ubacivanje grešaka samo u fixture adapteru; stvarni režim ga nema.

Stvarni režim koristi `UnavailablePlaybackApi`: ne šalje nikakav zahtev, a pločica kaže „Preview nije dostupan“. Test signal se prikazuje samo na izričit klik i uvek je označen.

## 4. Proxy monitoring snapshot (prihvaćen ugovor, bez endpointa)

Izvor: [`proxy/prep/monitor.schema.json`](../proxy/prep/monitor.schema.json) i primer [`monitor.json`](../proxy/prep/monitor.json) (Contract 2.0, PR #22). Ne postoji endpoint koji ih služi, pa **nijedan ekran ne prikazuje te podatke u stvarnom režimu**; panel ima samo ulaznu validaciju (`frontend/src/api/proxy-snapshot.ts`, `semantic.ts`) i testove nad primerom iz repozitorijuma.

Šema je strukturna. Potrošač dodatno proverava (sve pri neuspehu daje „n/d" sa razlogom, nikad vrednost):

| Provera | Razlog u panelu |
|---|---|
| Nepoznato ili nedostajuće polje, pogrešan tip, verzija različita od 1.0 / 2.0 | `invalid_payload` |
| Negativni, necelobrojni ili nemoguće veliki brojevi (bitrate, FPS, CPU, brojači, bajtovi); bitrate iznad 10 Gbit/s, RTT iznad 60 s | `invalid_payload` |
| Obrnut, prazan ili preklopljen opseg gubitaka, opseg iza `last_sequence`, više od 128 opsega | `invalid_payload` |
| `shared_used_bytes` iznad `shared_limit_bytes`, limit 0, `pending_bytes` iznad limita | `invalid_payload` |
| `nvdec = true` uz `backend = cpu` | `invalid_payload` |
| `confirmed_end` bez `confirmed + dropped = last_sequence + 1` (ili 0 bez parova) | `invalid_payload` |
| `observed_at_us` u budućnosti (više od 5 s), `last_ack_us` posle posmatranja, mere po prozoru uz `window_ms = 0` | `invalid_payload` |
| Snapshot stariji od `max(15 s, 3 × window_ms)` | `stale` |
| Unazad: `observed_at_us`, `proxy_generation`, `reconnects`; smanjenje `ack.confirmed`, `ack.retries`, `dropped` u istoj generaciji | `out_of_order` |

Praćenje redosleda je po paru kanal i sesija snimanja; odbijen snapshot ne postaje nova osnova. `failure` prolazi kroz redakciju i skraćuje se na 120 znakova. GPU procenat i VRAM važe za uređaj, ne za kanal, pa se ne pripisuju pojedinačnom kanalu. Pojedinačni gateway brojevi (bitrate, RTT, brojači, procenti) imaju iste granice u `semantic.ts`.

Pretpostavke koje backend treba da potvrdi: izvor `observed_at_us` i njegov sat u odnosu na sat pregledača (isti problem kao `expires_at`), putanja endpointa i njegov autorizacioni model.

## 5. Mermaid · tok podataka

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
