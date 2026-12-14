# Kliper Media Engine — nezavisna revizija Phase 1A.2 i Zorin kompatibilnosti

Datum: 13.12.2026. Phase 1A.2 `ec85838`, Zorin `dfe90dd` (gateway izvorni kod je identičan u oba SHA).
Read-only revizija: repozitorijum nije menjan, nema commit/merge/deploy, zajednički server nije diran.

## Odluke

| # | Stavka | Odluka |
|---|---|---|
| 1 | Native Gateway Core | APPROVED WITH CONDITIONS |
| 2 | MediaMTX Output Sink | CHANGES REQUIRED |
| 3 | R4 Writer Watchdog | CHANGES REQUIRED |
| 4 | R5 SRT Transport Metrics | APPROVED WITH CONDITIONS |
| 5 | Zorin Linux Development Compatibility | APPROVED WITH CONDITIONS |
| 6 | PR #1 Merge Readiness | APPROVED WITH CONDITIONS |
| 7 | Phase 1A.3 Ten-Channel Soak Readiness | CHANGES REQUIRED |
| 8 | Shared Server Pilot Readiness | CHANGES REQUIRED (ostaje blokiran) |

## Blokirajući nalazi

### B1 (High) — smrt media writer procesa se ne detektuje
- Mesto: `gateway/media_sink.c:226-228` (posledice na 298 i 317).
- Uzrok: `sink->pid = fork();` piše u `MAP_SHARED` strukturu; dete upisuje 0 preko PID-a roditelja.
- Dokaz (izvršeno): SIGKILL writer-a u stanju Listening → proces zombie, health `Healthy`, `process_alive=true`,
  `overall_ready=true`, `--check-health` 0. Detekcija 0/5; kopija sa ispravkom 5/5. Tokom signala health ostaje
  "ready" do isteka watchdog-a. Gašenje sa zaustavljenim writer-om: 0,19 s, `errors=0` (nema čekanja/kill);
  ispravljena kopija 3,24 s, `errors=1`.
- Posledica: obavezni preview izlaz može biti mrtav uz zdrav healthcheck; nema urednog drain-a pri gašenju.
- Minimalna ispravka:
  ```c
  pid_t child = fork();
  if (child < 0) { munmap(sink, bytes); return -1; }
  if (!child) worker(sink, parent_pid);
  sink->pid = child;
  ```
  Uz to odlučiti: respawn writer-a ili izlazak gateway-a kada obavezni sink umre (sada nema ni jedno).
- Test za zatvaranje: SIGKILL **drugog** child-a (media) u Listening i Connected; za ≤3 s `process_alive=false`,
  `--check-health`=1, nema zombie procesa. Postojeći testovi ubijaju samo `children[0]` (file).

### B2 (High) — gubitak na publish konekciji ka MediaMTX-u je nevidljiv
- Mesto: `gateway/media_sink.c:188-198` (`sent` se broji po predaji libsrt-u); nema `srt_bistats` na publisher socketu.
- Dokaz (izvršeno): `docker pause` MediaMTX 2,0 s i 2,8 s → u HLS-u rupa 0,94 s i 1,8 s (PTS), File Sink bez rupe;
  health: media `Healthy`, `dropped_bytes=0`, `errors=0`, `continuity_ok=true`.
- Posledica: monitoring i soak izveštaj mogu tvrditi kontinuitet kojeg nema.
- Ispravka: čitati `pktSndDropTotal`/`byteSndDropTotal` publisher socketa, sabirati preko reconnect-a, objaviti u
  health i uključiti u `continuity_ok`.
- Test: isti pause scenario mora dati >0 sender drop i `continuity_ok=false`; kontrolni prolaz 0.

