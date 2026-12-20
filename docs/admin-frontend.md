# Administratorski panel · Phase 2A i 2D.1

Web panel Engine-a za deset kanala, u `frontend/`. API ugovor za metrike i playback: [admin-frontend-api-contract.md](admin-frontend-api-contract.md). Koristi postojeći [REST API](api-contract.md) gde postoji, a ostalo je mock ili je označeno kao nedostupno. Panel ne menja backend i ne pokreće medijske procese.

## Tehnologija

React 19 i TypeScript uz Vite, `hls.js` (light) za reprodukciju, čist CSS sa promenljivama za tamnu i svetlu temu. Bez UI i chart biblioteke. Testovi: Vitest, Testing Library i Playwright. Verzije su pinovane u `package.json` i `package-lock.json`.

Razlog: backend je JSON API bez server-side prikaza, panel je interna aplikacija bez SEO potreba, a statički build se može poslužiti sa istog porekla kao API.

## Dva režima

| Podatak | DEMO režim | REST API režim |
|---|---|---|
| Kanali, konfiguracija, status, operacije | Mock u memoriji | Stvarni API |
| Health | Mock | `/health/live`, `/health/ready` |
| Signal, ulazni i izlazni bitrate, RTT, gubici, retransmisije, video, audio trake, rad kanala, reconnect, DVR i proxy status, alarmi | `MockMonitoringApi` | „n/d“ sa razlogom (`/telemetry` vraća `available=false`) |
| Proxy Live preview | Potpisani fixture URL nad sintetičkim HLS-om | Nedostupan (`UnavailablePlaybackApi`); test signal samo na izričit klik, označen |
| DVR stranica i Proxy DVR playback | Mock | Isti mock i fixture playback, sa oznakom SIMULACIJA; imena su „Demo kanal N“ |
| Opis, izlazi, preview, proxy, DVR i arhiva kanala | Mock, izmenljivo | Zaključano, ništa se ne šalje |
| CPU, RAM, GPU, VRAM, disk, aktivne DVR i Proxy sesije | Mock | „n/d“ (`no_endpoint`) |
| Mreža, audit, istorija grešaka | Mock | „Nije dostupno“ |

## Lokalno pokretanje

Potrebni su Docker i host `ffmpeg` sa `libx264` (samo za test signal). Node se ne instalira na host. Sve komande se izvršavaju iz `frontend/`.

```bash
node() { docker run --rm -it --network host --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e KLIPER_API_URL -v "$PWD/..:/repo" -w /repo/frontend node:22-bookworm-slim "$@"; }

./scripts/make-synthetic-hls.sh      # jednom; izlaz u public/synthetic/ se ne commituje
node npm ci
node npm run dev                     # http://127.0.0.1:5173
```

Za demo režim backend nije potreban: **Otvori demo režim**.

### Sa stvarnim API-jem

U drugom terminalu:

```bash
./scripts/dev-api.sh                 # API na 127.0.0.1:18081, token u ~/.local/state/kliper-admin-dev/token
```

Skripta pravi venv van repozitorijuma i privremeni PostgreSQL kontejner (label `io.kliper.admin-dev`, loopback, tmpfs), a pri izlasku briše samo njega. Portovi se menjaju sa `KLIPER_DEV_API_PORT` i `KLIPER_DEV_PG_PORT`; za drugi API port postaviti `KLIPER_API_URL` pre `npm run dev`. Start i Stop vraćaju 501 (panel to prikazuje kao „ništa nije pokrenuto“).

`./scripts/dev-api.sh --queue-lifecycle` ubacuje zamenu za `LabGate` i jedan red u `lifecycle.host`, pa slot 01 prima Start/Stop sa 202. Supervisor ne radi: operacija ostaje `queued`, ništa se ne pokreće. Samo za razvoj panela.

API nema CORS zaglavlja, pa `vite` prosleđuje `/api` i `/health`. Posluživanje u produkciji (reverse proxy na istom poreklu, TLS, CSP) nije deo ove faze.

## Testovi

```bash
node npm run test                                  # unit, komponentni, player, monitoring i OpenAPI ugovor
node npm run build
./scripts/e2e.sh                                   # Playwright, demo režim
KLIPER_E2E_TOKEN="$(cat ~/.local/state/kliper-admin-dev/token)" KLIPER_API_URL=http://127.0.0.1:18081 \
  ./scripts/e2e.sh                                 # uz pokrenut dev-api.sh --queue-lifecycle
```

`e2e.sh` koristi `vite preview` na build-u, zato prvo `build`. API test očekuje praznu bazu (nov `dev-api.sh`). Screenshotovi idu u `test-results/screenshots`; za obnovu dokaza postaviti `KLIPER_SCREENSHOTS=../docs/evidence/admin-frontend/screenshots`. [CI](../.github/workflows/frontend-ci.yml) pokreće unit testove, build i demo e2e.

