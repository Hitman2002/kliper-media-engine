# INFRA-2.1 — rezultati nezavisne revizije

Server testovi su izvršeni 12–13. decembra 2026. samo nad `/srv/kliper-engine-staging` i Compose projektom `kliper-engine-staging`, uz odobrenje vlasnika iz zadatka. Grana je `infra2.1/review-remediation`, osnova `3d40f7b2b465f66ef3eff39da3fa47a28717312a`. **Deployovani izvorni commit** je `88dd317007f002528475c7227e28fe8fb9f92ad1`, upisan i pročitan iz server `source/DEPLOYED_SHA`. Kasniji commit sa ovim izveštajem ne menja deployovane fajlove. [Hash manifest](evidence/infra2.1/deployed-manifest.md) poredi 13 Git blobova sa server kopijama.

## Stvarno izvršeno

1. Pre izmene mape, read-only `ss`, Docker inspect, `df`, `sysctl`, mreže i kontejneri: 26 drugih kontejnera, 15 aktivnih; `/dev/md2` ext4 oko 663 GiB slobodno; `net.core.rmem_max` i `net.core.wmem_max` po 26214400. MediaMTX host bind bio je `127.0.0.1:11020/udp` i `127.0.0.1:18888/tcp`.
2. `bash staging/smoke-host-srt.sh` na serveru (fajl pod `source/`) je poslao 24 s sintetičkog signala iz pinovanog FFmpeg image-a sa `--network host` na `127.0.0.1:11020`. FFprobe je potvrdio video, audio i vremenski raspon 4.800 s. [Redigovan H1 dokaz](evidence/infra2.1/host-srt.md).
3. `bash source/smoke-db-recreate.sh` je upisao jedinstven red, pozvao naš wrapper `recreate-postgres` (`docker compose ... up -d --no-deps --no-build --force-recreate postgres`), sačuvao `kliper-engine-staging_db_data` i pročitao red iz novog container ID-a. Proba je ponovljena da se primeni PostgreSQL memswap. [DB dokaz i ID-ovi](evidence/infra2.1/db-persistence.md).
4. Novi `kliper-ctl.sh` ima fiksni project name, apsolutni Compose path, tačnu allowlistu podkomandi, bez slobodnih argumenata i provere labela/imena naših resursa. Odbijanje nepoznate komande i dodatnog argumenta je testirano; `COMPOSE_FILE` iz okruženja nije preusmerio `config`. `kliper-rollback.sh` prihvata nula argumenata, koristi wrapper `down` bez `-v`. Rollback skripta **nije pokrenuta**, jer aktivni staging ostaje potreban. Root nalog i dalje ima šira prava.
5. Posle H1 uklonjena je host SRT mapa. `staging/mediamtx.yml` je auth šablon; `render-mediamtx-auth.py` je napravio dva nasumična secret fajla van Git-a i runtime config sa SHA-256 hash vrednostima, vezan za postojeći media CIDR. MediaMTX je ponovo kreiran samo preko wrappera. `smoke-media.sh` je potvrdio odbijanje pogrešne SRT lozinke i praznog Stream ID-a, autorizovani SRT publish, HTTP 401 bez read naloga i HLS segment sa video/audio tokom i trajanjem 2.166 s. [Auth/port dokaz](evidence/infra2.1/auth-ports-resources.md).
6. `docker compose config`, `python staging/validate_smoke.py`, `python staging/validate_compose.py`, `bash -n` i Docker runtime inspect su prošli. Oba naša servisa su `healthy`; runtime RAM/swap limiti su 1/1 GiB za MediaMTX i 2/2 GiB za PostgreSQL. `check-space.sh` je prošao pre recreate i u završnoj proveri. Završno: staging root oko 64 MiB, host oko 620 GiB slobodno, GPU profil isključen.
7. Poređenje 26 prethodno zabeleženih drugih kontejnera u završnom prozoru pokazuje iste `Running`, `StartedAt` i `RestartCount` vrednosti za svih 26. Dva nova kontejnera drugih projekata pojavila su se nezavisno tokom završetka; nisu dirana. [Pseudonimizovana tabela](evidence/infra2.1/external-containers.md). Portovi 11020–11029 ostali su slobodni i nakon njihovog pojavljivanja.

