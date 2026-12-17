# Administratorski panel · Phase 2A

Web panel Engine-a za deset kanala, u `frontend/`. Koristi postojeći [REST API](api-contract.md) gde postoji, a ostalo je mock ili je označeno kao nedostupno. Panel ne menja backend i ne pokreće medijske procese.

## Tehnologija

React 19 i TypeScript uz Vite, `hls.js` (light) za reprodukciju, čist CSS sa promenljivama za tamnu i svetlu temu. Bez UI i chart biblioteke. Testovi: Vitest, Testing Library i Playwright. Verzije su pinovane u `package.json` i `package-lock.json`.

Razlog: backend je JSON API bez server-side prikaza, panel je interna aplikacija bez SEO potreba, a statički build se može poslužiti sa istog porekla kao API.

## Dva režima

| Podatak | DEMO režim | REST API režim |
|---|---|---|
| Kanali, konfiguracija, status, operacije | Mock u memoriji | Stvarni API |
| Health | Mock | `/health/live`, `/health/ready` |
| Signal, bitrate, RTT, gubici, retransmisije, rezolucija, FPS, kodeci, trajanje, DVR i proxy status | Mock | „n/d“ |
| Live preview | Sintetički HLS | Nedostupan; test signal samo na izričit zahtev |
| DVR stranica | Mock | Isti mock, sa oznakom SIMULACIJA; imena su „Demo kanal N“ |
| Opis, izlazi, preview, proxy, DVR i arhiva kanala | Mock, izmenljivo | Zaključano, ništa se ne šalje |
| CPU, RAM, GPU, disk, mreža, audit, istorija grešaka | Mock | „Nije dostupno“ |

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
node npm run test                                  # unit, komponentni i OpenAPI ugovor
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
| `src/api/extras.ts` | `ExtrasApi`: ugovor za ono što backend još nema | `ui.test.tsx` |
| `src/api/mock/` | `MockControlApi`, `MockExtrasApi` | `domain.test.ts`, `ui.test.tsx` |
| `src/domain/channelStatus.ts` | `processIndicator`: karantin, zastarelo, nepouzdano | `domain.test.ts` |
| `src/domain/lifecycle.ts` | `submit`, `poll`, `canRequest` | `domain.test.ts` |
| `src/domain/configForm.ts` | `toForm`, `validate`, `toWrite` prema `models.py` | `domain.test.ts`, `contract.test.ts` |
| `src/domain/format.ts` | Prikaz slota, vremena i veličine | posredno |
| `src/state/engine.tsx` | `EngineProvider`, `useEngine`: kanali, operacije, izbor providera | `ui.test.tsx` |
| `src/state/usePoll.ts`, `session.ts` | Sekvencijalni polling i izbor konekcije | `ui.test.tsx` |
| `src/components/Player.tsx`, `hlsEngine.ts` | HLS player: Play, Mute, Fullscreen, Live, stanje veze, greška, izvor. Prvi izvor (proxy) je podrazumevan | `ui.test.tsx`, `demo.spec.ts` |
| `src/components/Preview.tsx`, `sources.ts` | Kada kanal sme da prikaže video | `ui.test.tsx` |
| `src/components/ChannelTile.tsx`, `LifecycleControls.tsx` | Pločica kanala i Start/Stop sa operacijom | `ui.test.tsx` |
| `src/components/ConfigForm.tsx`, `ExtrasForm.tsx` | Stvarna konfiguracija i mock postavke | `ui.test.tsx`, `api.spec.ts` |
| `src/components/Layout.tsx`, `ui.tsx` | Navigacija, tema, `Badge`, `MockNotice`, `Unavailable` | `demo.spec.ts` |
| `src/components/TrendChart.tsx` | Jedna serija, hover i tabela | `demo.spec.ts` |
| `src/pages/` | Connect, Dashboard, Channels, ChannelDetail, Dvr, Monitoring | `ui.test.tsx`, `e2e/` |
| `scripts/` | Sintetički HLS, live playlist plugin, `dev-api.*`, `e2e.sh` | `domain.test.ts`, `e2e/` |

## Arhitektura

```mermaid
flowchart LR
    subgraph Browser
        UI[Stranice i komponente] --> State[EngineProvider<br/>polling i lifecycle]
        State --> Control[ControlApi]
        UI --> Extras[ExtrasApi]
        UI --> Player[Player / hls.js]
    end
    Control -->|DEMO| MockC[MockControlApi]
    Control -->|REST API| Http[HttpControlApi]
    Extras --> MockE[MockExtrasApi]
    Http -->|/api, /health<br/>isto poreklo| Proxy[Vite proxy]
    Proxy --> API[FastAPI control plane]
    API --> DB[(PostgreSQL)]
    DB -.-> Supervisor[Supervisor<br/>izvan ovog rada]
    Player --> Synth[Sintetički HLS<br/>public/synthetic]
```

## Ograničenja i potrebni API-ji

Panel nije proveren sa stvarnim kanalima, gateway-em ni supervisor-om, niti u Firefox-u i Safari-ju. Deset istovremenih playera provereno je samo sa istim malim sintetičkim izvorom; opterećenje sa stvarnim proxy streamovima nije mereno.

Da bi mock zamenili stvarni podaci, backend treba da izloži: Live i DVR HLS URL, telemetriju po kanalu, DVR sesije i komande, opis/izlaze/proxy/DVR postavke, host metrike, istoriju grešaka i audit, i ulogu prijavljenog korisnika (panel je sada saznaje tek iz 403).

Nalaz pri integraciji: u laboratorijskom profilu, dok supervisor nikad nije upisao `lifecycle.host`, Start/Stop vraća 404 „Channel not found“ (`STRICT` upit u `lifecycle.enqueue_operation`). Backend nije menjan.

## Screenshotovi

Demo režim koristi izmišljene podatke. Slike 20–24 su iz REST API režima sa privremenom bazom. [Sve slike](evidence/admin-frontend/screenshots/).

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
| API režim: pregled, health, nedostupno | [21](evidence/admin-frontend/screenshots/21-api-dashboard.png) · [22](evidence/admin-frontend/screenshots/22-api-health.png) · [23](evidence/admin-frontend/screenshots/23-api-unavailable.png) |
