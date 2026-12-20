# Phase 2C.3 · Plan povezivanja po kanalu

Osnova `39c73a1b81cac1276eec2172fedf87483cbe9dbe`. **Produkcioni spoj čeka formalni GO za PR #16**, uključujući B3 i proveru konačnog ugovora. Ovaj predlog koristi [recorder snapshot 9d78bca](https://github.com/Hitman2002/kliper-media-engine/blob/9d78bca07d4a10c260ee9d4d4940e9da762bd5d5/dvr/segmenter.py) i [Contract 2.0](proxy-contract-v2.md). [Potpisi](../proxy/prep/interfaces.pyi) su samo za pregled. DurablePort grupiše funkciju negotiate i operacije skladišta.

```mermaid
flowchart LR
  G[SRT Gateway] -->|generation, sequence, received_us, TS| R[Original DVR recorder]
  R -->|Original TS + timeline| D[(DVR sesija i katalog)]
  R -->|epoch, data, end| T[Direktni observer]
  T -->|ograničen FIFO| E[Proxy worker / FFmpeg]
  E -->|validacija i atomic rename| L[Rolling Live HLS]
  E -->|zatvoren TS + mapa| Q[Outbox]
  Q -->|ingest_ack| D
  D -->|stored / duplicate| Q
  C[Koordinator kanala] -->|komanda na recorder niti| R
  C -->|nadzor| E
  C <-->|open, running, renew, end| D
  C --> M[Monitoring snapshot]
```

## Vlasništvo i redosled

- Jedan aktivni koordinator po channel_id sa jednim vlasnikom zakupa. Željeno stanje dolazi iz prihvaćenog lifecycle-a. Opaženo stanje se izvodi iz recorder-a, zakupa i procesa. Start iste aktivne sesije i ponovljeni Stop su idempotentni. Zakasnele komande proveravaju session i očekivanu generaciju. Nema implicitnog Start posle Stop ili restarta koordinatora. Ponovno priključenje zahteva proveru autoriteta, aktivne sesije i razrešenje starog vlasnika.
- DVR kreira recording_session_id jednom po snimanju. Wire `session` je taj ID. Kanal, event, assignment i gateway generation su posebni ključevi. Nova dodela dobija novu sesiju. Pri promeni sesije zatvoriti prijem prethodne, ukloniti Live referencu i odbaciti zakašnjele događaje za novu granu. Stare ACK usmeriti isključivo starom vlasniku.
- Start priprema ograničen ulaz i poseban kontrolni prostor za epoch/end. Komandu `attach_observer` izvršava samo recorder nit. Recorder ostaje jedini izvor PAT/PMT, paketa, FPS-a, odmotanog PTS-a i UTC-a. MediaMTX je isključen iz ulazne putanje zbog remapiranja PTS-a.
- `epoch` označava novu granicu. Na kontrolnoj niti pregovarati 2.0, rezervisati monoton proxy_generation preko open pre konstruktora, proveriti RecorderEpoch.from_open, pa pokrenuti worker samo sa eksplicitnim cpu ili nvenc. Nema probe ili fallback-a. Do potvrde starta zadržati prve blokove u istom FIFO-u. Posle running obnavljati zakup na 20 s za predloženih 60 s. Pri gubitku vlasništva ograditi generaciju i zaustaviti samo njen worker. Nijedan neuspeo broj generacije ne koristiti opet.
- Proxy restart zadržava session, original_timeline_id, original_pts, elapsed_us i utc_anchor_us. Sledeći nezavisni kadar daje novi start_original_pts. Izlazni discontinuity = proxy_generation, sequence i lokalni indeks počinju od nule. Pri prekidu niza ili promeni gateway generacije recorder prekida timeline. Reconnect zadržava session i UTC sidro, dobija novi timeline, referentni par i generaciju. Prelazak 2³³ sam ne pokreće restart.
- Za svaki prikazani kadar proveriti tačan originalni PTS na odgovarajućem timeline-u. UTC u µs = utc_anchor_us + elapsed_us + round((pts − original_pts) × 100 / 9). Koristiti racionalno računanje. PDT označava prvi kadar. Nijedan pomak iz PDT poređenja ili audio paketa ne sme korigovati mapu. Mape ostaju u DVR-u zajedno sa TS do isteka retencije sesije, uključujući posle finalizacije i isteka Live prozora. Bez drugog skladišta.

## Granica observer-a

[Očekivani tragovi i reference](../proxy/prep/observer.json) opisuju odvojene scenarije. Normalna zamena ili odvajanje preko attach_observer(None) ide na sledećoj granici video jedinice ili na kraju epohe. Stari observer ostaje aktivan kroz `flush_tap()`, dobija prihvaćeni rep i `end(timeline)` pre zamene. Nema ručnog pražnjenja tap-a sa druge niti. Novi observer čeka keyframe, epoch i PAT/PMT. Kada nema najave, nema izmišljenog end. Pre najave važe granice recorder-a. Ne zatvarati Original segment zbog Proxy restarta.

