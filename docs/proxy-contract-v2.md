# Phase 2C.2 · Proxy Contract 2.0

Ugovor za direktan recorder observer, Proxy i DVR adapter. Proxy deo implementira identitet, mapu, ograničenu predaju i signal završetka. DVR zadržava odgovornost za trajni prijem, katalog, retenciju, proveru originalnih kadrova i recover. Izolovana proba sa [DVR 6aed0c8](https://github.com/Hitman2002/kliper-media-engine/blob/6aed0c81c0a59e8434d4732a75875090e7a0ff92/docs/dvr-contract-v2.md) obuhvatila je direktni observer, rezervaciju generacije, running, ingest_ack, duplicate, resolve i ponovljeni end. Pri prelazu sata sva tri para su potvrđena i 150/150 kadrova je READY uz maksimalnu UTC grešku od 0 µs. Produkcioni spoj ostaje za integraciju. [Phase 2B.1](https://github.com/Hitman2002/kliper-media-engine/blob/9d408afc7b55cf55e31b4d088d22cc39de30e15e/docs/dvr-proxy-contract.md) opisuje postojeći DVR.

## Razmena

[JSON Schema 2020-12](../proxy/contract-v2.schema.json) definiše oblike poruka u $defs. Tip je određen operacijom. Pogledati [primere](../proxy/fixtures/) i [prijemne testove](../proxy/test_v2.py). JSON ide kao UTF-8, svi tick-ovi su potpisani int64 na 90 kHz. Koristiti čitač koji čuva preciznost celih brojeva. Šema proverava strukturu, dok sledeća pravila proveravaju odnose među vrednostima.

1. **open**. Koordinator šalje offer_contract() u negotiate i koristi open_request pre konstruktora. DVR rezerviše jedinstven proxy_generation u okviru session. RecorderEpoch.from_open proverava odgovor prema najavi recorder-a. start_message je lokalni opis konfiguracije za running.profile. Zabeležiti pokušaj i kada se Branch ne otvori. Ulaz dolazi iz recorder-a sa PAT/PMT od najavljenog nezavisnog kadra. Zabranjen je prolaz kroz MediaMTX bez posebne potvrđene konverzije.
2. **delivery**. Jedan potrošač preuzima (delivery, map_bytes, ts_bytes) preko outbox.poll(). Isti ključ i oba SHA-256 ostaju nepromenjeni tokom ponavljanja. Ako nema spremnog para, rezultat je None. TS je zatvoren MPEG-TS do 16 MiB. Ne koristiti putanju iz Live prozora.
3. **segment**. map_bytes je kompletan JSON objekat. Ključ je (session, source, discontinuity, sequence), source je proxy. Original_timeline_id, proxy_generation i početni referentni podaci moraju odgovarati startu. content_sha256 = SHA-256 tačnih bajtova koje šalje Proxy, proizvedenih preko json.dumps(metadata, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8"). ts_sha256 pokriva nezaokružene binarne TS bajtove. Sačuvati primljene bajtove. Ne normalizovati brojeve u drugom jeziku pre kontrole hash-a.
4. **ack**. Vratiti delivery sa type="ack" i status iz ingest_ack. stored potvrđuje trajan upis TS-a, mape i kataloga. duplicate potvrđuje postojeći identičan par. Trajno odbijanje završava pokušaj pozivom outbox.reject(delivery, "conflict") ili outbox.reject(delivery, "rejected") bez ACK-a. Kod prolazne greške ne potvrđivati. Predati poruku u outbox.ack(). Zakašnjeli, pogrešni ili nepotvrđeni ključevi ne oslobađaju memoriju nekog drugog para.
5. **final (type=end)**. status i state imaju isti ishod, exit_code je kod procesa, dropped je broj nepotvrđenih sekvenci, last_confirmed_range je original_ticks poslednjeg potvrđenog para ili null. confirmed_end označava poznat kraj. Koordinator prosleđuje završni zapis i kada last_sequence ima vrednost null. confirmed je broj primljenih pozitivnih ACK, a losses niz [prva, prva_izvan, razlog]. Intervali su sortirani po početku, čak i kada se ranije sekvence razreše kasnije. Uporediti sa trajno potvrđenim ključevima. ack_timeout i drain_timeout mogu značiti izgubljenu potvrdu posle uspešnog upisa. branch_limit i shared_limit označavaju nepredate parove. Kod nepoznatog repa prijaviti UNKNOWN i posle obrade poznatih rupa. COMPLETED potvrđuje kraj proizvodnje, a potpunost se utvrđuje posebno.

### P1 · Ograničeno pokriće gubitaka

Prema [DVR 2B.3, odeljak 3](https://github.com/Hitman2002/kliper-media-engine/blob/5df133589103011c06eb994fe817a65433cc83be/docs/dvr-contract-v2.md#3-poruke) prijem dozvoljava 1024 opsega po poruci, a katalog čuva 128 po generaciji. Proxy zadržava najviše 128 već tokom rada. Spaja dodirne opsege istog razloga. Kada pređe limit, dva najbliža opsega spaja u jedan sa razlogom `mixed`. Sažimanje nikad ne odbacuje deo pokrića. Redosled otkrivanja može uticati na granice sažetka.

`dropped` i `dvr_missed` broje pojedinačne nepotvrđene sekvence jednom, nezavisno od širine sažetka. Za završenu proizvodnju od sekvence 0 sa poznatim krajem važi `confirmed + dropped = last_sequence + 1`. Opseg je objašnjenje za nedostajuće sekvence. Može obuhvatiti i uspešno sačuvan par, pa DVR određuje GAP prema čitljivim parovima i poznatom kraju. Gubitak ACK-a ne uklanja sačuvani par. Sažimanje ne menja confirmed_end.

Zajednički test sa DVR commit-om 5df1335 koristi originalni potrošač iz odvojenog checkout-a. Pokrenuti iz korena Proxy grane, uz DVR_ROOT postavljen na koren tog checkout-a.

```sh
PYTHONPATH="$DVR_ROOT" python3 -m unittest proxy.dvr_loss_probe -v
```

Test šalje 1026 prvobitnih opsega, zatim sažetu završnu poruku dva puta. Jedan stvarno sačuvani TS i mapa ostaju READY uprkos izgubljenom ACK-u. Preostalih 1025 sekvenci su rupe i complete ostaje false.

### Identitet i vreme

- session je nepromenljiv recording_session_id. utc_anchor_us je UTC prve recorder reference u mikrosekundama od Unix epohe. utc_anchor je ista vrednost u ISO formatu. Polja original_pts i elapsed_us čine nepromenljiv par originalnog timeline-a. Original_timeline_id preuzima vrednost recorder discontinuity. Na izlazu Proxy modula discontinuity je jednak proxy_generation. Broj generacije dodeliti monotono, uključujući neuspele pokušaje i prethodne v1 epohe.
- Pri Proxy restartu ostaju isti session, original_timeline_id, utc_anchor_us, original_pts i elapsed_us. Povećati proxy_generation i poslati odmotani start_original_pts novog keyframe-a. Pri originalnom reconnect-u preuzeti novi original_timeline_id i novi referentni par, povećati generaciju i zadržati session i sidro. Indeksi ulaznih kadrova i sequence kreću od 0 po generaciji. Diskontinuitet se označava i vremenske rupe ostaju vidljive.
- frames su trojke [lokalni ulazni indeks, originalni PTS, proxy PTS] u redosledu prikaza. Korak je 1 ili 2. Izlazni PTS ima sopstveni ciklus. mux_offset_ticks je tačna razlika proxy − original unutar generacije. Prelazak 2³³ sam ne menja timeline. Prvi dekodirani originalni PTS mora odgovarati start_original_pts modulo 2³³. Samo recorder može razrešiti broj ciklusa posle restarta. Lift bira najbliži ciklus u odnosu na pouzdanu referencu. Dvosmislena polovina ciklusa, neusklađen početak, regresija ili prekid preko jedne sekunde zatvaraju granu. Na izlazu se odmotavaju DTS pa PTS pre sortiranja, uključujući B kadrove.
- UTC u µs = utc_anchor_us + elapsed_us + round((originalni PTS − original_pts) × 100 / 9). Računati kao racionalan broj. PDT je UTC prvog prikazanog kadra. original_ticks i proxy_ticks su poluotvoreni rasponi. Kraj poslednjeg uzorka je CFR procena iz fps i frame_step. Za 60000/1001 pri indeksiranju susednih segmenata koristiti potvrđeni naredni početak ako je razlika samo jedan otkucaj. Nikad ne interpolirati preko rupe. resolve mora potvrditi konkretan odmotani originalni PTS na odgovarajućem timeline-u. Modulo provera opsega nije dokaz tačnog kadra.
- Podržan je CFR. Za korak s i racionalni ulazni FPS f proveriti P = gop × s / f i P × ceil(2 / P) ≤ 8 s. Proverava se i stvarni raspon svake mape do 720000 otkucaja, bez zaokruživanja na sekunde. Primeri za half: 96 pri 24 prolazi, 96 pri 24000/1001 i 100 pri 24 se odbijaju. Ne birati profil automatski.

### Ugradnja

Primer na kontrolnoj niti, nakon prijema recorder najave i rezervacije generacije:

```python
from proxy.timeline import RecorderEpoch
from proxy.branch import Profile
from proxy.contract import offer_contract, open_request, running_message
from proxy.coordinator import Generation
from proxy.delivery import Budget

# Kreirati jednom po koordinatoru i deliti sa svim njegovim granama.
budget = Budget(64 * 1024**2)
profile = Profile(backend="cpu", gop=50)
# negotiate i store daje DVR adapter, na kontrolnoj niti.
request = open_request(event, profile, "coordinator-1", negotiate(offer_contract()))
ep = RecorderEpoch.from_open(event, store.handle(request), profile)
job = Generation(ep, budget=budget)
state = job.start(root, profile)
if state["state"] == "RUNNING":
    store.handle(running_message(ep, profile))
elif state["state"] == "FAILED":
    store.handle(state)
```

- Vlasnik generacije na kontrolnoj niti treba da poziva renew_generation na svakih 20 s za zakup od 60 s, dok je radnik živ. Poslati store.handle(job.finish()) na kraju. Konkretna rezervacija, obnova i trajni upis su odgovornosti DVR adaptera.
- Samo job.offer(bytes) je dozvoljen na direktnoj ulaznoj putanji posle starta. Početne pakete do starta proslediti zasebnim ograničenim redom na adapteru. Ako offer vrati False, ukloniti samo ovu pretplatu. Ne čekati pokretanje FFmpeg-a, ACK, čitanje diska ili finish na recorder niti.
- Posebna DVR nit ponavlja poll i ack uz sopstveni rok za I/O. Podrazumevano najviše osam nepotvrđenih parova, 32 MiB po grani za zbir map_bytes i ts_bytes uključujući izdate parove. Zajednički Budget je u jednom procesu. Za izolovane procese roditelj unapred raspodeljuje zbirnu kvotu preko limit po procesu. U limit ne ulaze FFmpeg RSS, ulazni red, privremena serijalizacija i kopije potrošača. Potrošač mora odbaciti preuzete reference posle obrade.
- Najstariji nepotvrđeni par ponovo je raspoloživ posle 2 s, najviše tri pokušaja, samo kada potrošač pozove poll. Ne čekati ACK na niti koja hrani FFmpeg. Isti par može biti već trajan. Na EOF ili grešku kontrolna nit poziva job.finish(drain_seconds=6) uz aktivan potrošač. Rok pražnjenja počinje nakon završetka enkodera. Po isteku se evidentiraju preostali ključevi. Za live stanje koristiti job.status(). Ne koristiti samo Branch.finish() kao završetak DVR obrade.
- Za izolovani proces roditelj kreira multiprocessing.Pipe(False), pokreće run_worker(sender, root, epoch, profile, pump) i zatvara sopstveni sender. pump(job) je funkcija adaptera koja pokreće zasebnog potrošača i dostavlja podatke do EOF. Roditelj u posebnoj niti poziva watch_worker(process, receiver, epoch, timeout) sa rokom koji obuhvata život generacije. Funkcija prati signal operativnog sistema i cev. Ako nema konačnog događaja, vraća UNKNOWN. Roditelj je odgovoran za rok, zaustavljanje zaglavljenog sopstvenog procesa, join i recover. Pad samog roditelja zahteva spoljni nadzor i trajno evidentiran STARTING u DVR-u.
- V2 zahteva eksplicitni cpu ili nvenc. Preskače Profile.resolve i nema dodatne hardverske probe. CUDA dekodiranje zahteva nvenc. Nema automatske zamene backend-a. Primeri i testovi pokreću samo CPU.

### Kompatibilnost i prijemni testovi

Neoznačene arhivirane mape i 1.0 ostaju čitljive preko locate. Originalni samostalni CLI sa Epoch i mali red iz Phase 2C ostaju legacy. Integrisani režim zahteva RecorderEpoch. Ulazni recorder događaj može biti neoznačen kao u Phase 2B.1. Neoznačeni ACK nije dozvoljen. Prihvataju se samo dogovorene verzije. Nepoznat major se odbija. Nova opciona polja čuvati bez izmene bajtova. Nove minor verzije aktivirati tek posle dogovora. Izmena identiteta ili jedinica zahteva novi major. Nema prepisivanja starih mapa.

U fixtures direktorijumu svaki naziv wrap, restart i reconnect ima .json sa pregovorom, otvaranjem, running, start, delivery, ack i final, .map.json sa kanonskim bajtovima i .ts.b64 za base64 dekodiranje u binarni TS. Svaki sadrži 50 kadrova. Kod wrap uzorka originalni kadar 25 ima PTS 8589934592, UTC 2026-01-01T00:00:01Z. Restart u istoj sesiji i timeline-u počinje na +3 s, reconnect u drugom timeline-u na +20 s. edge-cases.json daje granice i primere neuspeha. DVR tim proverava hash-eve, idempotentan prijem, tačnu UTC poziciju, grešku pri zameni sadržaja, final bez prvog para i oporavak. Ne koristiti ove poruke kao dokaz već izvršene integracije sa DVR v2.

Lokalna provera 17.12.2026. na Linuxu, Python 3.12, FFmpeg 6.1.1, CPU libx264. Prošlo 19 testova sa starim ZIP-om. V2 matrica 150 + 180 + 300 + 360 + 75 = 1065 kadrova, bez odstupanja vidljivih brojeva, sa očuvanim audio PTS na obe trake. Dodatno, pet kratkih tokova po 150 kadrova obuhvata restart pre i posle wrap-a, više ciklusa i reconnect. Zastoj potrošača u v2 ostavlja osam parova i evidentira [8,10). Odvojeni legacy test rotacije zadržava tri. Nisu izvršeni višesatni soak, NVIDIA ili produkcioni fsync.

```sh
python3 -m venv /tmp/kliper-proxy-tests
/tmp/kliper-proxy-tests/bin/pip install jsonschema==4.23.0
# KLIPER_DVR_2C_ZIP je opciona putanja do neizmenjenog Clipper-2C.zip
/tmp/kliper-proxy-tests/bin/python -m unittest proxy.test_proxy proxy.test_v2 -v
python3 -m proxy.check /tmp/kliper-proxy-new-pairs
```

### P1 · Rok za završnu poruku radnika

Roditelj koristi zasebnu jednosmernu POSIX cev Python multiprocessing.Pipe(False) samo sa svojim pouzdanim radnikom. Jedan rok po monotonom satu obuhvata prijem zaglavlja i tela. Čitljivost cevi može značiti da je stigao samo deo poruke. watch_worker čita neblokirajuće, prihvata jednu standardnu Connection.send poruku do 64 KiB sa četvorobajtnim zaglavljem i proverava rok pre prihvatanja. Ne koristiti ovaj interni format za spoljne izvore. Po povratku odbaciti prijemni kraj, čak i ako je deo poruke već pročitan.

Istek daje UNKNOWN / worker_timeout i confirmed_end=false. Nepotpun izlaz ugašenog procesa ili neispravna dužina daje UNKNOWN / worker_lost. Roditelj obavlja join i oporavak odvojeno. Rok važi za čekanje, uz uobičajeno odstupanje raspoređivača operativnog sistema. Provera je python3 -m unittest proxy.test_v2.WatchdogTests -v.