## Ponašanje prema API-ju

- **202 nije pokretanje.** Panel prikazuje operation ID i stanje operacije; „Pokrenut“ je željeno stanje, a opaženo stanje dolazi iz `status`.
- **Idempotency-Key** je nov UUID po nameri operatera. **If-Match** ide uz PUT i Start.
- **Nepoznat ishod** (mreža, timeout, 5xx osim 501) ne ponavlja se automatski. Start i Stop kanala se blokiraju dok operater ne izabere „Ponovi isti zahtev“ (isti ključ i revizija) ili „Proverio sam stanje“. Praćenje preživljava ponovno učitavanje kartice.
- **Polling:** kanali na 4 s, operacije na 1,5 s, bez preklapanja. Neuspelo osvežavanje označava prikaz kao zastareo i gasi kontrole.
- **412** zadržava unos operatera i nudi učitavanje nove revizije.
- **Karantin** gasi Start; panel nema prisilno oslobađanje. Stop pita za potvrdu.
- **Tajne:** passphrase je write-only i nikad se ne učitava. API token je u `sessionStorage` (do zatvaranja kartice), šalje se samo u `Authorization` zaglavlju.

## Struktura i komponente

| Putanja | Odgovornost i javni interfejs | Testovi |
|---|---|---|
| `src/api/types.ts` | Tipovi ugovora i `ControlApi` | `contract.test.ts` |
| `src/api/http.ts`, `errors.ts` | `HttpControlApi`, `ApiError` sa ishodom `rejected` ili `unknown` | `http.test.ts` |
| `src/api/monitoring.ts` | `Reading<T>` (vrednost ili `unavailable` sa razlogom), `ChannelMetrics`, `HostMetrics`, `ActiveSessions`, `MonitoringApi` | `monitoring.test.ts` |
| `src/api/http-monitoring.ts` | Stvarni režim: samo `/telemetry` po kanalu; ostalo `unavailable`; ne veruje nepoznatom obliku | `monitoring.test.ts`, `ui.test.tsx` |
| `src/api/playback.ts` | `PlaybackApi`, `PlaybackTicket`, `PlaybackUnavailable`, `UnavailablePlaybackApi`; samo Proxy | `player.test.tsx` |
| `src/api/extras.ts` | `ExtrasApi`: DVR sesije, postavke, istorija, audit (samo mock) | `ui.test.tsx` |
| `src/api/mock/` | `MockControlApi`, `MockExtrasApi`, `MockMonitoringApi`, `MockPlaybackApi` (potpisani fixture URL, `signing.ts`) | `domain.test.ts`, `monitoring.test.ts`, `player.test.tsx` |
| `src/domain/channelStatus.ts` | `processIndicator`: karantin, zastarelo, nepouzdano | `domain.test.ts` |
| `src/domain/lifecycle.ts` | `submit`, `poll`, `canRequest` | `domain.test.ts` |
| `src/domain/configForm.ts` | `toForm`, `validate`, `toWrite` prema `models.py` | `domain.test.ts`, `contract.test.ts` |
| `src/domain/format.ts` | Prikaz slota, vremena i veličine | posredno |
| `src/state/engine.tsx` | `EngineProvider`, `useEngine`: kanali, operacije, izbor providera | `ui.test.tsx` |
| `src/state/usePoll.ts`, `session.ts` | Sekvencijalni polling i izbor konekcije | `ui.test.tsx` |
| `src/components/Player.tsx` | Proxy HLS player: traži tiket, obnavlja ga pre isteka, ponovo se povezuje (back-off 1/2/4/8 s, najviše 4), stanja loading, connecting, playing, paused, buffering, reconnecting, unavailable, error; oslobađa sve pri zatvaranju | `player.test.tsx`, `demo.spec.ts` |
| `src/components/hlsEngine.ts` | `attachHls`: jedina tačka sa hls.js; bez `xhrSetup`, pa nijedno zaglavlje ne ide uz medijske zahteve | `player.test.tsx` (zamena), `demo.spec.ts` |
| `src/components/Preview.tsx` | Kada kanal sme da prikaže Proxy preview | `ui.test.tsx` |
| `src/components/ChannelTile.tsx`, `LifecycleControls.tsx` | Pločica kanala i Start/Stop sa operacijom | `ui.test.tsx` |
| `src/components/ConfigForm.tsx`, `ExtrasForm.tsx` | Stvarna konfiguracija i mock postavke | `ui.test.tsx`, `api.spec.ts` |
| `src/components/Layout.tsx`, `ui.tsx` | Navigacija, tema, `Badge`, `MockNotice`, `Unavailable` | `demo.spec.ts` |
| `src/components/TrendChart.tsx` | Jedna serija, hover i tabela | `demo.spec.ts` |
| `src/pages/` | Connect, Dashboard, Channels, ChannelDetail, Dvr, Monitoring | `ui.test.tsx`, `e2e/` |
| `scripts/` | Sintetički HLS, live playlist plugin sa proverom potpisa, `dev-api.*`, `e2e.sh` | `player.test.tsx`, `e2e/` |

