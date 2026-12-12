# Arhitektonske odluke i otvorene tačke

| ID | Odluka | Razlog / ograničenje |
|---|---|---|
| ADR-001 | Samostalan Engine; Laravel samo opcioni API klijent. | Signal i DVR moraju nastaviti kad Laravel padne. |
| ADR-002 | MediaMTX za protokolarni fan-out i preview; FFmpeg/libsrt adapter za specifični SRT. | MediaMTX dokumentuje Stream ID rutiranje; bez-ID po namenskom portu i doslovna ID politika zahtevaju adapter. |
| ADR-003 | PostgreSQL za konfiguraciju, operacije i evidenciju sesija; bez dodatnog queue servisa na početku. | Transakcije, lock i oporavak; manji operativni trošak. |
| ADR-004 | DVR per session, nezavisan od HLS. | Sprečava mešanje događaja i gubitak snimka kada preview/izlaz padne. |
| ADR-005 | FFmpeg PoC potvrđuje transport, ne ID enforcement. | Za ID kontrolu potreban libsrt callback/integracioni test. |
| ADR-006 | Phase 0 korenski Compose je bio lokalni razvojni skelet. | Istorijska odluka; INFRA-2.1 ga uklanja zbog različitih verzija i rizika pogrešnog starta. |
| ADR-007 | INFRA-2.1 staging ostaje na MediaMTX 1.21.2 i PostgreSQL 18.7, oba pinovana digest-om. | To su već pokrenute verzije. MediaMTX probe sa ID-om, bez ID-a i autorizacijom ponavljaju se na 1.21.2. PostgreSQL 18.7 se ne menja bez plana migracije, backup-a i restore testa. |
| ADR-008 | Korenski Phase 0 Compose primer je uklonjen; aktivni staging koristi samo `staging/compose.smoke.yaml`. | Primer je koristio MediaMTX 1.22.1/PostgreSQL 17.6 i mogao je navesti na pogrešan deployment. `staging/compose.yaml` je neaktivni INFRA-1 DVR/GPU plan. |
| ADR-009 | Native gateway dobija 11020–11029/UDP, a MediaMTX SRT ostaje bez host mape. | Host SRT mapiranje je prvo provereno u INFRA-2.1, pa uklonjeno. HLS preview je loopback TCP 18888. Projektni media bridge dopušta taj host bind; `internal: true` ga na ovom hostu nije aktivirao. |

Otvoreno: testirati MediaMTX source bez ID-a, RTMPS/HLS pull, codec interoperabilnost, lokalni bind Caller porta, deset simultanih kanala, libsrt callback za optional/required, ponašanje FFmpeg pri reconnect-u, recording segment finalizaciju i Storage Box dostupnost. Verzije image tagova proveriti i zaključati digest pre implementacionog deploy-a.
