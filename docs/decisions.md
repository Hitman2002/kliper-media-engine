# Arhitektonske odluke i otvorene tačke

| ID | Odluka | Razlog / ograničenje |
|---|---|---|
| ADR-001 | Samostalan Engine; Laravel samo opcioni API klijent. | Signal i DVR moraju nastaviti kad Laravel padne. |
| ADR-002 | MediaMTX za internu distribuciju i preview. | Spoljni SRT ingest ima jedinstvenu native gateway granicu; MediaMTX ne odlučuje o identitetu izvora ni o DVR sesiji. |
| ADR-003 | PostgreSQL za konfiguraciju, operacije i evidenciju sesija; bez dodatnog queue servisa na početku. | Transakcije, lock i oporavak; manji operativni trošak. |
| ADR-004 | DVR per session, nezavisan od HLS. | Sprečava mešanje događaja i gubitak snimka kada preview/izlaz padne. |
| ADR-005 | FFmpeg PoC potvrđuje transport, ne ID enforcement. | Za ID kontrolu potreban libsrt callback/integracioni test. |
| ADR-006 | Phase 0 korenski Compose je bio lokalni razvojni skelet. | Istorijska odluka; INFRA-2.1 ga uklanja zbog različitih verzija i rizika pogrešnog starta. |
| ADR-007 | Unified Native SRT Gateway: svaki spoljni SRT ulaz prolazi kroz jedan nezavisni worker po kanalu. Gateway šalje signal zasebno DVR-u i internom MediaMTX-u. | Jedna tačka za Caller/Listener, doslovni Stream ID, ACL, reconnect i vlasništvo sesije; MediaMTX služi samo distribuciji. FastAPI/PostgreSQL ostaju control plane. |
| ADR-008 | INFRA-2.1 staging ostaje na MediaMTX 1.21.2 i PostgreSQL 18.7, oba pinovana digest-om. | To su već pokrenute verzije. PostgreSQL se ne menja bez plana migracije, backup-a i restore testa. Pre ove revizije ova odluka nosila je ID ADR-007. |
| ADR-009 | Korenski Phase 0 Compose primer je uklonjen; aktivni staging koristi samo `staging/compose.smoke.yaml`. | Primer je koristio različite verzije i mogao je navesti na pogrešan deployment. Pre ove revizije ova odluka nosila je ID ADR-008. |
| ADR-010 | Native gateway dobija 11020–11029/UDP, a MediaMTX SRT ostaje bez host mape. | Opseg se koristi tek posle provere konflikata. Pre ove revizije ova odluka nosila je ID ADR-009. |
| ADR-011 | Gateway pilot ima zaseban Compose projekat `kliper-engine-gateway-pilot` i poseban bind root. | Pilot operacije ne smeju birati niti menjati postojeći `kliper-engine-staging`; kontrolni wrapper ima fiksan projekat i spisak komandi. Root pristup i dalje nije izolaciona granica. |
| ADR-012 | SRT Listener rezerviše jednog vlasnika u callback-u, a main thread potvrđuje `accept`; deljeno stanje je zaštićeno mutex-om. | Istovremeni handshake-ovi ne smeju prihvatiti dva izvora ili pomešati payload. Neuspešna rezervacija se oslobađa nakon pada socket-a ili timeout-a. |
| ADR-013 | Pilot distribucioni izlaz koristi zaseban writer proces i ograničen procesno deljen red od 1, 4 ili 8 MiB. Pri prelivanju odbacuje novu poruku, broji bajtove/pakete i beleži diskontinuitet, ali ingest ostaje aktivan. | Spor sink ne sme neograničeno puniti memoriju ni gasiti kanal. Testni fajl zadržava limit bajtova i nakon restarta. Ovo nije DVR; budući DVR sink mora zasebno označiti sesiju nepotpunom pri bilo kom gubitku, u skladu sa ADR-004. |
| ADR-014 | Lokalni MediaMTX izlaz ima svoj 4 MiB bounded queue, writer proces, SRT publish konekciju i metrike, odvojeno od testnog File Sink-a. Publish konekcija se resetuje na granici novog SRT izvora. | Pad ili zastoj distribucije ne sme blokirati ingest i testni File Sink. Granica izvora sprečava da MediaMTX dobije novi MPEG-TS tok sa resetovanim vremenskim oznakama unutar stare publish sesije. Lokalni File Sink nije DVR; ADR-004 i dalje zahteva zasebne recording session-e i status incomplete pri gubitku. |

Otvoreno: RTMPS/HLS pull, codec interoperabilnost, deset simultanih kanala, recording segment finalizacija i Storage Box dostupnost. Phase 0 FFmpeg transportni PoC ne dokazuje Stream ID validaciju; ta provera pripada native gateway-u. Verzije image tagova proveriti i zaključati digest pre deployment-a.
