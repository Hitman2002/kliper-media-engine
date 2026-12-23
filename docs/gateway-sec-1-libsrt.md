# GATEWAY-SEC-1 — libsrt 1.5.7 i podržana Alpine osnova

## Zašto

RE-0.2 je prijavio kritične ranjivosti u Gateway-u koje potiču iz libsrt 1.5.3 i Alpine 3.20 osnove. Provera na zvaničnim Haivision advisory-jima (`gh api repos/Haivision/srt/security-advisories`):

| Advisory | Opis | Pogođeno | Ispravljeno u |
|---|---|---|---|
| GHSA-m96h-3rc9-xx6h (kritičan, bez CVE) | heap overflow u CONCLUSION handshake-u pre autentikacije | ≤ 1.5.6 | 1.5.7 |
| CVE-2026-55869 (GHSA-6xg9-784j-24rm) | stack overflow u KMREQ/KMRSP pre autentikacije | ≤ 1.5.5 | 1.5.6 |
| CVE-2026-55868 (GHSA-4mc6-qmpp-g7gw) | vraćanje šifrovanja na niži nivo lažnim KMREQ | ≤ 1.5.5 | 1.5.6 |

**1.5.7 je najniža verzija koja pokriva sva tri advisory-ja i ujedno poslednje izdanje.** Release notes za 1.5.7 navode i dodatno ojačavanje (granice FEC-a, ACK/DROPREQ validacija, bonding UAF).

## Šta je bilo u artefaktima

| Artefakt | Pre | Posle |
|---|---|---|
| `gateway/Dockerfile` (runtime) | Alpine 3.20.3, apk `libsrt=1.5.3-r0` | Alpine 3.24.4, libsrt 1.5.7 iz pinovanog izvora |
| `gateway/tests/Dockerfile.peer` | Alpine 3.20.3, `libsrt=1.5.3-r0` | isti recept kao Gateway |
| `gateway/tests/Dockerfile.sanitizer` | Ubuntu 24.04, `libsrt-openssl-dev=1.5.3-1build2` | Ubuntu 24.04 (digest nepromenjen), libsrt 1.5.7 iz istog recepta, bez distributivnog libsrt |
| `gateway/tests/Dockerfile.locktest` | Alpine 3.20.3 | Alpine 3.24.4 (bez libsrt) |

## Zašto se gradi iz izvora

Nijedno izdanje Alpine-a ne sadrži libsrt ≥ 1.5.7: 3.20 i 3.21 imaju `1.5.3-r0`, 3.22, 3.23 i 3.24 imaju `1.5.3-r1`, edge ima `1.5.5-r0` (i dalje ranjiv). Samo ažuriranje Alpine-a stoga ne zatvara ranjivosti. Ubuntu 24.04 isporučuje 1.5.3.

## Izbor Alpine osnove

Alpine 3.24.4 (`alpine@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf`). Podrška do 2028-06-01; 3.20 je van podrške od 2026-04-01 a 3.21 od 2026-11-01. 3.25 je izašao 2026-12-03 i nije izabran jer je tek nekoliko nedelja star. Ista osnova je u test image-u sa FFmpeg-om (`bluenviron/mediamtx:1.21.2-ffmpeg`, Alpine 3.24.2).

## Zaključavanje

- Izvor: `gateway/libsrt/pin.env` — verzija, commit `899348d8318eb9a3c5a5b6ec43c4a1114288773a`, tree `95b14102dbc108629a4e6f0edfbb9e67ced984bb` i SHA-256 manifest svih 334 fajlova (`b9f02b8c…99ea1`). Upstream ne objavljuje checksum izvornog arhiva (`v1.5.7` je laki tag, release ima samo Windows fajlove), pa identitet izvora štite commit, tree i manifest. `build-libsrt.sh` odbija izgradnju ako se bilo koji razlikuje. Submodul `abi-compliance-checker` se ne preuzima i ne koristi se.
- Alpine: osnovni image po digest-u i svaki apk paket po tačnoj verziji (build-base 0.5-r4, cmake 4.2.3-r0, git 2.54.1-r0, linux-headers 7.0.0-r1, openssl-dev/libcrypto3 3.5.10-r0, jansson 2.15.0-r0, libstdc++/libgcc 15.2.0-r5).
- Ubuntu: osnovni image po digest-u i svaki apt paket po tačnoj verziji.
- Opcije izgradnje (po uzoru na Alpine paket): Release, samo deljena biblioteka, bez aplikacija, bez statičke biblioteke, bez unit testova, šifrovanje OpenSSL.
- Izgradnja je reproducibilna: dva izgradnje bez keša daju isti SHA-256 `libsrt.so.1.5.7` (fiksni radni direktorijum, `-ffile-prefix-map`, bez build-id).

