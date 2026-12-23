# Gateway Listener — oporavak posle klijenta koji nestane nakon prihvatanja

Status: draft PR #31. **Zavisi od PR #29** (dijagnostika, `76f529a`): ova grana je naslagana na nju, pa diff do njenog merge-a sadrži i njen commit. PR #23 nije dirnut. Dokazi: [docs/evidence/gateway-listener-recovery/](evidence/gateway-listener-recovery/).

## 1. Ispravljena trka (nalaz 1 iz PR #29)

**Problem.** Posle `srt_accept` Listener podešava opcije prihvaćenog soketa. Ako je klijent u međuvremenu prekinuo vezu, soket je `SRTS_BROKEN` i `srt_setsockflag` vraća `SRT_ECONNLOST` (2001). Stari kod je tada izlazio iz petlje prihvatanja, `run_listener` je vraćao 0, `main` je upisivao `Stopping/shutdown`, a proces je izlazio sa kodom **0**: jedan prekinut klijent je gasio ceo Listener i gašenje je izgledalo uredno.

**Ispravka (`gateway/gateway.c`, petlja prihvatanja).**
- Greška se čita odmah (`srt_getlasterror`), pa stanje soketa. `SRT_ECONNLOST` ili stanje `BROKEN/CLOSING/CLOSED/NONEXIST` = klijent je nestao.
- Nestali klijent se tretira kao očekivani stale accept: `srt_close`, `owner_release`, događaj `rejected/peer_gone`, nastavak slušanja.
- Svaka druga greška opcija na živom soketu ostaje fatalna: `Error/socket_options_failed`, `options_fatal`, `run_listener` vraća −1, pa `main` upisuje `Error` i izlazi sa kodom **3** (više ne `Stopping` i 0).
- Nepromenjeno: autorizacija (CIDR, stream ID, šifrovanje) pre prihvatanja u `on_listen`, jedna rezervacija vlasnika (`owner_phase`), izolacija veza i svi ostali putevi grešaka.

**Test hooks (samo test image, release ih odbija sa kodom 2).** `test_accept_delay_ms` (drži prvi prihvaćeni soket do 2 s pre opcija) i `test_accept_option_fault` (simulira grešku opcija na živom soketu). Novi režim `linger` u `race.c` (poveže se, drži 250 ms, zatvori) pogađa prozor determinističkim redosledom.

**Regresije** (`gateway/tests/test_gateway.py`, uključene u CI u hook image-u i pod ASan/UBSan):
1. `test_peer_gone_after_accept_keeps_the_listener`: klijent nestaje dok je prvi soket zadržan; Listener živ, stanje `Listening`, događaj `peer_gone`, bez `socket_options_failed`; sledeći ispravan klijent se povezuje i medij stiže.
2. `test_fatal_option_failure_is_not_reported_as_a_clean_stop`: stvarna greška opcija → stanje `Error`, izlazni kod 3, razlog `socket_options_failed`.

## 2. Pre/posle

| Provera | Pre (`41e50bb`, samo hooks + testovi) | Posle (`5b4d89f`) |
|---|---|---|
| Regresija 1 | **pada 3/3**: „the gateway process exited after a client broke early" (izlaz 0) | prolazi 3/3 |
| Regresija 2 | **pada 3/3**: izlazni kod 0 umesto 3 | prolazi 3/3 |
| Iste dve pod ASan/UBSan | — | prolaze 3/3, bez nalaza sanitizera |
| `test_aborted_and_rapid_disconnect_recovery`, 8 CPU petlji | 0 / 40 | 0 / 60 |

**Poštena napomena:** prirodna trka je retka. Ranije je pod opterećenjem padala 1 od 10–30, ali u ovoj seriji pre ispravke nije pala nijednom u 40. Serija od 0/60 posle ispravke zato **ne dokazuje** ispravku; dokaz je determinističan par regresija (pre crveno, posle zeleno). Prirodni test ostaje u CI-ju.

## 3. Drugi nalaz (`decode_rc=183`): dokazi bez izmene kriterijuma

