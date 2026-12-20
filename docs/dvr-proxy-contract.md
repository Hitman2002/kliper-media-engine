# Phase 2B.1 · Ugovor DVR / Proxy / Clipper

> **Zamenjeno:** od Phase 2B.2 važi [Contract v2.0](dvr-contract-v2.md). Ovaj dokument opisuje legacy 1.0, koji DVR i dalje prima, ali ga ne proglašava potvrđenim ako vremenski domen nije dokaziv.

Osnova: Proxy [PR #14](https://github.com/Hitman2002/kliper-media-engine/pull/14), SHA `e1de25deee0c837e05d9b6e2732bdb814ea27898`, i njegova predaja "DVR-2C-handoff" (predlog v1 od 17.12.2026). Proxy grana nije menjana. DVR ne sadrži proxy encoder.

## 1. Zajednički vremenski domen

```mermaid
sequenceDiagram
    participant G as Gateway
    participant R as DVR recorder
    participant P as Proxy Branch
    participant S as Proxy DVR
    G->>R: TS (originalni PTS), vreme prijema
    R->>R: prvi keyframe: sidro i red u katalogu
    R->>P: epoch(session, utc_anchor, discontinuity, original_pts, elapsed_us, fps)
    R->>P: isti TS paketi (PAT/PMT, od keyframe-a)
    R->>R: zatvara originalni segment
    P->>S: (metadata, payload)
    S->>S: provera, atomski upis para, katalog
```

- **Sidro** je UTC prijema prvog keyframe-a na gateway-u i PTS tog kadra. To je vreme prijema, uključujući SRT kašnjenje, a ne vreme kamere. Vreme zatvaranja segmenta se nigde ne koristi.
- Upisuje se kada kadar stigne. FPS se određuje iz prvih 8 DTS koraka (oko 0,3 s pri 25 FPS) i tada se epoha najavljuje. `GET /api/v1/sessions/{id}/epochs` je dostupan pre prvog segmenta.
- `discontinuity` je broj originalnog timeline-a. Ne ponavlja se, ni posle restarta.
- `utc_anchor` sesije je sidro timeline-a 0 i ne menja se.
- **Priključak:** `Channel(..., observer=)` daje `epoch(dict)`, `data(bytes ≤ 32712)`, `end(discontinuity)`. Ne sme da blokira; izuzetak ga uklanja, a original nastavlja. Adapter prema `proxy.branch.Branch` je za sada samo u [dev/dvr_proxy_lab.py](../dev/dvr_proxy_lab.py).

### MediaMTX ne čuva PTS

Izmereno sa [dev/dvr_pts_probe.py](../dev/dvr_pts_probe.py) (MediaMTX 1.21.2, SRT publish i read, loopback): izvor počinje na PTS 90126000, a svaki kadar na izlazu ima pomak **−90126000** otkucaja, isti za dva čitača ([rezultat](evidence/phase2b1/mediamtx-pts.json)). Proxy koji čita preko MediaMTX-a bez konverzije dobija pogrešne `original_pts`. Pomak zavisi od publisher sesije, pa bi ga trebalo utvrditi posle svakog reconnect-a. Preporuka je priključak iznad, koji konverziju ne traži.

## 2. Trajni Proxy DVR

Modul [`dvr/proxy_store.py`](../dvr/proxy_store.py). Ključ je `(recording_session_id, "proxy", epoch, sequence)`, gde je `epoch` polje `discontinuity`.

```
sessions/<sid>/proxy/<epoch>/<sequence 9 cifara>/segment.ts
                                                 map.json
```

| Zahtev | Kako |
|---|---|
| Par zajedno | oba fajla u privatnom direktorijumu, `fsync`, jedno preimenovanje, zatim red u katalogu |
| Dostupnost | `READY` tek posle reda u katalogu; pri čitanju se proverava SHA-256 |
| Integritet | SHA-256 za TS, za bajtove mape i za normalizovani sadržaj mape (pravilo iz predaje) |
| Provera | mapa: neprekinuti indeksi, rast PTS-a, konstantan `mux_offset`, opsezi, isto sidro kao sesija. TS: keyframe na početku i video PTS tačno jednak `frames` |
| Ponovljen par | `duplicate`, bez novog upisa |
| Isti ključ, drugi sadržaj | `conflict`; potvrđeni par ostaje, sporni se čuva u `proxy/conflicts/` (najviše 8 po sesiji) |
| Rupe | računaju se iz sačuvanih sekvenci i `finish_epoch(last_sequence, failure)`; bez završnog statusa kraj je `UNKNOWN` |
| Oporavak | `recover(session_id)`: briše nedovršene `.tmp-*`, upisuje proverljive parove, ostale ostavlja nedostupne |
| Kvota | proxy se odbija iznad 95 % kvote, da ostane mesta originalu |
| Retencija i arhiva | ništa se ne briše; arhiva kopira parove, `catalog.json` (epohe, rupe) i originalne timeline-e |

`recover` pokreće koordinator posle restarta; API ga ne poziva sam. Ulaz je Python poziv `ingest(metadata, payload)`, bez HTTP ingest rute.

**Playliste su odvojene:** original `/dvr/{sid}/index.m3u8`, proxy `/proxy/{sid}/index.m3u8`, isti session ID. Proxy lista je EVENT sa fiksnim `TARGETDURATION` (`proxy_target_seconds`, najviše 8 s = 720000 otkucaja u oba domena, strože se sme, više ne); duži segment se odbija. Par koji stigne posle novijeg čuva se i vidi preko API-ja, ali se ne umeće u listu (`in_event_playlist=false`). `ENDLIST` se dodaje kada je sesija završena i sve epohe javile završetak, ili 120 s posle kraja sesije.

## 3. API za Clipper backend i Admin frontend

Sve rute traže Bearer. Uloga `monitor` čita sve i ne može da pokreće ni zaustavlja; namenjena je Clipper backend-u. Šema: [dvr-openapi.json](dvr-openapi.json).

| Potreba | Ruta |
|---|---|
| Original segmenti, vremenske reference, SHA-256 | `GET /api/v1/sessions/{id}/segments?start=&end=` |
| Original sadržaj | `GET /dvr/{id}/seg_NNNNNNNN.ts` |
| Epohe (rano sidro) | `GET /api/v1/sessions/{id}/epochs` |
| Proxy segmenti: ključ, status, opsezi, hash-evi, URL-ovi | `GET /api/v1/sessions/{id}/proxy/segments?start=&end=` |
| Jedan proxy segment | `GET /api/v1/sessions/{id}/proxy/segments/{disc}/{seq}` |
| Proxy sadržaj | `GET /proxy/{id}/{disc}/{seq9}.ts` |
| Vremenska mapa, neizmenjeni bajtovi, `ETag`=SHA-256 | `GET .../proxy/segments/{disc}/{seq}/map` |
| Tačan originalni kadar za `proxy_pts` | `GET .../proxy/segments/{disc}/{seq}/resolve?proxy_pts=` |
| Dostupni opsezi, diskontinuiteti, rupe, konflikti | `GET /api/v1/sessions/{id}/availability` |

`resolve` vraća `input_frame`, `original_pts`, `utc`, `utc_us` i `original.status`: `READY` (sa brojem segmenta), `PENDING`, `NOT_AVAILABLE` ili `UNVERIFIED` (proxy epoha nema originalni timeline sa istim PTS i UTC referencama). Nikada ne bira najbliži kadar. Statusi proxy segmenta: `READY`, `MEDIA_MISSING`, `MAP_MISSING`; u listi se proverava veličina, a pri čitanju hash. Greške: 401, 404 `segment_not_found` / `frame_unavailable`, 409, 410 `media_missing` / `map_missing`.

Za `[IN, OUT)` backend razrešava oba kraja i proverava da `availability` pokriva ceo opseg bez diskontinuiteta. Ako originalni segment ima `independent=false`, preuzima i prethodne do prvog nezavisnog. Engine ne seče.

### Browser player (predlog, nije implementiran)

Admin ni `monitor` token ne smeju u browser. Predlog:

1. Clipper backend, sa svojim tokenom, traži `POST /api/v1/sessions/{id}/playback-grants`.
2. Engine vraća `/play/{expiry}.{hmac}/index.m3u8`, gde je `hmac = HMAC-SHA256(serverski ključ, session|proxy|expiry)`.
3. Relativni URI-ji segmenata nasleđuju grant iz putanje, pa hls.js i Safari ne trebaju zaglavlje.

Grant važi ograničeno (npr. 4 h), za jednu sesiju i samo za proxy; mape i original ne otvara. Potrebni su TLS, CORS samo za Clipper origin, redakcija putanje u logovima i rotacija ključa za opoziv. Dok se ovo ne odobri, Clipper backend može sam prosleđivati Proxy HLS pod svojom korisničkom sesijom.

## 4. Rezultati

Svi lokalno, 17.12.2026.

**Prijemni test** ([test_proxy_store.py](../dvr/tests/test_proxy_store.py)): 14 parova i 1065 kadrova iz predaje. Svaki kadar i svih pet kontrolnih upita daju očekivane vrednosti. Mapa prvog segmenta čita se preko API-ja tokom snimanja, posle upisa ostalih 13 parova, posle novog čitača, posle finalizacije i posle nove sesije na istom kanalu. Izvršeno sa isporučenim TS bajtovima (`KLIPER_DVR_2C_ZIP`) i u CI obliku, gde su TS zamenjeni minimalnim tokom sa istim PTS. Mape su u `dvr/tests/fixtures/dvr-2c`.

Ovi uzorci ne prolaze kroz recorder: test sam registruje sesiju i sidro. "Isteklo iz Live prozora" proverava sledeći test.

**Recorder i pravi Proxy modul** ([dvr_proxy_lab.py](../dev/dvr_proxy_lab.py), [rezultat](evidence/phase2b1/proxy-lab.json)): sintetički 640×360, 25 FPS, dve AAC trake, 30 s i zatim 10 s posle reconnect-a, u realnom tempu, CPU libx264, bez gateway-a i mreže.

| Provera | Rezultat |
|---|---|
| Proxy segmenti čitljivi dok snimanje traje | 14 |
| Sačuvano / propušteno | 20 / 0, dve epohe, bez rupa i konflikata |
| Mapirani kadrovi čiji `original_pts` postoji u Original DVR-u | 1000 od 1000, svi `READY` |
| Prva mapa posle reconnect-a, Stop-a i novog čitača | neizmenjena |

Živi Proxy ima rotirajuću listu od pet segmenata, pa je prva mapa čitana iz DVR-a pošto je iz nje ispala. Poklapanje je provereno po PTS, ne po sadržaju slike.

**Scenario sa pravim gateway-em** ([rezultat](evidence/phase2b1/gateway-scenario.json)), ponovljen posle izmene recorder-a: čitanje tokom snimanja, reconnect, `kill -9` i zaustavljen recorder ostali su u jednoj sesiji; sesija A nepromenjena posle B; 45 od 45 segmenata bajt identično; Live bez gubitaka. Gateway nije menjan.

### CI i lokalni padovi

Gateway CI na commit-u `0f7af72` završio je uspešno (`integration`: 68 testova, 10 preskočeno). Četiri lokalna pada:

- Tri race testa: lokalna slika `kliper-srt-peer:phase1a1-test` je od 13.12., a `race.c` je menjan 15. i 16.12. Sa slikom izgrađenom iz trenutnih izvora sva tri prolaze na DVR gateway-u.
- `test_pilot_operations_preserve_staging_fixture`: zahteva Docker Desktop ili GitHub runner; prolazi u CI.

## 5. Ograničenja

### Blokade za integraciju

1. **Produkcioni adapter** recorder → `Branch` → `ProxyStore` čeka da PR #14 i #16 budu u istoj grani. Treba odlučiti da li Proxy radi u recorder procesu (predlog za v1) ili u zasebnom procesu preko drugog socketa. Adapter mora pozvati `finish_epoch` i `recover`.
2. **Autorizacija browser playera** čeka odluku o predlogu iznad.
3. **Kratki prekid proxy-ja bez prekida originala:** kada Proxy padne usred timeline-a, adapter ga ne pokreće ponovo do sledeće originalne epohe. Za ponovni start potreban je dogovor o referentnom paru (pitanje 3).

### Kasnije

| Ograničenje | Posledica | Predlog |
|---|---|---|
| Nepotpun frejm na kraju segmenta presečenog prekidom ili Stop-om | greška dekodera na repu | pri prekidu odbaciti poslednju video jedinicu koja nije potvrđena sledećim PES zaglavljem |
| GOP duži od dozvoljenog segmenta daje `independent=false` | seek u taj segment traži prethodni | `TARGETDURATION` po kanalu iz konfiguracije, veći od GOP-a; rez samo na keyframe-u |
| Originalni `TARGETDURATION` zavisi od prvog segmenta | isto | isto; proxy već ima fiksnu vrednost |
| Kvota nije tvrda | drugi upisi i trka dva procesa mogu je preći | poseban volumen ili filesystem project quota, uz administratora |
| EVENT lista i `availability` proveravaju svaki fajl pri svakom zahtevu | sporo pri dugim sesijama i više gledalaca | keš po broju segmenata i stanju sesije |
| Prelazak 33-bitnog sata (oko 26,5 h) | DVR ga odmotava, Proxy nije potvrđen | pitanje 1 |

## 6. Pitanja i zahtevi za Proxy Codex

DVR ne traži nijednu promenu da bi gornja integracija radila. Za sledeću verziju:

1. **Wrap PTS:** potvrditi šta `original_pts` u `frames` sadrži posle prelaska 2^33. Predlog: odmotana vrednost, rastuća unutar epohe, počev od `Epoch.original_pts`.
2. **Verzija ugovora:** dodati polje `contract_version` u poruku.
3. **Ponovni start samo proxy-ja:** prihvata li `Epoch` referentni par iz sredine originalnog timeline-a, sa novim brojem `discontinuity` iz posebnog opsega? DVR danas originalnu pokrivenost povezuje samo kada se referentni par tačno poklapa.
4. **Završni status:** potvrditi da koordinator uvek dobija `Branch.status()` i posle greške u konstruktoru ili procesu.
5. **Red od tri para:** `ingest` radi `fsync`; na sporom disku par se gubi. Da li je potreban veći red ili potvrda sa ponovnom isporukom?
6. **Trajanje segmenta:** `gop` i `fps=half` moraju dati segment ≤ 8 s (GOP 100 i polovina od 24 FPS daju oko 8,3 s i na samoj su granici).
7. **Encoder pri startu:** `backend=auto` probno pokreće NVENC. Koordinator treba izričito da zada `cpu` ili `nvenc`.
