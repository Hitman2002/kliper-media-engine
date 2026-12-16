# Phase 1B.2.5 · Revizija za laboratorijsko prihvatanje · 16.12.2026

SHA `78debd5d6e8d5d2675796e950b0862cacf5c259f`, baza `c3f4216`. PR #10 (draft, mergeable).

## 0. Nezavisnost

**Ovo nije nezavisna revizija.** Recenzent je isti agent (ista sesija) koji je implementirao fazu 1B.2.5. Nalazi i dokazi se mogu ponoviti, ali odobrenja ne ispunjavaju uslov „ciljana nezavisna potvrda“ za spajanje PR #10.

## 1. Zaključak

PR #10 nije spreman za spajanje, a gost nije spreman za instalaciju servisa. Dve programske blokade: zastoj u životnom ciklusu (F-1, F-2) i offline paket koji se ne može instalirati (F-3). Uz njih nedostaju delovi instalacionog puta (F-4).

## 2. Nalazi

### F-1 (blokada) · Nepotvrđen `bind` + ugašen proces = trajni zastoj
Broker upiše zapis sa `bound=False`, potvrda authority-ja izostane, a proces se ugasi ili se gost restartuje pre sledećeg prolaza. `inspect` tada zauvek traži `obs.active` (`unit_broker.py`, grana `bound is False`). Stop ostaje `claimed`, kanal u karantinu, lease i port zauzeti, iako je slot prazan. Force-clear ne postoji, pa je izlaz samo restore baze. Probe a, b, f u `probe-b25.log`. Kontrola c (proces živ) se oporavlja.

### F-2 (blokada) · Zapis samo kod authority-ja = trajni zastoj
Authority upiše zapis (`adopt` ili `bind`), broker padne pre svog upisa, proces se ugasi. Broker nema zapis i šalje `certify` bez invokacije, a authority ima zapis pa preskače vacant granu i odbija. Proba d. Kontrola e (niko nema zapis) se oporavlja.

Predlog za F-1 i F-2: kada je slot prazan po kernelu i systemd-u, a operacija je claimed stop-klase, dozvoliti vacant dokaz i kada postoji nepotvrđen ili jednostran zapis istog targeta i kanala. Ostali uslovi ostaju. Dodati četiri regresije (a, b, d, f).

### F-3 (blokada) · Offline paket se ne instalira na ovaj gost
`apt-get -s` naspram stvarnog `dpkg/status` iz `base.qcow2` (475 paketa) vraća rc=100 (`sim-lab.txt`, `unmet.txt`):
- nedostaju `gcc-14-base=14.2.0-4ubuntu2~24.04.2` i `libsystemd0=255.4-1ubuntu8.19`;
- paket nadograđuje 38 instaliranih paketa, a 5 verzijskih vezivanja instaliranih paketa ostaje bez para (`libnss-systemd`, `systemd-resolved`, `systemd-timesyncd`, `libdw1t64`, `libglib2.0-bin`, `libpython3.12t64`);
- nema `python3-venv` ni `pip`, a jedinice traže `/opt/kliper-lab/venv`.

Uzrok: zavisnosti su rešavane u Docker slici, ne naspram instaliranog gosta. Ispravka: rešavati naspram `dpkg/status` gosta (ili u kopiji gosta), dodati `python3-venv`, i kao uslov gradnje zadržati `apt -s` sa rc=0.

Ispravno je: 270/270 `.deb` odgovara potpisanim indeksima (PGDG i Ubuntu), Ubuntu i PGDG InRelease potpisi su dobri, 18/18 wheel-ova je u lock fajlu, ISO sadrži 270 i 18.

### F-4 (blokada instalacije) · Instalacioni put nije kompletan
- Nema medija za prenos koda, gateway rootfs-a, MediaMTX binara i test izvora u gosta. ISO nosi samo `.deb` i wheel-ove.
- Nema `kliper-api` jedinice, pa lab REST adapter nema gde da radi.
- Nema skripte ili postupka za PostgreSQL klaster, uloge, DSN-ove, ključeve i `create_main_cluster=false`.

