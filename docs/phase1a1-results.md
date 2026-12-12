# Phase 1A.1 — rezultat native SRT gateway-a

Datum: 13.12.2026. Grana: `feature/native-srt-gateway`. Osnova: `a0e974764f60c3f62b78c06599a89761c3c0efa6`.

## Implementirano

Native C/libsrt gateway, JSON konfiguracija, pre-accept Stream ID i IPv4 CIDR provera, Caller/Listener, bind/remote portovi, secret fajl, retry, strukturisani log, libsrt metrike, ograničen MPEG-TS testni izlaz, Dockerfile i izolovani CI integracioni testovi. C izbor je objašnjen u `docs/native-srt-gateway.md`. Konfiguracija nije dodata aktivnom staging Compose-u.

## Izvršene i planirane provere

Lokalni Windows host nema pokrenut Docker daemon. WSL Ubuntu je instaliran ali se ne pokreće jer nije aktivna virtualizaciona platforma. Lokalno **nisu izvršeni** Docker build ni SRT integracioni testovi. Na izolovanom GitHub Linux runner-u [CI run #6](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49041277754) je uspešno izgradio gateway i testni peer image, proverio FFmpeg SRT podršku i izvršio 7 test metoda: **7 uspešnih, 0 neuspešnih, 0 preskočenih**, uključujući 11 Stream ID podslučajeva. Testovi potvrđuju primljene bajtove i video/audio tokove kroz `ffprobe`, kao i odbijanje pogrešnog ID-a, CIDR-a, passphrase-a i drugog pozivaoca. CI run #6 se odnosi na commit `dbbe50367c329e09f80ce8c9e725f779a9659c4c`; dodatni test Caller reconnect-a zahteva novu proveru. Redigovana evidencija je u `docs/evidence/phase1a1/ci-summary.md`.

## Otvoreni rizici

Druga nezavisna revizija Phase 0.1 nije bila dostupna u priloženim fajlovima ili granama; pročitana je dostupna INFRA-2 revizija i tekuća INFRA-2.1 dokumentacija. Nisu dokazani disk quota, zasebni DVR/MediaMTX sink i dekodiranje H.264/AAC. Testovi koriste MPEG-2 video/MP2 audio za proveru transporta. Caller reconnect se dodatno proverava. Potrebna je revizija konkurentnih handshake-ova i callback/health sinhronizacije pre pilota.

## Pilot plan

1. Nezavisna revizija i zeleni CI sa sačuvanim logovima bez tajni.
2. Pin digest izgrađenog image-a; pregled konfiguracije i secret mount-a.
3. Na zajedničkom serveru read-only provera kontejnera, slobodnog porta 11020/UDP, filesystem kvote i slobodnog prostora.
4. Tek uz zasebno odobrenje vlasnika servera pripremiti direktorijume samo pod `/srv/kliper-engine-staging/`, jedan loopback pilot i proveriti stvarni source IP u callback-u.
5. Verifikovati AV prijem, odbijanje, shutdown, potrošnju resursa i rollback samo našeg gateway kontejnera. MediaMTX/PostgreSQL ostaju netaknuti.
