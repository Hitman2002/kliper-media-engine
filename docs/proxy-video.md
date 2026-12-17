# Phase 2C · Proxy Video

Za integrisani režim koristiti [ugovor 2.0](proxy-contract-v2.md). Opis u nastavku dokumentuje prvobitni legacy režim.

Implementacija za lokalnu proveru sa zasebnim potrošačem MPEG-TS toka. Osnova je ab09fc3. Nema promena lifecycle-a, gateway-a, servisa ili DVR skladišta.

```mermaid
flowchart LR
    G[Gateway / MediaMTX] --> L[Original Live]
    G --> O[Original DVR]
    G -. nezavisna TS pretplata .-> Q[Branch.offer]
    Q --> F[FFmpeg CPU ili NVENC]
    F --> V[Provera kadrova i PTS]
    V --> P[Proxy Live HLS]
    V --> D[Red zatvorenih segmenata]
    D -. DVR adapter .-> R[Proxy DVR]
    P --> B[Clipper player]
    R --> B
    O --> E[Clipper backend]
    V --> M[Mapa po sesiji i epohi]
    M --> E
```

Isprekidane veze su mesta buduće integracije. Vlasnik kanala otvara poseban reader na internom fan-out izlazu i prosleđuje MPEG-TS u originalnom vremenskom domenu. Ne povezivati preko blokirajućeg tee na putanji originala. Live izlaz je rotirajuća lista za postojeći autorizovani HLS origin. Izložiti samo index.m3u8 i pripadajuće numeričke TS fajlove. Zabraniti listanje, private.m3u8 i JSON u browseru. HTTP rute, autorizacija, automatsko pokretanje i trajna retencija ostaju kod timova za integraciju.

## Pokretanje i granice

Linux, Python 3.12, FFmpeg i ffprobe 6.1.1 (Ubuntu 24.04), libx264, drawtext i DejaVu za test. Iz korena checkout-a u prazan radni prostor pokrenuti sledeće komande.

```sh
python3 -m unittest proxy.test_proxy
python3 -m proxy.check /tmp/kliper-pairs
python3 -m proxy /tmp/kliper-live proxy/example.json < /tmp/kliper-pairs/original-0.ts
```

Primer objavljuje /tmp/kliper-live/match/0/index.m3u8. CLI čita privatni stdin i ispisuje početni i završni status. Za kontinuirano praćenje i predaju DVR-u koristiti Python interfejs.

```python
from datetime import datetime, timezone
from proxy.branch import Branch, Profile
from proxy.timeline import Epoch

epoch = Epoch("match", datetime(2026, 1, 1, tzinfo=timezone.utc), 0, 900000, 0, "25/1")
branch = Branch(root, epoch, Profile(), record=True)
# Na zasebnom subscriber-u za svaki blok
accepted = branch.offer(chunk)
# Na DVR worker-u
metadata, payload = branch.dvr.get(timeout=10)
# Na kontrolnoj niti
observed = branch.status()
# Po EOF
final = branch.finish()
```

Konstrukcija, probe, obrada izuzetaka i finish pripadaju kontrolnoj niti. Ako offer vrati False, odjaviti samo proxy. Ulaz 128 × najviše 64 KiB, mapa 4096 uzoraka, DVR tri zatvorena segmenta do 16 MiB po segmentu. Pun ulaz ili mapa prekida epohu. Pun DVR odbacuje novi segment i povećava dvr_missed. DVR detektuje rupu po sequence i završnom statusu. Javna lista ima pet segmenata, privatna osam uz FFmpeg rezervu za brisanje. Limit veličine se proverava po zatvaranju. Posebno ograničiti volumen i memoriju pri deploy-u. Supervisor je odgovoran za uklanjanje ugašenih Live direktorijuma nakon isteka čitalaca.

Dva slota po Python procesu, po dve niti za dekoder, filter i CPU encoder, GPU 0 sa osam površina. To nisu sistemske kvote. Pri zasebnim CLI procesima supervisor mora ograničiti zbirni broj poslova. PID, backend, izlazni kod, dubina reda, poslednja sekvenca i greška dostupni su u statusu. Posle 30 s bez segmenta gasi se samo sopstveni FFmpeg. Restart zahteva novu epohu, direktorijum se nikad ne prepisuje. Vlasnik sesije deduplikuje start po session i discontinuity.

## Profili

