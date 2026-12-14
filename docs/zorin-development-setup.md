# Kliper Media Engine na Zorin OS-u

Provereno 13. decembra 2026. na Acer Aspire A315-58. Klon je u
`~/Projects/kliper-media-engine`, grana `dev/zorin-linux-setup`.
Osnova je `origin/feature/local-media-pipeline` na
`ec8583823e7ed66052969ce17d749243e457a127`. [CI za taj SHA](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49158422916) je uspešan.
Javni HTTPS pristup je dovoljan za čitanje. Za budući push prvo proveriti `gh auth status` i po potrebi koristiti `gh auth login --web`.

## Jednokratna autorizacija računara

```bash
cd ~/Projects/kliper-media-engine
python3 dev/local_docker.py authorize
```

Od faze 1A.2.1 razvojne skripte (uključujući `down`) i gateway testovi ne rade bez ovog opt-in-a. Detalji su u [local-media-pipeline.md](local-media-pipeline.md). Ako stack još radi sa starije grane, prvo autorizovati, pa ugasiti.

## Svakodnevni rad

Iz korena klona pokrenuti servis i jedan vremenski ograničen signal.

```bash
cd ~/Projects/kliper-media-engine
bash dev/kliper-dev.sh up
bash dev/kliper-dev.sh ps
bash dev/kliper-dev.sh send 8 600
```