## Provera binarne verzije (ne deklarisane)

1. Tokom izgradnje `build-libsrt.sh` linkuje probu protiv izgrađene biblioteke i pada ako `srt_getversion()` nije `1.5.7`.
2. `test_libsrt_version.py` pokreće `srtver` (ispisuje `srt_getversion()` i putanju koju `dladdr` vraća) u Gateway image-u, u peer image-u i u sanitizer image-u. Očekuje `1.5.7` i `/usr/local/lib/libsrt.so.1.5`.
3. SHA-256 fajla u image-u mora da se poklopi sa `libsrt-build.txt`; zapis mora da sadrži pinovani commit, tree i manifest.
4. Loader (`ld-musl --list`) mora da razreši `libsrt.so.1.5` na `/usr/local/lib`; u runtime image-u nema apk paketa `libsrt` ni druge kopije biblioteke.
5. Label `io.kliper.libsrt-version` je 1.5.7.
6. Negativna kontrola: isti test na starom image-u (`265d0fd`) pada sa `1.5.3 != 1.5.7`, bez label-a i sa putanjom `/usr/lib/libsrt.so.1.5`.

Ovaj test je u `.github/workflows/gateway-ci.yml`.

## Kompatibilnost

- Gateway koristi samo: `srt_startup/cleanup`, `srt_create_socket`, `srt_setsockflag` (CONNTIMEO, ENFORCEDENCRYPTION, LATENCY, PASSPHRASE, RCVSYN, RCVTIMEO, STREAMID, TRANSTYPE), `srt_bind/listen/accept/connect`, `srt_listen_callback`, `srt_recvmsg2`, `srt_bistats/bstats` (`SRT_TRACEBSTATS`), `srt_getsockstate`, `srt_getlasterror`, `srt_setloglevel`, `srt_close`. Nijedna grupa/bonding funkcija.
- Razlika javnog `srt.h` između 1.5.3 i 1.5.7 su samo makroi izvoza (`SRT_API`) i celobrojni tipovi za Windows; nijedan potpis ni polje `SRT_TRACEBSTATS` se ne menja. Gateway se prevodi sa `-Wall -Wextra -Werror` bez izmene izvornog koda.
- API i ponašanje Gateway-a nisu menjani (nijedan `.c` fajl nije dirnut).
- Runtime zavisnosti libsrt-a: libstdc++, libgcc, libcrypto3 (instalirani po verziji), jansson.

## Ostale komponente koje nisu menjane, ali treba znati

- **FFmpeg test image** (`bluenviron/mediamtx:1.21.2-ffmpeg`) je samo test pošiljalac/primalac i nosi sopstveni distributivni `libsrt` (Alpine paket `libsrt-1.5.3-r1`, provereno). To nije Gateway artefakt; nije menjan. Ako se FFmpeg ikad izloži nepouzdanoj mreži, isti problem važi i za njega.
- **Lab/VM artefakti** (`lab/review/*`, `lab/install/*`, `docs/phase1b2.*-results.md`) i dalje zapisuju stari inventar Gateway runtime-a sa libsrt 1.5.3. Nisu menjani (zabrana VM-a i lab provisioning-a). **Pre bilo kakve upotrebe VM-a runtime artefakt mora da se ponovo izgradi iz ovog recepta.**
- DVR, Proxy, frontend i Clipper ugovor nisu menjani.

## Dokazi regresija

Skripta `docs/evidence/gateway-sec-1/run-regressions.sh <dir>` gradi image-e pod sopstvenim tagovima `kliper-sec1:*` i izvršava iste grupe kao CI. Rezultati su u `docs/evidence/gateway-sec-1/results.md`.
