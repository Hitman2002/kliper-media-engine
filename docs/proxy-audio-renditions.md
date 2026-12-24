# Alternativni audio renditioni za Proxy Live i Proxy DVR

Odluka vlasnika: operator bira obe audio trake u administratorskom plejeru; Original i Proxy čuvaju sve ugovorene trake i sinhronizaciju.

## Zašto je potreban

`proxy/profile.py` (`command()`: `-map 0:v:0 -map 0:a? -c:a copy`, `-f hls`) piše MPEG-TS segmente sa video tokom i svim audio tokovima. hls.js iz takvog segmenta uzima samo prvi audio PID (izmereno u STANDALONE-LAB-1.1: čuje se samo traka 0), pa plejer nema izbor trake. Alternativni audio renditioni (`EXT-X-MEDIA`) su standardan način da pregledač ponudi svaku traku.

## Odgovornosti (ko šta)

| Komponenta | Vlasnik | Šta se menja |
|---|---|---|
| `proxy/renditions.py` (ovaj PR) | Proxy modul | helper bez spoljnih programa, bez izmene postojećih fajlova osim CI liste testova |
| Proxy worker, objava Live prozora | Proxy modul | poziv `renditions.publish(live_dir)` posle atomske objave segmenta (nije u ovom PR-u) |
| `dvr/api.py` rute `/proxy/{session}/...` | DVR modul | posle spajanja ovog PR-a: master i rendition playliste/segmenti za sesije sa ≥ 2 trake, kroz `derive`/`SegmentCache` |
| `control_plane/playback.py` (PR #44) | ENGINE-E2E | dozvoliti `master.m3u8`, `v.m3u8`, `aN.m3u8` i `{v,aN}/NNNNNNNNN.ts`; tiket pokazuje na `master.m3u8` samo dok `publish` vraća ≥ 2 (ne samo prema postojanju fajla) |
| Admin plejer (PR #46) | Frontend | već prikazuje izbor kad HLS ima ≥ 2 audio renditiona |

## Kako radi (PROXY-RENDITION-2)

Muxed izlaz (`index.m3u8` + segmenti) ostaje jedini izvor istine: njegovi hash-evi, mapa kadrova i ugovor Proxy→DVR se ne menjaju. Pored njega nastaje drugi pogled:

```
master.m3u8          EXT-X-MEDIA audio (Traka 1 DEFAULT, Traka 2) + jedna video varijanta
v.m3u8,  v/N.ts      samo video
a0.m3u8, a0/N.ts     samo audio traka 0 (a1, a2 ... po broju traka)
```

**Izvedeni segment je čista funkcija `derive(bajtovi_izvora, selektor)`** (`v`, `a0`, `a1` …), bez FFmpeg-a. Sastoji se od originalnih TS paketa izvora, kopiranih bajt po bajt: PAT i SDT, svi paketi izabranog PID-a (brojači kontinuiteta, adaptation polja, PES sadržaj, PTS i DTS nepromenjeni) i PMT prepisan tako da navodi samo izabrani tok (isti PID, brojač i verzija; novi CRC-32). Jedini paketi koji nisu iz izvora su PCR-only paketi koji audio renditionu trebaju na sopstvenom PID-u: nose PCR vrednosti izvora i ponavljaju brojač prethodnog paketa tog PID-a (ISO/IEC 13818-1: adaptation-only paketi ne uvećavaju brojač). Dekodiranja i ponovnog kodiranja nema.

Zato brojači kontinuiteta po PID-u prelaze granice segmenata tačno kao u izvoru, a legitiman (označen) diskontinuitet izvora ostaje gde je bio.

### R1 · kontinuitet

Prvi kandidat (`c14fb73`) je pokretao poseban FFmpeg muxer po segmentu, pa su se brojači svakog izvedenog segmenta vraćali na 0. Strogo čitanje cele `v.m3u8`/`master.m3u8` je padalo (`Packet corrupt`, kod 183) na sva tri profila. Ispravka je opisana gore; `index.m3u8` i originalni segmenti se ne čitaju za pisanje.

### R2 · BANDWIDTH

Fiksnih 400000 bit/s je uklonjeno. `BANDWIDTH` je vršni bitrate segmenta (RFC 8216 §4.3.4.2, `bajtovi · 8 / EXTINF`) video rendition plus najzahtevnije audio trake, iz stvarnih veličina izvedenih segmenata; `AVERAGE-BANDWIDTH` je prosek. Završena sesija (`#EXT-X-ENDLIST`): tačna vrednost. Rastuća sesija: vrednost nad segmentima koji postoje, koja nikad nije niža od mastera koji zamenjuje (prozor koji klizi ne smanjuje je). Argument `bandwidth` nije obavezan; ako se zada, ne sme biti ispod izračunate vrednosti (`ValueError`).

### R3 · ponovna objava, identitet, keš

- Identitet izvedenog segmenta je `SHA-256(izvorni segment).selektor.tsfilter1` (`identity()`); `PARAMETERS` se menja kad god `derive` promeni bajtove.
- `publish` ponovo izvodi svaki segment i piše fajl samo ako nedostaje ili se razlikuje (prazan, skraćen ili zamenjen sadržaj pod istim imenom se menja); već posluženi neizmenjeni fajlovi se ne diraju. Pisanje je atomsko (jedinstveni privremeni fajl, `fsync`, `rename`), a pozivi se serijalizuju zaključavanjem u direktorijumu. Redosled: segmenti, playliste, master poslednji.
- Pad na manje od dve trake, ili neslaganje broja traka među segmentima, **povlači ceo pogled** (master prvi, zatim playliste i segmenti): ruta se vraća na `index.m3u8`. Preostale `aN` iznad novog broja traka se brišu.
- `SegmentCache(dir).get(bajtovi, selektor)` za DVR izvođenje pri čitanju: ime fajla nosi identitet i SHA-256 izvedenih bajtova; prazan, skraćen ili izmenjen unos se odbacuje, briše i izvodi ponovo. Ulaz koji nije ceo broj TS paketa ili nema traženi tok → `SegmentError`.

## Dokazi

- `python3 -m unittest proxy.test_renditions proxy.test_renditions_integrity` (25 testova): osam prvobitnih (nepromenjeni kriterijumi) i sedamnaest regresija: strogo `ffmpeg -xerror` dekodiranje cele `index`, `v`, `a0`, `a1`, `master` playliste i nula neoznačenih prekida brojača po PID-u na 25, 59,94 i Half FPS (≥ 4 segmenta); video paketi su bajt-u-bajt izvor; PTS/DTS/veličine po traci; očuvan izvorni diskontinuitet; PCR-only paketi; BANDWIDTH (završena/rastuća sesija, odbijanje niske vrednosti); pad na jednu traku, zamena redosleda traka, prazan/skraćen fajl, istovremena objava; identitet i keš.
- Reprodukcija pre i posle: `docs/evidence/proxy-renditions-2/` (`repro.py`, `before-c14fb73.json`, `after.json`, `README.md`).
- Pregledači (PR #46, `audio-tracks.spec.ts` na novom izvedenom skupu, 60 s, dva tona): Chromium 2/2 (izbor obe trake; ton 440 → 880 Hz), Firefox i WebKit: izbor trake prolazi, testovi tona su po dizajnu samo za Chromium (preskočeni).

## Granice i otvorene odluke

- Nije povezano sa Proxy worker-om, DVR API-jem ni ivicom (#44). Ovaj PR ne menja ugovor Proxy→DVR.
- Pretpostavke izvora (Proxy `-f hls`): jedan program, PMT stane u jedan paket, trake se razlikuju po PID-u; sve ostalo se odbija sa `SegmentError`.
- Audio rendition ima ubačene PCR-only pakete (po jedan na svaki PCR izvora); video rendition ne.
- Cena: izvođenje je čist rad nad bajtovima (bez dodatnog procesa), ali Live prozor od 8 segmenata zauzima oko 1× dodatnog prostora. Za DVR odluka vlasnika: izvoditi pri čitanju (`SegmentCache`) ili pri upisu u `proxy_store`.
- Imena traka su podrazumevano „Traka N"; stvarna imena/jezici tek kad ih Proxy prosledi (`names=`).
- Original Live (MediaMTX fMP4) već izlaže alternativne renditione; ovo rešava samo Proxy.
- Proxy kontrakt `frame map` radi nad muxed segmentima i ostaje neizmenjen; rendition segmenti se ne mapiraju na kadrove.