## Arhitektura

Dijagram toka podataka i stanja playera je u [API ugovoru](admin-frontend-api-contract.md#4-mermaid--tok-podataka). Kratko:

```mermaid
flowchart LR
    UI[Stranice] --> E[EngineProvider]
    E --> C[ControlApi: REST ili mock]
    E --> M[MonitoringApi: telemetry ili mock]
    E --> P[PlaybackApi: nedostupan ili fixture]
    P -- samo URL --> Pl[Player + hls.js]
    C --> API[Control plane] --> DB[(PostgreSQL)]
```

## Ograničenja i potrebni API-ji

Obnova tiketa zamenjuje HLS instancu (kratak rebuffer; izmereno 96 ms u Chromium-u). Panel nije proveren sa stvarnim kanalima, gateway-em ni supervisor-om, niti u Firefox-u i Safari-ju. Deset istovremenih playera provereno je samo sa istim malim sintetičkim izvorom; opterećenje sa stvarnim proxy streamovima nije mereno.

Da bi mock zamenili stvarni podaci, backend treba da izloži ono što opisuje [API ugovor](admin-frontend-api-contract.md): Proxy playback tiket, monitoring po kanalu, host metrike i aktivne sesije, plus DVR sesije i komande, opis/izlaze/proxy/DVR postavke, istoriju grešaka, audit i ulogu prijavljenog korisnika (panel je sada saznaje tek iz 403). Proxy (PR #14) je u osnovi kao biblioteka bez REST ili playback endpointa, a DVR (PR #16) nije preuzet, pa su Proxy preview i Proxy DVR playback samo fixture/mock.

Nalaz pri integraciji: u laboratorijskom profilu, dok supervisor nikad nije upisao `lifecycle.host`, Start/Stop vraća 404 „Channel not found“ (`STRICT` upit u `lifecycle.enqueue_operation`). Backend nije menjan.

## Screenshotovi

Demo režim koristi izmišljene podatke. Slike 20–24 i 27–29 su iz REST API režima sa privremenom bazom (deset kanala, pet Caller i pet Listener). [Sve slike](evidence/admin-frontend/screenshots/).

| Stranica | Slika |
|---|---|
| Prijava | [01](evidence/admin-frontend/screenshots/01-connect.png) |
| Pregled 10 (tamna, svetla), 4, 1 | [02](evidence/admin-frontend/screenshots/02-dashboard-10-dark.png) · [03](evidence/admin-frontend/screenshots/03-dashboard-10-light.png) · [04-4](evidence/admin-frontend/screenshots/04-dashboard-4.png) · [04-1](evidence/admin-frontend/screenshots/04-dashboard-1.png) |
| Kanali, detalj, novi | [05](evidence/admin-frontend/screenshots/05-channels.png) · [06](evidence/admin-frontend/screenshots/06-channel-detail.png) · [24](evidence/admin-frontend/screenshots/24-api-channel-new.png) |
| Lifecycle | [07](evidence/admin-frontend/screenshots/07-lifecycle-accepted.png) · [20](evidence/admin-frontend/screenshots/20-api-channel-queued.png) |
| DVR | [08](evidence/admin-frontend/screenshots/08-dvr.png) |
| CPU, RAM, GPU, disk, mreža | [09](evidence/admin-frontend/screenshots/09-cpu.png) · [10](evidence/admin-frontend/screenshots/10-ram.png) · [11](evidence/admin-frontend/screenshots/11-gpu.png) · [12](evidence/admin-frontend/screenshots/12-disk.png) · [13](evidence/admin-frontend/screenshots/13-network.png) |
| SRT, sesije, upozorenja, health, audit | [14](evidence/admin-frontend/screenshots/14-srt.png) · [15](evidence/admin-frontend/screenshots/15-sessions.png) · [16](evidence/admin-frontend/screenshots/16-alerts.png) · [17](evidence/admin-frontend/screenshots/17-health.png) · [18](evidence/admin-frontend/screenshots/18-audit.png) |
| Uzak ekran | [19](evidence/admin-frontend/screenshots/19-mobile.png) |
| Player: ponovno povezivanje, greška | [25](evidence/admin-frontend/screenshots/25-player-reconnecting.png) · [26](evidence/admin-frontend/screenshots/26-player-error.png) |
| API režim: servis nedostupan, health pao, SRT n/d | [27](evidence/admin-frontend/screenshots/27-api-service-unreachable.png) · [28](evidence/admin-frontend/screenshots/28-api-health-down.png) · [29](evidence/admin-frontend/screenshots/29-api-srt-unavailable.png) |
| API režim: pregled, health, nedostupno | [21](evidence/admin-frontend/screenshots/21-api-dashboard.png) · [22](evidence/admin-frontend/screenshots/22-api-health.png) · [23](evidence/admin-frontend/screenshots/23-api-unavailable.png) |

## Phase 2D.1 · integracija i prijemni testovi

Grana je spojena sa integracionom osnovom `39c73a1` običnim merge-om (bez force push-a). DVR izmene iz PR #16 nisu preuzete.

| Zahtev | Provera |
|---|---|
| Deset kanala u panelu | `api.spec.ts`: slot 1 i 2 kroz formu, slotovi 3–10 kroz REST, deset pločica, pet Caller i pet Listener; `demo.spec.ts` |
| Caller i Listener konfiguracija | `ui.test.tsx` (tačno telo zahteva, odbijanje Caller-a bez hosta), `api.spec.ts` protiv stvarnog API-ja |
| Start/Stop nad izolovanim API-jem | `api.spec.ts`: Start i Stop ostaju `queued`; željeno i opaženo stanje odvojeno |
| Promena statusa i greška | `ui.test.tsx` (nepoznat ishod, 501, 503); `api.spec.ts`: prekinut `/channels` gasi kontrole i prikazuje „nisu aktuelni“, `/health/ready` 503 daje „Nedostupno“ |
| Metrika bez izmišljanja | `monitoring.test.ts`, `ui.test.tsx`: u API režimu svako polje je „n/d“ sa razlogom i bez cifara |
| Proxy preview i oporavak playera | `player.test.tsx` (obnova, 403, back-off, granica pokušaja, nedostupno), `demo.spec.ts` (stvarni 403 odgovori, obnova pri roku 12 s, trajna greška sa „Pokušaj ponovo“) |
| Bez curenja resursa | `player.test.tsx`: 25 otvaranja i zatvaranja, nula otvorenih handle-ova i tajmera, prekinut zahtev; `demo.spec.ts`: posle šest krugova playera nijedan `MediaSource` blob nije ostao |
| Bez tokena u playeru | `demo.spec.ts` i `api.spec.ts`: nijedan medijski zahtev nema `authorization` ni `cookie`; `hlsEngine.ts` nema `xhrSetup` |

Poznata ograničenja: Proxy i DVR playback postoje samo kao fixture; stvarni endpoint ne postoji. Gateway, supervisor i stvarni kanali nisu pokretani.

### Obavezni uslovi pre stvarnog PlaybackApi-ja (nalazi revizije)

Ova dva nalaza nezavisne revizije (0ad78f6) ne blokiraju sadašnji frontend merge, jer put kojim bi se pojavili ne postoji u stvarnom režimu: stvarni playback nije integrisan, a fixture tiket traje najmanje 5 s. Oba su **obavezna pre nego što se uključi stvarni `PlaybackApi`**, svaki sa testom.

| Oznaka | Nalaz | Zahtev |
|---|---|---|
| **UI-1** | `renewDelay` u `Player.tsx` vraća 0 kada je do isteka tiketa manje od 3 s (`MIN_MARGIN_MS`). Tiket sa vrlo kratkim rokom bi izazvao petlju zahteva `playback.issue()` i ponovnog HLS attach-a. | Uvesti minimalni razmak između dve obnove (npr. 1 s) i ograničiti broj obnova u kratkom prozoru. Ako backend izda tiket kraći od praga, prikazati „nedostupno" sa razlogom umesto obnove u petlji. Test: tiket sa rokom ≤ 3 s ne sme izazvati više od jednog `issue()` i jednog attach-a po intervalu. |
| **UI-2** | Ako `issue()` padne tokom tihe obnove, `fail()` poziva `release()` i uništava HLS instancu koja još pušta važeći URL. | Tokom tihe obnove zadržati postojeću instancu do isteka tiketa. Samo uspešno dobijen novi tiket je menja. Neuspeh tihe obnove se ponavlja sa back-off-om, a stanje „Ponovno povezivanje" ide tek kad stari tiket stvarno istekne ili ga HLS prijavi kao grešku. Test: neuspeh `issue()` pri obnovi ne poziva `destroy()` dok je tiket važeći. |
