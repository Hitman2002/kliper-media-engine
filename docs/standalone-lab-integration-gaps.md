# STANDALONE-LAB-1.1 · nedostajuće veze: Control Plane, telemetrija, playback

Analiza ugovora i koda na osnovi `265d0fd` + PR #37. Bez izmena `control_plane/`, `dvr/`, `proxy/` i `frontend/`; to su tuđi moduli. Svaki nalaz je izmeren u labu ili pročitan iz navedenog fajla.

## Šta panel traži, a šta stvarno postoji

| Potreba panela | Ugovor | Stvarno stanje | Izvor podataka koji već postoji |
|---|---|---|---|
| Telemetrija kanala (signal, bitrate, RTT, gubici, trake) | `GET /api/v1/monitoring/channels` (predlog) i `GET /api/v1/channels/{id}/telemetry` | `telemetry()` u `control_plane/app.py` uvek vraća podrazumevani `Telemetry()` = `available=false`, razlog `supervisor_not_connected` | Gateway `health.json` (brojači, stanje, sinkovi, `srt_bistats`), po procesu na `health_path` |
| Stanje DVR snimanja | `dvr` polje u monitoringu | nema ga u Control Plane-u | DVR API: `/api/v1/channels/{id}/recording`, `/api/v1/sessions/{id}` (stanje, segmenti, diskontinuiteti) |
| Stanje Proxy-ja | `proxy/prep/monitor.schema.json` | nema endpointa | Proxy snapshot (šema postoji), `/api/v1/sessions/{id}/proxy/generations` |
| Playback tiket | `POST /api/v1/channels/{id}/playback` | **ne postoji** ni u Control Plane-u ni u DVR API-ju | — |
| CPU/RAM/disk hosta | `GET /api/v1/monitoring/host` | nema | `docker stats`, `/proc`, `GET /api/v1/storage` (DVR) |

Zato panel u režimu stvarnog API-ja ispravno prikazuje „n/d" i ne prikazuje mock. Lab to proverava na stvarnom API-ju (`api_telemetry_unavailable_is_reported`).

## Nedostajuće veze, po vlasniku

**V1 · Identitet kanala (Control Plane + DVR + Gateway).** Tri nepovezana identifikatora za isti kanal: Control Plane UUID (slot 1–10), Gateway `channel_id` (`ch01`, tekstualan u konfiguraciji) i DVR `channel_id` (UUID u `dvr.json`). Nigde nije zapisano da se odnose na isto. Pravila se i razilaze: lokalni režim Control Plane-a prima samo loopback bind i UDP 12020–12029, dok Gateway u labu sluša na `0.0.0.0:11020` unutar interne mreže. Lab ih beleži u `report.json → identity_mapping` sa `linked_by: nothing`. Potreban je jedan autoritativni zapis (npr. kolona u Control Plane bazi ili u manifestu) koji generiše konfiguraciju Gateway-a i DVR-a iz istog UUID-a. Vlasnik: Control Plane (manifest) uz DVR (konfiguracija kanala).

**V2 · Sakupljač telemetrije (Control Plane / supervisor).** Nema procesa koji čita `health.json` Gateway-a, DVR i Proxy stanje i predaje ih Control Plane-u. `Telemetry` ostaje podrazumevan dok se supervisor ne poveže (`supervisor_not_connected` je namerno ime razloga). Šema za Proxy već postoji. Predlog bez novog servisa: Control Plane čita iste fajlove i DVR API u read-only režimu, iza adaptera sa jasnim `available=false` kada izvor ne odgovara. Vlasnik: Control Plane.

**V3 · Tiket za reprodukciju bez `Authorization` (Control Plane + DVR/Proxy edge).** Panel mora da pusti `hls.js` sa URL-om koji sam nosi potpis u putanji (`/play/<expiry>.<sig>/…`), bez zaglavlja i kolačića (ugovor §3.1). DVR API (`dvr/api.py`) i `/proxy/{session}/…` prihvataju samo `Authorization: Bearer`; lab ih zato čita sa zaglavljem, kao što browser ne može. Potrebno: izdavanje tiketa i ivica koja potpis proverava i servira `proxy-live` i `proxy-dvr`. Vlasnik: Control Plane (izdavanje) i DVR/Proxy (posluživanje).

**V4 · Proxy Live nije posluživan.** `ProxyBridge` piše rolling Live HLS u radni direktorijum, ali nijedan proces ga ne poslužuje; MediaMTX poslužuje Original, ne Proxy. Panel traži isključivo Proxy preview (ugovor §3: „originalni video se u pregledaču ne koristi"). Vlasnik: Proxy/DVR.

**V5 · Dve audio trake u pregledaču.** Izmereno u labu: trake postoje i imaju ispravan identitet (440/880 Hz) u Original DVR-u, Proxy-ju i MediaMTX fMP4 Live-u. Panelov `hls.js/light` plejer ih ne prikazuje obe: Live fMP4 nosi drugu traku kao alternativni rendition (`EXT-X-MEDIA`), koji light build ne podržava (video radi, zvuka nema); TS sa dve audio trake daje samo traku 0. Detalji i odluka: `docs/standalone-lab.md` N2.

## Šta lab sada dokazuje o vezama

- Control Plane: kanal se stvarno kreira kroz API (`POST /api/v1/channels`), telemetrija se čita i ostaje `available=false` bez izmišljenih polja.
- DVR i Proxy rade nezavisno od Control Plane-a i potvrđuju se direktno preko DVR API-ja, ne preko panela.
- Panel se servira i dostiže stvarni API; ne prikazuje DVR/Proxy playback jer V3 i V4 ne postoje.

## Predlog koordinacije (bez preuzimanja tuđeg zadatka)

1. Control Plane vlasnik: V1 i V2 (identitet i adapter telemetrije) kao jedan mali PR sa ugovorom iz ovog dokumenta.
2. DVR/Proxy vlasnik: V3 (ivica sa potpisom u putanji) i V4 (posluživanje Proxy Live-a), plus odluka o kraju poslednjeg segmenta (vidi `docs/standalone-lab.md`).
3. Lab ostaje nepromenjen i služi kao prijemni test: kad veze postoje, `control_plane_checks` i `proxy_playback` dobijaju zamenu preko panela.
