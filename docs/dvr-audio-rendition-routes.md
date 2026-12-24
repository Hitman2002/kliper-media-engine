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

## Preporuke autora helpera (#47), čekaju odluku vlasnika

1. Izvođenje pri čitanju sa kešom po sha256 muxed segmenta i selektoru trake (`v`, `a0`, `a1`…); ništa se ne piše u snimljeni/Proxy direktorijum; keš ograničen po veličini i broju sesija; atomski upis (tmp + rename); neuspeh ffmpeg-a je greška za taj segment, nikad tihi muxed.
2. `master.m3u8` samo za sesije sa najmanje 2 audio trake; za 0 ili 1 traku ostaje današnji `index.m3u8` bez promene ponašanja. Broj traka iz `audio_count()` prvog segmenta, keširan po sesiji; ako se broj traka menja usred sesije, master se ne nudi.
3. Imena „Traka 1..N” po indeksu audio toka u TS-u; jezik/naslov tek kad ugovor Clipper/Proxy to prosledi (`names=`); jezik se ne izmišlja.

**Odluka vlasnika (2026-12-24):** sve tri tačke odobrene; keš dodatno ograničen po veličini, a konkurentno generisanje ograničeno. Originalni snimci i postojeći Proxy segmenti ostaju bajt-za-bajt isti. Implementacija počinje tek posle nezavisnog prihvatanja i integracije PR-a #47, na zasebnoj grani, u koordinaciji sa vlasnikom PR-a #44; otvara se zaseban draft PR. Obavezni testovi: pozitivna i negativna autorizacija, integritet, konkurentan pristup, obe audio trake.

## Testovi (plan, nisu izvršeni)

Bajt-identičnost `index.m3u8` i muxed segmenata pre/posle; paket-po-paket (pts, dts, size) izvedenih segmenata; sesija sa 1 i 2 audio trake; strogi `-xerror` svake rendition; uklonjen/oštećen segment daje 410 kao muxed ruta.

## Ažurirani ugovor helpera (#47 posle nezavisne revizije R1–R3, glava `7989b2f`, draft, CI u toku)

Prema obaveštenju autora helpera; proveriti u kodu kad se #47 spoji. Dizajn ruta se prilagođava:

1. Izvođenje je čista funkcija bez FFmpeg-a: `derive(bajtovi, selektor) -> bajtovi`, selektor `v`, `a0`, `a1`…; izvedeni segment čine originalni TS paketi izvora bajt-po-bajt (brojači kontinuiteta očuvani), PMT prepisan, za audio dodati PCR-only paketi.
2. Keš: `identity(bajtovi, selektor)` i `SegmentCache(dir).get(bajtovi, selektor)` odbacuju prazne, skraćene i izmenjene unose; `SegmentError` za ulaz koji nije ceo broj TS paketa ili nema tok. Rute koriste taj keš umesto sopstvenog; ostaje na nama ograničenje veličine keša i konkurentnog generisanja.
3. `audio_count` čita PMT (bez ffprobe); `parse(bajtovi)` vraća `(pmt_pid, pcr_pid, tokovi)`.
4. `publish(dir, names=None, bandwidth=None, codecs=None)`: BANDWIDTH se računa (RFC 8216). Pri manje od 2 trake ili neslaganju broja traka među segmentima master se povlači: ruta se vraća na `index.m3u8` i ne sme se osloniti samo na postojanje `master.m3u8`.
5. `index.m3u8` i muxed `.ts` nedirnuti. Za master pri čitanju: `master(names, bandwidth, average)` i `peak_rate(veličine, trajanja)` nad izvedenim segmentima.

Ništa od ovoga ne menja odobrene odluke vlasnika.

## Dopuna ugovora (#47, glava `6ec1886`, draft, nije spojen)

Prema obaveštenju autora helpera, proveriti u kodu kad se #47 spoji (detalji u njihovom `docs/proxy-audio-renditions.md`):

- Rute serviraju isključivo kroz `renditions.serve(session_dir, relativna_putanja) -> (bytes, epoha)`; master, playliste i segmenti nose `ep-<id>` u URI-ju; `Expired` se mapira na 410 kad epoha istekne.
- `.gen-*` više ne postoji, `.view` pokazuje na `ep-<id>`; `reap`, `publish` i `withdraw` dele lock; svaka PAT/PMT pojava se proverava.
- Autorizaciju sesije i koren (`session_dir`) određuje naša ruta pre `serve()`; ovo je tačka u kojoj su obavezni negativni testovi autorizacije (tuđa sesija, nepostojeća sesija, pokušaj izlaska iz korena).
- Ovo menja raniju odluku „sopstveno ograničenje keša i konkurentnosti na našoj strani”: šta od toga pokriva `serve()` utvrđujem čitanjem koda posle spajanja, pa tek onda dodajem samo ono što nedostaje.
