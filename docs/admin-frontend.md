# Administratorski panel · Phase 2A, 2D.1, 2D.2, 2D.2.1, 2D.2.2 i 2D.2.3

Web panel Engine-a za deset kanala, u `frontend/`. API ugovor za metrike i playback: [admin-frontend-api-contract.md](admin-frontend-api-contract.md). Koristi postojeći [REST API](api-contract.md) gde postoji, a ostalo je mock ili je označeno kao nedostupno. Panel ne menja backend i ne pokreće medijske procese.

## Tehnologija

React 19 i TypeScript uz Vite, `hls.js` (pun build) za reprodukciju, čist CSS sa promenljivama za tamnu i svetlu temu. Bez UI i chart biblioteke. Testovi: Vitest, Testing Library i Playwright. Verzije su pinovane u `package.json` i `package-lock.json`.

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
| `src/domain/configForm.ts` | `toForm`, `validate`, `toWrite` prema `models.py` | `domain.test.ts`, `contract.test.ts` |
| `src/domain/format.ts` | Prikaz slota, vremena i veličine | posredno |
| `src/state/engine.tsx` | `EngineProvider`, `useEngine`: kanali, operacije, izbor providera | `ui.test.tsx` |
| `src/state/usePoll.ts`, `session.ts` | Sekvencijalni polling i izbor konekcije | `ui.test.tsx` |
| `src/components/Player.tsx` | Prikaz Proxy HLS playera i kontrole (play, mute, fullscreen, Na Live); stanje i greške prolaze kroz `redact` | `player.test.tsx`, `demo.spec.ts` |
| `src/components/playbackSession.ts` | `PlaybackSession`: životni ciklus playbacka bez Reacta. Tiket, tiha obnova, ponovno povezivanje, najmanji razmak zahteva, jedan zahtev u letu, zadržavanje važećeg streama, oslobađanje svega | `playback-reliability.test.tsx`, `player.test.tsx`, `playback.spec.ts` |
| `src/api/ticket.ts` | `checkTicket`: neispravan, istekao ili prekratak (< 5 s) tiket; odbija URL sa kredencijalima, `//host`, šemu različitu od http/https | `playback-reliability.test.tsx` |
| `src/api/redact.ts` | `redact`/`leaks`: uklanja URL-ove, potpisane putanje, `session=`/`"session":"…"`, Bearer, JWT i dugačke neprozirne vrednosti (UUID ostaje) iz svake poruke koja ide na ekran | `playback-security.test.tsx`, `hardening-secrets.test.tsx` |
| `src/api/sanitize.ts` | fail-closed: `safeDetail` vraća samo poznatu poruku servera (fiksni prevod) ili `<polje>: <kategorija>` sa zatvorenih lista; sve ostalo se odbacuje. `errors.ts`: `isControlled`, `ApiError` prihvata samo kontrolisan tekst, `errorMessage` ne prikazuje tuđe izuzetke | `hardening-secrets.test.tsx`, `hardening-failclosed.test.tsx` |
| `src/domain/lifecycle.ts` | `submit`, `poll`, `canRequest`; `sanitizeTracked`/`sanitizeOperations`: stanje operacije, identifikator i poruka grade se samo od poznatih polja; isto pri učitavanju iz `sessionStorage` | `hardening-secrets.test.tsx`, `domain.test.ts` |
| `src/api/semantic.ts`, `proxy-snapshot.ts` | Semantička provera pojedinačnih merenja i Proxy monitoring snapshot-a (PR #22): opsezi, brojači, memorijski budžet, CPU/NVDEC, zastarelo, redosled | `proxy-monitoring.test.ts` |
| `src/components/hlsEngine.ts` | `attachHls`: jedina tačka sa hls.js (pun build, zbog alternativnih audio renditiona; native HLS u Safari/WebKit); bez `xhrSetup`, pa nijedno zaglavlje ne ide uz medijske zahteve | `player.test.tsx` (zamena), `demo.spec.ts` |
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

## Phase 2D.2 · pouzdanost playbacka

Grana `feature/admin-playback-reliability`, sa integracione osnove `0bdcd64` (PR #15 mergeovan). Izgled i funkcionalnost deset kanala su nepromenjeni; `Player` zadržava isti prikaz, a logika je izdvojena u `PlaybackSession`. Stvarni playback adapter ne postoji: sve ovo radi nad fixture adapterom sa ubacivanjem grešaka i nad ugovornim testovima.

### UI-1 i UI-2 (zatvoreni)

| Nalaz | Ispravka | Dokaz |
|---|---|---|
| **UI-1** tiket sa < 3 s do isteka pravio je petlju zahteva i ponovnog HLS attach-a | Tiket kraći od 5 s pri prijemu (ili istekao, ili neispravan) se odbija i ne kači se; najmanji razmak zahteva 1 s; najviše jedan zahtev u letu; najviše 4 ponovna pokušaja | Jedinični: tiketi od 0,5 s, 2 s i 4999 ms daju tačno 1 + 4 zahteva i nijedan attach; istekao/neispravan tiket isto; razmak ≥ 1 s i jedan stream i za najkraći važeći tiket; spora obnova nije praćena drugim zahtevom. Pregledač: `ttl=2` daje 5 zahteva, nula medijskih zahteva, stanje „Greška" |
| **UI-2** neuspela tiha obnova rušila je važeći stream | Stari stream ostaje dok mu je URL važeći; obnova se ponavlja unutar tog roka (rok zahteva se završava 0,5 s pre isteka); tek posle isteka ide „Ponovno povezivanje", pa „Greška" posle 4 neuspeha | Jedinični: neuspeh, spor odgovor, istekao tiket u obnovi, istek bez zamene, oporavak, zatvaranje usred spore obnove, promena kanala. Pregledač: obnova uvek neuspešna (rok 20 s) — slika i dalje ide (`currentTime` raste) dok URL važi, a posle isteka greška sa „Pokušaj ponovo" |

Svi vremenski testovi koriste lažni sat (`vi.useFakeTimers`), pa su brojevi tačni, a ne statistički.

### Bezbednost playback sesija

- **Tiket je tajna.** URL i parametri sesije (npr. MediaMTX `session`) tretiraju se kao prenosiva dozvola. Ne upisuju se u `sessionStorage` ni `localStorage`, ne stavljaju se u React stanje koje se prikazuje, i uklanjaju se iz svih tekstova (`redact`): poruke player-a, greške hls.js-a, `ApiError`, polje `failure` iz monitoring snapshot-a.
- **Administratorski token ne stiže do HLS zahteva.** `attachHls` nema `xhrSetup`, tiket se traži kroz `PlaybackApi` koji ne zna za token, a staticki test proverava da `Player`, `playbackSession`, `hlsEngine`, `playback`, `ticket` i mock adapter ne sadrže `Authorization`, `Bearer`, `xhrSetup`, `withCredentials`, `localStorage`, `sessionStorage`, `console.`. E2E: nijedan medijski zahtev nema `authorization` ni `cookie`; HTML stranice u stanju greške ne sadrži `/synthetic/signed/`, `session=` ni `.m3u8`.
- **Nema pretpostavki o TTL-u ni vezivanju sesije za klijenta.** Veruje se samo `expires_at`. Pomeren sat pregledača može da izobliči proveru roka; predlog (relativni rok) je u API ugovoru.
- **Poznata granica:** u Safari-ju sa nativnim HLS-om URL mora da stoji u `src` atributu elementa `video` (ne u tekstu stranice ni na screenshotu). Hls.js putanja (Chromium, Firefox, WebKit u testu) koristi `blob:` i ne izlaže URL u DOM-u.

### Priprema stvarnog monitoringa

Prihvaćen ugovor iz PR #22 ima samo šemu; potrošač dodaje semantičku proveru (negativni brojači, obrnuti opsezi gubitaka, prekoračen zajednički memorijski budžet, NVDEC uz CPU, nevažeći bitrate i RTT, zastareo i neuređen snapshot). Tabela provera je u [API ugovoru, odeljak 4](admin-frontend-api-contract.md#4-proxy-monitoring-snapshot-prihvaćen-ugovor-bez-endpointa). Jedinični testovi čitaju stvarni `proxy/prep/monitor.json` i `monitor.schema.json` iz repozitorijuma i proveravaju da potrošač traži iste ključeve kao šema. Ne postoji endpoint koji služi te snimke, pa u stvarnom režimu svako polje ostaje „n/d"; demonstracione metrike se i dalje prikazuju samo u označenom demo režimu.

### Rezultati

| Provera | Rezultat |
|---|---|
| `tsc -b`, `npm run build` | prolaze |
| Unit i komponentni testovi (Vitest) | 209 u 9 fajlova (bilo 79 u 6); novi: `playback-reliability` (27), `playback-security` (23), `proxy-monitoring` (80, većinom kroz `it.each`) |
| Playwright, Chromium | demo 12 + playback 6 + stvarni API 1 = 19, svi prolaze |
| Playwright, Firefox i WebKit | demo 12 + playback 6 u svakom = 36, svi prolaze, nijedan preskočen (oba imaju Media Source) |
| Stvarni Channel Manager API (privremena PostgreSQL baza, `--queue-lifecycle`) | `api.spec.ts` prolazi: deset kanala, Caller/Listener, Start/Stop `queued`, stale, health |
| Obnova tiketa od 7 s (6–7 s pri prijemu), prozor 20 s | 6 zahteva (jedan na ~3 s), najduže zamrzavanje slike ~100 ms (rezolucija uzorkovanja je 100 ms): Chromium 0–102, Firefox 0, WebKit 99–104 ms |
| Obnova tiketa od 12 s kroz više obnova (`demo.spec.ts`) | najduže zamrzavanje: Chromium 0, Firefox 0, WebKit 99 ms; nijedan 403 |
| Curenje resursa | posle zatvaranja playera nema `MediaSource` blob-ova; posle zatvaranja usred obnova nema novih zahteva (tajmer nije ostao) |

Screenshotovi su u [`evidence/admin-playback/screenshots/`](evidence/admin-playback/screenshots/): izbor koji pokazuje da je izgled nepromenjen (02, 03 pregled sa deset kanala u tamnoj i svetloj temi, 06 detalj kanala, 20–21 i 27 stvarni API, 25–26 player, 29 SRT „n/d"; ostatak skupa 01–30 je u [`admin-frontend/screenshots`](evidence/admin-frontend/screenshots/)) i novi **31** [tiket prekratak](evidence/admin-playback/screenshots/31-ticket-too-short.png), **32** [obnova neuspela, slika još ide](evidence/admin-playback/screenshots/32-renewal-failed-still-playing.png), **33** [obnova neuspela, URL istekao](evidence/admin-playback/screenshots/33-renewal-failed-expired.png). Na njima nema URL-ova ni parametara sesije. Pokretanje u više pregledača: `KLIPER_BROWSERS=all ./scripts/e2e.sh` (Firefox i WebKit iz iste pinovane slike).

### Šta nije potvrđeno

- Stvarni playback endpoint, MediaMTX sesije, njihov TTL, vezivanje za klijenta i opoziv: ne postoje u ovoj osnovi, pa su samo ugovorni zahtevi i fixture.
- Produkciona telemetrija: ni `/telemetry` ni Proxy snapshot nisu povezani sa stvarnim podacima; validacija je testirana nad primerom iz repozitorijuma.
- Stvarni kanali, gateway, supervisor, Live Start, opterećenje sa deset stvarnih streamova, WebKit na macOS-u/iOS-u (testiran je Playwright WebKit na Linux-u), mobilni pregledači.
- Pomeren sat pregledača u odnosu na server (utiče na proveru `expires_at`).
- Obnova zamenjuje HLS instancu: slika se ne prekida u merenju, ali to nije bešavan prelaz po konstrukciji.

## Phase 2D.2.1 · ciljane ispravke

Ispravke u postojećem PR-u #23 posle nezavisnog pregleda; bez redizajna, backend izmena, VM-a, staging-a i radnog servera. Dokaz „pre/posle": `docs/evidence/admin-playback/before-b1-m1.txt`, `before-b2-f1.txt` (unit, neispravljeni kod: 15 od 25, odnosno 11 od 15 testova pada) i `before-b2-f1-e2e.txt` (Chromium na 881d480).

| Nalaz | Ispravka | Testovi |
|---|---|---|
| **B-1** poverljivi podaci | Jedno mesto za serverske greške (`api/sanitize.ts`, `httpError`): 401 ne prikazuje telo; ostalo kroz `safeDetail` (lista validacije bez `input`, JSON po ključevima, redakcija stringova). Stanje operacije, id i poruka u `sessionStorage` grade se samo od poznatih polja, a ranije sačuvan snapshot se čisti pri učitavanju. `kliper.session` namerno čuva admin token (dokumentovan dizajn) i nije predmet B-1. | `hardening-secrets.test.tsx` (sintetičke tajne) |
| **B-2** nastavak posle fatalne greške | `PlaybackSession` pre oslobađanja starog HLS-a čuva nameru (reprodukcija/pauza) i poziciju snimka. Novi stream nastavlja ako se reprodukovalo, ostaje pauziran ako je pauza namerna, snimak se vraća na poziciju, Live ostaje Live. Ako pozicija više nije dostupna, prikazuje se jasno stanje umesto tihog skoka. Kasni povratni pozivi starog playera se ignorišu (token generacije); i dalje jedan zahtev u letu i ograničeni pokušaji. | `playback-resume.test.tsx`, `e2e/resume.spec.ts` |
| **M-1** redosled snapshot-a | `orderIssues` odbija stariji snapshot i između generacija iste sesije snimanja, kasni snapshot prethodne generacije, duplikat sa drugim sadržajem; nova sesija je dozvoljena. | `hardening-monitoring-order.test.ts` |
| **F-1** fixture greške | `fixture-ttl/-fail-after/-delay` važe samo u demo režimu; u API režimu se ignorišu i nema `window.__fixturePlayback`. | `fixture-isolation.test.tsx`, `e2e/isolation.spec.ts` |

Napomena o testu B-2 na stvarnom hls.js-u: „Live + fatalna greška tokom obnove" (`resume.spec.ts`) prolazi i na neispravljenom kodu 881d480 (Live nema poziciju koja bi se izgubila); nalaz je u DVR poziciji i u nameri pauze, koje su na neispravljenom kodu padale (pozicija 31 s → 1,1 s; pauza prekinuta reconnect-om). Pokušaj da fatalna greška stigne tačno dok je obnova u letu na DVR-u nije bio deterministički (hls.js javlja fatalnu grešku tek posle ≈ 30 s), pa taj test nije uključen; preklapanje obnove i greške pokriva unit test sa tokenom generacije.

**Zatvaranje playera u Firefoxu (`e2e/close.spec.ts`).** Provereno u sva tri pregledača, 3 puta uzastopno, bez greške: nema `pageerror`, nema medijskih zahteva posle zatvaranja, nema preostalih MediaSource objekata, nema novih tiketa. Zapažanja: posle zatvaranja `video` u sva tri pregledača emituje `emptied`; WebKit dodatno `pause`; Firefox pri zatvaranju u stanju „reconnecting" emituje `abort`. Chromium i WebKit u tom slučaju upisuju u konzolu 403 odgovore koje test sâm podmeće (Firefox ih ne upisuje). **Prijavljeno odstupanje nisam uspeo da reprodukujem, pa uzrok ne tvrdim**; razlika u događajima i konzolnim porukama je samo posmatranje.

Zahtev za budući Playback API (relativni TTL, gornja granica, monotono vreme): [admin-frontend-api-contract.md](admin-frontend-api-contract.md#33-budući-stvarni-playback-api-relativni-ttl-zahtev-nije-implementirano). Apsolutni `expires_at` ostaje poznato ograničenje trenutnog fixture ugovora.

Provera: Vitest 250/250, `tsc -b`, Vite build; Playwright Chromium/Firefox/WebKit (`KLIPER_BROWSERS=all`) 80 prošlo, 3 preskočena (`api.spec.ts` traži pravi API), a zatim `api.spec.ts` na pravom API-ju sa privremenom bazom: prošao; kontejner uklonjen.

## Phase 2D.2.2 · završne bezbednosne korekcije

B-2 i M-1 su zatvoreni i nisu menjani. Dokazi „pre": `before-b1-failclosed.txt` (182 od 199 novih testova pada na d564c48), `before-f1-signout-e2e.txt` (hook ostaje posle odjave).

- **B-1 fail-closed.** Umesto proširivanja regex pravila, tekst sa servera se prikazuje i čuva samo ako je na zatvorenoj listi (vidi [ugovor](admin-frontend-api-contract.md)). Pokriveno: dvostruko i trostruko serijalizovan JSON, ugnježdene strukture, passphrase sa više reči, jednostruki navodnici i Python repr, Bearer, capability URL, nevalidan JSON, nepoznati formati, tajna kao element putanje ili ključ objekta. Sintetički canary ne dospeva u poruku greške, DOM, `sessionStorage` ni sačuvanu operaciju (testira se za 21 telo × 8 HTTP statusa i za tok kroz `EngineProvider`). Sačuvano za korisnika: kategorija greške, HTTP status, poznata poruka servera, poznato polje i kategorija validacije, UUID operacije. Legacy snapshot: poruka ostaje samo ako je tačno ona koju ova verzija može da proizvede.
- **F-1 cleanup.** `window.__fixturePlayback` postavlja se u efektu i uklanja pri napuštanju demo režima; adapter se isključuje (`deactivate`: nema aktivnih grešaka, zahtevi se odbijaju). Browser regresija `isolation.spec.ts`: Demo → Odjava → API → DVR bez reload-a (marker na `window` dokazuje da nije bilo reload-a): nema hook-a, adapter bez armiranih grešaka, nijedan zahtev starog adaptera posle odjave, DVR se normalno reprodukuje.
- **Firefox / zatvaranje.** Prijavljeno odstupanje nisam uspeo da reprodukujem (stari test 8 puta u Firefoxu prošao). Test je zamenjen merenjem: `MockPlaybackApi.log` beleži za svaki `issue()` početak, trenutak abort-a signala i kraj na satu stranice (`performance.now()`), a DOM uklanjanje videa meri `MutationObserver`. Zatvaranje se izvodi tek kada je obnova zaista u letu (`pending === 1`). Provera razlikuje legitiman zahtev započet pre dispose-a (mora biti abortovan i završiti za < 500 ms, ishod `aborted`, bez novog tiketa) od zahteva posle dispose-a (mora ih biti 0). Izmereno (ms, početak / abort / kraj / uklanjanje iz DOM-a): Chromium 9087 / 9162 / 9164 / 9162; Firefox 8636 / 8767 / 8770 / 8767; WebKit 9124 / 9228 / 9248 / 9220. Tajmauti i zaštita od curenja nisu menjani.

Provera 2D.2.2: Vitest 452/452, `tsc -b`, Vite build; Playwright Chromium/Firefox/WebKit 84 prošlo, 3 preskočena (`api.spec.ts`), zatim `api.spec.ts` na pravom API-ju sa privremenom bazom prošao (kontejner uklonjen). Novi `isolation.spec.ts` i `close.spec.ts` ponovljeni 5× po pregledaču: 88 od 90 prošlo; dva WebKit prekida (test je stajao pre reprodukcije, čekajući element liste „Pusti"/„Otvori") nisu se ponovila u 24 dodatna WebKit pokretanja sa 4 radnika; uzrok nije utvrđen i ne tvrdim ga.

## Phase 2D.2.3 · granica API-ja i završna deaktivacija fixture-a

B-2 i M-1 nisu otvarani. Dokazi „pre" (3d1618f): `docs/evidence/admin-playback/before-2d23.txt` (47 od 50 novih unit testova i svih 12 browser testova pada).

- **B-1 · validacija na granici.** `api/validate.ts` proverava svaki odgovor `HttpControlApi` pre ulaska u model (vidi [ugovor](admin-frontend-api-contract.md)). U API režimu `channel.id`, `operation_id` i ključevi u `sessionStorage` moraju biti UUID; `op-123` i demo/fixture identifikatori se odbijaju (`IdPolicy`: `api` strogo, `demo` samo za sintetičke podatke koji se ne čuvaju). `poll` ne šalje nijedan zahtev za zapis koji nije naš. Zapis „ishod nepoznat" se čuva bez nepouzdanih vrednosti i ne ponavlja se automatski. Testovi: `tests/api-boundary.test.tsx` (CHANNEL_CANARY, KEY_CANARY, OPERATION_CANARY, `op-123`, polja konfiguracije i statusa) i `e2e/boundary.spec.ts` (Chromium/Firefox/WebKit: veza se odbija, kasnije osvežavanje, legacy snapshot, `op-123` iz Start-a; provera DOM-a, linkova, adrese i storage-a).
- **F-1 · deaktivacija mock adaptera.** `MockPlaybackApi` ima generaciju i interni `AbortController`: `deactivate()` prekida čekanje i poništava svaki zahtev započet pre deaktivacije, i bez `AbortSignal`-a pozivaoca; tiket se ne izdaje ni kad je odloženi odgovor već stigao do kraja (`generation` se proverava neposredno pre izdavanja). Ponovna aktivacija iste instance ne vraća stare zahteve. Test: `tests/mock-deactivation.test.ts` (direktan `issue()` bez signala, deaktivacija tokom odlaganja, nema zakasnelih tiketa, aktivan adapter radi).
- **WebKit · otvoren rizik** (nije ispravljen; arhitektura Playback-a nije menjana). Opis ispod.

### WebKit: zastoj na „Povezivanje…" (otvoren rizik)

Reprodukovano ciljanom probom `e2e/stall.spec.ts` (`KLIPER_STALL_PROBE=1`, `--repeat-each`, 8 radnika): **WebKit 9 zastoja u 352 pokretanja (≈ 2,6 %)**, Chromium 0 u 300, Firefox 0 u 300. Probu čuvaju događaje video elementa i MediaSource-a, događaje i stanje HLS instance (`window.__kliperHls`, postoji samo ako ga test napravi), mrežne rezultate svih medijskih zahteva, konzolu i fazu stranice (`docs/evidence/admin-playback/webkit-stall-evidence.json`).

Isti potpis u svih 8 zabeleženih slučajeva sa dodatnim merenjima:
- Mreža: svi zahtevi 200 (jedan zahtev prethodnog playera sa dashboard-a „cancelled" u jednom slučaju); nema grešaka u konzoli.
- hls.js: manifest, segmenti 0–7 učitani i dodati u bafer; jedna nefatalna greška `bufferSeekOverHole` ≈ 0,4–1,1 s posle klika na Pusti. Bafer `[0,08; 14,01]`.
- Element: `seeking: true`, `currentTime: 0,18`, `readyState: 4`, `paused: false`; događaj `seeking` stigao, ali `seeked` i `playing` nikad (stanje se ne menja 25 s). Faza aplikacije ostaje „connecting" jer `PlaybackSession` čeka `playing`.
- Eksperiment posle dokaza (nije deo proizvoda): `currentTime += 0,5` završava seek, reprodukcija kreće i faza postaje „playing" u 8 od 8 slučajeva.

Utvrđeno: zastoj je u elementu (seek posle preskoka rupe u baferu ne završava), ne u mreži, ne u HLS parsiranju i ne u tiketu. Nije utvrđeno: zašto WebKit ne završava taj seek (svojstvo WebKit-a, fixture segmenata sa pomerenim početkom ili hls.js `bufferSeekOverHole` u tom redosledu); to ostaje otvoreno. Posledica za korisnika: u tom slučaju panel ostaje na „Povezivanje…" bez greške i bez izlaza dok korisnik ne zatvori ili ponovo pokrene playback. Moguće mere (nisu implementirane, jer zavise od nepotvrđene hipoteze): nadzor „seek ne završava" u `PlaybackSession`, ili prijavljivanje uzroka WebKit/hls.js. Probu ne treba tretirati kao regresiju: isključena je osim sa `KLIPER_STALL_PROBE=1`.

Provera 2D.2.3: Vitest 502/502, `tsc -b`, Vite build; Playwright Chromium/Firefox/WebKit 96 prošlo, 6 preskočenih (3× `api.spec.ts` traži pravi API, 3× dijagnostička proba `stall.spec.ts` je isključena osim sa `KLIPER_STALL_PROBE=1`); zatim `api.spec.ts` na pravom API-ju sa privremenom bazom prošao (kontejner uklonjen, portovi slobodni). WebKit prekida iz prethodne faze u ovom punom izvršavanju nije bilo; poznati WebKit zastoj je gore opisan kao otvoren rizik.

**CI nalaz posle b9bc915 (ispravljen testom, ne aplikacijom).** Stari test `playback.spec.ts › players closed during renewal churn` pao je u CI-ju jednom (očekivano 10, dobijeno 11) i pod opterećenjem lokalno 1 od 40: obnova započeta pre zatvaranja playera je legitimna i može da se završi posle merenja osnove. Prva ispravka (granica = uklanjanje iz DOM-a) pala je 1 od 40 jer React uklanja element pre cleanup-a, pa zahtev u tom razmaku nije curenje. Konačna granica je sam dispose (`dispose()` prvo briše tajmere, tek onda uništava HLS, pa je zahtev posle `hlsDestroying` zaista posle dispose-a), uz proveru da posle toga nijedan tiket ne stiže: 60 od 60 pod opterećenjem. Timeout i zaštita od curenja nisu menjani.

### Phase 2D.2.4 · prihvaćena integracija frontenda

- **Funkcionalno prihvatanje:** frontend PR #23 je nezavisno prihvaćen na `4d669fc342642c5fda1837e11775497421062724` (B-1, F-1 i churn test; B-2 i M-1 ostaju zatvoreni). Prihvatanje se odnosi na taj SHA; formalni merge traži posebno odobrenje vlasnika.
- **Integracija:** običan merge `feature/local-media-pipeline` (`927b284`) u granu, bez force push-a. Izvršni frontend kod (`frontend/`) je posle merge-a bajt-identičan `4d669fc` (prazan `git diff 4d669fc HEAD -- frontend`); `gateway/` i `control_plane/` su identični bazi.
- **CI:** uklonjen privremeni `push` trigger za ovu granu iz `frontend-ci.yml`; PR provere (`pull_request`) su nepromenjene.
- **Otvoren rizik (WebKit):** zastoj na „Povezivanje…", 9 u 352 pokretanja (~2.6%), Chromium/Firefox 0/300, uzrok nije utvrđen — vidi odeljak iznad. Nije zatvoren ovim prihvatanjem.
- **Gateway CI:** `test_aborted_and_rapid_disconnect_recovery` je pao 3/3 na `4d669fc` (SRT `error=1001`); uzrok nije utvrđen, kod/timeout-i nisu menjani. Rezultat na novom SHA-u je naveden u PR-u.

## Izbor audio trake (STANDALONE-LAB-1.1, odluka vlasnika)

Original i Proxy čuvaju sve ugovorene audio trake; plejer mora da dozvoli operateru izbor. `hls.js/light` nema API za audio trake (izmereno: Live fMP4 sa dve trake je nečujan, MPEG-TS daje samo traku 0), pa panel koristi pun `hls.js`.

- `hlsEngine.ts` javlja `onAudio(options)` kad stream ima ≥ 2 trake; `Player` tada prikazuje `<select aria-label="Audio traka">` (ne u `compact` pločici). Ključ trake je `NAME`, pa `LANGUAGE`, pa redni broj, stabilan preko obnove tiketa i ponovnog povezivanja; `PlaybackSession` pamti operaterov izbor i primenjuje ga na svaki sledeći stream.
- Fixture: `?fixture-audio=2` daje snimke sa dve trake (440 Hz i 880 Hz) kao `EXT-X-MEDIA` renditione (`public/synthetic/multi`, generiše `scripts/make-synthetic-hls.sh`). Fixture Live nema dve trake; Live sa dve trake se proverava u standalone labu (`docs/standalone-lab.md`).
- Testovi: `tests/audio-tracks.test.tsx` (jedinični) i `e2e/audio-tracks.spec.ts` u Chromium-u, Firefox-u i WebKit-u: ponuda obe trake, prebacivanje, nastavak reprodukcije; u Chromium-u i čujni ton (440 → 880 Hz). Firefox/WebKit ne proveravaju ton (WebAudio u headless režimu), samo izbor i napredovanje slike.
- Ne menja se DVR ugovor: trake stižu kako ih Proxy HLS lista.