| Parametar | Podrazumevano | Uticaj |
|---|---|---|
| height | 720, parna 144–1080 | Širina proporcionalna, parna. Veća slika zahteva više obrade i više bitova za isti kvalitet. |
| kbps | 3500, maxrate isti, buffer 7000 kb | Veći protok čuva detalje i povećava mrežu i disk. VBV dopušta kratke skokove i utiče na baferovanje. |
| fps | source ili half | Bez prisilnog CFR. Half zadržava svaki drugi kadar i smanjuje rad enkodera uz grublje označavanje. |
| gop | 100, bez scenecut-a | Duži GOP poboljšava kompresiju i usporava seek i zatvaranje. HLS cilj 2 s čeka sledeći keyframe, pa je na 25 FPS prvi segment 4 s. |
| codec | h264, opciono hevc | yuv420p. HEVC može smanjiti protok uz veću cenu CPU i ograničenja playera. |
| gpu_preset / cpu_preset | p4 / veryfast | Sporiji preset obično poboljšava kompresiju, povećava opterećenje i može povećati kašnjenje. |
| audio | copy, aac ili none | Copy čuva sve mapirane trake uz minimalan rad. AAC dodaje kodiranje i priming. None uklanja audio i mogućnost audio poravnanja. |
| backend / nvdec | auto / false | Auto pokušava jedan NVENC kadar i prelazi na CPU ako proba ne uspe. Eksplicitni nvenc prijavljuje nedostupnost. CUDA dekodiranje je opciono, skaliranje je softversko. Trošak prenosa GPU–CPU meriti posebno. |

Tokom greške usred rada nema nevidljive promene enkodera. Ponovo izabrati profil u narednoj epohi. Lokalno potvrđeni H.264 CPU, copy, source i half. HEVC, AAC transcode, NVENC i NVDEC zahtevaju posebnu potvrdu.

## Predlog ugovora sa DVR i Clipper timovima

Četiri odvojena izvora imaju isti channel i assignment kontekst iz kontrolnog sloja. session je nepromenljivi recording_session_id, nezavisan od kanala i utakmice. Original DVR tim predaje sidro UTC i par original_pts i elapsed_us za svaku epohu. elapsed_us je proteklo vreme od sidra do tog PTS-a, uključujući prekid. Obe grane moraju posmatrati isti demuxovani video pre bilo kakvog retimestamp-a. Ako reader menja PTS, integrator prvo mora obezbediti verifikovanu konverziju. Bez toga nema garancije poravnanja.

DVR dobija (metadata, bytes) za svaki zatvoren TS. Ključ za deduplikaciju je (session, source, discontinuity, sequence). Trajno kopiranje, potvrda dostupnosti, zajednički indeks rupa i autorizovani playback pripadaju DVR-u. closed znači da je muxer zatvorio segment. Dostupnost oba DVR opsega potvrđuje tek DVR indeks. Original_ticks u proxy mapi opisuje odgovarajući izvorni interval, ne stanje originalne arhive.

- Jedinica PTS je 1/90000 s. UTC = utc_anchor + elapsed_us u mikrosekundama + (ulazni PTS − original_pts) / 90000 u sekundama. PROGRAM-DATE-TIME prati prvi prikazani kadar, nezavisno od vremena upisa.
- frames sadrži [redni broj dekodiranog ulaznog kadra u epohi, original PTS, proxy PTS]. showinfo prethodi selekciji. Posle kodiranja ffprobe sortira video pakete po PTS, nezavisno od DTS/B redosleda. Očekuje se jedan paket po prikazanom kadru i konstantan mux_offset_ticks. Neslaganje prekida objavu. Za poznat CFR poslednji kraj se procenjuje racionalnim FPS i frame_step. VFR i prelaz 33-bitnog sata zahtevaju novu proveru i eksplicitnu granicu epohe.
- Opsezi su poluotvoreni. locate zahteva tačan proxy PTS, sesiju i epohu. Za OUT na prvom isključenom kadru koristiti njegov originalni PTS. Kod half između dva prikazana uzorka postoji dodatni originalni kadar. Ne zaključivati po broju segmenta, audio hash-u ili browser currentTime bez potvrde prikazanog uzorka.
- Reconnect ili najavljeni reset zatvara epohu. Zadržati session i utc_anchor, povećati discontinuity, dobiti novi PTS i elapsed_us i učitati novu listu. Regresija ili skok preko sekunde završava granu ako ga dekoder propusti do filtera. Kraći prekidi zahtevaju signal vlasnika ulaza. Ne interpolirati preko rupe. tracks navodi lokalne indekse i dostupne jezičke oznake. Trajni ID trake preko reconnect-a mora dati DVR.

## Lokalni rezultati · 17.12.2026

