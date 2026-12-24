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

- **Identitet izdanja u URI-ju (PROXY-RENDITION-6, nalaz A).** Objavljeno izdanje živi u *epohi* `ep-<id>`. `master.m3u8` navodi `ep-<id>/aN.m3u8` i `ep-<id>/v.m3u8`; ti playlisti navode `aN/NNN.ts` relativno na epohu. Klijent koji prati URI-je jednog mastera zato ostaje u jednoj epohi koliko god zahteva napravi, preko bilo koliko objava. Posle isteka zadržavanja epoha vraća `Expired` (ruta: 404/410), nikad sadržaj drugog izdanja. Root imena (`v.m3u8`, `aN.m3u8`, `v/`, `aN/`) služe kao pogodnost: playlisti nose URI-je kvalifikovane epohom, a `v/`, `aN/` su linkovi kroz `.view` na trenutnu epohu.
- **Kada se epoha menja (A2).** Sadržaj pod objavljenim URI-jem se nikad ne menja, ni posle izlaska segmenta iz prozora. Epoha vodi knjigu (`.ledger-<seq>`, na koju se poziva `.window`) svakog imena koje je ikada služila sa SHA-256 izvornog segmenta. Klizanje prozora (nova imena, ista imena sa istim bajtovima, ponovna upotreba imena sa *istim* bajtovima) ostaje u istoj epohi; isto ime sa *drugim* bajtovima (restart izvora, zamenjen redosled traka, ponovljeno ime) pokreće novu epohu, čak i ako je stari fajl odavno otišao. Stari URI tada vraća samo prvobitne bajtove ili eksplicitnu nedostupnost (`FileNotFoundError` dok je epoha još tu, `Expired` posle zadržavanja), nikad druge bajtove. Segment koji napusti prozor odlazi s njim. Nova epoha nastaje i kad se promeni broj, redosled, PID raspored ili ime traka, kad nema važeće knjige (oštećen ili nedostaje `.window`) ili kad knjiga pređe `MAX_LEDGER` (20 000 imena). Gradi se u `.stage-*`, validira i čita nazad, `rename` u `ep-<id>`, pa jedan atomski korak `.view`.
- **Jedinstvena tačka potvrđivanja (PROXY-RENDITION-11).** Šta klijent sme da vidi određuje isključivo zapis potvrde `.window` epohe: verzija, identitet epohe (`epoch` = ime direktorijuma), sekvenca (`seq`), `meta`, svi playlisti i master, i referenca na knjigu imena (`.ledger-<seq>`, SHA-256 i broj imena), sve zaštićeno SHA-256 kontrolnom sumom kanonskog JSON-a. Zapis se strogo validira (tačna polja, svi playlisti navode isti prozor, master pripada epohi, knjiga se poklapa sa hash-om i pokriva prozor); nepoznato, oštećeno, nepotpuno ili tuđe stanje se odbija. Zaštita od vraćanja zastarelog zapisa: koren drži oznaku najviše potvrđene sekvence po epohi (`.renditions.seq`); zapis sa manjom sekvencom se ne servira i ne koristi. Ako istorija URI-ja nije pouzdano potvrđena, ne objavljuje se unutar iste epohe nego u novoj (ili se objava odbija); nevažeći zapis trenutne epohe oporavak povlači.
- **Potvrda je poslednji korak.** U istoj epohi: dodaju se segmenti i nova knjiga (nevidljivi, jer `serve` servira samo ono što potvrđeni zapis navodi), piše se mirror (playlisti epohe, master, root imena; svaki korak ima poništavanje sa tačnim bajtovima), pa se `.window` zameni jednim atomskim upisom. Nova epoha: `rename`, mirror root imena, pa pomeranje `.view`. Greška pre potvrde poništava sve; posle potvrde ništa se ne poništava, a ostatak (mirror, brisanje segmenata van prozora, sekvenca) radi sledeći `reap`/`publish` iz potvrđenog zapisa. `serve` nikad ne čita mirror: playlisti, master i root alijasi dolaze iz zapisa, segment se servira samo ako ga zapis navodi, pa čitalac ne vidi nepotvrđene segmente ni delimično zamenjene playliste, a URI koji je odgovorio ne dobija drugi sadržaj ni posle neuspele objave i ponovne upotrebe imena.
- **Povlačenje (trajno evidentirano).** Pre uklanjanja mastera upisuje se namera (`.rend-withdrawing`, sa epohom i vremenom): od tada root imena ne vraćaju ništa, a prekinuto povlačenje se dovršava (nikad ne poništava ponovnim kreiranjem mastera). Zadržavanje epohe se računa od zapisanog vremena povlačenja; klijenti u epohi i dalje dobijaju njene URI-je do kraja zadržavanja.
- **Oporavak.** `reap`/`publish` prvo dovršavaju povlačenje ili izvode mirror iz potvrđenog zapisa, tek onda uklanjaju ostatke. Greška (npr. EIO) je `RecoveryError`; mirror je u tom trenutku nebitan jer se servira potvrđeno, a sledeći poziv je idempotentan. Čitanje koje ne uspe nije „fajl ne postoji".
- **Samo naši fajlovi.** Svi privremeni fajlovi modula nose prefiks `.rend-` (`.rend-stage-*`, `.rend-*.part`, `.rend-view-*.tmp`); oporavak i čišćenje ne diraju ništa drugo, pa Proxy fajlovi (`index.tmp`, FFmpeg `temp_file` `*.ts.tmp`, `private.m3u8.tmp`, `*.part` koje nisu naši) ostaju netaknuti.
- **Objava je sve ili ništa.** Svaki korak se beleži sa svojim poništavanjem; greška u bilo kojoj fazi poništava urađeno (ako i poništavanje padne, ceo pogled se povlači). Dokaz: ubrizgani neuspesi u 11 faza i proces ubijen (`os._exit`) pre i posle svakog koraka, uz jedan `reap` posle kojeg su sva imena u jednoj epohi (`_repair` dovodi root imena u skladu sa trenutnom epohom).
- **Zadržavanje i čišćenje (nalaz B).** `reap`, `publish` i `withdraw` dele isti lock (`.renditions.lock`): čistač ne može da obriše ono što objava upravo postavlja, a trenutna epoha se nikad ne briše. Zadržavanje se računa od *povlačenja* epohe (zamena ili povlačenje pogleda; oznaka `.retired`), ne od nastanka: prethodno izdanje dobija pun `GRACE_SECONDS` (30 s; `grace=`). Epoha koju niko nije povukao (proces je stao između `rename` i prebacivanja) počinje zadržavanje pri prvom `reap`. `.stage-*`, `*.part`, `.view.*.tmp` mrtvog procesa uklanja prvi sledeći `reap` ili `publish` (drže lock, pa ništa živo ne postoji).
- **Povlačenje.** Pad na manje od dve trake, neslaganje broja traka među segmentima, prazan indeks i nestanak `index.m3u8` povlače prikaz: master prvi, zatim ostala imena, pa `.view`; ruta se vraća na `index.m3u8`. Epoha se povlači tada i briše tek posle zadržavanja, pa čitalac koji je već otvorio fajl ga dočita.
- **Identitet segmenta** je `SHA-256(izvorni segment).selektor.tsfilter1` (`identity()`); `PARAMETERS` se menja kad god `derive` promeni bajtove. `SegmentCache(dir, max_bytes).get(bajtovi, selektor)`: ime nosi identitet i SHA-256 izvedenih bajtova; prazan, skraćen ili izmenjen unos se odbacuje i izvodi ponovo; keš je ograničen.
- **Nepodržani ulazi se odbijaju** (`SegmentError`) pre bilo kakve objave: više programa, dva toka sa istim PID-om (ili rezervisan/tabelarni PID), PCR PID bez toka, PSI sekcija koja ne staje u jedan paket, ulaz koji nije ceo broj TS paketa i **svako ponavljanje PAT-a i PMT-a u segmentu** (nalaz C): svaka pojava mora imati ispravan CRC-32 i sve pojave moraju biti identične; ispravno ponavljanje je dozvoljeno.
- **Ugovor za rute.** Ruta služi isključivo kroz `renditions.serve(direktorijum_sesije, relativna_putanja)`: dozvoljeni su samo oblici `master.m3u8`, `v.m3u8`, `aN.m3u8`, `v/N.ts`, `aN/N.ts` i `ep-<id>/…` istih oblika. Svaka komponenta se otvara relativno na unapred otvoren direktorijum sesije sa `O_NOFOLLOW` (fajlovi sa `O_NONBLOCK`, pa FIFO ne blokira čitač), `.view` se čita kao ime, ne prati; sve ostalo je `FileNotFoundError`, a povučena epoha `Expired`. Ruta mapira `Expired` na 410 i klijent kreće od mastera. Odluku da li se prikaz nudi donosi prema rezultatu `publish` (≥ 2) ili postojanju mastera.

