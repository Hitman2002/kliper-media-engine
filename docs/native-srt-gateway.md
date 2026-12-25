# Native SRT gateway — Phase 1A.1

## Implementacija i granica

Prva verzija je namenski C proces nad libsrt (od GATEWAY-SEC-1 pinovan 1.5.7 iz izvora, vidi [gateway-sec-1-libsrt.md](gateway-sec-1-libsrt.md); do tada 1.5.3). Direktan C callback i jedan proces po kanalu imaju manje FFI stanja, niti i životnog ciklusa od Go+cgo adaptera; Go control plane nije uslov za ingest. C kod ne implementira SRT protokol. Jedan proces poseduje samo svoj socket, konfiguraciju i ograničen testni izlaz. Nema Docker socket-a, pristupa PostgreSQL-u niti MediaMTX control API-ju.

Konfiguracija je JSON fajl koji sadrži `channel_id`, `enabled`, `mode`, `bind_host`, `bind_port`, `remote_host`, `remote_port`, `stream_id_policy`, `expected_stream_id`, `outgoing_stream_id`, `latency_ms`, `encryption`, `passphrase_file`, `allowed_cidrs`, `reconnect_policy`, `configuration_revision`, `test_output_path`, `max_output_bytes` i `health_path`. Secret je isključivo u montiranom fajlu; procesni argumenti sadrže samo putanju konfiguracije. Za Listener se politika proverava u `srt_listen_callback`, pre `srt_accept`. `disabled` prihvata efektivno prazan ID, `optional` efektivno prazan ili tačan, `required` samo tačan. Odsutan i prazan ID se tretiraju jednako. Konfiguracioni limit je 512 bajtova. Caller šalje samo zaseban `outgoing_stream_id`.

Operativna stanja su Disabled, Starting, Listening, Connecting, Connected, Reconnecting, Stopping, Error. Health JSON sadrži poslednji paket, primljene bajtove, trajanje veze, broj retry pokušaja, RTT, kumulativni broj izgubljenih paketa, trenutni prijemni bitrate, broj odbijenih handshake-ova, poslednji fiksni kod odbijanja, `heartbeat_epoch` i `signal_present`. RTT, loss i bitrate dolaze iz `srt_bstats` na aktivnom socket-u; kada ga nema, vrednosti su nula. Health provera odbija heartbeat stariji od tri sekunde. Callback ne upisuje health ili log; stanje vlasništva socket-a i brojači zaštićeni su mutex-om.

Testni media sink upisuje primljene MPEG-TS bajtove u lokalni fajl, bez transkodovanja. Zaseban proces piše iz ograničenog deljenog reda od 1, 4 ili 8 MiB; pre upisa meri postojeću veličinu fajla, pa `max_output_bytes` važi i nakon restarta procesa. Prelivanje distribucionog reda odbacuje novu poruku i beleži gubitak i diskontinuitet, dok SRT ingest ostaje aktivan. Stvarna greška fajla ili limit bajtova ostaju fatalni za pilot sink. Ovo i dalje nije DVR: ne postoje zasebni DVR i MediaMTX sink, niti session ID. Planirani sink interfejs: `open(channel_id, assignment_generation, session_id)`, `write(packet, arrival_time)`, `flush(discontinuity)`, `close(reason)`. Budući DVR sink mora označiti sesiju nepotpunom ako izgubi podatke. DVR sink nikad ne menja session ID pri reconnect-u.

## Izolovani pilot

`gateway/compose.pilot.yaml` je **predlog**, nije dodat aktivnom staging Compose fajlu i nije deployovan. Pilot koristi poseban Compose projekat `kliper-engine-gateway-pilot` i poseban bind root; `gateway/kliper-pilot-ctl.sh` prihvata samo fiksne operacije za taj projekat. Wrapper zahteva lokalno prisutan image iz odobrenog repozitorijuma po registry digest-u, proverava labelu i zapis odobrenja, i ne gradi niti povlači image. Root nalog i dalje ima puni pristup Docker-u. Potrebni su pregled slobodnog 11020/UDP, provera CIDR-a iz perspektive Docker bridge-a, ownership-a izlaza i provera registry digest-a pre eventualnog pilota. Predloženi prvi host mapping je `127.0.0.1:11020/udp`, bez javne objave. Test je potvrdio da callback na lokalnom bridge-u vidi IP peer kontejnera, a ne `127.0.0.1`; `192.0.2.10/32` u primeru je rezervisana dokumentaciona adresa i mora se zameniti stvarno opaženim i odobrenim izvorom. Image se gradi iz Alpine 3.20.3 digest-a i pinovanih libsrt/jansson paketa u lokalnom/CI okruženju. Container je non-root, read-only, bez dodatnih capabilities, sa CPU 0.5, RAM/swap 256 MiB i rotacijom logova. Healthcheck meri svežinu runtime heartbeat-a, ali ne pravi aktivnu SRT probu.

## Ograničenja

- Samo IPv4 CIDR/host je podržan u ovoj verziji; IPv6 je plan.
- Proces prima samo jedan aktivan izvor. Rezervacija se pravi u libsrt callback-u, a accept je potvrđuje; neuspešna rezervacija se oslobađa po stanju socket-a ili timeout-u. Stres test sa više CPU je potreban pre razmatranja servera.
- Caller retry je eksponencijalan do konfigurisanog maksimuma, bez jitter-a. Listener ostaje vezan tokom prekida izvora.
- Kod ne validira MPEG-TS semantiku; test je potvrđuje preko `ffprobe`.
- Testni fajl ima byte limit i nakon restarta, ali to nije globalna disk kvota. Pilot zahteva stvarnu filesystem kvotu i minimum slobodnog prostora.
- Ovo nije odobren produkcioni deployment niti puna 10-kanalna implementacija.

Upstream reference: [libsrt 1.5.3 API](https://github.com/Haivision/srt/blob/v1.5.3/docs/API/API-functions.md), [Stream ID callback](https://github.com/Haivision/srt/blob/v1.5.3/docs/features/access-control.md), [SRT statistika](https://github.com/Haivision/srt/blob/v1.5.3/docs/API/statistics.md).
