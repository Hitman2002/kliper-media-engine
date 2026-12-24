# DVR: alternativne audio rendition rute (dizajn, nacrt)

Zaseban zadatak posle spajanja PR #45 (`acaf72b9`). Nije deo DVR-TAIL-1. Status: **nacrt**, ništa u `dvr/` nije menjano.

## Cilj

Proxy HLS (`/proxy/{session}/index.m3u8`, muxed, N audio traka) dobija master playlistu sa `EXT-X-MEDIA` renditionima po audio traci, tako da plejer bira jezik/traku. Postojeći `index.m3u8` i muxed `NNNNNNNNN.ts` ostaju **bajt-za-bajt isti**.

## Zavisnosti i podela

- Helper `proxy/renditions.py` (`audio_count`, `split_segment`, `publish`) je u PR-u #47 (draft, nije spojen); rute ga pozivaju i ne dupliraju. Rute ne počinju pre spajanja #47.
- PR #44 (ENGINE-E2E) je potrošač API-ja; ovaj zadatak ne menja njegove fajlove.
- Ovaj PR dira samo `dvr/api.py` (nove rute), testove i dokumentaciju.

## Predlog ruta (za odluku vlasnika)

- `GET /proxy/{session}/master.m3u8`: master sa `EXT-X-MEDIA TYPE=AUDIO` za svaku traku i jednom video varijantom; broj traka iz `audio_count()` prvog spremnog segmenta; 409 `no_segment_available` kao i za `index.m3u8`.
- `GET /proxy/{session}/{epoch}/v/{name}` i `.../a{N}/{name}`: izvedeni segmenti.
- Izvođenje pri čitanju sa kešom po sha256 muxed segmenta (preporuka #47), u direktorijumu sesije, uz proveru integriteta kao `verified()`; neuspeh izvođenja je 5xx, nikad tihi muxed fallback.
- Autorizacija i `Cache-Control` kao postojeće proxy rute.

## Otvorena pitanja za vlasnika

1. Izvođenje pri čitanju (keš) ili pri objavi segmenta?
2. Granica traka: master samo za sesije sa ≥2 audio trake, ili uvek?
3. Imena traka: podrazumevano „Traka N” ili iz metapodataka kanala?

## Testovi (plan, nisu izvršeni)

Bajt-identičnost `index.m3u8` i muxed segmenata pre/posle; paket-po-paket (pts, dts, size) izvedenih segmenata; sesija sa 1 i 2 audio trake; strogi `-xerror` svake rendition; uklonjen/oštećen segment daje 410 kao muxed ruta.
