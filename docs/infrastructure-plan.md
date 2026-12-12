# INFRA-0 — predlog izolovanog staging okruženja

Ovo je **predlog**, ništa iz ovog plana nije deployovano. Zasniva se na [proverenom profilu](server-profile.md) i [Trello server kartici](https://trello.com/c/6fnTKafs). Ne menjati postojeći RAID1, mount-ove, firewall, servise ili kontejnere u ovoj fazi.

## Topologija

Jedan namenski Compose project, na primer `kliper-engine-staging`, sa privatnom bridge mrežom i odvojenim imenima volume-a. Minimalni budući servisi: API/control plane, PostgreSQL, MediaMTX, recorder/FFmpeg supervisor i opcioni archive/clip worker iz iste aplikacije. GPU worker je opcion i podrazumevano isključen. Ne dodavati Redis ili druge mikroservise dok operativno merenje ne pokaže potrebu. Nema Docker socket-a u API kontejneru. Management API i PostgreSQL bez javnog bind-a; HLS samo preko autorizovanog reverse proxy-ja kada se odobri. SRT testni UDP portovi 11020–11029 tek nakon posebne mrežne provere i odobrenog otvaranja; trenutno nema javnih portova za novi project.

## Direktorijumi i storage profili

Predlog pod `/srv/kliper-engine-staging/` na postojećem `md2` RAID1: `config/`, `db/`, `dvr/`, `logs/`, `backups/`, `tmp/`. `/srv` je trenutno prazan, ali **nije zaseban disk**. Ove putanje nisu kreirane. Vlasnik procesa i dozvole moraju biti ograničeni; tajne van Git-a i van logova. Koristiti stabilne UUID sesija: `dvr/<session-id>/<segment>`, bez deljenja HLS cache-a i DVR-a. Alternativni NAS mount tek po proveri latencije, semantike fajlova i oporavka.

| Profil | Predlog | Uslov |
|---|---|---|
| `staging-local` | DVR spool na `md2`, početni budžet 100 GiB; samo sintetički/testni signal. | Aplikaciona kvota i retention; ne pretpostavljati da ext4 project quota postoji. |
| `staging-db` | PostgreSQL data na `md2`, početni budžet 10 GiB. | Backup i restore test; odvojiti logove. |
| `staging-logs` | Rotacija, početni budžet 5 GiB. | Bez URL-ova sa tajnama i privatnih snimaka. |
| `staging-backup` | Lokalna privremena kopija, početni budžet 20 GiB. | Off-host kopija pre produkcije; lokalna kopija na istom RAID-u nije disaster recovery. |
| `storagebox-archive` | Samo budući arhivski profil. | Ne koristiti postojeći CIFS mount bez potvrde vlasnika, kvote, dozvola i restore testa. SFTP/rclone i checksum predloženi. |

Ukupan početni staging budžet: 135 GiB, uz trenutnih oko 714 GiB slobodnih. Prag upozorenja: <25% slobodno na `/`; zaustaviti **nove** DVR sesije pre <20% slobodnog prostora, uz kontrolisanu finalizaciju aktivnih snimaka. Ovo su predloženi pragovi, ne implementirane zaštite. Deset ulaza po 8 Mb/s troši približno 36 GB/h, bez output kopija i overhead-a; 100 GiB budžeta nije namenjen dugom čuvanju deset kanala. RAID1 ne povećava kapacitet na 3,84 TB.

## Resursi i monitoring

Početni konzervativni limiti za staging, za naknadnu validaciju: API 1 CPU/1 GiB; PostgreSQL 2 CPU/4 GiB; MediaMTX 2 CPU/2 GiB; recorder/adapter 4 CPU/8 GiB ukupno za pilot; GPU worker 2 CPU/4 GiB RAM i najviše jedan transcode posao. Ovi limiti nisu izmerene potrebe niti čvrsta GPU izolacija. Staging mora imati lower priority od postojećih media servisa. `pids`, ulimit, log rotation i healthcheck definisati pre pokretanja. CPU/DVR stream copy je osnovna putanja i ne sme zavisiti od GPU-a.

Monitoring: per-channel signal/bitrate/gaps, DVR poslednji segment i raspoloživ prostor; CPU/RAM, disk latency/iowait, RAID degraded i NVMe SMART kada alat bude odobren; NIC throughput/drop, SRT RTT/loss; GPU VRAM, temperatura, power, encoder/decoder utilization; queue/retry i archive checksum. Alarm za disk prag, RAID degradaciju, nefinalizovan segment i neuspešan restore. Ne uvoditi monitoring agent na host u INFRA-0.

## Backup i rollback

Pre budućeg deploy-a: backup konfiguracije, DB dump sa proverom restore-a, manifest DVR sesija i checksum arhiviranih segmenata. Kopija mora biti van hosta; postojeći Storage Box ne proglašavati validnim backup-om bez restore testa. Koristiti pinovane image digest-e i verzionisane DB migracije. Rollback: zaustaviti samo staging Compose project, vratiti prethodne image digest-e i DB snapshot uz kompatibilnu migraciju; nikada ne dirati postojeće kontejnere. `main`/produkcioni deploy ostaje odvojen od ove analize.