Glavne stvarno izvršene komande, redom kroz više kontrolisanih iteracija (bez tajni u argumentima):

```bash
bash /srv/kliper-engine-staging/source/kliper-ctl.sh ps
bash /srv/kliper-engine-staging/source/smoke-host-srt.sh
bash /srv/kliper-engine-staging/source/smoke-db-recreate.sh
docker build --pull=false -t kliper-srt-auth-probe:infra21 -f /srv/kliper-engine-staging/source/Dockerfile.srt-auth-sender /srv/kliper-engine-staging/source
python3 /srv/kliper-engine-staging/source/render-mediamtx-auth.py
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges -v /srv/kliper-engine-staging/config/mediamtx.yml:/mediamtx.yml:ro --entrypoint /mediamtx bluenviron/mediamtx:1.21.2@sha256:c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886 --validate-conf=/mediamtx.yml
bash /srv/kliper-engine-staging/source/kliper-ctl.sh config
bash /srv/kliper-engine-staging/source/kliper-ctl.sh recreate-mediamtx
bash /srv/kliper-engine-staging/source/smoke-media.sh
bash /srv/kliper-engine-staging/source/smoke-db-recreate.sh
bash /srv/kliper-engine-staging/source/check-space.sh
```

Fajlovi su preneti isključivo u naš `source/` pomoću `scp staging/<fajl> root@<server>:/srv/kliper-engine-staging/source/` (adresa redigovana). Pre i posle su izvršeni read-only `docker inspect/ps/network/volume`, `ss`, `df`, `du`, `nvidia-smi`, `sysctl`, `sha256sum` i lokalni Git blob hash poređenja. Nijedan host paket, sysctl, firewall, Docker daemon, GPU, RAID ili tuđi servis nije menjan. Neuspešni pokušaji (sender pids limit, HLS master playlist parser, Docker `internal` mreža bez HLS host binda) su opisani u dokazima; nisu označeni kao prolazni testovi.

## Status svih nalaza revizije

| Nalaz | Status | Dokaz / preostali rad |
| --- | --- | --- |
| H1 host SRT | **Resolved** | Host-loopback ingest i FFprobe prošli pre uklanjanja mape. Spoljni test nedostupnosti nije izvršen. |
| H2 DB volume | **Resolved** | Dva recreate testa, različiti container ID-ovi, jedinstveni redovi opstali na named volume-u. |
| H3 operaterska izolacija | **Mitigated** | Wrapper ograničava komande i proverava vlasništvo; root ostaje neograničen. Deploy nalog je plan. |
| M1 rollback | **Resolved** | Ažuriran [rollback.md](rollback.md), skripta bez `-v`, DEPLOYED_SHA i hash manifest. Rollback nije izvođen. |
| M2 dokazi | **Mitigated** | Redigovani dokazi i završna tabela postoje; detaljna najranija per-container tabela nije sačuvana nakon promene tool sesije. |
| M3 portovi | **Resolved** | SRT host mapiranje uklonjeno posle H1; 11020–11029 trenutno slobodni, logički rezervisani za gateway. |
| M4 auth | **Resolved** | Odvojeni publish/read nalozi, path i CIDR ograničenje, random tajne van Git-a; pozitivni i negativni testovi prošli. |
| M5 verzije | **Resolved** | MediaMTX 1.21.2 i PostgreSQL 18.7 zadržani jer su već deployovani; probe `publish:pilot`, pogrešne lozinke i praznog ID-a ponovljene na 1.21.2. Korenski Compose 1.22.1/17.6 uklonjen. PostgreSQL upgrade nije rađen. |
| M6 liveness | **Mitigated** | Compose healthcheck i dalje proverava konfiguraciju, ne otvorene socket-e; stvarni SRT/HLS smoke potvrđuje trenutnu spremnost. Kontinuiran liveness probe je plan. |
| M7 resursi | **Mitigated** | Memswap=mem_limit, mali test podaci, preflight budžeti za DB/tmp/log i host free. DB/tmp i dalje nemaju tvrdu filesystem kvotu. |
| M8 UDP buffer | **Resolved** | Obe host vrednosti read-only zabeležene; bez sysctl promene. Gateway bitrate pod tim limitima tek treba meriti. |
| L1 zastarela dokumentacija | **Resolved** | README i INFRA-1 dokumenti označeni kao istorijski; aktuelni rollback path ažuriran. |
| L2 line endings | **Resolved** | `.gitattributes` pokriva `staging/**`; deployovane kopije su byte-identične Git blobovima. |
| L3 privremeni sender | **Resolved** | Posebna `kliper.role=smoke` labela, bez lažne Compose labele; `no-new-privileges`, granice CPU/RAM/pids. |
| L4 Docker publish preflight | **Resolved** | Početni guard dodatno proverava Docker publish mape uz `ss`. |
| L5 PostgreSQL privilegije | **Mitigated** | Provereno UID/GID 999 i mode data direktorijuma `0700`; parent staging root `0750`. `cap_drop` nije dodat bez testa inicijalizacije prazne baze; plan za naredni izolovani test. |
| L6 bind jednog fajla | **Mitigated** | Auth config se atomskim renderom menja van Git-a, zatim se koristi `recreate-mediamtx` da novi inode bude montiran. Direktorijumski mount je plan. |
| L7 start posle reboot-a | **Planned** | `restart: no` ostaje; systemd/Compose oporavak tek posle mount, secret i port guard dizajna. |
| L8 GitHub default branch | **Planned** | `main` nije kreiran ili menjan; vlasnik posebno odlučuje o integracionoj/default grani. |

