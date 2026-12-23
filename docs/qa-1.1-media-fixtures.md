# QA-1.1 · Deterministic Media Fixtures & Reference Validation

Odobreni QA profil je samostalan lokalni skup deset MPEG-TS izvora, `ch01`–`ch10`, za buduće integracione provere. Osnovni ugovor je [sources.json](../dev/qa_media/sources.json). PTS i identiteti su unapred definisani; oracle ne koristi Gateway, DVR, Proxy, Laravel niti rezultate tih komponenata.

## Referentni profil

- Video H.264, 256×144 YUV420p, 25/1 fps, 32 kadra (1,28 s), bez B kadrova. Pokretni `testsrc2` i dva reda binarnih oznaka. Prvi red predstavlja slot (4 bita), drugi prezentacioni redni broj 0–31 (5 bitova). Najmanje značajan bit je levo; polja su 16×16, razmak 24 piksela, prvi x=8, y=8 odnosno y=32.
- Dve mono AAC trake od 48 kHz. Za slot i, frekvencije su 400+100i Hz i 1600+100i Hz. Svaka poseduje 61 paket (60 korisnih AAC blokova od 1024 uzorka i AAC priming), odnosno 62464 dekodirana uzorka.
- MPEG-TS clock 90 kHz. Video PTS = 900000 + 3600n, n=0…31. Audio PTS = 898080 + 1920n, n=0…60, za obe trake. DTS odgovara PTS; koraci 3600/1920 su tačne celobrojne vrednosti. Manifest navodi svaki očekivani PTS.

Generator koristi postojeću konvenciju `dev/soak/media.py` za imena i clock, kao i isprobani H.264/AAC offline pristup. Fiksni TS offset, nulti mux delay i copyts slede obrazac iz `dev/dvr_v2_fixtures.py`. Stariji DVR 2C.1 manifest i artefakti ostaju referenca za wrap/restart i half-rate slučajeve; zaseban QA test proverava njihov SHA-256 i PTS modulo 2^33 preko FFprobe.

## Pokretanje

Iz korena repozitorijuma, Python 3.12.3, FFmpeg i FFprobe 6.1.1-3ubuntu5 (libx264 i AAC), bez dodatnih Python paketa. Koristi nove izlazne direktorijume.

```bash
python3 -m dev.qa_media --out /tmp/qa-media-a
python3 -m dev.qa_media --out /tmp/qa-media-b
python3 -m dev.qa_media --validate /tmp/qa-media-a --reference /tmp/qa-media-a/evidence.json
PYTHONPATH=dev:. python3 -m unittest -v dev.test_qa_media
PYTHONPATH=dev:. python3 -m unittest -v dev.test_soak dev.test_soak_acceptance proxy.test_proxy proxy.test_v2.ClockTests
```

Dekoder proverava svetlinu unutar svakog bit polja (crno <40, belo >215), slot i redni broj svakog kadra i ukupni broj kadrova. Audio validator zasebno dekodira svaku traku u PCM, proverava broj uzoraka, energiju i broj pozitivnih prolaza kroz nulu u 100 ms prozorima (±10 Hz); priming i padding su izostavljeni iz frekvencijskog merenja. Vremenski validator koristi FFprobe metapodatke i pakete da proveri stream layout, kodeke, rezoluciju, FPS, sample rate, time base, PTS, DTS i duration. Samostalno se mogu pozvati `video`, `audio` i `timing` iz `dev.qa_media.validate`; svaki prima putanju i referentni zapis kanala.

SHA-256 čuva integritet TS artefakta, dok odvojene dekodirane SHA-256 vrednosti pokrivaju grayscale video i PCM svake audio trake. `compare` poredi dva već nezavisno validirana rezultata i beleži semantičku podudarnost (markeri, validirani tonovi, broj uzoraka, PTS/FPS), identične TS bajtove i identične dekodirane bajtove. Semantička validacija ostaje primenljiva i ako se verzija enkodera ili muxera promeni i SHA-256 se razlikuje; bit-identičnost je empirijski rezultat za provereni lokalni build. `--reference` zahteva tačan SHA-256 svih datoteka.

## Izvršeni lokalni dokazi

[Dokazni paket](evidence/qa-1.1/) sadrži rezultate oba generisanja, pojedinačne SHA-256 sume, poređenje i izlaze testova. Po generisanju: 10/10 kanala, 320/320 kadrova, 20/20 audio traka, 1540/1540 PTS vrednosti. Oba ponavljanja imaju 10/10 identičnih TS artefakata i 30/30 identičnih dekodiranih tokova.

- 12 QA testova prolazi, uključujući devet negativnih kontrola: checksum, pogrešan kanal, pogrešan audio kanal, zamenjene trake, strana druga traka, nedostajuća traka, kraći video, pogrešan brojač i retiming. Retiming prolazi sadržajne provere i pada na PTS.
- 30 postojećih soak/Proxy regresija prolazi. QA dodatno potvrđuje 19 postojećih DVR 2C.1 artefakata (SHA-256 i PTS).
- DVR API/recorder integration suite nije pokrenut jer lokalni Python nema FastAPI; ovaj QA profil ne pokreće servis. Nema SRT saobraćaja, Docker-a, dugog soak-a, merenja kapaciteta niti verifikacije na radnom serveru.

Datoteke se generišu sekvencijalno, enkoder i dekoder koriste po jednu nit i svaki medijski subprocess ima timeout 30 s. Jedno generisanje zauzima približno 1,2 MiB sa dokaznim JSON-om. Ovo je kratka referenca identiteta i vremena, sa ograničenim profilom 25 fps, 32 kadra i fiksnim startom; proširene scenarije prekida, wrap-a u aktivnom toku i performansi pokrivaju druge QA faze.
