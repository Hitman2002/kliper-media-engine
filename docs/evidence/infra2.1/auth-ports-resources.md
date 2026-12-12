# M3/M4/M7/M8 — autorizacija, portovi i resursi

Izvršeno na MediaMTX 1.21.2 sa runtime konfiguracijom u `/srv/kliper-engine-staging/config/mediamtx.yml`. Template i kod su u Git-u, ali dva nasumična password fajla (`root:root`, `0400`) i runtime hash konfiguracija nisu. Runtime config je validiran komandom `/mediamtx --validate-conf=/mediamtx.yml` pre primene. `gateway_publish` ima samo `publish` za `pilot`; `preview_read` samo `read` za `pilot`; oba su IP ograničena na postojeći Kliper media CIDR `172.20.0.0/16`.

`staging/smoke-media.sh` je na projektnoj media mreži potvrdio:

| Proba | Rezultat |
| --- | --- |
| SRT publisher sa pogrešnom lozinkom | Odbijen (`ERROR:PEER`). |
| SRT Caller bez Stream ID-a | Odbijen (`ERROR:PEER`). |
| SRT publisher sa tajnom iz fajla | Prihvaćen, poslat sintetički tok. |
| HLS bez read naloga | HTTP `401`. |
| HLS sa read nalogom | Preuzet MPEG-TS segment; FFprobe video + audio, trajanje `2.166 s`. |

Testni libsrt klijent čita publish tajnu iz montiranog fajla, a `curl` read tajnu iz privremenog `0600` config fajla koji se briše po završetku. Lozinke nisu u Docker/FFmpeg argumentima, Git-u ni redigovanom izlazu. Testni image je izgrađen samo za Kliper iz digest-pinovanog FFmpeg image-a i Alpine paketa `build-base=0.5-r4`, `libsrt-dev=1.5.3-r1`.

Read-only in-memory provera je učitala oba staging secret fajla i uporedila ih sa `docker logs` MediaMTX-a i `docker inspect` metapodacima naša dva kontejnera. Rezultati su `plaintext_secret_in_mediamtx_logs=False` i `plaintext_secret_in_container_metadata=False`; vrednosti tajni nisu ispisane.

Posle uklanjanja mape, runtime `docker compose ps` pokazuje samo `127.0.0.1:18888->8888/tcp` za MediaMTX i bez DB host porta; `ss -H -lun` i Docker publish mape ne sadrže 11020–11029. Svih deset portova je slobodno u trenutku provere, bez javnog otvaranja. Projektna media mreža je bridge sa pinovanim postojećim subnetom `172.20.0.0/16`; drugi Docker network ga ne koristi. Pokušaj `internal: true` nije aktivirao HLS host bind na ovom hostu, pa je vraćen projektni bridge uz MediaMTX autentikaciju. Backend DB mreža ostaje Docker `internal`.

`net.core.rmem_max = 26214400` i `net.core.wmem_max = 26214400` su samo pročitani; sysctl nije menjan. Nakon testova oba servisa su bila `healthy`; runtime `MemorySwap` je jednak `Memory` (1 GiB za MediaMTX, 2 GiB za PostgreSQL). Jedan idle uzorak `docker stats --no-stream` pokazao je MediaMTX `0.00% CPU`, `13.82 MiB / 1 GiB` i PostgreSQL `0.00% CPU`, `27.42 MiB / 2 GiB`. Staging root je oko `64 MiB`; host `/dev/md2` ext4 imao je oko `623 GiB` slobodno pri prvom završnom merenju, oko `620 GiB` pri poslednjoj proveri. GPU test nije rađen; `nvidia-smi` je pokazao `4182 MiB` zauzeća i `0%` trenutne GPU aktivnosti. To su snapshot-i, ne benchmark ili dokaz neprekidnog rada drugih servisa.
