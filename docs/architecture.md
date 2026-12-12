# Arhitektura — Phase 0

## Granice i topologija

Trello [EPIC](https://trello.com/c/edCc9KGI) traži samostalan Engine sa 10 nezavisnih kanala. Predlog je **jedan control plane + jedan media proces/supervisor + PostgreSQL**, bez queue servisa u početku. MediaMTX obezbeđuje protokolarni fan-out i HLS preview tamo gde je podržan. FFmpeg/libsrt adapter obezbeđuje namenski SRT port za kanale bez Stream ID-a, Caller ulaze/izlaze i po potrebi remux. Recorder supervisor je odvojen od API procesa da restart API-ja ne prekine DVR. Worker za arhivu i klipove može biti poseban proces iste aplikacije, uz poslove u PostgreSQL bazi; queue se uvodi tek kada merenje pokaže potrebu.

```text
enkoderi/udaljeni izvori -> SRT adapter ili MediaMTX -> interni path po kanalu
                                                   |-> HLS preview
                                                   |-> nezavisni izlazi
                                                   `-> recorder -> session storage -> archive worker
admin / opcioni Laravel -> /api/v1 -> PostgreSQL -> reconciler -> media/recorder
```

Control plane čuva željeno stanje i konfiguraciju. Reconciler ima ekskluzivni lock po kanalu, poredi željeno i opaženo stanje i pokreće/zaustavlja adaptere bez shell interpolacije. MediaMTX Control API je samo na privatnoj mreži. Nema Docker socket-a u API kontejneru. Za izolaciju procesa u narednoj fazi supervisor može pokretati FFmpeg kao child procese sa argument listom i ograničenjima resursa; treba izmeriti CPU, RAM i ponašanje pri padu.

## Deset kanala

**INFRA-2.1 odluka za zajednički server:** budući native gateway listener portovi su 11020–11029/UDP, po jedan po kanalu i tek posle provere konflikata. Raniji predlog 10020–10029 ispod je istorijski i ne važi za ovaj server: 10020–10022 koristi drugi projekat. MediaMTX SRT 8890 nije objavljen na hostu, već je dostupan samo na projektnoj `kliper-engine-staging_media` mreži. Ta bridge mreža nije označena Docker opcijom `internal`, jer na ovom hostu ta opcija nije aktivirala potrebni HLS loopback bind `127.0.0.1:18888`.

Kanali imaju stabilne UUID i slot 1–10. Podrazumevani listener portovi 10020–10029/UDP su predlog, ne hardkodirano pravilo. Svaki listener rezerviše jedinstven `(bind_address, udp_port)`; wildcard bind se sukobljava sa konkretnom adresom na istom portu. Caller koristi `remote_host:remote_port`; lokalni port je opcioni i obično ga bira OS. Deset nezavisnih FFmpeg adaptera daju po jedan port za deset listener kanala bez ID-a. ID-kanali mogu koristiti zajednički MediaMTX SRT port uz njegov `publish:<path>` format ili namenski adapter kada treba doslovna/obavezna vrednost ID-a. Mešoviti režimi se konfigurišu po kanalu. SRT izlazi imaju svoju konekciju i retry stanje.

Bez-ID listener je **isključivo jedan kanal po portu**. FFmpeg listener po ovom PoC-u prima jednu vezu, ali ne potvrđuje identitet pozivaoca; mrežni allowlist i SRT passphrase su obavezni za nezaštićenu mrežu. `optional` ID zahteva adapter koji može pročitati ID i proveriti njegovu vrednost (libsrt listen callback); običan FFmpeg CLI to ne sprovodi. Do tada `optional` i `required` sa proizvoljnom vrednošću ostaju plan, ne implementirana funkcija.

## DVR i oporavak

Globalna politika `auto|manual|off`; override kanala `inherit|auto|manual|off`. Assignment vezuje kanal za spoljašnji event ID i generaciju; recording session dobija zaseban UUID i putanju `storage_profile/session_id/`. Segment se registruje tek nakon atomskog finalizovanja, sa checksum-om, vremenom, diskontinuitetom i archive statusom. HLS cache nije izvor DVR-a. Reconnect zadržava session ID, upisuje prekid i nastavlja novim segmentom. Pri restartu reconciler čita nezavršene sesije, proverava fajlove i procese, beleži prekid i nastavlja istu sesiju ili je eksplicitno zatvara ako assignment više ne važi. Pre-roll samo iz segmenta iste generacije assignment-a.

Storage profil je odobren mount, ne korisnički host path. Lokalni spool, kvota, minimum slobodnog prostora i retention su uslov za aktivaciju DVR-a. Storage Box arhiva ide asinhrono preko SFTP/rclone, sa ponavljanjem i checksum potvrdom; ne briše se jedina kopija. Nema potvrđene Storage Box dostupnosti u Phase 0.

## Mreža i bezbednost

Samo odobreni ingest UDP/TCP i autorizovani playback endpointi su javni. Management API, PostgreSQL i MediaMTX API ostaju privatni; TLS terminira reverse proxy. Admin, operator i read-only uloge, servisni token ili mTLS za Laravel, audit svake promene i potpisani webhook su deo sledeće implementacione faze. Udaljene URL-ove treba ograničiti po DNS/IP politici i ponovo proveriti nakon rezolucije radi SSRF zaštite. Passphrase i kredencijali idu kroz secret store/mount; ne u URL koji se loguje. Port promena zahteva firewall/Compose mapu ili unapred odobren raspon.

## Kapacitet i roll-out

Deset kanala je funkcionalni cilj, a ne potvrđen kapacitet. Potrebni su load/soak testovi sa stvarnim bitrate-om, mešovitim Caller/Listener režimima, DVR-om i više izlaza. Migracija tek kasnije: paralelni pilot na testnim portovima, provera arhiva i rollback. Ovaj repo nema pristup postojećem Laravel kodu, pa Trello napomene o rutama 10025–10027 i seed playback-u nisu potvrđene analizom koda.
