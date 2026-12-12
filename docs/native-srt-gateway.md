# Native SRT gateway — Phase 1A.1

## Implementacija i granica

Prva verzija je namenski C proces nad libsrt 1.5.3. Direktan C callback i jedan proces po kanalu imaju manje FFI stanja, niti i životnog ciklusa od Go+cgo adaptera; Go control plane nije uslov za ingest. C kod ne implementira SRT protokol. Jedan proces poseduje samo svoj socket, konfiguraciju i ograničen testni izlaz. Nema Docker socket-a, pristupa PostgreSQL-u niti MediaMTX control API-ju.

Konfiguracija je JSON fajl koji sadrži `channel_id`, `enabled`, `mode`, `bind_host`, `bind_port`, `remote_host`, `remote_port`, `stream_id_policy`, `expected_stream_id`, `outgoing_stream_id`, `latency_ms`, `encryption`, `passphrase_file`, `allowed_cidrs`, `reconnect_policy`, `configuration_revision`, `test_output_path`, `max_output_bytes` i `health_path`. Secret je isključivo u montiranom fajlu; procesni argumenti sadrže samo putanju konfiguracije. Za Listener se politika proverava u `srt_listen_callback`, pre `srt_accept`. `disabled` prihvata efektivno prazan ID, `optional` efektivno prazan ili tačan, `required` samo tačan. Odsutan i prazan ID se tretiraju jednako. Konfiguracioni limit je 512 bajtova. Caller šalje samo zaseban `outgoing_stream_id`.

Operativna stanja su Disabled, Starting, Listening, Connecting, Connected, Reconnecting, Stopping, Error. Health JSON sadrži poslednji paket, primljene bajtove, trajanje veze, broj retry pokušaja, RTT, kumulativni broj izgubljenih paketa, trenutni prijemni bitrate i broj odbijenih handshake-ova. RTT, loss i bitrate dolaze iz `srt_bstats` na aktivnom socket-u; kada ga nema, vrednosti su nula. Razlog odbijanja ide u strukturisani log kao fiksni kod, bez Stream ID-a ili adrese. Health fajl ne sadrži poslednji razlog; za sada ga daje događaj u logu.

Testni media sink upisuje primljene MPEG-TS bajtove u lokalni fajl, bez transkodovanja. Upis je neblokirajući i ograničen na `max_output_bytes` po procesu, ali izlazna arhitektura još nije završena: ne postoje zasebni DVR i MediaMTX sink, queue ni prenos backpressure događaja. Planirani sink interfejs: `open(channel_id, assignment_generation, session_id)`, `write(packet, arrival_time)`, `flush(discontinuity)`, `close(reason)`; svaki sink ima zaseban ograničen red i politiku prelivanja, pri čemu DVR pad ne prekida preview i obrnuto. DVR sink nikad ne menja session ID pri reconnect-u.

## Izolovani pilot

`gateway/compose.pilot.yaml` je **predlog**, nije dodat aktivnom staging Compose fajlu i nije deployovan. Potrebni su pregled slobodnog 11020/UDP, provera CIDR-a iz perspektive Docker bridge-a, pilot secret mount-a, ownership-a izlaza i provera hash-a image-a. Predloženi prvi host mapping je `127.0.0.1:11020/udp`, bez javne objave. Bridge NAT može promeniti izvor koji callback vidi; `127.0.0.1/32` u primeru nije garantovano ispravan za bridge i mora se proveriti u pilotu. Image se gradi iz Alpine 3.20.3 digest-a i pinovanih libsrt/jansson paketa; lokalni tag build-a mora se zameniti digest-om pre deployment-a. Container je non-root, read-only, bez dodatnih capabilities, sa CPU 0.5, RAM/swap 256 MiB i rotacijom logova. Healthcheck čita runtime state, ali trenutno ne meri svežinu health fajla niti pravi aktivnu SRT probu.

## Ograničenja

- Samo IPv4 CIDR/host je podržan u ovoj verziji; IPv6 je plan.
- Proces prima samo jedan aktivan izvor. Preopterećenje ili neuspešan handshake koji zauzme `active` pre accept-a zahteva proveru pod stvarnim testom.
- Caller retry je eksponencijalan do konfigurisanog maksimuma, bez jitter-a. Listener ostaje vezan tokom prekida izvora.
- Kod ne validira MPEG-TS semantiku; test je potvrđuje preko `ffprobe`.
- Testni fajl ima byte limit po procesu, ne globalnu disk kvotu. Pilot zahteva stvarnu filesystem kvotu i minimum slobodnog prostora.
- Ovo nije odobren produkcioni deployment niti puna 10-kanalna implementacija.

Upstream reference: [libsrt 1.5.3 API](https://github.com/Haivision/srt/blob/v1.5.3/docs/API/API-functions.md), [Stream ID callback](https://github.com/Haivision/srt/blob/v1.5.3/docs/features/access-control.md), [SRT statistika](https://github.com/Haivision/srt/blob/v1.5.3/docs/API/statistics.md).
