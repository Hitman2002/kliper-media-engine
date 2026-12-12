# Phase 1A.1 — rezultat native SRT gateway-a

Datum: 13.12.2026. Grana: `feature/native-srt-gateway`. Osnova: `a0e974764f60c3f62b78c06599a89761c3c0efa6`.

## Implementirano

Native C/libsrt gateway, JSON konfiguracija, pre-accept Stream ID i IPv4 CIDR provera, Caller/Listener, bind/remote portovi, secret fajl, retry, strukturisani log, libsrt metrike, ograničen MPEG-TS testni izlaz, Dockerfile i izolovani CI integracioni testovi. C izbor je objašnjen u `docs/native-srt-gateway.md`. Konfiguracija nije dodata aktivnom staging Compose-u.

## Izvršene i planirane provere

Lokalni Windows host nema pokrenut Docker daemon. WSL Ubuntu je instaliran ali se ne pokreće jer nije aktivna virtualizaciona platforma. Zbog toga lokalno **nisu izvršeni** Docker build ni SRT integracioni testovi. GitHub Actions na privremenom Linux runner-u pokreće build i testove nakon push-a. Broj uspešnih/neuspešnih/preskočenih testova i CI URL uneti po stvarnom rezultatu. Do tada: uspešnih 0, neuspešnih 0, neizvršenih 5 test metoda (11 Stream ID podslučajeva plus 4 druga testa). Nema dokaza prijema ili odbijanja dok CI ne završi.

## Otvoreni rizici

Druga nezavisna revizija Phase 0.1 nije bila dostupna u priloženim fajlovima ili granama; pročitana je dostupna INFRA-2 revizija i tekuća INFRA-2.1 dokumentacija. Nisu dokazani drugi Caller, Caller ID/no-ID, potpun Caller reconnect, disk quota, zasebni DVR/MediaMTX sink i dekodiranje H.264/AAC. Postojeći testovi koriste MPEG-2 video/MP2 audio za proveru transporta. CI dodatno treba proširiti za ove slučajeve pre nezavisne revizije i pilota.

## Pilot plan

1. Nezavisna revizija i zeleni CI sa sačuvanim logovima bez tajni.
2. Pin digest izgrađenog image-a; pregled konfiguracije i secret mount-a.
3. Na zajedničkom serveru read-only provera kontejnera, slobodnog porta 11020/UDP, filesystem kvote i slobodnog prostora.
4. Tek uz zasebno odobrenje vlasnika servera pripremiti direktorijume samo pod `/srv/kliper-engine-staging/`, jedan loopback pilot i proveriti stvarni source IP u callback-u.
5. Verifikovati AV prijem, odbijanje, shutdown, potrošnju resursa i rollback samo našeg gateway kontejnera. MediaMTX/PostgreSQL ostaju netaknuti.
