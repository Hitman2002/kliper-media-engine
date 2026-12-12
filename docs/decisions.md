# Arhitektonske odluke i otvorene tačke

| ID | Odluka | Razlog / ograničenje |
|---|---|---|
| ADR-001 | Samostalan Engine; Laravel samo opcioni API klijent. | Signal i DVR moraju nastaviti kad Laravel padne. |
| ADR-002 | MediaMTX za protokolarni fan-out i preview; FFmpeg/libsrt adapter za specifični SRT. | MediaMTX dokumentuje Stream ID rutiranje; bez-ID po namenskom portu i doslovna ID politika zahtevaju adapter. |
| ADR-003 | PostgreSQL za konfiguraciju, operacije i evidenciju sesija; bez dodatnog queue servisa na početku. | Transakcije, lock i oporavak; manji operativni trošak. |
| ADR-004 | DVR per session, nezavisan od HLS. | Sprečava mešanje događaja i gubitak snimka kada preview/izlaz padne. |
| ADR-005 | FFmpeg PoC potvrđuje transport, ne ID enforcement. | Za ID kontrolu potreban libsrt callback/integracioni test. |
| ADR-006 | Compose primer ostaje lokalni razvojni skelet. | Nema Docker daemon-a u trenutnom okruženju; nema produkcionog deploy-a. |

Otvoreno: testirati MediaMTX source bez ID-a, RTMPS/HLS pull, codec interoperabilnost, lokalni bind Caller porta, deset simultanih kanala, libsrt callback za optional/required, ponašanje FFmpeg pri reconnect-u, recording segment finalizaciju i Storage Box dostupnost. Verzije image tagova proveriti i zaključati digest pre implementacionog deploy-a.
