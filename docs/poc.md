# Lokalni SRT PoC

`poc/srt_poc.py` pokreće FFmpeg sender i receiver na `127.0.0.1` i privremenom UDP portu. Sender generiše sintetički MPEG-2 Video/MP2 MPEG-TS, receiver kopira primljene pakete u privremeni `.ts`, a `ffprobe` potvrđuje video i audio stream. Ne koristi produkcione adrese, kredencijale ni snimke.

Četiri testa: (1) Engine listener / izvor caller bez ID-a, (2) isto sa ID-om, (3) Engine caller / udaljeni sender listener bez ID-a, (4) isto sa ID-om. `streamid` se postavlja samo na Caller URL. Testovi potvrđuju transport i paketizaciju; **ne potvrđuju** da je listener primio ili proverio ID, odbijanje pogrešnog ID-a, retry/reconnect, više istovremenih izvora ili MediaMTX integraciju. Za to su planirani libsrt callback i integracioni testovi u sledećoj fazi.

Pokretanje: `python -m unittest discover -s tests -v`. Očekuje `ffmpeg` i `ffprobe` u PATH, sa libsrt podrškom. Test automatski preskače ako alati nisu dostupni. `KLIPER_POC_PORT` može zadati testni port, inače OS bira slobodan port; port može biti zauzet između izbora i bind-a, pa test tada treba ponoviti. FFmpeg je u ovom okruženju `9.0.2-full_build-www.gyan.dev` sa `--enable-libsrt`. PoC još nije kontejnerizovan.

## Izvršeno 2026-12-12

`python -m unittest discover -s tests -v`: 4/4 uspešno, oko 18 s. Svaki test je potvrdio prijem MPEG-TS i video/audio stream. Prvi probni prolaz je pao zbog načina parsiranja `ffprobe` CSV izlaza; kod je prebačen na JSON i pun skup testova je ponovljen uspešno. Docker Compose nije pokrenut jer Docker daemon nije dostupan.
