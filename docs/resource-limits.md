# INFRA-1 — stvarne granice resursa

**Aktuelni INFRA-2.1 smoke profil:** `staging/compose.smoke.yaml` pokreće samo MediaMTX i PostgreSQL, ukupno 2 CPU i 3 GiB RAM, sa `memswap_limit` jednakim `mem_limit`. DVR image/volume i GPU profil nisu aktivni. `staging/check-space.sh` je read-only guard pre `up` i recreate: minimum host 300 GiB, budžet DB 5 GiB, tmp 1 GiB i pojedinačni aktivni log 12 MiB; to nisu tvrde filesystem kvote. Ostatak dokumenta je INFRA-1 plan za budući DVR i GPU.

## CPU i RAM

U pripremljenom Compose-u `cpus` i `mem_limit` postavljaju Docker/cgroup v2 limite po servisu. Trenutni staging skelet: MediaMTX 1 CPU/1 GiB, PostgreSQL 1 CPU/2 GiB, opcion GPU probe 1 CPU/2 GiB. Zbir čak i sa opcionim profilom je **3 CPU i 5 GiB**, ispod ukupnog budžeta 8 logičkih CPU i 12 GiB. Pre dodavanja API-ja/recorder-a ponoviti statičku proveru ukupnog zbira. `pids_limit` je 128/128/64; logovi su `json-file` sa 10 MiB × 3 fajla po servisu. Ove granice ne rezervišu fizičke resurse i ne štite od I/O contention-a.

## DVR: tvrda granica 100 GiB

Root `/dev/md2` je ext4 bez `quota`/`project` feature-a i bez quota mount opcije prema read-only `tune2fs`/`findmnt` proveri. Nema bezbednog per-directory hard quota mehanizma koji se može samo upisati u Compose. [Kernel dokumentacija](https://docs.kernel.org/6.9/filesystems/ext4/globals.html) opisuje poseban ext4 project quota feature; njegovo uključivanje na postojećem root filesystem-u nije deo ovog plana.

Predlog je **novi, fizički alocirani 100 GiB fajl** `/srv/kliper-engine-staging/volumes/dvr-100g.ext4`, sa ext4 filesystem-om samo unutar tog fajla i loop mount-om na `/srv/kliper-engine-staging/dvr`. Docker bind volume `dvr_data` pokazuje na mount. Fiksna veličina filesystem-a je stvarna gornja granica DVR podataka; `fallocate` unapred rezerviše blokove na RAID1 korenu. `mkfs.ext4 -E nodiscard` treba da spreči vraćanje alociranih blokova; preflight dodatno proverava fizičku alokaciju ≥99 GiB. Nakon mount-a proveriti `df -hT /srv/kliper-engine-staging/dvr` i `findmnt` pre bilo kakvog snimanja. Ovo rešenje dodaje loop I/O sloj i zahteva kontrolisan oporavak mount-a; performanse i crash recovery nisu izmereni.

**Zaštita od pogrešnog mount-a:** `staging/preflight.sh` zahteva loop/ext4 mount, tačan image size, alokaciju, vlasništvo i slobodan host prostor. Compose se pokreće ručno sa `restart: "no"` tek nakon preflight-a. Bez buduće systemd mount dependency automatizacije, staging se posle reboot-a ne pokreće automatski. Sama aplikaciona kvota ostaje dodatna zaštita, ne zamena za filesystem cap.

Alarmirati pri 80% i 95% zauzeća DVR image filesystem-a i prekinuti nova snimanja pre punog filesystem-a. Recorder još ne postoji, pa su ovi alarmi i stop politika plan za narednu fazu, ne aktivna zaštita.

## Minimum 300 GiB slobodno na hostu

Preflight proverava `df` na `/` ≥300 GiB posle alokacije image-a. Pre svakog novog DVR starta i redovno tokom rada budući supervisor mora ponoviti proveru i pri padu ispod praga odbiti **nove** sesije, upozoriti operatera i finalizovati aktivne prema politici. Trenutni skelet nema recorder/supervisor, pa taj runtime guard nije implementiran. Postojeći servisi takođe pišu na isti root; staging ne može garantovati globalnih 300 GiB ako drugi servisi troše prostor. Zbog toga monitoring i alerting ostaju obavezni pre dužih testova. Ne postavljati lažnu tvrdnju da Compose `100g` vrednost sama ograničava host bind mount.

## GPU

`gpu-probe` je u Compose profilu `gpu` i ne startuje sa osnovnim servisima. Koristi CDI uređaj `nvidia.com/gpu=0`, bez mreže i sa limitom 1 CPU/2 GiB RAM. To ograničava CPU/RAM, **ne** VRAM ni NVENC sesije; postojeći Triton deli GPU. Kratki funkcionalni testovi i poređenje Triton baseline-a su u [staging-smoke-tests.md](staging-smoke-tests.md). Nema GPU benchmark-a u ovoj fazi.
