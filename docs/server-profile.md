# INFRA-0 — redigovani profil servera

Datum inventara: 2026-12-12. Metod: read-only SSH komande na namenskom hostu. Identifikatori uređaja, javne adrese, korisnički nalozi Storage Box-a, UUID-ovi i nazivi privatnih snimaka nisu preneti u ovaj dokument. Snapshot nije garancija budućeg stanja. Ništa nije instalirano ili promenjeno na serveru.

## OS i hardver — stvarno provereno

| Provera | Nalaz |
|---|---|
| `hostnamectl`, `/etc/os-release` | Ubuntu 22.04.5 LTS, x86-64; hostname redigovan. |
| `uname -a` | Kernel `5.15.0-198-generic`. |
| `lscpu` | Intel Core i5-13500, 1 socket, 14 fizičkih jezgara, 20 logičkih CPU, max 4,8 GHz. |
| `free -h` | 62 GiB RAM ukupno, oko 58 GiB dostupno u trenutku provere; swap 31 GiB, oko 5,4 GiB zauzeto. |
| `uptime` | Oko 46 dana rada; load average 2,17 / 1,56 / 1,99 u trenutku provere. |

## Diskovi, RAID i podaci — stvarno provereno

`lsblk`, `df -hT`, `findmnt`, `/proc/mdstat` i `mdadm --detail` potvrđuju **dva fizička NVMe diska od približno 1,7 TiB svaki u Linux md RAID1**. `md0` je swap (32 GiB), `md1` je `/boot` (ext3, oko 1 GiB), `md2` je `/` (ext4, oko 1,7 TiB). EFI je na particiji jednog NVMe diska. Sva tri md polja prijavljuju `[UU]`; `md2` je `clean`, 2/2 aktivna uređaja i 0 neuspešnih. RAID1 daje približno kapacitet jednog diska, ne 3,84 TB korisnog prostora, i nije backup.

| Lokacija | Tip | Kapacitet | Zauzeto | Slobodno | Napomena |
|---|---|---:|---:|---:|---|
| `/` | ext4 na `md2` RAID1 | 1,7 TiB | 1014 GiB | 714 GiB | 59% zauzeto; Docker, aplikacije i DVR dele ovaj filesystem. |
| `/boot` | ext3 na `md1` RAID1 | 989 MiB | 347 MiB | 592 MiB | Posebna particija. |
| `/boot/efi` | vfat | 256 MiB | <1 MiB | oko 256 MiB | EFI particija jednog diska; redundansa EFI boot-a nije proverena. |
| `/mnt/storagebox_smb` | CIFS Storage Box | 1,0 TiB | 241 GiB | 784 GiB | Postojeći remote mount; namena, pristupna prava, pouzdanost i restore nisu provereni. |

Vremenski ograničen `du` bez čitanja sadržaja fajlova: `/opt` oko 658 GiB, `/root` oko 132 GiB, `/var` oko 115 GiB, `/home` oko 90 GiB. U `/opt` oko 595 GiB pripada postojećem aplikacionom direktorijumu, a postoje i odvojeni DVR/media direktorijumi; njihova politika čuvanja nije proverena. `/var/lib` zauzima oko 112 GiB. `docker system df` prijavljuje oko 71 GiB image-a i 35 GiB build cache-a, ali to nije potpun obračun svih podataka na disku. Broj inode-ova na `/` je 2% iskorišćen. Ne postoji slobodan, zaseban NVMe za izdvajanje DVR-a bez promene postojećeg RAID rasporeda.

`smartctl` i `nvme` CLI nisu instalirani (`command not found`), pa NVMe SMART, wear, temperatura i media errors **nisu provereni**. Nije izvršena instalacija.

## GPU — stvarno provereno