## Dokazi

- `python3 -m unittest proxy.test_renditions proxy.test_renditions_integrity proxy.test_renditions_release proxy.test_renditions_epochs` (`_release`: R2 na sedam uzoraka, ubrizgani neuspesi u svim fazama objave, čitaoci tokom zamene, nestanak indeksa, nepodržani TS): osam prvobitnih (nepromenjeni kriterijumi) i sedamnaest regresija: strogo `ffmpeg -xerror` dekodiranje cele `index`, `v`, `a0`, `a1`, `master` playliste i nula neoznačenih prekida brojača po PID-u na 25, 59,94 i Half FPS (≥ 4 segmenta); video paketi su bajt-u-bajt izvor; PTS/DTS/veličine po traci; očuvan izvorni diskontinuitet; PCR-only paketi; BANDWIDTH (završena/rastuća sesija, odbijanje niske vrednosti); pad na jednu traku, zamena redosleda traka, prazan/skraćen fajl, istovremena objava; identitet i keš.
- `proxy/test_renditions_commit.py` (PROXY-RENDITION-11): zapis potvrde i njegova oštećenja (14 slučajeva, zastareo zapis sa sopstvenom knjigom), neuspeh u svakom koraku pre potvrde sa i bez neuspelog poništavanja (bajt za bajt), prekinuto povlačenje u svakoj tački, EIO u oporavku, izolacija čitaoca od nepotvrđenog sadržaja (uključujući paralelne čitaoce), netaknuti Proxy privremeni fajlovi.
- `proxy/test_renditions_live.py` (PROXY-RENDITION-9): nepromenljivost URI-ja i ponovna upotreba imena, prekid u svakom koraku ažuriranja prozora, neispravni indeksi (dupli segment, trajanja, putanje, simbolički linkovi) i nasumični nizovi operacija sa fiksiranim seed-ovima (`RENDITIONS_SEEDS=1-200` za dugu seriju; seed se ispisuje pri neuspehu), sekvencijalni i konkurentni.
- `proxy/test_renditions_epochs.py` (28 testova, matrica PROXY-RENDITION-6): sesija kroz objave (A), zadržavanje i konkurentnost čistača/objavljivača (B), proces ubijen u 20 tačaka objave i oporavak (B), svako ponavljanje PAT/PMT (C), siguran čitač i simbolički linkovi, ograničenja i neispravni ulazi. Dokazi: `docs/evidence/proxy-renditions-6/` i `-9/`.
- Reprodukcija pre i posle: `docs/evidence/proxy-renditions-2/` (R1–R3, `c14fb73`) i `docs/evidence/proxy-renditions-4/` (nalazi `7989b2f`: kratki završeci, neuspešne objave, nestanak indeksa, nepodržani TS).
- Pregledači na `ep-<id>` rasporedu (`proxy/browser/`, verzionisan Playwright test iz čistog checkout-a, vidi `proxy/browser/README.md`, `docs/evidence/proxy-renditions-7/`): Chromium, Firefox i WebKit 6/6: izbor obe trake, kontinuitet dok se objavljuje nova generacija (Chromium i ton 440 Hz), istek generacije kao HTTP 410 i oporavak plejera od mastera na novoj epohi.

