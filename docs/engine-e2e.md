# ENGINE-E2E · jedan identitet kanala, stvarna telemetrija i autorizovan Proxy playback

Implementacija zatvara tri nalaza iz `docs/standalone-lab-integration-gaps.md` (PR #40): V1 identitet, V2 telemetrija, V3/V4 playback. Sve je opciono: bez `KLIPER_INTEGRATION_FILE` Control Plane je bajt-po-bajt onaj koji je Clipper prihvatio (provereno testom, vidi dole).

## V1 · jedan identitet

Identitet kanala je UUID iz Control Plane-a. `control_plane/links.py` iz tog zapisa **generiše** Gateway konfiguraciju (`channel_id` = UUID, `health_path` i DVR `socket_path` izvedeni iz UUID-a) i `channels` objekat DVR-a. `verify_links` imenuje svaku razliku (pogrešan `channel_id` kao `ch01`, tuđ health ili socket, zastarela revizija, nepoznat ili nekanonski DVR kanal). Telemetrija čita Gateway `health.json` samo ako `gateway.json` pored njega nosi isti UUID; inače razlog je `identity_mismatch`. Gateway `health.json` nema sopstveni identitet, zato je vezivanje preko konfiguracije u istom direktorijumu.

## V2 · telemetrija bez izmišljanja

`control_plane/telemetry.py` čita tri izvora, samo za čitanje: Gateway `health.json` (`srt_transport`, `rtt_ms`, `bitrate_mbps`, `signal_present`…), DVR API `GET /api/v1/channels/{id}/recording` (čitalački token) i Proxy snapshot po `proxy/prep/monitor.schema.json`. Svako polje je ili `{available:true, value, source}` ili `{available:false, reason}`; razlozi: `not_configured`, `no_endpoint`, `request_failed`, `stale`, `unsupported_payload`, `identity_mismatch`, `signal_absent`, `source_down`. Zastareo izvor (`stale_seconds`, podrazumevano 5 s), neispravan oblik, tuđ kanal ili nedostupan DVR daju `available=false` sa razlogom; poslednja poznata vrednost se nikad ne vraća. Kodek, rezolucija i audio trake nemaju izvor u Engine-u pa su `no_endpoint`.

Rute: `GET /api/v1/channels/{id}/telemetry` (isti put kao ranije; polja `monitoring` samo kad je integracija uključena) i `GET /api/v1/monitoring/channels`.

## V3/V4 · autorizovan playback

`POST /api/v1/channels/{id}/playback`, samo administratorski token (`manage`). Telo `{"kind":"proxy-live"}` ili `{"kind":"proxy-dvr","session_id":…}` (ostalo 422; sesija drugog kanala 404). Odgovor `{url, expires_at, live}`, `Cache-Control: no-store`, rok `ticket_ttl_seconds` (5–900 s). URL je `/play/<expiry>.<sig>/<channel>/live/<fajl>` ili `/play/<expiry>.<sig>/<channel>/dvr/<session>/…`, gde je `sig` = `HMAC-SHA256(ključ, channel|kind|session|expiry)` (prvih 32 hex). Potpis je u putanji pa ga nasleđuju svi segmenti; nema kolačića ni `Authorization` za medij.

Ivica (`GET /play/…`) proverava potpis, istek, kanal i vrstu **pre bilo kog bajta**. Služi samo Proxy: Live iz `proxy_live_dir/<uuid>/` (samo `index.m3u8` i `NNN.ts`; `private.m3u8`, mape i simbolički linkovi se ne služe) ili Proxy DVR sa DVR API-ja (`/proxy/{session}/…`) uz sopstveni čitalački token Control Plane-a, koji pregledač nikad ne vidi. Putanja nema rutu za Original. Greške: 403 `ticket_invalid`, 404, 409 `proxy_not_ready`, 503.

**Audio renditioni (PR #47):** `live_file` služi i `master.m3u8`, `v.m3u8`, `a0`–`a7.m3u8` i segmente `v|aN/NNN.ts`, pod istim potpisom; tiket za Live pokazuje na `master.m3u8` kad postoji, inače na `index.m3u8`. Sve ostalo (privatne playliste, mape, dublje putanje, `aN` van 0–7, simbolički linkovi) je 404. DVR rute za renditione čekaju PR #45 i koordinaciju sa DVR modulom.

Ugovor sa Proxy-jem: Proxy (ili njegov koordinator) održava `proxy_live_dir/<uuid>` kao trenutni Live prozor. `dev/engine_e2e/recorder.py` to radi atomskom zamenom linka na početku epohe; to je laboratorijski spoj, ne produkcioni koordinator.

## Frontend

Panel u režimu stvarnog API-ja: `validate.telemetry` prihvata stari odgovor ili novi `monitoring` (vrednost ili razlog, nikad oba; sve ostalo se odbacuje); `http-monitoring` pretvara to u `ChannelMetrics` (signal, bitrate, RTT, gubici, retransmisije, DVR, Proxy); `http-playback.ts` traži tiket (token samo u REST pozivu, ne u medijskom URL-u). Live preview se prikazuje samo kad je signal `present` i ostaje montiran još 15 s posle njegovog nestanka (`useHeldPresence`), da treptaj telemetrije ne ruši plejer i ne traži nov tiket. DVR zahtev nosi obavezan `slot` kanala. DVR stranica panela ostaje na simulaciji jer panel nema stvarnu listu DVR sesija; DVR playback je proveren na API nivou.

## Izvršeno

| Provera | Rezultat |
|---|---|
| `control_plane/tests/test_engine_e2e.py` (PostgreSQL 18.7, 21 test) | OK: identitet 3/3 i svaka nepodudarnost, sveža/zastarela/neispravna/tuđa telemetrija, svi razlozi, tiket samo za admina, Live i DVR reprodukcija, negativni skup (13 napada, plus 13 za renditione) bez ijednog medijskog bajta, potpis veže sve ulaze, bez integracije ugovor je nepromenjen (`/openapi.json` jednak `docs/openapi.json`, nema ruta playback/monitoring) |
| Frontend (`tsc -b`, `vitest`) | 17 fajlova, 513 testova OK (jedanaest novih: adapteri, DVR zahtev sa slotom, negativna provera tiketa kroz HTTP adapter, zadržavanje plejera) |
| Izolovani E2E, jedan sintetički SRT signal ([report](evidence/engine-e2e/run1/report.json)) | 26 provera, 0 palih |

E2E (`python3 dev/engine_e2e/run.py --gateway-image <image> --out DIR`): Gateway kontejner bez mreže (`--network none`), pošiljalac `kliper-lab-ffmpeg:1.5.7` deli samo njegov loopback, PostgreSQL na 127.0.0.1, recorder + Proxy, DVR API i Control Plane kao lokalni procesi; sve tajne sintetičke; teardown briše samo svoje. Izmereno: ulaz 2.556 kb/s naspram izvora 2.375 kb/s; isti UUID u Control Plane-u, Gateway konfiguraciji, DVR statusu i DVR sesiji; telemetrija postaje `signal=absent` posle prekida izvora i `available=false, reason=stale` posle zaustavljanja Gateway-a, pa se vraća sveža posle restarta; Live i DVR tiketi reprodukuju 1 video + 2 audio trake sa tonovima 440/880 Hz; susedni segmenti iste epohe se nastavljaju bez prekida (razmak 0,04 s = jedan kadar), promena epohe posle restarta Gateway-a je označena `#EXT-X-DISCONTINUITY`; 9 napada (bez potpisa, loš potpis, drugi kanal, duži rok, Original ruta, direktan `/dvr/`, prolaz kroz direktorijume, zamena vrste, `private.m3u8`) daju 403/404 i 0 medijskih bajtova; običan čitalački token ne dobija tiket (401), `kind: original` 422.

## Nije izvršeno / ograničenja

- Puni CI nad finalnim kandidatom (control plane, Gateway, DVR, frontend): pokreće se tek posle otvaranja PR-a.
- E2E traje 60 s toka; nije soak, nema 10 kanala, nema NVENC, nema MediaMTX Live. Live je Proxy HLS iz Proxy radnog direktorijuma.
- Produkcioni Proxy koordinator koji održava `proxy_live_dir` ne postoji; ovde ga zamenjuje laboratorijski spoj.
- Proxy snapshot po `monitor.schema.json` je pokriven samo testom sa ručno napisanim fajlom; E2E ga ne proizvodi.
- Video/audio metapodaci (`video`, `audio_tracks`) nemaju izvor i ostaju `no_endpoint`.
- Plejer panela (`hls.js/light`) ne prikazuje drugu audio traku (V5); obe trake su u toku, ali panel ih ne bira. PR #46 dodaje selektor, ali dva audio PID-a u istom MPEG-TS segmentu hls.js ne izlaže kao dve trake: Proxy packager bi morao da emituje alternativne audio renditione ili fMP4 (odluka vlasnika Proxy-ja).
- Prekid slike pri obnovi tiketa (oko 45 s pri TTL 60 s) nije izmeren; meri se u zajedničkom laboratorijskom testu.
- Tiket sa tuđim hostom panel ne odbija (Proxy može biti na drugom poreklu); odbija se šema koja nije http(s), ugrađeni kredencijali, istek i prekratak rok.
- **Clipper:** `lab` klijent Clipper-a poredi `/telemetry` striktno sa `{"available": false, "reason": "supervisor_not_connected"}`. Sa uključenom integracijom odgovor je drugačiji (proširenje); Clipper mora da ga prihvati ili da integracija ostane isključena na njegovom Control Plane-u dok se ugovor ne uskladi.