## Ograničeni deploy nalog — plan, nije primenjen

Predlog je namenski nalog bez članstva u `docker` grupi, bez shell/sudo pristupa drugim komandama i bez prava pisanja u `/srv/kliper-engine-staging/source` ili secret fajlove. Posle zasebnog odobrenja vlasnika, root-owned wrapper bi se mogao izložiti kroz usko sudoers pravilo za tačno dozvoljene subkomande, uz `secure_path`, audit i test odbijanja argumenata. U ovom zadatku **nisu** menjani sistemski korisnici, sudoers ni globalne dozvole. Dok operator koristi `root`, wrapper je zaštita od greške, ne sigurnosna granica.

## Otvoreni rizici i sledeći korak

- Spoljni negativni test UDP dostupnosti nije izvršen; `127.0.0.1` runtime bind je potvrđen pre uklanjanja, a posle uklanjanja nema host SRT binda. Test sa drugog kontrolisanog hosta zahteva zasebnu mrežnu proveru.
- Media bridge nije Docker `internal` zbog uočenog konflikta sa HLS loopback bindom na ovom hostu. SRT nije host-published, ali proces sa pristupom projektnoj mreži i dalje može pokušati vezu; auth i IP allowlist su aktivni. Pinovani `172.20.0.0/16` mora ostati slobodan pri ponovnom kreiranju; ako ga drugi projekat preuzme posle `down`, Kliper start treba da stane, ne da menja tuđu mrežu.
- Host slobodan prostor je pao sa oko 663 na 620 GiB tokom rada, mnogo više nego što zauzima naš ~64 MiB staging root; uzrok nije utvrđivan jer drugi projekti nisu u opsegu, a Docker image slojevi dele host storage. `check-space.sh` je guard pri upravljačkim akcijama, ne kontinuirani alarm niti tvrda kvota.
- Probe image build je zasnovan na pinovanom image digest-u i direktnim Alpine paketima, ali tranzitivni paketi nisu zaključani snapshot repozitorijumom. To je testni image, ne gateway production image.
- Nema GPU, DVR, Storage Box, load/soak testa, DB backup/restore testa ili native gateway testa. Sledeća faza treba da uvede zaseban ograničen deploy identitet, kontinuiran liveness/disk monitoring i tek potom native gateway na jednom slobodnom portu, uz novu proveru konflikata.