### B3 (Medium) — R4 ne prijavljuje zaglavljen writer kada izvor nestane
- Mesto: `gateway/gateway.c:194-204` (`!signal ||` resetuje watch).
- Dokaz (izvršeno): File writer SIGSTOP, izvor uklonjen → `Stalled` na 3,6 s, na 4,2 s opet `stalled=false`,
  `overall_ready=true`, 1,35 MB i dalje u redu. Sa signalom detekcija 4,75 s (file) i 4,85 s (media): unutar 5 s, margina mala.
- Ispravka: uslov zastoja = red nije prazan i nema napretka, nezavisno od `signal`.
- Test: SIGSTOP, ukloniti izvor, 15 s kasnije sink mora i dalje biti `Stalled` (required → check-health 1).

### B4 (blokira 1A.3) — File Sink limit 2 GiB
- Mesto: `gateway/gateway.c:397`; `dev/prepare.py` koristi isti maksimum.
- Dokaz: 8 Mb/s uz muxrate 9 Mb/s = 4,05 GB/h; config sa 5 GB odbijen (exit 2). Limit se dostiže posle ~32 min.
- Ispravka: podići gornju granicu (npr. 8 GiB) uz proveru slobodnog prostora, ili rotacija.
- Test: config 8 GiB prihvaćen; upis preko 2 GiB bez `output_limit`.

## Uslovi i ostali nalazi
- C1 (Medium, PR #1) `dev/local_docker.py:34-36`: prihvata bilo koji nativni Linux daemon (mock `linux/shared-production-server`
  → ACCEPTED). Stara provera `Name == docker-desktop` je sprečavala pokretanje dev skripti na serveru. Ispravka: eksplicitni
  opt-in po mašini ili odbijanje kada postoji `/srv/kliper-engine-staging` / projekat `kliper-engine-staging`. Test: mock serverskog hosta.