Kriterijum dekodiranja nije menjan i poslednji kadar se ne ignoriše. Eksperiment (`tailcmp.py`): isti sintetički pošiljalac piše iste kodirane pakete u SRT i u lokalni fajl (`tee`); primljeni tok se poredi sa poslatim paket po paket (framecrc).

| Prijemnik | Runova | Bit-identičan prefiks | Nedostaje završnih video kadrova | Poslednji kadar presečen | Dekodiranje `-xerror` |
|---|---|---|---|---|---|
| običan FFmpeg | 36 | 35 | 18–19 | 1 (906 od 19 432 B) | 1 pad (rc 183) |
| Gateway (ispravljen) | 60 | 60 | 18–19 | 0 | 0 padova |
| običan FFmpeg, pošiljalac `linger=5` | 18 | 18 | **0** | 0 | 0 padova |

**Utvrđeno:**
- Granica kraja toka je **očekivana i postoji u svim runovima**: prijemnik uvek dobije tok koji je bit-identičan prefiks poslatog, ali bez poslednjih 18–19 video kadrova (~0,37 s). Nijedan raniji kadar (video ni audio) nije oštećen ni izgubljen; nema gubitka usred toka.
- Jedini oblik oštećenja je **presečen poslednji kadar** (906 od 19 432 B): to je tačno ono što `-xerror` prijavljuje kao `corrupt decoded frame` / `corrupted macroblock` (isto je viđeno na lokalnom uzorku iz PR #29: poslednji video paket 7162 B naspram oko 19,8 KB).
- Isti oblik pada nastaje i **bez Gateway-a** (običan FFmpeg prijemnik), a Gateway je 0/60 u ovoj seriji. Gateway ne dodaje ni gubitak ni oštećenje u ovim merenjima.
- Sa `linger=5` na **pošiljaocu** gubitak završetka nestaje (0 kadrova, 0 padova u 18 runova). Rep se dakle u ovim probama gubi pre prijemnika, najverovatnije jer pošiljalac zatvara SRT soket pre pražnjenja svog bafera; mehanizam nije potvrđen.

**Nije dokazano:** da li je gubitak završetka očekivano ponašanje libsrt/FFmpeg zatvaranja ili nedostatak harness-a (verovatno ovo drugo, jer `linger` ga uklanja); mali uzorci (jedan presečen kadar u 96 runova); CI pad (`67 270 348 B`) nije imao uzorak, pa nije direktno potvrđen isti mehanizam.

**Predlog (nije primenjen, traži posebno odobrenje):** u `broadcast_probe.py` dodati `&linger=` u SRT URL pošiljaoca, tako da se test odnosi na kompletan tok, bez izmene kriterijuma dekodiranja. To menja test harness, ne asercije.

## 4. CI i ograničenja

CI (`5b4d89f`): `integration` prošao (ceo skup, uključujući nove regresije, ASan/UBSan, Caller, writer lock, remediation, systemd stop), `postgres` prošao. `dvr` pao u `test_the_shared_lock_stalls_both_observers_alike_F2_remains` (`70,5 ms` naspram praga 50 ms; DVR kod nije menjan u ovom PR-u, a pokrenuo se jer je promenjen `gateway/**`); to je zasebno merenje vremena u DVR testu, nije povezano sa ovom izmenom i nije ponavljano. Ostaje: prirodna trka je retka, a produkcioni Listener nije testiran sa pravim izvorima.

## Korekcija posle nezavisne revizije

- Konkretan CI `decode_rc=183` **nije nezavisno reprodukovan**; njegov tačan uzrok ostaje **nepotvrđen**. Gore opisani gubitak završetka je izmeren i reproduktivan, ali nije dokazano da je isti mehanizam uzrok tog CI pada.
- Predlog `linger` je odobren (GO) i implementiran u zasebnom draft PR-u #32 (samo sintetički pošiljalac; kriterijumi dekodiranja nepromenjeni). SHA-256 celog 60 s toka: identičan sa `linger=5` (3/3), različit bez (1/1).
- PR #29 je ispravljen (D1 redakcija, D2 best-effort dokazi); ova grana je usklađena običnim merge-om, bez force push-a. Funkcionalna korekcija `5b4d89f` nije menjana.
