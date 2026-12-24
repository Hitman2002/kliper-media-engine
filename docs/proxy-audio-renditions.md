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

`BANDWIDTH` je vršni bitrate prema RFC 8216 §4.1: najveći odnos `bitovi / sekunde` po nizovima uzastopnih segmenata čije je ukupno trajanje između 0,5 i 1,5 ciljnog trajanja (`EXT-X-TARGETDURATION`), pa se kratak završni segment meri zajedno sa susednim, a ne sam (ako nijedan niz ne ispunjava uslov, ceo spisak je jedan niz). Rezultat je zbir video i najzahtevnije audio trake (§4.3.4.2), `AVERAGE-BANDWIDTH` je prosek; sve u tačnoj aritmetici (`Fraction`), zaokruženo naviše. Fiksnog podrazumevanog nema. Završena sesija (`#EXT-X-ENDLIST`): tačna vrednost. Rastuća sesija: donja granica koja samo raste (nikad niža od mastera koji zamenjuje). Zadat `bandwidth` ne sme biti ispod izračunate vrednosti (`ValueError`).

### R3 · objava izdanja, povlačenje, identitet, keš

- **Izdanje se objavljuje celo ili nikako.** `publish` gradi novo izdanje u izolovanom direktorijumu `.gen-<vreme>-<pid>`, izvodi i validira svaki segment, čita ga nazad sa diska, poredi ga sa objavljenim i tek onda jednim atomskim korakom premešta simbolički link `.view` na njega. Imena koja ruta služi (`master.m3u8`, `v.m3u8`, `v/`, `aN.m3u8`, `aN/`) su stabilni simbolički linkovi kroz `.view`, pa čitalac vidi ili ceo prethodni ili ceo novi prikaz. Svaki neuspeh pre tog koraka (loš segment, odbijen bandwidth, pun disk, greška pri pravljenju linkova) briše privremeni direktorijum i ostavlja objavljeno izdanje bajt-u-bajt isto. Nepromenjeni segmenti su tvrdi linkovi na prethodnu generaciju; ako je izdanje identično, ništa se ne menja. Greška posle prebacivanja (pravljenje imena `master.m3u8`) povlači prikaz, nikad pola.
- **Povlačenje.** Pad na manje od dve trake, neslaganje broja traka među segmentima, prazan indeks i nestanak `index.m3u8` povlače prikaz: master prvi, zatim ostala imena, zatim `.view`; ruta se vraća na `index.m3u8`. Izdanja iza njega briše `reap` tek posle `GRACE_SECONDS` (30 s; `grace=` u pozivu): čitalac koji je već otvorio fajl ga dočita (brisanje ne dira otvorene fajlove), a čitalac između dva pretraživanja putanje ima rok. Briše ih sledeći `publish`, `withdraw` ili `reap`; ko drži sesiju mora povremeno da pozove `reap` (retention).
- **Identitet segmenta** je `SHA-256(izvorni segment).selektor.tsfilter1` (`identity()`); `PARAMETERS` se menja kad god `derive` promeni bajtove. `SegmentCache(dir).get(bajtovi, selektor)`: ime nosi identitet i SHA-256 izvedenih bajtova; prazan, skraćen ili izmenjen unos se odbacuje i izvodi ponovo.
- **Nepodržani ulazi se odbijaju** (`SegmentError`) u `parse`, pa u `audio_count`, `derive`, `SegmentCache` i `publish`, pre bilo kakve objave: više programa u PAT-u, dva toka PMT-a sa istim PID-om (ili rezervisan/tabelarni PID), pogrešan CRC-32 PAT-a ili PMT-a, PSI sekcija koja ne staje u jedan paket, ulaz koji nije ceo broj TS paketa.
- **Ugovor za rute:** imena su simbolički linkovi; ruta ih mora pratiti (ne `O_NOFOLLOW`) i ne sme da odluči o prikazu samo po postojanju `master.m3u8`, nego po rezultatu `publish` (≥ 2) ili po tome da master postoji; posle povlačenja ime ne postoji.

## Dokazi

- `python3 -m unittest proxy.test_renditions proxy.test_renditions_integrity proxy.test_renditions_release` (41 test; `_release`: R2 na sedam uzoraka, ubrizgani neuspesi u svim fazama objave, čitaoci tokom zamene, nestanak indeksa, nepodržani TS): osam prvobitnih (nepromenjeni kriterijumi) i sedamnaest regresija: strogo `ffmpeg -xerror` dekodiranje cele `index`, `v`, `a0`, `a1`, `master` playliste i nula neoznačenih prekida brojača po PID-u na 25, 59,94 i Half FPS (≥ 4 segmenta); video paketi su bajt-u-bajt izvor; PTS/DTS/veličine po traci; očuvan izvorni diskontinuitet; PCR-only paketi; BANDWIDTH (završena/rastuća sesija, odbijanje niske vrednosti); pad na jednu traku, zamena redosleda traka, prazan/skraćen fajl, istovremena objava; identitet i keš.
- Reprodukcija pre i posle: `docs/evidence/proxy-renditions-2/` (R1–R3, `c14fb73`) i `docs/evidence/proxy-renditions-4/` (nalazi `7989b2f`: kratki završeci, neuspešne objave, nestanak indeksa, nepodržani TS).
- Pregledači (PR #46, `audio-tracks.spec.ts` na novom izvedenom skupu, 60 s, dva tona): Chromium 2/2 (izbor obe trake; ton 440 → 880 Hz), Firefox i WebKit: izbor trake prolazi, testovi tona su po dizajnu samo za Chromium (preskočeni).

## Granice i otvorene odluke

- Nije povezano sa Proxy worker-om, DVR API-jem ni ivicom (#44). Ovaj PR ne menja ugovor Proxy→DVR.
- Pretpostavke izvora (Proxy `-f hls`): jedan program, PMT stane u jedan paket, trake se razlikuju po PID-u; sve ostalo se odbija sa `SegmentError`.
- Audio rendition ima ubačene PCR-only pakete (po jedan na svaki PCR izvora); video rendition ne.
- Cena: izvođenje je čist rad nad bajtovima (bez dodatnog procesa), ali Live prozor od 8 segmenata zauzima oko 1× dodatnog prostora. Za DVR odluka vlasnika: izvoditi pri čitanju (`SegmentCache`) ili pri upisu u `proxy_store`.
- Imena traka su podrazumevano „Traka N"; stvarna imena/jezici tek kad ih Proxy prosledi (`names=`).
- Original Live (MediaMTX fMP4) već izlaže alternativne renditione; ovo rešava samo Proxy.
- Proxy kontrakt `frame map` radi nad muxed segmentima i ostaje neizmenjen; rendition segmenti se ne mapiraju na kadrove.