FFmpeg 6.1.1, CPU libx264 veryfast. Piše se vidljivi broj i deset crno-belih bitova pre prvog kodiranja. Python dekodira bitove iz obe HLS liste i ulaznog TS-a. Upoređuje svaki prikazani broj sa originalom iz mape, uključujući IN na 20% i OUT na 80%. Sintetički ulaz 1920×1080, izlaz 1280×720. Dve AAC trake od 48 kHz (440 i 880 Hz) imaju identične nizove audio PTS-a pre i posle, bez dodatnog A/V pomaka u ovih pet parova. Mereno je očuvanje vremena paketa, ne perceptivni lip-sync.

| Epoha | Ulaz FPS | GOP ulaz / izlaz | Kadrovi proxy | IN / OUT greška u kadrovima | Video kb/s | RSS MB uzorak | CPU s uzorak |
|---|---|---|---:|---|---:|---:|---:|
| 0 | 25 | 75 / 100 | 150 | 0 / 0 | 3743 | 186 | 2,92 |
| 1 | 30 | 45 / 60 | 180 | 0 / 0 | 3747 | 187 | 3,55 |
| 2 | 50 | 150 / 100 | 300 | 0 / 0 | 3761 | 188 | 6,23 |
| 3 | 60000/1001 | 90 / 120 | 360 | 0 / 0 | 3769 | 188 | 7,32 |
| 4 | 25 → 12,5 | 40 / 25 | 75 | 0 / 0 | 3725 | 182 | 1,66 |

Maksimum 0 za 1065 proverenih proxy kadrova. Protok je zbir video payload-a kroz nominalnih 6 s, oko 6–8% iznad cilja u kratkom VBV prozoru. Test dopušta 75–120% cilja za ovaj sadržaj. RSS je najveći zatečeni uzorak, CPU zbir user i system na poslednjoj isporuci ulaza (/proc, 100 ticks/s), bez završnog pražnjenja i ffprobe. Nema dokaza o dugoročnom kapacitetu.

- Simulirani prijem 25 FPS tempiran po bajtovima, GOP 25. Posle objave aktivne liste i prekida proxy procesa na 2,83 s primljeno još 5.556.984 bajta, isti ukupni SHA-256. Do prekida oko 1,37 CPU s (~48% jednog jezgra), RSS 184 MB. Ponovna pretplata iste sesije počinje na +8 s uz PTS 180000 umesto 900000. Test koristi lokalni fan-out, bez SRT mreže.
- Rotacija 24 s, 360p, početni PTS 1920 i proxy 7200. Razlika 5280 tick-ova (58,67 ms) ostaje konstantna. Neaktivan potrošač primio bi prva tri segmenta, devet je prijavljeno kao propušteno. Live je stigao do sekvence 11, poslednjih pet segmenata dekodirano je u 250 kadrova.
- Provere obuhvataju FFmpeg dekodiranje, ffprobe, granice sesije, greške profila i fallback. Nisu potvrđeni stvarni SRT reconnect, višesatni drift, player seek, trajnost DVR-a, finalni rez ili operativna tolerancija.

## Predaja Clipper timu

Rezultati generatora su original/N/index.m3u8 i match/N/index.m3u8, N od 0 do 4. U match/N su JSON mape istog imena kao TS. result-N.json sadrži SHA-256 ulaznog original-N.ts, ne pojedinačnih remux segmenata. Primer za N=0 označava kadrove 30 i 120 na +1,2 i +4,8 s, PTS 1008000 i 1332000. Za interval [30,120) proveriti originalne brojeve 30–119 i obe audio trake. Ponoviti uz granice GOP-a, prazninu između epoha i kraj dostupnog prozora. Engine ne vrši eksport.

Pregledani su integration-prep, proxy-original-handoff i integration-tracker na cliperquick/media-engine-integration-prep, PreviewSrtStream.php i ClipArchiveService.php. Postojeće poravnanje po prvoj audio traci na kraju archive() nije dostupno u archiveInterval(). Predlog je koristiti eksplicitnu mapu za oba kraja i uporediti audio kao dodatnu proveru.

## Plan NVIDIA testa

Na odobrenom izolovanom okruženju RTX 4000 SFF Ada 20 GB evidentirati postojeći driver, FFmpeg build, raspoložive resurse i osnovni original bez proxy-ja. Ponoviti matricu na NVENC p4 sa softverskim dekoderom, zatim NVDEC, uz proveru kadrova, zvuka i PTS. Postepeno povećavati od jednog kanala, uz zaseban limit procesa i slobodnu rezervu. Beležiti p95 i maksimum kašnjenja, encode/decode opterećenje, VRAM, CPU, RSS, disk, dubinu redova, gubitke i uticaj na original. Prekinuti pri prvom gubitku na originalu, rastu zaostatka ili iscrpljenju rezerve. Ponoviti prekid, oporavak i višesatni soak na stabilnom nivou. Deset tokova ostaje nepotvrđeno.
