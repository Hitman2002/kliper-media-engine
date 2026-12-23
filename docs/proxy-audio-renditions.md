# Alternativni audio renditioni za Proxy Live i Proxy DVR

Odluka vlasnika: operator bira obe audio trake u administratorskom plejeru; Original i Proxy čuvaju sve ugovorene trake i sinhronizaciju.

## Zašto je potreban

`proxy/profile.py` (`command()`: `-map 0:v:0 -map 0:a? -c:a copy`, `-f hls`) piše MPEG-TS segmente sa video tokom i svim audio tokovima. hls.js iz takvog segmenta uzima samo prvi audio PID (izmereno u STANDALONE-LAB-1.1: čuje se samo traka 0), pa plejer nema šta da ponudi. HLS-ov način za izbor trake su alternativni audio renditioni (`EXT-X-MEDIA:TYPE=AUDIO`) sa zasebnim audio segmentima.

## Odgovornosti (ko šta)

| Komponenta | Vlasnik | Šta se menja |
|---|---|---|
| `proxy/renditions.py` (ovaj PR) | Proxy modul | novi helper, bez izmene postojećih fajlova osim CI liste testova |
| Proxy worker, objava Live prozora | Proxy modul | poziv `renditions.publish(live_dir)` posle atomske objave segmenta (nije u ovom PR-u) |
| `dvr/api.py` rute `/proxy/{session}/...` | DVR modul (PR #45 menja samo `dvr/segmenter.py`; nema preklapanja) | posle spajanja #45: master i rendition playliste/segmenti za sesije sa ≥ 2 trake |
| `control_plane/playback.py` (PR #44) | ENGINE-E2E | `live_file` dozvoljava samo `index.m3u8` i `NNNNNNNNN.ts`; treba dozvoliti `master.m3u8`, `v.m3u8`, `aN.m3u8` i `{v,aN}/NNNNNNNNN.ts`, a tiket za reprodukciju da pokazuje na `master.m3u8` kad postoji |
| Admin plejer (PR #46) | Frontend | već prikazuje izbor kad HLS ima ≥ 2 audio renditiona |

## Kako radi

Muxed izlaz (`index.m3u8` + segmenti) ostaje jedini izvor istine: njegovi hash-evi, mapa kadrova i ugovor Proxy→DVR se ne menjaju. Pored njega nastaje drugi pogled:

```
master.m3u8          EXT-X-MEDIA audio (Traka 1 DEFAULT, Traka 2) + jedna video varijanta
v.m3u8,  v/N.ts      samo video
a0.m3u8, a0/N.ts     samo audio traka 0 (a1, a2 ... po broju traka)
```

Svaki izvedeni segment je `ffmpeg -c copy -copyts` iz istog muxed segmenta: ista paketa, isti PTS/DTS, bez dekodiranja i bez ponovnog kodiranja. Sinhronizacija je zato očuvana po konstrukciji (iste granice segmenata i isti vremenski domen), a ne po meri. Jedna traka ili nijedna: nema pogleda, plejer radi kao do sada. Putanje u playlistama su relativne, pa potpisana putanja tiketa (#44) važi za sve rendition fajlove.

## Dokazi

- `python3 -m unittest proxy.test_renditions` (8 testova): master sa dva `EXT-X-MEDIA`; `index.m3u8` netaknut; za svaki segment i svaku traku `(pts, dts, size)` svih paketa izvedenog segmenta je identičan muxed segmentu; trake zadržavaju identitet (440 Hz / 880 Hz); svaki audio rendition ima tačno jedan audio tok; idempotentno i brisanje segmenata koji su izašli iz prozora; jedna traka ⇒ bez pogleda; pogrešan broj imena ⇒ greška.
- Pregledači: izvedeni rendition skup (60 s, dva tona) kao fixture za `frontend/e2e/audio-tracks.spec.ts` iz PR #46: izbor obe trake i napredovanje slike u Chromium-u, Firefox-u i WebKit-u; u Chromium-u i ton 440 → 880 Hz posle prebacivanja.

## Granice i otvorene odluke

- Nije povezano sa Proxy worker-om, DVR API-jem ni ivicom (#44); to su izmene vlasnika iz tabele. Ovaj PR ne menja ugovor Proxy→DVR.
- Cena: za Live prozor od 8 segmenata dodatni ffmpeg `-c copy` po segmentu (2 s, 300 kb/s) i oko 1× dodatnog prostora na disku. Za DVR odluka vlasnika: izvoditi pri čitanju (keš po hash-u segmenta) ili pri upisu u `proxy_store` (dvostruko skladište).
- Imena traka su podrazumevano „Traka N"; stvarna imena/jezici dolaze iz metapodataka ulaza tek kad ih Proxy prosledi (`names=`).
- Original Live (MediaMTX fMP4) već izlaže alternativne renditione (STANDALONE-LAB-1.1); ovo rešava samo Proxy.
- Proxy kontrakt `frame map` radi nad muxed segmentima i ostaje neizmenjen; rendition segmenti se ne mapiraju na kadrove.