## Granice i otvorene odluke

- **Granica sesije (DVR ruta, nije deo ovog PR-a).** Pomoćnik ne uspostavlja pristup po sesiji: ruta mora da odredi autorizovanu sesiju i njen koren pre poziva `serve`, da veže izdanje za tu sesiju i da služi samo odobrena imena unutar istog izdanja. Preporuka recenzenta, `openat2(RESOLVE_BENEATH)` nad unapred otvorenim direktorijumom sesije, ovde je zamenjena ekvivalentnim `O_NOFOLLOW` otvaranjem po komponenti; ostaje ugovor za DVR ruta.
- Klijent koji drži stari playlist klizećeg prozora i traži segment koji je napustio prozor dobija 404 (isto kao u izvornom Proxy playlistu); epoha se ne menja zbog toga.
- Root imena `v/`, `aN/` (bez `ep-<id>`) su pogodnost: pokazuju na *trenutnu* epohu, pa njihov sadržaj može da se promeni kad epoha pređe; klijent koji treba nepromenljiv URI koristi epohom kvalifikovane putanje iz mastera.
- Zadržavanje od 30 s je podrazumevano; sesija koja miruje duže od toga posle zamene epohe dobija `Expired` i mora da krene od mastera.
- Jedna objava drži lock tokom izvođenja celog prozora (najviše `MAX_SEGMENTS`); `reap` i `withdraw` tada čekaju.

- Nije povezano sa Proxy worker-om, DVR API-jem ni ivicom (#44). Ovaj PR ne menja ugovor Proxy→DVR.
- Pretpostavke izvora (Proxy `-f hls`): jedan program, PMT stane u jedan paket, trake se razlikuju po PID-u; sve ostalo se odbija sa `SegmentError`.
- Audio rendition ima ubačene PCR-only pakete (po jedan na svaki PCR izvora); video rendition ne.
- Cena: izvođenje je čist rad nad bajtovima (bez dodatnog procesa), ali Live prozor od 8 segmenata zauzima oko 1× dodatnog prostora. Za DVR odluka vlasnika: izvoditi pri čitanju (`SegmentCache`) ili pri upisu u `proxy_store`.
- Imena traka su podrazumevano „Traka N"; stvarna imena/jezici tek kad ih Proxy prosledi (`names=`).
- Original Live (MediaMTX fMP4) već izlaže alternativne renditione; ovo rešava samo Proxy.
- Proxy kontrakt `frame map` radi nad muxed segmentima i ostaje neizmenjen; rendition segmenti se ne mapiraju na kadrove.