Callback samo kopira referencu na nepromenljive bajtove u lokalni ograničen FIFO. Blok recorder-a je 174 × 188 B. Maksimum Branch ulaza je 128 × 65536 B. IPC pisanje, validacija, ACK, čekanje i rad sa diskom su van callback-a. Za svaki observer zadržati redosled podataka i kontrolnih markera. End nosi granicu poslednjeg prihvaćenog bloka i ne sme da pretekne podatke. Ako kontrolni prostor nije dostupan, ograditi generaciju i tretirati rep kao nepoznat.

Pri punom redu vratiti False i odbijati nastavak te generacije, zatražiti odvajanje i zabeležiti nepotvrđeni ulaz odvojeno od sequence rupa. Recorder beleži offer_refused. Ako callback baci izuzetak, recorder ga uklanja bez dodatnog flush-a ili poziva end. Spoljni nadzor tada zatvara nepoznati rep. Snapshot beleži feed događaje sinhrono u katalogu. Pre GO za integraciju izmeriti ovu putanju pri zastoju diska i sa DVR timom dokazati da evidentiranje odbijanja ne zaustavlja Original. Plan sam ne garantuje trajanje tog upisa.

## Završetak, resursi i integritet

1. Stop zatvara prijem novih generacija. Recorder izvršava završni flush i end, a Original finalizuje nezavisno. Kontrolna nit ograničeno čeka pražnjenje FIFO-a, FFmpeg EOF, zatvorene parove i ACK. Za završnu poruku koristiti poseban pouzdan lokalni kanal sa najviše 64 KiB i jednim monotonim rokom za zaglavlje i telo. Nikad ne prihvatati pickle sa mreže. Greška konstruktora, starta ili izlaz bez segmenata daju FAILED i mogu imati null last_sequence. Smrt procesa, nečitljiv status ili istek roka daju UNKNOWN. Nadređeni proces čisti samo resurse svoje generacije.
2. Ograničiti na 8 nepotvrđenih parova i 32 MiB po grani. Predlog je 64 MiB zajednički za bajtove TS i mapa na hostu, konfigurabilno. Pre prijema rezervisati kredite po generaciji iz jednog centralnog budžeta. Zbir dodeljenih kredita mora biti unutar limita i pri preklapanju stare i nove generacije. Lokalni Budget objekti različitih procesa sami ne dele stanje. Evidentirati zasebno ulaz, IPC kopije, procesni RSS i GPU memoriju. Vratiti kredit jednom pri razrešenju ili potvrđenoj smrti vlasnika. Bez slobodnog kredita izgubiti par uz razlog, bez čekanja na ingest putanji.
3. Potrošač šalje iste kanonske bajtove, ključ i oba SHA-256 do tri pokušaja sa rokom 2 s po pokušaju. Samo odgovarajući stored posle trajnog TS, mape i kataloga ili identičan duplicate oslobađa par kao potvrđen. Trajni konflikt odbiti. Izgubljeni ACK proveriti prema trajnom paru. Zaostali odgovor ne potvrđuje novu generaciju.
4. Poslati isti end idempotentno. Proveriti identitet, stanje, brojeve i potvrđeni kraj pre prihvatanja. Za poznat kraj od nule confirmed + dropped = last_sequence + 1, a bez parova oba su nula. Najviše 128 poluotvorenih opsega. mixed može obuhvatiti čitljive parove. Brojati pojedinačne nepotvrđene sekvence, bez zaključivanja po širini. DVR određuje READY/GAP prema dokazanim parovima. UNKNOWN ostaje nepoznat i COMPLETED sam ne garantuje potpunost. Posle B3 ponoviti neusaglašeni i ponovljeni end, izgubljeni ACK, 1026 opsega i proveru ranih mapa posle finalizacije na odobrenom SHA.

## Monitoring za Admin

[Šema](../proxy/prep/monitor.schema.json) i [primer](../proxy/prep/monitor.json) definišu read-only snapshot po sesiji i generaciji. Nema novog endpoint-a ni izmene frontenda. Vremena su Unix µs. FPS, decimalni TS kb/s, CPU (100% po jezgru) i prosečna latencija su mere tokom window_ms. Redovi i memorija su trenutne vrednosti. GPU procenat i MiB važe za uređaj, bez pripisivanja pojedinačnom kanalu. Nepoznato je null. Brojači ACK, retries i dropped rastu po generaciji. reconnects broji prekide izvora u sesiji. failure je kratak kod bez tajni. DRAINING je lokalna faza pražnjenja. Potpunost se čita iz DVR-a. Potrošač proverava redosled snapshot-a, granice opsega i zajednički limit izvan strukturne šeme.

[Benchmark i ograničenja merenja](proxy-benchmark.md)