### F-5 (uslov pre Start-a) · Marker ne pokriva biblioteke
`verify_artifact` proverava samo hash unit fajla i ELF-a i read-only mount. Izmenjen `libsrt` ili musl loader u rootfs-u prolazi. `lab/review/README.md` na jednom mestu traži hash inventara u markeru, a na drugom samo `elf_sha256` i `unit_sha256`. Ispravka: marker i provera vezuju hash runtime inventara, ili se to formalno prihvati za lab.

### F-6 (manje) · VM skripte
- `30-run.sh` ne proverava hash baze ni backing chain (proba sa praznim lažnim diskovima prolazi).
- `VM_MONITOR` i `VM_DISPLAY` iz okruženja mogu dodati `-nic user` ili javni VNC (`vm-argv.txt` i proba). Zaključati ili validirati. Dodati `-nodefaults`.
- Očekivani hash offline ISO-a stoji pored fajla, nije pinovan u `vm.env`.

## 3. Potvrđeno

- Originalne 1B.2.4 probe: neuspeo Start se razrešava Stop-om i nov Start je dozvoljen. Pad posle dispatch-a se usvaja. Boot reconciliation i pending job drže lease. Freshness i replay odbijeni. Server preživljava sve klase grešaka. Spor odgovor od 120 ms ne stavlja karantin. GLib.Error nije proveren (nema `gi`). Probe koje ubacuju `BackendError` umesto `Unavailable` i dalje daju karantin, što je očekivano.
- 001–005 i `gateway/` nepromenjeni. Gateway stablo `f5f70404…` je isto na 059a4a7 i 78debd5.
- Restore: privilegije pet uloga jednake izvoru posle `database_acl.sql`. `kl_authority` ima samo pet funkcija.
- Testovi: 126/126 control plane, 79/79 dev (u git kopiji), oba CI `run_attempt=1`.
- LabGate: marker korisnika, symlink i tuđ root fajl se odbijaju. Na ovom hostu sve tri provere su negativne. Javni profil, slot 02–10, Idempotency-Key, If-Match, status i Restart=501 pokriveni su testovima.
- Gateway: treća gradnja daje `candidate.json` bez ijedne razlike prema sačuvanom dokazu.
- MediaMTX: **sigstore potpis potvrđen** za `mediamtx_v1.21.2_linux_amd64.tar.gz`, SLSA provenance iz `release.yml@refs/tags/v1.21.2`, commit `914e3953`. Binar `0ffb7f18…` je isti kao u pinovanoj slici. Raniji navod „poreklo nije potvrđeno“ za MediaMTX više ne važi.
- VM (samo čitanje): baza `ba9fbd80…` nepromenjena, overlay ukazuje na bazu, `qemu-img check` čist, `-nic none`, nema deljenja, socketa ni portova, direktorijumi 700, lozinka 600. Kernel `6.8.0-139` sa `bochs` i `snd-hda-intel`, wait-online maskiran, nema SSH servera ni Kliper servisa.

**Šta nedostaje za poreklo gateway-a:** potpisana atestacija graditelja kome se veruje, koja vezuje source SHA za image digest (npr. CI job sa OCI izlazom i `actions/attest-build-provenance`). Tri iste gradnje na istom računaru to ne zamenjuju. Za izolovani lab je dovoljno pisano prihvatanje vlasnika.

## 4. Prvi vizuelni test

Izvodljivo po modulima gosta (nije izvršeno). Nedostaje:
- jedinica ili skripta za `mpv` u `kl-reader` netns-u. Postojeći reader ima `PrivateDevices=yes`;
- grupe `video`, `render`, `audio` i pristup `/dev/dri`, `/dev/snd`, slobodan VT (`TTYPath`);
- `mpv`/FFmpeg ne čita netrc: privatni include fajl sa `http-header-fields`, predat preko `LoadCredential`, bez tajne u argv i URL-u (`--no-config --include=…`);
- `/opt/kliper-lab/source.ts` (sintetički, generisan i hash-ovan) i hash lozinki za MediaMTX.