Sender drži terminal zauzet do deset minuta. Dok radi, otvoriti
[HLS player](http://127.0.0.1:18889/pilot/), sačekati prve segmente i uključiti zvuk.
Korisnik je `preview_read`. Lozinka je u
`/tmp/kliper-engine-dev/secrets/read_password` (0600).
Za slanje na MediaMTX gateway ima zaseban `publish_password`.
Ne kopirati vrednosti u Git, URL ili logove. Posle čišćenja /tmp komanda `up` generiše nove podatke.
Kad se izvor završi, gateway čeka sledeći signal. Pokretati samo jedan sender odjednom.

U drugom terminalu mogu se proveriti HLS, brojači i logovi.

```bash
cd ~/Projects/kliper-media-engine
python3 dev/probe_hls.py
jq '{state, overall_ready, continuity_ok, sinks, srt_transport}' /tmp/kliper-engine-dev/output/health.json
bash dev/kliper-dev.sh logs
```

Za gašenje prekinuti aktivni foreground sender sa Ctrl+C, pa pokrenuti
`bash dev/kliper-dev.sh down` (radi i bez development opt-in-a; `stop` samo zaustavlja; mreže nastale pre oznake vlasništva vidi u [local pipeline](local-media-pipeline.md#networks-created-before-the-ownership-label)). Fajl `/tmp/kliper-engine-dev/output/pilot.ts`
ostaje na disku i dopunjuje se između sesija. Limit je 8 GiB, uz rezervu od 2 GiB slobodnog prostora. Pre dužeg testa proveriti
`du -h /tmp/kliper-engine-dev/output/pilot.ts`. Kada nema dovoljno mesta do limita,
posle gašenja premestiti taj testni fajl na drugu lokaciju. File Sink služi samo testiranju.

## Računar i alati

- Zorin OS 18.1, Ubuntu 24.04 LTS Noble, Linux 7.0.0-44-generic x86_64.
- Intel Core i7-1165G7, 4 jezgra i 8 niti, 19,31 GiB dostupne fizičke memorije ukupno. Pre testa oko 10 GiB raspoloživo.
- Samsung SSD 990 EVO 1 TB NVMe, koreni sistem datoteka 914 GiB, početno 846 GiB slobodno.
- Intel Iris Xe bez GPU obrade. Intel AX201 Wi-Fi 6 aktivan preko DHCP-a, gigabitni Ethernet neaktivan.
- Git 2.43.0, gh 2.45.0, Python 3.12.3 sa venv, pip 24.0, GCC 13.3.0, Make 4.3, CMake 3.28.3, pkg-config 1.8.1, build-essential 12.10ubuntu1.
- FFmpeg i FFprobe 6.1.1 sa SRT podrškom, curl 8.5.0, jq 1.7.
- Nativni Docker Engine 29.1.3, Compose V2 2.40.3, Buildx 0.30.1, cgroup v2.

## Instalacija i izolacija

Postojeći alati su zadržani. Na ovom računaru su nedostajući paketi instalirani iz Ubuntu Noble repozitorijuma.

```bash
sudo apt update
sudo apt install gh docker.io docker-compose-v2 docker-buildx python3-venv python3-pip cmake pkg-config ffmpeg acl
sudo systemctl start docker
```

Korisnik je odobrio članstvo u grupi docker i privremeni ACL za svoj nalog na /run/docker.sock.
Ovaj pristup daje administratorska ovlašćenja preko Docker daemona. Članstvo važi posle nove prijave.
Ako posle ponovnog kreiranja socketa nestane pristup, ponovo se prijaviti u Zorin i proveriti `id -nG`.

`dev/local_docker.py` pre kontakta sa daemonom proverava kontekst default, tip i putanju Unix socketa.
Dozvoljen je /var/run/docker.sock koji vodi na /run/docker.sock ili na Docker Desktop socket pod /mnt/wsl/docker-desktop u WSL-u.
CLI je vezan za lokalni socket. Udaljeni konteksti, promenljive za promenu endpointa ili buildera i socket dostupan svima se odbijaju.
U ograničenoj Codex sesiji Buildx nije mogao da upiše podatke u ~/.docker.
Korišćen je privremeni DOCKER_CONFIG u radnom direktorijumu sesije bez izmene globalnih postavki.

Compose projekat `kliper-engine-dev` ima namensku bridge mrežu `kliper-engine-dev_dev` sa izlazom na mrežu.
SRT 11020/UDP i 8890/UDP ostaju u Docker mreži. Samo 127.0.0.1:18889/TCP vodi na MediaMTX 8888.
Konfiguracije i publish tajna su read-only bind mountovi. Gateway upisuje u /output. Nema imenovanih volumena.
Gateway i MediaMTX rade kao lokalni UID/GID uz read-only root, bez capabilities.
Gateway proverava health.json na 5 s, MediaMTX validira konfiguraciju na 10 s. Stvarni playback proverava zasebna HLS proba.

| Komponenta | CPU limit | RAM limit | Proverena verzija |
|---|---:|---:|---|
| Gateway sa dva writer procesa | 0,5 | 256 MiB | phase1a2-local, libsrt 1.5.3-r0, Jansson 2.14-r4 |
| MediaMTX | 0,5 | 768 MiB | 1.21.2 |
| FFmpeg sender | 2 | 1 GiB | 1.21.2-ffmpeg |

Oba MediaMTX digesta su proverena prema dev/compose.yaml. Izgrađene su i testne slike peer, output-hooks, ASan/UBSan i netem sender.

## Rezultati na ovom laptopu

`python3 dev/broadcast_probe.py 8 60` je pokrenuo 720p50 video na 8 Mb/s i AAC 48 kHz, uz MPEG-TS muxrate 9 Mb/s.
Izmereni payload tokom 61,07 s bio je 8,795 Mb/s. Gateway je primio 67.139.500 B.
File Sink je zapisao, a MediaMTX Sink poslao po 67.139.500 B. Oba reda imaju nula odbačenih bajtova.
Veličina pilot.ts se poklopila sa brojačem. Ceo fajl je dekodiran kroz FFmpeg sa -xerror.
Devet uzoraka HLS plejliste napredovalo je bez uočenih praznina i grešaka zahteva.
Proveren je HTML playera i dekodiran segment od 5 s. FFprobe je potvrdio H.264 1280×720 na 50 fps i AAC 48 kHz.
Prosečan nivo zvuka u uzorku bio je −21,1 dB. Provera pokriva uzorak HLS-a i ne meri kašnjenje prikaza u browseru.
Anonimno čitanje vratilo je HTTP 401. MediaMTX je odbio publish sa pogrešnom lozinkom.

| Merenje tokom 8 Mb/s | CPU u jezgrima | RAM |
|---|---:|---:|
| Gateway, cgroup | 0,0481 prosek | 80,95 MiB vrh sa cache-om |
| MediaMTX, Docker stats | 0,0513 prosek uzoraka | 163,1 MiB najveći uzorak |
| FFmpeg sender, jedan uzorak | 0,3016 | 135,6 MiB |

Osnovni test nema detektovanih SRT gubitaka ili nepovratnih dropova u poslednjem dostupnom uzorku.
Posle prekida `last_connection_stats_complete=false` znači da završni deo transportnih brojača može nedostajati.
Ranije direktne FFmpeg loopback probe prijavile su I/O pri zatvaranju jednog kraja SRT veze.
U zvaničnoj Compose probi sender je završio kodom 0.

- Prošla četiri PoC testa za SRT Caller/Listener sa i bez Stream ID-a i osam testova za Docker proveru.
  WSL putanja je testirana simulacijom. Nativni Docker je proveren uživo.
- Prošla posebna gateway 720p50 broadcast regresija od 60 s, uključujući pun decode i proveru CPU praga.
- Prošao prelaz između izvora od 8 i 15 Mb/s uz dva reconnect-a, bez pada HLS muxera ili media dropova.
- Prošao test parcijalnog upisa na zasebnoj hook slici. ASan/UBSan provere R4, R5 i gašenja uz zaustavljen writer prošle su bez prijavljenih grešaka.
- U testu R5 sa 1% simuliranog gubitka samo u sender kontejneru zabeleženo je 547 detekcija gubitka, 546 retransmisija u aktivnim uzorcima i 0 nepovratnih dropova. Oba izlaza prijavila su 0 izgubljenih bajtova.
- Pri namernom stopiranju MediaMTX-a ingest je ostao povezan i fajl je porastao za 2.044.312 B tokom posmatranog prekida. Media Sink je odbacio 4.182.248 B. Posle starta dekodiran je HLS segment od 5,08 s. Očekivano je ostao `continuity_ok=false` za tu sesiju.
- R4 je otkrio oba zastoja za po 4,51 s. Pri blokadi opcionalnog File Sink-a healthcheck je ostao uspešan. Pri blokadi obaveznog MediaMTX Sink-a vratio je kod 1. Drugi izlaz je u oba slučaja nastavio da prenosi podatke.
- Svih 100 istovremenih parova izvora prošlo je proveru izolacije sadržaja. Posle testova kvarova lokalni Compose projekat je ugašen i ponovo pokrenut.

Gateway suite je za 422,980 s izvršio 24 slučaja, 23 su prošla na razvojnoj slici, a preskočeni test parcijalnog upisa prošao je na hook slici.
Završni sender je pokrenut odvojeno u 21:52:30 CET na 600 s uz automatsko uklanjanje kontejnera. Oba servisa i oba izlaza bila su zdrava. Ponovo je dekodiran HLS uzorak od 5 s bez grešaka.
Za ranije zaustavljanje samo ovog sendera dok radi koristiti `docker --host unix:///var/run/docker.sock stop kliper-engine-dev-preview-sender`.

### Ponavljanje provera

Pokrenuti iz korena klona. Za broadcast se očekuju aktivni gateway i MediaMTX bez drugog sendera.
Gateway regresija zahteva testni peer. Koristiti lokalni default kontekst bez Docker endpoint override-a.

```bash
python3 -m unittest discover -s dev -v
python3 -m unittest discover -s tests -v
python3 dev/broadcast_probe.py 8 60
python3 dev/local_docker.py && docker --host unix:///var/run/docker.sock build --builder default -f gateway/tests/Dockerfile.peer -t kliper-srt-peer:phase1a1-test gateway/tests
python3 dev/local_docker.py && KLIPER_TEST_GATEWAY_IMAGE=kliper-gateway:phase1a2-local python3 -m unittest discover -s gateway/tests -p test_gateway.py -v
KLIPER_TEST_GATEWAY_IMAGE=kliper-gateway:phase1a2-local python3 -m unittest discover -s gateway/tests -p test_broadcast.py -v
```

Lokalni pilot test koji kreira simulirano staging okruženje ostaje van ove provere. Produkcija, staging, zajednički server, GPU obrada i Storage Box nisu korišćeni.
Merenja podržavaju razvoj i testiranje jednog kanala na ovom laptopu. Kapacitet za deset kanala i dugotrajni rad nije meren.
