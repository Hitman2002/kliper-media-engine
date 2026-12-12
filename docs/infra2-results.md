# INFRA-2 — prvi izolovani staging deployment

Datum: 2026-12-12. Grana: `infra2/first-staging-deployment`, osnova `542f813a799ee7663421cfeaaa69c28740968a28`. Vlasnik je u zadatku odobrio samo Kliper staging resurse. Ovaj dokument opisuje stvarno izvršene korake, ne produkcioni deployment.

## Izvršeno

- Pre starta ponovljene su read-only provere hosta: `/dev/md2` ext4 imao je oko 714 GiB slobodno; UDP 11020–11029 i TCP 18888 bili su slobodni; GPU je koristio oko 4182 MiB. Sačuvan je `StartedAt` i `RestartCount` za svih 26 postojećih kontejnera.
- Napravljeni su samo `/srv/kliper-engine-staging/{config/secrets,db,tmp,source}` i nova lokalna DB tajna, `root:root` sa dozvolom `0400`. Tajna nije kopirana u Git. Nisu napravljeni DVR image, mount, namenski korisnik niti GPU resurs.
- Kopirani su pregledani Compose, MediaMTX i smoke fajlovi u `source/`; SHA-256 svih pet operativnih fajlova je ponovo upoređen sa lokalnim nakon finalnih izmena i svi su se poklopili. Server nije mogao anonimno da klonira GitHub repozitorijum, pa je korišćen SCP. `smoke-preflight.sh` i `docker compose config --quiet` prošli su pre starta.
- Povučena su samo dva pinovana servisna image-a i pokrenuti `mediamtx` i `postgres` sa project name-om `kliper-engine-staging`. Za sintetički signal povučen je zaseban pinovani FFmpeg image `bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95`; privremeni sender je uklonjen posle testa.
- Kreirane su samo mreže `kliper-engine-staging_media`, `kliper-engine-staging_backend` i volume `kliper-engine-staging_db_data`. Backend mreža je `internal`; DB nema host port. Host portovi su samo `127.0.0.1:11020/udp` i `127.0.0.1:18888/tcp`. Nema Docker socket mounta.

## Testovi — stvarno izvršeni

Glavne komande izvršene na serveru (putanja je stvarna staging putanja; `scp` je izvršen sa lokalnog računara):

```bash
bash /srv/kliper-engine-staging/source/smoke-preflight.sh
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/compose.smoke.yaml config --quiet
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/compose.smoke.yaml pull mediamtx postgres
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/compose.smoke.yaml up -d mediamtx postgres
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/compose.smoke.yaml restart mediamtx
bash /srv/kliper-engine-staging/source/smoke-media.sh
bash /srv/kliper-engine-staging/source/smoke-db.sh
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/compose.smoke.yaml ps
docker stats --no-stream kliper-engine-staging-mediamtx-1 kliper-engine-staging-postgres-1
```

`smoke-media.sh` pokreće privremeni, pinovani FFmpeg kontejner samo na Kliper media mreži i uklanja ga po završetku. `smoke-db.sh` koristi `psql` u našem DB kontejneru, upisuje i čita probni red i izvršava samo `docker compose ... restart postgres`. Pre i posle su dodatno izvršeni read-only `df`, `ss`, `nvidia-smi`, `docker ps`, `docker inspect`, `docker network ls`, `docker volume ls`, `du` i SHA-256 provere. Fajlovi su preneti komandom `scp staging/<ime-fajla> root@<server>:/srv/kliper-engine-staging/source/`; adresa servera je ovde redigovana.