- C2 (PR #1) CI ne pokreće `dev/` testove; PR nema status checks; Zorin run je ručni `workflow_dispatch`, a u CI
  `broadcast_probe.py:33` preskače guard. Dodati `python3 -m unittest discover -s dev` i `pull_request` trigger.
- C3 MediaMTX memorija: anon ~240 MiB pri 9 Mb/s, ~470 pri 16, ~914 pri 28,5 (vrh sekunde). Na 768 MiB
  `OOMKilled=true` (exit 137), `restart: "no"`; na 2 GiB isti signal bez dropova. Dimenzionisati po kanalu.
- C4 (Low, statički) `gateway.c:275`: ingest nit sinhrono piše `health.json` na isti volume kao File Sink; zastoj diska
  može blokirati ingest. Health staviti na tmpfs.
- C5 R5: `last_connection_stats_complete=false` u svim prolazima; završni ukupni brojači su donja granica.
- C6 M2/L5 i ranije otvorene stavke (peer idle timeout na ingestu, reconnect jitter) ostaju.
- Posle restarta MediaMTX-a HLS počinje novu sesiju (PTS 19,98 → 0,75 s); spojeni snimak ne prolazi strict decode.
  Playback klijent mora ponovo učitati playlist.

## Shared-server pilot
- R1 (statički): sve akcije, i `stop/down/rollback`, prolaze kroz proveru approval fajla i image-a
  (`gateway/kliper-pilot-ctl.sh:60-92`, akcije tek od 105).
- R3 (statički): `kliper-pilot-ctl.sh:19-23`, `KLIPER_PILOT_FIXTURE=1` + `GITHUB_ACTIONS=true` preskaču produkcione provere.
- Novo: pilot koristi projekat `kliper-engine-gateway-pilot` i `/srv/kliper-engine-gateway-pilot` (linije 4, 16; ADR-011),
  a AGENTS.md/CLAUDE.md zahtevaju `kliper-engine-staging`. Potrebna je odluka korisnika.
- R2, N12, M1, R8 i disk kvota ostaju otvoreni.

## Memorija gateway-a (~256 MiB)
Aktivni dev gateway (samo čitanje): current 255 MiB = anon 4,8 MiB + shmem 8 MiB (dva reda) + file cache 240 MiB
(inactive) + ostalo; `memory.events max=4625, oom=0`. Vrh je page cache File Sink fajla, ne curenje. MediaMTX OOM je
naprotiv stvarna anonimna memorija.

## Izvori dokaza

### Nezavisno izvršeno (ovaj laptop)
| Test | Rezultat |
|---|---|
| Gateway suite, 26 slučajeva | 24 OK, 1 skip (parcijalni upis, izvršen zasebno), 1 neizvršen: `test_pilot_isolation` guard odbija nativni Docker |
| Parcijalni upis (hook image) | OK |
| ASan/UBSan, ceo test_gateway | 23 OK, 1 skip, 0 izveštaja |
| TSan, ceo test_gateway | 23 izvršena OK (20 + 3 ponovljena zbog artefakta okvira); 39 upozorenja, sva u libsrt (23 data race, 16 lock-order) |
| dev unit / Phase 0 PoC | 8/8, 4/4 |
| 8 i 15 Mb/s, 90 s, File+MediaMTX+HLS | 0 dropova, rx=file=media, svi HLS segmenti dekodirani, max PTS korak 52 ms |
| VBR 28,5 Mb/s, 90 s | MTX 768 MiB: OOM; MTX 2 GiB: čisto |
| MediaMTX stop 15 s | ingest i file netaknuti, dropovi prijavljeni, reconnect uspešan |
| R4 SIGSTOP, parent death | detekcija <5 s; oba child-a umiru (PDEATHSIG) |
| netem 1% / 5%+30ms / 10%+100ms | nepovratni drop 0 / 4 / 404; continuity_ok true/false/false; redovi bez dropova |
| 10 kanala, 180 s | 10/10 ready, 2,02 GB, 0 dropova, 350 HLS segmenata bez praznina |

TSan napomena: za determinizam korišćeni `setarch -R` i `seccomp=unconfined` samo na privremenim test kontejnerima.
TSan ne proverava process-shared red između procesa.

### Codex dokazi (dokumentacija, ne ponovljeno kao takvo)
600 s profili, ranija latencija, pilot isolation 8 operacija, WSL merenja.

### GitHub CI (status proveren preko gh)
49158422916 (ec85838) success; 49163740441 (dfe90dd) success.

### Samo statički
EOWNERDEAD recovery, R1/R3, C4, autentikacioni tok (dopunjen testovima ID/CIDR/passphrase). WSL sa novim guard-om
nije izvršen; postoji samo mock.

## Resursni budžet za Phase 1A.3
Kalibracija 150 s uzorkovanja (CBR 8 Mb/s, interni bridge, bez smetnji):
gateway 0,020 jezgra po kanalu, anon 4,7 + shmem 8 MiB, cgroup vrh 135 MiB (cache raste do limita);
MediaMTX 0,19 jezgra, anon vrh 2,2 GiB (osciluje 1,7–2,2; plato nije dokazan); sender 0,014 jezgra, 24 MiB.

| Komponenta | Limit CPU | Limit RAM |
|---|---|---|
| 10 × gateway | 0,5 | 256 MiB (2,5 GiB ukupno) |
| 1 × MediaMTX | 2 | 4 GiB |
| 10 × sender (`-c copy`) | 0,25 | 128 MiB (1,25 GiB) |
| Ukupno | | ~7,8 GiB limita uz ~10 GiB raspoloživo |

Disk: ~41 GB/h za File Sink (+ do ~40 GB ako se čuvaju svi HLS segmenti); tražiti ≥100 GB slobodno (ima 843 GB).
Zaključak: laptop ima dovoljno kapaciteta. Uslovi: zatvoriti B1, B2, B4 (B3 preporučeno), napraviti 10-kanalni
harness, sprečiti suspend za vreme testa, uzorkovati memoriju MediaMTX-a svih 60 min, prekinuti na OOM/drop.
