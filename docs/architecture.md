# Arhitektura Kliper Media Engine-a

Engine samostalno upravlja kanalima, portovima, procesima i protokolima za prijem i distribuciju. Prikuplja statistiku signala i upravlja snimanjem, lokacijama snimaka i arhivom. Njegov administrativni panel i glavna Kliper aplikacija koriste isti [REST API](api-contract.md). Panel mora ostati funkcionalan bez glavne aplikacije.

Glavna Kliper aplikacija dobija Live i DVR HLS URL-ove preko API-ja. Njen player učitava plejliste i segmente direktno sa autorizovanog HLS endpointa. Izdvajanje i eksport klipova, sečenje, montaža, video editor i korisnički video projekti u potpunosti pripadaju glavnoj aplikaciji. [Razvojni plan](roadmap.md) odvaja postojeći lokalni pipeline od ciljne arhitekture.

## Ciljna topologija

Trello [EPIC](https://trello.com/c/edCc9KGI) traži samostalan Engine sa 10 nezavisnih kanala. Predlog je **FastAPI control plane + PostgreSQL + jedan native SRT gateway worker po kanalu + interni MediaMTX**, bez queue servisa u početku. Svi spoljni SRT ulazi prolaze kroz gateway. Gateway proverava Stream ID i izvor, pa deli MPEG-TS u dva nezavisna izlazna toka: DVR i MediaMTX. MediaMTX obezbeđuje internu distribuciju i HLS preview. Recorder supervisor je odvojen od API procesa da restart API-ja ne prekine DVR.

```text
enkoderi/udaljeni izvori -> native SRT gateway (1 worker/kanal)
                                  |-> DVR sink -> session storage -> archive worker
                                  `-> MediaMTX sink -> interni path -> HLS/izlazi
panel Engine-a / glavna Kliper aplikacija -> /api/v1 -> PostgreSQL -> reconciler -> media/recorder
player -> Live HLS po kanalu -> MediaMTX
player -> DVR HLS po sesiji -> finalizovani segmenti te sesije
```

Control plane čuva željeno stanje i konfiguraciju. Reconciler ima ekskluzivni lock po kanalu, poredi željeno i opaženo stanje i pokreće/zaustavlja adaptere bez shell interpolacije. MediaMTX Control API je samo na privatnoj mreži. Nema Docker socket-a u API kontejneru. Native gateway već radi kao zaseban proces po kanalu; budući supervisor upravlja njegovim životnim ciklusom. FFmpeg ostaje alat za ciljane transcode ili adapter poslove tek kada faza to zahteva, uz zasebna CPU/RAM merenja.

**Phase 1A.2 lokalna realizacija:** jedan native gateway prosleđuje originalne MPEG-TS poruke u dva nezavisna bounded reda: testni File Sink i autentifikovani MediaMTX SRT publish. Svaki izlaz ima svoj writer i svoje brojače. File Sink služi samo testu i nije DVR. Na početku sledećeg izvora gateway resetuje MediaMTX publish konekciju, da se tokovi sa resetovanim vremenskim oznakama ne spajaju u istu HLS sesiju. Lokalni Compose projekat `kliper-engine-dev` i loopback HLS preview opisani su u [local-media-pipeline.md](local-media-pipeline.md); nema produkcionog deploy-a.

## Deset kanala

**INFRA-2.1 odluka za zajednički server:** budući native gateway listener portovi su 11020–11029/UDP, po jedan po kanalu i tek posle provere konflikata. Raniji predlog 10020–10029 ispod je istorijski i ne važi za ovaj server: 10020–10022 koristi drugi projekat. MediaMTX SRT 8890 nije objavljen na hostu, već je dostupan samo na projektnoj `kliper-engine-staging_media` mreži. Ta bridge mreža nije označena Docker opcijom `internal`, jer na ovom hostu ta opcija nije aktivirala potrebni HLS loopback bind `127.0.0.1:18888`.

Kanali imaju stabilne UUID i slot 1–10. Na ovom serveru predloženi listener portovi su 11020–11029/UDP, po jedan worker/kanal; nisu hardkodirano pravilo. Svaki listener rezerviše jedinstven `(bind_address, udp_port)`; wildcard bind se sukobljava sa konkretnom adresom na istom portu. Caller koristi `remote_host:remote_port`; lokalni port je nezavisan i može biti nula za izbor OS-a. Stream ID je proizvoljna vrednost koju šalje Caller, bez MediaMTX sintakse. Listener politike su disabled (samo efektivno prazno), optional (prazno ili tačno) i required (samo tačno). Provera se vrši u libsrt listen callback-u pre prihvatanja. SRT izlazi imaju svoju konekciju i retry stanje.

Bez-ID listener je **isključivo jedan kanal po portu**. Phase 0 FFmpeg PoC potvrđuje samo transport, a ne identitet pozivaoca ili proveru ID-a. Gateway odbija drugog aktivnog izvora i primenjuje CIDR allowlist. SRT passphrase je zasebna zaštita, učitana iz fajla. Odsutan i prazan ID mogu biti nerazlučivi u libsrt callback-u i tretiraju se kao efektivno prazni.

## Live i DVR tokom istog prenosa

Live URL prati aktuelni signal kanala. DVR URL ostaje vezan za jedan `session_id` čak i kada kanal dobije novu dodelu. Gledalac koji se vrati na početak utakmice dok traje drugo poluvreme čita već snimljene segmente. Snimanje i Live preview se za to vreme nastavljaju nezavisno.

Za pouzdanu DVR reprodukciju važe sledeća pravila.

1. Plejlista uključuje samo završene i čitljive segmente tražene sesije, uređene po rednom broju. Svako osvežavanje mora vratiti konzistentnu verziju plejliste. Segment koji se još upisuje ostaje nevidljiv.
2. Tokom snimanja plejlista raste u okviru raspoloživog perioda čuvanja. Redni brojevi segmenata ostaju stabilni. Privremeni prekid izvora ne zatvara plejlistu. Nastavak posle prekida označava se sa `#EXT-X-DISCONTINUITY`.
3. Tek po završetku sesije i obradi poslednjeg dostupnog segmenta dodaje se `#EXT-X-ENDLIST`. Ako je deo snimka izgubljen, stanje sesije mora prikazati gubitak.
4. Pristup se proverava i za plejlistu i za segmente. Posle promene događaja ili isteka čuvanja nema preusmeravanja na drugi snimak ili Live sadržaj. Ova pravila važe i pri čitanju iz arhive.

## DVR i oporavak

Globalna politika `auto|manual|off`; override kanala `inherit|auto|manual|off`. Assignment vezuje kanal za spoljašnji event ID i generaciju; recording session dobija zaseban UUID i putanju `storage_profile/session_id/`. Segment se registruje tek nakon atomskog finalizovanja, sa checksum-om, vremenom, diskontinuitetom i archive statusom. HLS cache nije izvor DVR-a. Reconnect zadržava session ID, upisuje prekid i nastavlja novim segmentom. Pri restartu reconciler čita nezavršene sesije, proverava fajlove i procese, beleži prekid i nastavlja istu sesiju ili je eksplicitno zatvara ako assignment više ne važi. Pre-roll samo iz segmenta iste generacije assignment-a.

Storage profil je odobren mount, ne korisnički host path. Lokalni spool, kvota, minimum slobodnog prostora i retention su uslov za aktivaciju DVR-a. Storage Box arhiva ide asinhrono preko SFTP/rclone, sa ponavljanjem i checksum potvrdom; ne briše se jedina kopija. Nema potvrđene Storage Box dostupnosti u Phase 0.

## Mreža i bezbednost

Samo odobreni ingest UDP/TCP i autorizovani playback endpointi su javni. Management API, PostgreSQL i MediaMTX API ostaju privatni; TLS terminira reverse proxy. Admin, operator i read-only uloge, servisni token ili mTLS za Laravel, audit svake promene i potpisani webhook su deo sledeće implementacione faze. Udaljene URL-ove treba ograničiti po DNS/IP politici i ponovo proveriti nakon rezolucije radi SSRF zaštite. Passphrase i kredencijali idu kroz secret store/mount; ne u URL koji se loguje. Port promena zahteva firewall/Compose mapu ili unapred odobren raspon.

## Kapacitet i roll-out

Deset kanala je funkcionalni cilj, a ne potvrđen kapacitet. Potrebni su load/soak testovi sa stvarnim bitrate-om, mešovitim Caller/Listener režimima, DVR-om i više izlaza. Migracija tek kasnije: paralelni pilot na testnim portovima, provera arhiva i rollback. Ovaj repo nema pristup postojećem Laravel kodu, pa Trello napomene o rutama 10025–10027 i seed playback-u nisu potvrđene analizom koda.

## Phase 1B.2.4 · Jedan laboratorijski Listener

![Sistemski slot 01](diagrams/phase1b24.svg)

[Mermaid](diagrams/phase1b24.mmd) · [ADR-022](adr-phase1b2-supervisor.md) · [Ograničenja verifikacije](phase1b2.4-results.md). Procesni put iza Worker-a se testira sa dvojnikom. Javni lifecycle ostaje 501.
