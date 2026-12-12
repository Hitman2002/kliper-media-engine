# Protokolarna matrica i proverena ograničenja

Status: **PoC** = lokalno izvršeno; **dokumentovano** = potvrđeno upstream dokumentacijom, nije integraciono testirano; **plan** = predlog za narednu fazu.

| Input | Režim | Output | Status | Napomena |
|---|---|---|---|---|
| SRT MPEG-TS | Caller/Listener, bez ID | lokalni MPEG-TS fajl | PoC | Oba smera iniciranja veze; bez autentikacije/ID provere. |
| SRT MPEG-TS | Caller/Listener, sa ID | lokalni MPEG-TS fajl | transportni PoC | Caller šalje ID; FFmpeg CLI ne potvrđuje da ga listener čita/validira. |
| Spoljni SRT | gateway Caller/Listener; ID disabled/optional/required | nezavisni DVR i interni MediaMTX sink | implementacija Phase 1A.1 | Svi spoljni SRT ulazi prolaze kroz native gateway; MediaMTX ne autentikuje izvor za Engine. |
| SRT | Caller prema udaljenom listener-u | interni path/HLS | gateway plan/integracija | Native gateway poziva udaljeni listener, sa nezavisnim outgoing Stream ID-om. |
| RTMP/RTMPS | publish ili pull | HLS/SRT/RTSP | dokumentovano | RTMPS i codec matrica zahtevaju integracioni test. |
| HLS | pull | HLS/ostalo | plan | Ne prihvatati kao P0 dok se ne potvrde source, latencija i codec podrška. |
| RTSP | publish/pull | HLS/SRT/RTMP | P1, dokumentovano u MediaMTX | Test transporta i kodeka. |
| UDP MPEG-TS | unicast/multicast | SRT/HLS | P1 | FFmpeg adapter, mrežni test. |
| WebRTC | pregled | browser | P1 | ICE/TURN i codec test. |
| RIST | ulaz/izlaz | drugi protokoli | samo po potrebi | FFmpeg build zavisan. |

Jedan input može imati više output konekcija. Za svaki izlaz zaseban retry i status; kopiranje paketa (`-c copy`) samo kada transport i kodek to dopuštaju. HLS preview je odvojen od DVR. Osnovni interoperabilni profil za pilot je MPEG-TS + H.264/AAC; HEVC, Opus, AC-3 i drugi kodeci zahtevaju test za svaki izlaz. Transcode je opcioni profil sa zasebnim merenjem resursa.

## Ograničenja backend-a

- [MediaMTX SRT publish](https://mediamtx.org/docs/publish/srt-clients) i [SRT read](https://mediamtx.org/docs/read/srt) primeri traže Stream ID za akciju i path. Direktan bez-ID publish u imenovani path nije dokumentovan; zato se ne oslanjamo na tu mogućnost. [SRT source](https://mediamtx.org/docs/publish/srt-cameras-and-servers) podržava pull iz udaljenog SRT listener-a.
- [MediaMTX protokoli](https://mediamtx.org/docs/features/publish-and-read) dozvoljavaju različite ingest i read protokole, ali to ne garantuje kompatibilnost svakog kodeka. [MediaMTX recording](https://mediamtx.org/docs/features/record) podržava fMP4/MPEG-TS segmente; path šablon sadrži `%path`, ali nema ugrađen session ID i assignment semantiku koju ovaj proizvod traži. Zato session izolacija i arhiva pripadaju Engine-u.
- [FFmpeg SRT opcije](https://ffmpeg.org/ffmpeg-protocols.html#srt) uključuju `mode`, `streamid`, `latency` u mikrosekundama, `connect_timeout` u milisekundama i `listen_timeout` u mikrosekundama. API/UI milisekunde se konvertuju pažljivo i testiraju. FFmpeg CLI ne pruža deklarativno `required/optional` pravilo za ID na listener-u.
- [libsrt Stream ID](https://github.com/Haivision/srt/blob/master/docs/features/access-control.md) šalje Caller, a listener callback može da ga proveri pre prihvatanja konekcije. Konfiguracija ograničava UTF-8 vrednost na 512 bajtova. Bez-ID nema automatsku identifikaciju kanala; prazan i odsutan ID se tretiraju jednako.
