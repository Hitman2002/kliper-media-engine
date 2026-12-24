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

## GATEWAY-SEC-1.1 · konačna integracija i zatvaranje preostalih blokada

Nezavisna bezbednosna revizija je dala GO za tehnički sadržaj (libsrt 1.5.7 izgrađen iz pinovanog izvora, `41a3999`). Ovaj odeljak se odnosi samo na razliku posle toga.

| Blokada | Stanje pre | Zatvaranje |
|---|---|---|
| Integraciona grana posle PR #41 | grana PR #37 nije imala QA FFmpeg/FFprobe korake | spojena (`33175e6`); konflikt u `gateway-ci.yml` rešen tako da ostaju `gateway/libsrt/*.sh` provere sintakse i instalacija `ffmpeg`/`ffprobe` |
| FFmpeg pošiljalac u Gateway testovima | `bluenviron/mediamtx:1.21.2-ffmpeg` sa distributivnim libsrt 1.5.3-r1 pričao je SRT sa Gateway-om u `test_gateway`, `test_caller_attempt_limit`, `test_systemd_stop`, `test_pilot_isolation`, `broadcast_probe` i CI koraku „Check pinned FFmpeg SRT capability" | sve FFmpeg/ffprobe uloge koriste `kliper-ffmpeg-srt:phase1a1-test` (`gateway/tests/Dockerfile.ffmpeg`: Alpine 3.24.4, `ffmpeg-8.1.4-r0`, libsrt 1.5.7 iz istog pinovanog recepta, distributivni libsrt uklonjen; build pada ako ostane trag). Isti recept kao slika iz PR #40, premešten pod `gateway/tests/` da PR #37 ne zavisi od PR #40 |
| MediaMTX server u `test_systemd_stop` | koristio je `-ffmpeg` varijantu | koristi običnu pinovanu sliku iz `dev/compose.yaml` (`bluenviron/mediamtx:1.21.2@sha256:c7540465…`); u njoj nema FFmpeg-a i nema libsrt-a (Go gosrt) |
| `dev/Dockerfile.netem-sender` | `FROM` stari `-ffmpeg` image | gradi se nad `kliper-ffmpeg-srt:phase1a1-test` (redosled gradnje u zaglavlju fajla) |
| `lab/review/artifact_check.py` | zahtevao `apk` `libsrt=1.5.3-r0` i `jansson=2.14-r4`, pa bi odbio novu sliku | libsrt više nije apk paket: verifikator zahteva (a) nijedan paket sa imenom `libsrt*`/`srt*`, (b) nijedan `libsrt*.so`/`.a` van `/usr/local/lib`, (c) da biblioteka koju Gateway učitava (`libsrt.so.1.5` iz `closure`) bude u `/usr/local/lib`, (d) zapis `/usr/local/share/kliper/libsrt-build.txt` sa tačno pinovanim verzijom, commit-om, stablom i SHA-256 manifesta i sa imenom i SHA-256 učitanog fajla, (e) tačne apk verzije `jansson 2.15.0-r0`, `libcrypto3 3.5.10-r0`, `libstdc++`/`libgcc 15.2.0-r5`. Nijedna ranija provera (labels, hooks, ELF, RPATH, musl loader, setgid, mount tačke, dve nezavisne izgradnje) nije uklonjena. Vrednosti pina su ponovljene u verifikatoru namerno, a `test_pins_in_the_verifier_match_the_source_pin_file` pada ako odstupe od `pin.env` |
| `lab/review/artifact.json` | `base_only` Alpine 3.20.3; kandidat sa libsrt 1.5.3-r0 | `base_only` je Alpine 3.24.4 sa digest-om; kandidat je označen `stale` (sagrađen pre GATEWAY-SEC-1, nevažeći za laboratoriju, mora ponovo `build_artifacts.sh` iz prihvaćenog SHA). Odluka ostaje NO-GO |

Stvarno učitana biblioteka u FFmpeg slici (a ne metapodaci) proverena je istom sondom kao za Gateway (`srtver`): verzija 1.5.7, fajl `/usr/local/lib/libsrt.so.1.5`, SHA-256 jednak zapisu izgradnje, `ld-musl --list libavformat` razrešava `libsrt.so.1.5` u `/usr/local/lib`, `apk info` bez libsrt-a, jedini `libsrt*` u slici pod `/usr/local/`, i `ffmpeg -protocols` izlistava `srt` (`test_libsrt_version.py`, 2 nova testa).

### Otvoren nalaz F-SEC11-1: pošiljalac sa libsrt 1.5.7 gubi poslednji SRT paket pri zatvaranju (blokira zamenu pošiljaoca u `test_broadcast`)

Zamena FFmpeg pošiljaoca bezbednom slikom (libsrt 1.5.7) **ruši `test_broadcast.test_720p50_eight_mbps_sixty_seconds`** (strogo dekodiranje, `decode_rc=183`). Gateway se nije menjao. Merenja (isti Gateway `kliper-sec1:release`, libsrt 1.5.7, isti test):