Snimljeni klip nije dokaz Live reprodukcije.

## 5. Odluke (samorevizija)

| Stavka | Odluka |
|---|---|
| D-1 i D-1b | CHANGES REQUIRED (F-1, F-2) |
| D-2 | APPROVED |
| D-3 | APPROVED WITH CONDITIONS (vremena potvrditi na OS-u) |
| Migracija 006 | APPROVED |
| LabGate | APPROVED WITH CONDITIONS (F-5) |
| Lab REST adapter | APPROVED WITH CONDITIONS (nema jedinicu, F-4) |
| Artifact Check | APPROVED |
| Gateway artefakt | APPROVED WITH CONDITIONS (prihvatanje rizika porekla) |
| MediaMTX artefakt | APPROVED |
| Offline paket | CHANGES REQUIRED (F-3) |
| VM i rollback | APPROVED WITH CONDITIONS (F-6) |
| Clean Code | APPROVED WITH CONDITIONS (grananje u `Broker.handle` izdvojiti uz F-1/F-2) |
| Technical Documentation | CHANGES REQUIRED (rezultati ne navode F-1/F-2, paket se predstavlja kao spreman, protivrečan README) |
| Git integracija PR #10 | CHANGES REQUIRED, a nezavisna potvrda i dalje nedostaje |
| Instalacija servisa u VM-u | CHANGES REQUIRED (F-3, F-4) |
| Negativni OS i bezbednosni testovi | APPROVED WITH CONDITIONS (posle instalacije) |
| Prvi stvarni Start | CHANGES REQUIRED |
| Shared-server pilot | CHANGES REQUIRED (blokiran) |

**Provere koje prirodno pripadaju instalaciji:** `systemd-analyze verify`, polkit, netns i nft, stvarni D-Bus/JobRemoved/GLib greške, stanje unit-a posle garbage collection-a (InvocationID i ExecMainStatus), kernel UDP bind, `materialize` kao root i hash inventara, DRM i zvuk, vremena od 100 ms.

## 6. Redosled do prvog Start-a

1. Ispraviti F-1 i F-2 sa regresijama, CI zelen.
2. Ponovo izgraditi offline paket naspram stanja gosta. Uslov: `apt -s` rc=0 i venv.
3. Dodati drugi read-only ISO (kod na tačnom SHA, rootfs/OCI, MediaMTX, test izvor, manifest), API jedinicu i skripte za instalaciju. F-5 i F-6.
4. Nezavisni recenzent (ne implementator) potvrđuje 1–3, pa spajanje PR #10.
5. Vlasnik pisano prihvata rizik porekla gateway-a i GW-SRT-1 za lab.
6. Snapshot/overlay, instalacija u gostu, `materialize`, poređenje `7aff1ed1…`, markeri.
7. Negativni OS i bezbednosni testovi: adapter 501 bez uslova, pogrešan artefakt, izolacija, pad brokera i authority-ja, neuspeo Start.
8. Posebno odobrenje vlasnika: jedan Start slota 01, izvor, HLS u `mpv` dok stream traje, Stop, provera cgroup-a, porta i audita.
9. `40-rollback.sh` po potrebi.

## 7. Dokazi

`phase1b2.5-evidence/`: `probe_b25.py`, `probe-b25.log`, `probe-b24-rerun.log`, `probe_gate.py`, `probe-gate.log`, `tests-*.log`, `vm-argv.txt`, `guest-dpkg-status`, `sim-lab.txt`, `sim-venv.txt`, `sim2.txt`, `unmet.py`, `unmet.txt`, `build/` (treća gradnja), `mtx/bundle.json`.

Ništa u repozitorijumu nije menjano, VM nije pokretan, diskovi su samo čitani. Korišćeni su privremeni PostgreSQL i Ubuntu kontejneri, `docker buildx` (build cache ostaje) i `sigstore` u privremenom venv-u.