| Test | Rezultat |
| --- | --- |
| Lokalna statička Compose provera (`python staging/validate_smoke.py`) | Prošla: 2 CPU, 3 GiB RAM, pinovani digest-i, loopback portovi, bez DVR/GPU. |
| Server `docker compose config --quiet` i preflight | Prošli pre prvog starta. |
| Healthchecks | Oba staging servisa su `healthy` posle starta i namenski kontrolisanih restartova. |
| SRT ingest i HLS playback | `staging/smoke-media.sh` je poslao 24 s sintetičkog H.264/AAC MPEG-TS signala putem SRT Stream ID `publish:pilot`; HLS playlist je učitan, FFprobe je potvrdio video i audio. Test je prošao. |
| PostgreSQL persistence | `staging/smoke-db.sh` je upisao probni red, restartovao samo staging PostgreSQL i pročitao isti red posle `healthy` statusa. Test je prošao. |
| Resursi po završetku | MediaMTX ~20.3 MiB, PostgreSQL ~24.0 MiB RAM, svaki ~0.03% CPU u jednom `docker stats --no-stream` uzorku; staging root ~64 MiB, host ~713 GiB slobodno. To su trenutni uzorci, ne benchmark. |
| Izolacija postojećih kontejnera | Za svih 26 pre početka zabeleženih kontejnera `StartedAt` i `RestartCount` su ostali isti. Na kraju su dodatno prisutna samo dva Kliper staging kontejnera. |

Prvi pokušaj media testa nije prošao jer host FFmpeg 7.1.5 nema libsrt protokol. Zatim je korišćen pinovani FFmpeg container sa potvrđenim `srt`, `libx264` i AAC podrškom. Sledeći pokušaj je primio SRT, ali HLS playlist nije bio spreman unutar početnog prozora. MediaMTX konfiguracija je zatim podešena na MPEG-TS HLS, uključen stalni remux, isključen nepotrebni MoQ listener i postavljen GOP od 30 frejmova; ponovljeni test je prošao. Ti neuspešni pokušaji nisu sakriveni kao prolazni testovi.

## Izolacija i rizici

- MediaMTX je restartovan samo u okviru Kliper Compose projekta radi nove HLS konfiguracije; PostgreSQL samo radi testa perzistencije. Nisu restartovani Docker daemon ni postojeći servisi. GPU nije korišćen; posle testa `nvidia-smi` je pokazao oko 4182 MiB zauzeća, ali taj podatak sam ne dokazuje odsustvo svakog trenutnog uticaja na Triton.
- Ovo je pilot sa jednim `pilot` path-om i SRT Stream ID-om; deset kanala, SRT bez Stream ID-a, automatski DVR, API i administrativni panel nisu implementirani.
- MediaMTX test potvrđuje samo ovaj ingest/playback put; ne dokazuje funkcionalnost budućeg native libsrt gateway-a.
- `hlsAlwaysRemux` povećava stalni rad servisa kada postoji publisher; treba meriti uticaj pri većem broju kanala pre širenja. Nema load ili GPU benchmarka.
- Nema 100 GiB DVR image-a ni tvrde DVR kvote u ovom deployment-u, jer DVR nije aktivan. Pre uključivanja snimanja potreban je zaseban storage limit i zaštita minimuma od 300 GiB slobodnog prostora.
- `restart: "no"` zahteva ručni oporavak posle reboot-a. Trenutni DB volume mora se sačuvati pri rollback-u; ne koristiti `down -v`.

## Povratak na prethodno stanje

Ako staging treba zaustaviti, ciljano pokrenuti:

```bash
docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/compose.smoke.yaml down
```

Ova komanda zaustavlja samo dva staging servisa i uklanja njihove mreže; ne briše DB volume, DB podatke ili tajnu. Podatke ne brisati bez zasebnog pregleda. Ne koristiti `docker system prune`.

## Sledeća faza

Prvo pregledati ovaj deployment i ograničenja, zatim projektovati deset kanalnih konfiguracija, listener/caller i varijante bez Stream ID-a, a odvojeno planirati DVR storage kvotu i GPU smoke test uz praćenje Triton-a. Zadržati javne portove zatvorenim dok mrežni dizajn ne bude odobren.