| Pošiljalac | Pokretanja | Rezultat |
|---|---|---|
| `bluenviron/mediamtx:1.21.2-ffmpeg` (FFmpeg 8.1.2, libsrt 1.5.3-r1) | 3 | 3 prošla |
| Alpine 3.24.4 `ffmpeg-8.1.4-r0` sa distributivnim libsrt 1.5.3-r1 | 2 | 2 prošla |
| Alpine 3.24.4 `ffmpeg-8.1.4-r0` sa libsrt 1.5.7 (`gateway/tests/Dockerfile.ffmpeg`) | 4 bez `linger` + 2 sa `linger=5` + 3 sa `linger=30` + CI | bez `linger`: 4 pada (lokalno) i pad na GitHub runneru (`46674e5`); `linger=5`: 1 pad, 1 prolaz; `linger=30`: 3 pada |

Šta je utvrđeno: Gateway primi tačno ono što je poslato (`received_bytes == output_written_bytes == 67 524 524`, gubitak 0, diskontinuiteta 0, `cc_errors` 0, `size_mod_188` 0), a razlika prema punom izlazu pošiljaoca (isti FFmpeg koji piše u fajl daje 67 524 712 B i dekodira se čisto) je tačno **188 B, jedan TS paket na kraju**: poslednji PES audio toka je nepotpun (`PES packet size mismatch`, `dts` 61,35 s). Kod libsrt 1.5.3 kao pošiljaoca tail stigne, kod 1.5.7 ne. Kod linger-a nema razlike između izdanja (`CUDT::closeInternal` i podrazumevane vrednosti za live su iste u 1.5.3 i 1.5.7), pa uzrok nije utvrđen; nije dokazano da li je to ponašanje pošiljaoca pri zatvaranju ili prijema pri SHUTDOWN-u. Ovo je isti oblik kvara kao nalaz N1 iz STANDALONE-LAB-1.1 (poslednji segment presečen usred PES-a pri Stop-u) i moguće objašnjenje istorijskog `decode_rc=183` (nepotvrđeno): u labu je pošiljalac takođe sa libsrt 1.5.7.

Posledica: nijedan kriterijum nije ublažen. Dok uzrok nije utvrđen, odluka (vlasnik): (a) za ovaj jedan test dozvoliti pošiljaoca sa libsrt 1.5.3 kao dokumentovan izuzetak (privatna mreža, pošiljalac prima samo pakete Gateway-a), ili (b) istražiti zatvaranje na strani pošiljaoca/prijema. Preostalih 106 testova u lokalnom pokretanju prolazi sa novim pošiljaocem (jedini drugi pad je `test_pilot_isolation`, koji lokalno zahteva Docker Desktop).

### Izolacija i preostali rizici testnog medijskog lanca

| Komponenta | SRT implementacija | Stanje i izolacija |
|---|---|---|
| Gateway (sve slike), peer, ASan/UBSan, FFmpeg pošiljalac | libsrt 1.5.7 (pinovani izvor) | zatvoreno; proverava se binarno u CI |
| MediaMTX `bluenviron/mediamtx:1.21.2` (dev compose, `test_systemd_stop`, lab) | Go `github.com/datarhei/gosrt v0.12.0`, **ne libsrt** | advisory-ji za libsrt se ne odnose na njega, ali gosrt nije pregledan (najnovije izdanje 0.14.0). Preostali rizik: koristi se samo na loopback/internim Docker mrežama bez objavljenih portova; ne izlagati nepouzdanoj mreži pre zasebne ocene gosrt-a |
| Host `ffmpeg`/`ffprobe` (QA media koraci, `dev/qa_media`) | ne učestvuje u SRT-u (čita i generiše lokalne fajlove) | nije u SRT putanji |
| `alpine:3.20.3` u `test_gateway`/`test_safe_stop`/`test_pilot_isolation` | nema SRT-a (samo `cat`, `sleep`, `udp` pomoćne komande, busybox) | nije u SRT putanji; osnova je zastarela (van podrške) i treba je zameniti 3.24.4 u zasebnoj izmeni sa promenom `approved-image.txt` u pilot testu |
| `lab/upgrade/simulate/Dockerfile` (Ubuntu 24.04) | nema libsrt/FFmpeg | nije u SRT putanji |
| Istorijski dokazi i skripte u `docs/evidence/**` (npr. `e2e-caller.sh`, `tailcmp.py`, `stream_integrity.py`) | pozivaju stari `-ffmpeg` image | nepromenjeni zapisi prošlih izvršavanja; **ne pokretati ih ponovo bez zamene slike** |
| Lab/VM runtime artefakti (`lab/install/*`, `docs/phase1b2.*-results.md`) | opisuju Gateway 1.5.3 | istorijski zapisi; VM se ne pokreće dok se runtime ne izgradi ponovo iz ovog recepta i `artifact_check.py` ne prihvati sliku |

Važi isto kao ranije: DVR, Proxy, frontend i Clipper ugovor nisu menjani; nijedan `.c` fajl Gateway-a nije izmenjen.

## Dokazi regresija

Skripta `docs/evidence/gateway-sec-1/run-regressions.sh <dir>` gradi image-e pod sopstvenim tagovima `kliper-sec1:*` i izvršava iste grupe kao CI. Rezultati su u `docs/evidence/gateway-sec-1/results.md`.
