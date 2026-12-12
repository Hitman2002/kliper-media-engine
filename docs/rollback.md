# INFRA-1 — rollback plan za budući staging start

Status: plan; na serveru nema novog staging korisnika, direktorijuma, volume-a, mreže ni kontejnera. Nema potrebe za rollback-om sada. Koraci važe samo ako vlasnik odobri primenu.

## Prekid pre starta

Ako preflight, port, free-space ili UID/GID provera ne prođe: **ne pokretati Compose**. Ne uklanjati niti menjati postojeće kontejnere. Dokumentovati razlog i ponovo pregledati plan. Ako je novi loop image već pripremljen, ostaviti ga netaknutim do potvrde da nema korisnih podataka i odvojenog odobrenja za uklanjanje.

## Zaustavljanje samo staging-a

```bash
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/staging/compose.yaml --profile gpu down
docker ps -a --filter label=com.docker.compose.project=kliper-engine-staging
docker network ls
findmnt /srv/kliper-engine-staging/dvr
```

`down` ne koristi `-v` i ne briše persistentne volume-e. Pokreće se samo nad preciznim Compose project name-om. Ne koristiti `docker system prune`, `docker volume prune`, `docker network prune` ili globalni Docker restart. Postojeće produkcione projekate ne dirati.

Ako je mount zdrav i nakon zaustavljanja nema procesa koji ga koriste, `umount /srv/kliper-engine-staging/dvr` je zasebna promena stanja koja zahteva proveru i odobrenje. Ne brisati DVR image, DB, logove, backup ili tajnu tokom inicijalnog rollback-a. Sačuvati Git SHA, image digest-e, `docker compose ps`, greške i `df`/`findmnt` rezultat za analizu. Ponovni start tek nakon uklanjanja uzroka i novog preflight-a.

## Oporavak posle reboot-a

Compose servisi imaju `restart: "no"`, pa neće automatski pisati u nenamontiran DVR direktorijum. Vlasnik prvo proverava RAID i root free space, zatim loop image/mount, pa read-only preflight i tek onda ručno pokreće staging. Trajan systemd mount dependency i restore test su sledeći, posebno odobreni koraci.
