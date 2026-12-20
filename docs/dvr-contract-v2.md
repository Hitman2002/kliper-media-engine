# Phase 2B.2 · DVR Contract v2.0

Osnova: Proxy Codex ugovor [Phase 2C.1](https://github.com/Hitman2002/kliper-media-engine/tree/9d408afc7b55cf55e31b4d088d22cc39de30e15e/docs) (predlog od 17.12.2026, uz `phase2c1_probe.py` i `phase2c1_results.json`), prihvaćen kao **Contract v2.0**. Zamenjuje "1.0" iz [dvr-proxy-contract.md](dvr-proxy-contract.md), koji ostaje opis legacy formata. Proxy grana (PR #14, `e1de25d`) nije menjana; Proxy Codex paralelno gradi svoju stranu.

**Šema poruka.** Nazivi polja su isključivo oni iz ugovora 2C.1: `contract_version`, `original_timeline_id`, `proxy_generation`, `start_original_pts`, `backend`, `utc_anchor_us`, uz postojeća polja 1.0. Ugovor ne propisuje tačan oblik poruka potvrde, završetka i otvaranja, pa ih ovaj dokument određuje na osnovu njegovih navoda (odeljak 3). Ono što je ovde dodato bez izričitog naloga navedeno je u odeljku 11 kao pitanje za Proxy Codex. Nova verzija ugovora nije izmišljena; neslaganje se rešava izmenom ovog dokumenta.

## 1. Podela odgovornosti

| Šta | Ko je autoritet |
|---|---|
| Odmotani originalni PTS i DTS, sidro (UTC + PTS), identitet originalnog timeline-a | **DVR recorder** (`dvr/segmenter.py`) |
| Broj proxy generacije, njeno stanje i trajni zapis | **DVR** (`ProxyStore`), rezerviše pre starta enkodera |
| Nadzor enkodera, rokovi, završni ishod generacije | Koordinator (Proxy strana) |
| Video i mapa proxy segmenta | Proxy producer; DVR ih proverava i trajno čuva |
| Potvrda prijema (ACK) | DVR, tek posle trajnog upisa |

Proxy ne dobija PTS iz drugog izvora: recorder u najavi daje `start_original_pts` i neizmenjeni par sidra, a odmotavanje sirovih FFmpeg vrednosti je Proxy-jev posao po formuli iz odeljka 2.

## 2. Vremenski domeni

Sat je 90 kHz, 33-bitni, `M = 2^33`.

```
lift(r, a) = a + ((r - a + M/2) mod M) - M/2        (ostatak nenegativan)
```

- Svaka vrednost u poruci je **potpisani ceo broj** (`|x| < 2^62`); u originalnom domenu je to odmotana vrednost recorder-a, koja može preći `M`.
- Tačno pola ciklusa od reference je dvosmisleno i odbija se (`pts_domain_ambiguous`). `M` se nikad ne dodaje slepo negativnim brojevima i sirove 33-bitne vrednosti se ne sortiraju preko prelaza.
- U paketnom redosledu: DTS uz prethodni DTS (prvi uz referencu), PTS uz svoj DTS, tek onda prikazni redosled. DVR to radi u `dvr/timebase.py` (`lift`, `lift_stream`) i pri proveri proxy TS-a i pri proveri originalnog segmenta.
- **Originalni domen**: `original_pts` poruke je PTS sidra timeline-a, `frames[i][1]` je odmotani PTS originalnog kadra, `start_original_pts` je odmotani PTS prvog prosleđenog nezavisnog kadra generacije.
- **Proxy domen** je zaseban: izlazni TS počinje od prvog proxy PTS generacije. `mux_offset_ticks = proxy_pts64 − original_pts64` je jedna konstanta po generaciji i može biti negativna.
- **UTC** originalnog kadra `o`: `utc_anchor_us + elapsed_us + round((o − original_pts) × 100 / 9)` mikrosekundi, isti izraz na obe grane. `program_date_time` i `utc_end` se proveravaju na ±1 µs.

Wrap sam ne otvara novi timeline. Timeline traje dok recorder ne objavi prekid (gubitak, skok vremena, reconnect).

## 3. Poruke

Sve nove poruke nose `"contract_version": "2.0"`. Poruka bez tog polja je legacy 1.0 (odeljak 9).

**Pregovor** (pre prve generacije, `negotiate(offer)`). `{"contract_version":"2.0","required_capabilities":[…]}` → `{"contract_version":"2.0","capabilities":[…]}`. Mogućnosti: `unwrapped_pts`, `generation_identity`, `start_original_pts`, `explicit_backend`, `ack`, `end_status`. Nepoznat major se odbija (`unsupported_contract_version`), nepoznata obavezna mogućnost takođe (`unsupported_capability`). Nepoznata opciona polja se čuvaju i ulaze u hash.

**Najava recorder-a** (`observer.epoch`, nova polja označena *):
```json
{"contract_version":"2.0*", "session":"…", "utc_anchor_us":1767225600000000,
 "discontinuity":0, "original_timeline_id":0*, "original_pts":8589844592,
 "elapsed_us":0, "start_original_pts":8589844592*, "fps":"25/1"}
```
`discontinuity` i `original_timeline_id` su isti broj. `start_original_pts` je PTS prvog ključnog kadra koji je prosleđen: za prvu generaciju sidro, a posle `Channel.attach_observer` ključni kadar na kojem se novi potrošač priključio.

**Otvaranje** (`handle`, zahtev Proxy → DVR; odgovor DVR → Proxy). Zahtev:
```json
{"contract_version":"2.0","type":"open","session":"…","original_timeline_id":0,
 "start_original_pts":8590024592,"backend":"cpu","fps":"25/1","owner":"coordinator-1"}
```
Odgovor rezerviše `proxy_generation` (stanje `STARTING`, trajno, pre konstruktora) i vraća autoritativnu referencu iz kataloga:
```json
{"contract_version":"2.0","type":"open","session":"…","proxy_generation":1,
 "original_timeline_id":0,"utc_anchor_us":…,"utc_anchor":"…","original_pts":8589844592,
 "elapsed_us":0,"start_original_pts":8590024592,"fps":"25/1","backend":"cpu","state":"STARTING"}
```
`backend` je `cpu` ili `nvenc`; `auto` ili izostanak se odbija (`backend_not_explicit`). Brojevi generacija rastu u okviru cele sesije i ne koriste se ponovo, ni posle neuspeha ni posle 1.0 epoha.

**Stanje** (`type:"running"`): `{"contract_version","type":"running","session","proxy_generation","original_timeline_id","active_backend","device","profile"}` → `RUNNING`, produžuje zakup. **Produženje zakupa** (`type:"renew"`, ista identitetska polja, ili ponovljen `running`; Proxy ga šalje na 20 s uz zakup od 60 s) važi samo pod uslovima iz odeljka 4. Odgovor na `running`, `renew` i `end` je `type:"state"` sa `state`, `last_sequence`, `confirmed_end`, `failure`. Svi novi UTC tekstovi (`utc_anchor` u `open`) pišu se kao `datetime.isoformat()` (`2026-01-01T00:00:00+00:00`, mikrosekunde samo kad nisu nula), isto kao Proxy; arhivirane mape se ne menjaju, a prihvata se svaki oblik koji `utc_us` razume.

**Zatvoreni par** (metadata uz TS bajtove): polja 1.0 plus
```json
{"contract_version":"2.0","session":"…","source":"proxy","closed":true,
 "discontinuity":1,"proxy_generation":1,"sequence":0,"original_timeline_id":0,
 "utc_anchor":"2026-01-01T00:00:00.000000+00:00","utc_anchor_us":1767225600000000,
 "original_pts":8589844592,"elapsed_us":0,"start_original_pts":8590024592,
 "fps":"25/1","frame_step":1,"backend":"cpu","frames":[[0,8590024592,90000],…],
 "mux_offset_ticks":-8589934592,"original_ticks":[a,b],"proxy_ticks":[a,b],
 "duration":2.0,"program_date_time":"…","utc_end":"…","tracks":[…]}
```
`discontinuity` na proxy poruci je `proxy_generation` (postojeća adresa `(session, proxy, discontinuity, sequence)` se ne menja); `sequence` i `frames[i][0]` počinju od 0 u svakoj generaciji.

**ACK** (`ingest_ack`), samo posle trajnog TS-a, mape i reda u katalogu:
```json
{"contract_version":"2.0","type":"ack","session":"…","source":"proxy",
 "proxy_generation":1,"sequence":0,"ts_sha256":"…","content_sha256":"…","status":"stored"}
```
`status` je `stored` ili `duplicate` (isti ključ, isti `ts_sha256`, isti `content_sha256` normalizovane mape; ponovna isporuka vraća iste vrednosti). Isti ključ sa drugim hash-om je `conflict`: **konačna greška**, bez ACK-a, par se ne zamenjuje, a pokušaj se beleži u `proxy_conflicts`. Odbijanje daje `Rejected(code)`; kod sa trajnim uzrokom (loša mapa, kvota) se ne ponavlja. `OSError` i `sqlite3.Error` su prolazni: isti bajtovi se šalju ponovo.

**Završetak** (`type:"end"`; može i bez ijednog para):
```json
{"contract_version":"2.0","type":"end","session":"…","proxy_generation":1,
 "original_timeline_id":0,"status":"COMPLETED","last_sequence":null,"dropped":0,
 "last_confirmed_range":[a,b],"exit_code":0,"failure":null,"confirmed_end":true,
 "confirmed":3,"losses":[[8,10,"branch_limit"]]}
```
`losses` su opsezi `[od, do)` sekvenci koje producer nije isporučio, sa razlogom (najviše 1024 opsega u poruci, šema Proxy Contract v2.0; razlog do 64 znaka; duža lista se odbija pre obrade, odeljak 16). DVR ih trajno čuva (tabela `proxy_losses`, najviše 128 opsega po generaciji; susedni opsezi istog razloga se spajaju, a preko granice se spajaju dva najbliža: u `coalesced` ako između njih leže sekvence koje niko nije prijavio kao izgubljene, inače u `mixed` kad se razlozi razlikuju) i koristi kao razlog `GAP`-a. Spojeni opseg sme da pokrije i sačuvanu sekvencu: razlog se primenjuje samo na sekvence koje stvarno nedostaju. Dodatna polja (`source`, `state`, `confirmed`, `dropped`) se prihvataju i čuvaju.
Idempotentan: ponovljeno isto vraća isto stanje; drugačije posle `COMPLETED`/`FAILED` je `Conflict(generation_already_finished)`. „Isto” obuhvata i `losses` (razlozi i pokriće, odeljak 17). `UNKNOWN` se može kasnije zameniti definitivnim statusom. `COMPLETED` traži `confirmed_end=true`. Nula je validna sekvenca.

## 4. Generacije

| Stanje | Kako se dolazi do njega |
|---|---|
| `STARTING` | `reserve_generation` / `open`, pre konstruktora enkodera |
| `RUNNING` | `generation_running` / `running`, ili prvi sačuvani par |
| `COMPLETED` | `end` sa potvrđenim krajem |
| `FAILED` | `end` sa greškom (i greška konstruktora, bez sekvence) |
| `UNKNOWN` | zakup istekao bez završetka (`failure=owner_lost`), ili izgubljen ishod |

**Dozvoljeni prelazi** (jedino mesto je `ProxyStore._touch` za zakup i `finish_generation` za kraj):

| Iz | U | Kada |
|---|---|---|
| `STARTING` | `RUNNING` | `running`, zakup važi |
| `STARTING`, `RUNNING` | isto stanje, zakup produžen | `running` ili `renew`, zakup važi |
| `STARTING`, `RUNNING` | `UNKNOWN` | zakup istekao (`recover_generations` ili poruka koja stigne posle roka) |
| `STARTING`, `RUNNING`, `UNKNOWN` | `COMPLETED`, `FAILED` | `end` (definitivni dokaz) |
| `COMPLETED`, `FAILED` | isto, ista vrednost | ponovljen `end` (idempotentno) |
| `COMPLETED`, `FAILED` | drugačiji status | `Conflict(generation_already_finished)` |

Svaki drugi prelaz je odbijen, posebno **nikad `UNKNOWN`, `FAILED` ili `COMPLETED` → `RUNNING`**: `running` i `renew` za takvu generaciju vraćaju `Conflict(generation_not_active)` i ništa ne menjaju. Zakup se proverava i produžava u jednoj `BEGIN IMMEDIATE` transakciji, zajedno sa stanjem; istek se odlučuje u istoj transakciji (`UPDATE … WHERE state IN (…) AND lease_until_us <= ?`), pa istovremeno produženje i istek ne mogu oba da uspeju: ili je zakup produžen (generacija `RUNNING`) ili je zatvoren (`UNKNOWN`, svaka sledeća poruka odbijena). Istekao zakup se nikad ne produžava unazad: poruka koja stigne posle roka zatvara generaciju kao `UNKNOWN` (`owner_lost`) i dobija `Conflict(lease_expired)`. Posle isteka enkodiranje se nastavlja novom, pravilno registrovanom generacijom (`open`). Identitet (`session`, `proxy_generation`, `original_timeline_id`, `active_backend`) mora odgovarati zapisu, inače `Rejected`. Zakasneli definitivni `end` može da `UNKNOWN` zameni sa `COMPLETED`/`FAILED` i dopuni istoriju (praznine, gubici), ali ne otvara ponovo ni generaciju ni listu: `ENDLIST` objavljen kad su sve generacije završne ostaje, jer ni jedna završna generacija ne može da postane `RUNNING`. Zakup i stanja se čuvaju u katalogu, pa prežive restart DVR procesa.

`recover_generations(session)` prvo katalogizuje potpune parove i briše nezavršene upise, pa tek onda označava `UNKNOWN`.

**Praznine.** `COMPLETED` ili `FAILED` sa potvrđenim krajem čini sekvence poznatim: nedostajući broj je `GAP` (razlog iz `losses` producera ili sopstvenog reda, stanje fajlova `media_missing`/`media_corrupt`/`map_missing`/`map_corrupt`, greška producera ili `not_received`). `UNKNOWN`, i sve bez potvrđenog kraja posle završetka sesije, ostavlja `UNKNOWN` rep. Dokaz o kraju (`proof` u API-ju):

| `proof` | Značenje |
|---|---|
| `ACTIVE` | generacija je otvorena |
| `EMPTY_CONFIRMED` | potvrđen kraj, bez `last_sequence`, bez parova i gubitaka: ništa nije proizvedeno |
| `EMPTY_NEVER_STARTED` | `FAILED` sa `failure` koji počinje sa `start_` pre ikakvog `running`, bez parova, `last_sequence` i gubitaka (konstruktor enkodera nije uspeo); producer ne mora da šalje `confirmed_end` |
| `CONFIRMED_END` / `LOSSES_REPORTED` | konačna reč producera, bez ili sa izgubljenim sekvencama |
| `UNKNOWN_END` | završena ili izgubljena bez potvrđenog kraja (npr. ubijen enkoder: `FAILED`, `confirmed_end=false`) |

**`ENDLIST` i istek 120 s ne potvrđuju potpunost**: `ProxyStore.complete()` je tačno samo kad je sesija završena, svaka generacija ima dokaz osim `ACTIVE`/`UNKNOWN_END`, svaki par je `READY` (fajlovi postoje i odgovaraju hash-u), nema sekvencijalnih rupa, vremenskih rupa ni konflikata. Brojevi mogu biti uredni a vreme ipak propušteno (novi `proxy_generation`, restart), pa `time_gaps` meri razmak između uzastopnih čitljivih parova, a posle završetka sesije i početak i kraj u odnosu na raspon originala (tolerancija 1 s; `after` ili `before` je tada `null`).

Preklapanje: par nove generacije koji počinje pre kraja prethodne u istom originalnom timeline-u je sačuvan, ali ne ulazi u EVENT listu (`unlisted_reason=overlaps_previous_generation`). Istorija i prethodni redosled se ne menjaju.

## 5. Provera para pri prijemu

Redosled provera (kod odbijanja je stabilan):

1. verzija i mogućnosti (`unsupported_contract_version`, `unsupported_capability`), sesija postoji;
2. identitet: `discontinuity == proxy_generation`, `backend` eksplicitan, `utc_anchor` (ISO) = `utc_anchor_us`;
3. mapa: kadrovi neprekidni i strogo rastući u oba domena, konstantan `mux_offset_ticks`, opsezi prema kadrovima;
4. domen: `frames[0][1] ≥ start_original_pts` i jednako za `sequence 0` (`original_pts_domain_mismatch`);
5. trajanje: **svaki domen zasebno**, poluotvoreni opseg `[početak, kraj)` ne sme preći **720000 otkucaja**: originalni opseg (`original_ticks`), proxy opseg (`proxy_ticks`), prijavljeno trajanje i trajanje izmereno iz TS-a (`segment_exceeds_target_duration`), uz razliku do jednog otkucaja između proxy opsega i prijavljenog/izmerenog trajanja (`duration_does_not_match_map`/`…_media`). Oba kraja moraju imati isti `mux_offset_ticks`: `proxy_ticks[1] − original_ticks[1] == mux_offset_ticks` (`mux_offset_not_constant`); Proxy oba kraja izvodi iz istog zaokruženog koraka, pa za konstantan FPS nije potrebna tolerancija. Vrednosti opsega moraju biti celi brojevi unutar granice (`invalid_map`). `round(duration)` se ne koristi. 8,008 s, 8,333 s, 8,4 s i 720001 otkucaj se odbijaju u svakom domenu, uz ispravan drugi domen; 8,0 s tačno prolazi. Neispravan par se odbija pre ikakvog trajnog upisa;
6. vreme: `program_date_time` i `utc_end` odgovaraju referenci (`utc_does_not_match_reference`);
7. TS: ključni kadar prvi, odmotani PTS svih kadrova (bez uklanjanja duplikata, bez sortiranja sirovih vrednosti) jednaki mapi (`video_does_not_match_map`);
8. katalog: `original_timeline_id` postoji; `original_pts` i `elapsed_us` su tačno par sidra tog timeline-a; `start_original_pts` nije pre njegovog sidra; kadrovi ne prelaze kraj zatvorenog timeline-a; generacija je registrovana i poklapa se sa timeline-om, startom i backend-om (`generation_not_registered`, `generation_identity_mismatch`); verzije se ne mešaju u generaciji (`contract_version_mixed`).

## 6. Dostupnost originalnog kadra

`resolve(session, generation, sequence, proxy_pts)` vraća tačan kadar (nikad najbliži) i `original`:

| `status` | Značenje | `reason` |
|---|---|---|
| `READY` | timeline i odmotani PTS potvrđeni, referenca UTC-a ista, kadar **nađen u segmentu** Original DVR-a | – (`verification`: `CONFIRMED`) |
| `PENDING` | original još nije snimljen do tog PTS-a | `original_not_recorded_yet` |
| `NOT_AVAILABLE` | van snimljenog opsega ili segment nedostaje | `outside_original_range`, `original_media_missing` |
| `UNVERIFIED` | identitet nije potvrđen | `original_timeline_not_confirmed`, `frame_not_found_in_original_segment` |

Poređenje je nad odmotanim vrednostima, ne po modulu `M`; prisustvo se proverava čitanjem video PES zaglavlja segmenta. **`READY` znači da je kadar sada stvarno dostupan.** Keš (8 segmenata) pamti rezultat uz potpis fajla (veličina, `mtime`, inode): pri svakom pitanju radi se jedan `stat`, pa uklonjen, zamenjen ili skraćen segment poništava keš pri sledećem upitu u istom procesu. Segment mora biti i tačno ono što je recorder upisao u katalog (veličina i SHA-256), inače je odgovor `NOT_AVAILABLE` sa `original_media_damaged`; nedostajući fajl je `original_media_missing`. Mape vremena i istorija ostaju i kad originala više nema; vraćanje fajla ponovo daje `READY`. Presek podataka u TS-u ne dokazuje da se kadar može dekodirati: rez zahteva i proveru integriteta iz kataloga (hash). Pre ove izmene `original_coverage` je poredio opseg po modulu `M`, što je pri prelazu vraćalo `READY` uz UTC pogrešan za −95.443.717.689 µs.

## 7. Recorder, restart samo Proxy-ja, spor upis

- `Channel.attach_observer(obs)` menja potrošača **bez dodirivanja snimka**: nijedan segment se ne zatvara, nijedan timeline ne počinje. Novi potrošač dobija `epoch` sa `start_original_pts` sledećeg ključnog kadra, zatim PAT/PMT i tok od tog kadra. Original reconnect i dalje završava timeline (`end`) i najavljuje novi.
- **Kontrolisano odvajanje** (`SessionWriter.attach_observer`, na niti recorder-a, bez čekanja potrošača): (1) zahtev čeka granicu kadra, tj. početak sledeće video pristupne jedinice, pa su svi prethodni kadri kompletni; (2) na toj granici se `flush_tap()` izvršava dok je stari observer još priključen; (3) ako blok nije prihvaćen (`data` vrati `False`) beleži se `offer_refused`, a ako izuzetak, observer se izoluje; (4) stari observer dobija `end(timeline)` iza poslednjeg bloka (enkoder, fsync i ACK završavaju na zasebnoj niti koordinatora, ne ovde); (5) novi observer se priključuje na sledećem ključnom kadru uz `epoch` i PAT/PMT (`start_original_pts`); (6) koordinator usaglašava potvrđene parove sa ACK-ovima i evidentira razmak. Tok bez novog kadra (kraj epohe) izvršava isti korak. Regresija: bez ovoga stara generacija je u referentnoj probi dobijala 89 umesto 100 kadrova.
- **Iznenadni pad observer-a** (izuzetak u `epoch`/`data`/`end`): nema flush-a ni blokiranja; observer se izoluje, bafer odbacuje, a nepotvrđeni opseg `[from_pts, to_pts]` (odmotani PTS) upisuje u `proxy_feed_events` (`observer_failed`). Original se ne dira.
- **Pre najave FPS-a** (dok se ne izmeri 8 DTS koraka) bafer za observer je ograničen: `PRE_ANNOUNCE_BYTES` = 4 MiB i 20 s. Po prekoračenju se observer izoluje (`announce_timeout`), a snimak nastavlja.
- `proxy_feed_events` je ograničen na 256 redova po sesiji (najnoviji upija opseg); uzastopna odbijanja istog razloga spajaju se u jedan red.
- Callback recorder-a samo predaje blok do 32.712 bajtova. `dvr/proxy_ingest.py` (`IngestWorker`) je ograničen red: **najviše 8 nepotvrđenih parova i 32 MiB po grani** (par u obradi se računa), uz zajednički `Budget` (podrazumevano 64 MiB za sve grane procesa; koordinator ga prosleđuje svakom radniku). Naplaćuje se stvarna veličina: TS + kanonski JSON mape + 2 KiB režije. `submit` nikad ne čeka i ne drži zaključavanje tokom upisa, povratnih poziva ili baze; odbijen par se beleži u ograničen registar opsega (najviše 256 u memoriji, pa `record_loss`) kao `queue_overflow`. Jedna nit upisuje redom i šalje ACK. Prolazna greška se ponavlja sa istim bajtovima do roka (30 s), pa se beleži `storage_unavailable`. Red je u memoriji i ne preživljava pad; za trajnu garanciju koristi se postojeći mehanizam preuzimanja. Veličine redova i zajednički budžet bira koordinator.
- **Trajnost potvrde (D1).** `ingest_ack` vraća `duplicate` samo kad su i `segment.ts` i `map.json` na disku nepromenjeni (veličina i SHA-256 jednaki redu u katalogu). Ako nisu, ista isporuka je dokaz kojim se parovi vraćaju: oštećen direktorijum se odvaja (`.damaged-*`), piše se novi par i tek tada sledi ACK. Drugačiji sadržaj pod istim ključem je uvek `conflict` bez zamene. `READY` (`status`), `gaps`, `time_gaps` i `complete` koriste isti proveren status (`MEDIA_MISSING`, `MEDIA_CORRUPT`, `MAP_MISSING`, `MAP_CORRUPT`): par čiji su fajlovi nestali ili oštećeni nije pokriven, nije u `proxy_complete` i u plejlisti je `GAP`. Hash fajla se pamti uz potpis fajla (veličina, `mtime`, inode), pa se netaknut fajl ne čita ponovo. Posle prekida između objave direktorijuma i upisa u katalog, preostali ispravan par je **prva isporuka**: katalogizuje se i ostaje (ne zamenjuje se), a drugačija ponovna isporuka istog ključa je `conflict` i beleži se; neispravan ostatak se odvaja (`.orphan-*`).

## 8. Efikasnost, GOP, kvota

Nepromenjeno u odnosu na [dvr-proxy-contract.md](dvr-proxy-contract.md), uz: GOP oko 2 s izlaznog FPS-a za pilot (24 za 24 half, 25 za 25 half, 50 za 25 source); parametri se ne menjaju prećutno, neodgovarajući profil se odbija pre starta Proxy grane. Kvota: Proxy ima 95% dozvoljenog, ostatak je rezervisan za original.

## 9. Kompatibilnost sa 1.0

- Poruka bez `contract_version` je legacy 1.0 i prima se kao i ranije, uz strogo trajanje iz odeljka 5. Sačuvani bajtovi mapa i hash-evi se ne menjaju ni ne dopisuju; stari `proxy_epochs` redovi se pri otvaranju prepisuju u `proxy_generations` kao `contract_version=1.0`.
- `finish_epoch(sid, epoch, last_sequence, failure)` radi i dalje, takođe za epohu bez para.
- Legacy par je `READY` samo ako je njegov original (isti timeline po paru sidra, nepromenjen odmotani PTS u opsegu segmenta) nađen u segmentu; tada `verification = LEGACY_CONFIRMED_BY_PRESENCE`. Mapa sa vrednostima pomerenim za −`M` (izlaz `e1de25d` pri prelazu) nikad nije `READY` (`outside_original_range`); arhiva se ne popravlja.
- Verzije se ne mešaju u istoj generaciji.

## 10. API za Clipper i Admin frontend

Svi pozivi traže Bearer (uloga `monitor` je dovoljna za čitanje). Potpisani URL-ovi za browser player su odluka, ali **nisu implementirani**. [Šema](dvr-openapi.json).

| Ruta | Sadržaj |
|---|---|
| `GET /api/v1/sessions/{id}/epochs` | referenca originalnih timeline-ova, pre prvog segmenta |
| `GET /api/v1/sessions/{id}/proxy/generations` | registar generacija (`state`, `backend`, `last_sequence`, `confirmed_end`, `failure`, **`proof`**), `losses` (opsezi sa razlogom; zamenjuje `drops`) i **`feed_events`** (šta recorder nije predao Proxy grani) |
| `GET /api/v1/sessions/{id}/proxy/segments` | segmenti sa `proxy_generation`, `original_timeline_id`, `contract_version`, `verification` (`V2` / `LEGACY`), `unlisted_reason` |
| `…/proxy/segments/{generation}/{seq}` · `/map` · `/resolve?proxy_pts=` | metapodaci, mapa (bajtovi kakvi su stigli), tačan kadar sa `original` iz odeljka 6 |
| `GET /api/v1/sessions/{id}/availability` | opsezi, `proxy_gaps`, **`proxy_time_gaps`**, **`proxy_complete`**, konflikti |
| `GET /proxy/{id}/index.m3u8`, `/proxy/{id}/{generation}/{seq}.ts` | Proxy HLS za operatorski browser |
| `GET /dvr/{id}/…`, `/api/v1/sessions/{id}/segments/…` | original (samo Clipper backend) |

Clipper backend uzima original i mape, a operatorski browser samo Proxy HLS. Rez se potvrđuje tek kad su `original.status == READY` na oba kraja `[IN, OUT)` i nema rupe između.

## 11. Pitanja za Proxy Codex

1. Da li im odgovaraju tipovi `open`, `running`, `end` i odgovori `state`/`ack`? Ugovor 2C.1 ne propisuje njihov oblik; ovde je minimum izveden iz njegovih odeljaka 2–4.
2. `running` i `state` nisu u ugovoru; uvedeni su jer ugovor traži `STARTING`→`RUNNING` i trajno stanje. Ako ih ne žele, `RUNNING` se postavlja prvim sačuvanim parom, ali generacija bez para ostaje `STARTING` do isteka zakupa.
3. `last_confirmed_range` je `[original_start, original_end]` poslednjeg para koji je Proxy potvrdio; DVR ga samo čuva.
4. Zakup: Proxy produžava na 20 s uz zakup od 60 s (odgovor 2C.2). Ugovor sada poznaje i `renew`; ponovljen `running` je isto. Posle isteka ili završnog stanja DVR odbija obe poruke, pa koordinator mora da otvori novu generaciju (`open`).
5. Veličine redova (8 parova / 32 MiB) i zbirno ograničenje svih kanala su preporuka iz 2C.1; izbor je njihov.
6. Proxy mora da prosledi `start_original_pts` iz najave, ne iz prvog izlaznog PTS-a.
7. Sa `Epoch.discontinuity` danas Proxy popunjava i `discontinuity` poruke; u 2.0 mora biti `proxy_generation`, a `original_timeline_id` mora doći iz najave.
8. (2B.3) Generacija čiji konstruktor enkodera nije uspeo (`failure` počinje sa `start_`) i bez `running`, para i gubitka računa se kao dokazano prazna. Da li Proxy radije šalje `confirmed_end=true` (tada isti ishod bez ove preporuke)? Ubijen ili zaustavljen enkoder ostaje `FAILED` bez `confirmed_end` i `UNKNOWN` rep.
9. (2B.3.2) `losses` u `end`: najviše 1024 opsega po poruci (šema Proxy Contract v2.0, `maxItems`), a Proxy u radu šalje najviše 128. Duža lista dobija `invalid_status` pre ikakve obrade i bez ikakve promene; put oporavka je ista završna poruka sa spojenim opsezima (odeljak 16). DVR čuva najviše 128 opsega po generaciji uz oznaku `coalesced`.
10. (2B.3) Posle `Conflict(generation_not_active)` ili `lease_expired` koordinator ne sme da nastavi isti proces pod istim brojem: enkoder se zaustavlja, a nastavak ide kroz `open` i novu generaciju.

## 12. Fixtures i provera

`dvr/tests/fixtures/dvr-2c1/` je zajednički skup, nastao skriptom [dev/dvr_v2_fixtures.py](../dev/dvr_v2_fixtures.py) sa neizmenjenim Proxy `e1de25d` i istim ffmpeg parametrima kao `phase2c1_probe.py` (CPU, 256×144). Sadrži originale (`wrap`, `restart_after_wrap`, `restart`, zajednički `half` za tri 24 fps slučaja), TS proxy segmente i `fixtures.json` sa odmotanim PTS svakog mapiranog kadra u oba domena (izračunatim iz transportnih tokova, ne iz showinfo) i SHA-256. `dvr/tests/v2.py` iz njih i iz najave recorder-a sastavlja poruke, polje po polje kao što bi ih sastavio producer.

## 13. Rezultati (lokalno, 17.12.2026) i ograničenja

Sve je izvršeno lokalno na loopback-u, CPU enkoder, bez GPU-a, VM-a, servera i staging-a. `python3 -m unittest discover -s dvr/tests -t .`: **54 testa** (26 ranijih, 28 novih u `test_contract_v2.py`).

| Obavezna provera | Test | Ishod |
|---|---|---|
| PTS wrap sa tačnim UTC | `WrapTest.test_pts_wrap_gives_exact_utc_and_ready` | 150/150 kadrova `READY`, UTC tačan; kadar na `M` = sidro + 1 s |
| Pogrešan PTS domen | `test_wrong_pts_domain_is_rejected`, `test_a_restart_on_the_wrong_cycle_is_refused` | original −`M`, pogrešan proxy PTS, backend, identitet, verzija, sidro: odbijeno |
| Neotkriven kadar nije `READY` | `test_an_unconfirmed_frame_is_never_ready` | `UNVERIFIED` |
| Restart samo Proxy-ja | `RestartTest.test_proxy_only_restart_keeps_the_original_timeline` | isti timeline, bez prekida originala, nova generacija iz sredine, `input_frame` od 0 |
| Restart posle wrap-a | `test_restart_after_the_wrap_selects_the_right_cycle` | `start_original_pts = M + 90000`, UTC sidro + 2 s |
| Original reconnect | `test_original_reconnect_starts_a_new_timeline_and_generation` | timeline 0 i 1, generacije 0 i 1, vremenska rupa evidentirana |
| Generacija bez segmenata | `GenerationTest.test_generation_that_produced_no_segment` | `FAILED`/`COMPLETED`/`UNKNOWN` bez para, idempotentno |
| Ponovljena isporuka | `DurabilityTest.test_redelivery_is_idempotent_and_a_change_is_a_conflict` | `stored` → `duplicate`, isti hash-evi; izmena je `conflict` |
| Pad tokom trajnog upisa | `test_crash_during_the_durable_write_gives_no_ack_and_recovers`, `test_no_ack_when_the_disk_refuses` | nema ACK-a, `recover` katalogizuje, ponovna isporuka `duplicate` |
| Strogo ≤ 8 s | `DurationTest` | 8,333 s, 8,4 s i 720001 odbijeni; 8,0 s i 7,5 s prolaze |
| Prethodne sesije | `IsolationTest.test_previous_sessions_are_preserved` | hash-evi nepromenjeni, `READY` i posle nove sesije |
| Zastoj skladišta ne blokira original | `StalledStorageTest` | recorder nastavio, 500 poziva `submit` bez čekanja, prelivi evidentirani, redom ACK-ovano 0–2 |
| Postojeći testovi | 26 ranijih + 10 u `test_proxy_store.py` sa stvarnim `Clipper-2C.zip` | prolaze |
| B kadrovi i više ciklusa | `TimebaseTest` | `lift_stream` tačan; **samo jedinični test**, bez B kadrova u fixtures |

Probe Phase 2C.1 nad ovim kodom ([skripta sa jednom izmenom](evidence/phase2b2/phase2c1_probe.patch), [rezultat](evidence/phase2b2/phase2c1-probe-against-dvr-2b2.json)): neizmenjeni Proxy pri prelazu i dalje šalje original −`M`; DVR ga skladišti kao legacy bajtove, ali `resolve` više ne vraća `READY` (`NOT_AVAILABLE`, `outside_original_range`; ranije `READY` sa greškom −95.443.717.689 µs). `half100` se odbija, `half96` i `half90` prolaze, Proxy ubijen i greška konstruktora kao ranije. Kontrola `wrap_validator_control` u probi pokreće **legacy** validator, koji namerno nije menjan (sortira sirove vrednosti); isti tok sa v2 mapom prolazi u `WrapTest`.

Ostalo izvršeno: Proxy lab 30 s + 10 s sa neizmenjenim `e1de25d` ([rezultat](evidence/phase2b2/proxy-lab-legacy.json)): 20 segmenata, 1000/1000 kadrova `READY` (legacy, po prisustvu), 14 čitljivo za vreme snimanja, bez rupa i konflikata. Scenario sa pravim gateway-em ([rezultat](evidence/phase2b2/gateway-scenario.json)) prošao kao ranije: 45/45 segmenata bajt-identično, reprodukcija dok snima, Live bez gubitaka tokom zastoja, arhiva uspela.

**Šta nije urađeno ili dokazano**

- Nema v2 producera: poruke u fixtures sastavlja `dvr/tests/v2.py` iz izlaza neizmenjenog Proxy-ja i TS-a, ne Proxy Codex-ov novi kod. Tačna šema mora da se uskladi (odeljak 11).
- Produkcioni spoj recorder → Proxy (koordinator, nadzor, `renew_generation`) ne postoji; `IngestWorker` je spreman, ali ga niko ne poziva van testova.
- Fixtures nemaju B kadrove ni wrap u originalu sa audio trakama; `-bf 0`, bez zvuka.
- Neverifikovano: višesatni rad, fsync latencija stvarnog diska, p95/p99 (red ih ne meri na disku, samo vreme u redu), više kanala istovremeno sa Proxy-jem, stvarna brzina enkodera.
- Potpisani playback URL-ovi nisu implementirani (odluka postoji, implementacija čeka koordinaciju).
- Arhiva v1 se ne popravlja; legacy par sa nedokazivim domenom ostaje bez `READY`.

## 14. Phase 2B.3 · ispravke nezavisne revizije (D1–D5)

Osnova: `6aed0c81c0a59e8434d4732a75875090e7a0ff92`. Svaki nalaz je prvo ponovljen na toj osnovi (`docs/evidence/phase2b3/baseline-*`), pa zatvoren testom iz [`dvr/tests/test_reliability.py`](../dvr/tests/test_reliability.py); od 36 novih testova 29 pada na staroj osnovi (`baseline-failures.log`; nekoliko zbog API-ja koji tamo ne postoji, ostali zbog ponašanja; ne padaju oni koji štite nepromenjeno ponašanje, npr. tačno 720000 i zdrav duplikat). Model vremena iz 2B.2 (odmotani PTS, `lift`, UTC formula) nije dirnut.

| Nalaz | Zatečeno ponašanje | Ispravka | Odeljak |
|---|---|---|---|
| **D1** potvrda i sadržaj | obrisan ili nulama prepisan TS daje `duplicate`, `READY`, `complete=True`; posle prekida pre kataloga drugačija mapa je tiho zamenila prvu (`conflicts=0`) | `duplicate` samo uz proveren veličinu+SHA-256 oba fajla; inače identična isporuka restaurira par, drugačija je `conflict`; ostatak posle prekida je prva isporuka i ostaje; `status`/`gaps`/`time_gaps`/`complete` koriste isti proveren status | 7 |
| **D2** lažan `READY` | uklonjen original, isti `ProxyStore` vraća `READY` (keš po sesiji i sekvenci) | keš po potpisu fajla (`stat`), provera veličine i SHA-256 iz kataloga, `original_media_missing` / `original_media_damaged`; vraćanje fajla opet `READY`; mape ostaju | 6 |
| **D3** trajanje | `original_ticks` 750000 uz proxy 720000 se trajno upisuje | svaki domen zasebno ≤ 720000, isti `mux_offset` na oba kraja, celi brojevi u granicama, odbijanje pre upisa | 5 |
| **D4** memorija i blokiranje | tap pre FPS-a raste bez granice (345 MB u probi), `submit` čekao 300 ms, par od 68.351 B naplaćen 5.096 B, 4096 punih objekata u evidenciji | tap ≤ 4 MiB i 20 s pa izolacija observer-a, `submit` bez I/O pod zaključavanjem, stvarna naplata + zajednički `Budget`, evidencija gubitaka u opsezima (256 u memoriji, 128 po generaciji u bazi) | 7 |
| **D5** zakašnjeli `running` | `UNKNOWN` → `RUNNING`, nestaje `ENDLIST` | tabela prelaza, atomski `_touch`, istek se odlučuje u transakciji, `renew` poruka, završne generacije nikad ne postaju `RUNNING` | 4 |
| `flush_tap` | bez njega 89 umesto 100 kadrova | kontrolisano odvajanje na granici kadra (odeljak 7), iznenadni pad bez flush-a uz `proxy_feed_events` | 7 |
| UTC, `losses`, prazna generacija, `renew` | `...000Z` ms; gubici nisu čuvani; `FAILED` bez `confirmed_end` uvek `UNKNOWN`; nema `renew` | `isoformat()` kao Proxy; `proxy_losses`; `proof` (`EMPTY_*`); `renew` | 3, 4 |

Usput otkriveno i zatvoreno: `Program.tables()` pri priključku observer-a je trošio brojač kontinuiteta PAT/PMT **originalnog** snimka (sledeći segment je imao drugačiji bajt). Kopija za observer sada koristi `tables(advance=False)`; test `test_the_original_recording_is_the_same_whatever_the_observer_does` poredi bajtove segmenata sa zdravim, odbijajućim, srušenim i zamenjenim observer-om i bez njega.

**Razlike prema izvornom izveštaju Codex revizije.** (1) Na `edges.py` bez izmene sada prolaze samo probe koje opisuju zatečeno ponašanje: `test_lease`, `test_original_span` i `test_overflow` baš otkrivaju da je stari ishod nemoguć (`generation_not_active`, `segment_exceeds_target_duration`, nema `pending_drops`). (2) Za nalaz D1 revizija traži „oba proverena fajla ili potvrđenu obnovu”: obnova je isporuka identičnog para, pa `ingest_ack` posle brisanja ili oštećenja ponovo vraća `duplicate`, ali tek posle upisa; pre te isporuke par nije `READY` ni u `complete`. (3) Granica `±2⁶²` u `dvr/timebase.py` nasuprot celom `int64` na strani Proxy-ja **nije menjana** (revizija je navela kao dodatnu napomenu, ne kao nalaz D1–D5); usklađivanje ostaje za zamrzavanje šeme. (4) P1 (rok radnika i istorija gubitaka Proxy-ja) je u PR #14 i ovde nije dirnut. (5) Zahtev „isti `mux_offset` na oba kraja uz eksplicitnu politiku zaokruživanja” rešen je jednakošću bez tolerancije, jer Proxy oba kraja izvodi iz istog zaokruženog koraka; ako koordinator uvede promenljiv FPS, politika se mora proširiti.

**Rezultati (lokalno, 17.12.2026, bez GPU-a, VM-a, servera i staging-a)** nalaze se u [dvr-results.md](dvr-results.md#phase-2b3) i `docs/evidence/phase2b3/`.

**Šta nije urađeno ili dokazano.** Nema produkcionog adaptera; hook za kontrolisano odvajanje poziva koordinator na niti recorder-a, a taj poziv ne postoji van testova. Hash fajla se pamti uz `mtime`/inode, pa zlonameran proces sa pristupom direktorijumu koji vrati `mtime` ne bi bio otkriven do sledećeg čitanja kroz `read` (koji uvek proverava hash). Rad sa disk-om pod opterećenjem, gubitak napajanja i više kanala sa pravim Proxy-jem nisu mereni. Odeljak 13 ostaje istorijski zapis rezultata 2B.2.

## 15. Phase 2B.3.1 · četiri otvorena nalaza (D3, D4a, D4b, D5)

Revizija 2B.3 je zatvorila D1, D2, PTS model, kontrolisano odvajanje observer-a, UTC i izolaciju Original DVR-a; ostala su četiri nalaza. Ništa od zatvorenog nije ponovo projektovano. Polazni SHA `5df1335`; svaki nalaz je ponovljen na njemu (`docs/evidence/phase2b31/repro.py`, [log osnove](evidence/phase2b31/repro-baseline-5df1335.log)) i na novom kodu ([log](evidence/phase2b31/repro-fixed.log)).

| Nalaz | Zatečeno (5df1335) | Sada | Testovi |
|---|---|---|---|
| **D3** apsolutna granica | `proxy_target_seconds=9`: par od 720001 otkucaja trajno upisan; `validate(…, max_ticks)` verovao pozivaocu | `ABSOLUTE_MAX_TICKS = 720000` je ugovorna konstanta. `validate()` je sama ograničava (`min(max_ticks, 720000)`), `ProxyStore` odbija konfiguraciju van 1–8 s (`ValueError`, nijedna poruka se ne prima), a `Settings.load` odbija isto (celi broj 1–8, ne `bool`). Strožu granicu konfiguracija sme da postavi, višu ne. Nevalidan par nema ACK ni fajlove ni red u katalogu. | `AbsoluteDurationTest` |
| **D4a** stop tokom upisa | `stop()` posle roka praznio red i oslobađao budžet dok radnik još piše prvi par; isti par je dobijao `stored` i `stopped`; radnik je pao sa `IndexError` | Par koji se upisuje izlazi iz reda tek kad se upis završi i zadržava svoju naplatu; oslobađa se na **jednom** mestu (kraj upisa). `stop()` vraća `False` ako rok istekne (to nije potvrđen završetak; `stop_confirmed`, `stats.stop_timeouts`, `snapshot.writing`); parovi koji čekaju se odmah vode kao `stopped` i oslobađaju. Zakasneli uspeh se potvrđuje kao `stored`, zakasnela greška kao jedan gubitak (`storage_unavailable`); aktivni par nikad nije `stopped`. Povratni pozivi vlasnika koji je nestao ne ruše radnika. Ponovljen `stop()` je bezbedan i može samo kasnije da potvrdi kraj. `stop()` je ograničen rokom, pa niti Original DVR niti ingest ne čekaju beskonačno. | `StoppedWriteTest` |
| **D4b** sažimanje gubitaka | evidencija je spajala susede po redosledu *dolaska*; kasna sekvenca 0 posle 256 parnih je izgubljena i posle upisa i ponovnog otvaranja baze | evidencija je uvek sortirana po (sesija, generacija, od), opsezi se ne preklapaju i spajaju se bez obzira na redosled; preko granice (256 u memoriji, 128 u bazi, sada i grupni upis `record_losses`) spajaju se dva najbliža suseda. Spojeni opseg uvek pokriva oba; ako obuhvata sekvence koje niko nije prijavio, razlog je **`coalesced`**, ne tvrdi se nepoznato kao potvrđeno. Više generacija nego opsega (nemoguće spojiti) se broji u `stats.ledger_lost`, ne gubi se tiho. | `LedgerOrderTest`, `DurableLossTest` |
| **D5** backend pri `renew` | `renew` sa `active_backend=nvenc` za CPU generaciju, 1 µs pre isteka: prihvaćen, zakup produžen | `running` i `renew` prolaze kroz isti `_touch`; identitet backend-a se proverava u istoj transakciji, posle provere stanja i isteka a pre bilo kakvog upisa: `Rejected(backend_changed_in_generation)` ne menja zakup ni stanje. Zaštite završnih stanja i `ENDLIST` ostaju (`generation_not_active` ima prednost). `renew` sada nosi opciono `active_backend`. | `BackendIdentityTest` |
| Usaglašavanje sa Proxy-jem (**zamenjeno u odeljku 16**) | završna poruka sa 1026 opsega gubitaka odbijena (`invalid_status`), generacija ostaje `RUNNING` | (2B.3.1) pogrešno je pročitano da šema Proxy-ja nema ograničenje broja; ona ima `maxItems: 1024`; DVR prima poruku sa bilo kojim brojem opsega, završno stanje se primenjuje, a čuva se najviše 128 opsega (`coalesced`). Neispravan opseg (`od ≥ do`, razlog duži od 64 znaka) se i dalje odbija pre bilo kakve promene. Memorija se ne ukida: ograničena je pri čuvanju. | `EndLossesTest` |

**Razlike prema izveštaju.** (1) D3: revizija je predložila „strožu, ne višu” granicu; konfiguracija van 1–8 s sada ne pokreće ni proces, umesto da se tiho svede na 8, da greška ne ostane neprimećena. (2) D4a: izvedeno je i „zakašnjeli završetak bezbedno obrađen” u smislu da se potvrda isporučuje i posle isteka roka; ako vlasnik više ne postoji, poziv se hvata i beleži. (3) D4b: oznaka `coalesced` je nova vrednost razloga pored `mixed`; potrošači koji razlikuju razloge moraju je poznavati. (4) Uzorak ponašanja u 2B.3 „više od 1024 opsega se odbija” je namerno promenjen; stari test je zamenjen. (5) Povremeni SRT timeout u Gateway testu (`test_aborted_and_rapid_disconnect_recovery`) je evidentiran kao odvojen rizik; Gateway nije menjan.

**Šta nije urađeno.** Granica memorije za istoriju gubitaka na strani producera (Proxy P1, PR #14) nije dirana. Hash fajla se i dalje pamti uz `mtime`/inode (isto ograničenje kao u odeljku 14).

## 16. Phase 2B.3.2 · B1–B3 i usklađivanje sa integracionom osnovom

Polazni SHA `b9cb441`, osnova `22dabd8` (PR #13, #14, #17, #21). Grana je usklađena običnim merge-om (`e6fcb25`), bez force push-a; jedini konflikti su bili `docs/repository-index.md` i `docs/source-code-reference.md`, i u oba su zadržani unosi obe strane. Prihvaćeni PTS model i zatvoreni nalazi D1–D5 nisu menjani.

| Nalaz | Zatečeno (b9cb441) | Sada | Testovi |
|---|---|---|---|
| **B1** rok `stop()` | `stop(0.03)` sa bazom zaključanom 450 ms vraća `False` posle **474 ms**: pozivalac je sam pisao evidenciju gubitaka (`record_loss`) posle `join` | jedan rok za ceo poziv. Evidenciju piše pomoćna nit, nikad pozivalac; `stop()` čeka najviše do roka i vraća `True` samo kad je radnik završio, ledger prazan i nijedan upis nije u toku (`stop_confirmed`). Posle roka razlozi ostaju u ledger-u ili kod pomoćne niti i upisuju se kad baza odgovori. Čekajući parovi se vode kao `stopped` i oslobađaju jednom; aktivni par drži budžet do kraja upisa. Neuspeo upis se ne vrti u petlji (`flush_failed`, pauza), nepokrenut radnik se ne spaja (`join`). | `StopDeadlineTest` |
| **B2** deveti par | 1 aktivan + 8 u redu uz `max_pairs=8` (9 nepotvrđenih) | `max_pairs` broji i aktivni par: `len(queue) + aktivan < max_pairs`, pod istim zaključavanjem kao prelaz iz reda u aktivno. 8 ukupno (1 + 7), deveti se odbija sve dok se potvrdom ne oslobodi mesto; isto za `max_pairs=1`. Odbijeni se beleže (`queue_overflow`). | `UnconfirmedPairsTest` |
| **B3** veliki `end` | 16.384 opsega: 9,9 s pod `BEGIN IMMEDIATE` (u našoj probi sa posmatračem do 250 s), drugi pisac `database is locked`, čitalac vidi `COMPLETED` i 0 razloga, kvadratno spajanje | (a) **granica pre obrade**: `len(losses) > MAX_END_LOSSES (1024)` → `Rejected(invalid_status)` pre kopiranja, bez ikakve promene (generacija ostaje kakva je bila, ne zaključava se); to je šema Proxy Contract v2.0 (`maxItems: 1024`), a Proxy u radu šalje ≤ 128, pa je odbijanje samo zaštita. (b) **ograničeno vreme**: `normalize_losses` sortira, spaja dodirne i smanjuje na ≤ 128 min-gomilom nad povezanom listom, O(n log n), **van** transakcije; u transakciji se spaja najviše 2 × 128 unosa. (c) **atomski upis**: `finish_generation(..., losses=...)` upisuje završno stanje i razloge u istoj `BEGIN IMMEDIATE` transakciji; neuspeh ili `Conflict` vraća oba. Put oporavka za odbijenu poruku: ista završna poruka sa spojenim opsezima (kao što Proxy radi), ili istek zakupa (`UNKNOWN`, `owner_lost`). | `NormalizeTest`, `EndMessageTest` |

**Ispravka sopstvenog propusta iz 2B.3.1.** Tamo je zapisano da šema Proxy-ja nema ograničenje broja `losses` i da DVR prima proizvoljan broj. Prihvaćena šema u PR #14 ima `maxItems: 1024`, a zajednički test `proxy/dvr_loss_probe.py` očekuje `invalid_status` za 1026 opsega uz generaciju koja ostaje `RUNNING`. Taj test pada na `b9cb441` i prolazi na novom kodu ([log osnove](evidence/phase2b32/shared-loss-probe-baseline-b9cb441.log), [novi](evidence/phase2b32/shared-loss-probe-fixed.log)).

**`mixed` i `coalesced`.** Proxy (`proxy/delivery.py`) označava spojene opsege sa `mixed` i kad premošćava razmak; DVR razlikuje `coalesced` (unutra su sekvence koje niko nije prijavio) i `mixed` (razlozi se razlikuju). Oba su samo objašnjenje za sekvence koje stvarno nedostaju; ni jedna ne tvrdi da je svaka sekvenca u opsegu prijavljena kao izgubljena. `coalesced` je sada trajna oznaka: kasnije spajanje je ne menja u `mixed`.

**Razlike prema izveštaju revizije.** (1) B3: izveštaj ostavlja izbor „ograničenje bajtova i broja pre obrade ili obrada u delovima”; izabrano je ograničenje broja (1024, ugovorno) pre obrade i ograničeno spajanje van transakcije, bez obrade u delovima, jer bi delimično primenjen završni status bio upravo nedoslednost koju nalaz opisuje. Ograničenje bajtova nije dodato: 1024 opsega × (dva cela broja + razlog ≤ 64 znaka) je ograničeno samim brojem, a veličinu poruke ograničava transport (Proxy: 64 KiB). (2) B1: pomoćna nit upisuje evidenciju i posle povratka iz `stop()`; razlog je stoga „odložen”, ne „izgubljen”, a `stop()` to ne predstavlja kao završetak. (3) `ledger_lost` (više generacija nego opsega) ostaje memorijski brojač, kao u izveštaju; nije menjan.

**Šta nije urađeno.** Nije proveren pravi koordinator → DVR adapter (ne postoji). Zajednička Proxy/DVR proba je lokalna (CPU, loopback). Gateway nije menjan.

## 17. Phase 2B.3.3 · identitet završnog izveštaja (B3)

Nezavisna revizija 2B.3.2 je zatvorila B1 i B2; u B3 je ostao integritet: ponovljen `end` sa istim statusom ali drugim razlogom u `losses` je prolazio, jer je `finish_generation` poredio samo status i polja, a zatim opet pozivao `_store_losses`, koji spaja stare i nove razloge (reprodukcija: `rejected` → `mixed`, i posle ponovnog otvaranja baze).

| Zahtev | Ishod |
|---|---|
| Isti `end` ostaje idempotentan | digest istog izveštaja se poklapa: vraća se postojeći red, **ništa se ne piše** (ni razlozi, ni zakup) |
| Drugi razlog ili pokriće → `Conflict(generation_already_finished)` | izveden iz digesta, ne iz sažete evidencije |
| Trajan identitet nezavisan od 128 opsega | kolona `proxy_generations.end_digest` (SHA-256 nad poljima završnog stanja i nad `losses` kako su poslati: sortirani, spojeni samo gde se preklapaju ili dodiruju sa istim razlogom, **nikad sažeti** na 128; **zamenjeno u odeljku 18**: spajanje je gubilo razlike u razlozima). Dodaje se `ALTER TABLE` pri otvaranju; preživljava ponovno otvaranje baze |
| Kontradiktorna poruka ne menja ništa | provera i upis su u istoj `BEGIN IMMEDIATE` transakciji; Conflict vraća pre svakog upisa (stanje, zakup, `finished_us`, `proxy_losses` nepromenjeni) |
| Konkurentni završni izveštaji | serijalizovani transakcijom: tačno jedan se prihvata, ostali koji se razlikuju dobijaju Conflict, identični su idempotentni |
| Limiti, atomsko stanje+gubici, ENDLIST, Contract v2.0 | nepromenjeni (1024 pre obrade, ≤128 trajnih, jedna transakcija; šema i poruke bez izmene) |

**Starije generacije bez digesta** (završene pre ove verzije): ponovljen `end` sa istim poljima i bez `losses` je idempotentan; sa `losses` je Conflict, jer se identitet ne može dokazati. `UNKNOWN` se i dalje može zameniti definitivnim izveštajem, koji tada dobija digest.

Testovi: `dvr/tests/test_phase233.py` (8 testova; 7 pada na `4b6050a`). Dokazi: `docs/evidence/phase2b33/`.

## 18. Phase 2B.3.4 · digest bez gubitka (ispravka odeljka 17)

**Nalaz.** Digest iz 2B.3.3 se računao nad rezultatom `normalize_losses`, koji spaja preklopljene opsege (`_join_ranges`). `[[0,2,"rejected"],[1,3,"conflict"]]` i `[[0,2,"rejected"],[1,3,"ack_timeout"]]` su oba postajala `[0,3,"mixed"]`, pa je kontradiktorni `end` prolazio.

**Ispravka.** Identitet izveštaja i skladišna evidencija su razdvojeni:

| Šta | Kako |
|---|---|
| Identitet (`end_digest`, prefiks `v2:`) | SHA-256 nad stanjem i nad **validiranim izvornim opsezima** kako su poslati (`reported_losses`): granice i razlozi netaknuti, bez spajanja i sažimanja; redosled `(od, do, razlog, nisko, visoko)`, tačni duplikati se broje jednom, pa redosled u poruci i duplikati ne menjaju identitet |
| Skladišna evidencija | kao i pre: `normalize_losses` nad istim opsezima, ≤128 trajnih; ne učestvuje u identitetu |
| Granice prijema | nepromenjene: ≤1024 opsega (`MAX_END_LOSSES`) pre bilo kakve obrade, razlog ≤64 znaka; `finish_generation` sada odbija i direktan poziv sa više od 1024 |
| Kontradiktoran `end` | `Conflict(generation_already_finished)` pre svakog upisa; COMPLETED i FAILED, i posle ponovnog otvaranja baze |

Posledica izbora: isto pokriće podeljeno drugačije (`[0,4]` naspram `[0,2],[2,4]`) je **drugi izveštaj**. Producer koji ponavlja `end` mora poslati bajt-za-bajt isti skup opsega (redosled je nebitan); Proxy ga šalje iz iste evidencije, pa je to u praksi tačno.

**Kompatibilnost sa katalozima.**
- Red sa `v2:` digestom: poredi se novi identitet.
- Red sa digestom iz `9d78bca` (bez prefiksa, gubitni): poredi se istim, starim postupkom. Izgubljeni original se **ne rekonstruiše**; jedino što ostaje nezaštićeno je razlika koja je nestala u spajanju, u zapisima koji su tada već upisani.
- Red bez digesta (stariji od 2B.3.3): prihvata samo ponovljen `end` sa istim poljima i bez `losses`.
- Digest se pri prvom prihvatanju upisuje i nikad se ne prepisuje.

**Razrešenje konflikta za adapter.** `Conflict(generation_already_finished)` na `end` znači da je DVR već prihvatio drugačiji završni izveštaj i da se on ne menja. Adapter ne sme ponavljati `end` sa izmenjenim `losses`; treba da pročita stanje generacije (poruka `state`, tabela `proxy_losses`) i to uzme kao konačno. Ponavljanje se radi isključivo sa istim izveštajem koji je poslat prvi put.

Testovi: `dvr/tests/test_phase233.py` (12; dodato: preklopljeni razlozi za COMPLETED i FAILED sa ponovnim otvaranjem, digest iz prethodne verzije, redosled i duplikati). Dokazi: `docs/evidence/phase2b34/`.