`nvidia-smi` i `nvidia-smi -q`: NVIDIA RTX 4000 SFF Ada Generation, driver `595.91.07`, 20475 MiB ukupnog framebuffer-a, oko 4182 MiB zauzeto i oko 15839 MiB slobodno u trenutku provere. GPU 56 °C, oko 25–26 W od limita 70 W, encoder/decoder utilization 0% u snapshot-u. Jedan aktivni GPU proces je `tritonserver` (oko 4172 MiB). `nvidia-smi` prikazuje **CUDA Version 13.2 kao maksimum koji driver podržava**. `nvcc --version` potvrđuje **instalirani CUDA Toolkit 11.5.119**. To nisu iste vrednosti.

Host FFmpeg je `7.1.5` sa CUDA/NVENC/NVDEC opcijama. `ffmpeg -encoders` prikazuje `h264_nvenc`, `hevc_nvenc`, `av1_nvenc`; `ffmpeg -decoders` prikazuje CUVID dekodere za AV1, H.264, HEVC i druge kodeke. Ovo je provera dostupnosti build opcija, ne uspešnog transcode-a. [NVIDIA specifikacija GPU-a](https://www.nvidia.com/en-us/products/workstations/rtx-4000-sff/) navodi dva encode i dva decode engine-a, uključujući AV1; realni kapacitet sa postojećim Triton opterećenjem tek treba izmeriti.

## Docker — stvarno provereno

Docker Engine/CLI `29.7.2`, Compose `v5.5.0`, containerd `2.3.4`, cgroup v2, storage driver `overlayfs`, Docker root `/var/lib/docker`. `docker info`: 26 kontejnera, 15 pokrenutih, 11 zaustavljenih; 60 image-a. Postojeća Docker mrežna okruženja i dva named volume-a pripadaju drugim projektima. Pokrenuti su postojeći media, stream-cut, Triton, PostgreSQL i web/API kontejneri; nijedan nije menjan. `nvidia-container-toolkit` i `libnvidia-container1` su `1.20.1`; `nvidia-ctk cdi list` prikazuje GPU CDI uređaj. Docker `Runtimes` navodi `runc`, ne poseban `nvidia` runtime; Docker CDI/GPU pristup u **novom** kontejneru nije testiran. `Live Restore Enabled: false` znači da restart Docker daemon-a može prekinuti rad kontejnera.

## Mreža i portovi — stvarno provereno

Aktivni fizički interfejs je `enp4s0`; `ethtool` i sysfs potvrđuju link **1000 Mb/s full duplex**, iako NIC podržava 2500 Mb/s. Broj javnih adresa i rutiranje nisu tema ovog dokumenta. `ss -lntup` pokazuje javne TCP listenere 22, 80, 443 i nekoliko postojećih aplikacionih portova; loopback TCP uključuje MediaMTX, Triton, bazu i interne web/API servise. UDP su zauzeti 8890 i 10020–10022 od MediaMTX-a, uz prolazne FFmpeg portove. **UDP 11020–11029 nije imao listener u trenutku provere**; nije rađen bind test niti test spoljne dostupnosti. Opseg nije rezervisan.

`ufw status verbose` prijavljuje `inactive`, iako je `ufw` systemd jedinica aktivna. `iptables`/`nft` prikazuju Docker pravila; IPv4 INPUT policy je ACCEPT. Zato se UFW status ne sme tumačiti kao potpuna mrežna zaštita. Postojeći nginx, Docker, SSH i medijski servisi nisu restartovani. Promene firewall-a i otvaranje javnih portova nisu rađeni.

## Neprovereno i rizici

- SMART zdravlje oba NVMe diska i EFI boot redundansa.
- Koji deo postojećih 1014 GiB podataka je moguće obrisati; ništa nije predloženo za brisanje bez vlasnika podataka.
- Storage Box backup integritet, kvota, brzina, retention i restore.
- Stvarna GPU encode/decode funkcija u novom kontejneru, broj paralelnih sesija i uticaj na Triton.
- Dostupnost testnih UDP portova iz spoljne mreže i promenljivost zauzeća portova.
- Promet i ugovorena brzina uplink-a; 2,5 Gb/s NIC trenutno pregovara 1 Gb/s.
