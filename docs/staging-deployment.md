# INFRA-1 — staging foundation: priprema i plan primene

**Istorijski INFRA-1 plan.** Njegove komande za DVR, GPU i `source/staging/compose.yaml` nisu korišćene za aktivni staging. Aktuelni operativni fajl je `/srv/kliper-engine-staging/source/compose.smoke.yaml`; trenutno stanje i testovi su u [infra2.1-results.md](infra2.1-results.md). Ne izvršavati komande iz ovog istorijskog plana nad aktivnim serverom.

Status: **konfiguracija pripremljena lokalno; ništa iz ovog plana nije izvršeno na serveru**. Osnova je INFRA-0 commit `1077f0f62d9cb26db81ba965d8419be42210f892`. Projekat je `kliper-engine-staging`; predloženi root je `/srv/kliper-engine-staging`. Nikakav postojeći kontejner, daemon, firewall, RAID ili particija se ne menja.

## Ponovna read-only provera

2026-12-12 preko SSH: `/dev/md2` ext4 i dalje ima oko 714 GiB slobodno; `free -h` oko 58 GiB dostupnog RAM-a; UDP 11020–11029 nisu imali listener, dok su 8890 i 10020–10022 zauzeti. TCP 18888 nije imao listener. Docker mreže i volume-i pripadaju postojećim projektima, nema `kliper-engine-staging` mreže/volume-a. GPU oko 4182 MiB zauzet, `tritonserver` oko 4172 MiB. `/srv/kliper-engine-staging` ne postoji. Port provera je snapshot i mora se ponoviti neposredno pre starta. Spoljna dostupnost nije proverena.

`findmnt` pokazuje `rw,relatime` za `/`, a `tune2fs -l /dev/md2` ne navodi `quota` ni `project` feature. Zbog toga host ext4 trenutno nema spremnu project quota podršku za tvrdi limit po staging direktorijumu. Ne menjati feature/mount opcije postojećeg root filesystema. Rešenje za DVR je opisano u [resource-limits.md](resource-limits.md).

## Pripremljene datoteke

- `staging/compose.yaml`: pinovani MediaMTX 1.21.2, PostgreSQL 18.7 i opcion NVIDIA CUDA 12.8.1 GPU probe, svi sa registry manifest digest-om. Odvojene `media` i `backend` bridge mreže; `backend` je internal. SRT `127.0.0.1:11020/udp`, HLS `127.0.0.1:18888/tcp`; DB nema host port. Image-i se ne povlače dok nema odobrenja.
- `staging/mediamtx.yml`: samo `pilot` path; snimanje isključeno, management API isključen. Ovo ne implementira deset kanala niti bez-ID SRT adapter.
- `staging/preflight.sh`: read-only guard za mount, fizički alociran DVR image, host free, tajnu i portove. Mora proći pre svakog **prvog** staging starta; za restart implementirati zaseban guard koji prihvata već zauzete staging portove.
- `staging/validate_compose.py`: lokalna statička provera pinova, CPU/RAM zbira, loopback portova i Docker socket izolacije.

