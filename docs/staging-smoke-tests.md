# INFRA-1 — statičke provere i plan kratkih smoke testova

**Istorijski plan iz INFRA-1.** Za stvarno izvršene INFRA-2 i INFRA-2.1 testove i aktuelni Compose path pogledati [infra2.1-results.md](infra2.1-results.md). GPU testovi ispod i dalje nisu izvršeni.

## Izvršeno lokalno

- `python staging/validate_compose.py`: prolazi; sa opcionim GPU profilom ukupno 3 CPU i 5 GiB RAM, sve host port mape su `127.0.0.1`, image reference imaju digest, nema Docker socket mount-a.
- `docker compose -f staging/compose.yaml --profile gpu config --quiet`: prolazi sintaktičku Compose proveru.
- `docker compose ... config --services`: bez profila prikazuje samo `mediamtx` i `postgres`; sa `gpu` profilom dodaje `gpu-probe`.
- `bash -n` nad obe lokalne Bash skripte: prolazi (samo sintaksa, skripte nisu izvršene). YAML datoteka je parsirana lokalno.
- Read-only SSH: ponovo potvrđeni disk, mreže, GPU i slobodni testni portovi u trenutku provere; quota feature na root ext4 nije uključen.

Ništa nije pokrenuto na serveru. Statička Compose validacija ne dokazuje da su image-i već povučeni, da MediaMTX healthcheck radi, da PostgreSQL može pročitati secret, da bind mount radi, ili da CDI GPU radi. MediaMTX healthcheck proverava konfiguraciju, dok funkcionalnu spremnost SRT/HLS proverava tek runtime smoke. Sve su to odvojeni testovi posle odobrenja.

## Minimalni runtime smoke — čeka odobrenje

1. Neposredno pre starta ponoviti `df -hT /`, `ss -lntu`, `docker network ls`, `docker ps`, `nvidia-smi` i `staging/preflight.sh`. Zabeležiti baseline postojećeg Triton procesa i GPU memorije.
2. Posle odobrenog `docker compose up -d mediamtx postgres`: `docker compose -p kliper-engine-staging -f staging/compose.yaml ps`; oba servisa moraju biti healthy. `docker network ls` mora pokazati samo nove staging mreže uz postojeće netaknute.
3. Sa lokalnog hosta poslati kratak sintetički MPEG-TS na `srt://127.0.0.1:11020?streamid=publish:pilot`; proveriti lokalni HLS na `127.0.0.1:18888`. Test ne koristi produkcioni signal. Potvrditi da port nije javno dostupan. Bez-ID/10-kanalni režim nije cilj ovog prvog smoke-a.
4. Proveriti `findmnt /srv/kliper-engine-staging/dvr`, `df -hT` mount-a, `df -hT /` i da nema DVR datoteka dok je `record: no`.
5. Nakon svake probe uporediti postojeći Triton latency/health, GPU VRAM/temperaturu i aktivne kontejnere. Prekinuti pri degradaciji.

## GPU funkcionalni testovi — svaki traži odobrenje za novi kontejner

Opcion `gpu-probe` profil koristi digest-pinned `nvidia/cuda:12.8.1-base-ubuntu22.04`, bez mreže. Prvi korak je samo `docker compose --profile gpu up -d gpu-probe`, zatim `docker compose --profile gpu exec gpu-probe nvidia-smi`. Po završetku zaustaviti samo `gpu-probe`; `nvidia-smi` na hostu treba da pokaže povratak na baseline memorije, a Triton mora ostati zdrav. Ovo nije GPU benchmark.

`staging/gpu-smoke.sh` sadrži četiri **odvojena, dvosekundna sintetička** funkcionalna testa: `h264` NVENC, `nvdec` H.264 CUVID decode, `hevc` NVENC i `av1` NVENC. Skript čuva privremene datoteke samo unutar testnog kontejnera i uklanja ih na izlazu. Izvršavati svaki test zasebno, sa baseline/povratkom GPU memorije i Triton health između. NVIDIA CUDA base image **ne sadrži potvrđen FFmpeg 7.1.5 NVENC build**; pre ovih testova treba pripremiti zaseban, pregledan i digest-pinned FFmpeg GPU image i dodati ga u opcion Compose profil. Do tada skript nije izvršiv kao test u trenutnom `gpu-probe` kontejneru. Ne koristiti postojeći Triton image kao opšti FFmpeg worker bez provere.

Nijedan encode/decode, GPU benchmark, mrežni test spoljne dostupnosti ili restart test nije izvršen u INFRA-1. Rezultate budućih testova zapisati sa vremenom, image digest-om, full Git SHA i uticajem na postojeće servise.