PostgreSQL 18 koristi data direktorijum pod `/var/lib/postgresql/18/docker`, pa je volume namerno montiran na `/var/lib/postgresql`, prema [zvaničnoj image dokumentaciji](https://github.com/docker-library/docs/blob/master/postgres/content.md). MediaMTX se pokreće kao UID/GID 20050. PostgreSQL zvanični entrypoint pri inicijalizaciji počinje sa root pravima radi vlasništva DB direktorijuma i zatim spušta privilegije; nema Docker socket ili javni DB port. Opcion GPU probe se pokreće kao UID/GID 20050, bez mreže i bez host portova. CDI GPU pristup je dokumentovan u [Docker Compose specifikaciji](https://docs.docker.com/reference/compose-file/container-spec/), ali na ovom stack-u nije još funkcionalno testiran.

## Namenski korisnik i dozvole — plan

Predlog: sistemski `kliper-stage`, UID/GID 20050 (trenutno slobodan prema `getent`), shell `/usr/sbin/nologin`, bez sudo i bez članstva u `docker` grupi. Root vlasništvo za `config/secrets`, `db` i `volumes`; staging korisnik za `dvr`, `logs`, `backups`, `tmp`. Datoteka DB lozinke ostaje `root:root`, mode `0400`, izvan Git-a. Tajna je nova, lokalna za staging. Vlasnik servera treba da potvrdi UID/GID pre primene jer se stanje može promeniti.

## Komande koje bi promenile stanje servera — **nisu izvršene**

Redosled posle odobrenja vlasnika servera. Izvršiti samo nakon nove read-only provere i review-a lokalnog commit SHA. Ovo je precizan operativni plan, ne automatski skript za trenutno izvršavanje.

```bash
set -euo pipefail
# 1. Identitet i putanje; prekini ako je root već zauzet.
test ! -e /srv/kliper-engine-staging
getent passwd 20050 || true
getent group 20050 || true
groupadd --system --gid 20050 kliper-stage
useradd --system --uid 20050 --gid 20050 --home-dir /srv/kliper-engine-staging --shell /usr/sbin/nologin kliper-stage
install -d -o root -g kliper-stage -m 0750 /srv/kliper-engine-staging
install -d -o root -g root -m 0700 /srv/kliper-engine-staging/config/secrets /srv/kliper-engine-staging/db /srv/kliper-engine-staging/volumes
install -d -o kliper-stage -g kliper-stage -m 0750 /srv/kliper-engine-staging/dvr /srv/kliper-engine-staging/logs /srv/kliper-engine-staging/backups /srv/kliper-engine-staging/tmp

# 2. NOVI image fajl. mkfs cilja samo taj fajl, nikada /dev/md* ili /dev/nvme*.
test ! -e /srv/kliper-engine-staging/volumes/dvr-100g.ext4
fallocate -l 100G /srv/kliper-engine-staging/volumes/dvr-100g.ext4
mkfs.ext4 -F -E nodiscard -m 0 /srv/kliper-engine-staging/volumes/dvr-100g.ext4
mount -o loop,nosuid,nodev,noexec /srv/kliper-engine-staging/volumes/dvr-100g.ext4 /srv/kliper-engine-staging/dvr
chown 20050:20050 /srv/kliper-engine-staging/dvr

# 3. Nova staging tajna, nikada produkcioni credential.
umask 077
openssl rand -hex 32 > /srv/kliper-engine-staging/config/secrets/postgres_password
chmod 0400 /srv/kliper-engine-staging/config/secrets/postgres_password

# 4. Preuzimanje TAČNOG pregledanog commit-a u namenski direktorijum.
git clone --branch infra1/staging-foundation --single-branch https://github.com/Hitman2002/kliper-media-engine.git /srv/kliper-engine-staging/source
git -C /srv/kliper-engine-staging/source rev-parse HEAD
# Uporediti rezultat sa punim odobrenim INFRA-1 SHA pre nastavka.

# 5. Read-only guard i izolovani start; nijedan postojeći Compose project se ne dira.
bash /srv/kliper-engine-staging/source/staging/preflight.sh
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/staging/compose.yaml --profile gpu config --quiet
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/staging/compose.yaml pull mediamtx postgres
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/staging/compose.yaml up -d mediamtx postgres
```

Pre pokretanja potvrditi da `df -B1 /` ostavlja ≥300 GiB **posle** fizičke alokacije DVR image-a; preflight to proverava. `mkfs.ext4` formatira samo novokreirani image fajl i `mount` dodaje loop mount; oba su promene stanja i traže odobrenje. Nema trajnog `/etc/fstab` unosa u ovoj fazi. Compose ima `restart: "no"`, pa pri reboot-u neće samostalno pisati u nemontirani DVR direktorijum. Kasnije treba dizajnirati systemd mount/service dependency pre automatskog starta.

`docker compose pull`, `up`, GPU container start, `git clone`, korisnik, direktorijumi, image, tajna i mount su **sve planirane promene**, ne izvršeni testovi. Sva javna izlaganja ostaju zatvorena. Eventualni eksterni UDP test tek posle posebne odluke o mreži.
